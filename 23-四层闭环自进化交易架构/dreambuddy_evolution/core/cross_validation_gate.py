"""CrossValidationGate — §5.1 五步交叉验证算法（过去 + 现在 → 未来）.

设计依据：融合方案 §5.1 + §10.4 + §10.11.7
核心流程：
  Step 1-2: 外部输入 G_dim（过去）+ A_dim（现在）
  Step 3:   交叉比对 → 一致(boost 1.15) / 分歧(penalty 0.9 + divergence_count++)
  Step 4:   质变判定 → divergence_count >= persistence AND break_score >= threshold
  Step 5:   head_multipliers 动态调整（仅分歧期间，质变前）

整合 §10.11 五大优化（通过开关控制，默认仅 Q4 降级 + Q5 加权启用）：
  Q1: persistence_threshold Bayesian 校准（默认关闭，使用先验值）
  Q2: head_multipliers floor/ceiling/mean reversion（mean reversion 默认关闭）
  Q3: Granger 重估冷却期（默认启用）
  Q4: 双 None 三级降级模式（默认启用）
  Q5: structural_break 类型加权共识（默认启用）
"""

from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

from dreambuddy_evolution.core.dimension_mapping import (
    C_DIM_TO_3,
    DEFAULT_C_DIMENSIONS,
)
from dreambuddy_evolution.core.sprt_monitor import SPRTMonitor

logger = logging.getLogger(__name__)


def _get_factor_dimensions() -> list[str]:
    """优先读取因子元数据；torch 不可用时回退静态顺序（FAIL-OPEN）."""
    try:
        from dreambuddy_evolution.core.exogenous_data_bridge import get_factor_dimensions

        return get_factor_dimensions()
    except Exception:  # noqa: BLE001
        return list(DEFAULT_C_DIMENSIONS)


# Q5 结构断裂类型权重（融合方案 §10.11.5）
STRUCTURAL_BREAK_WEIGHTS: dict[str, float] = {
    "market_form_shift": 1.0,  # Hurst 指数，最具结构性
    "correlation_break": 0.6,  # Welch's t-test，中等
    "volatility_regime_shift": 0.4,  # Markov-Regression/HMM，较低（易受事件冲击）
}


@dataclass
class _SymbolRuntime:
    """单个标的的交叉验证顺序状态."""

    sprt: SPRTMonitor
    sample_count_since_last_reestimate: int
    baseline_dim: Optional[str] = None
    head_multipliers: dict[int, float] = field(default_factory=dict)
    divergence_count: int = 0
    last_reestimate_time: float = 0.0
    pending_reestimate: Optional[str] = None


