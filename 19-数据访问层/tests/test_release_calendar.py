# -*- coding: utf-8 -*-
"""mm_metric_release_calendar（PIT 发布日历）DDL + 幂等写入测试。

契约（Task 4 / AC-5）：
  - 主键 (sub_category, metric_name, timestamp)，与 mm_metrics.timestamp 一一对应；
  - upsert 只写新增/变更行，重复执行 0 增量（幂等）；
  - release_ts 语义为「该观测首次可用的时刻」，vintage 为版本标识。
"""

from __future__ import annotations

import sqlite3

import pytest

from dreambuddy_dal.implementations.sqlite_unified.vintage import (
    RELEASE_CALENDAR_TABLE,
    ensure_release_calendar_table,
    upsert_release_calendar,
)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    ensure_release_calendar_table(c)
    yield c
    c.close()


def _row(ts: int, rel: int, vintage: str = "CPIAUCSL@2026-11-10", basis: str = "alfred_vintage"):
    return ("CPIAUCSL", "value", ts, rel, vintage, basis)


def test_ensure_is_idempotent(conn):
    ensure_release_calendar_table(conn)
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({RELEASE_CALENDAR_TABLE})")]
    assert cols == ["sub_category", "metric_name", "timestamp", "release_ts", "vintage", "basis"]


def test_upsert_inserts_then_skips_unchanged(conn):
    rows = [_row(1000, 2000), _row(3000, 4000)]
    first = upsert_release_calendar(conn, rows)
    assert first == {"inserted": 2, "updated": 0, "unchanged": 0}

    second = upsert_release_calendar(conn, rows)
    assert second == {"inserted": 0, "updated": 0, "unchanged": 2}

    n = conn.execute(f"SELECT COUNT(*) FROM {RELEASE_CALENDAR_TABLE}").fetchone()[0]
    assert n == 2


def test_upsert_updates_changed_release(conn):
    upsert_release_calendar(conn, [_row(1000, 2000)])
    changed = upsert_release_calendar(conn, [_row(1000, 2500, vintage="CPIAUCSL@2026-12-01")])
    assert changed == {"inserted": 0, "updated": 1, "unchanged": 0}

    got = conn.execute(
        f"SELECT release_ts, vintage FROM {RELEASE_CALENDAR_TABLE} WHERE timestamp = 1000"
    ).fetchone()
    assert got == (2500, "CPIAUCSL@2026-12-01")
