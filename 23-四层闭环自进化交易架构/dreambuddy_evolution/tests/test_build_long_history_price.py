"""P0-3 长历史价格构建（去重/连续性）+ 增量刷新单测。"""

import json
from datetime import datetime, timedelta, timezone

from dreambuddy_evolution.scripts.build_long_history_price import (
    append_latest_closes,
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


def _kline(open_ms: int, close: float, interval_ms: int = 3_600_000):
    """构造 Binance kline 最小行：[open_time, o, h, l, c, v, close_time, ...]."""
    return [
        open_ms,
        str(close),
        str(close),
        str(close),
        str(close),
        "0",
        open_ms + interval_ms - 1,
        "0",
        0,
        "0",
        "0",
        "0",
    ]


def test_append_latest_closes_appends_only_new_and_dedupes(tmp_path):
    """增量刷新：只追加最后时间戳之后的新 K 线，幂等去重，保持升序."""
    out = tmp_path / "btc_closes_1h_long.json"
    t0 = int(T0.timestamp() * 1000)
    out.write_text(json.dumps([1.0, 2.0]))  # 对应 open=T0 与 T0+1h

    pages = {
        t0
        + 2
        * 3600_000: [
            _kline(t0 + 2 * 3600_000, 3.0),
            _kline(t0 + 3 * 3600_000, 4.0),
        ],
        t0 + 4 * 3600_000: [],
    }
    calls: list[int] = []

    def fake_fetch(symbol, interval, start, limit=1000):
        calls.append(start)
        return pages.get(start, [])

    report = append_latest_closes(
        str(out),
        end_ms=t0 + 3600_000,
        fetcher=fake_fetch,
        now_ms=t0 + 10 * 3600_000,
    )

    assert json.loads(out.read_text()) == [1.0, 2.0, 3.0, 4.0]
    assert report["appended"] == 2
    assert report["count"] == 4
    assert calls == [t0 + 2 * 3600_000, t0 + 4 * 3600_000]

    # 幂等：再次刷新（无新数据）不得改变文件
    again = append_latest_closes(
        str(out),
        fetcher=fake_fetch,
        now_ms=t0 + 10 * 3600_000,
    )
    assert again["appended"] == 0
    assert json.loads(out.read_text()) == [1.0, 2.0, 3.0, 4.0]


def test_append_latest_closes_drops_unclosed_candle(tmp_path):
    """未收盘的最后一根 K 线不得写入，避免"假滚动"引入未来数据."""
    out = tmp_path / "closes.json"
    t0 = int(T0.timestamp() * 1000)
    out.write_text(json.dumps([1.0]))

    def fake_fetch(symbol, interval, start, limit=1000):
        if start == t0 + 3600_000:
            return [_kline(t0 + 3600_000, 2.0)]
        return []

    report = append_latest_closes(
        str(out),
        end_ms=t0,
        fetcher=fake_fetch,
        now_ms=t0 + 3600_000 + 1800_000,  # K 线尚未收盘
    )
    assert report["appended"] == 0
    assert json.loads(out.read_text()) == [1.0]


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
