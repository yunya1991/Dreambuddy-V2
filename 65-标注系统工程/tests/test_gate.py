"""T7 RED — 门禁与 gold 导出验收用例（先红后绿）。

覆盖：四条门禁各自的失败分支、全通过分支、gold 准入（排除 llm_coldstart 与未仲裁分歧）、
导出时 gate fail 只写 manifest 不写 gold（exit 3）。
"""

from __future__ import annotations

import json
from pathlib import Path

CONTRACT = Path(__file__).resolve().parents[1] / "contracts" / "label_manifest.v1.json"


def _schema(min_alpha=0.75, min_label=2, min_value=1, min_agree=0.85, version="1.0.0"):
    return {
        "schema_id": "news_event_v1",
        "schema_version": version,
        "labels": [
            {
                "name": "event_type",
                "values": ["monetary_policy", "fiscal_policy"],
                "mandatory": True,
                "label_source_allowed": ["human_double", "arbitrated", "rule", "llm_coldstart"],
            },
            {
                # v1.2.0：direction 为派生标签（人工来源不在 allow 列表），α 门禁不覆盖它
                "name": "direction",
                "values": ["positive", "negative", "neutral"],
                "mandatory": True,
                "label_source_allowed": ["market_outcome", "rule"],
            },
            {
                "name": "importance",
                "values": ["1", "2", "3", "4", "5"],
                "mandatory": True,
                "label_source_allowed": ["human_double", "arbitrated", "rule"],
            },
        ],
        "quality_gate": {
            "min_alpha": min_alpha,
            "min_agreement_vs_auto": min_agree,
            "min_samples_per_label": min_label,
            "min_samples_per_value": min_value,
            "leakage_policy": "time_split_strict",
        },
    }


def _task(store, idx, hint="monetary_policy", split="train", version="1.0.0"):
    task_id = f"T-20261224-{idx:06d}"
    store.create_task(
        {
            "task_id": task_id,
            "schema_id": "news_event_v1",
            "schema_version": version,
            "item": {
                "item_id": f"e{idx}",
                "source": "29.event_samples",
                "text": f"事件{idx}",
                "context": {
                    "event_type_hint": hint,
                    "split": split,
                    "as_of": "2024-05-01T00:00:00",
                },
            },
            "assignments": ["A"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T00:00:00+08:00",
        }
    )
    return task_id


def _record(store, task_id, annotator, event_type="monetary_policy", source="human_single"):
    store.add_record(
        {
            "record_id": f"R-{task_id[-9:]}-{annotator}",
            "task_id": task_id,
            "annotator": annotator,
            "labels": {"event_type": event_type, "direction": "positive", "importance": "3"},
            "rationale": {
                "event_type": "主体与工具的域归属",
                "direction": "对风险资产的预期方向",
                "importance": "影响范围与强度",
            },
            "confidence": 0.8,
            "elapsed_ms": 1000,
            "label_source": source,
        }
    )


# ---------------------------------------------------------------- gold 准入


def test_llm_coldstart_excluded_from_gold(gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "a.db"))
    t1 = _task(store, 1)
    _record(store, t1, "A", source="llm_coldstart")
    t2 = _task(store, 2)
    _record(store, t2, "A", source="human_single")

    gold, skipped = gate_mod.gold_records(store)
    assert [item["task_id"] for item in gold] == [t2]
    assert skipped and "llm_coldstart" in skipped[0]["reason"]
    store.close()


def test_unarbitrated_disagreement_excluded(gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "b.db"))
    t1 = _task(store, 1)
    _record(store, t1, "A", "monetary_policy")
    _record(store, t1, "B", "fiscal_policy")

    gold, skipped = gate_mod.gold_records(store)
    assert gold == []
    assert any("未仲裁" in item["reason"] for item in skipped)
    store.close()


def test_arbitrated_overrides_disagreement(gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "c.db"))
    t1 = _task(store, 1)
    _record(store, t1, "A", "monetary_policy")
    _record(store, t1, "B", "fiscal_policy")
    _record(store, t1, "C", "fiscal_policy", source="arbitrated")

    gold, _ = gate_mod.gold_records(store)
    assert len(gold) == 1
    assert gold[0]["label_source"] == "arbitrated"
    assert gold[0]["labels"]["event_type"] == "fiscal_policy"
    store.close()


# ---------------------------------------------------------------- 口径版本隔离（G2）


def test_gold_excludes_other_schema_version(gate_mod, store_mod, tmp_path):
    """G2：旧口径（1.0.0）记录不得混入 1.1.0 的 gold，且要给出可读原因。"""
    store = store_mod.Store(str(tmp_path / "ver.db"))
    old_id = _task(store, 1)
    _record(store, old_id, "A")
    new_id = _task(store, 2, version="1.1.0")
    _record(store, new_id, "A")

    gold, skipped = gate_mod.gold_records(store, schema_version="1.1.0")
    assert [item["task_id"] for item in gold] == [new_id]
    assert any("口径版本" in item["reason"] for item in skipped)
    store.close()


