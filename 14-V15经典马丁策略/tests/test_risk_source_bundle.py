"""swap / OKX 指数分源风险评估编排契约。"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

from martin_risk_evaluator import evaluate_risk_bundle  # noqa: E402

DAY_MS = 86_400_000
BASE_TS = 1_700_000_000_000


def _bar(ts: int, high: float, low: float, close: float) -> dict:
    return {"t": ts, "o": close, "h": high, "l": low, "c": close, "v": 1.0}


def _shallow_bars(n: int = 72) -> list[dict]:
    rows = []
    for i in range(n - 2):
        close = 300.0 + i * 3.0
        rows.append(_bar(BASE_TS + i * DAY_MS, close + 2, close - 2, close))
    ts = BASE_TS + (n - 2) * DAY_MS
    rows.append(_bar(ts, 538.51, 516.0, 520.0))
    rows.append(_bar(ts + DAY_MS, 521.0, 508.40, 510.18))
    return rows


def _qualified_bars(n: int = 130) -> list[dict]:
    rows = []
    for i in range(10):
        price = 150.0 + i
        rows.append(_bar(BASE_TS + i * DAY_MS, price + 1, price - 1, price))
    high_ts = BASE_TS + 10 * DAY_MS
    rows.append(_bar(high_ts, 200.0, 168.0, 180.0))
    for j in range(1, 21):
        price = 180.0 - 80.0 * j / 20.0
        rows.append(
            _bar(
                high_ts + j * DAY_MS,
                price + 2,
                100.0 if j == 20 else price - 2,
                price,
            )
        )
    low_ts = high_ts + 20 * DAY_MS
    for k in range(1, n - 30):
        rows.append(_bar(low_ts + k * DAY_MS, 152.0, 148.0, 150.0))
    return rows


def test_short_swap_uses_index_as_coherent_primary_source():
    swap = _shallow_bars(72)
    index = _qualified_bars(130)

    out = evaluate_risk_bundle(
        "PANW",
        daily_candles=swap,
        weekly_candles=[],
        index_daily_candles=index,
        index_weekly_candles=[],
        as_of_price=999.0,  # 必须被忽略：指数锚点不能与 swap 现价混算
        as_of_ms=index[-1]["t"] + DAY_MS,
    )

    assert out["anchor_status"] == "qualified"
    assert out["anchor_candle_source"] == "index_daily"
    assert out["range_source"] == "okx_index"
    assert out["candle_source_swap_bars"] == 72
    assert out["candle_source_index_bars"] == 130
    assert out["price"] == 150.0
    assert out["ratio"] == 0.5
    assert out["range_position_120d"] == 0.5
    assert "INDEX_PRICE_BASIS_DIFFERS_FROM_SWAP" in out["reason_codes"]


def _align_end(rows: list[dict], end_ts: int) -> list[dict]:
    shift = end_ts - rows[-1]["t"]
    return [{**row, "t": row["t"] + shift} for row in rows]


def _no_leg_bars(n: int = 200) -> list[dict]:
    rows = []
    for i in range(n - 2):
        close = 300.0 + i * 2.0
        rows.append(_bar(BASE_TS + i * DAY_MS, close + 2, close - 2, close))
    ts = BASE_TS + (n - 2) * DAY_MS
    rows.append(_bar(ts, 760.0, 735.0, 742.0))
    rows.append(_bar(ts + DAY_MS, 744.0, 724.0, 730.0))
    return rows


def test_qualified_swap_anchor_is_not_overridden_by_index_without_leg():
    swap = _qualified_bars(130)
    index = _align_end(_no_leg_bars(200), swap[-1]["t"])

    out = evaluate_risk_bundle(
        "DEMO",
        daily_candles=swap,
        weekly_candles=[],
        index_daily_candles=index,
        index_weekly_candles=[],
        as_of_price=150.0,
        as_of_ms=swap[-1]["t"] + DAY_MS,
    )

    assert out["anchor_status"] == "qualified"
    assert out["anchor_candle_source"] == "swap_daily"
    assert out["range_source"] == "swap"
    assert out["ratio"] == 0.5
    assert out["candle_source_index_bars"] == 200
    assert "INDEX_PRICE_BASIS_DIFFERS_FROM_SWAP" not in out["reason_codes"]
    assert out["source_reason_codes"]["index"]


def test_range_source_is_independent_from_selected_anchor_source():
    swap = _qualified_bars(80)  # 有合格腿，但不足 120 日区间窗口
    index = _align_end(_qualified_bars(160), swap[-1]["t"])

    out = evaluate_risk_bundle(
        "DEMO",
        daily_candles=swap,
        weekly_candles=[],
        index_daily_candles=index,
        index_weekly_candles=[],
        as_of_price=150.0,
        as_of_ms=swap[-1]["t"] + DAY_MS,
    )

    assert out["anchor_status"] == "qualified"
    assert out["anchor_candle_source"] == "swap_daily"
    assert out["range_source"] == "okx_index"
    assert out["range_window_bars_available"] == 120
    assert out["range_position_120d"] is not None
    assert "INDEX_PRICE_BASIS_DIFFERS_FROM_SWAP" in out["reason_codes"]


def test_index_anchor_can_be_selected_while_swap_range_remains_preferred():
    swap = _no_leg_bars(130)  # 120 日区间足够，但无合格腿
    index = _qualified_bars(130)

    out = evaluate_risk_bundle(
        "DEMO",
        daily_candles=swap,
        weekly_candles=[],
        index_daily_candles=index,
        index_weekly_candles=[],
        as_of_price=730.0,
        as_of_ms=index[-1]["t"] + DAY_MS,
    )

    assert out["anchor_status"] == "qualified"
    assert out["anchor_candle_source"] == "index_daily"
    assert out["range_source"] == "swap"
    assert out["price"] == 150.0
    assert "INDEX_PRICE_BASIS_DIFFERS_FROM_SWAP" in out["reason_codes"]


def test_swap_qualified_long_history_is_primary_when_index_absent():
    rows = _qualified_bars(180)
    out = evaluate_risk_bundle(
        "BTC",
        daily_candles=rows,
        weekly_candles=[],
        as_of_price=150.0,
        as_of_ms=rows[-1]["t"] + DAY_MS,
    )

    assert out["anchor_status"] == "qualified"
    assert out["anchor_candle_source"] == "swap_daily"
    assert out["range_source"] == "swap"
    assert out["candle_source_index_bars"] is None
    assert "INDEX_PRICE_BASIS_DIFFERS_FROM_SWAP" not in out["reason_codes"]


def test_attempted_but_empty_index_reports_unavailable_and_keeps_swap_status():
    out = evaluate_risk_bundle(
        "PANW",
        daily_candles=_shallow_bars(72),
        weekly_candles=[],
        index_daily_candles=[],
        index_weekly_candles=[],
        as_of_price=510.18,
    )

    assert out["anchor_status"] == "no_qualified_leg"
    assert out["range_source"] == "unavailable"
    assert "INDEX_FALLBACK_UNAVAILABLE" in out["reason_codes"]
    assert "RANGE_WINDOW_INSUFFICIENT" in out["reason_codes"]
    assert out["candle_source_index_bars"] == 0
