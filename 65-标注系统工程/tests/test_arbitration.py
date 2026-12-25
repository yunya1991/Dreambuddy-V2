"""T6 RED — 仲裁台验收用例（先红后绿）。

口径：SPEC C5 已放宽为「默认要求独立仲裁人；人手不足允许同人仲裁，
但必须 conflict_of_interest=true 并写入审计」。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

# 任务必须与生效口径同版本，否则 /api/alpha 的口径隔离会把它过滤掉（G2）。
_SCHEMA_ACTIVE = (
    Path(__file__).resolve().parents[2]
    / "64-模型训练体系"
    / "registry"
    / "label_schema_active.json"
)


def _active_version() -> str:
    return json.loads(_SCHEMA_ACTIVE.read_text(encoding="utf-8"))["schema_version"]


RATIONALE = {
    "event_type": "主体为财政部，工具为发债",
    "direction": "供给增加偏负面",
    "importance": "单一市场级影响",
}


def _make_task(store, task_id, text, assignments=("A", "B"), version=None):
    store.create_task(
        {
            "task_id": task_id,
            "schema_id": "news_event_v1",
            "schema_version": version or _active_version(),
            "item": {
                "item_id": f"e-{task_id}",
                "source": "29.event_samples",
                "text": text,
                "context": {"event_type_hint": "monetary_policy", "split": "train"},
                "objective_hint": {"forward_return_24h": 0.012, "unit": "ratio"},
            },
            "assignments": list(assignments),
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T00:00:00+08:00",
        }
    )


def _add_record(store, task_id, annotator, event_type, direction="positive"):
    store.add_record(
        {
            "record_id": f"R-{task_id[-6:]}-{annotator}",
            "task_id": task_id,
            "annotator": annotator,
            "labels": {"event_type": event_type, "direction": direction, "importance": "3"},
            "confidence": 0.8,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        }
    )


@pytest.fixture()
def seeded(api_mod, store_mod, tmp_path):
    from fastapi.testclient import TestClient

    db_path = tmp_path / "arb.db"
    store = store_mod.Store(str(db_path))
    _make_task(store, "T-20261224-000001", "一致的事件")
    _add_record(store, "T-20261224-000001", "A", "monetary_policy")
    _add_record(store, "T-20261224-000001", "B", "monetary_policy")
    store.update_status("T-20261224-000001", "assigned")
    store.update_status("T-20261224-000001", "labeled")

    _make_task(store, "T-20261224-000002", "有分歧的事件")
    _add_record(store, "T-20261224-000002", "A", "monetary_policy")
    _add_record(store, "T-20261224-000002", "B", "fiscal_policy")
    store.update_status("T-20261224-000002", "assigned")
    store.update_status("T-20261224-000002", "labeled")
    store.close()

    return TestClient(api_mod.create_app(db_path=str(db_path)))


def test_disagreements_list_includes_hint(seeded):
    resp = seeded.get("/api/disagreements")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["task_id"] == "T-20261224-000002"
    assert item["conflict_labels"] == ["event_type"]
    # 仲裁视图必须能看到客观参考（盲标只对标注环节生效）
    assert item["objective_hint"]["unit"] == "ratio"


def test_arbitrate_moves_task_to_arbitrated(seeded):
    resp = seeded.post(
        "/api/tasks/T-20261224-000002/arbitrate",
        json={
            "arbiter": "C",
            "final_labels": {
                "event_type": "fiscal_policy",
                "direction": "positive",
                "importance": "3",
            },
            "rationale": RATIONALE,
            "reason": "事件主体为财政部发债，按财政政策归口",
            "conflict_of_interest": False,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["task_status"] == "arbitrated"


def test_arbiter_in_annotators_requires_coi_flag(seeded):
    """仲裁人同时在双标人中且未声明利益冲突 → 拒绝（C5 默认严格）。"""
    resp = seeded.post(
        "/api/tasks/T-20261224-000002/arbitrate",
        json={
            "arbiter": "A",
            "final_labels": {
                "event_type": "fiscal_policy",
                "direction": "positive",
                "importance": "3",
            },
            "rationale": RATIONALE,
            "reason": "自裁",
            "conflict_of_interest": False,
        },
    )
    assert resp.status_code == 400
    assert "conflict_of_interest" in resp.text


def test_arbiter_in_annotators_allowed_with_coi_flag(seeded):
    resp = seeded.post(
        "/api/tasks/T-20261224-000002/arbitrate",
        json={
            "arbiter": "A",
            "final_labels": {
                "event_type": "fiscal_policy",
                "direction": "positive",
                "importance": "3",
            },
            "rationale": RATIONALE,
            "reason": "人手不足自裁，已声明利益冲突",
            "conflict_of_interest": True,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["conflict_of_interest"] is True


def test_arbitrate_rejects_illegal_label(seeded):
    resp = seeded.post(
        "/api/tasks/T-20261224-000002/arbitrate",
        json={
            "arbiter": "C",
            "final_labels": {
                "event_type": "not_a_type",
                "direction": "positive",
                "importance": "3",
            },
            "rationale": RATIONALE,
            "reason": "测试非法值",
            "conflict_of_interest": False,
        },
    )
    assert resp.status_code == 422


def test_alpha_endpoint(seeded):
    resp = seeded.get("/api/alpha")
    assert resp.status_code == 200
    body = resp.json()
    assert body["n_units"] == 2
    # 两题一题全一致、一题 direction 一致 event_type 分歧 → α 介于 0 与 1 之间
    assert body["per_label"]["event_type"] is not None
    assert body["per_label"]["event_type"] < 1.0
