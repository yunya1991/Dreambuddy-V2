"""WP-R2A：确定性技术化加工黄金样例与分频率契约。"""

from dataclasses import replace

import numpy as np

from dreambuddy_evolution.feature_layer import contracts as C
from dreambuddy_evolution.feature_layer import day_agg_registry as D
from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import operators as O
from dreambuddy_evolution.feature_layer import registry as R
from dreambuddy_evolution.feature_layer.panel_source import RawSeries

DAY = 86400
DAY0 = 1700000000 - 1700000000 % DAY


def _raw(values, native_timestamps=None):
    x = np.asarray(values, dtype=float)
    ts = np.asarray(
        native_timestamps if native_timestamps is not None else DAY0 + np.arange(len(x)) * DAY,
        dtype=np.int64,
    )
    return RawSeries(
        sub_category="test",
        metric_name="test",
        timestamps=ts,
        values=x,
        available_at=ts.copy(),
    )


def _daily_diff_fd():
    fd = R.get("C1_etf_total_flow_raw_ema20")
    fd = replace(
        fd,
        transform=C.TransformSpec(transform_type="diff1"),
        anchor=C.AnchorSpec(
            anchor_type=C.ANCHOR_DYNAMIC,
            anchor_id="ema3",
            params={"window": 3, "kind": "ema"},
        ),
        scale=C.ScaleSpec(scale_type=C.SCALE_ROLLING_MAD, window=3, min_samples=2),
    )
    return replace(fd, params_hash=C.compute_params_hash(fd))


def test_processing_registry_covers_every_factor_without_default():
    from dreambuddy_evolution.feature_layer import asset_definitions as AD
    from dreambuddy_evolution.feature_layer import processing_registry as PR

    # crypto 白名单（P0 清单）仍必须 100% 有加工登记与日聚合登记。
    panel_factors = {e[2] for e in R.load_panel_metrics()}
    assert panel_factors <= set(PR.PROCESSING_REGISTRY)
    crypto_keys = {(e[0], e[1]) for e in R.load_panel_metrics()}
    assert crypto_keys <= set(D.DAY_AGGREGATION_REGISTRY)
    # 多资产类别（SPEC-20261216 P0-C）：每个声明因子的 (sub, metric) 与因子名同样必须登记。
    for asset_class in AD.SUPPORTED_ASSET_CLASSES:
        for decl in AD.definitions_for(asset_class):
            assert decl.factor_name in PR.PROCESSING_REGISTRY, decl.factor_name
            assert (decl.sub_category, decl.metric_name) in D.DAY_AGGREGATION_REGISTRY, (
                decl.sub_category,
                decl.metric_name,
            )
    # 未登记即报错，禁止隐式回退到统一变换。
    assert len(PR.PROCESSING_REGISTRY) >= len(panel_factors)
    stable = PR.get_processing("stablecoin_total")
    assert stable.transform_type == "diff1"
    assert stable.feature_role == "forward"
    assert stable.primary_endpoint == "btc_forward_7d_log_return"
    assert stable.leader_asset == "BTC"
    mvrv = PR.get_processing("mvrv")
    assert mvrv.transform_type == "detrend_causal"
    assert mvrv.feature_role == "state"
    liquidation = PR.get_processing("liq_long_24h")
    assert liquidation.transform_type == "log"
    assert liquidation.transform_extra["offset"] == 1.0


def test_diff1_golden_requires_adjacent_daily_observation():
    x = np.array([10.0, 12.0, 15.0, np.nan, 20.0])
    ts = DAY0 + np.arange(5) * DAY
    out = O.diff1_causal(x, ts, expected_step_days=1)
    np.testing.assert_allclose(out, [np.nan, 2.0, 3.0, np.nan, np.nan], equal_nan=True)


def test_log_transform_uses_registered_log1p_offset():
    out = O.apply_transform(
        np.array([0.0, 1.0, 3.0]),
        C.TransformSpec(transform_type="log", extra={"offset": 1.0}),
    )
    np.testing.assert_allclose(out, [0.0, np.log(2.0), np.log(4.0)])


