"""两层风险规则的历史回放纯函数测试。"""

from __future__ import annotations

from dataclasses import replace

import pytest
import risk_replay_policy as rp

DAY_MS = 86_400_000
H4_MS = 4 * 3_600_000


def _daily_row(ts: int, low: float, high: float, close: float) -> dict:
    return {"t": ts, "l": low, "h": high, "c": close}


def test_window_features_use_window_low_high_and_close():
    rows = [
        _daily_row(0, 90.0, 100.0, 95.0),
        _daily_row(DAY_MS, 100.0, 120.0, 118.0),
        _daily_row(2 * DAY_MS, 110.0, 130.0, 110.0),
    ]

    feat = rp.window_features(rows, end_index=2, window=2)

    assert feat["bars_available"] == 2
    assert feat["gain_from_low"] == pytest.approx(0.10)  # 110 / 100 - 1
    assert feat["range_position"] == pytest.approx(1 / 3)  # (110 - 100) / (130 - 100)
    assert feat["drawdown_from_high"] == pytest.approx(-(20 / 130))


def test_window_features_measure_impulse_retracement_high_age_and_sma20_gap():
    rows = []
    # 20 根日 K：第 10 根见顶 130，随后收在 110；高点年龄 9 根。
    for i in range(20):
        if i == 0:
            low, high, close = 90.0, 100.0, 95.0
        elif i == 10:
            low, high, close = 118.0, 130.0, 124.0
        elif i > 10:
            low, high, close = 108.0, 114.0, 110.0
        else:
            low, high, close = 98.0, 112.0, 110.0
        rows.append(_daily_row(i * DAY_MS, low, high, close))

    feat = rp.window_features(rows, end_index=19, window=20)

    # 本轮启动低点 90 → 高点 130；110 对应回撤 20/40 = 0.5。
    assert feat["fib_retracement"] == pytest.approx(0.5)
    assert feat["high_age_bars"] == 9
    assert feat["sma20_gap_pct"] is not None
    assert feat["sma50_gap_pct"] is None  # 只有 20 根 K，不足 SMA50
    assert feat["volatility_contraction_ratio"] is None
    assert "range_narrowing_ratio" in feat
    assert "platform_duration_bars" in feat
    assert "breakout_confirmed" in feat
    assert "sma20_hold_bars" in feat
    assert "sma50_hold_bars" in feat


def test_feature_lookup_only_uses_closed_daily_bar_at_4h_decision_time():
    rows = [_daily_row(0, 10.0, 20.0, 18.0)]
    features = {
        0: {
            "gain_from_low": 0.8,
            "range_position": 0.9,
            "drawdown_from_high": -0.05,
            "bars_available": 20,
        }
    }
    lookup = rp.PitFeatureLookup(rows, {20: features}, bar_ms=DAY_MS)

    # 日 K 收盘前一个毫秒仍不可用。
    assert lookup.lookup(20, DAY_MS - 1) is None
    # 日 K 在 t=DAY_MS 收盘；同一收盘时点的 4H 决策可使用该根已收盘日 K。
    snap = lookup.lookup(20, DAY_MS)
    assert snap["gain_from_low"] == 0.8
    assert lookup.lookup(20, DAY_MS + H4_MS)["gain_from_low"] == 0.8


def test_macro_fib_critical_threshold_is_inclusive_and_only_blocks_new_long():
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=True,
        heat_enabled=False,
    )

    blocked = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features={"ratio": 0.618},
        coin_risk={},
        coin_windows={},
        config=cfg,
    )
    assert blocked["allowed"] is False
    assert "MACRO_LEADER_FIB_0618_CRITICAL" in blocked["reason_codes"]
    assert blocked["gate_scope"] == "macro_class"
    assert blocked["macro_policy"]["budget_tier"] == "defensive"

    allowed = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features={"ratio": 0.617},
        coin_risk={},
        coin_windows={},
        config=cfg,
    )
    assert allowed["allowed"] is True

    short = rp.evaluate_replay_rules(
        direction="SHORT",
        asset_class="crypto",
        leader_features={"ratio": 0.9},
        coin_risk={},
        coin_windows={},
        config=cfg,
    )
    assert short["allowed"] is True


