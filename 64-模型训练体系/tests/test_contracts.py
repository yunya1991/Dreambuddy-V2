"""T1 RED — 三契约 Schema 验收用例（先红后绿）。

设计原则：
- 只读：所有用例只读取 64/contracts 与 29 域产物，不写任何域文件；
- 口径来自 SPEC v0.5 §5 / §13 G1–G5 / §15.2 / §17.6；
- 缺字段用字面量 "unknown" 表达，不猜、不补造。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

BASE = Path(__file__).resolve().parents[1]
CONTRACTS = BASE / "contracts"
EXAMPLES = CONTRACTS / "examples"

SPEC_SCHEMA = CONTRACTS / "training_spec.v1.json"
MANIFEST_SCHEMA = CONTRACTS / "model_manifest.v1.json"
RUN_SCHEMA = CONTRACTS / "run_record.v1.json"
LABEL_SCHEMA = CONTRACTS / "label_schema.v1.json"

# 29 域真实产物（只读）
SAMPLE_29_MANIFEST = BASE.parent / "29-事件驱动策略系统" / "models" / "model_manifest.json"

SCHEMAS = [
    ("training_spec", SPEC_SCHEMA),
    ("model_manifest", MANIFEST_SCHEMA),
    ("run_record", RUN_SCHEMA),
    ("label_schema", LABEL_SCHEMA),
]


def _load(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _example(name: str):
    return _load(EXAMPLES / f"{name}.example.json")


def _validate(schema_path: Path, payload) -> None:
    Draft202012Validator(_load(schema_path)).validate(payload)


def _enum(schema_path: Path, *keys: str) -> set:
    node = _load(schema_path)
    for key in keys:
        node = node["properties"][key]
    return set(node["enum"])


def _nested_enum(schema_path: Path, parent: str, child: str) -> set:
    node = _load(schema_path)["properties"][parent]["properties"][child]
    return set(node["enum"])


# ---------------------------------------------------------------- 文件与基本形态


@pytest.mark.parametrize("name,path", SCHEMAS)
def test_schema_file_exists_and_is_draft2020(name, path):
    assert path.is_file(), f"缺契约文件: {path}"
    schema = _load(path)
    assert schema.get("$schema", "").endswith("2020-12/schema"), f"{name} 必须声明 Draft 2020-12"
    assert schema.get("type") == "object"
    assert schema.get("$id"), f"{name} 必须有稳定 $id（不可变版本化）"


@pytest.mark.parametrize("name,path", SCHEMAS)
def test_example_validates(name, path):
    _validate(path, _example(name))


# ---------------------------------------------------------------- 必填与缺口表达


def test_missing_required_field_rejected():
    example = _example("model_manifest")
    broken = copy.deepcopy(example)
    broken.pop("model_id")
    with pytest.raises(ValidationError):
        _validate(MANIFEST_SCHEMA, broken)


def test_unknown_literal_allowed_for_gap_fields():
    """来源缺失时写字面量 unknown，禁止 null、禁止臆造。"""
    example = _example("model_manifest")
    patched = copy.deepcopy(example)
    patched["owner"] = "unknown"
    patched["last_validated_at"] = "unknown"
    _validate(MANIFEST_SCHEMA, patched)


def test_null_not_allowed_for_gap_fields():
    example = _example("model_manifest")
    patched = copy.deepcopy(example)
    patched["owner"] = None
    with pytest.raises(ValidationError):
        _validate(MANIFEST_SCHEMA, patched)


# ---------------------------------------------------------------- 枚举（SPEC §5.1 / §13 G1–G5）


def test_task_type_enum_covers_all_learning_paradigms():
    assert _enum(SPEC_SCHEMA, "task_type") == {
        "classification",
        "regression",
        "ranking",
        "rule_calibration",
        "path_rollout",
        "case_ingest",
        "threshold_tuning",
        "factor_search",
    }


def test_split_protocol_enum_covers_four_families():
    assert _nested_enum(SPEC_SCHEMA, "split", "protocol") == {
        "purged_walk_forward",
        "event_purged",
        "bar_purged",
        "corpus_time",
        "origin_rolling",
    }


def test_calibration_method_enum_covers_seven():
    assert _nested_enum(SPEC_SCHEMA, "calibration", "method") == {
        "none",
        "platt",
        "isotonic",
        "temperature",
        "window_threshold",
        "weak_band",
        "platt_per_regime",
    }


def test_artifact_format_enum_covers_six():
    assert _enum(MANIFEST_SCHEMA, "artifact_format") == {
        "lgbm_txt",
        "torch_pt",
        "json_params",
        "case_library_jsonl",
        "online_state",
        "npz_weights",
    }


def test_promotion_state_enum():
    assert _enum(MANIFEST_SCHEMA, "promotion_state") == {
        "candidate",
        "shadow",
        "live",
        "retired",
    }


def test_tier_rejects_out_of_range():
    example = _example("model_manifest")
    patched = copy.deepcopy(example)
    patched["tier"] = 4
    with pytest.raises(ValidationError):
        _validate(MANIFEST_SCHEMA, patched)


# ---------------------------------------------------------------- 关键字段（SPEC §15.2 / §15.3）


@pytest.mark.parametrize(
    "field",
    [
        "tier",
        "intended_use",
        "out_of_scope",
        "limitations",
        "owner",
        "materiality",
        "last_validated_at",
        "next_review_due",
        "held_out",
        "promotion_state",
        "live_allowed",
    ],
)
def test_manifest_has_model_card_field(field):
    props = _load(MANIFEST_SCHEMA)["properties"]
    assert field in props, f"manifest 缺 model card / 治理字段: {field}"


def test_holdout_sealed_is_required():
    example = _example("model_manifest")
    patched = copy.deepcopy(example)
    patched["held_out"].pop("sealed")
    with pytest.raises(ValidationError):
        _validate(MANIFEST_SCHEMA, patched)


def test_embargo_carries_unit():
    """29 域用 embargo_days=5，其他域用 bars；必须带单位，禁止隐式换算。"""
    example = _example("training_spec")
    assert example["split"]["embargo_unit"] in {"bars", "days"}

    patched = copy.deepcopy(example)
    patched["split"]["embargo_unit"] = "hours"
    with pytest.raises(ValidationError):
        _validate(SPEC_SCHEMA, patched)


def test_run_record_program_id_is_optional():
    example = _example("run_record")
    without = copy.deepcopy(example)
    without.pop("program_id", None)
    _validate(RUN_SCHEMA, without)


def test_run_record_failed_requires_blocking_reason():
    example = _example("run_record")
    patched = copy.deepcopy(example)
    patched["status"] = "failed"
    patched.pop("blocking_reason", None)
    with pytest.raises(ValidationError):
        _validate(RUN_SCHEMA, patched)


# ---------------------------------------------------------------- 29 域只读映射可行性


# 29 域 model_manifest.json 的顶层键 → 64 契约中的落点
MAP_29_TO_CONTRACT = {
    "manifest_hash": "artifact_sha256",
    "label_horizon": "training.label.horizon",
    "n_samples": "dataset.sample_count",
    "n_events": "dataset.n_events",
    "data_window": "dataset.time_range",
    "metrics": "metrics.test",
    "metrics_valid": "metrics.valid",
    "gate": "gate",
    "live_allowed": "live_allowed",
    "decision_threshold": "calibration.params.decision_threshold",
    "threshold_policy": "calibration.params.threshold_policy",
    "feature_names": "features.feature_list",
}

# 明确登记为"无法映射"的键（不是遗漏，是显式缺口）
UNMAPPED_29_KEYS = {
    "version",
    "trained",
    "reason",
    "categorical_features",
    "label_balance",
    "class_weight",
}


def test_29_manifest_keys_all_accounted_for():
    assert SAMPLE_29_MANIFEST.is_file(), "29 域 manifest 不存在，无法做只读映射验收"
    payload = _load(SAMPLE_29_MANIFEST)

    accounted = set(MAP_29_TO_CONTRACT) | UNMAPPED_29_KEYS
    missing = set(payload) - accounted
    assert not missing, f"29 域存在未登记的顶层键（必须显式声明缺口）: {sorted(missing)}"


def test_29_manifest_can_fill_required_contract_fields():
    """29 的真实产物必须能填满候选 manifest 的必填字段骨架。"""
    payload = _load(SAMPLE_29_MANIFEST)
    assert payload["manifest_hash"].startswith("sha256:")
    assert payload["n_samples"] > 0
    assert payload["metrics_valid"]  # valid 指标用于选型
    assert payload["gate"]["live_allowed"] is False  # 29 纪律：不自动晋升


# ---------------------------------------------------------------- LabelSchema（64 标签口径，65 消费）


def test_label_schema_numeric_or_ordinal_requires_unit():
    """numeric/ordinal 标签必须带 unit，避免单位靠隐式约定（对齐 embargo_unit 口径）。"""
    example = _example("label_schema")
    idx = [i for i, item in enumerate(example["labels"]) if item["kind"] in {"numeric", "ordinal"}]
    assert idx, "label_schema 示例必须含至少一个 numeric/ordinal 标签，否则本用例空转"

    patched = copy.deepcopy(example)
    patched["labels"][idx[0]].pop("unit", None)
    with pytest.raises(ValidationError):
        _validate(LABEL_SCHEMA, patched)


def test_label_schema_quality_gate_has_two_level_quota():
    """配额必须两级：标签级总量 + 取值级下限，否则 N 个取值 × 标签门槛导致总量爆炸。"""
    props = _load(LABEL_SCHEMA)["properties"]["quality_gate"]
    assert set(props["properties"]) == {
        "min_alpha",
        "min_agreement_vs_auto",
        "min_samples_per_label",
        "min_samples_per_value",
        "leakage_policy",
        "report_kappa",
    }
    assert set(props["required"]) == set(props["properties"])


def test_label_schema_uses_alpha_not_kappa():
    """双标统计量口径是 Krippendorff's α；禁止出现 min_kappa（κ 与 α 不可混用）。"""
    gate = _load(LABEL_SCHEMA)["properties"]["quality_gate"]["properties"]
    assert "min_alpha" in gate
    assert "min_kappa" not in gate


def test_label_schema_rejects_second_definition_of_same_label_name():
    """同一 schema 内标签名必须唯一（在 JSON Schema 层用 uniqueItems 表达不了，由语义校验兜住）。"""
    example = _example("label_schema")
    names = [item["name"] for item in example["labels"]]
    assert len(names) == len(set(names)), f"标签名重复: {names}"


def test_label_schema_source_enum_matches_64_c10():
    """来源枚举必须覆盖打通全链路的六种，llm_coldstart 单列（C10：只做冷启动弱标注）。"""
    labels = _load(LABEL_SCHEMA)["properties"]["labels"]["items"]["properties"]
    enum = set(labels["label_source_allowed"]["items"]["enum"])
    assert enum == {
        "human_double",
        "human_single",
        "arbitrated",
        "llm_coldstart",
        "rule",
        "market_outcome",
    }
