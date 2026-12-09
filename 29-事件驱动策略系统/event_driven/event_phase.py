"""事件阶段判定：以 release_at 为锚点划分 pre / announce / post / unknown。

- pre：可拦截反向开仓（公布前）
- announce：只观察不拦截（公布瞬间波动最大）
- post：可拦截反向开仓（公布后，周期/基线主导）
- unknown：时间缺失或超出 pre 窗口，显式放行
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

PHASES = ("pre", "announce", "post", "unknown")
DEFAULT_PRE_WINDOW_HOURS = 72
DEFAULT_ANNOUNCE_MINUTES = 30


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip():
        try:
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def phase_of(
    release_at: Any,
    now: datetime,
    *,
    pre_window_hours: float = DEFAULT_PRE_WINDOW_HOURS,
    announce_minutes: float = DEFAULT_ANNOUNCE_MINUTES,
) -> str:
    release = _as_utc(release_at)
    moment = _as_utc(now)
    if release is None or moment is None:
        return "unknown"

    delta = (release - moment).total_seconds()
    announce = float(announce_minutes) * 60.0
    pre_window = float(pre_window_hours) * 3600.0

    if abs(delta) <= announce:
        return "announce"
    if delta > 0:
        return "pre" if delta <= pre_window else "unknown"
    return "post"


__all__ = ["DEFAULT_ANNOUNCE_MINUTES", "DEFAULT_PRE_WINDOW_HOURS", "PHASES", "phase_of"]
