"""T4 RED — 标注台 API 验收用例（先红后绿）。

目标：让人工标注能真正跑起来——取任务、看原文、提交标签、跳过、看进度。
硬约束：blind=true 时响应不得含 objective_hint（SPEC C4）；提交的标签必须过 64 口径校验。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]

# 64 契约 v1.1.0 三个标签 rationale_required=true，提交必须带逐标签理由
RATIONALE = {
    "event_type": "主体为美联储，工具为利率",
    "direction": "降息改善流动性预期",
    "importance": "50bp 属常规幅度",
}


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


def test_blind_context_allowlist_strips_predictions(api_mod, store_mod, tmp_path):
    """T4：盲态按允许列表剥离，analog_*/pm_implied_bps/p_mag/strata 一律不下发。"""
    from fastapi.testclient import TestClient

    db_path = tmp_path / "blindctx.db"
    store = store_mod.Store(str(db_path))
    store.create_task(
        {
            "task_id": "T-20261224-000010",
            "schema_id": "news_event_v1",
            "schema_version": "1.0.0",
            "item": {
                "item_id": "e10",
                "source": "29.event_samples",
                "text": "盲态上下文事件",
                "context": {
                    "event_type_hint": "macro_data",
                    "sub_type": "cpi_up",
                    "asset_classes": ["crypto_l1l2"],
                    "as_of": "2026-12-10T13:30:00+00:00",
                    "sample_count": 4,
                    "split": "test",
                    "frame_id": "BTC@2026-12-10",
                    "body_available": True,
                    "p_mag_oof": 0.9,
                    "strata": "hit",
                    "pm_implied_bps": 120.0,
                    "analog_direction": "up",
                    "analog_p50": 0.03,
                },
                "objective_hint": {"forward_return_24h": 0.01, "unit": "ratio"},
            },
            "assignments": ["A"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T10:00:00+08:00",
        }
    )
    store.close()
    client = TestClient(api_mod.create_app(db_path=str(db_path)))
    item = client.get("/api/tasks/T-20261224-000010", params={"annotator": "A"}).json()["item"]
    context = item["context"]
    assert context["event_type_hint"] == "macro_data"
    assert context["frame_id"] == "BTC@2026-12-10"
    assert context["body_available"] is True
    for leaked in ("p_mag_oof", "strata", "pm_implied_bps", "analog_direction", "analog_p50"):
        assert leaked not in context, f"盲态泄漏预测字段: {leaked}"
    assert "objective_hint" not in item


# ---------------------------------------------------------------- 提交标注


def test_submit_record_ok(client, store_mod, tmp_path):
    resp = client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "4"},
            "rationale": RATIONALE,
            "confidence": 0.9,
            "elapsed_ms": 15000,
            "label_source": "human_double",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["record_id"].startswith("R-")
    assert body["task_status"] in {"assigned", "labeled"}


def test_submit_record_rejects_missing_rationale(client):
    """I-01：rationale_required=true 的标签缺理由 → 422，且错误信息点名标签。"""
    resp = client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "4"},
            "confidence": 0.9,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        },
    )
    assert resp.status_code == 422
    detail = json.dumps(resp.json(), ensure_ascii=False)
    assert "理由" in detail
    assert "event_type" in detail


def test_submit_record_rejects_overlong_rationale(client):
    resp = client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "4"},
            "rationale": {**RATIONALE, "importance": "长" * 121},
            "confidence": 0.9,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        },
    )
    assert resp.status_code == 422
    assert "120" in json.dumps(resp.json(), ensure_ascii=False)


def test_submit_record_rejects_illegal_value(client):
    resp = client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "direction": "bullish", "importance": "4"},
            "rationale": RATIONALE,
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
            "rationale": RATIONALE,
            "confidence": 0.5,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        },
    )
    assert resp.status_code == 422


def test_task_becomes_labeled_after_both_annotators(client):
    payload = {
        "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "3"},
        "rationale": RATIONALE,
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
            "rationale": RATIONALE,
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


# ---------------------------------------------------------------- I-06 预标注建议


def test_task_exposes_suggestions(api_mod, store_mod, tmp_path):
    """建议随任务下发（界面折叠展示），但盲态仍剥离 objective_hint。"""
    from fastapi.testclient import TestClient

    db_path = tmp_path / "sug.db"
    store = store_mod.Store(str(db_path))
    store.create_task(
        {
            "task_id": "T-20261224-000020",
            "schema_id": "news_event_v1",
            "schema_version": "1.1.0",
            "item": {
                "item_id": "e20",
                "source": "29.event_samples",
                "text": "建议事件",
                "context": {"event_type_hint": "fiscal_policy", "as_of": "2026-01-01T00:00:00"},
                "objective_hint": {"forward_return_24h": 0.01, "unit": "ratio"},
            },
            "suggestions": {
                "event_type": {
                    "value": "fiscal_policy",
                    "confidence": 0.5,
                    "by": "rule:29.event_type_hint",
                }
            },
            "assignments": ["A"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T10:00:00+08:00",
        }
    )
    store.close()
    client = TestClient(api_mod.create_app(db_path=str(db_path)))

    body = client.get("/api/tasks/T-20261224-000020", params={"annotator": "A"}).json()
    assert body["suggestions"]["event_type"]["value"] == "fiscal_policy"
    assert body["suggestions"]["event_type"]["by"].startswith("rule:")
    assert "objective_hint" not in body["item"]


def test_record_provenance_does_not_change_label_source(api_mod, store_mod, tmp_path):
    """采纳建议只记 provenance，label_source 仍由人决定（human_double）。"""
    from fastapi.testclient import TestClient

    db_path = tmp_path / "prov.db"
    store = store_mod.Store(str(db_path))
    for idx in (1, 2):
        store.create_task(
            {
                "task_id": f"T-20261224-{idx:06d}",
                "schema_id": "news_event_v1",
                "schema_version": "1.1.0",
                "item": {
                    "item_id": f"e{idx}",
                    "source": "29.event_samples",
                    "text": f"分歧事件{idx}",
                    "context": {},
                },
                "assignments": ["A", "B"],
                "blind": True,
                "status": "pending",
                "created_at": "2026-12-24T10:00:00+08:00",
            }
        )
    store.close()
    client = TestClient(api_mod.create_app(db_path=str(db_path)))

    labels = {"event_type": "monetary_policy", "direction": "positive", "importance": "4"}
    payloads = {
        "A": ("monetary_policy", {"suggestion_used": ["event_type"]}),
        "B": ("fiscal_policy", {}),
    }
    for annotator, (event_type, provenance) in payloads.items():
        resp = client.post(
            "/api/tasks/T-20261224-000001/records",
            json={
                "annotator": annotator,
                "labels": {**labels, "event_type": event_type},
                "rationale": RATIONALE,
                "provenance": provenance,
                "confidence": 0.8,
                "elapsed_ms": 1000,
                "label_source": "human_double",
            },
        )
        assert resp.status_code == 200

    item = client.get("/api/disagreements").json()["items"][0]
    record_a = next(record for record in item["records"] if record["annotator"] == "A")
    assert record_a["label_source"] == "human_double"
    assert record_a["provenance"]["suggestion_used"] == ["event_type"]
