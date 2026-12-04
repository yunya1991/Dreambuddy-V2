"""consensus 通路端到端：18 日程 JSONL → 19 sync(mm_events.expected) → 29 MacroCalendarSource。

纪律：无预期值保持 NULL；旧库无 expected/previous 列时查询回退且不伪造。
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from event_driven.macro_calendar_source import MacroCalendarSource

NOW = datetime.now(timezone.utc)
SYNC_SCRIPT = (
    Path(__file__).resolve().parents[2] / "19-数据访问层" / "scripts" / "sync_events_to_dal.py"
)


def _load_sync():
    spec = importlib.util.spec_from_file_location("sync_events_to_dal", SYNC_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _write_schedule(path: Path, *, expected=3.1, previous=3.0):
    row = {
        "event_id": "us.cpi.t1",
        "event_time": (NOW + timedelta(hours=3)).isoformat(),
        "type": "cpi",
        "subtype": "cpi",
        "source": "macro_calendar",
        "title": "Consumer Price Index",
    }
    if expected is not None:
        row["expected"] = expected
    if previous is not None:
        row["previous"] = previous
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")


class TestConsensusPipeline:
    def test_expected_flows_into_dal_and_back_to_29(self, tmp_path):
        schedule = tmp_path / "calendar_schedule.jsonl"
        _write_schedule(schedule, expected=3.1, previous=3.0)
        db = tmp_path / "core.db"

        sync = _load_sync()
        result = sync.sync(events_path=[schedule], dst_db=db)
        assert result["ok"] is True

        stored = (
            sqlite3.connect(db)
            .execute("SELECT expected, previous FROM mm_events WHERE event_id='us.cpi.t1'")
            .fetchone()
        )
        assert stored == (3.1, 3.0)

        items = MacroCalendarSource(db_path=db).upcoming(NOW)
        assert len(items) == 1
        assert items[0].expected == 3.1
        assert items[0].previous == 3.0

    def test_missing_consensus_stays_null(self, tmp_path):
        schedule = tmp_path / "calendar_schedule.jsonl"
        _write_schedule(schedule, expected=None, previous=None)
        db = tmp_path / "core.db"
        _load_sync().sync(events_path=[schedule], dst_db=db)
        items = MacroCalendarSource(db_path=db).upcoming(NOW)
        assert items[0].expected is None

    def test_legacy_db_without_consensus_columns(self, tmp_path):
        db = tmp_path / "legacy.db"
        conn = sqlite3.connect(db)
        conn.execute("""CREATE TABLE mm_events (
                event_id TEXT PRIMARY KEY, event_time INTEGER NOT NULL,
                event_type TEXT, subtype TEXT, source TEXT, title TEXT,
                symbols TEXT, confidence REAL, quality TEXT)""")
        conn.execute(
            "INSERT INTO mm_events VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "legacy.cpi",
                int((NOW + timedelta(hours=2)).timestamp()),
                "cpi",
                "cpi",
                "macro_calendar",
                "CPI",
                "",
                None,
                "",
            ),
        )
        conn.commit()
        conn.close()
        items = MacroCalendarSource(db_path=db).upcoming(NOW)
        assert len(items) == 1
        assert items[0].expected is None  # 回退而非报错/伪造


if not SYNC_SCRIPT.is_file():  # 防御：仓库结构变化时明确失败而非静默跳过
    pytest.fail(f"sync script missing: {SYNC_SCRIPT}")
