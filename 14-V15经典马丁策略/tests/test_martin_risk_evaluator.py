"""Tests for the generic technical risk-parameter kernel.

These tests intentionally use synthetic OHLC data so anchor semantics and
threshold boundaries stay explicit and causality can be checked.
"""

from __future__ import annotations

import pytest
from martin_risk_evaluator import (
    MARTIN_RISK_SCHEMA,
    RiskEvaluatorConfig,
    classify_band,
    evaluate_risk_params,
)

DAY_MS = 86_400_000
BASE_TS = 1_700_000_000_000


def _bar(ts: int, high: float, low: float, close: float | None = None) -> dict:
    close = high if close is None else close
    return {
        "t": ts,
        "h": high,
        "l": low,
        "c": close,
        "o": (high + low) / 2,
    }


def _leg_daily(
    *,
    high: float = 200.0,
    low: float = 100.0,
    after_close: float = 138.2,
    before_bars: int = 12,
    after_bars: int = 60,
) -> list[dict]:
    """High at index ``before_bars`` then a low and a flat recovery segment."""
    bars: list[dict] = []
    ts = BASE_TS
    for i in range(before_bars):
        price = 150.0 + i * 0.5
        bars.append(_bar(ts + i * DAY_MS, price + 2, price - 2, price))

    high_ts = ts + before_bars * DAY_MS
    bars.append(_bar(high_ts, high, 170.0, 180.0))

    low_idx = before_bars + 10
    for j in range(1, low_idx - before_bars + 1):
        ratio = j / 10.0
        price = high + (low - high) * ratio
        bar_ts = high_ts + j * DAY_MS
        bar_low = low if j == 10 else price - 2
        bars.append(_bar(bar_ts, price + 2, bar_low, price))

    last_low_ts = high_ts + 10 * DAY_MS
    for k in range(1, after_bars + 1):
        bar_ts = last_low_ts + k * DAY_MS
        bars.append(_bar(bar_ts, after_close + 1.5, max(low, after_close - 1.5), after_close))
    return bars


def _config(**overrides) -> RiskEvaluatorConfig:
    defaults = {
        "min_daily_bars": 60,
        "min_weekly_bars": 20,
        "weekly_min_leg_drawdown": 0.20,
        "daily_lookback": 180,
        "external_anchor_enabled": False,
    }
    defaults.update(overrides)
    return RiskEvaluatorConfig(**defaults)


class TestBandClassification:
    @pytest.mark.parametrize(
        "ratio,band,profile,allowed",
        [
            (0.0, "low", "normalized", True),
            (0.381999, "low", "normalized", True),
            (0.382, "middle", "base22_equal", True),
            (0.499999, "middle", "base22_equal", True),
            (0.5, "high", "base22_pyramid", True),
            (0.618, "high", "base22_pyramid", True),
            (0.618001, "extreme", None, False),
            (1.2, "extreme", None, False),
        ],
    )
    def test_threshold_boundaries(self, ratio, band, profile, allowed):
        result = classify_band(ratio, _config())
        assert result["risk_band"] == band
        assert result["recommended_profile"] == profile
        assert result["martin_open_allowed_long"] is allowed

    def test_negative_ratio_is_low_band_but_flags_breakdown(self):
        result = classify_band(-0.08, _config(), below_anchor_low=True)
        assert result["risk_band"] == "low"
        assert "BELOW_ANCHOR_LOW" in result["reason_codes"]
        # Execution layer upgrades this to defensive; parameter layer stays transparent.
        assert result["recommended_profile"] == "normalized"