def test_detrend_causal_golden_and_prefix_invariant():
    x = np.array([1.0, 2.0, 4.0])
    out = O.detrend_causal(x, window=3, min_samples=3)
    np.testing.assert_allclose(out, [np.nan, np.nan, 1.0 / 6.0], equal_nan=True)
    y = np.array([1.0, 2.0, 4.0, 3.0, 8.0, 7.0])
    O.assert_prefix_invariant(O.detrend_causal, y, 3, window=4, min_samples=3)


def test_anchor_scale_dev_pct_all_use_the_same_diff_series():
    points = M._materialize_series(_daily_diff_fd(), _raw([1.0, 3.0, 6.0, 11.0]), "s")
    assert points[-1].transform_value == 5.0
    assert points[-1].anchor_value == 3.75
    assert points[-1].scale_value == 1.0
    assert points[-1].deviation == 1.25
    assert points[-1].percentile == 5.0 / 6.0
    assert points[-2].deviation is None  # EMA3 需 3 个有效差分，仍在预热期。


def test_monthly_processing_uses_real_release_observations_not_daily_copies():
    fd = R.get("C4_cpi_z_momentum_raw_ema20")
    assert fd.scale.window == 24
    assert fd.scale.min_samples == 12
    ts = DAY0 + np.arange(720) * DAY
    x = np.full(720, np.nan)
    observed_idx = np.arange(24) * 30
    x[observed_idx] = np.arange(24) + 1.0
    points = M._materialize_series(fd, _raw(x, ts), "monthly")
    last = points[int(observed_idx[-1])]
    assert last.scale_value is not None
    assert last.actual_samples == 24
    missing = points[1]
    assert missing.observed_mask is False
    assert missing.transform_value is None
    assert missing.anchor_value is None
    assert missing.scale_value is None


def test_degenerate_ratio_uses_post_warmup_real_observations():
    fd = R.get("C2_fear_greed_raw_ema20")
    points = M._materialize_series(fd, _raw(np.ones(100)), "constant")
    summary = M.summarize_degeneracy(points, min_samples=fd.scale.min_samples)
    assert summary["warmup_observations"] == 71
    assert summary["degenerate_ratio"] == 1.0


def test_new_processing_materializer_prefix_invariant():
    fd = _daily_diff_fd()
    raw = _raw([1.0, 2.0, 4.0, 3.0, 8.0, 7.0, 12.0])
    full = M._materialize_series(fd, raw, "s")
    prefix = M._materialize_series(fd, _raw(raw.values[:4], raw.timestamps[:4]), "s")
    for a, b in zip(full[:4], prefix, strict=True):
        assert a == b


def test_zero_inflated_changes_use_registered_rolling_std():
    from dreambuddy_evolution.feature_layer import processing_registry as PR

    for factor in (
        "funding_rate",
        "cpi_z_momentum",
        "ppi_z_momentum",
        "fed_funds",
        "us10y",
        "dxy_broad",
        "vix",
    ):
        assert PR.get_processing(factor).scale_type == C.SCALE_ROLLING_STD
    assert R.get("C8_us10y_raw_ema20").scale.scale_type == C.SCALE_ROLLING_STD


def test_rolling_std_golden_for_zero_inflated_changes():
    out = O.rolling_std(np.array([0.0, 0.0, 0.0, 2.0]), window=4, min_samples=4, ddof=1)
    assert out[-1] == 1.0


def test_business_day_diff_uses_previous_real_observation_without_filling():
    from dreambuddy_evolution.feature_layer import processing_registry as PR

    assert PR.get_processing("us10y").transform_extra["allow_observation_gap"] is True
    spec = C.TransformSpec(transform_type="diff1", extra={"allow_observation_gap": True})
    ts = DAY0 + np.arange(4) * DAY
    out = O.apply_transform(np.array([1.0, np.nan, 2.0, 3.0]), spec, ts, "1d")
    np.testing.assert_allclose(out, [np.nan, np.nan, 1.0, 1.0], equal_nan=True)
