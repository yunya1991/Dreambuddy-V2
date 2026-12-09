"""L2/L3 力量协议契约测试：补全轨迹对象、位置因子去重、竞赛稳定性与基线阶梯。"""

import pytest

from dreambuddy_evolution.feature_layer import force_protocol as P


def test_l2_measures_factor_own_series_not_price():
    assert P.TRAJECTORY_OBJECT == "factor_own_series"
    assert P.PRICE_TRAJECTORY_ROLE == "background_only"


def test_l2_can_only_confirm_or_attenuate_not_flip():
    assert P.TRAJECTORY_MULTIPLIERS["confirm"] == 1.0
    assert P.TRAJECTORY_MULTIPLIERS["neutral"] == 0.5
    assert P.TRAJECTORY_MULTIPLIERS["contradict"] == 0.0
    assert min(P.TRAJECTORY_MULTIPLIERS.values()) >= 0.0


def test_positional_rule_uses_tail_distance_not_double_count():
    rule = P.PositionalStrengthRule(upper_tail=0.90, lower_tail=0.10)
    assert rule.map(0.95) == (-1, pytest.approx(0.5))
    assert rule.map(0.99) == (-1, pytest.approx(0.9))
    assert rule.map(0.05) == (1, pytest.approx(0.5))
    assert rule.map(0.01) == (1, pytest.approx(0.9))
    assert rule.map(0.50) == (0, 0.0)
    assert rule.map(0.90) == (-1, 0.0)
    assert rule.map(0.10) == (1, 0.0)


def test_positional_rule_rejects_invalid_inputs():
    with pytest.raises(ValueError):
        P.PositionalStrengthRule(upper_tail=0.5, lower_tail=0.5)
    rule = P.PositionalStrengthRule()
    with pytest.raises(ValueError):
        rule.map(-0.1)
    with pytest.raises(ValueError):
        rule.map(1.1)


def test_competition_policy_requires_sane_bounds():
    policy = P.CompetitionPolicy(
        min_history=250,
        min_dwell_days=30,
        weight_floor=0.1,
        weight_cap=0.6,
        shrinkage=0.3,
    )
    assert policy.quality_gates == P.QUALITY_GATES
    with pytest.raises(ValueError):
        P.CompetitionPolicy(250, 30, 0.6, 0.1, 0.3)
    with pytest.raises(ValueError):
        P.CompetitionPolicy(0, 30, 0.1, 0.6, 0.3)
    with pytest.raises(ValueError):
        P.CompetitionPolicy(250, 0, 0.1, 0.6, 0.3)
    with pytest.raises(ValueError):
        P.CompetitionPolicy(250, 30, 0.1, 0.6, 1.5)


def test_baseline_ladder_is_ordered_and_ablative():
    assert P.BASELINE_LADDER == (
        "semantics_equal_weight",
        "plus_history_strength",
        "plus_group_competition",
        "plus_va_modifier",
    )
    assert len(set(P.BASELINE_LADDER)) == len(P.BASELINE_LADDER)


def test_quality_gates_are_explicit():
    assert set(P.QUALITY_GATES) == {
        "coverage",
        "pit_safe",
        "not_stale",
        "not_degenerate",
        "min_history",
    }
