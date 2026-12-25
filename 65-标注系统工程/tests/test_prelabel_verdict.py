"""人工裁决预标：三态台账 + 待裁决队列 + 采纳落人工记录。

硬约束：
- 预标只作待检验对象：不进 α、不进 gold（来源过滤在 agree/gate 内）；
- 采纳必须走「写人工记录」入口（human_single），不能直接把预标改个来源；
- 驳回必须写原因——否则无法复盘教师模型错在哪，采纳率也失去分母；
- 市场裁决没结算就返回 null，禁止前端/后端伪造命中。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
_SCHEMA_ACTIVE = BASE.parent / "64-模型训练体系" / "registry" / "label_schema_active.json"

#: 千问预标的典型形态：契约内标签 + 契约外字段（推理/影响/断言）全在 provenance
PRELABEL = {
    "task_id": "T-20261224-000001",
    "labels": {
        "event_type": "monetary_policy",
        "direction": "positive",
        "importance": "3",
    },
    "rationale": {"event_type": "主体为美联储，工具为利率", "importance": "全市场级宽松"},
    "reasoning": "降息压低实际利率，改善流动性预期，利好风险资产。",
    "category": "macro_policy",
    "impact": {
        "has_impact": True,
        "scope": "market_wide",
        "channel": "liquidity",
        "horizon": "hours",
    },
    "claims": [
        {"asset": "SPY", "expect": "up", "mechanism": "流动性宽松抬估值", "horizon": "hours"}
    ],
    "confidence": 0.7,
}


def _seed(store_mod, db_path: Path, count: int = 2) -> None:
    version = json.loads(_SCHEMA_ACTIVE.read_text(encoding="utf-8"))["schema_version"]
    store = store_mod.Store(str(db_path))
    for i in range(1, count + 1):
        store.create_task(
            {
                "task_id": f"T-20261224-{i:06d}",
                "schema_id": "news_event_v1",
                "schema_version": version,
                "item": {
                    "item_id": f"e{i}",
                    "source": "calibration",
                    "text": f"测试事件{i}：美联储宣布降息",
                    "context": {
                        "as_of": "2024-09-23T00:00:00",
                        "event_type_hint": "monetary_policy",
                    },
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
    _seed(store_mod, db_path)
    app = api_mod.create_app(db_path=str(db_path))
    test_client = TestClient(app)
    # 用 API 自身导入，避免绕过校验直接造记录
    resp = test_client.post("/api/import-llm", json={"records": [PRELABEL], "annotator": "LLM"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["imported"] == 1, resp.text
    return test_client


# ---------------------------------------------------------------- 队列


def test_queue_exposes_reasoning_claims_and_unsettled_market(client):
    body = client.get("/api/prelabels", params={"annotator": "A", "status": "pending"}).json()
    assert body["pending"] == 1
    item = body["items"][0]
    assert item["task_id"] == "T-20261224-000001"
    # 推理逻辑与断言必须随队列下发（裁决靠这两样，不是靠三个标签）
    assert item["prelabel"]["reasoning"]
    assert item["prelabel"]["claims"][0]["asset"] == "SPY"
    assert item["prelabel"]["impact"]["scope"] == "market_wide"
    # 未跑 claims 结算 → market 为 null，禁止伪造
    assert item["market"] is None
    assert item["verdict"] is None


def test_queue_requires_known_annotator(client):
    assert client.get("/api/prelabels", params={"annotator": "Z"}).status_code == 400


def test_queue_reports_empty_reason_counts(client):
    """空态要能区分「没任务」和「没预标」：两个口径必须随队列一起返回。"""
    body = client.get("/api/prelabels", params={"annotator": "A", "status": "pending"}).json()
    assert body["tasks_total"] == 2  # 种了 2 条任务
    assert body["prelabeled_total"] == 1  # 只有 1 条有千问预标

    # 全部裁决完后队列为空，但计数口径不变（仍是「有任务、有预标」）
    client.post(
        "/api/tasks/T-20261224-000001/prelabel-verdict",
        json={"annotator": "A", "verdict": "adopted"},
    )
    empty = client.get("/api/prelabels", params={"annotator": "A", "status": "pending"}).json()
    assert empty["items"] == []
    assert empty["tasks_total"] == 2
    assert empty["prelabeled_total"] == 1


# ---------------------------------------------------------------- 三态裁决


def test_adopted_writes_human_record_and_leaves_queue(client):
    resp = client.post(
        "/api/tasks/T-20261224-000001/prelabel-verdict",
        json={"annotator": "A", "verdict": "adopted"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verdict"]["verdict"] == "adopted"
    assert body["record"]["record_id"].startswith("R-")

    pending = client.get("/api/prelabels", params={"annotator": "A"}).json()
    assert pending["pending"] == 0
    done = client.get("/api/prelabels", params={"annotator": "A", "status": "done"}).json()
    assert done["items"][0]["verdict"]["verdict"] == "adopted"


def test_rejected_requires_note_and_writes_no_record(client):
    bad = client.post(
        "/api/tasks/T-20261224-000001/prelabel-verdict",
        json={"annotator": "A", "verdict": "rejected", "note": ""},
    )
    assert bad.status_code == 422
    ok = client.post(
        "/api/tasks/T-20261224-000001/prelabel-verdict",
        json={"annotator": "A", "verdict": "rejected", "note": "传导机制与资产对象不符"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["record"] is None  # 驳回不写人工记录 → 不可能进 gold
    done = client.get("/api/prelabels", params={"annotator": "A", "status": "done"}).json()
    assert done["items"][0]["verdict"]["note"].startswith("传导机制")


def test_edited_only_records_ledger(client):
    """改判：标签由标注台提交，本端点只记台账，不重复写记录。"""
    resp = client.post(
        "/api/tasks/T-20261224-000001/prelabel-verdict",
        json={"annotator": "A", "verdict": "edited", "note": "改判后提交"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["record"] is None


def test_invalid_verdict_and_missing_prelabel(client):
    assert (
        client.post(
            "/api/tasks/T-20261224-000001/prelabel-verdict",
            json={"annotator": "A", "verdict": "archived"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/tasks/T-20261224-000002/prelabel-verdict",
            json={"annotator": "A", "verdict": "adopted"},
        ).status_code
        == 404
    )


# ---------------------------------------------------------------- 台账


def test_store_verdict_upsert_overwrites_previous(store_mod, tmp_path):
    db_path = tmp_path / "ledger.db"
    _seed(store_mod, db_path, count=1)
    store = store_mod.Store(str(db_path))
    store.set_prelabel_verdict("T-20261224-000001", "A", "rejected", "先驳回")
    store.set_prelabel_verdict("T-20261224-000001", "B", "adopted", "复议采纳")
    rows = store.prelabel_verdicts()
    assert rows["T-20261224-000001"]["verdict"] == "adopted"
    assert rows["T-20261224-000001"]["annotator"] == "B"
    store.close()


def test_store_rejects_unknown_verdict_and_missing_task(store_mod, tmp_path):
    db_path = tmp_path / "ledger.db"
    _seed(store_mod, db_path, count=1)
    store = store_mod.Store(str(db_path))
    with pytest.raises(ValueError):
        store.set_prelabel_verdict("T-20261224-000001", "A", "archived")
    with pytest.raises(KeyError):
        store.set_prelabel_verdict("T-20261224-999999", "A", "adopted")
    store.close()
