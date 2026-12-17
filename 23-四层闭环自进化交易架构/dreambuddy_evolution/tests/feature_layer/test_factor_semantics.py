"""WP-R2.5：八维因子金融语义契约测试。

语义契约回答“因子变化代表什么多空力量”，不以 IC、回测收益或未来价格方向
作为录用标准；价格与语义方向背离不构成语义错误。
"""

import pytest

from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import processing_registry as PR

EXPECTED_FACTORS = set(PR.PROCESSING_REGISTRY)


def test_semantics_covers_every_registered_factor():
    assert set(S.FACTOR_SEMANTICS) == EXPECTED_FACTORS
    assert len(S.FACTOR_SEMANTICS) == len(EXPECTED_FACTORS)
    assert S.get_semantics("etf_total_flow") is S.FACTOR_SEMANTICS["etf_total_flow"]


def test_every_factor_has_meaning_transmission_and_statistic_basis():
    for name, sem in S.FACTOR_SEMANTICS.items():
        assert sem.factor_name == name
        assert len(sem.economic_meaning) >= 20, name
        assert len(sem.transmission) >= 10, name
        assert len(sem.statistic_basis) >= 6, name
        assert sem.caveats, name
        assert sem.leader_asset in {"BTC", "XAU", "XCU", "CL", "US500", "NVDA"}, name


def test_axis_polarity_extremum_are_consistent():
    for name, sem in S.FACTOR_SEMANTICS.items():
        if sem.force_axis == S.AXIS_NON_DIRECTIONAL:
            assert sem.direction_polarity == S.POLARITY_NONE, name
        if sem.force_axis == S.AXIS_POSITIONAL:
            assert sem.direction_polarity == S.POLARITY_NONE, name
            assert sem.extremum_reading in {
                S.EXTREMUM_REVERSAL,
                S.EXTREMUM_TWO_SIDED,
            }, name
        if sem.force_axis == S.AXIS_DIRECTIONAL:
            assert sem.direction_polarity != S.POLARITY_NONE, name
            assert sem.force_expression not in {
                "",
                "none",
                "attention_only",
                "volatility_only",
            }, name


def test_etf_outflow_is_sell_pressure_even_if_price_rises():
    sem = S.get_semantics("etf_total_flow")
    assert sem.force_channel == S.CHANNEL_FLOW
    assert sem.direction_polarity == S.POLARITY_SAME
    assert "流出" in sem.direction_rule
    assert "卖压" in sem.direction_rule
    assert any("背离" in c or "上涨" in c for c in sem.caveats)
    assert sem.force_expression.startswith("sign(")


def test_exchange_inflow_is_opposite_sign():
    sem = S.get_semantics("exchange_inflow_24h")
    assert sem.direction_polarity == S.POLARITY_OPPOSITE
    assert "卖压" in sem.direction_rule
    assert sem.force_expression.startswith("-sign(")


def test_funding_rate_has_dual_channel_and_no_simple_bearish_claim():
    sem = S.get_semantics("funding_rate")
    assert sem.force_channel == S.CHANNEL_CROWDING
    assert sem.extremum_reading == S.EXTREMUM_TWO_SIDED
    assert any("不等于必跌" in c for c in sem.caveats)


def test_open_interest_requires_price_pairing():
    sem = S.get_semantics("open_interest")
    assert sem.direction_polarity == S.POLARITY_CONDITIONAL
    assert "btc_trailing_1d_log_return" in sem.requires_pairing
    assert "价涨" in sem.direction_rule


def test_valuation_factors_are_positional_reversal_and_compete():
    mvrv = S.get_semantics("mvrv")
    nupl = S.get_semantics("nupl")
    assert mvrv.force_channel == S.CHANNEL_VALUATION
    assert mvrv.extremum_reading == S.EXTREMUM_REVERSAL
    assert mvrv.competition_group == nupl.competition_group == "mvrv_nupl"
    caveats = " ".join(mvrv.caveats + nupl.caveats)
    assert "竞赛" in caveats
    assert "同权重复计权" in caveats


def test_competition_groups_have_at_least_two_members():
    groups: dict[str, list[str]] = {}
    for name, sem in S.FACTOR_SEMANTICS.items():
        if sem.competition_group:
            groups.setdefault(sem.competition_group, []).append(name)
    assert groups
    for group, members in groups.items():
        assert len(members) >= 2, (group, members)


