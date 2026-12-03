"""news 历史回填：PIT、写入边界与幂等性测试。"""

import sqlite3

import pytest

from dreambuddy_evolution.scripts.news_backfill_dryrun import (
    HOUR_S,
    build_news_count_rows,
    write_news_count_rows,
)


def _make_db(path):
    con = sqlite3.connect(path)
    con.execute("""
        CREATE TABLE mm_metrics (
            source TEXT NOT NULL,
            sub_category TEXT NOT NULL,
            metric_name TEXT NOT NULL,
            metric_value REAL,
            timestamp INTEGER NOT NULL,
            PRIMARY KEY (source, sub_category, metric_name, timestamp)
        )
        """)
    con.commit()
    con.close()


def test_build_rows_uses_publish_time_rolling_24h():
    t0 = 1_800_000_000 // HOUR_S * HOUR_S
    by_id = {1: t0 * 1000, 2: (t0 + HOUR_S) * 1000, 3: (t0 + 25 * HOUR_S) * 1000}

    rows = build_news_count_rows(by_id, write_before_s=t0 + 26 * HOUR_S)
    values = {row[4]: row[3] for row in rows}

    assert values[t0] == 1.0
    assert values[t0 + HOUR_S] == 2.0
    # (t0, t0+24h]：t0 已移出窗口，t0+1h 仍在窗口内。
    assert values[t0 + 24 * HOUR_S] == 1.0
    # t0+25h 时 t0+1h 也恰好移出左开窗口，仅余新发布的一条。
    assert values[t0 + 25 * HOUR_S] == 1.0


def test_build_rows_never_emits_cutoff_or_later_news():
    t0 = 1_800_000_000 // HOUR_S * HOUR_S
    cutoff = t0 + 2 * HOUR_S
    by_id = {1: t0 * 1000, 2: cutoff * 1000, 3: (cutoff + HOUR_S) * 1000}

    rows = build_news_count_rows(by_id, write_before_s=cutoff)

    assert rows
    assert max(row[4] for row in rows) < cutoff
    assert all(row[3] == 1.0 for row in rows)


def test_write_is_idempotent_and_preserves_live_rows(tmp_path):
    db = tmp_path / "core.db"
    _make_db(db)
    t0 = 1_800_000_000 // HOUR_S * HOUR_S
    cutoff = t0 + 3 * HOUR_S
    live_ts = cutoff + HOUR_S
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO mm_metrics VALUES ('social_volume','social_volume','news_count_24h',999,?)",
        (live_ts,),
    )
    con.commit()
    con.close()
    rows = build_news_count_rows({1: t0 * 1000, 2: (t0 + HOUR_S) * 1000}, cutoff)

    first = write_news_count_rows(str(db), rows, write_before_s=cutoff)
    second = write_news_count_rows(str(db), rows, write_before_s=cutoff)

    con = sqlite3.connect(db)
    stored = con.execute(
        "SELECT timestamp, metric_value FROM mm_metrics "
        "WHERE source='social_volume' AND metric_name='news_count_24h'"
    ).fetchall()
    con.close()
    assert first["rows"] == second["rows"] == len(rows)
    assert first["integrity_check"] == "skipped_hot_db"
    assert first["verified_samples"] == second["verified_samples"] > 0
    assert len(stored) == len(rows) + 1
    assert dict(stored)[live_ts] == 999.0


def test_write_rejects_rows_at_or_after_cutoff(tmp_path):
    db = tmp_path / "core.db"
    _make_db(db)
    cutoff = 1_800_000_000 // HOUR_S * HOUR_S
    rows = [("social_volume", "social_volume", "news_count_24h", 1.0, cutoff)]

    with pytest.raises(ValueError, match="write_before"):
        write_news_count_rows(str(db), rows, write_before_s=cutoff)

    con = sqlite3.connect(db)
    count = con.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0]
    con.close()
    assert count == 0
