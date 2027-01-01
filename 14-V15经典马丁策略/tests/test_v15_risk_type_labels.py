"""risk_type 深度轴、波动归一化与历史时点回放测试。"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

from martin_risk_evaluator import RiskEvaluatorConfig, evaluate_risk_params  # noqa: E402

DAY_MS = 86_400_000
BASE_TS = 1_700_000_000_000


def _bar(ts, high, low, close):
    return {"t": ts, "h": high, "l": low, "c": close}


def _decline_then_flat():
    bars = []
    ts = BASE_TS
    # 12 根缓涨
    for i in range(12):
        p = 150 + i * 0.5
        bars.append(_bar(ts + i * DAY_MS, p + 1, p - 1, p))
    high_ts = ts + 12 * DAY_MS
    bars.append(_bar(high_ts, 200, 170, 180))
    # 10 根跌到 100
    for j in range(1, 11):
        p = 180 - 8 * j
        bars.append(_bar(high_ts + j * DAY_MS, p + 2, p - 2, p))
    low_ts = high_ts + 10 * DAY_MS
    # 60 根在 138 附近
    for k in range(1, 61):
        bars.append(_bar(low_ts + k * DAY_MS, 140, 136.5, 138.2))
    return bars, low_ts + 60 * DAY_MS


def test_risk_type_depth_volatility_and_structure_fields():
    bars, end_ts = _decline_then_flat()
    result = evaluate_risk_params(
        "TEST",
        daily_candles=bars,
        weekly_candles=[],
        as_of_price=138.2,
        as_of_ms=end_ts + DAY_MS,
        config=RiskEvaluatorConfig(min_daily_bars=60, min_weekly_bars=20),
    )

    assert result["risk_type"] == "moderate_drawdown"
    assert result["depth_band"] == "moderate"
    assert result["depth_drawdown_pct"] is not None
    assert result["realized_vol_daily"] is not None
    assert result["drawdown_vol_normalized"] is not None
    assert result["atr14_pct"] is not None
    assert result["drawdown_atr_multiple"] is not None
    assert result["trend_state"] in {"below_ma200", "above_ma200", "ma200_unavailable"}
    structure = result["structure_confirmation"]
    assert {"anchor_low_held", "fib_382_reclaimed", "higher_low"} <= set(structure)
    assert isinstance(structure["flags"], list)


def test_historical_as_of_excludes_unclosed_and_future_bars():
    # 80 根平稳，随后 40 根崩盘；在崩盘前时点评估不得看到未来深跌。
    bars = []
    ts = BASE_TS
    for i in range(80):
        p = 100 + (i % 3) * 0.4
        bars.append(_bar(ts + i * DAY_MS, p + 1, p - 1, p))
    crash_start = ts + 80 * DAY_MS
    for j in range(1, 41):
        p = 100 - 1.4 * j
        bars.append(_bar(crash_start + j * DAY_MS, p + 1, p - 1, p))

    as_of = crash_start  # 崩盘第一根 K 线开盘时点；该日 K 线尚未收盘
    result = evaluate_risk_params(
        "TEST",
        daily_candles=bars,
        weekly_candles=[],
        as_of_price=100.0,
        as_of_ms=as_of,
        config=RiskEvaluatorConfig(
            min_daily_bars=60,
            min_weekly_bars=20,
            daily_min_leg_drawdown=0.0,
        ),
    )

    assert result["risk_type"] in {"shallow", "unknown"}
    assert result["drawdown_from_high"] is not None
    assert result["drawdown_from_high"] > -0.20
    assert result["as_of_ms"] == as_of
    assert result["anchor_high_ts"] < as_of


def test_extreme_depth_label_boundary():
    bars = []
    ts = BASE_TS
    for i in range(70):
        p = 100.0 if i < 20 else max(40.0, 100.0 - (i - 19) * 1.2)
        bars.append(_bar(ts + i * DAY_MS, p + 0.5, max(1.0, p - 0.5), p))
    end_ts = ts + 69 * DAY_MS + DAY_MS
    result = evaluate_risk_params(
        "TEST",
        daily_candles=bars,
        weekly_candles=[],
        as_of_price=40.0,
        as_of_ms=end_ts,
        config=RiskEvaluatorConfig(min_daily_bars=60, min_weekly_bars=20),
    )
    assert result["risk_type"] in {"deep_drawdown", "extreme_drawdown"}
