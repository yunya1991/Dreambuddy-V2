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

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from .direction_strength import TrackSignal
from .macro_arbitration import select_dominant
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
        pm_pre_event_provider: (
            Callable[[MacroRelease, str, datetime], Mapping[str, Any]] | None
        ) = None,
        regime: str = "policy_dominant",
        buckets: tuple[str, ...] = RISK_BUCKETS,
    ) -> None:
        self.calendar = calendar or MacroCalendarSource()
        self.tracker = tracker or MacroWindowTracker()
        self.context_provider = context_provider
        self.pm_pre_event_provider = pm_pre_event_provider
        self.regime = regime
        self.buckets = tuple(buckets)

    # ---------------------------------------------------------- 事件选择
    def _select(self, now: datetime) -> tuple[MacroRelease | None, str, list[MacroRelease]]:
        """窗口内候选 → 主导事件 + 降级事件（多事件叠加仲裁，禁止强度相加）。"""
        try:
            releases = self.calendar.releases(now)
        except Exception:  # noqa: BLE001 — 日程异常按无事件处理
            return None, "none", []
        candidates: list[tuple[MacroRelease, str]] = []
        for item in releases:
            phase = self.tracker.phase(item.event_type, item.release_at, now)
            if phase in ("none", "post_event"):
                continue
            candidates.append((item, phase))
        return select_dominant(candidates, now)

    def active_release(self, now: datetime) -> tuple[MacroRelease | None, str]:
        """主导事件（多事件叠加时其余降级，见 macro_arbitration）。"""
        release, phase, _ = self._select(now)
        return release, phase

    # ---------------------------------------------------------- 主入口
    def evaluate(self, now: datetime | None = None) -> MacroView:
        moment = now or _utcnow()
        release, phase, demoted = self._select(moment)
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
        # 无 consensus 的事前窗口：用 PM 隐含值兜底（provider 内部按 arm 决定是否 apply）
        pm_pre_event: dict[str, Any] = {}
        if (
            self.pm_pre_event_provider is not None
            and release.expected is None
            and phase in ("pre_event", "hard_veto")
        ):
            try:
                pm_pre_event = dict(self.pm_pre_event_provider(release, phase, moment) or {})
            except Exception:  # noqa: BLE001 — PM 故障不得阻断宏观轨
                pm_pre_event = {
                    "mode": "tighten",
                    "reason": "pm_pre_event_error",
                    "apply": False,
                    "degraded": True,
                }
            ctx["pm_pre_event"] = pm_pre_event
        view = evaluate_macro(ctx)
        trace = view.chain_trace
        if demoted:
            # 次事件降级留痕：主导事件独占方向输出，禁止强度相加
            trace = trace + (f"demoted={','.join(r.event_type for r in demoted)}",)
        return MacroView(
            **{
                **view.__dict__,
                "phase": phase,
                "event_type": release.event_type,
                "chain_trace": trace,
                "pm_pre_event": pm_pre_event,
                "release_at": release.release_at.isoformat(),
                "event_identity": f"{release.event_type}|{release.release_at.strftime('%Y-%m')}",
                "expires_at": (release.release_at + timedelta(hours=72)).isoformat(),
            }
        )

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
        if view.open_block in ("both", "long", "short"):
            # both=双向禁开；long/short=PM 事前兜底只拦单边（不产生方向 targets）
            open_block = {
                "mode": view.open_block,
                "reason": view.reason,
                "buckets": list(self.buckets),
                "confidence": round(view.confidence, 4),
            }
        payload = {
            "view": signals,
            "component": view.to_component(),
            "open_block": open_block,
        }
        if view.pm_pre_event:
            payload["pm_pre_event"] = dict(view.pm_pre_event)
        return payload
