# -*- coding: utf-8 -*-
"""mm_events actual/surprise 回写测试：ForexFactory 指标 → 日历行的公布值与预期差。

纪律：actual 只按「同 UTC 日期 + 指标」匹配；缺数据保持 NULL，禁止编造。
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


def test_sync_preserves_expected_when_jsonl_lacks_consensus(tmp_path, monkeypatch):
    """发布后重跑 sync：JSONL 无 consensus 时不得抹掉窗口内已有 expected。"""
    monkeypatch.setattr(sync, "CONSENSUS_PATH", tmp_path / "absent.json")
    event_time = _today_noon_utc()
    events = tmp_path / "events.jsonl"
    db = tmp_path / "core.db"
    _write_events(events, event_time, expected=92.0)
    sync.sync(events_path=events, dst_db=db)

    _write_events(events, event_time, expected=None)
    sync.sync(events_path=events, dst_db=db)

    conn = sqlite3.connect(db)
    try:
        expected, previous = conn.execute(
            "SELECT expected, previous FROM mm_events WHERE event_id='nfp.today'"
        ).fetchone()
    finally:
        conn.close()
    assert expected == 92.0
    assert previous == 165.0


def test_consensus_matches_as_of_nearest_event(tmp_path, monkeypatch):
    """consensus 按 as_of 最近匹配：发布当日行也能拿到预期，且不写到远期事件。"""
    event_time = _today_noon_utc()
    later = event_time + timedelta(days=35)
    events = tmp_path / "events.jsonl"
    rows = []
    for event_id, moment in (("nfp.today", event_time), ("nfp.later", later)):
        rows.append(
            {
                "event_id": event_id,
                "type": "nfp",
                "subtype": "employment_situation",
                "symbols": ["US500"],
                "event_time": moment.isoformat(),
                "available_at": moment.isoformat(),
                "source": "macro_calendar",
                "title": "Employment Situation",
                "confidence": 1.0,
                "quality": "A",
                "expected": None,
                "previous": None,
            }
        )
    events.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
    )
    consensus = tmp_path / "consensus.json"
    consensus.write_text(
        json.dumps(
            {
                "as_of": (event_time - timedelta(hours=6)).isoformat(),
                "events": {"nfp": {"expected": 92.0, "previous": 165.0}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sync, "CONSENSUS_PATH", consensus)
    db = tmp_path / "core.db"

    sync.sync(events_path=events, dst_db=db)

    conn = sqlite3.connect(db)
    try:
        today_expected = conn.execute(
            "SELECT expected FROM mm_events WHERE event_id='nfp.today'"
        ).fetchone()[0]
        later_expected = conn.execute(
            "SELECT expected FROM mm_events WHERE event_id='nfp.later'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert today_expected == 92.0
    assert later_expected is None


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
