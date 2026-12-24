"""N5 验收用例：数据集卡与 manifest.warnings（敏感信息只留痕不阻断）。"""

from __future__ import annotations

import json
from pathlib import Path

CONTRACT = Path(__file__).resolve().parents[1] / "contracts" / "label_manifest.v1.json"


def _schema():
    return {
        "schema_id": "news_event_v1",
        "schema_version": "1.1.0",
        "labels": [
            {
                "name": "event_type",
                "values": ["monetary_policy", "fiscal_policy", "unknown"],
                "mandatory": True,
                "rationale_required": True,
            },
            {
                "name": "direction",
                "values": ["positive", "negative", "neutral"],
                "mandatory": True,
                "rationale_required": True,
            },
            {
                "name": "importance",
                "values": ["1", "2", "3", "4", "5"],
                "mandatory": True,
                "metric": "ordinal",
                "rationale_required": True,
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


def _setup(store_mod, tmp_path, texts, split="train"):
    store = store_mod.Store(str(tmp_path / "n5.db"))
    for index, text in enumerate(texts, start=1):
        task_id = f"T-20261224-{index:06d}"
        store.create_task(
            {
                "task_id": task_id,
                "schema_id": "news_event_v1",
                "schema_version": "1.1.0",
                "item": {
                    "item_id": f"e{index}",
                    "source": "29.event_samples",
                    "text": text,
                    "context": {"split": split, "as_of": "2024-05-01T00:00:00"},
                },
                "assignments": ["A"],
                "blind": True,
                "status": "pending",
                "created_at": "2026-12-24T00:00:00+08:00",
            }
        )
        store.add_record(
            {
                "record_id": f"R-{index:06d}-A",
                "task_id": task_id,
                "annotator": "A",
                "labels": {
                    "event_type": "monetary_policy",
                    "direction": "positive",
                    "importance": "4",
                },
                "rationale": {
                    "event_type": "主体美联储，工具利率",
                    "direction": "降息偏多",
                    "importance": "多资产类显著",
                },
                "confidence": 0.8,
                "elapsed_ms": 1000,
                "label_source": "human_single",
            }
        )
    return store


def test_dataset_card_written_with_required_sections(export_mod, gate_mod, store_mod, tmp_path):
    store = _setup(store_mod, tmp_path, ["美联储宣布降息50个基点", "财政部发布预算方案"])
    schema = _schema()
    result = gate_mod.evaluate(store, schema)
    assert result["pass"] is True

    out = tmp_path / "out"
    written = export_mod.export(
        store, schema, "sha256:card", result, result["gold"], out, today="20261224"
    )

    card = Path(written["card_path"])
    assert card.is_file()
    assert card.name == "DATASET-gold_news_event-20261224.md"
    text = card.read_text(encoding="utf-8")
    for section in ("已知偏差", "用途与禁止用途", "不可用于", "快照", "类别分布", "复算"):
        assert section in text
    assert written["manifest"]["dataset"]["snapshot_hash"] in text
    assert "fiscal_policy" in text  # 类别分布出现真实取值
    store.close()


def test_manifest_contract_accepts_warnings(export_mod, gate_mod, store_mod, tmp_path):
    from jsonschema import Draft202012Validator

    store = _setup(store_mod, tmp_path, ["某公告，联系 13800138000"])
    schema = _schema()
    result = gate_mod.evaluate(store, schema)

    written = export_mod.export(
        store, schema, "sha256:aabbccdd", result, result["gold"], tmp_path / "o2", today="20261224"
    )

    manifest = json.loads(Path(written["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["warnings"] == ["sensitive:phone(n=1)"]
    Draft202012Validator(json.loads(CONTRACT.read_text(encoding="utf-8"))).validate(manifest)
    store.close()


def test_clean_text_produces_no_warnings(export_mod, gate_mod, store_mod, tmp_path):
    store = _setup(store_mod, tmp_path, ["美联储维持利率不变"])
    schema = _schema()
    result = gate_mod.evaluate(store, schema)

    written = export_mod.export(
        store, schema, "sha256:clean", result, result["gold"], tmp_path / "o3", today="20261224"
    )

    assert "warnings" not in written["manifest"]
    store.close()


def test_gate_fail_skips_card(export_mod, gate_mod, store_mod, tmp_path):
    store = _setup(store_mod, tmp_path, ["美联储降息"], split="test")
    schema = _schema()
    result = gate_mod.evaluate(store, schema)
    assert result["pass"] is False

    out = tmp_path / "o4"
    written = export_mod.export(
        store, schema, "sha256:fail", result, result["gold"], out, today="20261224"
    )

    assert written["card_path"] is None
    assert not (out / "DATASET-gold_news_event-20261224.md").exists()
    store.close()
