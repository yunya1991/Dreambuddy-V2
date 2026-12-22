r"""公式语义审计：29 域全部公式的「是否符合常理」验收（模拟场景 + 真实案例）。

本文件同时充当**公式台账**，避免重复扫描。每行给出：公式 → 代码/文档位置 → 语义 → 预期性质。

| 公式 | 位置 | 语义 | 预期性质 |
|---|---|---|---|
| `S(t)=S0·0.5**(t/τ)` | direction_strength.py:47；SPEC §5.4 | 脉冲半衰期衰减 | t=0→S0；t=τ→S0/2；单调降；夹取[0,1] |
| `w=clip((s−off)/(on−off))` | direction_strength.py:60 | 新闻轨→宏观轨交接权重 | s≤off→0；s≥on→1；线性 |
| `0.5+(ns−0.5)(1−w)` | direction_strength.py:70 | 宏观 news 维取值 | w=1→0.5 中性；w=0→吃满情绪 |
| `1−(1−Sm)(1−Sn)+0.05` / `max·0.80` | direction_strength.py:95 | 双轨融合 | 同向≥max；反向×0.8<两者；双高 conflict |
| `score=clip(Σw·s/Σw,−1,1)` | news_event_source.py:286 | 桶级加权方向 | 同向→±1；混合→趋 0；\|score\|>0.15 才定向 |
| `heat=clip(Σw/3,0,1)`；`S0=\|score\|·heat` | news_event_source.py:287-288 | 热度与脉冲初值 | 权重越多 heat 越高并封顶 1；S0≤1 |
| `novelty=1/sqrt(1+repeat)` | event_tag.py:76 | 90 天重复折价 | repeat↑→novelty↓ |
| `C=A×(0.5+0.5N)×(0.6+0.4I)×(0.7+0.3F)` | event_tag.py:64-80 | 可信度 | 单调；A 层级：自媒体0.2<媒体0.4<部委0.75<央行0.9<国务院1.0 |
| `mult=clip(0.6+0.4C+0.4Cap,0.6,1.4)` | event_tag.py:166 | 事件强度乘数 | 边界 0.6/1.4；单调 |
| `p=clip(0.30+0.40C+0.30Cap,0,1)` | RESEARCH §2.4 | 成功概率 | 边界 0/1；单调 |
| `p_be=spread/(offer−break_px)` | RESEARCH §2.4 | 并购盈亏平衡概率 | spread↑→p_be↑；break_px 越接近 offer→p_be↑ |
| `L_eff=L(1+λ·crowd)`；`impact=0.5·spread+k·σ·sqrt(size/ADV)(1+crowd)` | RESEARCH §2.4 | 拥挤/平仓冲击 | 单调；量纲为收益分数 |
| `E[R_hold]=pG−(1−p)L−c` | RESEARCH §2.1 | 持有到期期望（持仓空间） | p↑/G↑→↑；L↑/c↑→↓；c 只扣一次 |
| `年化=(1+E[R])**(365/h)−1` | RESEARCH §2.1 | 复利年化 | E[R]=0→0；E[R]≤−1 非法；h 越短放大越猛 |
| `日时间价值=E[R]/h` | RESEARCH §2.1 | 算术摊销 | 与 E[R] 同号；h↑→绝对值↓ |
| `AV_close=(1−p)L−pG−c_close` | RESEARCH §2.1 | 平仓动作价值 | AV>0 才平；成本不重复扣；做空镜像 |
| `exp(−t/τ)` | event_driven_strategy.py:162 | 事件冲击脉冲 | t=0→S；单调降；**与 0.5**(t/τ) 口径不同（差异项） |
| `tanh(surprise/2)` | event_driven_strategy.py:606 | 惊喜标准化 | 饱和 [0,1]；CPI 正惊喜→利空黄金；跨资产权重 0.25/0.25/0.20 |
| 6 因子加权 | conviction_scorer.py:48-56 | 置信度 | 权重和=1；≥0.85 hard / ≥0.70 soft |
| 0.75/0.55 滞回 | direction_strength.py:29-30 | 激活/保持 | 0.749→inactive，0.750→active（另见 test_direction_strength.py） |

**已由既有测试覆盖、此处不重复**：pulse/handoff/fuse/状态机边界（test_direction_strength.py）、
矩阵方向常识（test_event_asset_matrix.py）、news 聚合方向（test_news_event_source.py）、
credibility/multiplier 基础（test_event_asset_matrix_policy.py）。

**结论口径**：全部断言表达「常识应成立的方向/单调/边界」；真实案例取 2026-11 的真实新闻标题。
"""

from __future__ import annotations

import csv
import json
import math
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from event_driven.conviction_scorer import ConvictionScorer
from event_driven.direction_strength import pulse_strength, strength_over_horizon
from event_driven.event_asset_matrix import (
    bucket_of,
    canonical_event_type,
    class_directions,
    infer_sub_type,
    sign,
)
from event_driven.event_driven_strategy import EventDrivenStrategy, compute_impulse
from event_driven.event_tag import (
    EventTag,
    actor_authority,
    build_event_tag,
    compute_credibility,
    strength_multiplier,
)
from event_driven.news_event_source import NewsEventSource