def test_quality_gate_maps_anchor_status_to_stable_reason_code():
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=True,
        macro_enabled=False,
        heat_enabled=False,
    )
    risk = {
        "anchor_status": "no_qualified_leg",
        "data_quality": "ok",
        "reason_codes": [],
    }

    result = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features=None,
        coin_risk=risk,
        coin_windows={},
        config=cfg,
    )

    assert result["allowed"] is False
    assert "ANCHOR_LEG_NOT_QUALIFIED" in result["reason_codes"]
    assert result["gate_scope"] == "coin_quality"


def test_short_heat_near_high_reduces_size_but_does_not_hard_block():
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=False,
        heat_enabled=True,
        gain20_threshold=0.60,
        gain50_threshold=0.80,
        position_threshold=0.80,
        heat_size_mult=0.5,
        heat_max_addons=2,
    )
    windows = {
        20: {
            "bars_available": 20,
            "gain_from_low": 0.62,
            "range_position": 0.82,
            "drawdown_from_high": -0.06,
        },
        50: {
            "bars_available": 50,
            "gain_from_low": 0.82,
            "range_position": 0.85,
            "drawdown_from_high": -0.08,
        },
    }

    result = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features=None,
        coin_risk={},
        coin_windows=windows,
        config=cfg,
    )

    assert result["allowed"] is True
    assert result["size_mult"] == 0.5
    assert result["max_addons"] == 2
    assert "COIN_SHORT_HEAT" in result["reason_codes"]
    assert "COIN_MEDIUM_HEAT" in result["reason_codes"]


def test_heat_requires_high_position_and_full_window():
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=False,
        heat_enabled=True,
        gain20_threshold=0.60,
        position_threshold=0.80,
        heat_size_mult=0.5,
    )

    not_near_high = {
        20: {
            "bars_available": 20,
            "gain_from_low": 0.90,
            "range_position": 0.70,
            "drawdown_from_high": -0.20,
        }
    }
    assert (
        rp.evaluate_replay_rules(
            direction="LONG",
            asset_class="crypto",
            leader_features=None,
            coin_risk={},
            coin_windows=not_near_high,
            config=cfg,
        )["size_mult"]
        == 1.0
    )

    short_history = {
        20: {
            "bars_available": 12,
            "gain_from_low": 0.90,
            "range_position": 0.95,
            "drawdown_from_high": -0.02,
        }
    }
    result = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features=None,
        coin_risk={},
        coin_windows=short_history,
        config=cfg,
    )
    assert result["size_mult"] == 1.0
    assert result["reason_codes"] == []


def test_macro_critical_bands_drive_switch_budget_tier_and_envelope():
    cases = [
        (0.20, True, "risk_on", 0.80),
        (0.382, True, "neutral", 0.40),
        (0.50, True, "defensive", 0.20),
        (0.618, False, "defensive", 0.20),
        (0.70, False, "defensive", 0.20),
    ]
    for ratio, allowed, tier, target_pct in cases:
        policy = rp.macro_class_policy(
            {"ratio": ratio, "risk_band": "high"},
            asset_class="crypto",
        )
        assert policy["new_entries_allowed"] is allowed, ratio
        assert policy["budget_tier"] == tier, ratio
        assert policy["global_target_pct"] == target_pct, ratio
        assert policy["slot_quota"] == 3
        assert policy["critical_thresholds"] == (0.382, 0.5, 0.618)

    us_stock = rp.macro_class_policy(
        {"ratio": 0.55, "risk_band": "high"},
        asset_class="us_stock",
    )
    assert us_stock["slot_quota"] == 2
    assert us_stock["budget_tier"] == "defensive"


def test_coin_horizons_emit_profile_grid_and_layer_defense():
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=False,
        heat_enabled=True,
        gain20_threshold=0.60,
        gain50_threshold=0.80,
        gain120_threshold=0.80,
        position_threshold=0.80,
        position120_threshold=None,
        heat_size_mult=0.60,
        heat_spacing_mult=1.20,
        heat_max_addons=2,
    )
    windows = {
        20: {
            "bars_available": 20,
            "gain_from_low": 0.62,
            "range_position": 0.84,
            "drawdown_from_high": -0.05,
        },
        50: {
            "bars_available": 50,
            "gain_from_low": 0.40,
            "range_position": 0.60,
            "drawdown_from_high": -0.20,
        },
        120: {
            "bars_available": 120,
            "gain_from_low": 0.90,
            "range_position": 0.82,
            "drawdown_from_high": -0.15,
        },
    }

    result = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features=None,
        coin_risk={},
        coin_windows=windows,
        config=cfg,
    )

    assert result["allowed"] is True
    assert result["size_mult"] == pytest.approx(0.60)
    assert result["addon_spacing_mult"] == pytest.approx(1.20)
    assert result["max_addons"] == 2
    assert result["horizon_signals"] == {20: True, 50: False, 120: True}
    assert result["profile_hint"] in {"base22_equal", "base22_pyramid"}
    assert "COIN_SHORT_HEAT" in result["reason_codes"]
    assert "COIN_STRUCTURAL_EXTENSION" in result["reason_codes"]


