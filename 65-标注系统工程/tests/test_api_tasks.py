"""T4 RED — 标注台 API 验收用例（先红后绿）。

目标：让人工标注能真正跑起来——取任务、看原文、提交标签、跳过、看进度。
硬约束：blind=true 时响应不得含 objective_hint（SPEC C4）；提交的标签必须过 64 口径校验。
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

BASE = Path(__file__).resolve().parents[1]
# 生效口径实例（只读）：任务版本必须与之一致，否则提交被 409 拒绝
_SCHEMA_ACTIVE = BASE.parent / "64-模型训练体系" / "registry" / "label_schema_active.json"

# 64 契约 v1.2.0：人工标签（event_type / importance）rationale_required=true，必须带理由；
# direction 已降级为派生标签，人工提交会被 422 拒绝，故不再出现在 labels 里。
RATIONALE = {
    "event_type": "主体为美联储，工具为利率",
    "direction": "降息改善流动性预期",
    "importance": "50bp 属常规幅度",
}

#: v1.2.0 的 5 个标签：3 个定义标签（direction 为派生）+ 2 个派生 target。
SCHEMA_LABEL_NAMES = [
    "event_type",
    "direction",
    "importance",
    "target_risk_on_24h",
    "target_macro_24h",
]
#: 门禁 7 条（四基础 + 三条跨资产）
GATE_CHECK_NAMES = {
    "G-alpha",
    "G-agree",
    "G-quota",
    "G-leak",
    "G-target-coverage",
    "G-target-lift",
    "G-target-leak",
}


def _active_version() -> str:
    return json.loads(_SCHEMA_ACTIVE.read_text(encoding="utf-8"))["schema_version"]


def _seed_tasks(store_mod, db_path, count=2, version=None):
    version = version or _active_version()
    store = store_mod.Store(str(db_path))
    for i in range(1, count + 1):
        store.create_task(
            {
                "task_id": f"T-20261224-{i:06d}",
                "schema_id": "news_event_v1",
                "schema_version": version,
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
    # v1.2.0：event_type / direction / importance + 两个派生 target
    assert names == SCHEMA_LABEL_NAMES
    direction = next(label for label in body["labels"] if label["name"] == "direction")
    assert direction["values"] == ["positive", "negative", "neutral"]
    # direction 已降级为派生标签：来源不含任何人工资格
    assert "human_double" not in direction["label_source_allowed"]
    targets = {
        label["name"]: label for label in body["labels"] if label["name"].startswith("target_")
    }
    assert set(targets) == {"target_risk_on_24h", "target_macro_24h"}
    assert all(label["label_source_allowed"] == ["market_outcome"] for label in targets.values())
    assert body["units"]["target_risk_on_24h"] == "ratio"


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
            "labels": {"event_type": "monetary_policy", "importance": "4"},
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


def _record_payload(annotator="A", importance="4"):
    return {
        "annotator": annotator,
        "labels": {
            "event_type": "monetary_policy",
            "importance": importance,
        },
        "rationale": RATIONALE,
        "confidence": 0.9,
        "elapsed_ms": 1000,
    }


def test_arbiter_read_requires_matching_identity(api_mod, store_mod, tmp_path):
    from fastapi.testclient import TestClient

    db = tmp_path / "annotation.db"
    auth = tmp_path / "test-auth.json"
    auth.write_text(json.dumps({"annotators": {"A": "test-a"}, "arbiters": {"C": "test-c"}}))
    _seed_tasks(store_mod, db)
    with TestClient(api_mod.create_app(str(db), auth_path=str(auth))) as http:
        route = "/api/disagreements"
        assert http.get(route).status_code == 401
        assert http.get(route, headers={"X-Annotator-Token": "test-a"}).status_code == 401
        headers = {"X-Arbiter-Token": "test-c"}
        assert http.get(route, params={"arbiter": "A"}, headers=headers).status_code == 403
        assert http.get(route, params={"arbiter": "C"}, headers=headers).status_code == 200
        print("observed=arbiter_read_missing_401_annotator_401_mismatch_403_valid_200")


def test_old_schema_task_cannot_be_written(api_mod, store_mod, tmp_path):
    from fastapi.testclient import TestClient

    db = tmp_path / "annotation.db"
    _seed_tasks(store_mod, db, version="1.0.0")
    task = "T-20261224-000001"
    with TestClient(api_mod.create_app(str(db))) as http:
        response = http.post(f"/api/tasks/{task}/records", json=_record_payload())
    with sqlite3.connect(db) as conn:
        assert (
            response.status_code,
            conn.execute("SELECT COUNT(*) FROM records").fetchone()[0],
        ) == (409, 0)
    print("observed=old_schema_submit_409_no_record")


def test_batch_migration_previews_and_preserves_rows(store_mod, tmp_path):
    db = tmp_path / "annotation.db"
    _seed_tasks(store_mod, db, version="1.0.0")
    command = [sys.executable, str(BASE / "scripts/migrate_annotation_batch.py"), str(db)]
    with sqlite3.connect(db) as conn:
        unchanged = "SELECT task_id,item_json,assignments_json,status FROM tasks ORDER BY task_id"
        before = conn.execute(unchanged).fetchall()
        preview = subprocess.run(command, capture_output=True, text=True, check=True)
        assert json.loads(preview.stdout)["eligible"] == 2
        assert conn.execute("SELECT DISTINCT schema_version FROM tasks").fetchall() == [("1.0.0",)]
        conn.execute("UPDATE tasks SET status='assigned' WHERE task_id=?", (before[0][0],))
        conn.commit()
        apply = command + ["--apply", "--expect-count", "2"]
        assert subprocess.run(apply, capture_output=True).returncode != 0
        assert conn.execute("SELECT DISTINCT schema_version FROM tasks").fetchall() == [("1.0.0",)]
        conn.execute("UPDATE tasks SET status='pending'")
        conn.commit()
        subprocess.run(apply, capture_output=True, check=True)
        assert conn.execute(unchanged).fetchall() == before
        assert conn.execute("SELECT DISTINCT schema_version FROM tasks").fetchall() == [("1.2.0",)]


def test_browser_draft_restores_after_refresh(client):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        if not Path("/Applications/Google Chrome.app").exists():
            pytest.skip("本机 Chrome 未安装")
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page()
        failed_once = False

        def dispatch(route):
            nonlocal failed_once
            request = route.request
            if request.method == "POST" and not failed_once:
                failed_once = True
                route.fulfill(status=503, json={"detail": "测试失败后保留草稿"})
                return
            resp = client.request(
                request.method, request.url, content=request.post_data, headers=request.headers
            )
            route.fulfill(
                status=resp.status_code,
                content_type=resp.headers["content-type"],
                body=resp.content,
            )

        page.route("**/*", dispatch)
        page.goto("http://testserver/")
        # 进页会自动打开第一题，正文会出现两处同名文本；这里只点左侧列表项，避免歧义匹配
        row = page.locator("#sideList .item").filter(has_text="测试事件1：美联储宣布降息1个基点")
        reason = page.locator('textarea[data-why="event_type"]')
        row.click()
        page.get_by_role("button", name="monetary_policy", exact=True).click()
        reason.fill("本地草稿")
        page.reload()
        row.click()
        playwright.expect(reason).to_have_value("本地草稿", timeout=1500)
        playwright.expect(page.locator('.opt.on[data-name="event_type"]')).to_have_text(
            "monetary_policy"
        )
        page.locator("#annotator").select_option("B")
        row.click()
        playwright.expect(reason).to_have_value("")
        page.locator("#annotator").select_option("A")
        row.click()
        playwright.expect(reason).to_have_value("本地草稿")
        # v1.2.0：direction 为派生标签（只读），界面不再渲染其选项与理由输入框
        playwright.expect(page.locator('.opt[data-name="direction"]')).to_have_count(0)
        page.get_by_role("button", name="4", exact=True).click()
        page.locator('textarea[data-why="importance"]').fill("影响有限")
        submit = page.get_by_role("button", name="提交 (Enter)")
        submit.click()
        playwright.expect(page.locator("#toast")).to_contain_text("提交失败")
        page.reload()
        row.click()
        playwright.expect(reason).to_have_value("本地草稿")
        page.get_by_role("button", name="提交 (Enter)").click()
        playwright.expect(row).to_have_count(0)
        assert (
            page.evaluate(
                "Object.keys(localStorage).filter(k => k.startsWith('db65-draft:')).length"
            )
            == 0
        )
        # 按 data-tab 定位，不用可见文案：Tab 文案会被产品改动（如「进度看板 · 复盘」）
        page.locator('button.tab[data-tab="dashboard"]').click()
        playwright.expect(page.get_by_role("heading", name="进度看板")).to_be_visible()
        playwright.expect(page.get_by_text("1 / 6", exact=True)).to_be_visible()
        page.locator('.tab[data-tab="alpha"]').click()
        playwright.expect(page.get_by_role("heading", name="导出质量门禁")).to_be_visible()
        playwright.expect(page.get_by_role("heading", name="标签配额")).to_be_visible()
        playwright.expect(page.get_by_text("G-quota", exact=True)).to_be_visible()
        print(
            "observed=browser_draft_restored_identity_isolated_failure_retained_success_cleared_dashboard_1_of_6_quality_rendered"
        )
        browser.close()


def test_dashboard_distinguishes_tasks_assignments_and_disputes(client):
    task = "T-20261224-000001"
    assert client.get("/api/dashboard").json()["median_elapsed_ms"] is None
    assert client.post(f"/api/tasks/{task}/records", json=_record_payload()).status_code == 200
    initial = client.get("/api/dashboard").json()
    assert initial["completed_assignments"] == 1
    assert initial["double_done"] == 0
    assert (
        client.post(
            f"/api/tasks/{task}/records", json={**_record_payload("B", "2"), "elapsed_ms": 2000}
        ).status_code
        == 200
    )
    data = client.get("/api/dashboard").json()
    assert (data["tasks"], data["assignments"], data["completed_assignments"]) == (3, 6, 2)
    assert (data["double_done"], data["pending_arbitration"], data["median_elapsed_ms"]) == (
        1,
        1,
        1500,
    )
    assert task not in json.dumps(data)
    assert (
        client.post(
            f"/api/tasks/{task}/arbitrate",
            json={
                "arbiter": "C",
                "final_labels": _record_payload()["labels"],
                "reason": "核对范围",
                "rationale": RATIONALE,
            },
        ).status_code
        == 200
    )
    assert client.get("/api/dashboard").json()["pending_arbitration"] == 0
    print(
        "observed=dashboard_tasks_3_assignments_6_done_2_double_done_1_median_ms_1500_arbitration_1_to_0"
    )


def test_quality_is_read_only_projection_of_cli_gate(client, tmp_path):
    task = "T-20261224-000001"
    for name in ("A", "B"):
        assert (
            client.post(f"/api/tasks/{task}/records", json=_record_payload(name)).status_code == 200
        )
    response = client.get("/api/quality")
    assert response.status_code == 200
    data = response.json()
    assert {row["name"] for row in data["checks"]} == GATE_CHECK_NAMES
    assert not data["pass"] and data["gold_count"] == 1
    assert task not in response.text and "rationale" not in response.text
    cli = subprocess.run(
        [
            sys.executable,
            str(BASE / "scripts/annotate.py"),
            "--db",
            str(tmp_path / "annotation.db"),
            "audit",
        ],
        capture_output=True,
        text=True,
    )
    assert cli.returncode == 0
    assert "[audit] 总判定: FAIL" in cli.stdout and "[FAIL] G-leak" in cli.stdout
    assert next(row for row in data["checks"] if row["name"] == "G-leak")["pass"] is False
    print("observed=quality_four_checks_gold_1_cli_and_api_leak_fail_without_task_detail")


def test_repeat_submission_preserves_first_record(client, store_mod, tmp_path):
    from fastapi.testclient import TestClient

    task_id = "T-20261224-000001"
    url = f"/api/tasks/{task_id}/records"
    with TestClient(client.app, raise_server_exceptions=False) as http:
        first = http.post(url, json=_record_payload())
        repeated = http.post(url, json=_record_payload(importance="2"))
    store = store_mod.Store(str(tmp_path / "annotation.db"))
    records = store.list_records(task_id)
    store.close()
    assert first.status_code == 200
    assert (repeated.status_code, len(records)) == (409, 1)
    assert records[0]["record_id"] == first.json()["record_id"]
    assert records[0]["labels"]["importance"] == "4"


def test_concurrent_submission_only_writes_once(api_mod, store_mod, tmp_path):
    from fastapi.testclient import TestClient

    task_id = "T-20261224-000001"
    db_path = tmp_path / "annotation.db"
    _seed_tasks(store_mod, db_path)
    apps = [api_mod.create_app(db_path=str(db_path)) for _ in range(2)]
    barrier = Barrier(2)

    def submit(app):
        with TestClient(app, raise_server_exceptions=False) as http:
            barrier.wait(timeout=5)
            return http.post(f"/api/tasks/{task_id}/records", json=_record_payload()).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = sorted(executor.map(submit, apps))

    store = store_mod.Store(str(db_path))
    count = len(store.list_records(task_id))
    store.close()
    assert (statuses, count) == ([200, 409], 1)


def test_failed_state_update_rolls_back_record_and_audit(client, store_mod, tmp_path):
    from fastapi.testclient import TestClient

    task_id = "T-20261224-000001"
    db_path = tmp_path / "annotation.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("""CREATE TRIGGER fail_status_update BEFORE UPDATE OF status ON tasks
               BEGIN SELECT RAISE(ABORT, 'test status update failure'); END""")
    finally:
        conn.close()
    with TestClient(client.app, raise_server_exceptions=False) as http:
        response = http.post(f"/api/tasks/{task_id}/records", json=_record_payload())
    store = store_mod.Store(str(db_path))
    try:
        assert response.status_code == 500
        assert store.list_records(task_id) == []
        assert store.get_task(task_id)["status"] == "pending"
        assert not any(entry["action"] == "add_record" for entry in store.list_audit())
    finally:
        store.close()


def test_personal_queue_filters_before_pagination(client):
    task_id = "T-20261224-000001"
    url = f"/api/tasks/{task_id}/records"
    assert client.post(url, json=_record_payload()).status_code == 200

    def queue(annotator, offset=0):
        return client.get(
            "/api/tasks", params={"annotator": annotator, "limit": 1, "offset": offset}
        ).json()

    first_page, second_page = queue("A"), queue("A", 1)
    assert (first_page["remaining"], first_page["total"], first_page["has_more"]) == (2, 3, True)
    assert first_page["tasks"][0]["task_id"] == "T-20261224-000002"
    assert second_page["tasks"][0]["task_id"] == "T-20261224-000003"
    assert second_page["has_more"] is False
    assert queue("B")["tasks"][0]["task_id"] == task_id
    detail = client.get(f"/api/tasks/{task_id}", params={"annotator": "A"}).json()
    assert detail["my_labels_done"] is True
    response = client.post(url, json=_record_payload("B"))
    assert response.status_code == 200
    assert response.json()["task_status"] == "labeled"
    assert queue("B")["remaining"] == 2


def test_submit_record_rejects_missing_rationale(client):
    """I-01：rationale_required=true 的标签缺理由 → 422，且错误信息点名标签。"""
    resp = client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"event_type": "monetary_policy", "importance": "4"},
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
            "labels": {"event_type": "monetary_policy", "importance": "4"},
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
            "labels": {"event_type": "monetary_policy", "importance": "9"},
            "rationale": RATIONALE,
            "confidence": 0.9,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        },
    )
    assert resp.status_code == 422
    assert "importance" in json.dumps(resp.json(), ensure_ascii=False)


def test_submit_record_rejects_missing_mandatory(client):
    resp = client.post(
        "/api/tasks/T-20261224-000001/records",
        json={
            "annotator": "A",
            "labels": {"event_type": "monetary_policy"},
            "rationale": RATIONALE,
            "confidence": 0.5,
            "elapsed_ms": 1000,
            "label_source": "human_double",
        },
    )
    assert resp.status_code == 422
    assert "importance" in json.dumps(resp.json(), ensure_ascii=False)


def test_task_becomes_labeled_after_both_annotators(client):
    payload = {
        "labels": {"event_type": "monetary_policy", "importance": "3"},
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
            "labels": {"event_type": "monetary_policy", "importance": "4"},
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
                "schema_version": _active_version(),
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

    labels = {"event_type": "monetary_policy", "importance": "4"}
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