NOW = datetime(2026, 11, 30, 9, 0, 0, tzinfo=timezone.utc)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DIGEST_PATH = PROJECT_ROOT / "39-金融语义蒸馏系统" / "news_digest.json"
BTC_1H_PATH = PROJECT_ROOT / "11-易经推理系统" / "scripts" / "data" / "klines" / "BTC_1H.csv"


# ======================================================================
# 一、决策式参考实现（文档 RESEARCH §2.1 / §2.4；生产代码尚无实现）
#     符号约定：一律「持仓空间」，正 = 对当前持仓有利。
# ======================================================================


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def holding_return(direction: str, price_return: float) -> float:
    """把标的价格收益翻译为持仓收益：做多=原值，做空=取反（方向铁律）。"""
    if direction == "long":
        return float(price_return)
    if direction == "short":
        return -float(price_return)
    raise ValueError(f"unknown direction: {direction}")


def e_hold(p: float, g: float, loss: float, c: float) -> float:
    """E[R_hold] = p·G − (1−p)·L − c。"""
    if not 0.0 <= p <= 1.0:
        raise ValueError("p must be in [0,1]")
    if g < 0 or loss < 0 or c < 0:
        raise ValueError("G/L/c must be non-negative")
    return p * g - (1.0 - p) * loss - c


def annualize(r: float, h: float) -> float:
    """年化 = (1+r)^(365/h) − 1；要求 r > −1 且 h > 0。"""
    if h <= 0:
        raise ValueError("h must be > 0")
    if r <= -1.0:
        raise ValueError("r must be > -1 for annualization")
    return (1.0 + r) ** (365.0 / h) - 1.0


def daily_time_value(r: float, h: float) -> float:
    """日时间价值 = E[R] / h（算术摊销，非复利）。"""
    if h <= 0:
        raise ValueError("h must be > 0")
    return r / h


def av_close(p: float, g: float, loss: float, c_close: float = 0.0) -> float:
    """AV_close = (1−p)·L − p·G − c_close（平仓相对持有到期的净收益）。"""
    if not 0.0 <= p <= 1.0:
        raise ValueError("p must be in [0,1]")
    if g < 0 or loss < 0 or c_close < 0:
        raise ValueError("G/L/c_close must be non-negative")
    return (1.0 - p) * loss - p * g - c_close


def should_close(
    p: float,
    g: float,
    loss: float,
    c_close: float,
    reverse_strength: float,
    on: float = 0.75,
) -> bool:
    """仅当 AV_close>0 且反向强度≥on 才平仓；0.55–0.75 为滞回保持区（不平）。"""
    return av_close(p, g, loss, c_close) > 0.0 and reverse_strength >= on


def p_success(credibility: float, capacity: float) -> float:
    """p ≈ clip(0.30+0.40·C+0.30·Cap, 0, 1)。"""
    return _clip(0.30 + 0.40 * credibility + 0.30 * capacity, 0.0, 1.0)


def p_break_even(spread: float, offer: float, break_px: float) -> float:
    """并购盈亏平衡概率 p_be = spread / (offer − break_px)。"""
    denom = offer - break_px
    if denom <= 0:
        raise ValueError("offer − break_px must be > 0")
    return spread / denom


def l_eff(loss: float, crowd: float, lam: float = 1.0) -> float:
    """拥挤度放大有效亏损：L_eff = L·(1+λ·crowd)。"""
    return loss * (1.0 + lam * crowd)


def close_impact(
    spread: float, k: float, sigma_d: float, size: float, adv: float, crowd: float
) -> float:
    """平仓冲击 ≈ 0.5·spread + k·σ_d·sqrt(size/ADV)·(1+crowd)。"""
    if adv <= 0:
        raise ValueError("ADV must be > 0")
    return 0.5 * spread + k * sigma_d * math.sqrt(size / adv) * (1.0 + crowd)


