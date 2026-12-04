"""RED: macro_calendar_source — 从 19 DAL mm_events 读未来宏观日程。

SPEC: docs/SPEC-29宏观事件链路打通与三阶段验证-v0.1.md §4.1 A1
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from event_driven.macro_calendar_source import (
    MacroCalendarSource,
    canonical_release_type,
    hours_to_release,
)

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)


def _mk_db(path: Path, rows: list[tuple]) -> None:
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE mm_events (
            event_id TEXT PRIMARY KEY, event_time INTEGER NOT NULL,
            event_type TEXT, subtype TEXT, source TEXT, title TEXT,
            symbols TEXT, confidence REAL, quality TEXT)""")
    conn.executemany("INSERT OR REPLACE INTO mm_events VALUES (?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


def _epoch(dt: datetime) -> int:
    return int(dt.timestamp())


class TestCanonicalType:
    def test_ppi_legacy_macro_other_is_normalised(self):
        # D-c：BLS 采集器把 PPI 标成 type=macro_other/subtype=ppi，读取侧必须归一
        assert canonical_release_type("macro_other", "ppi", "") == "ppi"

    def test_cpi_and_nfp(self):
        assert canonical_release_type("cpi", "cpi", "") == "cpi"
        assert canonical_release_type("nfp", "employment_situation", "") == "nfp"

    def test_fomc_and_unknown(self):
        assert canonical_release_type("fomc", "", "") == "fomc"
        assert canonical_release_type("crypto_specific", "", "") is None


class TestActualRead:
    """事后重定价需要 actual：mm_events 新增 actual 列后读取侧必须透出。"""

    def _mk_db_with_actual(self, path: Path, rows: list[tuple]) -> None:
        conn = sqlite3.connect(path)
        conn.execute("""CREATE TABLE mm_events (
                event_id TEXT PRIMARY KEY, event_time INTEGER NOT NULL,
                event_type TEXT, subtype TEXT, source TEXT, title TEXT,
                symbols TEXT, confidence REAL, quality TEXT,
                expected REAL, previous REAL, actual REAL)""")
        conn.executemany("INSERT OR REPLACE INTO mm_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.commit()
        conn.close()

    def test_released_event_exposes_actual(self, tmp_path):
        db = tmp_path / "core.db"
        released = NOW - timedelta(minutes=30)
        self._mk_db_with_actual(
            db,
            [
                (
                    "nfp.today",
                    _epoch(released),
                    "nfp",
                    "employment_situation",
                    "macro_calendar",
                    "Employment Situation",
                    "[]",
                    1.0,
                    "A",
                    92.0,
                    165.0,
                    200.0,
                )
            ],
        )
        src = MacroCalendarSource(db_path=db)
        latest = src.latest_release("nfp", NOW)
        assert latest is not None
        assert latest.actual == 200.0
        assert latest.expected == 92.0

    def test_old_schema_without_actual_is_none(self, tmp_path):
        db = tmp_path / "core.db"
        _mk_db(
            db,
            [
                (
                    "cpi.old",
                    _epoch(NOW - timedelta(days=1)),
                    "cpi",
                    "cpi",
                    "macro_calendar",
                    "CPI",
                    "[]",
                    1.0,
                    "A",
                )
            ],
        )
        src = MacroCalendarSource(db_path=db)
        latest = src.latest_release("cpi", NOW)
        assert latest is not None and latest.actual is None


class TestUpcoming:
    def test_reads_future_schedule_from_dal(self, tmp_path):
        db = tmp_path / "core.db"
        release = NOW + timedelta(hours=3, minutes=12)
        _mk_db(
            db,
            [
                (
                    "us.cpi.1",
                    _epoch(release),
                    "cpi",
                    "cpi",
                    "macro_calendar",
                    "Consumer Price Index for November 2026",
                    "[]",
                    1.0,
                    "A",
                ),
                # 已过去的历史事件不得进入 upcoming
                (
                    "us.cpi.0",
                    _epoch(NOW - timedelta(days=30)),
                    "cpi",
                    "cpi",
                    "macro_calendar",
                    "old",
                    "[]",
                    1.0,
                    "A",
                ),
            ],
        )
        src = MacroCalendarSource(db_path=db)
        upcoming = src.upcoming(NOW)
        assert len(upcoming) == 1
        item = upcoming[0]
        assert item.event_type == "cpi"
        assert item.release_at == release
        assert item.event_id == "us.cpi.1"
        # consensus 留空是现状：不得编造预期值
        assert item.expected is None

    def test_hours_to_release(self):
        release = NOW + timedelta(hours=3, minutes=12)
        assert hours_to_release(release, NOW) == pytest.approx(3.2, abs=1e-6)

    def test_next_release_filters_type(self, tmp_path):
        db = tmp_path / "core.db"
        _mk_db(
            db,
            [
                (
                    "nfp",
                    _epoch(NOW + timedelta(days=2)),
                    "nfp",
                    "employment_situation",
                    "macro_calendar",
                    "nfp",
                    "[]",
                    1.0,
                    "A",
                ),
                (
                    "cpi",
                    _epoch(NOW + timedelta(hours=5)),
                    "cpi",
                    "cpi",
                    "macro_calendar",
                    "cpi",
                    "[]",
                    1.0,
                    "A",
                ),
            ],
        )
        src = MacroCalendarSource(db_path=db)
        nxt = src.next_release("cpi", NOW)
        assert nxt is not None and nxt.event_id == "cpi"

    def test_missing_db_is_fail_open(self, tmp_path):
        src = MacroCalendarSource(db_path=tmp_path / "absent.db")
        assert src.upcoming(NOW) == []
        assert src.next_release("cpi", NOW) is None
        assert src.degraded is True

    def test_provider_injection(self):
        release = NOW + timedelta(hours=1)
        src = MacroCalendarSource(
            provider=lambda: [
                {
                    "event_id": "x",
                    "event_time": release.isoformat(),
                    "event_type": "macro_other",
                    "subtype": "ppi",
                    "title": "Producer Price Index",
                }
            ]
        )
        items = src.upcoming(NOW)
        assert len(items) == 1 and items[0].event_type == "ppi"
