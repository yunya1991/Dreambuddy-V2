"""macro_event_source — 宏观日历轨薄封装：日程 + 窗口 + 推理链 → 门禁 ``macro_view``。

SPEC: docs/SPEC-29宏观日历预期门禁-v0.1.md §3（v0.2）；兑现 gate_runner 的 P1 注释。

职责：
    1. 从 ``MacroCalendarSource`` 找当前活跃宏观事件（最近一次未公布/刚公布）；
    2. 用 ``MacroWindowTracker`` 定窗口阶段，``evaluate_macro`` 出方向与置信度；
    3. 转成 ``{bucket: TrackSignal}`` 供 ``DirectionStrength.fuse`` 与新闻轨融合；
    4. 低置信时**不产方向目标**，只给 ``open_block=both``（只禁开、不平仓）。

外部数据（FedWatch 概率变化、DFII10、cross_asset、事后 surprise_z）由
``context_provider(release, phase)`` 注入；未注入/异常 → 低置信或 degraded，FAIL-OPEN。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from .direction_strength import TrackSignal
from .macro_calendar_source import MacroCalendarSource, MacroRelease
from .macro_window_tracker import MacroWindowTracker
from .rate_expectation_chain import RISK_BUCKETS, MacroView, evaluate_macro

__all__ = ["MacroEventSource"]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MacroEventSource:
    def __init__(
        self,
        calendar: MacroCalendarSource | None = None,
        *,
        tracker: MacroWindowTracker | None = None,
        context_provider: Callable[[MacroRelease, str], Mapping[str, Any]] | None = None,
        regime: str = "policy_dominant",
        buckets: tuple[str, ...] = RISK_BUCKETS,
    ) -> None:
        self.calendar = calendar or MacroCalendarSource()
        self.tracker = tracker or MacroWindowTracker()
        self.context_provider = context_provider
        self.regime = regime
        self.buckets = tuple(buckets)

    # ---------------------------------------------------------- 事件选择
    def active_release(self, now: datetime) -> tuple[MacroRelease | None, str]:
        """优先取仍在窗口内的事件：先未来最近的，其次刚过去仍在 repricing 的。"""
        try:
            releases = self.calendar.releases(now)
        except Exception:  # noqa: BLE001 — 日程异常按无事件处理
            return None, "none"
        candidates: list[tuple[MacroRelease, str]] = []
        for item in releases:
            phase = self.tracker.phase(item.event_type, item.release_at, now)
            if phase in ("none", "post_event"):
                continue
            candidates.append((item, phase))
        if not candidates:
            return None, "none"
        upcoming = [c for c in candidates if c[0].release_at > now]
        if upcoming:
            upcoming.sort(key=lambda c: c[0].release_at)
            return upcoming[0]
        candidates.sort(key=lambda c: c[0].release_at, reverse=True)
        return candidates[0]

    # ---------------------------------------------------------- 主入口
    def evaluate(self, now: datetime | None = None) -> MacroView:
        moment = now or _utcnow()
        release, phase = self.active_release(moment)
        if release is None:
            return MacroView(
                available=False,
                direction="neutral",
                open_block="none",
                reason="no_active_macro_event",
                phase="none",
            )
        minutes = round((moment - release.release_at).total_seconds() / 60.0, 2)
        ctx: dict[str, Any] = {
            "event_type": release.event_type,
            "phase": phase,
            "expected": release.expected,
            "previous": release.previous,
            "minutes_since_release": minutes,
            "regime": self.regime,
        }
        # H8：actual 只在公布后消费；事前阶段即使日历行已有值也不得进入推理
        pre_phases = ("none", "pre_event", "hard_veto")
        if phase not in pre_phases and release.actual is not None:
            ctx["actual"] = release.actual
        if self.context_provider is not None:
            try:
                ctx.update(dict(self.context_provider(release, phase) or {}))
            except Exception:  # noqa: BLE001 — 外部数据不可用 → degraded
                ctx["degraded"] = True
        else:
            # 无利率预期数据源：不构成方向证据（保持低置信），但不标 degraded
            ctx.setdefault("prob_change_7d", 0.0)
        if phase in pre_phases:
            ctx.pop("actual", None)
            ctx.pop("surprise_z", None)
        view = evaluate_macro(ctx)
        return MacroView(**{**view.__dict__, "phase": phase, "event_type": release.event_type})

    def evaluate_gate_view(self, now: datetime | None = None) -> dict[str, Any]:
        """给 event_gate_runner 的契约：macro_view + component + open_block。"""
        try:
            view = self.evaluate(now)
        except Exception as exc:  # noqa: BLE001 — 宏观轨故障不得阻断门禁
            return {
                "view": {},
                "component": {
                    "available": False,
                    "degraded": True,
                    "reason": f"macro_source_error: {type(exc).__name__}",
                },
                "open_block": {"mode": "none"},
            }

        signals: dict[str, TrackSignal] = {}
        if view.direction in ("long", "short") and view.open_block == "none":
            for bucket in self.buckets:
                signals[bucket] = TrackSignal(
                    available=True, direction=view.direction, strength=view.strength
                )
        open_block = {"mode": "none", "reason": "", "buckets": []}
        if view.open_block == "both":
            open_block = {
                "mode": "both",
                "reason": view.reason,
                "buckets": list(self.buckets),
                "confidence": round(view.confidence, 4),
            }
        return {
            "view": signals,
            "component": view.to_component(),
            "open_block": open_block,
        }
