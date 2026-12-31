"""V15 入场闸门单测（2026-12-30 用户确认："不要随便都能入"）。

覆盖四项收紧：
1. tier 分级门槛：结构信号 Tier1-4 与 IN_ZONE 震荡区（tier=None）= 60，单指标 Tier5-16 = 72
2. 信号新鲜度：同一根 4H K 线只允许开一次
3. 重入冷却：平仓后 N 小时内禁止重开同币
4. 急跌过滤 + size_mult 真正接入下单
"""

from __future__ import annotations

import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(BASE, "core"), os.path.join(BASE, "lib")):
    if p not in sys.path:
        # 理由：14-V15 子目录非合法包名（中文编号），测试按路径导入 core/v15_trader
        sys.path.insert(0, p)  # noqa: guard-sys-path

import pytest  # noqa: E402
import v15_signal  # noqa: E402
import v15_trader as vt  # noqa: E402


def _decision(**kw):
    """构造最小 decision 字典：默认新 K 线 + 无急跌。"""
    base = {
        "action": "OPEN_BULL",
        "confidence": 62,
        "tier": 5,
        "bar_ts": 1_700_000_000_000,
        "atr_pct": 2.0,
        "chg_1bar": -1.0,
        "chg_24h": -2.0,
    }
    base.update(kw)
    return base


# ── 1. tier 分级门槛 ────────────────────────────────────────────────────


def test_gate_defaults():
    """默认口径：结构 60 / 单指标 72 / 重入 4h / 急跌 1.5×ATR、24h 8%。"""
    assert vt.V15_MIN_CONF_STRUCTURE == 60
    assert vt.V15_MIN_CONF_SINGLE == 72
    assert vt.V15_REENTRY_COOLDOWN_HOURS == 4.0
    assert vt.V15_DROP_FILTER_ATR_MULT == 1.5
    assert vt.V15_DROP_FILTER_24H_PCT == 8.0


@pytest.mark.parametrize(
    "tier,expected",
    [
        (1, 60),
        (2, 60),
        (3, 60),
        (4, 60),
        (5, 72),
        (7, 72),
        (12, 72),
        (16, 72),
        (None, 60),  # IN_ZONE 震荡区均值回归：用户口径维持 60
        ("2", 60),  # 字符串 tier 归一化
        # 回测白名单（2026-12-31 组合 C）：Tier6/8/9/10/14/15 回到 60
        (6, 60),
        (8, 60),
        (9, 60),
        (10, 60),
        (14, 60),
        (15, 60),
    ],
)
def test_threshold_by_tier(tier, expected):
    assert vt._entry_conf_threshold({"tier": tier}) == expected


def test_gate_allows_zone_mean_reversion_at_sixty():
    """IN_ZONE 震荡区均值回归（tier=None，conf=62）不收紧，仍可入场。"""
    ok, reason = vt._entry_gate({}, "BTC", _decision(confidence=62, tier=None))
    assert ok is True, reason


def test_single_tier_whitelist_default():
    """回测选定组合 C：Tier6/8/9/10/14/15 在白名单内。"""
    assert {6, 8, 9, 10, 14, 15} <= set(vt.V15_SINGLE_TIER_ALLOW)


def test_gate_allows_whitelisted_pivot_at_sixty_two():
    """Tier8 Pivot conf=62 是实盘最常见被拦信号，白名单放行。"""
    ok, reason = vt._entry_gate({}, "UNI", _decision(confidence=62, tier=8))
    assert ok is True, reason


@pytest.mark.parametrize("tier", [5, 7, 11, 12, 13, 16])
def test_gate_blocks_tiers_outside_whitelist(tier):
    """白名单外的单指标层仍必须 72：35%/33% 胜率或样本不足，不放行。"""
    ok, reason = vt._entry_gate({}, "BTC", _decision(confidence=65, tier=tier))
    assert ok is False
    assert "置信度不足" in reason


def test_whitelist_can_be_disabled(monkeypatch):
    """V15_SINGLE_TIER_ALLOW 置空 → 单指标层全部回落到 72。"""
    monkeypatch.setattr(vt, "V15_SINGLE_TIER_ALLOW", frozenset())
    assert vt._entry_gate({}, "UNI", _decision(confidence=62, tier=8))[0] is False
    assert vt._entry_gate({}, "BTC", _decision(confidence=72, tier=8))[0] is True


def test_gate_rejects_weak_single_indicator():
    """conf=62 的单指标信号（实盘 53% 的信号都是这一档）必须被拦。"""
    ok, reason = vt._entry_gate({}, "BTC", _decision(confidence=62, tier=5))
    assert ok is False
    assert "置信度不足" in reason


def test_gate_allows_structure_signal_at_sixty():
    """结构信号（Tier3，conf=60）维持原门槛，不被误杀。"""
    ok, reason = vt._entry_gate({}, "BTC", _decision(confidence=60, tier=3))
    assert ok is True, reason


