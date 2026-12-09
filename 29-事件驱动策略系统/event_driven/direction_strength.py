"""29 域 A3：direction_strength —— 分类别多方融合 + 脉冲衰减 + 交接 + 滞回。

从 ``event_gate_runner`` 拆出的纯计算模块（SPEC-29 §5.2 / §5.3）：

* 脉冲衰减：``S_c(t) = S0_c × 0.5 ** (t / half_life_h)``
* 交接权重：``w_shock = clip((S - off) / (on - off), 0, 1)``
* 双轨融合：新闻轨 + 宏观轨，同向合并 +0.05 / 反向 ×0.80（双高 → conflict）/ 单轨直通
* 滞回状态机：inactive ⇄ active ⇄ hold，含 MIN_HOLD 30min 防抖与 MAX_HOLD 6h 强制复评

设计原则：FAIL-OPEN。宏观轨未接线（P1）时退化为新闻轨单轨，行为与旧 runner 一致；
不抛异常，任何输入异常都产出 ``inactive`` 安全态。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from .history_regulator import regulate_strength

# --- 默认阈值（与 event_gate_runner / SPEC §5.4 对齐）---
DEFAULT_ON: float = 0.75
DEFAULT_OFF: float = 0.55
DEFAULT_HALF_LIFE_H: float = 24.0
MIN_HOLD_S: float = 30 * 60.0  # 30min 防抖
MAX_HOLD_S: float = 6 * 3600.0  # 6h 强制复评

# G-11：分事件半衰期与时间止损（可计算代理 §5）
HALF_LIFE_BY_EVENT: dict[str, float] = {
    "monetary_policy": 72.0,
    "fiscal_policy": 72.0,
    "policy_support": 72.0,
    "policy_tightening": 72.0,
    "trade_policy": 72.0,
    "sanctions": 72.0,
    "geopolitical_conflict": 24.0,
    "macro_data": 24.0,
    "financial_stability": 72.0,
    "crypto_specific": 12.0,
    "tech_upgrade": 48.0,
    "earnings": 120.0,
    "idiosyncratic_scandal": 120.0,
    "regulatory": 72.0,
}
DEFAULT_TIME_STOP_H: float = 120.0
TIME_STOP_H_BY_EVENT: dict[str, float] = {
    "monetary_policy": 240.0,
    "fiscal_policy": 240.0,
    "policy_support": 240.0,
    "policy_tightening": 120.0,
    "geopolitical_conflict": 72.0,
    "macro_data": 72.0,
    "earnings": 480.0,
    "idiosyncratic_scandal": 480.0,
}


def half_life_for(event_type: str | None, *, overrides: Mapping[str, float] | None = None) -> float:
    """事件类型 → 半衰期（未知回退 24h；overrides 优先）。"""
    key = str(event_type or "").strip().lower()
    if overrides and key in overrides:
        try:
            return float(overrides[key])
        except (TypeError, ValueError):
            return DEFAULT_HALF_LIFE_H
    return float(HALF_LIFE_BY_EVENT.get(key, DEFAULT_HALF_LIFE_H))


def time_stop_for(event_type: str | None, *, overrides: Mapping[str, float] | None = None) -> float:
    """事件类型 → 时间止损窗（小时）；未知回退 DEFAULT_TIME_STOP_H。"""
    key = str(event_type or "").strip().lower()
    if overrides and key in overrides:
        try:
            return float(overrides[key])
        except (TypeError, ValueError):
            return DEFAULT_TIME_STOP_H
    return float(TIME_STOP_H_BY_EVENT.get(key, DEFAULT_TIME_STOP_H))


_VALID_DIRS = ("long", "short")


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _parse_ts(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def pulse_strength(s0: float, elapsed_h: float, half_life_h: float = DEFAULT_HALF_LIFE_H) -> float:
    """脉冲衰减：S_c(t) = S0 × 0.5 ** (t / half_life_h)。

    验收性质：S(24h) = S0/2（当 half_life_h=24）。
    """
    if s0 is None:
        return 0.0
    base = _clamp(float(s0), 0.0, 1.0)
    if base <= 0.0 or elapsed_h <= 0.0 or half_life_h <= 0.0:
        return base
    return _clamp(base * (0.5 ** (float(elapsed_h) / float(half_life_h))), 0.0, 1.0)


def strength_over_horizon(
    s0: float,
    elapsed_h: float,
    horizon_h: float,
    half_life_h: float = DEFAULT_HALF_LIFE_H,
) -> float:
    """持有期 [elapsed_h, elapsed_h + horizon_h] 内的平均脉冲强度。

    P1-4 口径一致性：``AV_close`` 用持有期 h 内的收益分布，强度也须取同一 h 的均值，
    不能拿瞬时值比阈值，否则阈值与价值不同期。h≤0 退化为 ``pulse_strength``。
    """
    base = _clamp(float(s0), 0.0, 1.0)
    if base <= 0.0 or horizon_h <= 0.0 or half_life_h <= 0.0:
        return pulse_strength(base, elapsed_h, half_life_h)
    start = max(0.0, float(elapsed_h))
    decay = math.log(2.0) / float(half_life_h)  # 0.5**(t/τ) = exp(-ln2·t/τ)
    span = float(horizon_h)
    avg = (math.exp(-decay * start) - math.exp(-decay * (start + span))) / (decay * span)
    return _clamp(base * avg, 0.0, 1.0)


def handoff_weight(s: float, off: float = DEFAULT_OFF, on: float = DEFAULT_ON) -> float:
    """w_shock = clip((s - off) / (on - off), 0, 1)。

    边界：s ≤ off → 0（residual，宏观 news 维吃满情绪）；s ≥ on → 1（acute，宏观 news 维恒 0.5）。
    """
    if on <= off:
        return 1.0 if s >= off else 0.0
    return _clamp((float(s) - off) / (on - off), 0.0, 1.0)


def news_dim_value(news_sentiment: float, w_shock: float) -> float:
    """宏观 news 维取值：0.5 + (news_sentiment - 0.5) × (1 - w_shock)。

    * acute（w=1）→ 0.5 中性，避免与 29 脉冲重复计权；
    * residual（w=0）→ 吃满 news_sentiment（完整情绪）。
    """
    ns = _clamp(float(news_sentiment), 0.0, 1.0)
    w = _clamp(float(w_shock), 0.0, 1.0)
    return _clamp(0.5 + (ns - 0.5) * (1.0 - w), 0.0, 1.0)


@dataclass(frozen=True)
class TrackSignal:
    """单轨（新闻 / 宏观）对单个资产类别的方向信号。"""

    available: bool = False
    direction: str = "neutral"  # long | short | neutral
    strength: float = 0.0


@dataclass(frozen=True)
class FusedSignal:
    """新闻轨 + 宏观轨融合后的方向/强度。"""

    direction: str
    strength: float
    conflict: bool = False


def fuse(news: TrackSignal, macro: TrackSignal, *, on: float = DEFAULT_ON) -> FusedSignal:
    """双轨融合（SPEC §5.3）。

    * 两轨同向：``S = clip(1 - (1-Sm)(1-Sn) + 0.05, 0, 1)``
    * 两轨反向：``S = max(Sm, Sn) × 0.80``；若两者均 ≥ on → conflict（不动作）
    * 单轨：取该轨方向与强度
    * 无轨：neutral / 0.0
    """
    n_avail = bool(news.available) and news.direction in _VALID_DIRS
    m_avail = bool(macro.available) and macro.direction in _VALID_DIRS
    n_s = _clamp(float(news.strength), 0.0, 1.0) if n_avail else 0.0
    m_s = _clamp(float(macro.strength), 0.0, 1.0) if m_avail else 0.0

    if n_avail and m_avail:
        if news.direction == macro.direction:
            merged = 1.0 - (1.0 - m_s) * (1.0 - n_s) + 0.05
            return FusedSignal(
                direction=news.direction, strength=_clamp(merged, 0.0, 1.0), conflict=False
            )
        # 反向
        s = max(m_s, n_s) * 0.80
        conflict = (m_s >= on) and (n_s >= on)
        if conflict:
            return FusedSignal(direction="neutral", strength=s, conflict=True)
        winner = news.direction if n_s >= m_s else macro.direction
        return FusedSignal(direction=winner, strength=s, conflict=False)
    if n_avail:
        return FusedSignal(direction=news.direction, strength=n_s, conflict=False)
    if m_avail:
        return FusedSignal(direction=macro.direction, strength=m_s, conflict=False)
    return FusedSignal(direction="neutral", strength=0.0, conflict=False)


@dataclass(frozen=True)
class FusedClass:
    """单个资产类别融合后的完整结果（runner 据此序列化进 VetoState.targets）。"""

    asset_class: str
    direction: str
    strength: float  # 融合后、已衰减，并已乘历史调节器
    raw_news_strength: float
    phase: str  # acute | decay | residual
    handoff_weight: float
    elapsed_h: float
    half_life_h: float = DEFAULT_HALF_LIFE_H
    time_stopped: bool = False
    history_multiplier: float = 1.0
    history_regulator: Optional[Mapping[str, Any]] = None


@dataclass(frozen=True)
class GateEvaluation:
    state: str  # active | hold | inactive | conflict
    classes: tuple
    max_strength: float
    macro: dict
    reason: str
    active_since: Optional[str]
    active_direction: Optional[str]
    all_classes: tuple = ()  # 所有有方向的融合类别（含未达阈值的），供审计/调节器留痕


class DirectionStrength:
    """分类别融合 + 滞回状态机。无状态，每次 evaluate 依赖 previous 持久态。"""

    def __init__(
        self,
        on: float = DEFAULT_ON,
        off: float = DEFAULT_OFF,
        half_life_h: float = DEFAULT_HALF_LIFE_H,
        min_hold_s: float = MIN_HOLD_S,
        max_hold_s: float = MAX_HOLD_S,
        half_life_by_event: Optional[Mapping[str, float]] = None,
        time_stop_by_event: Optional[Mapping[str, float]] = None,
        time_stop_h: float = DEFAULT_TIME_STOP_H,
        history_provider: Optional[Callable[[str, str], Optional[Mapping[str, Any]]]] = None,
    ) -> None:
        self.on = float(on)
        self.off = float(off)
        self.half_life_h = float(half_life_h)
        self.min_hold_s = float(min_hold_s)
        self.max_hold_s = float(max_hold_s)
        self.half_life_by_event = dict(half_life_by_event or {})
        self.time_stop_by_event = dict(time_stop_by_event or {})
        self.time_stop_h = float(time_stop_h)
        # §5.8 历史周期相似度调节器：只调节强度，不决定方向；None → 行为与接线前完全一致
        self.history_provider = history_provider

    # -- 公共 API ----------------------------------------------------------
    def evaluate(
        self,
        news_targets: Mapping[str, Any],
        *,
        macro_view: Optional[Mapping[str, TrackSignal]] = None,
        previous: Optional[Mapping[str, Any]] = None,
        now: datetime,
        event_types: Optional[Mapping[str, str]] = None,
        history_event_types: Optional[Mapping[str, str]] = None,
    ) -> GateEvaluation:
        prev = previous or {}
        prev_state = str(prev.get("state") or "inactive")
        prev_updated = _parse_ts(prev.get("updated_at"))
        prev_targets = prev.get("targets") or []
        prev_target_map = {
            (str(t.get("asset_class")), str(t.get("direction"))): t
            for t in prev_targets
            if isinstance(t, Mapping)
        }
        active_since = _parse_ts(prev.get("active_since"))
        active_direction = prev.get("active_direction")

        macro_view = macro_view or {}

        # 1) 逐类别融合 + 衰减（all_fused 不过滤 off；qualifying 才是触发候选）
        # 宏观轨可独有桶（新闻轨无信号）：此时新闻轨 unavailable，不伪造新闻脉冲
        all_fused: list[FusedClass] = []
        conflict_detected = False
        news_map = dict(news_targets or {})
        ordered_classes = list(news_map.keys()) + [
            key for key in macro_view.keys() if key not in news_map
        ]
        for asset_class in ordered_classes:
            target = news_map.get(asset_class)
            elapsed_h = 0.0
            hl = self.half_life_h
            time_stopped = False
            raw_news = 0.0
            if target is not None:
                direction = str(getattr(target, "direction", "neutral") or "neutral")
                if direction not in _VALID_DIRS:
                    continue
                raw_news = _clamp(float(getattr(target, "strength", 0.0) or 0.0), 0.0, 1.0)
                event_ids = tuple(getattr(target, "event_ids", ()) or ())
                elapsed_h = self._elapsed_hours(
                    asset_class, direction, prev_target_map, prev_updated, now, event_ids
                )
                etype = ""
                if isinstance(event_types, Mapping):
                    etype = str(event_types.get(asset_class) or "")
                if not etype:
                    etype = str(getattr(target, "event_type", "") or "")
                hl = (
                    half_life_for(etype, overrides=self.half_life_by_event)
                    if etype
                    else self.half_life_h
                )
                stop_h = (
                    time_stop_for(etype, overrides=self.time_stop_by_event)
                    if etype
                    else self.time_stop_h
                )
                time_stopped = stop_h > 0 and elapsed_h >= stop_h
                decayed = 0.0 if time_stopped else pulse_strength(raw_news, elapsed_h, hl)
                news_sig = TrackSignal(available=True, direction=direction, strength=decayed)
            else:
                news_sig = TrackSignal(available=False)
            macro_sig = macro_view.get(asset_class, TrackSignal(available=False))
            fused = fuse(news_sig, macro_sig, on=self.on)
            if fused.conflict:
                conflict_detected = True
            if fused.direction not in _VALID_DIRS:
                continue  # neutral / conflict 不产生目标
            # §5.8 历史经验调节：只调强度，不改方向；provider 缺失/异常 → 乘数 1.0
            hist_multiplier = 1.0
            hist_regulator: Optional[Mapping[str, Any]] = None
            effective_strength = fused.strength
            if self.history_provider is not None:
                hist_etype = ""
                if isinstance(history_event_types, Mapping):
                    hist_etype = str(history_event_types.get(asset_class) or "")
                try:
                    analog = self.history_provider(asset_class, hist_etype)
                except Exception:  # noqa: BLE001 — 调节器故障不得阻断门禁
                    analog = None
                hist_regulator = regulate_strength(fused.strength, analog)
                hist_multiplier = float(hist_regulator.get("multiplier") or 1.0)
                effective_strength = float(
                    hist_regulator.get("adjusted_strength") or fused.strength
                )
            all_fused.append(
                FusedClass(
                    asset_class=asset_class,
                    direction=fused.direction,
                    strength=round(effective_strength, 4),
                    raw_news_strength=round(raw_news, 4),
                    phase=self._phase(effective_strength),
                    handoff_weight=round(handoff_weight(effective_strength, self.off, self.on), 4),
                    elapsed_h=round(elapsed_h, 4),
                    half_life_h=hl,
                    time_stopped=time_stopped,
                    history_multiplier=round(hist_multiplier, 6),
                    history_regulator=hist_regulator,
                )
            )

        all_fused.sort(key=lambda c: c.strength, reverse=True)
        qualifying = [c for c in all_fused if c.strength >= self.off]
        max_strength = qualifying[0].strength if qualifying else 0.0
        dominant = qualifying[0].direction if qualifying else None
        qualifying_dirs = {c.direction for c in qualifying}

        # 2) 方向翻转判定：出现 ≥off 的反向信号才算翻转（同向衰减不算）
        streak_broken = (
            prev_state in {"active", "hold"}
            and active_direction is not None
            and qualifying_dirs
            and active_direction not in qualifying_dirs
        )

        # 3) 基础滞回
        if max_strength >= self.on:
            state = "active"
        elif prev_state in {"active", "hold"} and not streak_broken and max_strength >= self.off:
            state = "hold"
        else:
            state = "inactive"

        # 4) MIN_HOLD：窗口内原活跃方向信号尚未消失（即便跌破 off）不退出
        within_min_hold = (
            active_since is not None and (now - active_since).total_seconds() < self.min_hold_s
        )
        active_dir_present = any(c.direction == active_direction for c in all_fused)
        min_hold_rescue = (
            state == "inactive"
            and prev_state in {"active", "hold"}
            and not streak_broken
            and within_min_hold
            and active_dir_present
        )
        if min_hold_rescue:
            state = "active"

        # 5) MAX_HOLD：6h 强制复评，需重新 ≥ on 才保持
        if (
            prev_state in {"active", "hold"}
            and active_since is not None
            and (now - active_since).total_seconds() >= self.max_hold_s
            and max_strength < self.on
        ):
            state = "inactive"
            min_hold_rescue = False

        # 6) 纯 conflict（有反向双高但无可执行类别）
        if conflict_detected and not qualifying and state == "inactive":
            state = "conflict"

        # 7) 进入 targets 的类别：qualifying + MIN_HOLD 救援的跌破 off 原类别
        if state in {"active", "hold"}:
            active_classes = list(qualifying)
            if min_hold_rescue:
                rescue = [
                    c for c in all_fused if c.direction == active_direction and c not in qualifying
                ]
                active_classes.extend(rescue)
            active_classes.sort(key=lambda c: c.strength, reverse=True)
        else:
            active_classes = []

        # 8) active_since / active_direction 维护
        streak_dir = dominant or active_direction
        if state in {"active", "hold"}:
            if (
                prev_state in {"active", "hold"}
                and not streak_broken
                and active_since is not None
                and streak_dir == active_direction
            ):
                new_since = active_since
                new_dir = active_direction
            else:
                new_since = now
                new_dir = streak_dir
        else:
            new_since = None
            new_dir = None

        display_max = active_classes[0].strength if active_classes else max_strength
        reason = self._reason(state, display_max, conflict_detected, min_hold_rescue)
        return GateEvaluation(
            state=state,
            classes=tuple(active_classes),
            max_strength=display_max,
            macro=self._macro_payload(macro_view),
            reason=reason,
            active_since=new_since.isoformat() if isinstance(new_since, datetime) else new_since,
            active_direction=new_dir,
            all_classes=tuple(all_fused),
        )

    # -- 内部 --------------------------------------------------------------
    def _elapsed_hours(
        self,
        asset_class: str,
        direction: str,
        prev_target_map: Mapping,
        prev_updated: Optional[datetime],
        now: datetime,
        event_ids: tuple = (),
    ) -> float:
        """沿上一状态累积 elapsed_h：prev.elapsed_h + Δt（跨 tick 正确累加）。

        刷新语义（SPEC §5.2：t 为**距最近事件**的时间）：若上一状态已记录 event_ids，
        且本 tick 出现新 event_id（新新闻），则脉冲重置 → elapsed_h = 0。
        旧状态缺少 ``event_ids`` 字段（历史文件）时保持累加，向后兼容。
        """
        prev = prev_target_map.get((asset_class, direction))
        if not prev or prev_updated is None:
            return 0.0
        prev_ids = prev.get("event_ids")
        if prev_ids is not None:
            if set(event_ids) - set(prev_ids):
                return 0.0  # 新事件 → 刷新脉冲
        try:
            base = float(prev.get("pulse", {}).get("elapsed_h", 0.0) or 0.0)
        except (AttributeError, TypeError):
            base = 0.0
        dt_h = max(0.0, (now - prev_updated).total_seconds() / 3600.0)
        return base + dt_h

    def _phase(self, strength: float) -> str:
        if strength >= self.on:
            return "acute"
        if strength >= self.off:
            return "decay"
        return "residual"

    def _reason(
        self, state: str, max_strength: float, conflict: bool, min_hold: bool = False
    ) -> str:
        s = round(max_strength, 2)
        if min_hold and state == "active":
            return f"news_shock: min_hold (max_strength {s})"
        if state == "active":
            return f"news_shock: max_strength {s} >= on"
        if state == "hold":
            return f"news_shock: max_strength {s} >= off (hysteresis)"
        if state == "conflict":
            return f"news_shock: track conflict (max_strength {s})"
        return f"news_shock: max_strength {s} < off"

    @staticmethod
    def _macro_payload(macro_view: Mapping[str, TrackSignal]) -> dict:
        avail = [
            s
            for s in (macro_view or {}).values()
            if getattr(s, "available", False) and getattr(s, "direction", "") in _VALID_DIRS
        ]
        if not avail:
            return {"event_type": "none", "phase": "neutral", "available": False, "strength": 0.0}
        top = max(avail, key=lambda s: float(getattr(s, "strength", 0.0)))
        return {
            "event_type": "none",
            "phase": "neutral",
            "available": True,
            "strength": round(float(getattr(top, "strength", 0.0)), 4),
        }


__all__ = [
    "DEFAULT_ON",
    "DEFAULT_OFF",
    "DEFAULT_HALF_LIFE_H",
    "DEFAULT_TIME_STOP_H",
    "HALF_LIFE_BY_EVENT",
    "TIME_STOP_H_BY_EVENT",
    "MIN_HOLD_S",
    "MAX_HOLD_S",
    "half_life_for",
    "time_stop_for",
    "TrackSignal",
    "FusedSignal",
    "FusedClass",
    "GateEvaluation",
    "DirectionStrength",
    "pulse_strength",
    "handoff_weight",
    "news_dim_value",
    "fuse",
]
