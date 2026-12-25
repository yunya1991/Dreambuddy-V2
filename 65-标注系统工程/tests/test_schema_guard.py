"""T2 RED — schema guard 验收用例（先红后绿）。

口径：SPEC-65 §5.1 只读 64 契约、§14 C1（唯一事实源）、评审 D1 分支（缺失即 exit 2，不降级自建）。
"""

from __future__ import annotations

import copy
import json

import pytest

DEFAULT_CONTRACT = "64-模型训练体系/contracts/label_schema.v1.json"


def _load_default(schema_guard_mod):
    return schema_guard_mod.load_label_schema()


def _good_payload() -> dict:
    return {
        "schema_id": "news_event_v1",
        "schema_version": "1.0.0",
        "domain": "29",
        "task_type": "classification",
        "as_of_policy": "strict",
        "labels": [
            {
                "name": "direction",
                "kind": "categorical",
                "values": ["positive", "negative", "neutral"],
                "multi": False,
                "mandatory": True,
                "allow_unknown": True,
                "decision_rule": "按事件对标的预期影响方向判定",
            }
        ],
        "quality_gate": {
            "min_alpha": 0.67,
            "min_agreement_vs_auto": 0.85,
            "min_samples_per_label": 200,
            "min_samples_per_value": 50,
            "leakage_policy": "time_split_strict",
            "report_kappa": True,
        },
        "owner": "unknown",
        "created_at": "2026-12-24T00:00:00+08:00",
    }


# ---------------------------------------------------------------- 加载正常路径


def test_loads_default_64_contract(schema_guard_mod):
    schema, digest = _load_default(schema_guard_mod)
    assert schema["schema_id"] == "news_event_v1"
    assert schema["schema_version"] == "1.2.0"
    assert digest.startswith("sha256:")
    assert len(digest) > 20


def test_gate_params_exposes_six_keys(schema_guard_mod):
    schema, _ = _load_default(schema_guard_mod)
    params = schema_guard_mod.gate_params(schema)
    assert set(params) == {
        "min_alpha",
        "min_agreement_vs_auto",
        "min_samples_per_label",
        "min_samples_per_value",
        "leakage_policy",
        "report_kappa",
    }
    # v1.1.0：阈值对齐 48 域先例 0.67，并开启 κ 参考值输出
    assert params["min_alpha"] == 0.67
    assert params["report_kappa"] is True
    assert params["min_samples_per_value"] == 50


def test_label_names_and_values(schema_guard_mod):
    schema, _ = _load_default(schema_guard_mod)
    # v1.2.0：三个定义标签 + 两个派生 target（派生标签仍出现在口径里，只是人工不可写）
    assert schema_guard_mod.label_names(schema) == [
        "event_type",
        "direction",
        "importance",
        "target_risk_on_24h",
        "target_macro_24h",
    ]
    values = schema_guard_mod.label_values(schema)
    assert "neutral" in values["direction"]
    assert values["importance"] == {"1", "2", "3", "4", "5"}
    assert values["target_risk_on_24h"] == {"-0.5", "0.5"}


# ---------------------------------------------------------------- 缺失即硬失败


def test_missing_file_raises_schema_missing(schema_guard_mod, tmp_path):
    """文件缺失必须抛 SchemaMissing（CLI 层映射 exit 2），不得静默返回空 schema。"""
    with pytest.raises(schema_guard_mod.SchemaMissing):
        schema_guard_mod.load_label_schema(tmp_path / "not_exist.json")