def test_gate_allows_signal_at_single_indicator_threshold():
    ok, reason = vt._entry_gate({}, "BTC", _decision(confidence=72, tier=9))
    assert ok is True, reason


# ── 2. 信号新鲜度 ──────────────────────────────────────────────────────


def test_gate_same_bar_only_once():
    state = {}
    d = _decision(confidence=80, tier=1)
    assert vt._entry_gate(state, "BTC", d)[0] is True

    vt._mark_entry(state, "BTC", d)
    ok, reason = vt._entry_gate(state, "BTC", d)
    assert ok is False
    assert "同一4H K线" in reason

    # 下一根 K 线放行
    nxt = dict(d, bar_ts=d["bar_ts"] + 4 * 3600 * 1000)
    assert vt._entry_gate(state, "BTC", nxt)[0] is True
    # 不同币互不影响
    assert vt._entry_gate(state, "ETH", d)[0] is True


# ── 3. 重入冷却 ────────────────────────────────────────────────────────


def test_gate_reentry_cooldown():
    state = {}
    d = _decision(confidence=80, tier=1)

    vt._mark_exit(state, "BTC")
    ok, reason = vt._entry_gate(state, "BTC", d)
    assert ok is False
    assert "平仓冷却" in reason

    # 冷却窗口外放行
    state["exit_marks"]["BTC"] = int(time.time() - (vt.V15_REENTRY_COOLDOWN_HOURS + 1) * 3600)
    assert vt._entry_gate(state, "BTC", d)[0] is True


def test_mark_entry_clears_exit_mark():
    state = {}
    vt._mark_exit(state, "BTC")
    vt._mark_entry(state, "BTC", _decision())
    assert "BTC" not in state["exit_marks"]


# ── 4. 急跌过滤 ────────────────────────────────────────────────────────


def test_gate_drop_filter_single_bar_vs_atr():
    # 单根 -4% ≤ -1.5×ATR(2.0%)=-3% → 拦
    ok, reason = vt._entry_gate({}, "BTC", _decision(confidence=80, tier=1, chg_1bar=-4.0))
    assert ok is False
    assert "急跌过滤" in reason

    # 单根 -2.5% 未破 3% → 放行
    assert (
        vt._entry_gate({}, "BTC", _decision(confidence=80, tier=1, chg_1bar=-2.5, chg_24h=-3.0))[0]
        is True
    )


def test_gate_drop_filter_24h():
    ok, reason = vt._entry_gate(
        {}, "BTC", _decision(confidence=80, tier=1, chg_1bar=-1.0, chg_24h=-8.5)
    )
    assert ok is False
    assert "24h" in reason

    assert vt._entry_gate({}, "BTC", _decision(confidence=80, tier=1, chg_24h=-7.9))[0] is True


# ── 5. 信号引擎新增字段 ────────────────────────────────────────────────


def _candles(closes, highs=None, lows=None, step_ms=4 * 3600 * 1000, base_ms=1_700_000_000_000):
    rows = []
    for i, c in enumerate(closes):
        h = highs[i] if highs else c + 0.5
        lo = lows[i] if lows else c - 0.5
        rows.append({"ts": base_ms + i * step_ms, "o": c, "h": h, "l": lo, "c": c, "vol": 1.0})
    return rows


def test_signal_exposes_gate_features(monkeypatch):
    closes = [100.0] * 199 + [98.0]  # 最后一根跌 2%
    candles = _candles(closes)
    monkeypatch.setattr(v15_signal, "fetch_candles", lambda *a, **k: candles)

    res = v15_signal.v15_decision("BTC-USDT")

    assert res["bar_ts"] == candles[-1]["ts"]
    assert res["chg_1bar"] == pytest.approx(-2.0, abs=0.01)
    assert res["chg_24h"] == pytest.approx(-2.0, abs=0.01)  # prices[-7]=100
    assert 1.0 <= res["atr_pct"] <= 1.5
    assert "size_mult" in res and 0.5 <= float(res["size_mult"]) <= 1.0


def test_signal_crash_then_gate_blocks(monkeypatch):
    """急跌行情：信号特征 + 闸门联合验证「不接飞刀」。"""
    closes = [100.0] * 199 + [90.0]  # 最后一根 -10%
    candles = _candles(closes)
    monkeypatch.setattr(v15_signal, "fetch_candles", lambda *a, **k: candles)

    res = v15_signal.v15_decision("BTC-USDT")
    assert res["chg_1bar"] == pytest.approx(-10.0, abs=0.05)
    assert res["chg_24h"] == pytest.approx(-10.0, abs=0.05)

    ok, reason = vt._entry_gate({}, "BTC", dict(res, action="OPEN_BULL", confidence=80, tier=1))
    assert ok is False
    assert "急跌过滤" in reason