def test_fg_volatility_is_inverted_dvol_percentile_and_child_of_dvol():
    """来源口径是 DVOL 365 日反向分位，不是“情绪自身波动率”。"""
    sem = S.get_semantics("fg_volatility")
    assert "DVOL" in sem.economic_meaning
    assert "反向" in sem.economic_meaning
    assert sem.parent_factor == "dvol_btc"
    assert sem.competition_group == "vol_fear"
    assert sem.force_axis == S.AXIS_NON_DIRECTIONAL


def test_sth_semantics_describes_real_utxo_age_cohort_without_proxy_claims():
    sem = S.get_semantics("sth_supply_pct")
    profit_sem = S.get_semantics("profit_supply_pct")
    text = " ".join(
        (
            sem.display_name,
            sem.economic_meaning,
            sem.direction_rule,
            sem.extremum_rule,
            sem.force_expression,
            sem.transmission,
            sem.traditional_analog,
            sem.statistic_basis,
            *sem.caveats,
            *profit_sem.caveats,
        )
    )

    assert sem.display_name == "短期持有者供给占比（UTXO<155天近似）"
    assert "UTXO<155天" in sem.economic_meaning
    assert "流通供给" in sem.economic_meaning
    assert "Kote" in text
    assert "Glassnode" in text and "实体口径" in text
    assert "自转账" in text and "交易所内部转账" in text
    assert "0.55" not in text
    assert "逐点共线" not in text
    assert "同源派生代理" not in text
    assert "父因子" not in text
    assert "训练保留旧盈利供给公式代理" in sem.caveats[-1]
    assert "不作为本卡片的年龄观测回退" in sem.caveats[-1]
    assert sem.force_axis == S.AXIS_NON_DIRECTIONAL
    assert sem.direction_polarity == S.POLARITY_NONE
    assert sem.extremum_reading == S.EXTREMUM_NA
    assert sem.parent_factor == ""
    assert sem.zero_weight is True
    assert any("不独立计权" in c for c in sem.caveats)


def test_same_source_caveats_are_competition_based():
    for name in (
        "fear_greed",
        "fg_momentum",
        "fg_volatility",
        "fg_capital_flow",
        "fg_funding",
    ):
        assert "竞赛" in " ".join(S.get_semantics(name).caveats), name


def test_news_and_event_timing_are_non_directional():
    for name in (
        "news_count_24h",
        "total_news_records",
        "days_to_fomc",
        # P0-D D2（2026-12-17）：各类市场级 GDELT 新闻量只表征注意力
        "gold_news_volume",
        "copper_news_volume",
        "oil_news_volume",
        "equity_news_volume",
        "nvda_news_volume",
        # P0-D D3（2026-12-17）：原油 C7 流动性代理（持仓量）不指多空
        "wti_open_interest",
    ):
        sem = S.get_semantics(name)
        assert sem.force_axis == S.AXIS_NON_DIRECTIONAL, name
        assert sem.direction_polarity == S.POLARITY_NONE, name
        assert sem.force_expression in {"attention_only", "none"}, name


def test_dataclass_rejects_invalid_enum():
    with pytest.raises(ValueError):
        S.FactorSemantics(
            factor_name="x",
            dimension="C1",
            display_name="x",
            economic_meaning="x" * 20,
            force_channel=S.CHANNEL_FLOW,
            force_axis="wrong",
            direction_polarity=S.POLARITY_SAME,
            direction_rule="x",
            extremum_reading=S.EXTREMUM_CONTINUATION,
            extremum_rule="x",
            force_expression="sign(x)",
            transmission="x" * 10,
            traditional_analog="x",
            statistic_basis="x" * 6,
            caveats=("x",),
            data_form="flow",
        )


def test_semantics_hash_is_stable_and_covers_all_entries():
    assert len(S.semantics_hash()) == 64
    assert S.semantics_hash() == S.semantics_hash()
    assert S.validate_semantics_registry() == len(S.FACTOR_SEMANTICS)


_POSITIONAL = {
    "fear_greed",
    "profit_supply_pct",
    "mvrv",
    "nupl",
    "puell_multiple",
    "reserve_risk",
    # C2 扩容（2026-12-12）
    "opt_put_call_oi_ratio",
    # 多资产类别（2026-12-17）：CBOE put/call 水平读恐慌/自满
    "cboe_index_pc_ratio",
    "cboe_total_pc_ratio",
    # P0-D D1（2026-12-17）：GVZ/OVX 商品隐含波动率水平读恐慌/自满
    "gold_implied_vol",
    "oil_implied_vol",
}


