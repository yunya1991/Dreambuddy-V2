"""资产类别配额（配比制）测试。

覆盖：可投资本公式、按 allocation 分摊、超配额只禁该类、低于最小名义、
stale 降一档、方向偏置不 veto。
"""

from dreambuddy_evolution.adapters.asset_class_quota import (
    apply_direction_bias_range,
    apply_elastic_constraints,
    build_quota_plan,
    direction_policy,
    evaluate_entry,
)


def test_quota_plan_formula():
    """可投资本 = 总权益 × 杠杆 × band_upper × exposure_hint。"""
    plan = build_quota_plan(
        total_equity=1000.0,
        leverage=5.0,
        band_upper_pct=55.0,
        exposure_hint=0.5,
        allocation={"crypto_usdt": 0.5, "us_stock": 0.3, "precious_metal": 0.2},
    )
    # 1000 × 5 × 0.55 × 0.5 = 1375
    assert plan["investable_notional"] == 1375.0
    assert plan["quota"]["crypto_usdt"] == 687.5
    assert plan["quota"]["us_stock"] == 412.5
    assert plan["quota"]["precious_metal"] == 275.0


def test_quota_plan_stale_halves_exposure():
    """数据 stale → exposure_hint 减半，不转全禁。"""
    fresh = build_quota_plan(total_equity=1000.0, band_upper_pct=55.0, exposure_hint=0.5)
    stale = build_quota_plan(
        total_equity=1000.0, band_upper_pct=55.0, exposure_hint=0.5, stale=True
    )
    assert stale["investable_notional"] == fresh["investable_notional"] / 2
    assert stale["exposure_hint"] == 0.25


def test_quota_plan_missing_allocation_is_equal_weight():
    """allocation 缺失 → 均分，不阻断。"""
    plan = build_quota_plan(total_equity=900.0, leverage=1.0, band_upper_pct=100.0)
    assert abs(plan["allocation"]["crypto_usdt"] - 1 / 3) < 1e-3
    assert plan["quota"]["crypto_usdt"] == 300.0


def test_evaluate_allows_within_quota():
    plan = build_quota_plan(total_equity=1000.0, band_upper_pct=100.0)
    out = evaluate_entry(
        asset_class="crypto_usdt",
        requested_notional=100.0,
        used_notional_by_class={"crypto_usdt": 1000.0},
        plan=plan,
        min_notional=50.0,
    )
    assert out["decision"] == "allow"
    assert out["allowed_notional"] == 100.0


def test_evaluate_blocks_only_over_quota_class():
    """配额用尽 → 只锁该类，其他类仍可开。"""
    plan = build_quota_plan(total_equity=300.0, leverage=1.0, band_upper_pct=100.0)
    over = evaluate_entry(
        asset_class="crypto_usdt",
        requested_notional=100.0,
        used_notional_by_class={"crypto_usdt": 100.0},
        plan=plan,
        min_notional=50.0,
    )
    assert over["decision"] == "block_over_quota"
    assert over["allowed_notional"] == 0.0
    other = evaluate_entry(
        asset_class="us_stock",
        requested_notional=100.0,
        used_notional_by_class={"crypto_usdt": 100.0},
        plan=plan,
        min_notional=50.0,
    )
    assert other["decision"] == "allow"


def test_evaluate_clamps_to_remaining():
    plan = build_quota_plan(
        total_equity=120.0,
        leverage=1.0,
        band_upper_pct=100.0,
        allocation={"crypto_usdt": 1.0},
    )
    out = evaluate_entry(
        asset_class="crypto_usdt",
        requested_notional=100.0,
        used_notional_by_class={"crypto_usdt": 80.0},
        plan=plan,
        min_notional=10.0,
    )
    assert out["decision"] == "allow_clamped"
    assert out["allowed_notional"] == 40.0


