"""P2 RED — 复盘只读路由 `/api/review/targets`（SPEC-65-跨资产 §7）。

硬约束：
- 数据只读缓存产物 `cross-detail.jsonl`，路由内不重算（前端零重算）；
- blind 任务响应体不得出现 `target_`（含 item.target 派生结果存放位）；
- 无缓存时返回空态 + 复现命令，不显示 0 假装有数据。
"""

from __future__ import annotations

import json
from pathlib import Path

TASK_ID = "T-20261225-000001"


def _seed_task(store_mod, db_path: Path):
    store = store_mod.Store(str(db_path))
    store.create_task(
        {
            "task_id": TASK_ID,
            "schema_id": "news_event_v1",
            "schema_version": "1.2.0",
            "item": {
                "item_id": "e1",
                "source": "29.event_samples",
                "text": "非农就业超预期",
                "context": {
                    "event_type_hint": "macro_data",
                    "as_of": "2023-01-30T14:30:00Z",
                    "split": "train",
                },
                # P2 派生结果存放位：绝不能随任务下发（防盲标泄漏）
                "target": {"target_risk_on_24h": 0.0133, "neutral_tau": 0.001},
            },
            "assignments": ["A"],
            "blind": True,
            "status": "pending",
            "created_at": "2026-12-25T00:00:00+08:00",
        }
    )
    store.close()


def _write_detail(root: Path, rows=None) -> Path:
    folder = root / "calibration"
    folder.mkdir(parents=True, exist_ok=True)
    payload = (
        rows
        if rows is not None
        else [
            {
                "task_id": "CAL-0001",
                "as_of": "2023-01-30",
                "ts": "2023-01-30T14:30:00+00:00",
                "primary_window": "T0",
                "text": "非农就业超预期",
                "direction": "negative",
                "event_type": "macro_data",
                "reasoning": "紧缩预期升温，风险资产承压",
                "risk_on_T0": 0.0133,
                "macro_T0": 0.0025,
                "SPY_T0": 0.01,
                "UUP_T0": 0.004,
                "risk_on_T1": -0.002,
                "macro_T1": -0.001,
            },
            {
                "task_id": "CAL-0002",
                "as_of": "2023-01-31",
                "ts": "2023-01-31T21:00:00+00:00",
                "primary_window": "T1",
                "text": "FOMC 纪要偏鹰",
                "direction": "negative",
                "event_type": "monetary_policy",
                "reasoning": "利率higher for longer",
                "risk_on_T0": -0.004,
                "macro_T0": -0.003,
                "risk_on_T1": -0.009,
                "macro_T1": -0.006,
            },
        ]
    )
    path = folder / "cross-detail.jsonl"
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in payload) + "\n")
    return path


def _client(api_mod, db_path: Path, calibration_dir: Path):
    from fastapi.testclient import TestClient

    return TestClient(
        api_mod.create_app(db_path=str(db_path), calibration_dir=str(calibration_dir))
    )


def test_review_targets_returns_cached_events(api_mod, store_mod, tmp_path):
    db_path = tmp_path / "annotation.db"
    _seed_task(store_mod, db_path)
    detail = _write_detail(tmp_path)
    with _client(api_mod, db_path, detail.parent) as http:
        resp = http.get("/api/review/targets", params={"limit": 2})
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"].endswith("cross-detail.jsonl")
    assert body["count"] == 2
    first = body["items"][0]
    assert first["task_id"] == "CAL-0001"
    assert first["window"] == "T0"
    assert first["target_risk_on_24h"] == 0.0133
    assert first["target_macro_24h"] == 0.0025
    assert first["neutral_tau"] > 0
    assert first["derived_direction"] == "positive"  # 0.0133 > τ
    assert first["llm_direction"] == "negative"
    assert first["consistent"] is False
    # 篮子收益按窗口展开，前端不再自己拼键
    assert first["returns"]["T0"]["SPY"] == 0.01
    assert first["returns"]["T1"]["risk_on"] == -0.002
    # M2 六列口径随响应下发：只含 10 标的（复合口径不进资产表），语义/符号/同向由后端算
    assets = {asset["symbol"]: asset for asset in first["assets"]}
    assert len(assets) == 10
    assert "risk_on" not in assets and "macro" not in assets
    assert assets["SPY"]["semantic"].startswith("美股大盘")
    assert assets["SPY"]["aligned"] == "same"  # +0.01 × +1 > 0
    assert assets["UUP"]["sign"] == -1
    assert assets["UUP"]["aligned"] == "reverse"  # 美元上涨 → 对 positive 反向
    assert assets["USO"]["sign"] == 0 and assets["USO"]["aligned"] == "na"  # 不计分
    assert assets["TLT"]["aligned"] == "na"  # 该样本无 T0 收益 → 缺失，不填 0
    assert body["min_members"] == {"risk_on": 4, "macro": 3}
    print("observed=review_targets_cached_no_recompute")


def test_review_targets_respects_limit_offset(api_mod, store_mod, tmp_path):
    db_path = tmp_path / "annotation.db"
    _seed_task(store_mod, db_path)
    detail = _write_detail(tmp_path)
    with _client(api_mod, db_path, detail.parent) as http:
        page = http.get("/api/review/targets", params={"limit": 1, "offset": 1}).json()
    assert (page["count"], page["total"], page["offset"]) == (1, 2, 1)
    assert page["items"][0]["task_id"] == "CAL-0002"


def test_review_targets_empty_cache_gives_repro_command(api_mod, store_mod, tmp_path):
    db_path = tmp_path / "annotation.db"
    _seed_task(store_mod, db_path)
    empty = tmp_path / "calibration"
    empty.mkdir()
    with _client(api_mod, db_path, empty) as http:
        body = http.get("/api/review/targets").json()
    assert body["count"] == 0 and body["items"] == []
    assert body["source"] is None
    assert body["min_members"] == {"risk_on": 4, "macro": 3}  # 空态也要给降级阈值口径
    assert "calibrate.py cross" in body["hint"]


def test_index_html_not_cached_by_browser(api_mod, store_mod, tmp_path):
    """页面文案/结构改了必须立刻可见：HTML 响应禁止缓存。"""
    db_path = tmp_path / "annotation.db"
    _seed_task(store_mod, db_path)
    detail = _write_detail(tmp_path)
    with _client(api_mod, db_path, detail.parent) as http:
        resp = http.get("/")
    assert resp.status_code == 200
    assert "no-store" in resp.headers["cache-control"]


def test_blind_task_response_has_no_target(api_mod, store_mod, tmp_path):
    db_path = tmp_path / "annotation.db"
    _seed_task(store_mod, db_path)
    detail = _write_detail(tmp_path)
    with _client(api_mod, db_path, detail.parent) as http:
        resp = http.get("/api/tasks", params={"annotator": "A"})
    assert resp.status_code == 200
    assert "target_" not in resp.text
