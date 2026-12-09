"""L3b 同源竞赛层契约测试（四层力量识别第三步 L3 的子步骤）。

约束（契约 §5）：
  - 先跑基线阶梯第一级 `semantics_equal_weight`，组内等权；竞赛只调权重；
  - 敏感度：方向因子 |corr(Δfactor, leader_return)| 或 |beta|；
    位置因子比较极端状态响应（与 |leader_return| 的对应强度）；
    非方向因子不进入方向竞赛；
  - 权重单调、有界（w_min/w_max）、向等权收缩 λ、样本不足退回等权；
  - 质量门前置：不过门者等权或剔除，不参与竞赛；
  - 最小停留：不足 min_dwell_days 时保持上一期权重；
  - 按竞赛组/龙头资产分别分配，组间不混、跨资产不混；
  - 竞赛不改变语义方向：d 仍由 L1 决定，d=0 时高 w 也不能制造方向。
"""

from __future__ import annotations

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import group_competition as G
from dreambuddy_evolution.feature_layer.force_protocol import CompetitionPolicy


def _cfg(
    *,
    shrinkage: float = 0.3,
    weight_floor: float = 0.1,
    weight_cap: float = 0.7,
    min_dwell_days: int = 30,
    **kw,
) -> G.CompetitionConfig:
    policy = CompetitionPolicy(
        min_history=250,
        min_dwell_days=min_dwell_days,
        weight_floor=weight_floor,
        weight_cap=weight_cap,
        shrinkage=shrinkage,
    )
    return G.CompetitionConfig(policy=policy, **kw)


# --------------------------------------------------------------------------- #
# 基线阶梯第一级：组内等权
# --------------------------------------------------------------------------- #
def test_equal_weight_baseline_is_first_ladder_stage():
    weights = G.equal_weight_baseline(["mvrv", "nupl"])
    assert weights == pytest.approx({"mvrv": 0.5, "nupl": 0.5})
    assert G.CompetitionConfig(policy=_cfg().policy).stage == "semantics_equal_weight"


def test_equal_weight_baseline_rejects_empty_group():
    with pytest.raises(ValueError):
        G.equal_weight_baseline([])


# --------------------------------------------------------------------------- #
# 敏感度
# --------------------------------------------------------------------------- #
def test_sensitivity_directional_is_abs_corr():
    rng = np.random.default_rng(7)
    leader = rng.normal(size=300)
    pos = leader * 3.0 + rng.normal(scale=0.01, size=300)
    neg = -leader * 3.0 + rng.normal(scale=0.01, size=300)

    assert G.sensitivity(pos, leader, axis=S.AXIS_DIRECTIONAL) == pytest.approx(1.0, abs=1e-3)
    # 强负相关同样高敏感度：符号不影响“是否值得听”。
    assert G.sensitivity(neg, leader, axis=S.AXIS_DIRECTIONAL) == pytest.approx(1.0, abs=1e-3)


def test_sensitivity_abs_beta_ranks_slope_strength():
    rng = np.random.default_rng(9)
    leader = rng.normal(size=400)
    weak = 0.1 * leader + rng.normal(scale=0.01, size=400)
    strong = 2.0 * leader + rng.normal(scale=0.01, size=400)

    b_weak = G.sensitivity(weak, leader, axis=S.AXIS_DIRECTIONAL, statistic="abs_beta")
    b_strong = G.sensitivity(strong, leader, axis=S.AXIS_DIRECTIONAL, statistic="abs_beta")
    assert b_strong > b_weak * 10


def test_sensitivity_positional_uses_absolute_extreme_response():
    rng = np.random.default_rng(11)
    leader = rng.normal(size=600)
    # 位置因子水平只与“响应幅度”相关，与带符号收益无关。
    level = np.abs(leader) + rng.normal(scale=0.01, size=600)

    directed = G.sensitivity(level, leader, axis=S.AXIS_DIRECTIONAL)
    positional = G.sensitivity(level, leader, axis=S.AXIS_POSITIONAL)
    assert directed < 0.1
    assert positional > 0.9


def test_sensitivity_non_directional_is_nan_and_never_competes():
    series = np.linspace(0.0, 1.0, 100)
    assert np.isnan(G.sensitivity(series, series, axis=S.AXIS_NON_DIRECTIONAL))


def test_sensitivity_insufficient_samples_is_nan():
    assert np.isnan(G.sensitivity([1.0, 2.0, 3.0], [1.0, 2.0, 3.0], axis=S.AXIS_DIRECTIONAL))


# --------------------------------------------------------------------------- #
# 权重映射：单调 / 有界 / 收缩 / 不足退回等权
# --------------------------------------------------------------------------- #
def test_weights_are_monotonic_in_sensitivity():
    alloc = G.allocate_weights(
        {"a": 0.9, "b": 0.1}, _cfg(shrinkage=0.0, weight_floor=0.05, weight_cap=0.95)
    )
    assert alloc.weights["a"] > alloc.weights["b"]
    assert sum(alloc.weights.values()) == pytest.approx(1.0)


def test_weights_respect_floor_and_cap():
    alloc = G.allocate_weights(
        {"a": 0.999, "b": 0.001}, _cfg(shrinkage=0.0, weight_floor=0.2, weight_cap=0.8)
    )
    assert alloc.weights["a"] == pytest.approx(0.8)
    assert alloc.weights["b"] == pytest.approx(0.2)
    assert sum(alloc.weights.values()) == pytest.approx(1.0)