def test_evaluate_suppressed_below_floor():
    plan = build_quota_plan(
        total_equity=120.0,
        leverage=1.0,
        band_upper_pct=100.0,
        allocation={"crypto_usdt": 1.0},
    )
    out = evaluate_entry(
        asset_class="crypto_usdt",
        requested_notional=100.0,
        used_notional_by_class={"crypto_usdt": 115.0},
        plan=plan,
        min_notional=10.0,
    )
    assert out["decision"] == "constraint_suppressed"
    assert out["allowed_notional"] == 0.0


def test_evaluate_fail_open_without_plan():
    out = evaluate_entry(
        asset_class="crypto_usdt",
        requested_notional=100.0,
        used_notional_by_class={},
        plan=None,
        min_notional=50.0,
    )
    assert out["decision"] == "allow"


def test_direction_policy_no_veto():
    aligned = direction_policy(
        "long", {"long": 0.8, "short": 0.0, "neutral": 0.2, "dominant": "long"}
    )
    assert aligned["multiplier"] == 1.24
    opposite = direction_policy(
        "long", {"long": 0.1, "short": 0.9, "neutral": 0.0, "dominant": "short"}
    )
    assert opposite["multiplier"] == 0.6
    assert opposite["probe_only"] is False
    neutral = direction_policy(
        "long", {"long": 0.01, "short": 0.0, "neutral": 0.99, "dominant": "neutral"}
    )
    assert neutral["probe_only"] is True


# ── 40 direction_bias_range 方案A（与 13 constraint_envelope 口径一致）──────────


def test_direction_bias_range_long_clips_to_hi():
    """long confidence=0.9 超 hi=0.2 → multiplier=0.2/0.9（只收紧）。"""
    out = apply_direction_bias_range("long", 0.9, (-0.3, 0.2))
    assert out["multiplier"] == 0.2 / 0.9
    assert out["multiplier"] < 1.0
    assert out["bias_before"] == 0.9
    assert out["bias_after"] == 0.2


def test_direction_bias_range_short_clips_to_abs_lo():
    """short confidence=0.9 → net=-0.9 clamp 到 lo=-0.3 → multiplier=0.3/0.9。"""
    out = apply_direction_bias_range("short", 0.9, (-0.3, 0.2))
    assert abs(out["multiplier"] - 0.3 / 0.9) < 1e-9
    assert out["bias_before"] == -0.9
    assert out["bias_after"] == -0.3


def test_direction_bias_range_within_range_unchanged():
    """confidence 在区间内 → multiplier=1.0（不放大）。"""
    out = apply_direction_bias_range("long", 0.1, (-0.3, 0.2))
    assert out["multiplier"] == 1.0
    assert out["reason"] == "within_range"


def test_direction_bias_range_missing_is_fail_open():
    """range 缺失 → multiplier=1.0，不阻断。"""
    assert apply_direction_bias_range("long", 0.9, None)["multiplier"] == 1.0
    assert apply_direction_bias_range("long", 0.9, {})["multiplier"] == 1.0


def test_direction_bias_range_zero_confidence_no_div_zero():
    """confidence<=0 → multiplier=1.0（避免除零）。"""
    assert apply_direction_bias_range("long", 0.0, (-0.3, 0.2))["multiplier"] == 1.0


# ── 统一弹性钳位 apply_elastic_constraints（唯一决策入口）────────────────────


def _mc(**over):
    base = {
        "mode": "live",
        "per_symbol_pct": 0.06,
        "gross_exposure_pct": 0.35,
        "concentration_cap": 0.30,
        # 当前 cls 已解出的 range 行（entry_loop 调用前从 dict 取 coin_cls 对应行）
        "direction_bias_range": (-0.3, 0.2),
    }
    base.update(over)
    return base


def _pos(*, by_symbol=None, gross=0.0, long=0.0, short=0.0):
    return {
        "by_class": {},
        "by_symbol": by_symbol or {},
        "by_direction": {"long": long, "short": short},
        "gross": gross,
    }


