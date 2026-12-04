# -*- coding: utf-8 -*-
"""auction 日历派生测试：mm_metrics(treasury_auction) → mm_events 事件行。

设计约束：
  * 派生行 source='treasury'，与官方日历行 source='official_calendar' 一样，
    不被 sync 的窗口 DELETE 重建抹掉（sync 只重建 JSONL 白名单来源行）；
  * 同日多场拍卖合并为一条日历行（日历粒度=日，数值由 29 域从 mm_metrics 取）；
  * 幂等 INSERT OR REPLACE；无 mm_metrics 表时 FAIL-OPEN 返回 0。
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sync = _load("sync_events_to_dal")


def _mk_db(db: Path) -> None:
    conn = sqlite3.connect(db)
    conn.execute(sync._DDL)
    conn.execute("""CREATE TABLE IF NOT EXISTS mm_metrics (
            source TEXT, sub_category TEXT, metric_name TEXT,
            metric_value REAL, timestamp INTEGER,
            PRIMARY KEY (source, sub_category, metric_name, timestamp))""")
    conn.commit()
    conn.close()


def _auction_rows(day: str, hours: list[int]) -> list[tuple]:
    """同日 hours 时刻的 tail_bp 行（每场拍卖一行）。"""
    base = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
    return [
        (
            "treasury",
            "treasury_auction",
            "tail_bp",
            2.5,
            int((base + timedelta(hours=h)).timestamp()),
        )
        for h in hours
    ]


def _put_metrics(db: Path, rows: list[tuple]) -> None:
    conn = sqlite3.connect(db)
    conn.executemany("INSERT OR REPLACE INTO mm_metrics VALUES (?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()


def test_derive_groups_same_day_auctions_into_one_row(tmp_path):
    db = tmp_path / "core.db"
    _mk_db(db)
    _put_metrics(
        db,
        _auction_rows("2026-12-03", [16, 17, 18])  # 同日 3 场
        + _auction_rows("2026-12-04", [17]),  # 次日 1 场
    )
    conn = sqlite3.connect(db)
    try:
        n = sync.derive_auction_events(conn)
        assert n == 2  # 同日合并 → 2 条日历行
        rows = conn.execute(
            "SELECT event_id, event_type, source, event_time FROM mm_events ORDER BY event_time"
        ).fetchall()
        assert [r[0] for r in rows] == ["auction:2026-12-03", "auction:2026-12-04"]
        assert all(r[1] == "auction" and r[2] == "treasury" for r in rows)
        # event_time 取当日最后一场收盘时刻
        last_ts = int(datetime(2026, 12, 3, 18, tzinfo=timezone.utc).timestamp())
        assert rows[0][3] == last_ts
    finally:
        conn.close()


def test_derive_is_idempotent(tmp_path):
    db = tmp_path / "core.db"
    _mk_db(db)
    _put_metrics(db, _auction_rows("2026-12-03", [17]))
    conn = sqlite3.connect(db)
    try:
        sync.derive_auction_events(conn)
        sync.derive_auction_events(conn)
        n = conn.execute("SELECT COUNT(*) FROM mm_events WHERE event_type='auction'").fetchone()[0]
        assert n == 1
    finally:
        conn.close()


def test_derive_without_metrics_table_fails_open(tmp_path):
    db = tmp_path / "core.db"
    conn = sqlite3.connect(db)  # 无 mm_metrics 表
    try:
        conn.execute(sync._DDL)
        assert sync.derive_auction_events(conn) == 0
    finally:
        conn.close()


def test_sync_window_delete_preserves_derived_and_official_rows(tmp_path):
    """sync 窗口重建只删 JSONL 白名单来源行；treasury/official_calendar 行存活。"""
    db = tmp_path / "core.db"
    _mk_db(db)
    now = datetime.now(timezone.utc)
    ts = int(now.timestamp())
    conn = sqlite3.connect(db)
    conn.executemany(
        "INSERT INTO mm_events (event_id, event_time, event_type, subtype, source, title,"
        " symbols, confidence, quality) VALUES (?, ?, ?, ?, ?, ?, '', NULL, '')",
        [
            ("auction:old", ts, "auction", "", "treasury", "US Treasury Auction"),
            ("boj:old", ts, "boj", "", "official_calendar", "BOJ MPM"),
            ("nfp:old", ts, "nfp", "", "macro_calendar", "Employment Situation"),
        ],
    )
    conn.commit()
    conn.close()
    events = tmp_path / "events.jsonl"
    events.write_text(
        json.dumps(
            {
                "event_id": "nfp.new",
                "type": "nfp",
                "subtype": "employment_situation",
                "event_time": now.isoformat(),
                "source": "macro_calendar",
                "title": "Employment Situation",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    result = sync.sync(events_path=events, dst_db=db)
    assert result["ok"] is True
    conn = sqlite3.connect(db)
    try:
        ids = {r[0] for r in conn.execute("SELECT event_id FROM mm_events").fetchall()}
    finally:
        conn.close()
    assert "auction:old" in ids  # 派生行不被窗口 DELETE 抹掉
    assert "boj:old" in ids  # 官方日历行存活
    assert "nfp:old" not in ids  # JSONL 来源行被窗口重建替换
    assert "nfp.new" in ids


def test_sync_auto_derives_auction_rows_in_window(tmp_path):
    """sync 末尾自动派生窗口内 auction 行（无需独立调用）。"""
    db = tmp_path / "core.db"
    _mk_db(db)
    now = datetime.now(timezone.utc)
    _put_metrics(db, _auction_rows(now.date().isoformat(), [17]))
    events = tmp_path / "events.jsonl"
    events.write_text("", encoding="utf-8")
    result = sync.sync(events_path=events, dst_db=db)
    assert result["ok"] is True
    assert result.get("auction_derived", 0) >= 1
    conn = sqlite3.connect(db)
    try:
        row = conn.execute("SELECT event_id FROM mm_events WHERE event_type='auction'").fetchone()
        assert row is not None
    finally:
        conn.close()
