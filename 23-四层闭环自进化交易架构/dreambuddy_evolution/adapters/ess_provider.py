"""
ESSDirectionProvider — 加载策略基因库，计算 ESS 排序，输出 top1 方向
SPEC §2.4

激活 RippleEngine 的关键：ess_top_direction 为空导致龙头检测和涟漪扩散全部失效

缓存：每 6h 刷新一次基因库，不每轮重载
Phase 0 降级：min_sample=0 (允许样本不足的组合参与排序)
"""

from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

_CACHE_TTL = 6 * 3600  # 6 小时


class ESSDirectionProvider:
    """策略基因 ESS 方向提供器"""

    def __init__(self, gene_data_root: str = "", min_sample: int = 0, gene_root: str = "") -> None:
        """
        Args:
            gene_data_root: gene_data 目录路径
            min_sample: 最小样本数阈值
                       Phase 0: min_sample=0 (降级，允许样本不足)
                       Phase 1+: min_sample=30 (蓝图硬约束)
            gene_root: gene_data_root 的别名（向后兼容测试调用）
        """
        self._root = gene_data_root or gene_root
        self._min_sample = min_sample
        self._cache_ts: float = 0.0
        self._cached_direction: str = ""
        self._cached_combo_id: str = ""
        self._cached_score: float = 0.0

    def get_top_direction(self) -> dict[str, Any]:
        """
        获取 ESS top1 方向。

        Returns:
            {ess_top_direction: str, ess_top1_id: str, ess_top1_score: float}
        """
        now = time.time()
        if now - self._cache_ts < _CACHE_TTL:
            return {
                "ess_top_direction": self._cached_direction,
                "ess_top1_id": self._cached_combo_id,
                "ess_top1_score": self._cached_score,
            }

        result = self._compute_top_direction()
        self._cached_direction = result["ess_top_direction"]
        self._cached_combo_id = result["ess_top1_id"]
        self._cached_score = result["ess_top1_score"]
        self._cache_ts = now
        return result

    def _compute_top_direction(self) -> dict[str, Any]:
        """从基因库计算 ESS top1 方向"""
        try:
            import sys as _sys

            # 确保 dreambuddy_evolution 在 path 中
            _evo_root = None
            for p in _sys.path:
                if "dreambuddy_evolution" in p or "23-四层闭环" in p:
                    _evo_root = p
                    break

            if _evo_root is None:
                from pathlib import Path

                _evo_root = str(Path(self._root).parent)
                if _evo_root not in _sys.path:
                    _sys.path.insert(0, _evo_root)

            from dreambuddy_evolution.core.strategy_gene import (  # type: ignore
                load_gene_library,
                top_combinations_by_ess,
            )

            library = load_gene_library(self._root)
            # load_gene_library 返回 dict: {root, conditions, actions, combinations, counts, bad_genes_log}
            actions = library.get("actions", []) if isinstance(library, dict) else []

            top_combos = top_combinations_by_ess(library, min_sample=self._min_sample)

            if not top_combos:
                logger.info("[FO] ESS: no combos above min_sample=%d", self._min_sample)
                return {"ess_top_direction": "", "ess_top1_id": "", "ess_top1_score": 0.0}

            # 按 ESS 降序找第一个含 long/short 动作的组合：
            # 离场动作 direction=both 会让 top1 拿不到方向，直接跳过而非整体降级
            skipped: list[str] = []
            for top in top_combos:
                combo_id = top.get("combo_id", "")
                ess_score = float(top.get("ess", 0.0))
                # 从 action_ids 查找 action gene → 读取 direction
                action_ids = top.get("action_ids", [])
                direction = ""
                # actions 是 list[dict]
                for aid in action_ids:
                    for a in actions:
                        if isinstance(a, dict) and a.get("gene_id") == aid:
                            d = a.get("direction", "")
                            if d in ("long", "short"):
                                direction = d
                            break
                    if direction:
                        break

                if direction:
                    if skipped:
                        logger.info("[ESS] skip non-directional combos: %s", skipped)
                    logger.info("[ESS] top1=%s ess=%.4f dir=%s", combo_id, ess_score, direction)
                    return {
                        "ess_top_direction": direction,
                        "ess_top1_id": combo_id,
                        "ess_top1_score": ess_score,
                    }
                skipped.append(combo_id)

            logger.info(
                "[FO] ESS: no directional combo among %d (skipped=%s)",
                len(top_combos),
                skipped[:5],
            )
            return {"ess_top_direction": "", "ess_top1_id": "", "ess_top1_score": 0.0}

        except Exception as e:
            logger.warning("[FO] ESSDirectionProvider compute crash: %s", e)
            return {"ess_top_direction": "", "ess_top1_id": "", "ess_top1_score": 0.0}

    def get_combo_ess(self, combo_id: str) -> dict[str, float]:
        """按 combo_id 读取双轨 ESS（exit 读取侧）。

        Returns:
            {"ess": entry 轨, "ess_exit": exit 轨}；combo 不存在/异常 → {}
        """
        if not combo_id:
            return {}
        try:
            import json
            from pathlib import Path

            from dreambuddy_evolution.core.strategy_gene import (
                calculate_ess,
                load_gene_library,
            )

            library = load_gene_library(self._root)
            combos = library.get("combinations", []) or []
            if not combos:
                # 兼容测试/轻量目录：library.json 直接是组合列表
                raw_path = Path(self._root) / "strategy_combinations" / "library.json"
                if raw_path.exists():
                    raw = json.loads(raw_path.read_text(encoding="utf-8"))
                    combos = raw if isinstance(raw, list) else raw.get("combinations", []) or []
            for combo in combos:
                if str(combo.get("combo_id", "")) != str(combo_id):
                    continue
                ess = float(calculate_ess(combo))
                ess_exit = float(combo.get("ess_exit", ess) or ess)
                return {"ess": round(ess, 6), "ess_exit": round(ess_exit, 6)}
        except Exception as e:  # noqa: BLE001 — 读侧 FAIL-OPEN
            logger.debug("[FO] get_combo_ess crash: %s", e)
        return {}

    def invalidate_cache(self) -> None:
        """手动失效缓存（测试用）"""
        self._cache_ts = 0.0

    def update_ess(
        self,
        ess_delta: float = 0.0,
        symbol: str = "",
        combo_id: str = "",
        ess_type: str = "entry",
        trade_id: str = "",
    ) -> bool:
        """
        P0 闭环修复：将平仓反思得到的 ess_delta 写回基因库。

        策略: 只更新指定的 combo_id，clamp 到 [0,1]，n_samples+1，记录时间戳。
        归因硬约束: combo_id 为空或不存在 → 直接返回 False，禁止回退 top 组合
              （回退会把 A 组合的平仓结果写到 B 组合，污染闭环归因）。
        ess_type: "entry"（默认，入场轨）或 "exit"（离场轨），双轨隔离。
        trade_id: 非空时按 trade_id 幂等，重复结算不重复累加。
        FAIL-OPEN: 任何异常返回 False，不阻断交易。
        """
        import json
        import time
        from pathlib import Path

        lock_fd = None
        try:
            combo_key = str(combo_id or "").strip()
            if not combo_key:
                logger.info("[ESS] skip update: empty combo_id (no top fallback)")
                return False
            lib_path = Path(self._root) / "strategy_combinations" / "library.json"
            if not lib_path.exists():
                return False

            # Entry and exit are separate processes. Lock before re-reading so
            # concurrent read-modify-write cycles cannot drop trade samples.
            import fcntl
            import os

            lock_path = lib_path.with_suffix(lib_path.suffix + ".lock")
            lock_fd = open(lock_path, "a+", encoding="utf-8")
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)

            data = json.loads(lib_path.read_text(encoding="utf-8"))
            if not data:
                return False
            # 严格按 combo_id 定位；找不到即失败，不回退 top
            target_idx = None
            for i, c in enumerate(data):
                if c.get("combo_id") == combo_key:
                    target_idx = i
                    break
            if target_idx is None:
                logger.info("[ESS] skip update: combo_id=%s not found", combo_key)
                return False
            combo = data[target_idx]
            tid = str(trade_id or "").strip()
            if tid:
                history_before = combo.get("trade_history") or []
                if any(isinstance(h, dict) and h.get("trade_id") == tid for h in history_before):
                    return True
            ess_key = "ess" if ess_type == "entry" else "ess_exit"
            old_ess = float(combo.get(ess_key, 0.5))
            new_ess = max(0.0, min(1.0, old_ess + ess_delta))
            combo[ess_key] = round(new_ess, 6)
            samples_key = "n_samples" if ess_type == "entry" else "n_samples_exit"
            combo[samples_key] = int(combo.get(samples_key, 0)) + 1
            combo["last_updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            if symbol or tid:
                entry = {
                    "symbol": symbol,
                    "ess_delta": round(ess_delta, 6),
                    "ess_type": ess_type,
                    "ts": combo["last_updated"],
                }
                if tid:
                    entry["trade_id"] = tid
                combo.setdefault("trade_history", []).append(entry)
            tmp_path = lib_path.with_name(f".{lib_path.name}.{os.getpid()}.tmp")
            tmp_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp_path, lib_path)
            self.invalidate_cache()  # 下次读取重新计算
            return True
        except Exception as e:
            logger.warning("[FO] update_ess crash: %s", e)
            return False
        finally:
            if lock_fd is not None:
                try:
                    import fcntl

                    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
                finally:
                    lock_fd.close()