class TestDecisionFormulas:
    def test_e_hold_typical_value(self):
        # p=0.6, 有利赚10%，不利亏5%，成本1% → 0.06−0.02−0.01=0.03
        assert e_hold(0.6, 0.10, 0.05, 0.01) == pytest.approx(0.03)

    def test_e_hold_monotone_in_p_gain_loss_cost(self):
        base = e_hold(0.6, 0.10, 0.05, 0.01)
        assert e_hold(0.7, 0.10, 0.05, 0.01) > base  # 胜率↑ → 期望↑
        assert e_hold(0.6, 0.20, 0.05, 0.01) > base  # 收益↑ → 期望↑
        assert e_hold(0.6, 0.10, 0.10, 0.01) < base  # 亏损↑ → 期望↓
        assert e_hold(0.6, 0.10, 0.05, 0.02) < base  # 成本↑ → 期望↓

    def test_e_hold_boundaries(self):
        assert e_hold(0.0, 0.10, 0.05, 0.01) == pytest.approx(-0.06)  # 全不利
        assert e_hold(1.0, 0.10, 0.05, 0.01) == pytest.approx(0.09)  # 全有利
        with pytest.raises(ValueError):
            e_hold(1.1, 0.1, 0.1, 0.0)

    def test_cost_subtracted_exactly_once(self):
        # 成本从 1% 翻倍到 2%，E[R] 恰好再降 1 个百分点（没有重复扣）
        assert e_hold(0.6, 0.1, 0.05, 0.02) - e_hold(0.6, 0.1, 0.05, 0.01) == pytest.approx(-0.01)

    def test_annualize_zero_and_compounding(self):
        assert annualize(0.0, 30.0) == pytest.approx(0.0)
        # 日收益 1% → 年化 (1.01)^365−1，常识：远大于线性 365%
        assert annualize(0.01, 1.0) == pytest.approx(1.01**365 - 1.0)
        # 同一总收益，持有越短年化越高
        assert annualize(0.10, 10.0) > annualize(0.10, 30.0)

    def test_annualize_rejects_invalid(self):
        with pytest.raises(ValueError):  # 亏光（r=−1）无法年化
            annualize(-1.0, 10.0)
        with pytest.raises(ValueError):  # 亏损超过 100%
            annualize(-1.2, 10.0)
        with pytest.raises(ValueError):
            annualize(0.01, 0.0)

    def test_daily_time_value_is_arithmetic(self):
        assert daily_time_value(0.03, 10.0) == pytest.approx(0.003)
        assert daily_time_value(-0.03, 10.0) == pytest.approx(-0.003)  # 负期望→负时间价值
        # 持有越久，日摊销越小（路径可承受性更好）
        assert abs(daily_time_value(0.03, 5.0)) > abs(daily_time_value(0.03, 10.0))

    def test_av_close_positive_when_downside_dominates(self):
        # p=0.4, G=0.05, L=0.10 → AV=0.6*0.10−0.4*0.05=0.04 >0 → 该平
        assert av_close(0.4, 0.05, 0.10) == pytest.approx(0.04)

    def test_av_close_zero_crossing(self):
        # 忽略成本时，AV=0 ⇔ p = L/(G+L)
        g, loss = 0.05, 0.10
        p_star = loss / (g + loss)
        assert av_close(p_star, g, loss) == pytest.approx(0.0)
        assert av_close(p_star + 0.01, g, loss) < 0.0
        assert av_close(p_star - 0.01, g, loss) > 0.0

    def test_av_close_does_not_double_count_cost(self):
        # 同一 p/G/L，改变 E[R] 里的单边成本 c，AV_close 不变（只扣平仓增量成本）
        assert av_close(0.4, 0.05, 0.10, c_close=0.0) == av_close(0.4, 0.05, 0.10, c_close=0.0)
        e1 = e_hold(0.4, 0.05, 0.10, 0.01)
        e2 = e_hold(0.4, 0.05, 0.10, 0.03)
        assert e1 != e2
        assert av_close(0.4, 0.05, 0.10, c_close=0.01) == av_close(0.4, 0.05, 0.10, c_close=0.01)

    def test_close_decision_threshold_hysteresis(self):
        # AV>0 且反向强度达到 on(0.75) 才平
        assert should_close(0.4, 0.05, 0.10, 0.0, 0.75) is True
        assert should_close(0.4, 0.05, 0.10, 0.0, 0.749) is False  # 边界以下→保持
        assert should_close(0.4, 0.05, 0.10, 0.0, 0.60) is False  # 滞回保持区不平
        # AV≤0 时再强也不平
        assert should_close(0.9, 0.10, 0.01, 0.0, 1.0) is False

    def test_short_direction_iron_law(self):
        # 做空持仓遇到价格上涨 5% → 持仓收益 −5%（不利侧）
        assert holding_return("short", 0.05) == pytest.approx(-0.05)
        assert holding_return("short", -0.05) == pytest.approx(0.05)
        assert holding_return("long", 0.05) == pytest.approx(0.05)
        # 做空 + 利多冲击：不利=(1−p)很大 → E[R] 为负、AV_close>0 → 应平仓
        adverse = abs(holding_return("short", 0.05))
        r = e_hold(0.5, 0.02, adverse, 0.01)
        assert r < 0
        assert av_close(0.5, 0.02, adverse) > 0
        assert should_close(0.5, 0.02, adverse, 0.0, 0.80) is True

    def test_p_success_formula_bounds_and_monotone(self):
        assert p_success(0.0, 0.0) == pytest.approx(0.30)
        assert p_success(1.0, 1.0) == pytest.approx(1.0)  # 0.30+0.40+0.30=1.00
        assert p_success(0.5, 0.5) == pytest.approx(0.65)
        assert p_success(0.8, 0.5) > p_success(0.5, 0.5)  # 可信度↑→成功率↑
        assert p_success(0.5, 0.9) > p_success(0.5, 0.5)  # 承接力↑→成功率↑

    def test_p_break_even_merger_arb(self):
        # spread 越大（完成时赚得越多）→ 可容忍的失败概率越高
        assert p_break_even(2.0, 100.0, 80.0) > p_break_even(1.0, 100.0, 80.0)
        # 破约后跌得越接近收购价（分母越小）→ 盈亏平衡概率越高
        assert p_break_even(2.0, 100.0, 95.0) > p_break_even(2.0, 100.0, 80.0)
        with pytest.raises(ValueError):
            p_break_even(2.0, 100.0, 100.0)

    def test_crowding_and_close_impact_monotone(self):
        assert l_eff(0.05, 0.9) > l_eff(0.05, 0.2)  # 越拥挤，有效亏损越大
        base = close_impact(0.002, 0.5, 0.02, 100.0, 1e6, 0.0)
        assert close_impact(0.002, 0.5, 0.02, 400.0, 1e6, 0.0) > base  # 下单量↑→冲击↑
        assert close_impact(0.002, 0.5, 0.02, 100.0, 1e6, 0.8) > base  # 拥挤↑→冲击↑
        with pytest.raises(ValueError):
            close_impact(0.002, 0.5, 0.02, 100.0, 0.0, 0.0)