class TestEvaluateContract:
    def test_daily_fallback_anchor_and_core_fields(self):
        daily = _leg_daily(after_close=150.0)
        out = evaluate_risk_params(
            "TEST",
            daily_candles=daily,
            weekly_candles=[],
            as_of_price=150.0,
            as_of_ms=daily[-1]["t"] + DAY_MS,
            config=_config(),
        )

        assert out["schema_version"] == MARTIN_RISK_SCHEMA
        assert out["symbol"] == "TEST"
        assert out["primary_metric"] == "fib_repair_ratio"
        assert out["thresholds"] == [0.382, 0.5, 0.618]
        assert out["anchor_source"] == "daily_fallback"
        assert out["anchor_high"] == pytest.approx(200.0)
        assert out["anchor_low"] == pytest.approx(100.0)
        assert out["ratio"] == pytest.approx(0.5, abs=1e-9)
        assert out["gain_from_low"] == pytest.approx(0.5)
        assert out["drawdown_from_high"] == pytest.approx(-0.25)
        assert out["range_position"] == pytest.approx(0.5)
        assert out["risk_band"] == "high"
        assert out["recommended_profile"] == "base22_pyramid"
        assert out["data_quality"] in {"ok", "short_window"}
        assert "DAILY_FALLBACK" in out["reason_codes"]
        assert isinstance(out["reason_codes"], list)
        assert out["anchor_high_ts"] > 0 and out["anchor_low_ts"] > 0

    @pytest.mark.parametrize(
        "price,expected_band",
        [(138.19, "low"), (138.21, "middle"), (161.80, "high"), (161.81, "extreme")],
    )
    def test_end_to_end_prices_match_thresholds(self, price, expected_band):
        daily = _leg_daily(after_close=min(price, 165.0))
        out = evaluate_risk_params(
            "TEST",
            daily_candles=daily,
            weekly_candles=[],
            as_of_price=price,
            as_of_ms=daily[-1]["t"] + DAY_MS,
            config=_config(),
        )
        assert out["risk_band"] == expected_band

    def test_weekly_leg_is_refined_with_daily_anchor(self):
        daily = _leg_daily(after_close=120.0)
        high_bar = daily[12]
        low_bar = daily[22]
        weekly = [
            _bar(high_bar["t"] - 2 * DAY_MS, 170, 150, 160),
            _bar(high_bar["t"], 200, 165, 180),
            _bar(low_bar["t"], 140, 100, 110),
            _bar(low_bar["t"] + 7 * DAY_MS, 125, 108, 120),
        ] + [_bar(low_bar["t"] + (14 + i * 7) * DAY_MS, 124, 112, 120) for i in range(20)]

        out = evaluate_risk_params(
            "TEST",
            daily_candles=daily,
            weekly_candles=weekly,
            as_of_price=120.0,
            as_of_ms=daily[-1]["t"] + DAY_MS,
            config=_config(min_weekly_bars=4),
        )

        assert out["anchor_source"] in {"weekly_confirmed", "weekly_high_daily_low"}
        assert out["anchor_high"] == pytest.approx(200.0)
        assert out["anchor_low"] == pytest.approx(100.0)
        assert "WEEKLY_ANCHOR" in out["reason_codes"]

    def test_insufficient_daily_data_returns_unknown_without_raise(self):
        out = evaluate_risk_params(
            "NEW",
            daily_candles=_leg_daily()[:20],
            weekly_candles=[],
            as_of_price=130.0,
            config=_config(),
        )
        assert out["risk_band"] == "unknown"
        assert out["recommended_profile"] is None
        assert "INSUFFICIENT_DAILY_BARS" in out["reason_codes"]
        assert out["data_quality"] == "invalid"
        assert out["anchor_high"] is None and out["anchor_low"] is None

    def test_invalid_range_is_unknown(self):
        bars = _leg_daily()
        for b in bars[12:23]:
            # Make low > high to force malformed OHLC.
            b["l"] = b["h"] + 10
        out = evaluate_risk_params(
            "BAD", daily_candles=bars, weekly_candles=[], as_of_price=130.0, config=_config()
        )
        assert out["risk_band"] == "unknown"
        assert "INVALID_OHLC" in out["reason_codes"]

    def test_causality_later_bars_do_not_change_earlier_anchor(self):
        bars = _leg_daily(after_close=120.0)
        ts = bars[49]["t"] + DAY_MS
        early = evaluate_risk_params(
            "TEST",
            daily_candles=bars[:50],
            weekly_candles=[],
            as_of_price=120.0,
            as_of_ms=ts,
            config=_config(),
        )
        full_at_same_time = evaluate_risk_params(
            "TEST",
            daily_candles=bars[:50],
            weekly_candles=[],
            as_of_price=120.0,
            as_of_ms=ts,
            config=_config(),
        )
        assert early["anchor_high_ts"] == full_at_same_time["anchor_high_ts"]
        assert early["anchor_low_ts"] == full_at_same_time["anchor_low_ts"]
        assert early["ratio"] == full_at_same_time["ratio"]

    def test_stale_data_is_flagged(self):
        bars = _leg_daily(after_close=120.0)
        stale_ms = bars[-1]["t"] + 10 * DAY_MS
        out = evaluate_risk_params(
            "OLD",
            daily_candles=bars,
            weekly_candles=[],
            as_of_price=120.0,
            as_of_ms=stale_ms,
            config=_config(stale_after_days=5),
        )
        assert out["stale"] is True
        assert "STALE_DATA" in out["reason_codes"]

    def test_external_cycle_valid_expired_and_disabled(self):
        daily = _leg_daily(after_close=120.0)
        now_ms = daily[-1]["t"] + DAY_MS
        cycle = {
            "schema": "cycle_assessment.v1",
            "source": "6t_cycle_component",
            "as_of_ms": now_ms - DAY_MS,
            "generated_at_ms": now_ms - DAY_MS,
            "ttl_hours": 72,
            "cycle_high": 200.0,
            "cycle_high_ts": daily[12]["t"],
            "cycle_low": 100.0,
            "cycle_low_ts": daily[22]["t"],
            "phase": "bear_retracement",
            "risk_score": 0.4,
            "confidence": 0.7,
        }

        enabled = evaluate_risk_params(
            "TEST",
            daily_candles=daily,
            as_of_price=120.0,
            as_of_ms=now_ms,
            external_cycle=cycle,
            config=_config(external_anchor_enabled=True),
        )
        assert enabled["anchor_source"] == "external_cycle"
        assert enabled["external_cycle"]["source"] == "6t_cycle_component"

        disabled = evaluate_risk_params(
            "TEST",
            daily_candles=daily,
            as_of_price=120.0,
            as_of_ms=now_ms,
            external_cycle=cycle,
            config=_config(external_anchor_enabled=False),
        )
        assert "EXTERNAL_CYCLE_DISABLED" in disabled["reason_codes"]
        assert disabled["anchor_source"] != "external_cycle"

        expired_cycle = {**cycle, "ttl_hours": 1}
        expired = evaluate_risk_params(
            "TEST",
            daily_candles=daily,
            as_of_price=120.0,
            as_of_ms=now_ms,
            external_cycle=expired_cycle,
            config=_config(external_anchor_enabled=True),
        )
        assert "EXTERNAL_CYCLE_EXPIRED" in expired["reason_codes"]
        assert expired["anchor_source"] != "external_cycle"

        invalid = evaluate_risk_params(
            "TEST",
            daily_candles=daily,
            as_of_price=120.0,
            as_of_ms=now_ms,
            external_cycle={"schema": "wrong"},
            config=_config(external_anchor_enabled=True),
        )
        assert any(code.startswith("EXTERNAL_CYCLE_INVALID") for code in invalid["reason_codes"])