def test_positional_factors_declare_explicit_level_direction():
    """位置因子必须显式声明水平方向：低分位=买盘/支撑(+1)，高分位=卖压/阻力(-1)。"""
    positional = {n for n, s in S.FACTOR_SEMANTICS.items() if s.force_axis == S.AXIS_POSITIONAL}
    assert positional == _POSITIONAL
    for name in _POSITIONAL:
        sem = S.FACTOR_SEMANTICS[name]
        # 变化方向极性保持 none：变化不贡献方向，方向由水平给出，两者不混用
        assert sem.direction_polarity == S.POLARITY_NONE, name
        assert sem.level_polarity in {S.LEVEL_INVERSE, S.LEVEL_SAME}, name
        assert sem.level_direction_rule, name
        assert "+1" in sem.level_direction_rule and "-1" in sem.level_direction_rule, name
        assert sem.force_expression.startswith("level_map("), name


def test_non_positional_factors_carry_no_level_polarity():
    for name, sem in S.FACTOR_SEMANTICS.items():
        if sem.force_axis != S.AXIS_POSITIONAL:
            assert sem.level_polarity == S.LEVEL_NONE, name
            assert sem.level_direction_rule == "", name


def test_positional_direction_not_double_counted():
    """位置因子方向只在尾部出现、强度是尾深，避免 d×s 双重放大。"""
    from dreambuddy_evolution.feature_layer.force_protocol import PositionalStrengthRule

    rule = PositionalStrengthRule()
    assert rule.map(0.5) == (0, 0.0)  # 中间区间无方向无强度
    d_low, s_low = rule.map(0.05)
    d_lower, s_lower = rule.map(0.01)
    assert d_low == d_lower == 1 and s_lower > s_low  # 越低分位买盘越强
    d_high, s_high = rule.map(0.95)
    d_higher, s_higher = rule.map(0.99)
    assert d_high == d_higher == -1 and s_higher > s_high  # 越高分位卖压越强
    for name in ("mvrv", "nupl", "fear_greed"):
        expr = S.get_semantics(name).force_expression
        assert "* 2" not in expr and "0.5" not in expr, name


def test_positional_without_level_polarity_is_rejected():
    with pytest.raises(ValueError):
        S.FactorSemantics(
            factor_name="x",
            dimension="C6",
            display_name="x",
            economic_meaning="x" * 20,
            force_channel=S.CHANNEL_VALUATION,
            force_axis=S.AXIS_POSITIONAL,
            direction_polarity=S.POLARITY_NONE,
            direction_rule="x",
            extremum_reading=S.EXTREMUM_REVERSAL,
            extremum_rule="x",
            force_expression="level_map(x)",
            transmission="x" * 10,
            traditional_analog="x",
            statistic_basis="x" * 6,
            caveats=("x",),
            data_form=S.DATA_STOCK,
        )


def test_c1_conditional_direction_rules_declared():
    """2026-12-11：LSR/funding 极值反转、OI 价格四象限，作为 conditional 的可执行规则。"""
    lsr = S.FACTOR_SEMANTICS["long_short_ratio"]
    funding = S.FACTOR_SEMANTICS["funding_rate"]
    oi = S.FACTOR_SEMANTICS["open_interest"]
    assert lsr.direction_polarity == S.POLARITY_CONDITIONAL
    assert funding.direction_polarity == S.POLARITY_CONDITIONAL
    assert oi.direction_polarity == S.POLARITY_CONDITIONAL
    assert lsr.conditional_rule == S.CONDITIONAL_EXTREME_REVERSAL
    assert funding.conditional_rule == S.CONDITIONAL_EXTREME_REVERSAL
    assert oi.conditional_rule == S.CONDITIONAL_OI_PRICE_QUADRANT
    assert lsr.conditional_center == 1.0
    assert funding.conditional_center == 0.0
    assert 0.5 < lsr.conditional_quantile < 1.0
    # 清算按变化量定向：多头清算上升=强制卖出（-1），尾部衰竭反转
    assert S.FACTOR_SEMANTICS["liq_long_24h"].conditional_rule == (
        S.CONDITIONAL_EXTREME_REVERSAL_CHANGE
    )
    assert S.FACTOR_SEMANTICS["liq_long_24h"].conditional_normal_sign == -1.0
    assert S.FACTOR_SEMANTICS["liq_short_24h"].conditional_normal_sign == 1.0
    assert S.FACTOR_SEMANTICS["fg_funding"].conditional_rule == S.CONDITIONAL_EXTREME_REVERSAL
