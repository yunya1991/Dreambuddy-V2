"""
RippleEngine (§0.7 调研-观察-总结 涟漪扩散引擎)
蓝图: 四层闭环进化架构-最小阻力路径总览.md §0.7

龙头检测 + R1/R2/R3 三层涟漪扩散 → RI ∈ [0,1]
哲学根: 扔石头入水 → 龙头起 → 关联起 → 板块起 → 若可持续则成为真正趋势
"""

import logging
import math
import os
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


def _env_positive_float(name: str, default: float) -> float:
    """env 数值读数；非数字或非正数回默认（阶段 0 默认等于现值）。"""
    raw = str(os.getenv(name, "")).strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


# 放量门槛动态校准：threshold = clamp(BASE + K×σ_d, MIN, MAX)
_RIPPLE_CALIB_BASE = _env_positive_float("EVOLUTION_RIPPLE_CAL_BASE", 1.20)
_RIPPLE_CALIB_K = _env_positive_float("EVOLUTION_RIPPLE_CAL_SIGMA_K", 25.0)
_RIPPLE_CALIB_MIN = _env_positive_float("EVOLUTION_RIPPLE_CAL_CLAMP_MIN", 1.30)
_RIPPLE_CALIB_MAX = _env_positive_float("EVOLUTION_RIPPLE_CAL_CLAMP_MAX", 2.50)