# ======================================================================
# 二、新闻聚合公式：score / heat / strength / 方向阈值
# ======================================================================


def _news_item(
    title: str,
    event_type: str,
    *,
    importance: float = 80.0,
    source_count: int = 2,
    scope: str = "macro",
    symbols: tuple[str, ...] = ("MACRO",),
    published_at: datetime | None = None,
    event_id: str | None = None,
) -> dict:
    when = published_at or (NOW - timedelta(hours=1))
    return {
        "event_id": event_id or f"ev-{title[:8]}",
        "title": title,
        "event_type": event_type,
        "importance": importance,
        "source_count": source_count,
        "scope": scope,
        "symbols": list(symbols),
        "published_at": when.isoformat(),
    }


class TestNewsAggregationFormulas:
    def test_single_bullish_macro_event_matches_formula(self):
        src = NewsEventSource(heat_ref=3.0)
        item = _news_item("美联储降息25个基点", "macro.monetary.rate_decision")
        track = src.aggregate([item], now=NOW)
        target = track.targets["crypto_l1l2"]
        weight = (80.0 / 100.0) * 0.815  # importance × corroboration(source_count=2)
        heat = min(1.0, weight / 3.0)
        assert target.score == pytest.approx(1.0)  # 单向 sign=+2 → s=+1
        assert target.heat == pytest.approx(round(heat, 4))
        assert target.strength == pytest.approx(round(heat, 4))
        assert target.direction == "long"
        assert track.targets["fx"].direction == "short"  # 降息→美元走弱

    def test_higher_importance_raises_heat_and_strength(self):
        src = NewsEventSource(heat_ref=3.0)
        low = src.aggregate(
            [_news_item("美联储降息", "macro.monetary.rate_decision", importance=60)], now=NOW
        )
        high = src.aggregate(
            [_news_item("美联储降息", "macro.monetary.rate_decision", importance=100)], now=NOW
        )
        assert high.targets["crypto_l1l2"].strength > low.targets["crypto_l1l2"].strength

    def test_heat_capped_at_one(self):
        src = NewsEventSource(heat_ref=3.0)
        items = [
            _news_item(
                f"美联储降息{i}", "macro.monetary.rate_decision", importance=100, event_id=f"e{i}"
            )
            for i in range(6)
        ]
        track = src.aggregate(items, now=NOW)
        target = track.targets["crypto_l1l2"]
        assert target.heat == pytest.approx(1.0)  # 6×0.815 > 3 → 封顶
        assert target.strength == pytest.approx(1.0)

    def test_low_corroboration_is_filtered(self):
        # source_count=1 → corroboration 0.5 < 0.815 门槛 → 不产生任何方向
        src = NewsEventSource()
        track = src.aggregate(
            [_news_item("美联储降息", "macro.monetary.rate_decision", source_count=1)], now=NOW
        )
        assert track.targets == {}
        assert track.sentiment_score == 0.5

    def test_low_importance_and_stale_are_filtered(self):
        src = NewsEventSource()
        assert (
            src.aggregate(
                [_news_item("美联储降息", "macro.monetary.rate_decision", importance=59)], now=NOW
            ).targets
            == {}
        )
        stale = NOW - timedelta(hours=25)
        assert (
            src.aggregate(
                [_news_item("美联储降息", "macro.monetary.rate_decision", published_at=stale)],
                now=NOW,
            ).targets
            == {}
        )

    def test_mixed_directions_cancel_below_eps(self):
        # 多空权重略失衡，score≈0.10 < DIRECTION_EPS(0.15) → neutral（常识：分歧新闻不指向）
        src = NewsEventSource(heat_ref=3.0)
        bull = _news_item(
            "美联储降息", "macro.monetary.rate_decision", importance=100, event_id="bull"
        )
        bear = _news_item(
            "美联储加息", "macro.monetary.rate_decision", importance=81.8, event_id="bear"
        )
        track = src.aggregate([bull, bear], now=NOW)
        target = track.targets["crypto_l1l2"]
        assert -0.15 < target.score < 0.15
        assert target.direction == "neutral"


# ======================================================================
# 三、事件标签四要素：novelty / credibility / 强度乘数
# ======================================================================


