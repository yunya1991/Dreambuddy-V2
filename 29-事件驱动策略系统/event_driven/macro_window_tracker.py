"""macro_window_tracker — 宏观事件窗口（事前预期管理 / 事中低置信 / 事后重定价）。

SPEC: docs/SPEC-29宏观事件链路打通与三阶段验证-v0.1.md §4.1 A2

与 23 域 ``EventWindowTracker``（FOMC 6 阶段预期周期）的区别：
本跟踪器面向**任意宏观数据发布**，以"距公布时刻的小时数"划分窗口；
FOMC 额外保留 14:00 决议 → 14:30 发布会的 ``press_conf`` 低置信段
（传统金融：发布会常逆转决议后的第一波方向，见 RESEARCH 附录 B11）。

阶段：none → pre_event → hard_veto →（press_conf）→ release → repricing → post_event
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

__all__ = ["MacroWindowTracker", "DEFAULT_WINDOWS", "DIRECTIONAL_PHASES"]

# event_type → (pre_event_hours, hard_veto_hours)（先验，待 CAR 回放标定，SPEC M6）
DEFAULT_WINDOWS: dict[str, tuple[float, float]] = {
    "cpi": (24.0, 4.0),
    "pce": (24.0, 4.0),
    "nfp": (24.0, 4.0),
    "ppi": (12.0, 2.0),
    "fomc": (72.0, 4.0),
}
DEFAULT_WINDOW = (12.0, 2.0)
PRESS_CONF_MINUTES = 30.0  # FOMC：14:00 → 14:30
RELEASE_MINUTES = 60.0  # 公布后 1h 内为 release（波动未定型）
REPRICING_HOURS = 72.0  # 与 macro_data 时间止损口径一致

# 允许产出方向目标的阶段（press_conf 一律低置信，不定向）
DIRECTIONAL_PHASES = frozenset({"pre_event", "hard_veto", "release", "repricing"})


def _ensure_utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


class MacroWindowTracker:
    def __init__(
        self,
        *,
        windows: dict[str, tuple[float, float]] | None = None,
        repricing_hours: float = REPRICING_HOURS,
    ) -> None:
        self.windows = dict(DEFAULT_WINDOWS if windows is None else windows)
        self.repricing_hours = float(repricing_hours)

    def window_for(self, event_type: Any) -> tuple[float, float]:
        return self.windows.get(str(event_type or "").lower(), DEFAULT_WINDOW)

    def hours_to_release(self, release_at: datetime | None, now: datetime) -> float | None:
        if release_at is None:
            return None
        return round((_ensure_utc(release_at) - _ensure_utc(now)).total_seconds() / 3600.0, 2)

    def phase(self, event_type: Any, release_at: datetime | None, now: datetime) -> str:
        if release_at is None:
            return "none"
        kind = str(event_type or "").lower()
        release = _ensure_utc(release_at)
        moment = _ensure_utc(now)
        pre_h, hard_h = self.window_for(kind)

        if moment < release:
            hours = (release - moment).total_seconds() / 3600.0
            if hours > pre_h:
                return "none"
            if hours > hard_h:
                return "pre_event"
            return "hard_veto"

        elapsed_min = (moment - release).total_seconds() / 60.0
        if kind == "fomc" and elapsed_min < PRESS_CONF_MINUTES:
            return "press_conf"
        if elapsed_min < RELEASE_MINUTES:
            return "release"
        if elapsed_min <= self.repricing_hours * 60.0:
            return "repricing"
        return "post_event"

    @staticmethod
    def is_directional_block_phase(phase: str) -> bool:
        return str(phase or "") in DIRECTIONAL_PHASES