def test_evaluate_applies_schema_version_scope(gate_mod, store_mod, tmp_path):
    """G2：门禁判定与 gold 组装必须同口径——旧版本记录既不进 gold 也不计 quota。"""
    store = store_mod.Store(str(tmp_path / "ver2.db"))
    for idx in range(1, 4):
        _record(store, _task(store, idx), "A")
    _record(store, _task(store, 9, version="1.1.0"), "A")

    result = gate_mod.evaluate(store, _schema(min_label=2, min_value=1, version="1.1.0"))
    assert result["gold_count"] == 1
    quota = next(check for check in result["checks"] if check["name"] == "G-quota")
    assert quota["pass"] is False
    assert any("口径版本" in item["reason"] for item in result["skipped"])
    store.close()


# ---------------------------------------------------------------- 四条门禁


def test_quota_fails_when_label_below_threshold(gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "d.db"))
    _record(store, _task(store, 1), "A")
    result = gate_mod.evaluate(store, _schema(min_label=5))
    quota = next(check for check in result["checks"] if check["name"] == "G-quota")
    assert quota["pass"] is False
    assert result["pass"] is False
    store.close()


def test_quota_fails_when_value_below_threshold(gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "e.db"))
    for idx in range(1, 4):
        _record(store, _task(store, idx), "A", "monetary_policy")
    result = gate_mod.evaluate(store, _schema(min_label=2, min_value=5))
    quota = next(check for check in result["checks"] if check["name"] == "G-quota")
    assert quota["pass"] is False
    assert "monetary_policy" in quota["detail"]
    store.close()


def test_leak_fails_when_test_split_present(gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "f.db"))
    _record(store, _task(store, 1, split="train"), "A")
    _record(store, _task(store, 2, split="test"), "A")
    result = gate_mod.evaluate(store, _schema())
    leak = next(check for check in result["checks"] if check["name"] == "G-leak")
    assert leak["pass"] is False
    store.close()


def test_alpha_passes_at_070_under_new_threshold(gate_mod, store_mod, tmp_path):
    """I-03：阈值对齐 48 域先例后，α=0.70 在 0.67 门槛下 PASS，在旧 0.75 下 FAIL。

    v1.2.0：direction 为派生标签，其 α 即使很低也不参与门禁（只在 manifest 报值）。
    """
    store = store_mod.Store(str(tmp_path / "g2.db"))
    _record(store, _task(store, 1), "A")
    alpha_summary = {
        "overall": 0.62,
        "per_label": {"event_type": 0.70, "importance": 0.70, "direction": 0.10},
        "insufficient": [],
        "kappa": None,
    }

    new_result = gate_mod.evaluate(store, _schema(min_alpha=0.67), alpha_summary)
    new_check = next(item for item in new_result["checks"] if item["name"] == "G-alpha")
    assert new_check["pass"] is True
    assert new_check["threshold"] == 0.67
    # 派生标签 direction 的 α 不进门禁均值
    assert new_check["value"] == 0.70

    old_result = gate_mod.evaluate(store, _schema(min_alpha=0.75), alpha_summary)
    old_check = next(item for item in old_result["checks"] if item["name"] == "G-alpha")
    assert old_check["pass"] is False
    store.close()


def test_kappa_is_reference_only(gate_mod, store_mod, tmp_path):
    """κ 低于 α 也不影响门禁结论：G-alpha 只看 α（I-03）。"""
    store = store_mod.Store(str(tmp_path / "g3.db"))
    _record(store, _task(store, 1), "A")
    alpha_summary = {
        "overall": 0.70,
        "per_label": {"event_type": 0.70, "importance": 0.70},
        "insufficient": [],
        "kappa": {"per_label": {}, "overall": 0.40},
    }
    result = gate_mod.evaluate(store, _schema(min_alpha=0.67), alpha_summary)
    assert result["kappa"]["overall"] == 0.40
    check = next(item for item in result["checks"] if item["name"] == "G-alpha")
    assert check["pass"] is True
    store.close()


def test_alpha_fails_below_threshold(gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "g.db"))
    _record(store, _task(store, 1), "A")
    alpha_summary = {
        "overall": 0.4,
        "per_label": {"event_type": 0.4, "importance": 0.4},
        "insufficient": [],
    }
    result = gate_mod.evaluate(store, _schema(min_alpha=0.75), alpha_summary)
    check = next(item for item in result["checks"] if item["name"] == "G-alpha")
    assert check["pass"] is False
    assert result["pass"] is False
    store.close()


def test_single_annotator_alpha_not_applicable(gate_mod, store_mod, tmp_path):
    """单标注者时 α 不可算，G-alpha 记 not_applicable 且不阻塞（degraded）。"""
    store = store_mod.Store(str(tmp_path / "h.db"))
    for idx in range(1, 4):
        _record(store, _task(store, idx), "A")
    result = gate_mod.evaluate(store, _schema(), alpha_summary=None)
    check = next(item for item in result["checks"] if item["name"] == "G-alpha")
    assert check["applicable"] is False
    assert check["pass"] is True
    assert result["degraded"] == "single_annotator"
    store.close()