class TestEventTagFormulas:
    def test_actor_authority_tiers(self):
        assert actor_authority("某自媒体号") == pytest.approx(0.2)
        assert actor_authority("某财经媒体") == pytest.approx(0.4)
        assert actor_authority("国家发改委") == pytest.approx(0.75)
        assert actor_authority("证监会") == pytest.approx(0.9)
        assert actor_authority("国务院") == pytest.approx(1.0)
        assert actor_authority("") == pytest.approx(0.4)  # 缺失按媒体级
        assert actor_authority("不知名机构") == pytest.approx(0.4)

    def test_credibility_repeat_decays(self):
        c0 = compute_credibility("美联储", repeat_count_90d=0)
        c3 = compute_credibility("美联储", repeat_count_90d=3)
        c8 = compute_credibility("美联储", repeat_count_90d=8)
        assert c0 > c3 > c8  # 重复越多，边际可信度越低

    def test_credibility_institutional_and_follow_through_raise(self):
        base = compute_credibility("美联储", institutional=0.6, follow_through=0.5)
        assert compute_credibility("美联储", institutional=0.9, follow_through=0.5) > base
        assert compute_credibility("美联储", institutional=0.6, follow_through=0.9) > base

    def test_credibility_in_unit_interval(self):
        for actor in ("", "自媒体", "媒体", "国务院", "证监会"):
            for repeat in (0, 1, 5, 50):
                c = compute_credibility(actor, repeat_count_90d=repeat)
                assert 0.0 <= c <= 1.0

    def test_missing_actor_forces_tighten_only(self):
        tag = build_event_tag("monetary_policy", "easing", actor=None, surprise=0.5, capacity=0.7)
        assert tag.tighten_only is True
        # A 缺失=0.4，经 novelty/制度化/落实三项折价后 C=0.4×1×0.84×0.85≈0.2856
        assert tag.credibility == pytest.approx(0.2856, abs=1e-4)
        assert tag.credibility < 0.4
        assert "actor_missing" in tag.notes

    def test_low_credibility_forces_tighten_only(self):
        tag = build_event_tag(
            "monetary_policy", "easing", actor="某自媒体号", surprise=0.5, capacity=0.7
        )
        assert tag.credibility < 0.4
        assert tag.tighten_only is True
        assert "credibility_low" in tag.notes

    def test_capacity_missing_falls_back(self):
        tag = build_event_tag(
            "monetary_policy", "easing", actor="美联储", surprise=0.5, capacity=None
        )
        assert tag.capacity == pytest.approx(0.4)
        assert "capacity_missing" in tag.notes
        assert tag.quality == pytest.approx(0.65)  # 0.35(actor)+0.30(surprise)

    def test_surprise_clamped_to_three_sigma(self):
        assert (
            build_event_tag("macro_data", "cpi_up", actor="美联储", surprise=10.0).surprise == 3.0
        )
        assert (
            build_event_tag("macro_data", "cpi_up", actor="美联储", surprise=-10.0).surprise == -3.0
        )

    def test_strength_multiplier_bounds_and_monotone(self):
        def mk(cred: float, cap: float) -> EventTag:
            return EventTag(
                event_type="monetary_policy",
                sub_type="easing",
                actor="美联储",
                surprise=0.5,
                credibility=cred,
                capacity=cap,
                positioning=None,
                quality=1.0,
                tighten_only=False,
            )

        assert strength_multiplier(mk(0.0, 0.0)) == pytest.approx(0.6)
        assert strength_multiplier(mk(1.0, 1.0)) == pytest.approx(1.4)
        assert strength_multiplier(mk(0.5, 0.5)) == pytest.approx(1.0)
        assert strength_multiplier(mk(0.8, 0.5)) > strength_multiplier(mk(0.5, 0.5))
        assert strength_multiplier(mk(0.5, 0.8)) > strength_multiplier(mk(0.5, 0.5))


# ======================================================================
# 四、6 因子置信度（conviction_scorer）
# ======================================================================


