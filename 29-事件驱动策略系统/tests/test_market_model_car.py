"""G-08 市场模型 CAR（AR=R−α−βR_m）单元测试。

口径（RESEARCH-可计算代理 §4）：
    * 估计窗 [-120,-21]（默认 gap=20、est_window=100），事件窗 1/3/5/20d；
    * β 用估计窗内 OLS 估计；β 缺失/样本不足 → 回退均值调整 CAR；
    * 严格无未来：估计窗不得包含事件窗收益，事件窗不得越过已知数据；
    * 数据不足 → car=None + degraded（FAIL-OPEN，不造数）。

本文件为 RED 阶段：函数不存在时全部测试应失败。
"""

from __future__ import annotations  # noqa: I001

import math

MIN_EST = 30


def _mod():
    import event_driven.stat_baseline as m

    return m


def _beta_series(n: int = 200, beta: float = 2.0, seed: float = 0.0) -> tuple[list, list]:
    """stock = beta*market + 小幅确定性噪声；返回价格。"""
    market = [100.0]
    stock = [100.0]
    for i in range(1, n):
        r_m = 0.01 * math.sin(i / 5.0 + seed)
        idio = 0.001 * math.sin(i / 3.0)
        r_s = beta * r_m + idio
        market.append(market[-1] * math.exp(r_m))
        stock.append(stock[-1] * math.exp(r_s))
    return stock, market


# ================================================================
# A. β 路径
# ================================================================


def test_market_model_estimates_beta():
    stock, market = _beta_series(beta=2.0)
    out = _mod().compute_market_model_car(stock, market, event_index=180, event_window=1)
    assert out["method"] == "market"
    assert out["beta"] is not None and abs(out["beta"] - 2.0) < 0.15
    assert out["car"] is not None
    assert out["degraded"] is False
    assert out["sample_n"] >= MIN_EST


def test_market_model_car_uses_event_window_sum():
    stock, market = _beta_series(beta=1.0)
    one = _mod().compute_market_model_car(stock, market, event_index=180, event_window=1)
    three = _mod().compute_market_model_car(stock, market, event_index=180, event_window=3)
    # 3 日窗 CAR = 事件窗内逐日 AR 之和，量级不小于 1 日窗的绝对值
    assert abs(three["car"]) >= abs(one["car"]) * 0.5
    assert three["event_window"] == 3


# ================================================================
# B. 回退路径
# ================================================================


def test_missing_market_falls_back_to_mean_adjusted():
    stock, _ = _beta_series(beta=2.0)
    out = _mod().compute_market_model_car(stock, None, event_index=180, event_window=1)
    assert out["method"] == "mean_adjusted"
    assert out["beta"] is None
    assert out["car"] is not None
    assert out["degraded"] is True
    assert "market_missing" in out["reason"]


def test_insufficient_estimation_window_falls_back():
    stock, market = _beta_series(beta=2.0, n=45)
    out = _mod().compute_market_model_car(
        stock, market, event_index=40, event_window=1, est_window=100, gap=20
    )
    assert out["method"] == "mean_adjusted"
    assert out["degraded"] is True
    assert "insufficient_estimation" in out["reason"]


def test_missing_series_returns_none():
    out = _mod().compute_market_model_car([], None, event_index=0)
    assert out["car"] is None
    assert out["degraded"] is True
    assert out["method"] == "unavailable"


# ================================================================
# C. 无未来数据
# ================================================================


def test_estimation_window_excludes_event_returns():
    stock, market = _beta_series(beta=2.0, n=220)
    baseline = _mod().compute_market_model_car(stock, market, event_index=190, event_window=1)
    # 在事件窗内注入极端收益（未来数据），估计窗不应受影响 → β 不变
    shocked = list(stock)
    shocked[190] = stock[189] * 1.5
    after = _mod().compute_market_model_car(shocked, market, event_index=190, event_window=1)
    assert abs(after["beta"] - baseline["beta"]) < 1e-6


def test_event_window_beyond_data_degrades():
    stock, market = _beta_series(beta=2.0, n=200)
    out = _mod().compute_market_model_car(stock, market, event_index=198, event_window=5)
    assert out["degraded"] is True
    assert "incomplete_event_window" in out["reason"]
