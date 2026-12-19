"""23 域开仓闸门的 22 账本数据源（替代 11 的 PositionTracker / last_close_info）。

用法（未来 23 独立开仓 runner）::

    guards = LedgerGuards(gateway)
    loop = EvolutionEntryLoop(gateway=gateway,
                              has_position_fn=guards.has_position,
                              cooldown_fn=guards.cooldown,
                              subpool_fn=guards.subpool, ...)

只读 22 账本，不 import 11 任何模块。
"""

from __future__ import annotations

import os
from typing import Any, Iterable

DEFAULT_TAGS: tuple[str, ...] = (
    "23-evolution",
    "evolution",
    "bcrm",
    "strategy",
    "event_arbitrage",
)

# 平仓冷静期：与 50 域同口径 8 小时，可用 23_COOLDOWN_SEC 覆盖
DEFAULT_COOLDOWN_SEC: float = float(os.getenv("23_COOLDOWN_SEC", str(8 * 3600)))


def _owned(pos: dict[str, Any], tags: Iterable[str]) -> bool:
    source = str(pos.get("source") or "")
    return any(t and t in source for t in tags)


class LedgerGuards:
    """把 22 账本投影成 EvolutionEntryLoop 需要的闸门回调。"""

    def __init__(
        self,
        gateway: Any,
        tags: Iterable[str] = DEFAULT_TAGS,
        cooldown_sec: float = DEFAULT_COOLDOWN_SEC,
    ):
        self._gateway = gateway
        self._tags = tuple(tags)
        self._cooldown_sec = float(cooldown_sec)

    def _all_open_positions(self) -> list[dict[str, Any]]:
        # P0-2：优先读 effective 口径（stale 不占容量）；旧网关/测试桩回退 list_positions
        fn = getattr(self._gateway, "list_effective_positions", None)
        if not callable(fn):
            fn = getattr(self._gateway, "list_positions", None)
        rows = fn() if callable(fn) else []
        return [r for r in rows or [] if float(r.get("qty") or 0) > 0]

    def _open_positions(self) -> list[dict[str, Any]]:
        return [r for r in self._all_open_positions() if _owned(r, self._tags)]

    def has_position(self, inst_id: str) -> bool:
        """防重复建仓判断账户全部持仓，不按 source 过滤。

        同一 inst_id 只要账本里还有仓位（无论 23/11/50 域或 22 对账写入），
        再加仓就是重复建仓；subpool 仍只统计 23 自有仓。
        """
        return any(str(p.get("inst_id")) == str(inst_id) for p in self._all_open_positions())

    def cooldown(self, inst_id: str, direction: str = "") -> tuple[bool, str]:
        fn = getattr(self._gateway, "is_in_cooldown", None)
        if callable(fn) and fn(str(inst_id), self._cooldown_sec):
            row = self._gateway.get_cooldown(str(inst_id)) or {}
            return True, str(row.get("exit_reason") or "in_cooldown")
        # 连亏禁开：同一标的连续亏损平仓后长期禁开（闸门同源 22 账本 fills），
        # 避免「冷静期到期→重开→再止损」在 23 域继续发生。
        ban = getattr(self._gateway, "loss_streak_ban_remaining", None)
        if callable(ban):
            try:
                if float(ban(str(inst_id))) > 0:
                    return True, "loss_streak_ban"
            except (TypeError, ValueError):
                pass
        return False, ""

    def subpool(self) -> dict[str, int]:
        rows = self._open_positions()
        fn = getattr(self._gateway, "probe_position_count", None)
        try:
            probe_count = int(fn("23")) if callable(fn) else 0
        except Exception:  # noqa: BLE001 — 配额统计失败不阻断开仓
            probe_count = 0
        return {
            "count": len(rows),
            "long": sum(1 for r in rows if str(r.get("pos_side")) == "long"),
            "short": sum(1 for r in rows if str(r.get("pos_side")) == "short"),
            "probe_count": probe_count,
        }
