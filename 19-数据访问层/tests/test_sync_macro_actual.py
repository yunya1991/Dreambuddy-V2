# -*- coding: utf-8 -*-
"""mm_events actual/surprise 回写测试：ForexFactory 指标 → 日历行的公布值与预期差。

纪律：actual 只按「同 UTC 日期 + 指标」匹配；缺数据保持 NULL，禁止编造。
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sync = _load("sync_events_to_dal")


def _today_noon_utc() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(hour=12, minute=0, second=0, microsecond=0)


def _write_events(path: Path, event_time: datetime, expected: float | None) -> None:
    row = {
        "event_id": "nfp.today",
        "type": "nfp",
        "subtype": "employment_situation",
        "symbols": ["US500"],
        "event_time": event_time.isoformat(),
        "available_at": event_time.isoformat(),
        "source": "macro_calendar",
        "title": "Employment Situation for November 2026",
        "confidence": 1.0,
        "quality": "A",
        "expected": expected,
        "previous": 165.0,
    }
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")


def _mk_metrics(db: Path, rows: list[tuple[str, float, int]]) -> None:
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE IF NOT EXISTS mm_metrics (
            source TEXT, sub_category TEXT, metric_name TEXT,
            metric_value REAL, timestamp INTEGER,
            PRIMARY KEY (source, sub_category, metric_name, timestamp))""")
    conn.executemany(
        "INSERT OR REPLACE INTO mm_metrics VALUES ('forexfactory', 'us_macro_calendar', ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()


def test_sync_writes_actual_and_surprise(tmp_path):
    event_time = _today_noon_utc()
    events = tmp_path / "events.jsonl"
    _write_events(events, event_time, expected=92.0)
    db = tmp_path / "core.db"
    ts = int(event_time.replace(hour=15).timestamp())
    _mk_metrics(db, [("us_nfp_actual", 200.0, ts), ("us_nfp_surprise", 108.0, ts)])

    result = sync.sync(events_path=events, dst_db=db)
    assert result["ok"] is True

    conn = sqlite3.connect(db)
    try:
        actual, surprise, expected = conn.execute(
            "SELECT actual, surprise, expected FROM mm_events WHERE event_id='nfp.today'"
        ).fetchone()
    finally:
        conn.close()
    assert actual == 200.0
    assert surprise == 108.0
    assert expected == 92.0


def test_sync_derives_surprise_from_expected_when_missing(tmp_path):
    event_time = _today_noon_utc()
    events = tmp_path / "events.jsonl"
    _write_events(events, event_time, expected=92.0)
    db = tmp_path / "core.db"
    ts = int(event_time.replace(hour=15).timestamp())
    _mk_metrics(db, [("us_nfp_actual", 200.0, ts)])

    sync.sync(events_path=events, dst_db=db)

    conn = sqlite3.connect(db)
    try:
        assert (
            conn.execute("SELECT surprise FROM mm_events WHERE event_id='nfp.today'").fetchone()[0]
            == 108.0
        )
    finally:
        conn.close()


def test_sync_without_metrics_table_keeps_actual_null(tmp_path):
    event_time = _today_noon_utc()
    events = tmp_path / "events.jsonl"
    _write_events(events, event_time, expected=92.0)
    db = tmp_path / "core.db"

    result = sync.sync(events_path=events, dst_db=db)
    assert result["ok"] is True

    conn = sqlite3.connect(db)
    try:
        assert (
            conn.execute("SELECT actual FROM mm_events WHERE event_id='nfp.today'").fetchone()[0]
            is None
        )
    finally:
        conn.close()
