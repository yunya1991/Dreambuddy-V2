"""价格上下文契约测试：OHLC/均线/趋势/振幅、as_of 截断与缺口降级。"""

from __future__ import annotations

import sqlite3

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import price_context as PC

DAY = 86400
BASE_TS = 1700000000 - (1700000000 % DAY)  # 对齐到日边界


def _make_db(tmp_path, series: dict[str, list[tuple[int, float]]]):
    db = tmp_path / "panel.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (timestamp INTEGER NOT NULL, sub_category TEXT NOT NULL,"
        " metric_name TEXT NOT NULL, source TEXT NOT NULL, metric_value REAL,"
        " PRIMARY KEY (timestamp, sub_category, metric_name, source))"
    )
    row = []
    for metric, points in series.items():
        for offset, value in points:
            row.append((BASE_TS + offset * DAY, PC.LEADER_SUB_CATEGORY, metric, "test", value))
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", row)
    con.commit()
    con.close()
    return db


def _linear_ohlc(n: int = 80, start: float = 100.0):
    opens, highs, lows, closes = [], [], [], []
    for i in range(n):
        close = start + i
        opens.append((i, close - 1.0))
        highs.append((i, close + 2.0))
        lows.append((i, close - 2.0))
        closes.append((i, close))
    return {
        PC.METRIC_OPEN: opens,
        PC.METRIC_HIGH: highs,
        PC.METRIC_LOW: lows,
        PC.METRIC_CLOSE: closes,
    }


def test_ohlc_ma_trend_ret_atr(tmp_path):
    db = _make_db(tmp_path, _linear_ohlc(80))
    ctx = PC.load_price_context(db)

    assert ctx.n == 80
    assert ctx.has_ohlc is True
    assert ctx.as_of == BASE_TS + 79 * DAY
    # MA20 / MA60 为最近 N 日简单均值
    assert ctx.ma20[-1] == pytest.approx(np.mean(np.arange(160.0, 180.0)))
    assert ctx.ma60[-1] == pytest.approx(np.mean(np.arange(120.0, 180.0)))
    assert ctx.trend == PC.TREND_UP
    assert ctx.ma_slope == PC.SLOPE_UP
    # ret_20d = close_t / close_{t-20} - 1
    assert ctx.ret_20d == pytest.approx(179.0 / 159.0 - 1.0)
    # 线性样例每日 TR = high - low = 4
    assert ctx.atr_pct == pytest.approx(4.0 / 179.0)

    latest = ctx.latest()
    assert latest["close"] == pytest.approx(179.0)
    assert set(latest) == {
        "t",
        "open",
        "high",
        "low",
        "close",
        "ma20",
        "ma60",
        "regime",
        "trend",
        "ret_20d",
        "atr_pct",
        "ma_slope",
    }
    # 线性上行 → MA20 > MA60 → regime 应为 up（PIT 安全，仅供背景底纹）
    assert latest["regime"] == "up"


def test_as_of_truncation(tmp_path):
    db = _make_db(tmp_path, _linear_ohlc(80))
    cutoff = BASE_TS + 59 * DAY
    ctx = PC.load_price_context(db, as_of=cutoff)

    assert ctx.as_of == cutoff
    assert ctx.n == 60
    assert ctx.close[-1] == pytest.approx(159.0)
    assert all(t <= cutoff for t in ctx.timestamps)


def test_close_only_degrades(tmp_path):
    db = _make_db(tmp_path, {PC.METRIC_CLOSE: [(i, 100.0 + i) for i in range(80)]})
    ctx = PC.load_price_context(db)

    assert ctx.has_ohlc is False
    assert ctx.atr_pct is None
    assert ctx.trend == PC.TREND_UP
    assert ctx.latest()["open"] is None


def test_insufficient_history_is_honest(tmp_path):
    db = _make_db(tmp_path, {PC.METRIC_CLOSE: [(i, 100.0 + i) for i in range(10)]})
    ctx = PC.load_price_context(db)

    assert np.all(np.isnan(ctx.ma20))
    assert np.all(np.isnan(ctx.ma60))
    assert ctx.trend is None
    assert ctx.ma_slope is None
    assert ctx.ret_20d is None


def test_missing_db_returns_empty(tmp_path):
    ctx = PC.load_price_context(tmp_path / "absent.db")

    assert ctx.n == 0
    assert ctx.has_ohlc is False
    assert ctx.latest() is None
    assert PC.price_context_payload(ctx)["series"] == []


def test_payload_shape(tmp_path):
    db = _make_db(tmp_path, _linear_ohlc(30))
    ctx = PC.load_price_context(db)
    payload = PC.price_context_payload(ctx, max_points=10)

    assert payload["leader"] == PC.LEADER_SUB_CATEGORY
    assert payload["has_ohlc"] is True
    assert len(payload["series"]) == 10
    assert set(payload["series"][0]) == {
        "t",
        "open",
        "high",
        "low",
        "close",
        "ma20",
        "ma60",
        "regime",
    }
