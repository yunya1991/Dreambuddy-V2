"""N1 验收用例：gold → ChatML SFT 指令样本（`sft-*.jsonl`）。

覆盖：结构（两轮 messages）、assistant JSON 可解析且 rationale 与 labels 键对齐、
不泄漏 hint / 预测字段、缺理由与缺正文必须抛错、导出落盘与门禁失败不产 sft。
"""

from __future__ import annotations

import json
from pathlib import Path

LEAK_WORDS = ("objective_hint", "event_type_hint", "p_mag_oof", "forward_return")


def _schema():
    return {
        "schema_id": "news_event_v1",
        "schema_version": "1.1.0",
        "labels": [
            {
                "name": "event_type",
                "values": ["monetary_policy", "macro_data", "fiscal_policy", "unknown"],
                "mandatory": True,
            },
            {"name": "direction", "values": ["positive", "negative", "neutral"], "mandatory": True},
            {
                "name": "importance",
                "values": ["1", "2", "3", "4", "5"],
                "mandatory": True,
                "metric": "ordinal",
            },
        ],
        "quality_gate": {
            "min_alpha": 0.0,
            "min_agreement_vs_auto": 0.0,
            "min_samples_per_label": 1,
            "min_samples_per_value": 1,
            "leakage_policy": "time_split_strict",
        },
    }


def _task(store, idx, split="train"):
    task_id = f"T-20261224-{idx:06d}"
    store.create_task(
        {
            "task_id": task_id,
            "schema_id": "news_event_v1",
            "schema_version": "1.1.0",
            "item": {
                "item_id": f"e{idx}",
                "source": "29.event_samples",
                "text": f"美联储宣布降息{idx}个基点",
                "context": {
                    "event_type_hint": "monetary_policy",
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


def _record(store, task_id, rationale=True):
    row = {
        "record_id": f"R-{task_id[-9:]}-A",
        "task_id": task_id,
        "annotator": "A",
        "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "4"},
        "confidence": 0.8,
        "elapsed_ms": 1000,
        "label_source": "human_single",
    }
    if rationale:
        row["rationale"] = {
            "event_type": "主体美联储，工具利率",
            "direction": "降息改善流动性预期",
            "importance": "多资产类显著",
        }
    store.add_record(row)


def _gold(task_id, rationale=True):
    item = {
        "task_id": task_id,
        "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "4"},
        "label_source": "human_single",
        "annotator": "A",
    }
    if rationale:
        item["rationale"] = {
            "event_type": "主体美联储，工具利率",
            "direction": "降息改善流动性预期",
            "importance": "多资产类显著",
        }
    return item


def test_build_sft_structure(export_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "a.db"))
    task_id = _task(store, 1)
    rows = export_mod.build_sft(store, [_gold(task_id)], _schema())

    assert len(rows) == 1
    assert rows[0]["task_id"] == task_id
    messages = rows[0]["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert "标签约束" in messages[0]["content"]
    assert "降息1个基点" in messages[0]["content"]
    parsed = json.loads(messages[1]["content"])
    assert parsed["labels"]["event_type"] == "monetary_policy"
    store.close()


def test_assistant_rationale_keys_match_labels(export_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "b.db"))
    task_id = _task(store, 2)
    rows = export_mod.build_sft(store, [_gold(task_id)], _schema())
    parsed = json.loads(rows[0]["messages"][1]["content"])

    assert set(parsed["rationale"]) == set(parsed["labels"])
    assert all(value.strip() for value in parsed["rationale"].values())
    store.close()


def test_user_message_has_no_leak(export_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "c.db"))
    task_id = _task(store, 3)
    rows = export_mod.build_sft(store, [_gold(task_id)], _schema())
    content = rows[0]["messages"][0]["content"]

    for word in LEAK_WORDS:
        assert word not in content
    assert "monetary_policy" in content  # 取值在约束里合法出现
    store.close()


def test_missing_rationale_raises(export_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "d.db"))
    task_id = _task(store, 4)

    try:
        export_mod.build_sft(store, [_gold(task_id, rationale=False)], _schema())
    except ValueError as error:
        assert "缺理由" in str(error)
    else:
        raise AssertionError("缺理由应抛 ValueError")
    store.close()


def test_missing_text_raises(export_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "e.db"))
    task_id = _task(store, 5)
    empty = _gold(task_id)
    store.close()

    other = store_mod.Store(str(tmp_path / "f.db"))
    try:
        export_mod.build_sft(other, [empty], _schema())
    except ValueError as error:
        assert "缺少正文" in str(error)
    else:
        raise AssertionError("缺正文应抛 ValueError")
    other.close()


def test_export_writes_sft_file(export_mod, gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "g.db"))
    for idx in (6, 7):
        task_id = _task(store, idx)
        _record(store, task_id)
    result = gate_mod.evaluate(store, _schema())
    assert result["pass"] is True

    out = tmp_path / "out"
    written = export_mod.export(
        store, _schema(), "sha256:sfttest", result, result["gold"], out, today="20261224"
    )

    assert written["exit_code"] == 0
    sft_path = Path(written["sft_path"])
    assert sft_path.is_file()
    assert sft_path.name == "sft-news_event_v1-20261224.jsonl"
    rows = [json.loads(line) for line in sft_path.read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) == len(result["gold"]) == written["sft_count"] == 2
    assert all(json.loads(row["messages"][1]["content"])["rationale"] for row in rows)
    store.close()


def test_export_gate_fail_produces_no_sft(export_mod, gate_mod, store_mod, tmp_path):
    store = store_mod.Store(str(tmp_path / "h.db"))
    task_id = _task(store, 8, split="test")  # G-leak 必失败
    _record(store, task_id)
    result = gate_mod.evaluate(store, _schema())
    assert result["pass"] is False

    out = tmp_path / "out_fail"
    written = export_mod.export(
        store, _schema(), "sha256:sftfail", result, result["gold"], out, today="20261224"
    )

    assert written["exit_code"] == 3
    assert written["sft_path"] is None
    assert not (out / "sft-news_event_v1-20261224.jsonl").exists()
    store.close()