def test_fib_retracement_tiers_partially_release_coin_heat_when_macro_open():
    base_cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=True,
        heat_enabled=True,
        gain120_threshold=0.80,
        position120_threshold=None,
        heat_size_mult=0.50,
        heat_spacing_mult=1.20,
        heat_max_addons=2,
        # 本测试隔离空间档：无时间证据时也不衰减空间响应。
        time_score_floor=1.0,
    )

    cases = (
        (0.30, "none", pytest.approx(0.50)),
        (0.40, "0.382", pytest.approx(0.625)),
        (0.55, "0.5", pytest.approx(0.75)),
        (0.65, "0.618", 1.0),
    )
    for fib, tier, expected_size in cases:
        cfg = base_cfg
        windows = {
            120: {
                "bars_available": 120,
                "gain_from_low": 0.90,
                "range_position": max(0.0, 1.0 - fib),
                "fib_retracement": fib,
            }
        }

        result = rp.evaluate_replay_rules(
            direction="LONG",
            asset_class="crypto",
            # ratio=0.20 => 宏观层 risk_on 且允许新仓。
            leader_features={"ratio": 0.20},
            coin_risk={},
            coin_windows=windows,
            config=cfg,
        )

        release = result["release_detail"][120]
        assert release["spatial_tier"] == tier
        assert result["size_mult"] == expected_size
        if tier == "0.618":
            assert result["max_addons"] is None
            assert result["profile_hint"] is None
            assert result["horizon_signals"][120] is False
            assert result["released_horizon_signals"][120] is True
            assert "COIN_STRUCTURAL_FIB_0618_RELEASE" in result["reason_codes"]
            assert "COIN_STRUCTURAL_EXTENSION" not in result["heat_reason_codes"]
        else:
            assert result["horizon_signals"][120] is True
            assert "COIN_STRUCTURAL_EXTENSION" in result["heat_reason_codes"]


def test_depth_and_time_joint_score_requires_both_dimensions():
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=False,
        heat_enabled=True,
        gain120_threshold=0.80,
        position120_threshold=None,
        heat_size_mult=0.50,
        heat_spacing_mult=1.20,
        heat_max_addons=2,
        time_score_floor=0.20,
        time_confirm_threshold=0.55,
        joint_full_release_threshold=0.80,
    )

    def window(time_score_features: dict) -> dict:
        return {
            120: {
                "bars_available": 120,
                "gain_from_low": 0.90,
                "fib_retracement": 0.65,
                "high_age_bars": 5,
                **time_score_features,
            }
        }

    weak_time = window(
        {
            "volatility_contraction_ratio": 1.30,
            "range_narrowing_ratio": 1.30,
            "platform_duration_bars": 2,
            "sma20_hold_bars": 0,
            "sma50_hold_bars": 0,
            "breakout_confirmed": False,
        }
    )
    strong_time = window(
        {
            "volatility_contraction_ratio": 0.65,
            "range_narrowing_ratio": 0.65,
            "platform_duration_bars": 20,
            "sma20_hold_bars": 5,
            "sma50_hold_bars": 5,
            "breakout_confirmed": True,
        }
    )

    weak = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features=None,
        coin_risk={},
        coin_windows=weak_time,
        config=cfg,
    )
    strong = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features=None,
        coin_risk={},
        coin_windows=strong_time,
        config=cfg,
    )

    weak_detail = weak["release_detail"][120]
    strong_detail = strong["release_detail"][120]
    assert weak_detail["time_score"] < 0.55
    assert weak_detail["time_confirmed"] is False
    assert weak_detail["joint_score"] < 0.80
    assert weak["horizon_signals"][120] is True
    assert weak["size_mult"] < 1.0

    assert strong_detail["time_score"] >= 0.55
    assert strong_detail["time_confirmed"] is True
    assert strong_detail["joint_score"] >= 0.80
    assert strong["horizon_signals"][120] is False
    assert strong["released_horizon_signals"][120] is True
    assert strong["size_mult"] == 1.0
    assert "COIN_STRUCTURAL_TIME_RELEASE" in strong["reason_codes"]