def _panw_like_bars(n: int = 72) -> list[dict]:
    """Strong uptrend into a final high, followed by one shallow down bar."""
    bars: list[dict] = []
    for i in range(n - 2):
        close = 300.0 + i * 3.0
        bars.append(_bar(BASE_TS + i * DAY_MS, close + 2.0, close - 2.0, close))
    high_ts = BASE_TS + (n - 2) * DAY_MS
    bars.append(_bar(high_ts, 538.51, 516.0, 520.0))
    bars.append(_bar(high_ts + DAY_MS, 521.0, 508.40, 510.18))
    return bars


def _window_bars(n: int = 130) -> list[dict]:
    bars: list[dict] = []
    # index 10: major high
    for i in range(10):
        p = 150.0 + i
        bars.append(_bar(BASE_TS + i * DAY_MS, p + 1, p - 1, p))
    high_ts = BASE_TS + 10 * DAY_MS
    bars.append(_bar(high_ts, 200.0, 168.0, 180.0))
    # decline to 100 at index 30
    for j in range(1, 21):
        price = 180.0 - 80.0 * j / 20.0
        bars.append(
            _bar(
                high_ts + j * DAY_MS,
                price + 2.0,
                100.0 if j == 20 else price - 2.0,
                price,
            )
        )
    low_ts = high_ts + 20 * DAY_MS
    for k in range(1, n - 31 + 1):
        ts = low_ts + k * DAY_MS
        bars.append(_bar(ts, 152.0, 148.0, 150.0))
    return bars