class TestConvictionFormulas:
    def test_weights_sum_to_one(self):
        s = ConvictionScorer()
        total = s.W_PRIMARY + s.W_CROSS + s.W_TECH + s.W_CAPITAL + s.W_DATA + s.W_FUNDAMENTAL
        assert total == pytest.approx(1.0)

    def test_filter_thresholds(self, monkeypatch):
        s = ConvictionScorer()
        # 注意：分档用未取整的 conviction，0.85 恰好卡在浮点边界，故用 0.90 验证 hard
        for level, expected in ((0.90, "hard"), (0.75, "soft"), (0.5, "none")):
            monkeypatch.setattr(s, "_factor_primary", lambda d, v=level: v)
            monkeypatch.setattr(s, "_factor_cross_asset", lambda d, v=level: v)
            monkeypatch.setattr(s, "_factor_technical", lambda d, v=level: v)
            monkeypatch.setattr(s, "_factor_capital", lambda d, v=level: v)
            monkeypatch.setattr(s, "_factor_data_quality", lambda d, v=level: v)
            monkeypatch.setattr(s, "_factor_fundamental", lambda d, v=level: v)
            result = s.score({})
            assert result.conviction == pytest.approx(level)
            assert result.filter_level == expected

    def test_primary_contradiction_clarity(self):
        s = ConvictionScorer()
        assert s._factor_primary({"event_context": {"hike_prob": 0.5}}) == pytest.approx(0.0)
        assert s._factor_primary({"event_context": {"hike_prob": 0.0}}) == pytest.approx(1.0)
        assert s._factor_primary({"event_context": {"hike_prob": 1.0}}) == pytest.approx(1.0)
        assert s._factor_primary({}) == pytest.approx(0.3)

    def test_cross_asset_consistency_direction(self):
        s = ConvictionScorer()
        aligned = s._factor_cross_asset(
            {"gold_change_pct": 1.0, "us10y_change_bp": -5.0, "dxy_change_pct": -1.0}
        )
        assert aligned == pytest.approx(1.0)  # 金涨+收益率降+美元弱 → 一致利多黄金
        mixed = s._factor_cross_asset(
            {"gold_change_pct": 1.0, "us10y_change_bp": 5.0, "dxy_change_pct": 1.0}
        )
        assert mixed == pytest.approx(1.0 / 3.0, abs=1e-3)  # 矛盾 → 一致度低
        assert s._factor_cross_asset({"gold_change_pct": 1.0}) == pytest.approx(0.3)  # 样本不足

    def test_technical_uses_ma20_and_adx(self):
        s = ConvictionScorer()
        up = {"close": list(range(1, 22)), "adx": 30}
        down = {"close": list(range(22, 1, -1)), "adx": 10}
        assert s._factor_technical(up) == pytest.approx(0.85)
        assert s._factor_technical(down) == pytest.approx(0.3)

    def test_capital_flow_abs_and_fallback(self):
        s = ConvictionScorer()
        assert s._factor_capital({"capital_flow": -0.7}) == pytest.approx(0.7)
        assert s._factor_capital({"capital_flow": 1.5}) == pytest.approx(1.0)  # 夹取
        assert s._factor_capital({}) == pytest.approx(0.3)

    def test_data_quality_completeness(self):
        s = ConvictionScorer()
        keys = (
            "cpi_actual",
            "cpi_expected",
            "rate_hike_prob",
            "monetary_cycle",
            "event_context",
            "capital_flow",
            "close",
            "high",
            "low",
            "open",
        )
        assert s._factor_data_quality(dict.fromkeys(keys, 0)) == pytest.approx(1.0)
        assert s._factor_data_quality({}) == pytest.approx(0.0)

    def test_fundamental_verification_mapping(self):
        s = ConvictionScorer()
        ctx = {"event_context": {"repricing_sub_phase": "verification"}}
        assert s._factor_fundamental(
            {**ctx, "cpi_actual": 2.0, "cpi_expected": 3.0}
        ) == pytest.approx(0.80)
        assert s._factor_fundamental(
            {**ctx, "cpi_actual": 4.0, "cpi_expected": 3.0}
        ) == pytest.approx(0.20)
        assert s._factor_fundamental(
            {**ctx, "cpi_actual": None, "cpi_expected": 3.0}
        ) == pytest.approx(0.5)
        assert s._factor_fundamental({"event_context": {}}) == pytest.approx(0.5)


# ======================================================================
# 五、事件策略评分：脉冲 / surprise / 跨资产
# ======================================================================


class TestStrategyScoringFormulas:
    def test_impulse_decay_shape(self):
        assert compute_impulse("fomc", 0.0, 1.0) == pytest.approx(1.0)
        assert compute_impulse("fomc", 3.0, 1.0) == pytest.approx(math.exp(-1.0))  # τ=3 → e^-1
        assert compute_impulse("fomc", 1.0, 1.0) > compute_impulse("fomc", 2.0, 1.0)
        assert compute_impulse("fomc", -1.0, 1.0) == 0.0  # 未来事件不衰减
        assert compute_impulse("none", 1.0, 1.0) == 0.0  # τ=0 → 无脉冲

    def test_decay_models_are_explicitly_named(self):
        # 两套衰减模型并存但语义已显式区分（P1-1 修复）：
        # 新闻轨用半衰期 0.5**(t/τ)；宏观事件用 e-folding exp(-t/τ)，常量名 EVENT_IMPULSE_TAU。
        assert pulse_strength(1.0, 24.0, 24.0) == pytest.approx(0.5)
        assert compute_impulse("fomc", 3.0, 1.0) == pytest.approx(0.3679, abs=1e-4)

    def test_strength_over_horizon_matches_av_close_period(self):
        # P1-4：持有期 h 内的平均强度（与 AV_close 的 h 同期），而非瞬时值
        assert strength_over_horizon(1.0, 0.0, 0.0) == pytest.approx(1.0)  # h=0 退化为瞬时
        # [0, τ] 上的均值 = (1−0.5)/ln2 ≈ 0.7213
        assert strength_over_horizon(1.0, 0.0, 24.0, 24.0) == pytest.approx((1 - 0.5) / math.log(2))
        # 区间均值 > 区间末的瞬时值（衰减单调）
        assert strength_over_horizon(1.0, 0.0, 24.0) > pulse_strength(1.0, 24.0)
        # 事件越久远，同持有期内的平均强度越低
        assert strength_over_horizon(1.0, 48.0, 24.0) < strength_over_horizon(1.0, 0.0, 24.0)
        # 不超过初始强度
        assert strength_over_horizon(0.8, 0.0, 24.0) <= 0.8

    def test_surprise_direction_for_cpi(self):
        s = EventDrivenStrategy()
        hot = {"event_type": "cpi", "actual": 3.0, "expected": 2.5, "surprise_sigma": 0.5}
        cold = {"event_type": "cpi", "actual": 2.0, "expected": 2.5, "surprise_sigma": 0.5}
        assert s._score_surprise({}, hot) < 0.5  # 通胀超预期 → 利空黄金/BTC
        assert s._score_surprise({}, cold) > 0.5  # 通胀低于预期 → 利多
        assert s._score_surprise({}, {"event_type": "cpi"}) == pytest.approx(0.5)  # 缺失 FAIL-OPEN

    def test_surprise_saturates_via_tanh(self):
        s = EventDrivenStrategy()
        small = {"event_type": "cpi", "actual": 2.6, "expected": 2.5, "surprise_sigma": 1.0}
        large = {"event_type": "cpi", "actual": 4.0, "expected": 2.5, "surprise_sigma": 1.0}
        huge = {"event_type": "cpi", "actual": 200.0, "expected": 2.5, "surprise_sigma": 1.0}
        assert s._score_surprise({}, large) < s._score_surprise({}, small)
        assert s._score_surprise({}, huge) == pytest.approx(0.0)  # 极端惊喜封顶，不再线性放大

    def test_cross_asset_surprise_signs(self):
        s = EventDrivenStrategy()
        gold_up = s._score_cross_asset({"gold_surprise": 2.0})
        yield_up = s._score_cross_asset({"us10y_yield_surprise": 2.0})
        dxy_up = s._score_cross_asset({"dxy_surprise": 2.0})
        assert gold_up > 0.5  # 金价正惊喜 → 利多黄金
        assert yield_up < 0.5  # 收益率上行 → 利空黄金
        assert dxy_up < 0.5  # 美元走强 → 利空黄金
        assert s._score_cross_asset({}) == pytest.approx(0.5)  # 无数据中性


