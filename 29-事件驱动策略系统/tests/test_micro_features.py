"""micro_features 单测：列稳定性、严格 as_of、缺失中性、BTC 辅助序列、时间衰减。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.micro_features import (
    MICRO_FEATURE_NAMES,
    NEUTRAL_VALUES,
    CryptoAuxSeries,
    MicroFeatureBuilder,
)

START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def _bars(closes, *, volumes=None, spreads=None):
    bars = []
    for index, close in enumerate(closes):
        moment = START + timedelta(days=index)
        open_ = closes[index - 1] if index else close
        spread = (spreads or {}).get(index, 0.0)
        high = close + spread
        low = close - spread
        volume = None if volumes is None else float(volumes[index])
        bars.append((moment, float(open_), float(high), float(low), float(close), volume))
    return bars


def test_feature_names_are_stable_and_append_only():
    assert MICRO_FEATURE_NAMES[:4] == (
        "mv_volume_ratio",
        "mv_atr_compress",
        "mv_cycle_pos",
        "mv_rebound_5d",
    )
    assert MICRO_FEATURE_NAMES[-1] == "mv_available_n"
    assert set(NEUTRAL_VALUES) == set(MICRO_FEATURE_NAMES)


def test_missing_bars_return_neutral_values():
    builder = MicroFeatureBuilder({})
    features = builder.features("crypto_l1l2", START)
    assert set(features) == set(MICRO_FEATURE_NAMES)
    assert features["mv_volume_ratio"] == 1.0
    assert features["mv_cycle_pos"] == 0.5
    assert features["mv_available_n"] == 0.0


def test_volume_ratio_and_available_count():
    volumes = [100.0] * 24 + [200.0]
    bars = _bars([100.0 + index for index in range(25)], volumes=volumes)
    t0 = bars[-1][0]
    features = MicroFeatureBuilder({"us_stock": bars}).features("us_stock", t0)
    # 20 日窗口均值 = (19*100 + 200) / 20 = 105 → 200/105
    assert features["mv_volume_ratio"] == pytest.approx(200.0 / 105.0, rel=1e-6)
    assert features["mv_available_n"] >= 1.0


def test_features_ignore_future_bars():
    closes = [100.0 + index for index in range(260)]
    volumes = [100.0] * len(closes)
    bars = _bars(closes, volumes=volumes)
    t0 = bars[240][0]
    past_only = bars[:241]

    full = MicroFeatureBuilder({"crypto_l1l2": bars}).features("crypto_l1l2", t0)
    truncated = MicroFeatureBuilder({"crypto_l1l2": past_only}).features("crypto_l1l2", t0)
    assert full == truncated


def test_trend_regime_and_ma200_for_uptrend():
    closes = [100.0 + index for index in range(260)]
    bars = _bars(closes)
    features = MicroFeatureBuilder({"us_index": bars}).features("us_index", bars[-1][0])
    assert features["mv_trend_regime"] == 1.0
    assert features["mv_ma200_dist"] > 0


def test_aux_series_only_applied_to_crypto_l1l2():
    funding = [(START + timedelta(days=index), float(index)) for index in range(40)]
    oi = [(START + timedelta(days=index), 100.0 + index) for index in range(40)]
    long_short = [(START + timedelta(days=index), 1.0 + index / 100.0) for index in range(120)]
    aux = CryptoAuxSeries(funding=funding, open_interest=oi, long_short=long_short)
    closes = [100.0 + index for index in range(260)]
    bars = _bars(closes, volumes=[100.0] * len(closes))
    builder = MicroFeatureBuilder({"crypto_l1l2": bars, "us_stock": bars}, aux=aux)
    t0 = bars[-1][0]

    crypto = builder.features_with_provenance("crypto_l1l2", t0)
    stock = builder.features_with_provenance("us_stock", t0)
    assert {"mv_funding_z", "mv_oi_change", "mv_long_short"} <= crypto[1]
    assert not ({"mv_funding_z", "mv_oi_change", "mv_long_short"} & stock[1])
    assert stock[0]["mv_funding_z"] == 0.0
    assert stock[0]["mv_long_short"] == 0.5


def test_event_decay_from_prior_same_type_event():
    builder = MicroFeatureBuilder({})
    t0 = START + timedelta(days=10)
    prior = [START + timedelta(days=5)]
    features = builder.features("us_index", t0, prior_event_moments=prior)
    assert features["mv_event_decay"] == pytest.approx(pow(2.718281828459045, -1.0), rel=1e-6)
    assert features["mv_available_n"] == 1.0
