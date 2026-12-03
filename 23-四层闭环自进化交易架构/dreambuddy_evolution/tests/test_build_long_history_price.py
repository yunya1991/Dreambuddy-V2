"""P0-3 长历史价格构建（去重/连续性）单测。"""

import json
from datetime import datetime, timedelta, timezone

from dreambuddy_evolution.scripts.build_long_history_price import (
    build_closes_from_csv,
    continuity_report,
    dedupe_sorted_ohlc,
)

T0 = datetime(2022, 1, 1, tzinfo=timezone.utc)


def test_dedupe_last_wins_and_sorted():
    rows = [
        {"timestamp": T0 + timedelta(hours=2), "close": 3.0},
        {"timestamp": T0, "close": 1.0},
        {"timestamp": T0 + timedelta(hours=1), "close": 2.0},
        {"timestamp": T0, "close": 1.5},  # 同 ts，后者覆盖
    ]
    out = dedupe_sorted_ohlc(rows)
    assert [r["timestamp"] for r in out] == [T0, T0 + timedelta(hours=1), T0 + timedelta(hours=2)]
    assert [r["close"] for r in out] == [1.5, 2.0, 3.0]


def test_continuity_report_detects_gap_and_dup():
    ts = [T0, T0 + timedelta(hours=1), T0 + timedelta(hours=1), T0 + timedelta(hours=5)]
    rep = continuity_report(ts, interval_hours=1)
    assert rep["count"] == 4
    assert rep["duplicates"] == 1
    assert rep["gaps"] == 1  # h1 → h5 断档


def test_build_from_csv_writes_closes_json(tmp_path):
    csv = tmp_path / "btc.csv"
    csv.write_text(
        "timestamp,open,high,low,close,volume\n"
        "2022-01-01 00:00:00+00:00,1,1,1,10,0\n"
        "2022-01-01 01:00:00+00:00,1,1,1,11,0\n"
        "2022-01-01 01:00:00+00:00,1,1,1,12,0\n"  # 重复 ts，后者覆盖
    )
    out = tmp_path / "closes.json"
    report = build_closes_from_csv(str(csv), str(out), interval_hours=1)

    assert json.loads(out.read_text()) == [10.0, 12.0]
    assert report["count"] == 2
    assert report["duplicates"] == 0  # 去重后序列本身无重复