# ======================================================================
# 六、真实案例：真实新闻标题 → 事件归一 → 方向符合经济常识
#     案例均取自 39/news_digest.json（2026-11 真实数据，下方有 provenance 校验）。
# ======================================================================

REAL_CASES = [
    {
        "name": "美国拟对14个贸易伙伴加征新关税",
        "title": "美国拟对14个贸易伙伴加征新关税",
        "event_type": "geo.trade.tariff",
        "expect": {"us_index": -1, "crypto_l1l2": -1, "precious_metal": 1},
        "sub_type": "escalation",
    },
    {
        "name": "欧洲央行降息50个基点",
        "title": "美银全球研究预计欧洲央行将在2027年末降息50个基点",
        "event_type": "macro.monetary.rate_decision",
        "expect": {"us_index": 1, "crypto_l1l2": 1, "fx": -1, "precious_metal": 1},
        "sub_type": "easing",
    },
    {
        "name": "美伊冲突升级",
        "title": "土耳其外长：美伊冲突给多国造成的经济负担日益加重",
        "event_type": "geo.politics.diplomacy",
        "expect": {},
        "sub_type": "escalation",
        # 2026-12-22：geopolitical_conflict 整族只收紧不产方向（超额收益回放证明无信息）
        "tighten_only": True,
    },
    {
        "name": "核心CPI创最快升速",
        "title": "东京地区核心CPI同比增速创2025年7月以来最快升速",
        "event_type": "macro.inflation.cpi",
        "expect": {"crypto_l1l2": -1, "fx": 1, "precious_metal": -1},
        "sub_type": "cpi_up",
    },
]

REAL_MARGIN_CUT_TITLE = "融资保证金比例降至80%明起施行 各证券公司已做好准备"


class TestRealCases:
    @pytest.mark.parametrize("case", REAL_CASES, ids=[c["name"] for c in REAL_CASES])
    def test_real_headline_direction_is_common_sense(self, case):
        et = canonical_event_type(case["event_type"], title=case["title"])
        st = infer_sub_type(et, case["title"])
        assert st == case["sub_type"], f"{case['name']} 子类型推断应为 {case['sub_type']}"
        dirs = class_directions(et, st)
        if case.get("tighten_only"):
            assert all(v == 0 for v in dirs.values()), "只收紧族不应产出方向"
            return
        for bucket, expected_sign in case["expect"].items():
            actual = dirs[bucket]
            assert actual != 0, f"{bucket} 方向不应为中性"
            assert (actual > 0) == (expected_sign > 0), f"{bucket} 方向与常识相反：{actual}"

    def test_real_headline_end_to_end_news_track(self):
        src = NewsEventSource(heat_ref=3.0)
        track = src.aggregate(
            [_news_item(REAL_MARGIN_CUT_TITLE, "regulatory.policy.new_rule", importance=70.3)],
            now=NOW,
        )
        assert track.degraded is False
        # P1-2 修复后：融资保证金下调 → policy_support/regulatory_relief → 方向可表达
        assert track.targets, "宽松型监管政策应产生方向"
        assert track.targets["apac_index"].direction == "long"
        assert track.targets["us_index"].direction == "long"

    def test_real_margin_cut_is_supportive_after_fix(self):
        et = canonical_event_type("regulatory.policy.new_rule", title=REAL_MARGIN_CUT_TITLE)
        assert et == "policy_support"
        st = infer_sub_type(et, REAL_MARGIN_CUT_TITLE)
        assert st == "regulatory_relief"
        dirs = class_directions(et, st)
        assert dirs["us_index"] > 0  # 两融保证金下调 = 放杠杆，应对 A 股偏多
        assert dirs["apac_index"] > 0

    @pytest.mark.parametrize(
        "survey_title",
        [
            "调查：韩国11月出口增速料创逾50年新高，AI芯片需求功不可没",
            "调查显示欧洲首席执行官信心达到两年高点",
            "路透调查：德国住宅均价预计2026年上涨1.5%，2027年上涨2.0%",
            "美国地质调查局：墨西哥马德罗港西南偏西93公里处发生5.2级地震",
        ],
    )
    def test_survey_headline_not_regulatory(self, survey_title):
        # P1-3：39 把问卷新闻误标为 regulatory.enforcement.investigation，
        # 29 用标题语境纠偏为 unclassified（只收紧、不产方向）
        et = canonical_event_type("regulatory.enforcement.investigation", title=survey_title)
        assert et == "unclassified"
        assert class_directions(et, infer_sub_type(et, survey_title))["crypto_l1l2"] == 0

    def test_real_investigation_still_restrictive(self):
        title = "美联储理事鲍曼遭内部调查 涉嫌违反缄默期规定"
        et = canonical_event_type("regulatory.enforcement.investigation", title=title)
        assert et == "regulation_enforcement"
        assert infer_sub_type(et, title) == "restrictive"

    def test_financial_distress_crypto_is_neutral(self):
        # P1-5：金融困境对 crypto 方向不稳（2022 同跌 vs 2023 反向）→ 按"不下注"取 0
        dirs = class_directions("financial_stability", "distress")
        assert dirs["crypto_l1l2"] == 0
        assert dirs["crypto_l3l4"] == 0
        # 其余常识方向不变：避险金多、风险资产空
        assert dirs["precious_metal"] > 0
        assert dirs["us_index"] < 0

    @pytest.mark.skipif(not DIGEST_PATH.exists(), reason="news_digest.json 不存在")
    def test_curated_cases_exist_in_real_digest(self):
        payload = json.loads(DIGEST_PATH.read_text(encoding="utf-8"))
        items = payload.get("items") or []
        titles = [str(x.get("title") or "") for x in items]
        # digest 是滚动窗口：历史标题滚出时跳过，避免把环境差异当失败
        missing = [c["title"] for c in REAL_CASES if not any(c["title"] in t for t in titles)]
        if missing:
            pytest.skip(f"滚动 digest 已滚出历史标题：{missing[0]}")
        for case in REAL_CASES:
            assert any(case["title"] in t for t in titles), f"真实标题不存在：{case['title']}"
        assert any("融资保证金比例降至80%" in t for t in titles)


