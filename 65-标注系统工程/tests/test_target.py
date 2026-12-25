"""P0 · 跨资产监督目标派生（core/target.py）单测。

覆盖 SPEC §3 的四条硬口径：窗口选择、缺失不插值、UUP 符号归一、τ 三桶约束。
价格用合成数据，不依赖网络与缓存文件。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, BASE / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cross = _load("t_cross_asset", "core/cross_asset.py")
target = _load("t_target", "core/target.py")

DATES = ["2023-01-26", "2023-01-27", "2023-01-30", "2023-01-31", "2023-02-01"]
ANCHOR = "2023-01-30"  # 周一


def _flat(level: float = 100.0) -> dict[str, dict[str, float]]:
    return {symbol: dict.fromkeys(DATES, level) for symbol in cross.BASKET}


def _set(prices: dict[str, dict[str, float]], symbol: str, date: str, value: float) -> None:
    prices[symbol][date] = value


def _with_return(
    prices: dict[str, dict[str, float]], symbol: str, ret: float, date: str = ANCHOR
) -> None:
    """把 ``date`` 的收盘设成「前一交易日收盘 ×(1+ret)」。"""
    index = DATES.index(date)
    previous = DATES[index - 1]
    _set(prices, symbol, date, prices[symbol][previous] * (1 + ret))


# ---------------------------------------------------------------- 窗口选择


def test_window_before_close_is_t0():
    prices = _flat()
    result = target.composite_targets(prices, ANCHOR, "2023-01-30T14:30:00Z")  # 09:30 ET
    assert result["window"] == "T0"


def test_window_after_close_is_t1():
    prices = _flat()
    result = target.composite_targets(prices, ANCHOR, "2023-01-31T01:00:00Z")  # 20:00 ET 前一日
    assert result["window"] == "T1"


def test_non_trading_day_anchors_to_previous_session():
    """周六(01-28) 事件 → 锚到周五(01-27)，T0 = 周五/周四。"""
    prices = _flat()
    _with_return(prices, "SPY", 0.02, date="2023-01-27")
    result = target.composite_targets(prices, "2023-01-28", "2023-01-28T12:00:00Z")
    assert result["window"] == "T0"
    assert result["target_risk_on_24h"] == pytest.approx(0.02 / len(cross.RISK_ON))


def test_composite_checked_rejects_too_few_members():
    """只剩加密两个成员时不得冒充「风险复合」（曾出现 risk_on=+7.4% 的假信号）。"""
    returns = {"BTC-USD": 0.07, "ETH-USD": 0.08}
    assert cross.composite_checked(returns, cross.RISK_ON, cross.MIN_MEMBERS["risk_on"]) is None


def test_crypto_weekend_not_used_as_equity_anchor():
    """加密有周末数据时，股票的「前一交易日」仍必须是上周五，不能滑到周日。"""
    prices = _flat()
    for symbol in ("BTC-USD", "ETH-USD"):
        prices[symbol]["2023-01-28"] = 100.0  # 周六
        prices[symbol]["2023-01-29"] = 100.0  # 周日
    _with_return(prices, "SPY", 0.01)  # 周一 vs 周五
    result = target.composite_targets(prices, ANCHOR, "2023-01-30T14:30:00Z")
    assert result["target_risk_on_24h"] == pytest.approx(0.01 / len(cross.RISK_ON))


# ---------------------------------------------------------------- 缺失不插值


def test_risk_on_needs_four_members():
    prices = _flat()
    for symbol in cross.BASKET:
        del prices[symbol][ANCHOR]  # 全部缺失
    for symbol in ["SPY", "QQQ", "IWM"]:  # 只补 3 个
        _with_return(prices, symbol, 0.01)
    result = target.composite_targets(prices, ANCHOR, "2023-01-30T14:30:00Z")
    assert result["target_risk_on_24h"] is None
    assert "risk_on_members=3<4" in result["reason"]


def test_risk_on_ok_with_four_members():
    prices = _flat()
    for symbol in cross.BASKET:
        del prices[symbol][ANCHOR]
    for symbol in ["SPY", "QQQ", "IWM", "HYG"]:
        _with_return(prices, symbol, 0.01)
    result = target.composite_targets(prices, ANCHOR, "2023-01-30T14:30:00Z")
    assert result["target_risk_on_24h"] == pytest.approx(0.01)


def test_macro_needs_three_members():
    prices = _flat()
    for symbol in ["TLT", "GLD", "UUP"]:
        del prices[symbol][ANCHOR]
    result = target.composite_targets(prices, ANCHOR, "2023-01-30T14:30:00Z")
    assert result["target_macro_24h"] is None
    assert "macro_members=1<3" in result["reason"]


def test_macro_counts_signed_uup():
    """UUP 上涨 1%、其余宏观成员不动 → macro 约 −0.25%（美元走强算反向）。"""
    prices = _flat()
    _with_return(prices, "UUP", 0.01)
    result = target.composite_targets(prices, ANCHOR, "2023-01-30T14:30:00Z")
    assert result["target_macro_24h"] == pytest.approx(-0.01 / len(cross.MACRO))


def test_uso_never_counted():
    """USO 无稳定符号：即便有数据也不进 macro 复合。"""
    prices = _flat()
    _with_return(prices, "USO", 0.05)
    result = target.composite_targets(prices, ANCHOR, "2023-01-30T14:30:00Z")
    assert result["target_macro_24h"] == pytest.approx(0.0)
    assert "USO" not in cross.MACRO


# ---------------------------------------------------------------- direction 派生


def test_derive_direction_basic():
    assert target.derive_direction(0.004, 0.001) == "positive"
    assert target.derive_direction(-0.004, 0.001) == "negative"
    assert target.derive_direction(0.0005, 0.001) == "neutral"


def test_derive_direction_boundary_is_neutral():
    assert target.derive_direction(0.001, 0.001) == "neutral"
    assert target.derive_direction(-0.001, 0.001) == "neutral"


def test_derive_direction_none_is_unknown():
    assert target.derive_direction(None, 0.001) == "unknown"


# ---------------------------------------------------------------- τ 标定


def test_tau_keeps_neutral_share_in_band():
    values = [0.0001 * (index + 1) for index in range(30)] + [0.02] * 70
    tau = target.calibrate_tau(values)
    report = target.tau_report(values, tau)
    assert 0.20 <= report["neutral"] <= 0.40
    assert report["positive"] > 0.5


def test_tau_falls_back_when_unreachable():
    assert target.calibrate_tau([]) == target.DEFAULT_TAU
    assert target.calibrate_tau([0.0, 0.0, 0.0]) == target.DEFAULT_TAU


def test_tau_report_shares_sum_to_one():
    values = [0.01, -0.01, 0.0, 0.002, -0.02]
    report = target.tau_report(values, 0.001)
    assert report["n"] == 5
    assert report["positive"] + report["negative"] + report["neutral"] == pytest.approx(1.0)
