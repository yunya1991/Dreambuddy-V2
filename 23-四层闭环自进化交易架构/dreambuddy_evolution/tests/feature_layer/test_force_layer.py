"""四层力量投影编排契约测试。

覆盖：
  - 方向因子 d=极性×变化符号，L2 反向只降到 0、不反手；
  - 位置因子低分位=买盘(+1)、高分位=卖压(-1)，中间区间 d=0；
  - 条件极性/非方向不赋方向，后者 force=0；
  - force = d·s·m·(1+αc)，|c|≤1、α≤αmax 且不改符号；
  - 缺口/样本不足保留 NaN；
  - 历史前缀不变；
  - 竞赛权重等权回退、有界、质量门。
"""

from __future__ import annotations

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import force_layer as F
from dreambuddy_evolution.feature_layer import group_competition as G


def _ts(n: int) -> np.ndarray:
    return np.arange(n, dtype=np.int64) * 86400 + 86399


def _meta(n: int = 300, *, status: str = "available", pit: bool = False, deg: float = 0.0):
    return {
        "status": status,
        "pit_unsafe": pit,
        "degenerate_ratio": deg,
        "n_points": n,
        "coverage_ratio": 1.0,
    }


def _policy(**kw) -> F.ForcePolicy:
    base = {
        "strength": __import__(
            "dreambuddy_evolution.feature_layer.historical_strength", fromlist=["StrengthPolicy"]
        ).StrengthPolicy(
            percentile_window=60,
            min_samples=20,
            horizon_days=1,
            flow_window=3,
        ),
        "va": __import__(
            "dreambuddy_evolution.feature_layer.va_modifier", fromlist=["VAPolicy"]
        ).VAPolicy(scale_window=10, min_samples=3),
        "sensitivity_window": 60,
        "sensitivity_min_samples": 10,
    }
    base.update(kw)
    return F.ForcePolicy(**base)


def _force(name: str, vals, agg: str, native: str = "1d", meta: dict | None = None):
    return F.evaluate_factor_force(
        vals,
        _ts(len(vals)),
        semantics=S.get_semantics(name),
        native_frequency=native,
        agg_semantic=agg,
        metadata=meta or _meta(len(vals)),
        leader_returns={},
        policy=_policy(),
    )


def _last_finite(arr):
    finite = np.flatnonzero(np.isfinite(arr))
    return float(arr[finite[-1]]) if finite.size else float("nan")


def test_directional_same_sign_positive_flow_gives_positive_force():
    vals = np.full(80, 10.0)
    ff = _force("etf_total_flow", vals, "flow")
    assert _last_finite(ff.direction) == 1.0
    assert _last_finite(ff.strength) > 0.0
    assert _last_finite(ff.force) > 0.0
    assert ff.available is True


def test_l2_contradict_only_zeros_force_never_flips():
    # 流入上升对交易所流入是空头语义；自身轨迹却是上升 → L2 contradict → force=0。
    vals = np.linspace(1.0, 100.0, 80)
    ff = _force("exchange_inflow_24h", vals, "rolling_24h", native="4h")
    assert _last_finite(ff.direction) == -1.0
    assert str(ff.verdict[-1]) == "contradict"
    assert _last_finite(ff.force) == 0.0


def test_positional_inverse_low_and_high_tails():
    # 最新值落在历史低位 → 买盘/支撑(+1)；最新值落在历史高位 → 卖压/阻力(-1)。
    low = np.linspace(2.0, 1.0, 120)
    low_ff = _force("mvrv", low, "stock")
    assert _last_finite(low_ff.direction) == 1.0
    assert _last_finite(low_ff.strength) > 0.0

    high = np.linspace(1.0, 2.0, 120)
    high_ff = _force("mvrv", high, "stock")
    assert _last_finite(high_ff.direction) == -1.0
    assert _last_finite(high_ff.strength) > 0.0


def test_positional_middle_has_no_direction():
    flat = np.full(120, 5.0)
    ff = _force("mvrv", flat, "stock")
    assert _last_finite(ff.percentile) == pytest.approx(0.5)
    assert _last_finite(ff.direction) == 0.0
    assert _last_finite(ff.strength) == 0.0
    assert _last_finite(ff.force) == 0.0


def test_non_directional_never_creates_force():
    vals = np.linspace(1.0, 100.0, 80)
    ff = _force("news_count_24h", vals, "rolling_24h", native="1h")
    assert _last_finite(ff.direction) == 0.0
    assert _last_finite(ff.strength) == 0.0
    assert _last_finite(ff.force) == 0.0
    assert np.isnan(ff.sensitivity)


def test_conditional_polarity_executes_direction_rule():
    """2026-12-11：funding 非零就必须有多空方向（正费率常态=多，尾段反转）。"""
    vals = np.linspace(1e-4, 2e-4, 80)
    ff = _force("funding_rate", vals, "stock")
    direction = _last_finite(ff.direction)
    assert direction in (-1.0, 1.0)
    assert _last_finite(ff.strength) > 0.0
    # force = d·s·m；m 可为 0（轨迹未确认），但方向不得为 0。
    assert _last_finite(ff.force) * direction >= 0.0


def test_force_is_bounded_and_keeps_sign():
    vals = np.linspace(1.0, 3.0, 120)
    ff = _force("etf_total_flow", vals, "flow")
    finite = np.isfinite(ff.force)
    # d·s·(1+αc)：|force| 上界为 1+α_max，而不是 1。
    assert np.all(np.abs(ff.force[finite]) <= 1.0 + _policy().va.alpha_max + 1e-9)
    same = finite & np.isfinite(ff.direction) & (ff.direction != 0)
    assert np.all(np.sign(ff.force[same]) == np.sign(ff.direction[same]))