class RippleEngine:
    """涟漪扩散引擎 — 外察式先验扫描，每K线触发"""

    def __init__(self, vol_ratio_threshold: float = 2.0, liq_change_threshold: float = 0.30):
        """
        龙头检测门槛（可配置）:
        - vol_ratio_threshold: vol_5/vol_20 放量倍数，默认 2.0（严格龙头）
          训练期可降至 1.3 以积累样本
        - liq_change_threshold: 清算指数变化率，默认 0.30
        """
        self._vol_ratio_threshold = float(
            os.getenv("EVOLUTION_RIPPLE_VOL_RATIO", vol_ratio_threshold)
        )
        self._liq_change_threshold = float(
            os.getenv("EVOLUTION_RIPPLE_LIQ_CHANGE", liq_change_threshold)
        )
        # D 方案（2026-12-07）：双门禁 OR 替代旧 liq_index_change≥0.30 单门。
        #   A 路 liq_accel 阈值（单位：分数/小时，0.02 = 每小时 +2%），默认 0.02；
        #   C 路 vol_proxy 在 base 门槛上再乘 _vol_proxy_mult（默认 1.2，更严），
        #   用于 liq 数据不可靠（≈0）时的放量代理。均可 env 覆盖。
        # 注：_liq_change_threshold 保留仅为向后兼容的可观测属性，不再参与源判定。
        self._liq_accel_threshold = float(os.getenv("EVOLUTION_RIPPLE_LIQ_ACCEL", "0.02"))
        self._vol_proxy_mult = float(os.getenv("EVOLUTION_RIPPLE_VOL_PROXY_MULT", "1.2"))
        # 2026-11-26 用户决策：ripple 龙头扩展到 Quantum 档（代币化股票等）。
        # 默认纳入；EVOLUTION_RIPPLE_INCLUDE_QUANTUM=0 可恢复 §0.7.5 旧排除口径。
        self._include_quantum = os.getenv(
            "EVOLUTION_RIPPLE_INCLUDE_QUANTUM", "1"
        ).strip().lower() not in ("0", "false", "off", "no")
        # 2026-11-26 用户决策：Quantum 档放量门槛降至 1.5×（代币化股票波动结构不同，
        # 2.0× 几乎不触发）。EVOLUTION_RIPPLE_QUANTUM_VOL_RATIO 可覆盖。
        self._quantum_vol_ratio = float(os.getenv("EVOLUTION_RIPPLE_QUANTUM_VOL_RATIO", 1.5))
        # C 方案（P1-B，2026-12-07）：dir_match 从硬前置 AND 软化为加权条件。
        #   strict（默认）: dir_mismatch → 阻断（blocked_reason="dir_mismatch"），行为不变。
        #   soft         : dir_mismatch → 不阻断，继续 A/C 路；但 C 路 vol_proxy 门槛
        #                  由 _vol_proxy_mult(1.2) 收紧为 _dir_mismatch_vol_mult(默认 1.25)，
        #                  并打 dir_mismatch_penalty=True 供下游 ri 打折。
        # 先 strict 上线收集 dir_match/blocked_reason 分布，确认后切 soft。
        self._dir_match_mode = (
            os.getenv("EVOLUTION_RIPPLE_DIR_MATCH_MODE", "strict").strip().lower()
        )
        if self._dir_match_mode not in ("strict", "soft"):
            self._dir_match_mode = "strict"  # 未知值 FAIL-CLOSED 回退 strict
        self._dir_mismatch_vol_mult = float(
            os.getenv("EVOLUTION_RIPPLE_DIR_MISMATCH_VOL_MULT", "1.25")
        )

    def calibrate_vol_threshold(self, close: Any, lookback_days: int = 20) -> float:
        """按 20 日已实现波动率动态校准放量门槛。

        1H 对数收益 std × sqrt(24) → 日波动率；
        threshold = clamp(BASE + K×σ_d, MIN, MAX)，默认 clamp(1.20 + 25σ_d, 1.30, 2.50)。
        低波动品种降低门槛（放量 2 倍本就更罕见），高波动品种提高门槛，避免误触发。
        数据不足 48 根 → 返回实例/环境默认值。
        """
        try:
            arr = np.asarray(close if close is not None else [], dtype=float)
            if arr.size < 48:
                return self._vol_ratio_threshold
            lr = np.diff(np.log(np.clip(arr, 1e-12, None)))
            window = lr[-min(lr.size, 24 * lookback_days) :]
            sigma_1h = float(np.std(window))
            sigma_day = sigma_1h * math.sqrt(24.0)
            # MIN > MAX 视为配置损坏，FAIL-CLOSED 回仓库默认区间
            if _RIPPLE_CALIB_MIN <= _RIPPLE_CALIB_MAX:
                lo, hi = _RIPPLE_CALIB_MIN, _RIPPLE_CALIB_MAX
            else:
                lo, hi = 1.30, 2.50
            raw = _RIPPLE_CALIB_BASE + _RIPPLE_CALIB_K * sigma_day
            return float(max(lo, min(hi, raw)))
        except Exception as e:
            logger.debug("[FO] calibrate_vol_threshold fail: %s", e)
            return self._vol_ratio_threshold

    def detect_ripple_source_tagged(
        self, source: dict[str, Any], vol_ratio_threshold: float | None = None
    ) -> dict[str, Any]:
        """§0.7.2 Phase 0: 龙头检测（D 方案双门禁 OR + 路径归因标签）。

        前置条件（dir_match 行为由 EVOLUTION_RIPPLE_DIR_MATCH_MODE 控制，C 方案 2026-12-07）:
          - strict（默认）: dir_mismatch → 阻断，blocked_reason="dir_mismatch"
          - soft         : dir_mismatch → 不阻断，继续 A/C 路；但 C 路 vol_proxy 门槛
                           收紧为 base×_dir_mismatch_vol_mult(默认 1.25)，并打
                           dir_mismatch_penalty=True 供下游 ri 打折
          - scale_included: Quantum 档默认纳入（EVOLUTION_RIPPLE_INCLUDE_QUANTUM=0 排除）

        源判定（OR，任一通过即 is_source=True）:
          - A 路 liq_accel:  liq_accel ≥ _liq_accel_threshold(默认 0.02) 且 vol_ratio ≥ base 门槛
          - C 路 vol_proxy:  vol_ratio ≥ base 门槛 × vol_proxy_mult
                             —— liq 数据不可靠（≈0）时的放量代理；
                               soft+dir_mismatch 时 mult 由 1.2 收紧为 1.25

        归因标签 ripple_source_path: "liq_accel" | "vol_proxy" | "both" | "none"
        诊断字段: liq_floor_hit / vol_proxy_hit / dir_match / dir_mismatch_penalty /
                  blocked_reason / liq_accel / vol_ratio / vol_threshold（供 N9 归因）

        vol_ratio_threshold: 调用方按 20 日波动率动态校准后的门槛；None 用实例默认值
        """
        base: dict[str, Any] = {
            "is_source": False,
            "ripple_source_path": "none",
            "liq_floor_hit": False,
            "vol_proxy_hit": False,
            "dir_match": False,
            "dir_mismatch_penalty": False,
            "blocked_reason": None,
            "liq_accel": 0.0,
            "vol_ratio": 0.0,
            "vol_threshold": 0.0,
        }
        try:
            threshold = (
                self._vol_ratio_threshold
                if vol_ratio_threshold is None
                else float(vol_ratio_threshold)
            )
            r_vec = source.get("r_vector") or source.get("leader_r_vector") or {}
            r_up = float(r_vec.get("R_up", 0.5))
            r_down = float(r_vec.get("R_down", 0.5))
            ess_dir = str(source.get("ess_top_direction", "")).lower()
            vol_5 = float(source.get("vol_5", 0) or 0)
            vol_20 = float(source.get("vol_20", 1e-9) or 1e-9)
            liq_accel = float(source.get("liq_accel", 0.0) or 0.0)
            scale = str(source.get("scale_class", ""))

            # Quantum 档使用更低放量门槛（只降不升，尊重调用方更严/更松的校准）
            if scale == "Quantum":
                threshold = min(threshold, self._quantum_vol_ratio)

            # 0. 方向: R_up < R_down = 上涨有利 → ess_dir=long 一致
            is_up = r_up < r_down
            dir_match = (is_up and ess_dir == "long") or (not is_up and ess_dir == "short")
            base["dir_match"] = dir_match
            base["liq_accel"] = liq_accel
            base["vol_threshold"] = threshold
            vol_ratio = vol_5 / max(vol_20, 1e-9)
            base["vol_ratio"] = vol_ratio
            if not dir_match:
                if self._dir_match_mode == "soft":
                    # soft 模式：dir_mismatch 不阻断，继续 A/C 路；打 penalty 供下游 ri 打折。
                    # C 路 vol_proxy 门槛收紧见下方 vol_proxy_mult。
                    base["dir_mismatch_penalty"] = True
                else:
                    base["blocked_reason"] = "dir_mismatch"
                    return base

            # Scale: Quantum 默认纳入（2026-11-26）；EVOLUTION_RIPPLE_INCLUDE_QUANTUM=0 时排除
            if scale == "Quantum" and not self._include_quantum:
                base["blocked_reason"] = "scale_excluded"
                return base

            # soft + dir_mismatch 时 C 路放量代理门槛收紧（默认 _dir_mismatch_vol_mult=1.25，
            # 替换常规 _vol_proxy_mult=1.2）；其余情况用常规系数。
            vol_proxy_mult = (
                self._dir_mismatch_vol_mult
                if (self._dir_match_mode == "soft" and not dir_match)
                else self._vol_proxy_mult
            )

            # A 路 / C 路（OR）
            base_vol_ok = vol_ratio >= threshold
            liq_ok = liq_accel >= self._liq_accel_threshold
            vol_proxy_ok = vol_ratio >= threshold * vol_proxy_mult
            a_path = base_vol_ok and liq_ok
            c_path = vol_proxy_ok

            base["liq_floor_hit"] = bool(a_path)
            base["vol_proxy_hit"] = bool(c_path)
            if a_path and c_path:
                base["ripple_source_path"] = "both"
            elif a_path:
                base["ripple_source_path"] = "liq_accel"
            elif c_path:
                base["ripple_source_path"] = "vol_proxy"
            else:
                base["ripple_source_path"] = "none"
            base["is_source"] = bool(a_path or c_path)
            return base
        except Exception as e:
            logger.warning("[FO] ripple source detection fail: %s", e)
            return base

    def detect_ripple_source(
        self, source: dict[str, Any], vol_ratio_threshold: float | None = None
    ) -> bool:
        """兼容旧 API：返回 detect_ripple_source_tagged(...)['is_source']。"""
        return bool(
            self.detect_ripple_source_tagged(source, vol_ratio_threshold=vol_ratio_threshold).get(
                "is_source"
            )
        )

    def compute_ri(self, ripples: dict[str, Any]) -> float:
        """
        §0.7.2: RI = 0.4·score₁ + 0.35·score₂ + 0.25·score₃
        score_i = (hits/candidates) · exp(−Δt / τ)
        FAIL-OPEN: 空 ripples → RI=0.50 中性降级
        """
        try:
            if not ripples:
                return 0.50  # FO 降级

            weights = {"R1": 0.4, "R2": 0.35, "R3": 0.25}
            ri = 0.0
            for key, w in weights.items():
                r = ripples.get(key)
                if not r:
                    continue
                hits = float(r.get("hits", 0))
                cands = float(r.get("candidates", 1))
                if cands <= 0:
                    continue
                dt = float(r.get("delta_t_hours", 0))
                tau = float(r.get("tau", 1.0))
                score = (hits / cands) * math.exp(-dt / tau)
                ri += w * score

            return max(0.0, min(1.0, ri))
        except Exception as e:
            logger.warning("[FO] RI compute fail: %s", e)
            return 0.50

    def get_ri_action(self, ri: float) -> dict[str, Any]:
        """§0.7.3 RI 阈值动作表"""
        if ri < 0.30:
            return {"cbr_boost": 0.0, "ess_temp_mult": 1.0, "trigger_a2": False}
        elif ri < 0.55:
            return {"cbr_boost": 0.10, "ess_temp_mult": 1.0, "trigger_a2": False}
        elif ri < 0.75:
            return {"cbr_boost": 0.20, "ess_temp_mult": 1.05, "trigger_a2": False}
        else:
            return {"cbr_boost": 0.25, "ess_temp_mult": 1.10, "trigger_a2": True}