def test_shrinkage_pulls_weights_toward_equal():
    members = {"a": 0.9, "b": 0.1}
    raw = G.allocate_weights(members, _cfg(shrinkage=0.0, weight_floor=0.05, weight_cap=0.95))
    shrunk = G.allocate_weights(members, _cfg(shrinkage=0.5, weight_floor=0.05, weight_cap=0.95))
    fully = G.allocate_weights(members, _cfg(shrinkage=1.0, weight_floor=0.05, weight_cap=0.95))

    assert abs(shrunk.weights["a"] - 0.5) < abs(raw.weights["a"] - 0.5)
    assert fully.weights == pytest.approx({"a": 0.5, "b": 0.5})


def test_flat_or_missing_sensitivity_falls_back_to_equal_weight():
    alloc = G.allocate_weights({"a": 0.0, "b": 0.0}, _cfg(shrinkage=0.0))
    assert alloc.insufficient is True
    assert alloc.weights == pytest.approx({"a": 0.5, "b": 0.5})


def test_single_member_group_is_not_competed():
    alloc = G.allocate_weights({"mvrv": 0.8}, _cfg())
    assert alloc.competition_applied is False
    assert alloc.weights == pytest.approx({"mvrv": 1.0})


# --------------------------------------------------------------------------- #
# 质量门前置
# --------------------------------------------------------------------------- #
def test_quality_gate_failure_excludes_member_from_competition():
    alloc = G.allocate_weights(
        {"a": 0.9, "b": 0.2, "c": 0.1},
        _cfg(shrinkage=0.0, weight_floor=0.05, weight_cap=0.95),
        gate_passed={"a": True, "b": True, "c": False},
    )
    assert alloc.excluded == ("c",)
    assert alloc.weights["c"] < 1.0 / 3.0  # 不过门者退回等权，不参与竞赛
    assert alloc.weights["a"] > alloc.weights["b"]
    assert sum(alloc.weights.values()) == pytest.approx(1.0)


def test_fewer_than_two_eligible_members_falls_back_to_equal_weight():
    alloc = G.allocate_weights(
        {"a": 0.9, "b": 0.1},
        _cfg(shrinkage=0.0),
        gate_passed={"a": True, "b": False},
    )
    assert alloc.insufficient is True
    assert alloc.weights == pytest.approx({"a": 0.5, "b": 0.5})


# --------------------------------------------------------------------------- #
# 最小停留
# --------------------------------------------------------------------------- #
def test_min_dwell_holds_previous_weights_before_window_elapses():
    prev = {"a": 0.5, "b": 0.5}
    frozen = G.allocate_weights(
        {"a": 0.9, "b": 0.1},
        _cfg(shrinkage=0.0, min_dwell_days=30),
        prev_weights=prev,
        days_since_review=12,
    )
    assert frozen.dwell_frozen is True
    assert frozen.weights == pytest.approx(prev)

    updated = G.allocate_weights(
        {"a": 0.9, "b": 0.1},
        _cfg(shrinkage=0.0, min_dwell_days=30),
        prev_weights=prev,
        days_since_review=30,
    )
    assert updated.dwell_frozen is False
    assert updated.weights["a"] > 0.5


# --------------------------------------------------------------------------- #
# 分组：组内竞赛、组间/跨资产不混
# --------------------------------------------------------------------------- #
def test_groups_are_allocated_independently_without_cross_asset_mixing():
    groups = {
        "BTC::mvrv_nupl": {"mvrv": 0.85, "nupl": 0.15},
        "ETH::mvrv_nupl": {"mvrv": 0.15, "nupl": 0.85},
    }
    allocs = G.allocate_groups(groups, _cfg(shrinkage=0.0, weight_floor=0.05, weight_cap=0.95))

    btc = allocs["BTC::mvrv_nupl"].weights
    eth = allocs["ETH::mvrv_nupl"].weights
    assert btc["mvrv"] > btc["nupl"]
    assert eth["nupl"] > eth["mvrv"]
    assert sum(btc.values()) == pytest.approx(1.0)
    assert sum(eth.values()) == pytest.approx(1.0)


def test_competition_key_includes_leader_asset_and_skips_single_factor():
    assert G.competition_key(S.get_semantics("mvrv")) == "BTC::mvrv_nupl"
    assert G.competition_key(S.get_semantics("etf_total_flow")) is None


# --------------------------------------------------------------------------- #
# 竞赛不改变方向
# --------------------------------------------------------------------------- #
def test_competition_never_changes_direction():
    direction = np.array([-1, 0, 1])
    strength = np.array([0.9, 0.9, 0.9])

    contribution = G.signed_contribution(direction, strength, 0.9)
    assert contribution[0] < 0  # 空头保持为空头
    assert contribution[1] == 0.0  # d=0 时高 w 也不能制造方向
    assert contribution[2] > 0  # 多头保持为多头


# --------------------------------------------------------------------------- #
# 配置校验
# --------------------------------------------------------------------------- #
def test_config_rejects_unknown_stage_and_statistic():
    with pytest.raises(ValueError):
        G.CompetitionConfig(policy=_cfg().policy, stage="not_a_stage")
    with pytest.raises(ValueError):
        G.CompetitionConfig(policy=_cfg().policy, statistic="pearson_raw")
    with pytest.raises(ValueError):
        G.CompetitionConfig(policy=_cfg().policy, min_samples=1)
