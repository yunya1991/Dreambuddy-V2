"""N4 验收用例：标注员 / 仲裁人身份校验。

为什么必须有：α 与 κ 的前提是「不同标注者独立标注」。若 annotator 只是请求体里的
自由字符串，同一人换名双标即可把 α 刷高，整套一致性度量失效。

规则：
- 未传 auth_path → 不校验（本地/测试模式）；
- 传入 auth_path → 写操作必须带 ``X-Annotator-Token``（401），且 token 归属须与声明一致（403）；
- 仲裁必须另外带 ``X-Arbiter-Token``。
"""

from __future__ import annotations

import json
from pathlib import Path

# 任务必须与生效口径同版本，否则提交会先被 409 拒绝（口径隔离），掩盖鉴权断言
_SCHEMA_ACTIVE = (
    Path(__file__).resolve().parents[2]
    / "64-模型训练体系"
    / "registry"
    / "label_schema_active.json"
)


def _active_version() -> str:
    return json.loads(_SCHEMA_ACTIVE.read_text(encoding="utf-8"))["schema_version"]


def _auth_file(tmp_path):
    path = tmp_path / "annotators.json"
    path.write_text(
        json.dumps(
            {
                "annotators": {"A": "tok-a", "B": "tok-b", "C": "tok-c"},
                "arbiters": {"C": "arb-c"},
            }
        ),
        encoding="utf-8",
    )
    return str(path)


