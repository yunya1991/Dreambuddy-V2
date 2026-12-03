"""P1-2 C6 价格派生特征单测（PIT 安全 / 边界 / 纯函数）。"""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from dreambuddy_evolution.core.cycle_price_features import (
    ath_drawdown,
    cycle_features,
    halving_phase,
    mayer_multiple,
    realized_vol_quantile,
)

T0 = datetime(2024, 4, 20, tzinfo=timezone.utc)  # 最近一次减半


def test_mayer_multiple_warmup_and_value():
    closes = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
    out = mayer_multiple(closes, window=3)
    assert out[:2].tolist() == [0.0, 0.0]  # 数据不足
    # i=2: 50? no i=2 close=30, sma(10,20,30)=20 → 1.5
    assert out[2] == pytest.approx(1.5)
    # i=4: close=50, sma(30,40,50)=40 → 1.25
    assert out[4] == pytest.approx(1.25)


def test_ath_drawdown_monotonic_then_drop():
    closes = np.array([100.0, 110.0, 120.0, 90.0])
    out = ath_drawdown(closes)
    np.testing.assert_allclose(out[:3], [0.0, 0.0, 0.0])
    assert out[3] == pytest.approx((90 - 120) / 120)


def test_halving_phase_zero_at_halving_and_half_cycle_later():
    ts = [T0 - timedelta(days=1), T0, T0 + timedelta(days=730), T0 + timedelta(days=1461)]
    hp = halving_phase(ts, halvings=[T0])
    # T0 当天 phase=0 → sin=0, cos=1
    assert hp["phase"][1] == pytest.approx(0.0)
    assert hp["sin"][1] == pytest.approx(0.0, abs=1e-9)
    assert hp["cos"][1] == pytest.approx(1.0)
    # 730 天≈半周期 → cos≈-1
    assert hp["cos"][2] == pytest.approx(-1.0, abs=1e-3)
    # 1461 天≈整周期 → 回到 phase 0
    assert hp["phase"][3] == pytest.approx(0.0, abs=1e-6)
    # 早于减半 → 0
    assert hp["phase"][0] == 0.0 and hp["days_since"][0] == 0.0


def test_realized_vol_quantile_in_unit_interval():
    rng = np.random.default_rng(0)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300)))
    out = realized_vol_quantile(closes, vol_window=12, rank_window=120)
    assert out.min() >= 0.0 and out.max() <= 1.0


def test_prefix_invariance_no_lookahead():
    """PIT：前 k 个特征不随未来数据变化。"""
    rng = np.random.default_rng(1)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 260)))
    k = 200
    full = cycle_features(closes, timestamps=[T0 + timedelta(hours=i) for i in range(260)])
    prefix = cycle_features(closes[:k], timestamps=[T0 + timedelta(hours=i) for i in range(k)])
    for name in ("mayer_multiple", "ath_drawdown", "realized_vol_quantile", "halving_phase"):
        np.testing.assert_allclose(prefix[name], full[name][:k], rtol=0, atol=1e-12)


def test_cycle_features_keys_and_length():
    closes = np.linspace(100, 200, 50)
    feats = cycle_features(closes, timestamps=[T0 + timedelta(hours=i) for i in range(50)])
    assert set(feats) >= {
        "mayer_multiple",
        "ath_drawdown",
        "realized_vol_quantile",
        "halving_phase",
        "halving_sin",
        "halving_cos",
    }
    for arr in feats.values():
        assert len(arr) == 50
