"""G7 验收用例：任务列表分页（1,500 条任务不能只给前 100 条）。"""

from __future__ import annotations

TOTAL = 250


def _seed(store_mod, tmp_path, total=TOTAL):
    db = tmp_path / "page.db"
    store = store_mod.Store(str(db))
    for index in range(1, total + 1):
        store.create_task(
            {
                "task_id": f"T-20261225-{index:06d}",
                "schema_id": "news_event_v1",
                "schema_version": "1.1.0",
                "item": {
                    "item_id": f"e{index}",
                    "source": "29.event_samples",
                    "text": f"事件{index}",
                    "context": {
                        "event_type_hint": "monetary_policy",
                        "split": "train",
                        "as_of": "2024-05-01T00:00:00",
                    },
                },
                "assignments": ["A", "B"],
                "blind": True,
                "status": "pending",
                "created_at": "2026-12-25T00:00:00+08:00",
            }
        )
    store.close()
    return str(db)


def _client(api_mod, store_mod, tmp_path):
    from fastapi.testclient import TestClient

    return TestClient(api_mod.create_app(_seed(store_mod, tmp_path)))


def test_first_page_has_limit_and_more_flag(api_mod, store_mod, tmp_path):
    client = _client(api_mod, store_mod, tmp_path)
    data = client.get("/api/tasks", params={"annotator": "A", "limit": 100, "offset": 0}).json()

    assert len(data["tasks"]) == 100
    assert data["has_more"] is True
    assert data["remaining"] == TOTAL  # remaining 仍是未标总数
    assert data["offset"] == 0


def test_second_page_continues_without_overlap(api_mod, store_mod, tmp_path):
    client = _client(api_mod, store_mod, tmp_path)
    first = client.get("/api/tasks", params={"annotator": "A", "limit": 100, "offset": 0}).json()
    second = client.get("/api/tasks", params={"annotator": "A", "limit": 100, "offset": 100}).json()

    assert len(second["tasks"]) == 100
    assert second["has_more"] is True
    first_ids = {item["task_id"] for item in first["tasks"]}
    second_ids = {item["task_id"] for item in second["tasks"]}
    assert not (first_ids & second_ids)


def test_last_page_stops_without_more(api_mod, store_mod, tmp_path):
    client = _client(api_mod, store_mod, tmp_path)
    data = client.get("/api/tasks", params={"annotator": "A", "limit": 100, "offset": 200}).json()

    assert len(data["tasks"]) == 50
    assert data["has_more"] is False


def test_offset_beyond_total_returns_empty(api_mod, store_mod, tmp_path):
    client = _client(api_mod, store_mod, tmp_path)
    data = client.get("/api/tasks", params={"annotator": "A", "limit": 100, "offset": 300}).json()

    assert data["tasks"] == []
    assert data["has_more"] is False
    assert data["remaining"] == TOTAL


def test_pages_cover_all_tasks(api_mod, store_mod, tmp_path):
    """按前端翻页逻辑走完全程，必须覆盖全部 250 条且不重复。"""
    client = _client(api_mod, store_mod, tmp_path)
    seen: list[str] = []
    offset = 0
    while True:
        page = client.get(
            "/api/tasks", params={"annotator": "A", "limit": 100, "offset": offset}
        ).json()
        seen.extend(item["task_id"] for item in page["tasks"])
        if not page["has_more"]:
            break
        offset += 100

    assert len(seen) == TOTAL
    assert len(set(seen)) == TOTAL