def test_gap_is_preserved_as_nan():
    vals = np.linspace(1.0, 3.0, 80)
    vals[40:45] = np.nan
    ff = _force("etf_total_flow", vals, "flow")
    assert np.all(np.isnan(ff.force[40:45]))
    # 预热期（min_samples=20）之后、缺口之前必须已有有效力量。
    assert not np.any(np.isnan(ff.force[25:38]))


def test_prefix_invariance():
    vals = np.linspace(1.0, 3.0, 100) + np.sin(np.arange(100))
    full = F.evaluate_factor_force(
        vals,
        _ts(100),
        semantics=S.get_semantics("etf_total_flow"),
        native_frequency="1d",
        agg_semantic="flow",
        metadata=_meta(100),
        policy=_policy(),
    )
    cut = 60
    part = F.evaluate_factor_force(
        vals[:cut],
        _ts(cut),
        semantics=S.get_semantics("etf_total_flow"),
        native_frequency="1d",
        agg_semantic="flow",
        metadata=_meta(cut),
        policy=_policy(),
    )
    np.testing.assert_allclose(full.force[:cut], part.force, equal_nan=True)
    np.testing.assert_allclose(full.strength[:cut], part.strength, equal_nan=True)


def _ff(name: str, sensitivity: float, gate: bool) -> F.FactorForce:
    n = 5
    arr = np.zeros(n, dtype=float)
    return F.FactorForce(
        semantics=S.get_semantics(name),
        timestamps=_ts(n),
        observed=np.ones(n, dtype=bool),
        direction=arr,
        strength=arr,
        percentile=arr,
        duration=np.zeros(n, dtype=int),
        verdict=np.asarray(["neutral"] * n, dtype=object),
        multiplier=arr,
        va_modifier=arr,
        force=arr,
        sensitivity=sensitivity,
        gate_passed=gate,
        gate_reasons=() if gate else ("min_history",),
        available=True,
        reason="",
    )


def test_competition_weights_bounded_and_normalized():
    forces = {
        "mvrv": _ff("mvrv", 0.8, True),
        "nupl": _ff("nupl", 0.2, True),
    }
    out = F.allocate_force_weights(forces, _policy())
    w = out.allocations["BTC::mvrv_nupl"].weights
    assert set(w) == {"mvrv", "nupl"}
    assert sum(w.values()) == pytest.approx(1.0)
    assert 0.1 - 1e-9 <= w["mvrv"] <= 0.6 + 1e-9
    assert 0.1 - 1e-9 <= w["nupl"] <= 0.6 + 1e-9
    assert w["mvrv"] > w["nupl"]
    assert out.weight("mvrv") == pytest.approx(w["mvrv"])


def test_competition_falls_back_to_equal_when_sensitivity_missing():
    forces = {
        "mvrv": _ff("mvrv", float("nan"), True),
        "nupl": _ff("nupl", float("nan"), True),
    }
    out = F.allocate_force_weights(forces, _policy())
    alloc = out.allocations["BTC::mvrv_nupl"]
    assert alloc.insufficient is True
    assert alloc.weights["mvrv"] == pytest.approx(0.5)
    assert alloc.weights["nupl"] == pytest.approx(0.5)


def test_dvol_child_does_not_consume_competition_weight():
    """fg_volatility 保留展示，但不得稀释 DVOL/VIX 的组内权重。"""
    base_forces = {
        "dvol_btc": _ff("dvol_btc", 0.8, True),
        "vix": _ff("vix", 0.4, True),
    }
    base = F.allocate_force_weights(base_forces, _policy())
    expected = base.allocations["BTC::vol_fear"].weights

    with_child = dict(base_forces)
    with_child["fg_volatility"] = _ff("fg_volatility", 0.9, True)
    out = F.allocate_force_weights(with_child, _policy())
    alloc = out.allocations["BTC::vol_fear"]

    assert out.weight("fg_volatility") == 0.0
    assert "fg_volatility" not in alloc.weights
    assert {name: alloc.weights[name] for name in expected} == pytest.approx(expected)


def test_gate_reasons_mark_pit_unsafe_and_short_history():
    ff = _force(
        "cpi_z_momentum", np.linspace(1.0, 2.0, 60), "stock", native="1M", meta=_meta(60, pit=True)
    )
    assert ff.gate_passed is False
    assert "pit_unsafe" in ff.gate_reasons
    assert "min_history" in ff.gate_reasons


def test_competition_key_is_none_for_single_factor_groups():
    ff = _force("etf_total_flow", np.linspace(1.0, 2.0, 80), "flow")
    assert G.competition_key(ff.semantics) is None


def test_conditional_direction_survives_short_strength_history():
    """统计强度样本不足（percentile=NaN）时，条件规则仍应给出多空方向。"""
    vals = 1e-4 + 2e-5 * np.sin(np.arange(40))
    ff = _force("funding_rate", vals, "stock")
    directions = [float(v) for v in ff.direction if np.isfinite(v)]
    assert directions, "方向不能全为 NaN"
    assert float(ff.direction[-1]) in (-1.0, 1.0), "最新点必须有方向"
    assert any(v in (-1.0, 1.0) for v in directions)