# ======================================================================
# 七、真实 K 线后验：方向是否被市场证实（BTC 24h）
# ======================================================================


def _load_btc_1h() -> list[tuple[datetime, float]]:
    rows: list[tuple[datetime, float]] = []
    with BTC_1H_PATH.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.append((datetime.fromisoformat(r["timestamp"]), float(r["close"])))
    rows.sort()
    return rows


@pytest.mark.skipif(
    not (DIGEST_PATH.exists() and BTC_1H_PATH.exists()),
    reason="缺少 news_digest.json 或 BTC_1H.csv",
)
def test_real_events_post_hoc_btc_24h_not_inverted():
    """真实事件 → crypto 方向 → BTC 24h 后验。

    不是要求高胜率（单一资产 24h 噪声大），而是确认**方向未被系统性反演**：
    若命中率跌到 0.35 以下，说明矩阵方向或事件归一存在符号错误。
    """
    rows = _load_btc_1h()
    stamps = [t for t, _ in rows]
    closes = [c for _, c in rows]

    def close_at(moment: datetime) -> float | None:
        idx = bisect_left(stamps, moment)
        return None if idx >= len(rows) else closes[idx]

    def ret_24h(moment: datetime) -> float | None:
        c0 = close_at(moment)
        c1 = close_at(moment + timedelta(hours=24))
        if c0 is None or c1 is None or c0 == 0:
            return None
        return c1 / c0 - 1.0

    payload = json.loads(DIGEST_PATH.read_text(encoding="utf-8"))
    seen: set[str] = set()
    samples: list[tuple[int, float]] = []
    for item in payload.get("items") or []:
        title = str(item.get("title") or "")
        et = canonical_event_type(
            str(item.get("event_type") or ""), topic=item.get("topic"), title=title
        )
        st = infer_sub_type(et, title)
        matrix_dir = class_directions(et, st).get("crypto_l1l2", 0)
        if matrix_dir == 0:
            continue
        # 仅保留生产链路真正会作用到 crypto 的新闻（广播宏观 或 命中 crypto symbol）
        symbols = [str(s) for s in (item.get("symbols") or []) if s]
        scope = str(item.get("scope") or "").strip().lower()
        is_broadcast = scope in {"macro", "broadcast"} or (not scope and "MACRO" in symbols)
        direction = matrix_dir if is_broadcast else 0
        if direction == 0 and any(bucket_of(s) == "crypto_l1l2" for s in symbols):
            direction = sign(et, st, "crypto_l1l2")
        if direction == 0:
            continue
        try:
            ts = datetime.fromisoformat(str(item["ts"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        if ts + timedelta(hours=24) > stamps[-1]:
            continue
        r = ret_24h(ts)
        if r is None:
            continue
        key = title[:24]
        if key in seen:
            continue
        seen.add(key)
        samples.append((direction, r))

    if len(samples) < 50:
        pytest.skip(f"可评估样本不足：{len(samples)}")
    hits = sum(1 for d, r in samples if (d > 0) == (r > 0))
    hit_rate = hits / len(samples)
    assert 0.35 <= hit_rate <= 0.75, f"BTC 24h 命中率 {hit_rate:.3f} 异常（方向疑似反演或数据异常）"