class CrossValidationGate:
    """交叉验证门 — 实现 §5.1 五步算法."""

    def __init__(
        self,
        persistence_threshold: int = 5,
        confidence_boost: float = 1.15,
        confidence_penalty: float = 0.9,
        head_boost_rate: float = 0.3,
        head_decay_rate: float = 0.2,
        head_floor: float = 0.1,
        head_ceiling: float = 2.0,
        head_reversion_rate: float = 0.15,
        time_cooldown_hours: float = 24.0,
        sample_cooldown_multiplier: float = 2.0,
        structural_break_threshold: float = 0.4,
        enable_degraded_mode: bool = True,
        enable_head_multipliers_mean_reversion: bool = False,
        enable_structural_break_weighting: bool = True,
        dimensions: Optional[list[str]] = None,
        state_path: str | None = None,
        sprt_p0: float = 0.65,
        sprt_p1: float = 0.50,
    ) -> None:
        if dimensions is None:
            # enable_attention_aggregator 开关控制：关闭时降级为固定3维度映射
            try:
                from dreambuddy_evolution.agi_config import get_switch as _gs_aa

                if _gs_aa("enable_attention_aggregator", True):
                    dimensions = _get_factor_dimensions()
                else:
                    dimensions = ["C1", "C2", "C4"]  # 降级：固定3维度
            except Exception:
                dimensions = _get_factor_dimensions()  # FAIL-OPEN
        self._dimensions = dimensions

        # 五步算法参数
        self._persistence_threshold = persistence_threshold
        self._confidence_boost = confidence_boost
        self._confidence_penalty = confidence_penalty
        self._head_boost_rate = head_boost_rate
        self._head_decay_rate = head_decay_rate

        # Q2 head 收敛性保护
        self._head_floor = head_floor
        self._head_ceiling = head_ceiling
        self._head_reversion_rate = head_reversion_rate
        self._enable_head_multipliers_mean_reversion = enable_head_multipliers_mean_reversion
        self._enable_structural_break_weighting = enable_structural_break_weighting

        # Q3 冷却期
        self._time_cooldown_hours = time_cooldown_hours
        self._sample_cooldown_multiplier = sample_cooldown_multiplier
        self._persistence_threshold = persistence_threshold

        # Q5 共识阈值
        self._structural_break_threshold = structural_break_threshold

        # Q4 降级模式
        self._enable_degraded_mode = enable_degraded_mode
        self._sprt_p0 = sprt_p0
        self._sprt_p1 = sprt_p1

        # 所有顺序状态均按 symbol 隔离；_default 仅兼容未传 symbol 的旧调用。
        self._active_symbol = "_default"
        self._symbol_states: dict[str, _SymbolRuntime] = {"_default": self._new_runtime()}
        self._state_path = Path(state_path) if state_path else None
        self._load_state()

    @property
    def _current_state(self) -> _SymbolRuntime:
        return self._symbol_states[self._active_symbol]

    @property
    def _baseline_dim(self) -> Optional[str]:
        return self._current_state.baseline_dim

    @_baseline_dim.setter
    def _baseline_dim(self, value: Optional[str]) -> None:
        self._current_state.baseline_dim = value

    @property
    def _head_multipliers(self) -> dict[int, float]:
        return self._current_state.head_multipliers

    @_head_multipliers.setter
    def _head_multipliers(self, value: dict[int, float]) -> None:
        self._current_state.head_multipliers = value

    @property
    def _divergence_count(self) -> int:
        return self._current_state.divergence_count

    @_divergence_count.setter
    def _divergence_count(self, value: int) -> None:
        self._current_state.divergence_count = value

    @property
    def _sprt(self) -> SPRTMonitor:
        return self._current_state.sprt

    @property
    def _last_reestimate_time(self) -> float:
        return self._current_state.last_reestimate_time

    @_last_reestimate_time.setter
    def _last_reestimate_time(self, value: float) -> None:
        self._current_state.last_reestimate_time = value

    @property
    def _sample_count_since_last_reestimate(self) -> int:
        return self._current_state.sample_count_since_last_reestimate

    @_sample_count_since_last_reestimate.setter
    def _sample_count_since_last_reestimate(self, value: int) -> None:
        self._current_state.sample_count_since_last_reestimate = value

    @property
    def _pending_reestimate(self) -> Optional[str]:
        return self._current_state.pending_reestimate

    @_pending_reestimate.setter
    def _pending_reestimate(self, value: Optional[str]) -> None:
        self._current_state.pending_reestimate = value

    def _new_runtime(self) -> _SymbolRuntime:
        return _SymbolRuntime(
            sprt=SPRTMonitor(p0=self._sprt_p0, p1=self._sprt_p1, alpha=0.05, beta=0.10),
            # 启动时假设已有足够历史样本；重估后重新积累。
            sample_count_since_last_reestimate=int(
                self._sample_cooldown_multiplier * self._persistence_threshold
            ),
        )

    def _activate_symbol(self, symbol: Optional[str]) -> None:
        key = symbol if isinstance(symbol, str) and symbol else "_default"
        self._active_symbol = key
        if key not in self._symbol_states:
            self._symbol_states[key] = self._new_runtime()

    # ── 状态持久化（FAIL-OPEN） ──────────────────────────────────

    def _runtime_from_dict(self, data: dict) -> _SymbolRuntime:
        runtime = self._new_runtime()
        baseline = data.get("baseline_dim")
        if isinstance(baseline, str) and baseline:
            runtime.baseline_dim = baseline
        heads = data.get("head_multipliers") or {}
        if isinstance(heads, dict):
            for key, raw_value in heads.items():
                try:
                    head = int(key)
                    value = float(raw_value)
                except (TypeError, ValueError):
                    continue
                if (
                    isinstance(key, bool)
                    or isinstance(raw_value, bool)
                    or not 0 <= head < len(self._dimensions)
                    or not math.isfinite(value)
                ):
                    continue
                runtime.head_multipliers[head] = max(
                    self._head_floor, min(self._head_ceiling, value)
                )
        runtime.divergence_count = max(0, int(data.get("divergence_count", 0) or 0))
        runtime.last_reestimate_time = float(data.get("last_reestimate_time", 0.0) or 0.0)
        runtime.sample_count_since_last_reestimate = int(
            data.get(
                "sample_count_since_last_reestimate",
                runtime.sample_count_since_last_reestimate,
            )
        )
        pending = data.get("pending_reestimate")
        if isinstance(pending, str) and pending:
            runtime.pending_reestimate = pending
        sprt = data.get("sprt") or {}
        runtime.sprt.n = int(sprt.get("n", 0) or 0)
        runtime.sprt.k = int(sprt.get("k", 0) or 0)
        runtime.sprt._log_lambda = float(sprt.get("log_lambda", 0.0) or 0.0)
        return runtime

    @staticmethod
    def _runtime_to_dict(runtime: _SymbolRuntime) -> dict:
        return {
            "baseline_dim": runtime.baseline_dim,
            "head_multipliers": {str(k): round(v, 6) for k, v in runtime.head_multipliers.items()},
            "divergence_count": runtime.divergence_count,
            "last_reestimate_time": runtime.last_reestimate_time,
            "sample_count_since_last_reestimate": runtime.sample_count_since_last_reestimate,
            "pending_reestimate": runtime.pending_reestimate,
            "sprt": {
                "n": runtime.sprt.n,
                "k": runtime.sprt.k,
                "log_lambda": runtime.sprt._log_lambda,
            },
        }

    def _load_state(self) -> None:
        """加载按 symbol 分组的状态；旧顶层状态只归入 _default."""
        if self._state_path is None or not self._state_path.exists():
            return
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            self._symbol_states["_default"] = self._runtime_from_dict(data)
            symbols = data.get("symbols") or {}
            if isinstance(symbols, dict):
                for symbol, raw in symbols.items():
                    if isinstance(symbol, str) and symbol and isinstance(raw, dict):
                        self._symbol_states[symbol] = self._runtime_from_dict(raw)
        except Exception:
            pass  # FAIL-OPEN: 状态损坏不阻断

    def _persist_state(self, persist: bool = True) -> None:
        """持久化各 symbol 状态（FAIL-OPEN）；只读回放完全跳过写入."""
        if not persist or self._state_path is None:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            default = self._symbol_states.get("_default") or self._new_runtime()
            data = self._runtime_to_dict(default)
            data["schema_version"] = 2
            data["symbols"] = {
                symbol: self._runtime_to_dict(runtime)
                for symbol, runtime in self._symbol_states.items()
                if symbol != "_default"
            }
            data["updated_at"] = time.time()
            self._state_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass  # FAIL-OPEN

    # ── 维度 → head 索引映射 ──────────────────────────────────────

    def dim_to_heads(self, dim: str) -> list[int]:
        """返回维度对应的 head 索引列表.

        P0: 支持 8 子维度（C1..C8/news）直出 —— 若 dim 本身是维度名则精确命中；
        否则按 3 维兼容视图（technical/fundamental/macro）映射。
        """
        if dim in self._dimensions:
            return [i for i, c in enumerate(self._dimensions) if c == dim]
        return [i for i, c in enumerate(self._dimensions) if C_DIM_TO_3.get(c) == dim]

    def head_adjustment_to_array(
        self, head_adjustment: dict[int, float], n_heads: Optional[int] = None
    ) -> np.ndarray:
        """将 head_adjustment dict 转换为 (n_heads,) ndarray.

        未在 dict 中的 head 使用默认值 1.0（不衰减）。
        用于传入 NeuralSDE.forecast(head_multipliers=...)。
        """
        if n_heads is None:
            n_heads = len(self._dimensions)
        arr = np.ones(n_heads, dtype=np.float32)
        for h, val in head_adjustment.items():
            if 0 <= h < n_heads and math.isfinite(val):
                arr[h] = max(self._head_floor, min(self._head_ceiling, val))
        return arr

    # ── Q5: 结构性断裂加权得分 ────────────────────────────────────

    @staticmethod
    def _break_detected(detail: object) -> bool:
        """结构断裂条目归一：兼容 bool / {"detected": bool} / None.

        真实 detect_all 输出是 {"detected": bool} 字典；若直接按 dict 真值判断，
        detected=False 的空字典仍为真值，会把得分虚高到 1.4/2.0。
        """
        if isinstance(detail, dict):
            return detail.get("detected") is True
        return detail is True

    def _structural_break_score(self, structural_break: dict) -> float:
        """计算结构性断裂得分.

        Q5 启用时：类型加权共识（Hurst=1.0 / Welch=0.6 / vol=0.4）
        Q5 关闭时：简单 OR（任一断裂 → 1.0）
        条目一律按 `.detected` 归一，未知结构视为未断裂。
        """
        if not self._enable_structural_break_weighting:
            # 无加权：任一断裂类型为 True 即视为断裂
            for key in STRUCTURAL_BREAK_WEIGHTS:
                if self._break_detected(structural_break.get(key)):
                    return 1.0
            return 0.0

        score = 0.0
        for key, weight in STRUCTURAL_BREAK_WEIGHTS.items():
            if self._break_detected(structural_break.get(key)):
                score += weight
        return score

    # ── Q3: 冷却检查 ──────────────────────────────────────────────

    def _cooldown_satisfied(self) -> bool:
        """时间冷却 + 样本冷却双约束."""
        now = time.time()
        time_ok = (now - self._last_reestimate_time) >= self._time_cooldown_hours * 3600
        sample_ok = (
            self._sample_count_since_last_reestimate
            >= self._sample_cooldown_multiplier * self._persistence_threshold
        )
        return time_ok and sample_ok

    # ── 核心五步算法 ──────────────────────────────────────────────

    def compare(
        self,
        G_dim: Optional[str],
        G_conf: Optional[float],
        A_dim: Optional[str],
        A_strength: Optional[float],
        structural_break: Optional[dict] = None,
        A_dim8: Optional[str] = None,
        symbol: Optional[str] = None,
        persist: bool = True,
    ) -> dict:
        """执行 §5.1 五步交叉验证.

        Args:
            G_dim: Granger 过去主矛盾维度 ∈ {technical, fundamental, macro, None}
            G_conf: Granger 置信度 [0,1]（当前未使用，预留）
            A_dim: Attention 现在主矛盾维度 ∈ {technical, fundamental, macro, None}
            A_strength: Attention 强度 [0,1]（当前未使用，预留）
            structural_break: StructuralBreakDetector.detect_all() 输出
            A_dim8: P0 8 子维度影子通道（C1..C8/news），仅记录不参与裁决
            symbol: 标的隔离键；None 使用兼容旧调用的 _default 状态
            persist: False 时允许内存计算，但禁止写 state_path

        Returns:
            {
                "confidence_mult": float,
                "shift_signal": bool,
                "divergence_count": int,
                "quality_change": bool,
                "new_main_dim": Optional[str],
                "head_adjustment": dict[int, float],
                "granger_reestimate_trigger": bool,
                "degraded_mode": Optional[str],
                "structural_break_score": Optional[float],
                "a_dim8_shadow": Optional[str],
            }
        """
        self._activate_symbol(symbol)
        if structural_break is None:
            structural_break = {}

        self._sample_count_since_last_reestimate += 1

        # Q4: 三级降级模式 + SPRT 一致性监测
        if G_dim is None and A_dim is None:
            return self._with_dim8(self._neutral_result(degraded_mode="both_none"), A_dim8)
        if G_dim is None:
            if self._enable_degraded_mode:
                return self._with_dim8(
                    self._degraded_with_sprt(
                        "attention_only", A_dim, persist=persist, symbol=symbol
                    ),
                    A_dim8,
                )
            return self._with_dim8(self._neutral_result(), A_dim8)
        if A_dim is None:
            if self._enable_degraded_mode:
                return self._with_dim8(
                    self._degraded_with_sprt("granger_only", G_dim, persist=persist, symbol=symbol),
                    A_dim8,
                )
            return self._with_dim8(self._neutral_result(), A_dim8)

        # 双链路可用：更新 baseline + 重置 SPRT
        if G_dim == A_dim:
            if self._baseline_dim != G_dim:
                self._baseline_dim = G_dim
                self._persist_state(persist=persist)
            self._sprt.reset()

        # Step 3: 交叉比对
        if G_dim == A_dim:
            confidence_mult = self._confidence_boost
            shift_signal = False
            self._divergence_count = 0
            if self._enable_head_multipliers_mean_reversion:
                self._revert_head_multipliers_to_mean()
        else:
            confidence_mult = self._confidence_penalty
            shift_signal = True
            self._divergence_count += 1

        # Step 4: 质变判定（Q5 类型加权共识）
        quality_change = False
        granger_reestimate_trigger = False
        new_main_dim = None
        break_score = None

        if self._divergence_count >= self._persistence_threshold:
            break_score = self._structural_break_score(structural_break)
            if break_score >= self._structural_break_threshold:
                quality_change = True
                if self._cooldown_satisfied():
                    granger_reestimate_trigger = True
                    new_main_dim = A_dim
                    self._divergence_count = 0
                    self._last_reestimate_time = time.time()
                    self._sample_count_since_last_reestimate = 0
                else:
                    self._pending_reestimate = A_dim

        # Step 5: head_multipliers 动态调整（Q2 floor + ceiling）
        head_adjustment: dict[int, float] = {}
        if shift_signal and not quality_change:
            progress = min(1.0, self._divergence_count / self._persistence_threshold)
            for h in self.dim_to_heads(A_dim):
                val = 1.0 + self._head_boost_rate * progress
                head_adjustment[h] = max(self._head_floor, min(self._head_ceiling, val))
            for h in self.dim_to_heads(G_dim):
                val = 1.0 - self._head_decay_rate * progress
                head_adjustment[h] = max(self._head_floor, min(self._head_ceiling, val))

        # Q2: 写入跨轮状态并持久化（原先 _head_multipliers 从未写入 → 死代码）
        if head_adjustment:
            for h, val in head_adjustment.items():
                prev = self._head_multipliers.get(h, 1.0)
                self._head_multipliers[h] = max(
                    self._head_floor, min(self._head_ceiling, prev * val)
                )
            head_adjustment = {h: self._head_multipliers[h] for h in head_adjustment}
        elif self._head_multipliers:
            # 一致轮（已做 mean reversion）也把当前状态传给下游
            head_adjustment = dict(self._head_multipliers)
        self._persist_state(persist=persist)

        return {
            "confidence_mult": confidence_mult,
            "shift_signal": shift_signal,
            "divergence_count": self._divergence_count,
            "quality_change": quality_change,
            "new_main_dim": new_main_dim,
            "head_adjustment": head_adjustment,
            "granger_reestimate_trigger": granger_reestimate_trigger,
            "degraded_mode": None,
            "structural_break_score": break_score if quality_change else None,
            "a_dim8_shadow": A_dim8,
        }

    @staticmethod
    def _with_dim8(result: dict, a_dim8: Optional[str]) -> dict:
        """附加 8 维影子通道（仅记录，不改变 3 维裁决）."""
        result["a_dim8_shadow"] = a_dim8
        return result

    # ── Q2: mean reversion ────────────────────────────────────────

    def _revert_head_multipliers_to_mean(self) -> None:
        """一致状态下 head_multipliers 缓慢回归 1.0."""
        for h in list(self._head_multipliers.keys()):
            cur = self._head_multipliers[h]
            reverted = cur + (1.0 - cur) * self._head_reversion_rate if math.isfinite(cur) else 1.0
            self._head_multipliers[h] = max(self._head_floor, min(self._head_ceiling, reverted))

    # ── Q4: 降级 & FAIL-OPEN ──────────────────────────────────────

    def _degraded_with_sprt(
        self,
        mode: str,
        primary_dim: str,
        persist: bool = True,
        symbol: Optional[str] = None,
    ) -> dict:
        """单链路降级 + SPRT 一致性监测.

        若 SPRT 判定一致率 < 50%（accept_h1），切换至完全中性。
        每次 SPRT 更新都会把真实一致率样本落盘（persist=False 不写），
        供后续用真实分布校准 p0/p1，而非仅依赖 MC（R6 真实样本缺口）。
        注意：此时链路本身仍可产出 primary_dim，只是被判"不可信"，
        并非双链路缺失，故标记 no_reliable_link（与 both_none 区分，避免监控误报）。
        """
        decision = "inconclusive"
        is_consistent = False
        if self._baseline_dim is not None:
            is_consistent = primary_dim == self._baseline_dim
            decision = self._sprt.update(is_consistent=is_consistent)
            self._record_sprt_sample(
                mode=mode,
                primary_dim=primary_dim,
                is_consistent=is_consistent,
                decision=decision,
                persist=persist,
                symbol=symbol,
            )
            if decision == "accept_h1":
                return self._neutral_result(
                    degraded_mode="no_reliable_link", primary_dim=primary_dim
                )
        return self._degraded_result(mode, primary_dim)

    def _sprt_sample_path(self) -> Optional[Path]:
        if self._state_path is None:
            return None
        return self._state_path.parent / "sprt_agreement_samples.jsonl"

    def _record_sprt_sample(
        self,
        mode: str,
        primary_dim: Optional[str],
        is_consistent: bool,
        decision: str,
        persist: bool,
        symbol: Optional[str],
    ) -> None:
        """把降级模式下的 SPRT 真实一致率样本落盘（persist=False 不写）."""
        if not persist:
            return
        path = self._sprt_sample_path()
        if path is None:
            return
        try:
            record = {
                "timestamp": time.time(),
                "symbol": symbol,
                "baseline_dim": self._baseline_dim,
                "primary_dim": primary_dim,
                "is_consistent": bool(is_consistent),
                "sprt_decision": decision,
                "degraded_mode": mode,
                "sprt_n": getattr(self._sprt, "n", 0),
                "sprt_k": getattr(self._sprt, "k", 0),
            }
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.warning("sprt_agreement_samples write failed (path=%s): %s", path, e)

    def _degraded_result(self, mode: str, primary_dim: str) -> dict:
        """单链路降级：不调整置信度和 head 权重，仅输出 primary_dim."""
        return {
            "confidence_mult": 1.0,
            "shift_signal": False,
            "divergence_count": self._divergence_count,
            "quality_change": False,
            "new_main_dim": None,
            "head_adjustment": {},
            "granger_reestimate_trigger": False,
            "degraded_mode": mode,
            "primary_dim": primary_dim,
            "structural_break_score": None,
        }

    def _neutral_result(
        self, degraded_mode: Optional[str] = None, primary_dim: Optional[str] = None
    ) -> dict:
        """FAIL-OPEN 完全中性返回."""
        result = {
            "confidence_mult": 1.0,
            "shift_signal": False,
            "divergence_count": self._divergence_count,
            "quality_change": False,
            "new_main_dim": None,
            "head_adjustment": {},
            "granger_reestimate_trigger": False,
            "degraded_mode": degraded_mode,
            "structural_break_score": None,
        }
        if primary_dim is not None:
            result["primary_dim"] = primary_dim
        return result