def _task(store, idx=1):
    task_id = f"T-20261224-{idx:06d}"
    store.create_task(
        {
            "task_id": task_id,
            "schema_id": "news_event_v1",
            "schema_version": _active_version(),
            "item": {
                "item_id": f"e{idx}",
                "source": "29.event_samples",
                "text": f"美联储宣布降息{idx}个基点",
                "context": {"event_type_hint": "monetary_policy", "as_of": "2024-05-01T00:00:00"},
            },
            "assignments": ["A", "B"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-24T00:00:00+08:00",
        }
    )
    return task_id


def _payload(annotator="A"):
    return {
        "annotator": annotator,
        "labels": {"event_type": "monetary_policy", "importance": "4"},
        "rationale": {
            "event_type": "主体美联储，工具利率",
            "direction": "降息改善流动性",
            "importance": "多资产类显著",
        },
        "confidence": 0.8,
        "elapsed_ms": 1000,
        "label_source": "human_double",
    }


def _client(api_mod, store_mod, tmp_path, auth=True, idx=1):
    from fastapi.testclient import TestClient

    db = tmp_path / f"auth{idx}.db"
    store = store_mod.Store(str(db))
    task_id = _task(store, idx)
    store.close()
    app = api_mod.create_app(str(db), auth_path=_auth_file(tmp_path) if auth else None)
    return TestClient(app), task_id


def test_without_auth_file_keeps_legacy_behaviour(api_mod, store_mod, tmp_path):
    client, task_id = _client(api_mod, store_mod, tmp_path, auth=False)
    response = client.post(f"/api/tasks/{task_id}/records", json=_payload())
    assert response.status_code == 200


def test_missing_token_returns_401(api_mod, store_mod, tmp_path):
    client, task_id = _client(api_mod, store_mod, tmp_path)
    response = client.post(f"/api/tasks/{task_id}/records", json=_payload())
    assert response.status_code == 401
    assert "X-Annotator-Token" in response.json()["detail"]


def test_wrong_token_returns_401(api_mod, store_mod, tmp_path):
    client, task_id = _client(api_mod, store_mod, tmp_path)
    response = client.post(
        f"/api/tasks/{task_id}/records", json=_payload(), headers={"X-Annotator-Token": "nope"}
    )
    assert response.status_code == 401


def test_token_of_other_annotator_returns_403(api_mod, store_mod, tmp_path):
    client, task_id = _client(api_mod, store_mod, tmp_path)
    response = client.post(
        f"/api/tasks/{task_id}/records",
        json=_payload("B"),  # 声明 B，却拿 A 的 token
        headers={"X-Annotator-Token": "tok-a"},
    )
    assert response.status_code == 403


def test_correct_token_accepts(api_mod, store_mod, tmp_path):
    client, task_id = _client(api_mod, store_mod, tmp_path)
    response = client.post(
        f"/api/tasks/{task_id}/records",
        json=_payload("B"),
        headers={"X-Annotator-Token": "tok-b"},
    )
    assert response.status_code == 200


def test_skip_requires_token(api_mod, store_mod, tmp_path):
    client, task_id = _client(api_mod, store_mod, tmp_path)
    body = {"annotator": "A", "reason": "多事件混杂"}
    assert client.post(f"/api/tasks/{task_id}/skip", json=body).status_code == 401
    ok = client.post(
        f"/api/tasks/{task_id}/skip", json=body, headers={"X-Annotator-Token": "tok-a"}
    )
    assert ok.status_code == 200


def test_arbitration_requires_arbiter_token(api_mod, store_mod, tmp_path):
    client, task_id = _client(api_mod, store_mod, tmp_path)
    # 先让任务进入 labeled（pending 不可仲裁，409 与鉴权无关）
    assert (
        client.post(
            f"/api/tasks/{task_id}/records",
            json=_payload("A"),
            headers={"X-Annotator-Token": "tok-a"},
        ).status_code
        == 200
    )
    body = {
        "arbiter": "C",
        "final_labels": {
            "event_type": "monetary_policy",
            "importance": "3",
        },
        "rationale": {
            "event_type": "主体美联储",
            "direction": "降息偏多",
            "importance": "单资产类显著",
        },
        "reason": "两标 importance 差一档，取中间档",
    }
    assert client.post(f"/api/tasks/{task_id}/arbitrate", json=body).status_code == 401

    wrong = client.post(
        f"/api/tasks/{task_id}/arbitrate",
        json=body,
        headers={"X-Arbiter-Token": "tok-a"},
    )
    assert wrong.status_code == 401

    ok = client.post(
        f"/api/tasks/{task_id}/arbitrate",
        json=body,
        headers={"X-Arbiter-Token": "arb-c"},
    )
    assert ok.status_code == 200
    assert ok.json()["task_status"] == "arbitrated"


def test_missing_token_returns_401_before_body_validation(api_mod, store_mod, tmp_path):
    """鉴权必须先于请求体校验：否则无 token 会先返回 422（误导运维 + 暴露字段结构）。"""
    client, _ = _client(api_mod, store_mod, tmp_path, idx=7)
    response = client.post("/api/tasks/T-20261225-000007/records", json={"annotator": "A"})

    assert response.status_code == 401
    assert "token" in response.json()["detail"]


def test_health_reports_auth_required(api_mod, store_mod, tmp_path):
    client, _ = _client(api_mod, store_mod, tmp_path, auth=True, idx=9)
    assert client.get("/api/health").json()["auth_required"] is True

    legacy, _ = _client(api_mod, store_mod, tmp_path, auth=False, idx=8)
    assert legacy.get("/api/health").json()["auth_required"] is False


def test_local_session_only_serves_loopback(api_mod, store_mod, tmp_path):
    """本机自动填 token：只对 loopback 生效，远端请求必须 403（否则可冒名提交）。"""
    from fastapi.testclient import TestClient

    db = tmp_path / "local.db"
    store = store_mod.Store(str(db))
    _task(store, 11)
    store.close()
    app = api_mod.create_app(str(db), auth_path=_auth_file(tmp_path))

    remote = TestClient(app)  # 默认 client host = testclient，非 loopback
    assert remote.get("/api/local-session").status_code == 403

    local = TestClient(app, client=("127.0.0.1", 50123))
    body = local.get("/api/local-session").json()
    assert body["enabled"] is True
    assert body["annotators"] == {"A": "tok-a", "B": "tok-b", "C": "tok-c"}
    assert body["arbiters"] == {"C": "arb-c"}

    legacy = TestClient(api_mod.create_app(str(db)), client=("127.0.0.1", 50124))
    assert legacy.get("/api/local-session").json()["enabled"] is False
    print("observed=local_session_remote_403_loopback_tokens_legacy_disabled")