def test_depth_only_and_time_only_are_valid_ablation_modes():
    base_window = {
        "bars_available": 120,
        "gain_from_low": 0.90,
        "fib_retracement": 0.10,  # 深度档为 none
        "high_age_bars": 90,
        "volatility_contraction_ratio": 0.60,
        "range_narrowing_ratio": 0.60,
        "platform_duration_bars": 25,
        "sma20_hold_bars": 5,
        "sma50_hold_bars": 5,
        "breakout_confirmed": True,
    }

    def run(mode: str):
        cfg = rp.ReplayRuleConfig(
            enable_quality_gate=False,
            macro_enabled=False,
            heat_enabled=True,
            gain120_threshold=0.80,
            position120_threshold=None,
            release_mode=mode,
            joint_full_release_threshold=0.80,
            heat_size_mult=0.50,
        )
        return rp.evaluate_replay_rules(
            direction="LONG",
            asset_class="crypto",
            leader_features=None,
            coin_risk={},
            coin_windows={120: base_window},
            config=cfg,
        )

    depth_only = run("depth_only")
    time_only = run("time_only")

    assert depth_only["release_detail"][120]["release_mode"] == "depth_only"
    assert depth_only["release_detail"][120]["release_score"] == 0.0
    assert depth_only["horizon_signals"][120] is True
    assert "COIN_STRUCTURAL_FIB" not in " ".join(depth_only["release_reason_codes"])

    assert time_only["release_detail"][120]["time_score"] >= 0.80
    assert time_only["release_detail"][120]["release_score"] >= 0.80
    assert time_only["horizon_signals"][120] is False
    assert time_only["released_horizon_signals"][120] is True
    assert "COIN_STRUCTURAL_TIME_RELEASE" in time_only["release_reason_codes"]
    assert not any("FIB_" in code for code in time_only["release_reason_codes"])


def test_breakout_and_sma_reclaim_are_observable_in_features():
    rows = []
    # 前 25 根在 100 附近横盘，最后一根放量突破到 112；SMA20/SMA50 均被站上。
    for i in range(55):
        if i == 54:
            low, high, close = 101.0, 112.0, 111.0
        elif i >= 30:
            low, high, close = 98.5, 101.5, 100.0
        else:
            low, high, close = 90.0, 100.0, 95.0
        rows.append(_daily_row(i * DAY_MS, low, high, close))

    feat = rp.window_features(rows, end_index=54, window=120)
    assert feat["breakout_confirmed"] is True
    assert feat["breakout_strength_pct"] > 0
    assert feat["sma20_hold_bars"] >= 1
    assert feat["sma50_hold_bars"] >= 1
    assert feat["platform_duration_bars"] >= 5


def test_release_is_withheld_when_macro_blocks_entries():
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=True,
        heat_enabled=True,
        gain120_threshold=0.80,
        position120_threshold=None,
        heat_size_mult=0.50,
    )
    windows = {
        120: {
            "bars_available": 120,
            "gain_from_low": 0.90,
            "fib_retracement": 0.70,
        }
    }

    result = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features={"ratio": 0.70},
        coin_risk={},
        coin_windows=windows,
        config=cfg,
    )

    assert result["allowed"] is False
    assert result["macro_policy"]["new_entries_allowed"] is False
    assert result["horizon_signals"][120] is True
    assert result["released_horizon_signals"][120] is False
    assert result["release_detail"][120]["macro_open"] is False
    assert "COIN_STRUCTURAL_EXTENSION" in result["heat_reason_codes"]
    assert not any("RELEASE" in code for code in result["reason_codes"])


def test_coin_release_mode_allocation_supports_string_and_metadata():
    mode, meta = rp.resolve_coin_release_mode(
        "pump",
        {"PUMP": {"mode": "time_only", "selected_by": "weekly_walk_forward", "week": "2027W01"}},
    )
    assert mode == "time_only"
    assert meta["selected_by"] == "weekly_walk_forward"

    mode, meta = rp.resolve_coin_release_mode("ZEC", {"ZEC": "depth_only"})
    assert mode == "depth_only"
    assert meta == {"mode": "depth_only"}

    mode, meta = rp.resolve_coin_release_mode("BTC", {"ETH": "joint"})
    assert mode == rp.DEFAULT_RELEASE_MODE
    assert meta is None

    mode, _ = rp.resolve_coin_release_mode("BTC", {"BTC": "invalid"})
    assert mode == rp.DEFAULT_RELEASE_MODE