class TestAnchorValidityAndRange120:
    def test_shallow_pullback_after_latest_high_is_not_qualified_leg(self):
        bars = _panw_like_bars()
        out = evaluate_risk_params(
            "PANW",
            daily_candles=bars,
            weekly_candles=[],
            as_of_price=510.18,
            as_of_ms=bars[-1]["t"] + DAY_MS,
            config=_config(daily_min_leg_drawdown=0.10),
        )

        assert out["anchor_status"] == "no_qualified_leg"
        assert out["ratio"] is None
        assert out["ratio_unclamped"] is None
        assert out["risk_band"] == "unknown"
        assert out["recommended_profile"] is None
        assert "NO_QUALIFIED_DAILY_LEG" in out["reason_codes"]
        rejected = out.get("rejected_leg") or {}
        assert rejected["anchor_high"] == pytest.approx(538.51)
        assert rejected["anchor_low"] == pytest.approx(508.40)
        assert rejected["drawdown_pct"] == pytest.approx(0.05591, abs=1e-4)

    def test_range120_fields_use_independent_window(self):
        bars = _window_bars(130)
        out = evaluate_risk_params(
            "WIN",
            daily_candles=bars,
            weekly_candles=[],
            as_of_price=150.0,
            as_of_ms=bars[-1]["t"] + DAY_MS,
            config=_config(),
        )

        assert out["anchor_status"] == "qualified"
        assert out["range_window_bars"] == 120
        assert out["range_window_bars_available"] == 120
        assert out["range_source"] == "swap"
        assert out["range_high_120d"] == pytest.approx(200.0)
        assert out["range_low_120d"] == pytest.approx(100.0)
        assert out["range_close_120d"] == pytest.approx(150.0)
        assert out["range_high_120d_ts"] == bars[10]["t"]
        assert out["range_low_120d_ts"] == bars[30]["t"]
        assert out["range_position_120d"] == pytest.approx(0.5)
        assert out["gain_from_low_120d"] == pytest.approx(0.5)
        assert out["drawdown_from_high_120d"] == pytest.approx(-0.25)
        assert out["retracement_from_high_120d"] == pytest.approx(0.5)
        assert (out["range_position_120d"] + out["retracement_from_high_120d"]) == pytest.approx(
            1.0, abs=1e-9
        )

    @pytest.mark.parametrize("n", [60, 72, 119])
    def test_range120_requires_full_window(self, n):
        bars = _window_bars(130)[-n:]
        out = evaluate_risk_params(
            "SHORT",
            daily_candles=bars,
            weekly_candles=[],
            as_of_price=150.0,
            as_of_ms=bars[-1]["t"] + DAY_MS,
            config=_config(),
        )

        assert out["range_window_bars"] == 120
        assert out["range_window_bars_available"] == n
        assert out["range_source"] == "unavailable"
        for key in (
            "range_high_120d",
            "range_low_120d",
            "range_close_120d",
            "range_position_120d",
            "gain_from_low_120d",
            "drawdown_from_high_120d",
            "retracement_from_high_120d",
        ):
            assert out[key] is None
        assert "RANGE_WINDOW_INSUFFICIENT" in out["reason_codes"]