def test_elastic_per_symbol_clamps_to_cap_minus_existing():
    """equity=10000 → per_symbol 上限 600；existing 500 → room 100。"""
    out = apply_elastic_constraints(
        notional=200.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.1,  # 在 bias 区间内，不缩放
        mc=_mc(),
        positions=_pos(by_symbol={"BTC": 500.0}),
        min_notional=10.0,
    )
    assert out["notional"] == 100.0
    assert out["blocked"] is False


def test_elastic_gross_clamps_to_remaining():
    """gross 上限 3500；已用 3400 → room 100。"""
    out = apply_elastic_constraints(
        notional=200.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.1,
        mc=_mc(),
        positions=_pos(gross=3400.0),
        min_notional=10.0,
    )
    assert out["notional"] == 100.0


def test_elastic_concentration_limits_same_direction():
    """B1：单方向上限 3000；同向已用 2900 → room 100。"""
    out = apply_elastic_constraints(
        notional=200.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.1,
        mc=_mc(),
        positions=_pos(long=2900.0),
        min_notional=10.0,
    )
    assert out["notional"] == 100.0


def test_elastic_concentration_opposite_direction_not_counted():
    """反向持仓不计入同向集中度：已用 short 2900，开 long 不受 concentration 限。"""
    out = apply_elastic_constraints(
        notional=500.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.1,
        mc=_mc(),
        positions=_pos(short=2900.0),
        min_notional=10.0,
    )
    # 仅 per_symbol 600 为有效上限 → 500 放行
    assert out["notional"] == 500.0


def test_elastic_takes_min_of_all_constraints():
    """多约束同时生效取最紧：per_symbol room 600、gross room 100 → 100。"""
    out = apply_elastic_constraints(
        notional=500.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.1,
        mc=_mc(),
        positions=_pos(gross=3400.0),
        min_notional=10.0,
    )
    assert out["notional"] == 100.0


def test_elastic_direction_bias_scales_before_ceilings():
    """先方向缩放再取天花板：conf 0.9 → ×0.2/0.9；per_symbol 上限 600 → 最终 600×(0.2/0.9)?"""
    # notional 2000, conf 0.9 → 缩放后 2000*0.2/0.9≈444.4；per_symbol room 600 → 取 444.4
    out = apply_elastic_constraints(
        notional=2000.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.9,
        mc=_mc(),
        positions=_pos(),
        min_notional=10.0,
    )
    expected = 2000.0 * 0.2 / 0.9
    assert abs(out["notional"] - expected) < 1e-6
    assert out["notional"] < 600.0  # 缩放后低于 per_symbol 上限


def test_elastic_missing_fields_fail_open():
    """mc 缺字段 → 对应钳位跳过，不阻断。"""
    out = apply_elastic_constraints(
        notional=5000.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.1,
        mc={"mode": "live"},  # 无 caps
        positions=_pos(),
        min_notional=10.0,
    )
    assert out["notional"] == 5000.0
    assert out["blocked"] is False


def test_elastic_shadow_passthrough():
    """mode=shadow → 不钳位（只观测），透传原 notional。"""
    out = apply_elastic_constraints(
        notional=5000.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.9,
        mc=_mc(mode="shadow"),
        positions=_pos(gross=4000.0),
        min_notional=10.0,
    )
    assert out["notional"] == 5000.0


def test_elastic_blocks_when_room_below_min_notional():
    """钳位后低于最小名义 → blocked。"""
    out = apply_elastic_constraints(
        notional=200.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.1,
        mc=_mc(),
        positions=_pos(gross=3495.0),  # room 5 < min 10
        min_notional=10.0,
    )
    assert out["blocked"] is True
    assert out["notional"] == 0.0


def test_elastic_legacy_plain_dict_positions_is_fail_open():
    """向后兼容：positions 是旧 plain by_class dict（无 by_symbol 等）→ 新钳位跳过。"""
    out = apply_elastic_constraints(
        notional=5000.0,
        equity=10000.0,
        symbol="BTC",
        direction="long",
        confidence=0.1,
        mc=_mc(),
        positions={"crypto_usdt": 1000.0},  # 旧格式
        min_notional=10.0,
    )
    assert out["notional"] == 5000.0
