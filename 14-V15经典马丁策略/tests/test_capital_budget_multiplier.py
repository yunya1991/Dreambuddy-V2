"""T2.1：calculate_per_coin_allocation 的 budget_multiplier 等价性与缩放单测。

门禁：
- AC-A9：默认 budget_multiplier=1.0 时结果与不传参完全一致
- AC-A3：乘数线性作用于 per_coin_budget（k_class × k_coin × k_global）
"""

from __future__ import annotations

import importlib

import pytest

POOL = {
    "pool_size_usdt": 200.0,
    "budget_pool_gross": 200.0,
    "v15_used_deducted": 0.0,
    "budget_pool_net": 200.0,
    "effective_min_margin": 10.0,
    "dynamic_min_applied": True,
    "pool_size": 200.0,
    "budget_source": "test",
    "fallback_used": False,
}


def _cm(monkeypatch):
    import capital_manager

    cm = importlib.reload(capital_manager)
    # 本文件验证旧预算池线性公式；显式关闭 margin envelope v2 与类别槽位干扰。
    monkeypatch.setattr(cm, "V15_MARGIN_TARGET_PCT", 0.0)
    monkeypatch.setattr(cm, "V15_CLASS_BUDGET_ENABLED", False)
    monkeypatch.setattr(cm, "_resolve_v15_budget_pool", lambda *a, **k: dict(POOL))
    # 权益给足，让「弹性带」而非「单币权益上限(V15_COIN_MARGIN_CAP_PCT)」成为约束，
    # 保证本文件只检验 budget_multiplier 的线性/夹紧语义。
    monkeypatch.setattr(
        cm,
        "_resolve_capital_budget",
        lambda: {
            "mode": "dynamic",
            "budget_source": "test",
            "fallback_used": False,
            "total_eq": 100000.0,
            "avail_balance": 100000.0,
            "used_margin": 0.0,
            "balance_raw": {"ok": True},
        },
    )
    return cm


def _call(cm, **kw):
    return cm.calculate_per_coin_allocation(
        "BTC",
        confidence=70,
        available_budget=1000,
        pos_count_override=0,
        **kw,
    )


def test_default_multiplier_byte_equivalent(monkeypatch):
    """AC-A9：不传参 == 传 1.0，全字段逐项相等。"""
    cm = _cm(monkeypatch)
    a = _call(cm)
    b = _call(cm, budget_multiplier=1.0)
    assert a == b


def _band(cm):
    """弹性带上下限：均分份额(available_budget/remaining_slots) × [0.625, 1.25]。"""
    share = 1000 / cm.MAX_CONCURRENT_POSITIONS
    return share * cm.V15_COIN_BUDGET_MIN_RATIO, share * cm.V15_COIN_BUDGET_MAX_RATIO


def test_multiplier_clamped_at_downside(monkeypatch):
    """乘数低于区间下限（10%/16%=0.625）时按 0.625 兜底，不再线性缩小。"""
    cm = _cm(monkeypatch)
    base = _call(cm)["per_coin_budget"]
    lo, hi = _band(cm)
    half = _call(cm, budget_multiplier=0.5)["per_coin_budget"]
    assert abs(half - max(base * 0.5, lo)) <= 0.02, f"base={base} half={half}"


@pytest.mark.parametrize("mult", [0.8, 1.2, 0.392, 1.56])
def test_multiplier_linear_within_band(monkeypatch, mult):
    """区间内线性，越界夹紧到 [0.625, 1.25]（10%~20% 弹性带）。"""
    cm = _cm(monkeypatch)
    base = _call(cm)["per_coin_budget"]
    lo, hi = _band(cm)
    got = _call(cm, budget_multiplier=mult)["per_coin_budget"]
    assert abs(got - min(max(base * mult, lo), hi)) <= 0.02


def test_multiplier_does_not_touch_control_fields(monkeypatch):
    """乘数只作用于金额，不得改动控制类字段（准入、持仓计数、风控、降级标记）。

    注：``total_usd`` 等派生金额会随乘数等比缩放，属预期，不在此断言范围。
    """
    cm = _cm(monkeypatch)
    a = _call(cm)
    b = _call(cm, budget_multiplier=1.56)
    for k in (
        "allowed",
        "reason",
        "current_positions",
        "remaining_slots",
        "capital_mode",
        "budget_source",
        "fallback_used",
        "dynamic_min_applied",
        "effective_min_margin",
        "v15_used_deducted",
        "max_addons",
        "addon_count",
    ):
        if k in a:
            assert a[k] == b[k], f"{k} 不应受 budget_multiplier 影响：{a[k]} vs {b[k]}"