def test_corrupt_json_raises_schema_invalid(schema_guard_mod, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{ not json", encoding="utf-8")
    with pytest.raises(schema_guard_mod.SchemaInvalid):
        schema_guard_mod.load_label_schema(bad)


def test_missing_min_alpha_is_rejected(schema_guard_mod, tmp_path):
    """缺 min_alpha 说明口径未按评审 P0-1 更新，必须拒绝。"""
    payload = _good_payload()
    payload["quality_gate"].pop("min_alpha")
    path = tmp_path / "no_alpha.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(schema_guard_mod.SchemaInvalid):
        schema_guard_mod.load_label_schema(path)


def test_missing_per_value_quota_is_rejected(schema_guard_mod, tmp_path):
    """缺取值级配额说明仍是旧的单级门槛，必须拒绝（评审 P0-2）。"""
    payload = _good_payload()
    payload["quality_gate"].pop("min_samples_per_value")
    path = tmp_path / "one_level.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(schema_guard_mod.SchemaInvalid):
        schema_guard_mod.load_label_schema(path)


def test_numeric_label_without_unit_is_rejected(schema_guard_mod, tmp_path):
    payload = _good_payload()
    payload["labels"].append(
        {
            "name": "score",
            "kind": "numeric",
            "values": ["1", "2"],
            "decision_rule": "打分口径",
            "allow_unknown": False,
        }
    )
    path = tmp_path / "no_unit.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(schema_guard_mod.SchemaInvalid):
        schema_guard_mod.load_label_schema(path)


# ---------------------------------------------------------------- 哈希稳定性


def test_hash_is_content_sensitive(schema_guard_mod, tmp_path):
    payload = copy.deepcopy(_good_payload())
    p1 = tmp_path / "a.json"
    p1.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    _, h1 = schema_guard_mod.load_label_schema(p1)

    payload["schema_version"] = "1.0.1"
    p2 = tmp_path / "b.json"
    p2.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    _, h2 = schema_guard_mod.load_label_schema(p2)

    assert h1 != h2, "口径变更必须体现在 schema_hash 上，否则血缘失效"


# ---------------------------------------------------------------- 标注值校验


def test_validate_labels_accepts_legal(schema_guard_mod):
    schema, _ = _load_default(schema_guard_mod)
    # v1.2.0：人工只提交 allow 来源含人工资格的标签（event_type / importance）
    errors = schema_guard_mod.validate_labels(
        schema, {"event_type": "fiscal_policy", "importance": "3"}
    )
    assert errors == []


def test_validate_labels_rejects_derived_direction(schema_guard_mod):
    """v1.2.0：direction 由 target 派生，人工写入必须在接口层被拒绝。"""
    schema, _ = _load_default(schema_guard_mod)
    errors = schema_guard_mod.validate_labels(
        schema, {"event_type": "fiscal_policy", "importance": "3", "direction": "positive"}
    )
    assert any("direction" in e and "派生标签" in e for e in errors)


def test_validate_labels_rejects_illegal_value(schema_guard_mod):
    schema, _ = _load_default(schema_guard_mod)
    errors = schema_guard_mod.validate_labels(
        schema, {"event_type": "fiscal_policy", "importance": "9"}
    )
    assert any("importance" in e and "非法" in e for e in errors)


def test_validate_labels_requires_mandatory(schema_guard_mod):
    schema, _ = _load_default(schema_guard_mod)
    errors = schema_guard_mod.validate_labels(schema, {"importance": "3"})
    assert any("event_type" in e for e in errors)


# ---------------------------------------------------------------- 理由校验（I-01）


def test_validate_rationale_requires_all_flagged_labels(schema_guard_mod):
    schema, _ = _load_default(schema_guard_mod)
    # v1.2.0：direction 为派生标签，不参与人工理由校验
    labels = {"event_type": "monetary_policy", "importance": "4"}
    errors = schema_guard_mod.validate_rationale(schema, labels, {"event_type": "主体为美联储"})
    assert any("importance" in e and "理由" in e for e in errors)
    assert not any("direction" in e for e in errors)
    assert not any("target_" in e for e in errors)


def test_validate_rationale_accepts_complete_map(schema_guard_mod):
    schema, _ = _load_default(schema_guard_mod)
    labels = {"event_type": "monetary_policy", "direction": "positive", "importance": "4"}
    rationale = {
        "event_type": "主体为美联储，工具为利率",
        "direction": "降息改善流动性预期",
        "importance": "50bp 属常规幅度",
    }
    assert schema_guard_mod.validate_rationale(schema, labels, rationale) == []


def test_validate_rationale_rejects_unknown_label_and_overlong(schema_guard_mod):
    schema, _ = _load_default(schema_guard_mod)
    labels = {"event_type": "monetary_policy", "direction": "positive", "importance": "4"}
    rationale = {
        "event_type": "主" * 121,
        "direction": "降息改善流动性预期",
        "importance": "50bp 属常规幅度",
        "not_a_label": "不该出现",
    }
    errors = schema_guard_mod.validate_rationale(schema, labels, rationale)
    assert any("120" in e for e in errors)
    assert any("not_a_label" in e for e in errors)
