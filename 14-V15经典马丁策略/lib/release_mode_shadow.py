"""交易器 shadow 只读读取周度 release-mode allocation。

该模块不改变任何风险决策或下单参数；它只把周度评估器/研究选择器产出的 allocation
转成可审计的 shadow 记录。文件缺失、JSON 损坏或币种未覆盖时一律 fail-open（返回
None），不能阻断交易主链路。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

from release_mode_selector import WeeklyAllocationProvider

DEFAULT_ALLOCATION_FILENAME = "release_mode_allocation.json"


class ReleaseModeShadowResolver:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._provider: Optional[WeeklyAllocationProvider] = None
        self._mtime_ns: Optional[int] = None
        self._loaded = False

    def _ensure_loaded(self) -> Optional[WeeklyAllocationProvider]:
        try:
            stat = self.path.stat()
        except OSError:
            self._provider = None
            self._mtime_ns = None
            self._loaded = False
            return None

        if self._loaded and self._mtime_ns == stat.st_mtime_ns and self._provider is not None:
            return self._provider

        try:
            self._provider = WeeklyAllocationProvider.from_json_file(self.path)
            self._mtime_ns = stat.st_mtime_ns
            self._loaded = True
        except (OSError, ValueError, TypeError):
            # 写入方可能正在原子替换/文件暂时不完整；保留上一版 provider（若有）。
            if not self._loaded:
                self._provider = None
            return self._provider
        return self._provider

    def resolve(
        self,
        coin: str,
        decision_ms: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        provider = self._ensure_loaded()
        if provider is None:
            return None
        timestamp_ms = int(decision_ms if decision_ms is not None else time.time() * 1000)
        selection = provider.selection_for(coin, timestamp_ms)
        if not selection:
            return None

        return {
            "mode": selection.get("mode"),
            "source": "weekly_allocation_shadow",
            "selected_by": selection.get("selected_by"),
            "reason": selection.get("reason"),
            "week_key": selection.get("week_key"),
            "as_of_ms": selection.get("as_of_ms"),
            "valid_from_ms": selection.get("valid_from_ms"),
            "window_start_ms": selection.get("window_start_ms"),
            "window_end_ms": selection.get("window_end_ms"),
            "score_edge": selection.get("score_edge"),
            "closed_trades": selection.get("closed_trades"),
            "eligible_modes": selection.get("eligible_modes") or [],
            "pending_mode": selection.get("pending_mode"),
            "confirmation_count": selection.get("confirmation_count"),
            "scores": selection.get("scores") or {},
            "allocation_file": str(self.path),
        }