def test_feature_factory_applies_per_coin_weekly_release_mode():
    rows = [
        _daily_row(i * DAY_MS, 95 + (i % 5), 100 + (i % 5), 98 + (i % 5) * 0.2) for i in range(150)
    ]
    factory = rp.RiskLayerFeatureFactory({"BTC": rows})
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=False,
        release_mode="joint",
    )
    hook = factory.make_hook(
        "BTC",
        "crypto",
        cfg,
        release_modes={"BTC": {"mode": "time_only", "selected_by": "weekly-test"}},
    )

    decision = hook({"direction": "LONG", "bar": {"t": rows[-1]["t"]}})
    assert decision["release_mode_selection"]["mode"] == "time_only"
    assert decision["release_mode_selection"]["source"] == "weekly_allocation"
    assert decision["release_detail"][120]["release_mode"] == "time_only"


def test_feature_factory_builds_pit_windows_for_backtest_hook():
    rows = [
        _daily_row(i * DAY_MS, 95 + (i % 5), 100 + (i % 5), 98 + (i % 5) * 0.2) for i in range(150)
    ]
    factory = rp.RiskLayerFeatureFactory(
        {"BTC": rows},
        leader_daily_by_class={"crypto": rows},
    )
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=False,
        heat_enabled=True,
        gain120_threshold=0.80,
        position120_threshold=None,
    )
    hook = factory.make_hook("BTC", "crypto", cfg)

    decision = hook(
        {
            "direction": "LONG",
            "bar": {"t": rows[-1]["t"]},
        }
    )

    assert decision["allowed"] is True
    assert set(decision["release_detail"]) == {20, 50, 120}
    assert decision["release_detail"][120]["time_components"]


def test_optimizer_risk_params_map_to_replay_config_and_ignore_other_keys():
    base = rp.ReplayRuleConfig()
    cfg = rp.config_from_optimized_params(
        base,
        {
            "risk_gain20_threshold": 0.66,
            "risk_time_score_floor": 0.33,
            "risk_heat_max_addons": 2.0,
            "trailing_atr_mult": 1.4,
            "risk_unknown_field": 1,
        },
    )

    assert cfg.gain20_threshold == pytest.approx(0.66)
    assert cfg.time_score_floor == pytest.approx(0.33)
    assert cfg.heat_max_addons == 2
    assert not hasattr(cfg, "unknown_field")


def test_governance_risk_layer_specs_map_to_real_config_fields():
    import strategy_optimizer_governance as gov

    config_fields = {f.name for f in rp.fields(rp.ReplayRuleConfig)}
    risk_keys = [key for key in gov.PARAM_BOUNDS if key.startswith("risk_")]
    assert risk_keys
    for key in risk_keys:
        field_name = gov.PARAM_BOUNDS[key].get("config_field") or key[len("risk_") :]
        assert field_name in config_fields
        spec = gov.PARAM_BOUNDS[key]
        assert spec["min"] <= spec["max"]


def test_evaluator_profile_is_not_applied_without_horizon_signal():
    cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=False,
        heat_enabled=False,
    )

    result = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features=None,
        coin_risk={"recommended_profile": "base22_pyramid"},
        coin_windows={},
        config=cfg,
    )

    assert result["profile_hint"] is None
    assert result["evaluator_profile"] == "base22_pyramid"


def test_missing_leader_can_be_configured_to_block():
    allow_cfg = rp.ReplayRuleConfig(
        enable_quality_gate=False,
        macro_enabled=True,
        macro_missing_action="allow",
        heat_enabled=False,
    )
    block_cfg = replace(allow_cfg, macro_missing_action="block")

    allowed = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features=None,
        coin_risk={},
        coin_windows={},
        config=allow_cfg,
    )
    blocked = rp.evaluate_replay_rules(
        direction="LONG",
        asset_class="crypto",
        leader_features=None,
        coin_risk={},
        coin_windows={},
        config=block_cfg,
    )

    assert allowed["allowed"] is True
    assert "MACRO_LEADER_UNAVAILABLE" in allowed["reason_codes"]
    assert blocked["allowed"] is False
    assert "MACRO_LEADER_UNAVAILABLE" in blocked["reason_codes"]
