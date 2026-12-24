"""T4 RED — 标注台 API 验收用例（先红后绿）。

目标：让人工标注能真正跑起来——取任务、看原文、提交标签、跳过、看进度。
硬约束：blind=true 时响应不得含 objective_hint（SPEC C4）；提交的标签必须过 64 口径校验。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]


def _seed_tasks(store_mod, db_path, count=2):
    store = store_mod.Store(str(db_path))
    for i in range(1, count + 1):
        store.create_task(
            {
                "task_id": f"T-20261224-{i:06d}",
                "schema_id": "news_event_v1",
                "schema_version": "1.0.0",
                "item": {
                    "item_id": f"e{i}",
                    "source": "29.event_samples",
                    "text": f"测试事件{i}：美联储宣布降息{i}个基点",
                    "context": {
                        "event_type_hint": "monetary_policy",
                        "sub_type": "easing",
                        "asset_classes": ["crypto_l1l2", "us_index"],
                        "as_of": "2024-09-23T00:00:00",
                        "sample_count": 8,
                    },
                    "objective_hint": {"forward_return_24h": 0.0123, "unit": "ratio"},
                },
                "assignments": ["A", "B"],
                "blind": True,
                "status": "pending",
                "created_at": "2026-12-24T10:00:00+08:00",
            }
        )
    store.close()


@pytest.fixture()
def client(api_mod, store_mod, tmp_path):
    from fastapi.testclient import TestClient

    db_path = tmp_path / "annotation.db"
    _seed_tasks(store_mod, db_path, count=3)
    app = api_mod.create_app(db_path=str(db_path))
    return TestClient(app)


# ---------------------------------------------------------------- 基础


def test_health_reports_schema_and_db(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["schema_id"] == "news_event_v1"
    assert body["schema_hash"].startswith("sha256:")


def test_schema_endpoint_exposes_labels(client):
    resp = client.get("/api/schema")
    assert resp.status_code == 200
    body = resp.json()
    names = [label["name"] for label in body["labels"]]
    assert names == ["event_type", "direction", "importance"]
    direction = next(label for label in body["labels"] if label["name"] == "direction")
    assert direction["values"] == ["positive", "negative", "neutral"]


def test_static_index_served(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "标注" in resp.text


# ---------------------------------------------------------------- 取任务


def test_list_tasks_for_annotator(client):
    resp = client.get("/api/tasks", params={"annotator": "A"})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["tasks"]) == 3
    assert body["tasks"][0]["task_id"] == "T-20261224-000001"
    assert body["remaining"] == 3


def test_list_tasks_requires_known_annotator(client):
    assert client.get("/api/tasks", params={"annotator": "Z"}).status_code == 400


def test_blind_strips_objective_hint(client):
    """盲标：服务端剥离客观参考，不能靠前端隐藏（SPEC C4）。"""
    resp = client.get("/api/tasks/T-20261224-000001", params={"annotator": "A"})
    assert resp.status_code == 200
    item = resp.json()["item"]
    assert "objective_hint" not in item
    assert item["text"].startswith("测试事件1")


def test_non_blind_can_see_hint(api_mod, store_mod, tmp_path):
    from fastapi.testclient import TestClient

    db_path = tmp_path / "open.db"
    store = store_mod.Store(str(db_path))
    store.create_task(
        {
            "task_id": "T-20261224-000009",
            "schema_id": "news_event_v1",
            "schema_version": "1.0.0",
            "item": {
                "item_id": "e9",
                "source": "29.event_samples",
                "text": "仲裁视图事件",
                "context": {},
                "objective_hint": {"forward_return_24h": 0.02, "unit": "ratio"},
            },
            "assignments": ["C"],
            "blind": False,
            "status": "pending",
            "created_at": "2026-12-24T10:00:00+08:00",
        }
    )
    store.close()
    client = TestClient(api_mod.create_app(db_path=str(db_path)))
    resp = client.get("/api/tasks/T-20261224-000009", params={"annotator": "C"})
    assert "objective_hint" in resp.json()["item"]


# ---------------------------------------------------------------- 提交标注


def test_submit_record_ok(client, store_mod, tmp_path):
    resp = client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "4"},
            "confidence": 0.9,
            "elapsed_ms": 15000,
            "label_source": "human_double",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["record_id"].startswith("R-")
    assert body["task_status"] in {"assigned", "labeled"}


def test_submit_record_rejects_illegal_value(client):
    resp = client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "direction": "bullish", "importance": "4"},
            "confidence": 0.9,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        },
    )
    assert resp.status_code == 422
    assert "direction" in json.dumps(resp.json(), ensure_ascii=False)


def test_submit_record_rejects_missing_mandatory(client):
    resp = client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"direction": "neutral"},
            "confidence": 0.5,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        },
    )
    assert resp.status_code == 422


def test_task_becomes_labeled_after_both_annotators(client):
    payload = {
        "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "3"},
        "confidence": 0.8,
        "elapsed_ms": 9000,
        "label_source": "human_double",
    }
    assert (
        client.post(
            "/api/tasks/T-20261224-000002/records", json={"annotator": "A", **payload}
        ).status_code
        == 200
    )
    resp = client.post("/api/tasks/T-20261224-000002/records", json={"annotator": "B", **payload})
    assert resp.status_code == 200
    assert resp.json()["task_status"] == "labeled"


def test_skip_task(client):
    resp = client.post(
        "/api/tasks/T-20261224-000003/skip",
        json={"annotator": "A", "reason": "原文信息不足，无法判定方向"},
    )
    assert resp.status_code == 200
    assert resp.json()["task_status"] == "skipped"


# ---------------------------------------------------------------- 进度


def test_progress_counts_by_annotator(client):
    client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "4"},
            "confidence": 0.9,
            "elapsed_ms": 12000,
            "label_source": "human_double",
        },
    )
    resp = client.get("/api/progress", params={"annotator": "A"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["annotator"] == "A"
    assert body["done"] == 1
    assert body["total"] == 3
    assert isinstance(body["avg_elapsed_ms"], (int, float))
