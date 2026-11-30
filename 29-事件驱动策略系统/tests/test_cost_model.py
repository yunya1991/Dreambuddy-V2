"""G-13 成本模型单元测试。

口径（RESEARCH-波动联动 §6）：
    cost_bps = half_spread + k·σ·√(Q/ADV)·(1+crowd)   （冲击项换算到 bps）
    * 缺 ADV / σ / Q → 回退固定 bps 并标 degraded（不阻塞）；
    * 成本对 Q、σ、crowd 单调不减，对 ADV 单调不增。

本文件为 RED 阶段：模块不存在时失败。
"""

from __future__ import annotations  # noqa: I001

import pytest


def _mod():
    import event_driven.cost_model as m

    return m


# ================================================================
# A. 冲击项
# ================================================================


def test_zero_participation_is_half_spread():
    out = _mod().estimate_cost_bps(half_spread_bps=2.0, sigma=0.03, qty=0.0, adv=1e6)
    assert out["cost_bps"] == pytest.approx(2.0)
    assert out["degraded"] is False
    assert out["fallback"] is False


def test_cost_monotone_in_qty_sigma_crowd():
    m = _mod()
    base = m.estimate_cost_bps(half_spread_bps=2.0, sigma=0.02, qty=1e4, adv=1e6, crowd=0.0)
    more_qty = m.estimate_cost_bps(half_spread_bps=2.0, sigma=0.02, qty=2e4, adv=1e6, crowd=0.0)
    more_sigma = m.estimate_cost_bps(half_spread_bps=2.0, sigma=0.04, qty=1e4, adv=1e6, crowd=0.0)
    more_crowd = m.estimate_cost_bps(half_spread_bps=2.0, sigma=0.02, qty=1e4, adv=1e6, crowd=0.8)
    assert more_qty["cost_bps"] > base["cost_bps"]
    assert more_sigma["cost_bps"] > base["cost_bps"]
    assert more_crowd["cost_bps"] > base["cost_bps"]


def test_cost_decreases_with_adv():
    m = _mod()
    thin = m.estimate_cost_bps(half_spread_bps=2.0, sigma=0.02, qty=1e4, adv=1e5)
    deep = m.estimate_cost_bps(half_spread_bps=2.0, sigma=0.02, qty=1e4, adv=1e7)
    assert deep["cost_bps"] < thin["cost_bps"]


# ================================================================
# B. 缺失回退
# ================================================================


def test_missing_adv_falls_back():
    out = _mod().estimate_cost_bps(half_spread_bps=2.0, sigma=0.02, qty=1e4, adv=None)
    assert out["fallback"] is True
    assert out["degraded"] is True
    assert out["cost_bps"] == pytest.approx(2.0)
    assert "adv_missing" in out["reason"]


def test_missing_sigma_falls_back_to_default_bps():
    out = _mod().estimate_cost_bps(
        half_spread_bps=None, sigma=None, qty=1e4, adv=1e6, fallback_bps=7.0
    )
    assert out["fallback"] is True
    assert out["cost_bps"] == pytest.approx(7.0)


def test_invalid_numbers_fail_open():
    out = _mod().estimate_cost_bps(half_spread_bps="x", sigma="y", qty="z", adv=-1)
    assert out["degraded"] is True
    assert out["fallback"] is True


# ================================================================
# C. 桶级封装
# ================================================================


def test_bucket_wrapper_uses_bucket_bps_on_missing_adv():
    m = _mod()
    crypto = m.close_cost_bps("crypto_l1l2")
    other = m.close_cost_bps("us_index")
    assert crypto["cost_bps"] == pytest.approx(10.0)
    assert other["cost_bps"] == pytest.approx(5.0)
    assert crypto["fallback"] is True


def test_bucket_wrapper_with_impact_exceeds_floor():
    m = _mod()
    out = m.close_cost_bps("crypto_l1l2", sigma=0.05, qty=5e5, adv=1e6, crowd=0.9)
    assert out["cost_bps"] > 10.0
    assert out["fallback"] is False
