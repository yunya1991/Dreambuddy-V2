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
    assert len(S.FACTOR_SEMANTICS) == 36
    assert S.get_semantics("etf_total_flow") is S.FACTOR_SEMANTICS["etf_total_flow"]


def test_every_factor_has_meaning_transmission_and_statistic_basis():
    for name, sem in S.FACTOR_SEMANTICS.items():
        assert sem.factor_name == name
        assert len(sem.economic_meaning) >= 20, name
        assert len(sem.transmission) >= 10, name
        assert len(sem.statistic_basis) >= 6, name
        assert sem.caveats, name
        assert sem.leader_asset == "BTC"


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
    for name in ("news_count_24h", "total_news_records", "days_to_fomc"):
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
    assert S.validate_semantics_registry() == 36