def test_agree_not_applicable_without_hint(gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "i.db"))
    task_id = _task(store, 1)
    store._conn.execute(
        "UPDATE tasks SET item_json = ? WHERE task_id = ?",
        (
            json.dumps(
                {"item_id": "e1", "source": "29", "text": "x", "context": {"split": "train"}}
            ),
            task_id,
        ),
    )
    store._conn.commit()
    _record(store, task_id, "A")
    result = gate_mod.evaluate(store, _schema())
    check = next(item for item in result["checks"] if item["name"] == "G-agree")
    assert check["applicable"] is False
    assert check["pass"] is True
    store.close()


# ---------------------------------------------------------------- 导出


def _passing_setup(store_mod, tmp_path, split="train"):
    store = store_mod.Store(str(tmp_path / "out.db"))
    for idx in range(1, 4):
        _record(store, _task(store, idx, split=split), "A")
    return store


def test_export_pass_writes_gold_and_manifest(gate_mod, export_mod, store_mod, tmp_path):
    store = _passing_setup(store_mod, tmp_path)
    schema = _schema(min_label=2, min_value=1)
    result = gate_mod.evaluate(store, schema)
    assert result["pass"] is True

    out = tmp_path / "out"
    written = export_mod.export(
        store, schema, "sha256:abcd1234", result, result["gold"], out, today="20261224"
    )
    assert written["exit_code"] == 0
    assert Path(written["gold_path"]).is_file()
    manifest = json.loads(Path(written["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["gate"] == "pass"
    assert manifest["dataset"]["sample_count"] == 3
    assert manifest["quality"]["leakage_check"] == "pass"
    # I-03：manifest 必须带 κ 参考值与 α 口径；单标注者时 κ 为 null
    assert "kappa" in manifest["quality"]
    assert manifest["quality"]["kappa"] is None
    assert manifest["quality"]["alpha_metric"] == "nominal"
    store.close()


def test_manifest_matches_contract(gate_mod, export_mod, store_mod, tmp_path):
    from jsonschema import Draft202012Validator

    store = _passing_setup(store_mod, tmp_path)
    schema = _schema(min_label=2, min_value=1)
    result = gate_mod.evaluate(store, schema)
    out = tmp_path / "out2"
    written = export_mod.export(
        store, schema, "sha256:abcd1234", result, result["gold"], out, today="20261224"
    )

    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    Draft202012Validator(contract).validate(
        json.loads(Path(written["manifest_path"]).read_text(encoding="utf-8"))
    )
    store.close()


def test_export_gate_fail_writes_manifest_only(gate_mod, export_mod, store_mod, tmp_path):
    store = _passing_setup(store_mod, tmp_path, split="test")
    schema = _schema(min_label=2, min_value=1)
    result = gate_mod.evaluate(store, schema)
    assert result["pass"] is False

    out = tmp_path / "out3"
    written = export_mod.export(
        store, schema, "sha256:abcd1234", result, result["gold"], out, today="20261224"
    )
    assert written["exit_code"] == 3
    assert written["gold_path"] is None
    manifest = json.loads(Path(written["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["gate"] == "fail"
    assert manifest["quality"]["leakage_check"] == "fail"
    assert not list(out.glob("gold-*.jsonl"))
    store.close()


# ---------------------------------------------------------------- I-04 长尾标记（C 方案）


def _long_tail_setup(store_mod, tmp_path):
    """40 条 monetary + 2 条 fiscal：fiscal 占 4.8%（<5%）且绝对量 <100，属长尾。"""
    store = store_mod.Store(str(tmp_path / "longtail.db"))
    for idx in range(1, 41):
        _record(store, _task(store, idx, hint="monetary_policy"), "A", "monetary_policy")
    for idx in range(41, 43):
        _record(store, _task(store, idx, hint="fiscal_policy"), "A", "fiscal_policy")
    return store


def test_gate_reports_long_tail_without_blocking(gate_mod, store_mod, tmp_path):
    """长尾只标记不拦截：fiscal 仍算合格样本，G-quota 照常按 min_samples_per_value 判定。"""
    store = _long_tail_setup(store_mod, tmp_path)
    result = gate_mod.evaluate(store, _schema(min_label=2, min_value=1))

    assert result["pass"] is True
    entry = next(item for item in result["long_tail"] if item["value"] == "fiscal_policy")
    assert entry["label"] == "event_type"
    assert entry["count"] == 2
    store.close()


def test_manifest_degrades_long_tail_label(gate_mod, export_mod, store_mod, tmp_path):
    """SPEC I-04 C 方案：manifest 必须写 long_tail:fiscal_policy(n=…)，便于下游识别弱类别。"""
    store = _long_tail_setup(store_mod, tmp_path)
    schema = _schema(min_label=2, min_value=1)
    result = gate_mod.evaluate(store, schema)
    written = export_mod.export(
        store, schema, "sha256:abcd1234", result, result["gold"], tmp_path / "out", today="20261224"
    )
    manifest = json.loads(Path(written["manifest_path"]).read_text(encoding="utf-8"))
    assert "long_tail:fiscal_policy(n=2)" in manifest["degraded"]
    store.close()
