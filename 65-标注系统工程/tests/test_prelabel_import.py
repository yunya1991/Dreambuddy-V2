"""预标入库单一口径：批量导入与「标一条回填一条」共用 core/prelabel_import。

口径（与 annotate.py import-llm / calibrate.py label --import-db 一致）：
- 只写契约允许人工出现的标签，direction 等派生标签放 provenance.labels_all；
- 预标来源固定 llm_coldstart（不进 gold、不进 α）；
- 单条失败只返回原因，不中断整批。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
_SCHEMA_ACTIVE = BASE.parent / "64-模型训练体系" / "registry" / "label_schema_active.json"


def _seed_task(store, task_id="T-20261225-000001", version="1.2.0"):
    store.create_task(
        {
            "task_id": task_id,
            "schema_id": "news_event_v1",
            "schema_version": version,
            "item": {
                "item_id": "e1",
                "source": "29.event_samples",
                "text": "美联储宣布降息 25bp",
                "context": {"as_of": "2024-09-23T00:00:00"},
            },
            "assignments": ["A", "B"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-25T00:00:00+08:00",
        }
    )


def _row(task_id="T-20261225-000001", **over):
    row = {
        "task_id": task_id,
        "labels": {
            "event_type": "monetary_policy",
            "direction": "positive",  # 派生标签：必须被剥离
            "importance": "3",
        },
        "rationale": {"event_type": "央行用利率工具", "importance": "全市场级"},
        "reasoning": "降息压低实际利率 → 风险资产估值抬升",
        "category": "macro_policy",
        "confidence": {"event_type": 0.9, "direction": 0.6, "impact": 0.8},
    }
    row.update(over)
    return row


@pytest.fixture()
def env(store_mod, schema_guard_mod, enum_registry_mod, prelabel_import_mod, tmp_path):
    version = json.loads(_SCHEMA_ACTIVE.read_text(encoding="utf-8"))["schema_version"]
    store = store_mod.Store(str(tmp_path / "annotation.db"))
    _seed_task(store, version=version)
    schema, _ = schema_guard_mod.load_label_schema()
    return {
        "store": store,
        "guard": schema_guard_mod,
        "enum": enum_registry_mod,
        "schema": schema,
        "importer": prelabel_import_mod,
    }


def _import(env, row):
    return env["importer"].import_item(env["store"], env["guard"], env["enum"], env["schema"], row)


def test_import_item_writes_prelabel_and_strips_derived_labels(env):
    record_id, reason = _import(env, _row())
    assert reason is None
    assert record_id and record_id.startswith("R-")
    record = env["store"].list_records("T-20261225-000001")[0]
    assert record["label_source"] == "llm_coldstart"
    assert "direction" not in record["labels"]  # 派生标签不得入库
    assert record["provenance"]["labels_all"]["direction"] == "positive"  # 展示用保留
    assert record["provenance"]["reasoning"]


def test_import_item_reports_duplicate_without_raising(env):
    assert _import(env, _row())[0] is not None
    record_id, reason = _import(env, _row())
    assert record_id is None
    assert reason and "SubmissionConflict" in reason


def test_import_item_reports_missing_task(env):
    record_id, reason = _import(env, _row(task_id="T-20261225-999999"))
    assert record_id is None
    assert reason and "KeyError" in reason


def test_import_item_rejects_invalid_labels(env):
    record_id, reason = _import(
        env, _row(labels={"event_type": "monetary_policy", "importance": "9"})
    )
    assert record_id is None
    assert reason and "importance" in reason
