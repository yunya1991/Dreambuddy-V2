"""
EvolutionPipeline — 四层闭环进化架构编排器
蓝图: 四层闭环进化架构-最小阻力路径总览.md §一 闭环动作流

完整进化闭环：
  L1 状态空间 → 高阶因子阻力调制 → 路径发现层(多路径竞争→寻优) → 依据最优路径 argmin 最小阻力
  → 统计验证 → 决策 → L3 Shadow-RL → L4 Bellman V(s) → 回馈 → 进化寻优

路径来源：
  1. 现有路径: L2基因库/BCRM2.0/BDSM/战略层已知的交易路径
  2. 基于现有计算新的: DeepReasoningEngine 蒙特卡洛+路径积分生成新路径
  3. 自进化涌现: StrategySynthesizer/TransferLearner 生成全新策略基因

AGI 阶段4增强点（只读，FAIL-OPEN）:
- F: 路径发现 → DeepReasoningEngine 深度推理（签名+SDE+蒙特卡洛+最小阻力）
- G: 路径发现 → StrategySynthesizer 策略合成（新基因验证+冷启动仓位）
- H: L3记录后 → TransferLearner 跨资产迁移（原型网络+MAML+反事实）
- I: L3记录后 → CounterfactualEvaluator 反事实评估（合成控制法+alpha归因）
"""

import json
import logging
import os
from pathlib import Path
from typing import Any

import numpy as np

from dreambuddy_evolution.adapters.subsystem_bridge import is_strategic_macro_live

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent

# D1-FAIL-OPEN：close 序列长度低于此阈值时，L1 阻力向量的 smooth/flow 维退化为
# fallback 0.5（见 resistance_vector._calc_smooth 的 30-bar 窗口与 _calc_flow 的 20-bar），
# d_star 方向不可靠，禁止全仓（long/short），降级为 light_*。
_MIN_BARS_FOR_FULL_POSITION = 30

# 集中日志持久化：委托给 PipelineLoggingContext（FAIL-OPEN）
from dreambuddy_evolution.core.pipeline_logging_context import PipelineLoggingContext  # noqa: E402

_logging_ctx = PipelineLoggingContext()
_logging_ctx.configure()


def _normalize_close_key(market_data: dict | None) -> None:
    """统一收盘价键名：外部驱动可能传 closes/kline_close，内部统一按 close 读取.

    口径缺失会导致 L1 阻力维度全部回退 0.5、G_dim 恒为 None（Granger 无法取到序列），
    因此入口处一次性归一，不在各消费点分别兼容别名。
    """
    if not isinstance(market_data, dict):
        return
    _close = market_data.get("close")
    # numpy/pandas 序列不能直接做真值判断（ambiguous truth value）
    if _close is not None and not (hasattr(_close, "__len__") and len(_close) == 0):
        return
    for _alias in ("closes", "kline_close"):
        _series = market_data.get(_alias)
        if _series is None:
            continue
        if hasattr(_series, "__len__") and len(_series) == 0:
            continue
        market_data["close"] = _series
        return


class EvolutionPipeline:
    """
    四层闭环 pipeline.
    MVP: L1→Level0→L2→决策 + L3/L4 骨架追踪.
    AGI 阶段4: + DeepReasoning + StrategySynthesizer + TransferLearner + Counterfactual
    """

    # 单例引用 — 供 TradeSettlementBridge 等外部组件访问
    _instance: "EvolutionPipeline | None" = None

    def __init__(
        self,
        gene_root: Path | str | None = None,
        trader: Any = None,
        state_root: Path | str | None = None,
    ):
        self._logging = PipelineLoggingContext()
        self._logging.configure()  # 幂等，模块级已配置

        # T3 可观测性：启动时记录 torch/SDE 后端可用性，消除隐性静默降级（FAIL-OPEN）
        try:
            from dreambuddy_evolution.engines.sde_solver import log_runtime_backends

            log_runtime_backends()
        except Exception as e:  # noqa: BLE001
            logger.debug("[FO] log_runtime_backends fail: %s", e)

        self.gene_root = (
            Path(gene_root) if gene_root else (REPO_ROOT / "dreambuddy_evolution" / "gene_data")
        )
        # 策略库与可写运行状态可分离；回放使用独立 state_root，避免并发写污染证据。
        self.state_root = Path(state_root) if state_root else self.gene_root

        # L3/L4 初始化
        from dreambuddy_evolution.core.bellman_tracker import BellmanVTracker
        from dreambuddy_evolution.core.shadow_rl import ShadowRLTracker

        # D方案: ShadowRL 样本 JSONL 持久化；state_root 提供生产默认值与回放隔离。
        self.shadow_rl = ShadowRLTracker(persist_path=self.state_root / "shadow_rl_samples.jsonl")
        self.shadow_rl.load_from_disk()  # 启动加载历史样本
        self.bellman = BellmanVTracker(alpha=0.1, gamma=0.95)

        # Fix 3: 按维度独立的矛盾权重字典 + 持久化（委托 WeightStore）
        from dreambuddy_evolution.core.weight_store import WeightStore

        self._weight_store = WeightStore(gene_root=self.gene_root)
        self._contradiction_weight_factors: dict[str, float] = self._weight_store.load()

        # 注册单例 — 供 TradeSettlementBridge 访问
        EvolutionPipeline._instance = self

        # ShadowRLTrainer 初始化（REINFORCE 训练 + Thompson 采样）
        try:
            from dreambuddy_evolution.core.shadow_rl_trainer import ShadowRLTrainer

            self.shadow_rl_trainer = ShadowRLTrainer()
        except Exception as e:
            logger.debug("[FO] ShadowRLTrainer init fail: %s", e)
            self.shadow_rl_trainer = None

        # Shadow 自动放量门禁：启动恢复（activated_at 已存在 → 放量）FAIL-OPEN
        try:
            from dreambuddy_evolution.core.shadow_activation_gate import ShadowActivationGate

            self._shadow_activation_gate = ShadowActivationGate("enable_causal_historical_samples")
            self._shadow_activation_gate.reconcile_from_disk()
        except Exception as e:  # noqa: BLE001
            logger.debug("[FO] shadow activation reconcile fail: %s", e)
            self._shadow_activation_gate = None

        # RegimeGateSwitch 初始化（市场状态路由）
        try:
            from dreambuddy_evolution.engines.regime_gate import RegimeGateSwitch

            self._regime_gate = RegimeGateSwitch()
        except Exception as e:
            logger.debug("[FO] RegimeGateSwitch init fail: %s", e)
            self._regime_gate = None

        # L2 library cache
        self._library = None

        # ---- Phase 1-3 组件初始化（开关控制，FAIL-OPEN） ----
        self._exogenous_evaluator = None
        self._exogenous_bridge = None
        self._structural_break_detector = None
        self._shift_accumulator = None
        self._elastic_resolver = None
        self._reflexivity_monitor = None
        self._last_structural_break: dict | None = None
        self._last_shift_result: dict | None = None
        self._last_cv_degraded_mode: str | None = None
        self._last_elastic_result: dict | None = None

        # 高阶基因因子桥接器（BCRM2.0/BDSM/战略层 → 阻力调制）
        try:
            from dreambuddy_evolution.adapters.subsystem_bridge import SubSystemBridge

            self._bridge = SubSystemBridge(trader)
        except Exception:
            self._bridge = None

        # AGI 阶段4模块懒初始化标志（None=未初始化, False=不可用, 实例=可用）
        self._deep_reasoning: Any = None
        self._ftc_evolution_bridge: Any = None
        self._strategy_synth: Any = None
        self._transfer_learner: Any = None
        self._counterfactual: Any = None

        # 路径发现服务注入（委托模式，后续 Phase 逐步搬入实现）
        from dreambuddy_evolution.core.path_discovery_service import PathDiscoveryService

        self._path_discovery = PathDiscoveryService(pipeline=self)

        # 编排器注入（Facade 模式，委托给 EvolutionOrchestrator）
        from dreambuddy_evolution.core.evolution_orchestrator import EvolutionOrchestrator

        self._orchestrator = EvolutionOrchestrator(
            weight_store=self._weight_store,
            path_discovery=self._path_discovery,
            logging_ctx=self._logging,
            pipeline=self,
        )

    # ============ AGI 阶段4: 统一增强入口 ============

    def _agi_enhance(self, switch: str, fn: Any, fallback: Any, **kw: Any) -> Any:
        """AGI 增强统一入口：开关检查 + FAIL-OPEN."""
        try:
            from dreambuddy_evolution.agi_config import is_enabled

            if not is_enabled(switch):
                return fallback
        except Exception:
            return fallback
        try:
            return fn(**kw)
        except Exception as e:
            logger.warning("[FO-AGI-Pipeline][%s] crash: %s", switch, e)
            return fallback

    def _get_deep_reasoning(self) -> Any:
        """懒初始化 DeepReasoningEngine"""
        if self._deep_reasoning is None:
            try:
                from dreambuddy_evolution.engines.deep_reasoning_engine import DeepReasoningEngine

                self._deep_reasoning = DeepReasoningEngine(signature_depth=3)
            except Exception as e:
                logger.debug("[FO-AGI] DeepReasoningEngine init fail: %s", e)
                self._deep_reasoning = False
        return self._deep_reasoning or None

    def _get_ftc_evolution_bridge(self) -> Any:
        """懒初始化 FTCEvolutionBridge（基因创新）"""
        if self._ftc_evolution_bridge is None:
            try:
                from dreambuddy_evolution.adapters.ftc_evolution_bridge import FTCEvolutionBridge
                from dreambuddy_evolution.adapters.ftc_orchestrator import FTCOrchestrator

                _orch = FTCOrchestrator()
                self._ftc_evolution_bridge = FTCEvolutionBridge(orchestrator=_orch)
            except Exception as e:
                logger.debug("[FO-AGI] FTCEvolutionBridge init fail: %s", e)
                self._ftc_evolution_bridge = False
        return self._ftc_evolution_bridge or None

    def _get_latest_exogenous_factors(self) -> Any:
        """P1+: 获取最新外生因子向量 (Cross-Attention, FAIL-OPEN).

        从 19-DAL 加载最新可用因子值, 返回 (n_factors,) 数组.
        DAL 不可用或因子缺失时返回 None (drift_net zero context).

        Phase 2: 应用 impact_multiplier 时间衰减 — 根据 FOMC 周期阶段调整因子影响力.
        使用 CROSS_ATTENTION_FACTOR_METRICS 全部 36 个因子 (与 NeuralSDE exogenous_factor_dim=36 对齐).
        """
        try:
            from datetime import datetime, timezone

            from dreambuddy_evolution.core.exogenous_data_bridge import (
                CROSS_ATTENTION_FACTOR_METRICS,
                ImpactMultiplier,
                build_exogenous_factors_for_cross_attention,
            )

            now = datetime.now(timezone.utc)

            # Phase 2: 获取 event_context 并计算衰减系数
            cycle_phase, repricing_sub_phase = self._get_event_context()
            factor_names = [m[2] for m in CROSS_ATTENTION_FACTOR_METRICS]
            im = ImpactMultiplier()
            multipliers = im.get_multipliers(cycle_phase, factor_names, repricing_sub_phase)

            factors, _names = build_exogenous_factors_for_cross_attention(
                timestamps=[now],
                factor_names=factor_names,
                impact_multipliers=multipliers,
            )
            if factors.size > 0 and np.any(factors[-1] != 0):
                # 返回最后一个时间点的因子向量 (n_factors,)
                return factors[-1]
            return None
        except Exception as e:
            logger.debug("[FO-AGI] exogenous_factors 加载失败: %s", e)
            return None

    def _get_event_context(self) -> tuple[str, str]:
        """Phase 2: 获取 FOMC 事件窗口阶段 (FAIL-OPEN).

        从 19-DAL 获取 hike_prob + FOMC 会议日历(next_fomc/last_fomc),
        调用 EventWindowTracker 判定当前周期阶段.

        FOMC 日历数据来源: 18-数据获取中心 FedEventCollector(type=fomc_calendar)
                           → 20-dal_sink → 19-DAL mm_metrics (sub_category=fomc_calendar)

        Returns:
            (cycle_phase, repricing_sub_phase)
            失败时返回 ("neutral", "none") — 衰减不生效 (FAIL-OPEN)
        """
        try:
            from dreambuddy_evolution.core.event_window_tracker import EventWindowTracker
            from dreambuddy_evolution.core.exogenous_data_bridge import (
                ExogenousDataBridge,
            )

            bridge = ExogenousDataBridge()
            hike_prob = bridge._latest("fedwatch", "hike_prob")

            # 从 19-DAL FOMC 日历获取 next_fomc / last_fomc
            next_fomc = bridge.get_next_fomc()
            last_fomc = bridge.get_last_fomc()

            tracker = EventWindowTracker()
            ctx = tracker.get_context(
                next_fomc=next_fomc,
                last_fomc=last_fomc,
                hike_prob=hike_prob,
            )
            return (
                ctx.get("cycle_phase", "neutral"),
                ctx.get("repricing_sub_phase", "none"),
            )
        except Exception as e:
            logger.debug("[FO-AGI] event_context 获取失败, neutral: %s", e)
            return "neutral", "none"

    def calibrate_impact_multipliers(
        self,
        factor_matrix: np.ndarray,
        factor_names: list[str],
        returns: np.ndarray,
        phases: list[str],
    ) -> dict:
        """Phase 6: 用历史数据 ATE 校准 ImpactMultiplier 衰减表.

        调用 CausalEngine.calibrate_multipliers 按 cycle_phase 分桶估计每个
        维度的 ATE，再用 ImpactMultiplier.update_from_ate 更新衰减系数表。

        Args:
            factor_matrix: (n_samples, n_factors) 历史因子矩阵
            factor_names: 因子名列表
            returns: (n_samples,) 未来收益率
            phases: (n_samples,) 每个样本的 cycle_phase

        Returns:
            {"ate_results": ..., "calibration": {"updated": int, "version": int}}
            失败时返回空 dict (FAIL-OPEN)
        """
        try:
            from dreambuddy_evolution.core.causal_engine import CausalEngine
            from dreambuddy_evolution.core.exogenous_data_bridge import (
                CROSS_ATTENTION_FACTOR_METRICS,
            )

            name_to_dim = {entry[2]: entry[3] for entry in CROSS_ATTENTION_FACTOR_METRICS}

            engine = CausalEngine()
            ate_results = engine.calibrate_multipliers(
                factor_matrix,
                factor_names,
                returns,
                phases,
                name_to_dim,
            )

            im = self._get_impact_multiplier()
            calibration = im.update_from_ate(ate_results)

            logger.info(
                "[Phase6] 校准完成: phases=%d, calibration=%s",
                len(ate_results),
                calibration,
            )
            return {"ate_results": ate_results, "calibration": calibration}
        except Exception as e:
            logger.debug("[FO-AGI] calibrate_impact_multipliers failed: %s", e)
            return {}

    def _get_impact_multiplier(self) -> Any:
        """懒初始化 ImpactMultiplier (Phase 2 + Phase 6 校准)."""
        if not hasattr(self, "_impact_multiplier") or self._impact_multiplier is None:
            try:
                from dreambuddy_evolution.core.exogenous_data_bridge import ImpactMultiplier

                self._impact_multiplier = ImpactMultiplier()
            except Exception as e:
                logger.debug("[FO-AGI] ImpactMultiplier init fail: %s", e)
                self._impact_multiplier = None
        return self._impact_multiplier

    def _get_strategy_synth(self) -> Any:
        """懒初始化 StrategySynthesizer"""
        if self._strategy_synth is None:
            try:
                from dreambuddy_evolution.core.strategy_synthesizer import StrategySynthesizer

                self._strategy_synth = StrategySynthesizer(gene_root=self.gene_root)
            except Exception as e:
                logger.debug("[FO-AGI] StrategySynthesizer init fail: %s", e)
                self._strategy_synth = False
        return self._strategy_synth or None

    def _get_transfer_learner(self) -> Any:
        """懒初始化 TransferLearner"""
        if self._transfer_learner is None:
            try:
                from dreambuddy_evolution.core.transfer_learner import TransferLearner

                self._transfer_learner = TransferLearner()
            except Exception as e:
                logger.debug("[FO-AGI] TransferLearner init fail: %s", e)
                self._transfer_learner = False
        return self._transfer_learner or None

    def _get_counterfactual(self) -> Any:
        """懒初始化 CounterfactualEvaluator"""
        if self._counterfactual is None:
            try:
                from dreambuddy_evolution.core.counterfactual_evaluator import (
                    CounterfactualEvaluator,
                )

                self._counterfactual = CounterfactualEvaluator()
            except Exception as e:
                logger.debug("[FO-AGI] CounterfactualEvaluator init fail: %s", e)
                self._counterfactual = False
        return self._counterfactual or None

    # ============ P3: AGI 模块懒初始化 ============

    def _get_causal_engine(self) -> Any:
        """P3 懒初始化 CausalEngine"""
        from dreambuddy_evolution.agi_config import is_enabled

        if not is_enabled("enable_causal_engine"):
            return None
        if getattr(self, "_causal_engine", None) is None:
            try:
                from dreambuddy_evolution.core.causal_engine import CausalEngine

                self._causal_engine = CausalEngine()
            except Exception as e:
                logger.debug("[FO-AGI] CausalEngine init fail: %s", e)
                self._causal_engine = False
        return self._causal_engine or None

    # ============ Fix 3: 按维度独立的矛盾权重持久化（委托 WeightStore） ============

    def _load_weight_factors(self) -> None:
        """从 JSON 加载按维度独立的矛盾权重。FAIL-OPEN: 委托 WeightStore.load()。"""
        self._contradiction_weight_factors = self._weight_store.load()

    def _save_weight_factors(self) -> None:
        """持久化矛盾权重到 JSON。FAIL-OPEN: 委托 WeightStore.save()。"""
        self._weight_store._weight_factors = self._contradiction_weight_factors
        self._weight_store.save()

    def _get_wf_for_dim(self, dim: str) -> float:
        """获取指定维度的权重因子，默认 1.0。委托 WeightStore.get()。"""
        return self._weight_store.get(dim)

    def _get_contradiction_feedback(self) -> Any:
        """P3.5 懒初始化 ContradictionFeedback"""
        from dreambuddy_evolution.agi_config import is_enabled

        if not is_enabled("enable_contradiction_feedback"):
            return None
        if getattr(self, "_contradiction_feedback", None) is None:
            try:
                from dreambuddy_evolution.core.contradiction_feedback import ContradictionFeedback

                self._contradiction_feedback = ContradictionFeedback()
            except Exception as e:
                logger.debug("[FO-AGI] ContradictionFeedback init fail: %s", e)
                self._contradiction_feedback = False
        return self._contradiction_feedback or None

    def _get_exogenous_evaluator(self) -> Any:
        """Phase 1: 外生力量度量器（懒初始化）"""
        from dreambuddy_evolution.agi_config import get_switch as _gs

        if not _gs("enable_exogenous_strength", False):
            return None
        if self._exogenous_evaluator is None:
            try:
                from dreambuddy_evolution.core.exogenous_strength_evaluator import (
                    ExogenousStrengthEvaluator,
                )

                self._exogenous_evaluator = ExogenousStrengthEvaluator()
            except Exception as e:
                logger.debug("[FO-Phase1] ExogenousStrengthEvaluator init fail: %s", e)
                self._exogenous_evaluator = False
        return self._exogenous_evaluator or None

    def _get_exogenous_bridge(self) -> Any:
        """Phase 1: 外生数据桥（19-DAL → 评估器字段，懒初始化）"""
        if getattr(self, "_exogenous_bridge", None) is None:
            try:
                from dreambuddy_evolution.core.exogenous_data_bridge import ExogenousDataBridge

                self._exogenous_bridge = ExogenousDataBridge()
            except Exception as e:
                logger.debug("[FO-Phase1] ExogenousDataBridge init fail: %s", e)
                self._exogenous_bridge = False
        return self._exogenous_bridge or None

    def _get_structural_break_detector(self) -> Any:
        """Phase 2: 结构断裂检测器（懒初始化）"""
        from dreambuddy_evolution.agi_config import get_switch as _gs

        if not _gs("enable_structural_break_detection", False):
            return None
        if self._structural_break_detector is None:
            try:
                from dreambuddy_evolution.core.structural_break_detector import (
                    StructuralBreakDetector,
                )

                self._structural_break_detector = StructuralBreakDetector()
            except Exception as e:
                logger.debug("[FO-Phase2] StructuralBreakDetector init fail: %s", e)
                self._structural_break_detector = False
        return self._structural_break_detector or None

    def _get_shift_accumulator(self) -> Any:
        """Phase 2: 矛盾转化积累器（懒初始化）"""
        from dreambuddy_evolution.agi_config import get_switch as _gs

        if not _gs("enable_contradiction_shift_detection", False):
            return None
        if self._shift_accumulator is None:
            try:
                from dreambuddy_evolution.core.contradiction_shift_accumulator import (
                    ContradictionShiftAccumulator,
                )

                # P0: 接通质变事件落盘；state_root 同时用于生产默认值与回放隔离。
                _log_path = self.state_root / "quality_change_log.jsonl"
                self._shift_accumulator = ContradictionShiftAccumulator(
                    quality_change_log_path=str(_log_path)
                )
            except Exception as e:
                logger.debug("[FO-Phase2] ShiftAccumulator init fail: %s", e)
                self._shift_accumulator = False
        return self._shift_accumulator or None

    def _get_elastic_resolver(self) -> Any:
        """Phase 3: 弹性约束解析器（懒初始化）"""
        from dreambuddy_evolution.agi_config import get_switch as _gs

        if not _gs("enable_elastic_constraint", False):
            return None
        if self._elastic_resolver is None:
            try:
                from dreambuddy_evolution.core.elastic_constraint_resolver import (
                    ElasticConstraintResolver,
                )

                self._elastic_resolver = ElasticConstraintResolver()
            except Exception as e:
                logger.debug("[FO-Phase3] ElasticConstraintResolver init fail: %s", e)
                self._elastic_resolver = False
        return self._elastic_resolver or None

    def _get_reflexivity_monitor(self) -> Any:
        """Phase 3: 反身性监测器（懒初始化）"""
        from dreambuddy_evolution.agi_config import get_switch as _gs

        if not _gs("enable_reflexivity_monitor", False):
            return None
        if self._reflexivity_monitor is None:
            try:
                from dreambuddy_evolution.core.reflexivity_monitor import ReflexivityMonitor

                self._reflexivity_monitor = ReflexivityMonitor()
            except Exception as e:
                logger.debug("[FO-Phase3] ReflexivityMonitor init fail: %s", e)
                self._reflexivity_monitor = False
        return self._reflexivity_monitor or None

    def _get_signature_engine(self) -> Any:
        """P3 懒初始化 SignatureEngine"""
        if getattr(self, "_signature_engine", None) is None:
            try:
                from dreambuddy_evolution.core.signature_engine import SignatureEngine

                self._signature_engine = SignatureEngine()
            except Exception as e:
                logger.debug("[FO-AGI] SignatureEngine init fail: %s", e)
                self._signature_engine = False
        return self._signature_engine or None

    def _get_path_integral(self) -> Any:
        """P3 懒初始化 PathIntegralEngine"""
        if getattr(self, "_path_integral", None) is None:
            try:
                from dreambuddy_evolution.core.path_integral import PathIntegralEngine

                self._path_integral = PathIntegralEngine()
            except Exception as e:
                logger.debug("[FO-AGI] PathIntegralEngine init fail: %s", e)
                self._path_integral = False
        return self._path_integral or None

    def _get_uncertainty_quantifier(self) -> Any:
        """P3 懒初始化 UncertaintyQuantifier"""
        if getattr(self, "_uncertainty_quant", None) is None:
            try:
                from dreambuddy_evolution.core.uncertainty_quantifier import UncertaintyQuantifier

                self._uncertainty_quant = UncertaintyQuantifier()
            except Exception as e:
                logger.debug("[FO-AGI] UncertaintyQuantifier init fail: %s", e)
                self._uncertainty_quant = False
        return self._uncertainty_quant or None

    def _get_meta_cognition_gate(self) -> Any:
        """P3 懒初始化 MetaCognitionGate"""
        if getattr(self, "_meta_cognition", None) is None:
            try:
                from dreambuddy_evolution.engines.meta_cognition_gate import MetaCognitionGate

                self._meta_cognition = MetaCognitionGate()
            except Exception as e:
                logger.debug("[FO-AGI] MetaCognitionGate init fail: %s", e)
                self._meta_cognition = False
        return self._meta_cognition or None

    # ============ 高阶基因因子阻力调制 ============

    def _apply_high_order_factors(self, r_out: dict, symbol: str) -> dict:
        """高阶基因因子（BCRM/BDSM/战略层）调制 R 向量阻力值.

        数学模型：
          R_up(调制后)  = R_up  × f_bcrm(long) × f_bdsm(long) × f_strategic
          R_down(调制后) = R_down × f_bcrm(short) × f_bdsm(short) × f_strategic
          R_wait(调制后) = R_smooth × R_refl × f_strategic

        各因子为 [0.5, 2.0] 区间的乘数：
          - 1.0 = 中性（无影响）
          - <1.0 = 降低阻力（顺风）
          - >1.0 = 增加阻力（逆风）
          - 2.0 = 强逆风（最大阻力倍增）

        BCRM 方向因子:
          BCRM=UP + d*=long → f=1-α (顺风降阻)
          BCRM=UP + d*=short → f=1+α (逆风增阻)
          BCRM=DOWN + d*=short → f=1-α
          BCRM=DOWN + d*=long → f=1+α
          α = confidence × 0.5（最大 50% 调制）

        BDSM 估值因子:
          valuation > 0.7（高估） → f_long=1+β, f_short=1-β
          valuation < 0.3（低估） → f_long=1-β, f_short=1+β
          β = |val-0.5| × 0.6

        战略层 war_state 因子（⚠️ 仅 EVOLUTION_43_MACRO_MODE=live 时生效；
        shadow 模式（默认）f 恒为 1.0，war_state 仅影子记录，不调制入场阻力；
        入场宏观弹性调控权威是 40 域 macro_constraint，不在此因子）:
          ALLOW → f=1.0
          COOLDOWN → f=1.2
          RESTRICT → f=1.5
          FREEZE → f=2.0（最大阻力倍增，仅 live）

        FAIL-OPEN: bridge 不可用 → 原值返回.
        """
        if self._bridge is None:
            return r_out

        try:
            R_up = float(r_out.get("R_up", 0.5))
            R_down = float(r_out.get("R_down", 0.5))
            R_smooth = float(r_out.get("R_smooth", 0.5))
            R_refl = float(r_out.get("R_reflexivity", 0.5))

            # 1. BCRM 方向因子
            bcrm_dir = self._bridge.get_bcrm_direction()  # "long"/"short"/""
            bcrm_conf = self._bridge.get_bcrm_confidence()  # [0,1]
            alpha = bcrm_conf * 0.5  # 最大 50% 调制

            f_bcrm_long = 1.0
            f_bcrm_short = 1.0
            if bcrm_dir == "long":
                f_bcrm_long = 1.0 - alpha  # BCRM看多 → 做多顺风
                f_bcrm_short = 1.0 + alpha  # 做空逆风
            elif bcrm_dir == "short":
                f_bcrm_short = 1.0 - alpha
                f_bcrm_long = 1.0 + alpha

            # 2. BDSM 估值因子
            bdsm_val = self._bridge.get_bdsm_valuation()  # [0,1]
            beta = abs(bdsm_val - 0.5) * 0.6  # 最大 30% 调制

            f_bdsm_long = 1.0
            f_bdsm_short = 1.0
            if bdsm_val > 0.7:  # 高估 → 做多逆风，做空顺风
                f_bdsm_long = 1.0 + beta
                f_bdsm_short = 1.0 - beta
            elif bdsm_val < 0.3:  # 低估 → 做多顺风，做空逆风
                f_bdsm_long = 1.0 - beta
                f_bdsm_short = 1.0 + beta

            # 3. 43 战略层 war_state 因子：shadow 记录原值，但不调制实盘阻力
            war_state = self._bridge.get_war_state()
            f_strategic_shadow = {
                "ALLOW": 1.0,
                "COOLDOWN": 1.2,
                "RESTRICT": 1.5,
                "FREEZE": 2.0,
            }.get(war_state, 1.0)
            _macro43_live = is_strategic_macro_live()
            f_strategic = f_strategic_shadow if _macro43_live else 1.0

            # 4. 战略层 direction_state 约束（更强力）
            dir_state = self._bridge.get_direction_state()
            if dir_state == "LONG_ONLY":
                f_bcrm_short *= 1.5  # 禁空 → 做空阻力更大
            elif dir_state == "SHORT_ONLY":
                f_bcrm_long *= 1.5  # 禁多 → 做多阻力更大
            elif _macro43_live and dir_state == "FREEZE":
                # 仅 live 模式：43 direction_state 冻结 → 全局阻力更大；
                # shadow 模式下 43 不调制入场阻力（与 war_state 因子语义一致）。
                f_strategic *= 1.5

            # 5. 调制后的阻力值（clamp [0.01, 1.0]）
            R_up_mod = max(0.01, min(1.0, R_up * f_bcrm_long * f_bdsm_long * f_strategic))
            R_down_mod = max(0.01, min(1.0, R_down * f_bcrm_short * f_bdsm_short * f_strategic))
            R_smooth_mod = max(0.01, min(1.0, R_smooth * f_strategic))
            R_refl_mod = max(0.01, min(1.0, R_refl * f_strategic))

            r_out = dict(r_out)  # 不修改原始
            r_out["R_up"] = round(R_up_mod, 6)
            r_out["R_down"] = round(R_down_mod, 6)
            r_out["R_smooth"] = round(R_smooth_mod, 6)
            r_out["R_reflexivity"] = round(R_refl_mod, 6)

            # 记录调制因子供日志
            r_out["high_order_factors"] = {
                "bcrm_dir": bcrm_dir,
                "bcrm_conf": round(bcrm_conf, 4),
                "f_bcrm_long": round(f_bcrm_long, 4),
                "f_bcrm_short": round(f_bcrm_short, 4),
                "bdsm_val": round(bdsm_val, 4),
                "f_bdsm_long": round(f_bdsm_long, 4),
                "f_bdsm_short": round(f_bdsm_short, 4),
                "war_state": war_state,
                "macro43_mode": "live" if _macro43_live else "shadow",
                "f_strategic": f_strategic,
                "f_strategic_shadow": f_strategic_shadow,
                "dir_state": dir_state,
                "R_up_raw": round(R_up, 6),
                "R_up_mod": round(R_up_mod, 6),
                "R_down_raw": round(R_down, 6),
                "R_down_mod": round(R_down_mod, 6),
            }
            try:
                from dreambuddy_evolution.execution.chain_events import emit_stage

                emit_stage(
                    "N3",
                    "pipeline.high_order_factors",
                    symbol,
                    "pass",
                    data={"high_order_factors": r_out["high_order_factors"]},
                )
            except Exception:  # noqa: BLE001 — 观测失败不影响调制
                pass

            return r_out
        except Exception as e:
            logger.debug("[FO] high_order_factors fail: %s", e)
            return r_out

    # ============ 路径发现层：多路径竞争 → 寻优 → argmin ============

    def _discover_paths(self, r_out: dict, market_data: dict, symbol: str) -> list[dict]:
        """路径发现层：收集所有候选交易路径.

        路径来源：
          1. 现有路径: L2基因库/BCRM2.0/BDSM/战略层已知的交易路径
          2. 基于现有计算新的: DeepReasoningEngine 蒙特卡洛+路径积分
          3. 自进化涌现: StrategySynthesizer 生成全新策略基因

        每个路径返回:
          {
            "path_id": str,
            "source": "l2_gene" | "bcrm" | "bdsm" | "strategic" | "deep_reasoning" | "synthesized",
            "direction": "long" | "short" | "neutral",
            "expected_return": float,  # 期望收益（年化）
            "confidence": float,       # 置信度 [0,1]
            "resistance": float,       # 预期阻力 [0,1]
            "metadata": dict,          # 路径元数据
          }
        """
        paths = []

        # ---- 1. L2 基因库路径 ----
        try:
            library = self._load_library()
            from dreambuddy_evolution.core import strategy_gene as sgs

            top_combos = sgs.top_combinations_by_ess(library, min_sample=0)
            for i, combo in enumerate(top_combos[:3]):  # 取 top-3
                resolved_dir = self._resolve_action_direction(combo.get("action_ids", []))
                ess = float(combo.get("ess", 0.5))
                paths.append(
                    {
                        "path_id": f"l2_gene_{i}",
                        "source": "l2_gene",
                        "direction": resolved_dir,
                        "expected_return": ess * 0.3,  # ESS 越高期望收益越高
                        "confidence": min(1.0, ess),
                        "resistance": 1.0 - ess,  # ESS 高 = 阻力低
                        "metadata": {
                            "combo_id": combo.get("combo_id", ""),
                            "ess": ess,
                            "n": combo.get("n", 0),
                        },
                    }
                )
        except Exception as e:
            logger.debug("[FO] l2_gene path fail: %s", e)

        # ---- 1b. RegimeGate 策略路由路径（趋势跟踪/网格） ----
        try:
            if self._regime_gate is not None:
                kline_data = market_data.get("kline_data", {})
                regime = self._regime_gate.detect_regime(kline_data)
                route = self._regime_gate.route_strategy(regime, kline_data, market_data)
                engine = route.get("engine", "")
                if engine == "trend_following":
                    # 趋势跟踪路径
                    direction = route.get("direction", "long")
                    conf = route.get("confidence", 0.5)
                    paths.append(
                        {
                            "path_id": "regime_trend",
                            "source": "trend_following",
                            "direction": direction,
                            "expected_return": conf * 0.4,
                            "confidence": conf,
                            "resistance": 1.0 - conf,
                            "metadata": {"regime": regime, "engine": "trend_following"},
                        }
                    )
                elif engine in ("v15_grid", "grid"):
                    # 网格交易路径
                    paths.append(
                        {
                            "path_id": "regime_grid",
                            "source": "grid_trading",
                            "direction": "neutral",  # 网格多空双向
                            "expected_return": 0.15,  # 网格收益稳健但不高
                            "confidence": 0.6,
                            "resistance": 0.4,
                            "metadata": {"regime": regime, "engine": "grid_trading"},
                        }
                    )
                # CRISIS → pause，不添加路径
        except Exception as e:
            logger.debug("[FO] regime_gate path fail: %s", e)

        # ---- 2. BCRM2.0 路径（技术面入场信号） ----
        try:
            if self._bridge is not None:
                bcrm_dir = self._bridge.get_bcrm_direction()
                bcrm_conf = self._bridge.get_bcrm_confidence()
                if bcrm_dir in ("long", "short"):
                    paths.append(
                        {
                            "path_id": "bcrm_technical",
                            "source": "bcrm",
                            "direction": bcrm_dir,
                            "expected_return": bcrm_conf * 0.2,
                            "confidence": bcrm_conf,
                            "resistance": 1.0 - bcrm_conf,
                            "metadata": {"bcrm_confidence": bcrm_conf},
                        }
                    )
        except Exception as e:
            logger.debug("[FO] bcrm path fail: %s", e)

        # ---- 3. BDSM 路径（基本面约束，部分代币可能不存在） ----
        try:
            if self._bridge is not None:
                bdsm_val = self._bridge.get_bdsm_valuation()
                # BDSM > 0.7 高估 → 做空路径；< 0.3 低估 → 做多路径
                if bdsm_val > 0.7:
                    paths.append(
                        {
                            "path_id": "bdsm_fundamental_short",
                            "source": "bdsm",
                            "direction": "short",
                            "expected_return": (bdsm_val - 0.5) * 0.4,
                            "confidence": (bdsm_val - 0.5) * 2,
                            "resistance": 1.0 - (bdsm_val - 0.5),
                            "metadata": {"bdsm_valuation": bdsm_val, "signal": "overvalued"},
                        }
                    )
                elif bdsm_val < 0.3:
                    paths.append(
                        {
                            "path_id": "bdsm_fundamental_long",
                            "source": "bdsm",
                            "direction": "long",
                            "expected_return": (0.5 - bdsm_val) * 0.4,
                            "confidence": (0.5 - bdsm_val) * 2,
                            "resistance": 1.0 - (0.5 - bdsm_val),
                            "metadata": {"bdsm_valuation": bdsm_val, "signal": "undervalued"},
                        }
                    )
        except Exception as e:
            logger.debug("[FO] bdsm path fail: %s", e)

        # ---- 4. 战略层路径（宏观方向过滤） ----
        try:
            if self._bridge is not None:
                dir_state = self._bridge.get_direction_state()
                war_state = self._bridge.get_war_state()
                logger.info(
                    "[PathDiscovery] bridge: war=%s dir=%s bcrm_dir='%s' bdsm=%.2f",
                    war_state,
                    dir_state,
                    self._bridge.get_bcrm_direction(),
                    self._bridge.get_bdsm_valuation(),
                )
                if not is_strategic_macro_live():
                    # 43 默认 shadow：不输出战略路径是配置预期，与 war_state 值无关；
                    # war_state/dir_state 仅影子记录，不影响入场宏观调控（权威是 40 域）。
                    logger.info(
                        "[43-shadow] strategic paths NOT emitted "
                        "(EVOLUTION_43_MACRO_MODE=shadow); "
                        "war_state=%s dir_state=%s observed-only, no entry impact",
                        war_state,
                        dir_state,
                    )
                elif war_state == "ALLOW" and dir_state in ("LONG_ONLY", "LONG_PREFER"):
                    paths.append(
                        {
                            "path_id": "strategic_macro_long",
                            "source": "strategic",
                            "direction": "long",
                            "expected_return": 0.15,
                            "confidence": 0.6,
                            "resistance": 0.4,
                            "metadata": {"war_state": war_state, "dir_state": dir_state},
                        }
                    )
                elif war_state == "ALLOW" and dir_state in ("SHORT_ONLY", "SHORT_PREFER"):
                    paths.append(
                        {
                            "path_id": "strategic_macro_short",
                            "source": "strategic",
                            "direction": "short",
                            "expected_return": 0.15,
                            "confidence": 0.6,
                            "resistance": 0.4,
                            "metadata": {"war_state": war_state, "dir_state": dir_state},
                        }
                    )
                elif war_state == "FREEZE":
                    # FREEZE 双候选竞争：short + neutral，由矛盾识别和 HJB 评分决定
                    paths.append(
                        {
                            "path_id": "strategic_freeze_defensive_short",
                            "source": "strategic",
                            "direction": "short",
                            "expected_return": -0.05,
                            "confidence": 0.55,
                            "resistance": 0.6,
                            "metadata": {
                                "war_state": war_state,
                                "dir_state": dir_state,
                                "signal": "freeze_defensive",
                            },
                        }
                    )
                    paths.append(
                        {
                            "path_id": "strategic_freeze_neutral",
                            "source": "strategic",
                            "direction": "neutral",
                            "expected_return": 0.0,
                            "confidence": 0.50,
                            "resistance": 0.4,
                            "metadata": {
                                "war_state": war_state,
                                "dir_state": dir_state,
                                "signal": "freeze_neutral",
                            },
                        }
                    )
        except Exception as e:
            logger.debug("[FO] strategic path fail: %s", e)

        # ---- 5. DeepReasoningEngine 路径（基于现有计算新的） ----
        try:
            closes_raw = market_data.get("close", [])
            if isinstance(closes_raw, (list, np.ndarray)) and len(closes_raw) >= 10:
                dr_engine = self._get_deep_reasoning()
                if dr_engine is not None:
                    price_path = np.array(closes_raw, dtype=float)
                    # P1+: 加载最新外生因子 (Cross-Attention, FAIL-OPEN)
                    exogenous_factors = self._get_latest_exogenous_factors()
                    dr_result = self._agi_enhance(
                        "enable_deep_reasoning",
                        fn=dr_engine.reason,
                        fallback=None,
                        price_path=price_path,
                        horizon=20,
                        n_paths=500,
                        exogenous_factors=exogenous_factors,
                        head_multipliers=getattr(self, "_last_head_multipliers", None),
                        r_vector=r_out,
                    )
                    if dr_result is not None:
                        forecast = dr_result.get("forecast", [])
                        min_res = float(dr_result.get("min_resistance", 0.5))
                        current_price = float(np.asarray(price_path[-1]).item())
                        _mr_path = dr_result.get("min_resistance_path")
                        # B1: shadow 记录 forecast 与最小阻力方向分歧（开关 off 也落盘）
                        # _log_dr_direction_shadow 内部已 FAIL-OPEN，无需再包 try
                        self._log_dr_direction_shadow(
                            current_price=current_price,
                            forecast_dir=EvolutionPipeline._direction_from_forecast(
                                current_price, forecast
                            ),
                            path_dir=EvolutionPipeline._direction_from_resistance_path(
                                current_price, _mr_path
                            ),
                            market_data=market_data,
                        )
                        dr_dir = EvolutionPipeline._resolve_dr_direction(
                            current_price,
                            forecast,
                            _mr_path,
                        )
                        if isinstance(forecast, (list, np.ndarray)) and len(forecast) > 0:
                            end_price = float(np.asarray(forecast[-1]).item())
                            expected_move = (end_price - current_price) / current_price
                            paths.append(
                                {
                                    "path_id": "deep_reasoning_mc",
                                    "source": "deep_reasoning",
                                    "direction": dr_dir,
                                    "expected_return": abs(expected_move),
                                    "confidence": self._confidence_from_resistance(min_res),
                                    "resistance": max(0.01, min(1.0, min_res)),
                                    "metadata": {
                                        "forecast_end": end_price,
                                        "n_paths": 500,
                                        "min_resistance": min_res,
                                        "return_basis": "horizon",
                                    },
                                }
                            )
        except Exception as e:
            logger.debug("[FO] deep_reasoning path fail: %s", e)

        # ---- 6. StrategySynthesizer 路径（自进化涌现新路径） ----
        try:
            synth = self._get_strategy_synth()
            if synth is not None and paths:
                # 用 top-1 路径作为候选基因验证
                best_existing = max(paths, key=lambda p: p["expected_return"])
                # 从 L2 基因库路径提取真实 action_ids
                candidate_action_ids = []
                if best_existing["source"] == "l2_gene":
                    combo_meta = best_existing.get("metadata", {})
                    combo_id = combo_meta.get("combo_id", "")
                    # 从 library 查找 combo 的 action_ids
                    library = self._load_library()
                    for cb in library.get("combinations", []):
                        if cb.get("combo_id") == combo_id:
                            candidate_action_ids = cb.get("action_ids", [])
                            break
                if not candidate_action_ids:
                    candidate_action_ids = ["CD-DONCHIAN-20-BREAK", "AC-LONG-3SL-6TP-H1"]
                synth_result = self._agi_enhance(
                    "enable_strategy_synthesizer",
                    fn=synth.validate_and_integrate,
                    fallback=None,
                    candidate={"action_ids": candidate_action_ids},
                    price_data=(
                        np.array(market_data.get("close", [100.0]), dtype=float)
                        if isinstance(market_data.get("close"), list)
                        else None
                    ),
                    top_gene_sharpe=best_existing.get("confidence", 1.0),
                )
                if synth_result and synth_result.get("integrated"):
                    paths.append(
                        {
                            "path_id": "synthesized_new_gene",
                            "source": "synthesized",
                            "direction": best_existing["direction"],
                            "expected_return": best_existing["expected_return"] * 0.5,  # 冷启动折扣
                            "confidence": 0.3,  # 冷启动低置信度
                            "resistance": 0.8,  # 新路径高阻力（未验证）
                            "metadata": {
                                "gene_id": synth_result.get("gene_id", ""),
                                "cold_start_position": synth_result.get(
                                    "cold_start_position", 0.05
                                ),
                            },
                        }
                    )
        except Exception as e:
            logger.debug("[FO] synthesized path fail: %s", e)

        return paths

    def _select_optimal_path_debug(self, paths: list[dict], symbol: str) -> None:
        """调试日志：打印所有发现的路径。"""
        try:
            _sources = [f"{p.get('source','?')}:{p.get('direction','?')}" for p in paths]
            logger.info(
                "[PathDiscovery] %s 发现 %d 条路径: %s", symbol, len(paths), ", ".join(_sources)
            )
        except Exception as e:
            logger.debug("[FO] 路径调试日志 fail: %s", e)

    def _select_optimal_path(
        self,
        paths: list[dict],
        r_out: dict,
        market_data: dict | None = None,
        symbol: str | None = None,
        persist: bool = True,
    ) -> dict:
        """路径寻优：多路径竞争 → 选最优路径.

        评分公式（v3.0 扩展）：
          base_score = expected_return × confidence × (1 - resistance)
          hjb_adjust = × ((1 - w) + w × v_adjust)        # w=0.70（enable_hjb_dominant=True）或 0.30
          contradiction_adjust = × (1 + 0.2 × strength)  # 对齐主要矛盾加分
                                   × (1 - 0.3 × strength)  # 逆向减分
          continuation_adjust = × (0.8 + 0.4 × cont)      # 趋势延续性增强

        统计验证：
          - 最优路径 score 必须超过阈值 0.05（否则 WAIT）
          - 最优路径与次优路径 score 差距 < 0.02 → 低确信度 → 降仓

        返回:
          {
            "optimal_path": dict | None,
            "all_paths": list[dict],
            "path_scores": list[dict],
            "statistical_validation": dict,
            "hjb_policy": dict | None,
            "primary_contradiction": dict | None,  # Phase 3.4 新增
          }
        """
        if not paths:
            return {
                "optimal_path": None,
                "all_paths": [],
                "path_scores": [],
                "statistical_validation": {"validated": False, "reason": "no_paths"},
                "hjb_policy": None,
                "primary_contradiction": None,
                "dimension_predictions": {},
                "exogenous_pc": None,
                "structural_break": None,
                "shift_result": None,
                "elastic_result": None,
            }

        # 入口口径归一：直接调用方（如 PathLayer 之外的工具）可能只给 closes
        _normalize_close_key(market_data)

        # 调试日志：打印所有发现的路径
        try:
            _sources = [f"{p.get('source','?')}:{p.get('direction','?')}" for p in paths]
            logger.info("[PathDiscovery] 发现 %d 条路径: %s", len(paths), ", ".join(_sources))
        except Exception as e:
            logger.debug("[FO] 路径调试日志 fail: %s", e)

        # === Phase 3.4: 主要矛盾识别（开关 + FAIL-OPEN）— 先于 HJB ===
        primary_contradiction = None
        w6_status = None
        self_vote_shadow = None
        self._last_dimension_predictions = {}
        try:
            from dreambuddy_evolution.agi_config import get_switch

            # T4（SPEC-各维度矛盾计算重建 §3）：维度力量评估 v2.0
            # 影子期只记录日志，不参与决策；放量后作为主矛盾裁决输入
            if get_switch("enable_dimension_force_v2", False):
                try:
                    from dreambuddy_evolution.core.dimension_force_evaluator import (
                        DimensionForceEvaluator,
                    )

                    _dfe = getattr(self, "_dimension_force_evaluator", None)
                    if _dfe is None:
                        _dfe = DimensionForceEvaluator()
                        self._dimension_force_evaluator = _dfe
                    # P0: D3 由路径发现的技术面结果派生，不再恒 neutral
                    _d3 = _dfe.derive_d3_from_paths(paths)
                    self._last_dimension_forces = _dfe.evaluate(d3=_d3)
                    logger.info("%s", _dfe.format_log(self._last_dimension_forces))
                    # P1 双源交叉校验（本地基本面模块 sentiment vs 主源 z-score）
                    # 影子期输出两源对比，观察收敛性；FAIL-OPEN 不影响主流程
                    try:
                        _xcheck = _dfe.cross_check_fundamental(self._last_dimension_forces)
                        logger.info("%s", _dfe.format_cross_check_log(_xcheck))
                    except Exception as _xc_e:  # FAIL-OPEN
                        logger.debug("[DimensionForce] cross_check fail: %s", _xc_e)
                except Exception as _dfe_e:  # FAIL-OPEN
                    logger.debug("[DimensionForce] evaluate fail: %s", _dfe_e)
                    self._last_dimension_forces = {}
            if get_switch("enable_contradiction_identifier", True):
                from dreambuddy_evolution.core.contradiction_identifier import (
                    PrimaryContradictionIdentifier,
                )

                # S4 修复（SPEC-双链路可观测性与状态同步修复 §2.3）：
                # 缓存识别器实例，样本跨周期积累。此前每周期新建实例，
                # 样本数恒为 1（<100 不触发落盘阈值），W6 学习样本从未持久化。
                identifier = getattr(self, "_contradiction_identifier", None)
                if identifier is None:
                    identifier = PrimaryContradictionIdentifier()
                    self._contradiction_identifier = identifier
                # Fix 3: 按维度独立取权重，传入 dict 供 identify 按维度调制
                _wfs = getattr(self, "_contradiction_weight_factors", {})
                primary_contradiction = identifier.identify(
                    paths,
                    market_data or {},
                    r_out,
                    weight_factor=_wfs,
                    causal_engine=self._get_causal_engine(),
                    meta_cognition_gate=self._get_meta_cognition_gate(),
                    # T5 实盘接入：维度力量参与主矛盾裁决（影子期数据已验证非空）
                    dimension_forces=getattr(self, "_last_dimension_forces", {}) or {},
                )
                # B-01: C→D 影子映射（只附加 shadow 字段，不改变 production dimension）
                try:
                    from dreambuddy_evolution.core.cd_mapping import attach_shadow

                    attach_shadow(
                        primary_contradiction,
                        enabled=get_switch("enable_cd_shadow", False),
                    )
                except Exception as _cd_e:  # noqa: BLE001 — 影子层 FAIL-OPEN
                    logger.debug("[FO][CDShadow] fail: %s", _cd_e)
                # B-05: W6 样本链路状态监控（只读；默认关闭）
                if get_switch("enable_w6_monitor", False):
                    try:
                        w6_status = identifier.w6_status()
                    except Exception as _w6_e:  # noqa: BLE001
                        logger.debug("[FO][W6Monitor] fail: %s", _w6_e)
                # 方向3: 从 paths 提取每维度方向预测，供 ReverseDeriver 逆向推导
                try:
                    from dreambuddy_evolution.engines.reverse_derivation_integration import (
                        extract_dimension_predictions,
                    )

                    self._last_dimension_predictions = extract_dimension_predictions(paths)
                except Exception as _e:
                    logger.debug("[FO] extract_dimension_predictions fail: %s", _e)
                    self._last_dimension_predictions = {}
                # S2 修复（SPEC-双链路可观测性与状态同步修复 §2.2）：
                # 主矛盾识别结果每周期输出 INFO 日志，恢复链路一可观测性
                if primary_contradiction is not None:
                    logger.info(
                        "[Contradiction] dim=%s dir=%s strength=%.3f tf=%s",
                        primary_contradiction.get("dimension"),
                        primary_contradiction.get("direction"),
                        float(primary_contradiction.get("strength", 0.0) or 0.0),
                        primary_contradiction.get("timeframe", "?"),
                    )
        except Exception as e:  # noqa: BLE001  HC-AGI-18
            logger.debug("[FO-AGI-Pipeline][Contradiction] fail: %s", e)

        # B-04: 事件主矛盾 shadow（只记录诊断，不改变裁决）
        event_contradiction_shadow = None
        try:
            from dreambuddy_evolution.agi_config import get_switch as _gs_event
            from dreambuddy_evolution.core.event_contradiction_shadow import (
                compute_event_contradiction_shadow,
            )

            event_contradiction_shadow = compute_event_contradiction_shadow(
                market_data or {},
                enabled=_gs_event("enable_event_contradiction_shadow", False),
            )
        except Exception as _ec_e:  # noqa: BLE001 — 影子层 FAIL-OPEN
            logger.debug("[FO][EventContradictionShadow] fail: %s", _ec_e)

        # B-08: 自票上限 / 独立矛盾证据 shadow（只读诊断）
        try:
            from dreambuddy_evolution.agi_config import get_switch as _gs_sv
            from dreambuddy_evolution.core.self_vote_guard import (
                compute_self_vote_shadow,
            )

            self_vote_shadow = compute_self_vote_shadow(
                paths,
                primary_contradiction=primary_contradiction,
                enabled=_gs_sv("enable_self_vote_shadow", False),
                audit_path=os.environ.get("SELF_VOTE_AUDIT_PATH"),
            )
        except Exception as _sv_e:  # noqa: BLE001 — 影子层 FAIL-OPEN
            logger.debug("[FO][SelfVoteShadow] fail: %s", _sv_e)

        # === Phase 3.2: TrendContinuationScorer 接入 — 填充 continuation_score ===
        try:
            from dreambuddy_evolution.agi_config import get_switch as _gs

            if _gs("enable_trend_continuation", True) and market_data:
                from dreambuddy_evolution.core.trend_continuation import (
                    TrendContinuationScorer,
                )

                _tcs = TrendContinuationScorer()
                for _p in paths:
                    if "continuation_score" not in _p:
                        _dir = _p.get("direction", "long")
                        _ts = _tcs.score(market_data, _dir)
                        _p["continuation_score"] = _ts.get("continuation_score", 0.5)
                        _p.setdefault("cause_score", _ts.get("cause_score", 0.5))
                        _p.setdefault("effort_result", _ts.get("effort_result", 0.5))
        except Exception as _e:  # noqa: BLE001  HC-AGI-20
            logger.debug("[FO-AGI-Pipeline][TrendCont] fail: %s", _e)

        # === Phase 1: 外生力量度量增强 primary_contradiction ===
        _exogenous_pc = None
        try:
            _eval = self._get_exogenous_evaluator()
            if _eval is not None and market_data:
                # 从 19-DAL 注入真实外生数据（不覆盖已有字段）
                _bridge = self._get_exogenous_bridge()
                if _bridge is not None:
                    try:
                        _exo = _bridge.fetch()
                        for _k, _v in _exo.items():
                            market_data.setdefault(_k, _v)
                    except Exception as _be:
                        logger.debug("[FO-Phase1][ExogenousBridge] fetch fail: %s", _be)
                _exogenous_pc = _eval.get_primary_contradiction(market_data)
                if _exogenous_pc is not None:
                    # 外生度量优先：替换或增强原有矛盾识别
                    primary_contradiction = _exogenous_pc
        except Exception as _e:  # noqa: BLE001
            logger.debug("[FO-Phase1][Exogenous] fail: %s", _e)

        # === Phase 2: 结构断裂检测 + 矛盾转化积累 ===
        try:
            _sbd = self._get_structural_break_detector()
            if _sbd is not None and market_data:
                _price_key = "_last_price"
                _prices = market_data.get("close") or market_data.get("kline_close")
                if _prices is not None:
                    import numpy as _np

                    _price_arr = (
                        _np.asarray(_prices, dtype=float)
                        if isinstance(_prices, list)
                        else _np.array([float(_prices)])
                    )
                    self._last_structural_break = _sbd.detect_all(_price_arr)
        except Exception as _e:  # noqa: BLE001
            logger.debug("[FO-Phase2][StructBreak] fail: %s", _e)

        try:
            _acc = self._get_shift_accumulator()
            if _acc is not None and primary_contradiction is not None:
                # 记录当前矛盾矩阵快照
                _all_evals = primary_contradiction.get("all_contradictions", {})
                _flat = []
                for _dim, _tfs in _all_evals.items():
                    for _tf, _val in _tfs.items():
                        _flat.append(
                            {
                                "dimension": _dim,
                                "timeframe": _tf,
                                "direction": (
                                    "bull"
                                    if _val > 0.55
                                    else ("bear" if _val < 0.45 else "neutral")
                                ),
                                "normalized_strength": _val,
                            }
                        )
                if _flat:
                    _acc.record(_flat)
                    self._last_shift_result = _acc.detect_shift(
                        self._last_structural_break,
                        degraded_mode=getattr(self, "_last_cv_degraded_mode", None),
                        persist=persist,
                    )
        except Exception as _e:  # noqa: BLE001
            logger.debug("[FO-Phase2][ShiftAcc] fail: %s", _e)

        # === Phase 2.5: 交叉验证层 (矛盾Transformer §5.1) — FAIL-OPEN ===
        cv_result = {
            "confidence_mult": 1.0,
            "shift_signal": False,
            "head_adjustment": {},
            "quality_change": {},
            "granger_reestimate_trigger": False,
        }
        try:
            from dreambuddy_evolution.agi_config import get_switch as _gs_cv

            if _gs_cv("enable_cross_validation_gate", False) and primary_contradiction is not None:
                from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

                # A_dim (现在主矛盾): identifier C 维度 + 3 维映射 + attention shadow
                _a_dim_c = primary_contradiction.get("dimension") or primary_contradiction.get(
                    "primary_dimension"
                )
                _a_strength = float(primary_contradiction.get("strength", 0.0))
                _attention_shadow = None
                _a_dim8 = None
                try:
                    from dreambuddy_evolution.core.attention_shadow import (
                        compute_a_dim_shadow,
                        resolve_production_a_dim,
                    )
                    from dreambuddy_evolution.core.dimension_mapping import c_dim_to_three

                    _a_dim_identifier_3 = c_dim_to_three(_a_dim_c)
                    _attention_shadow = compute_a_dim_shadow(primary_contradiction)
                    # #3: 优先 factor_level（有判别力），可经 enable_a_dim_factor_level 回滚 head-sum
                    _a_dim, _a_dim_source = resolve_production_a_dim(
                        _attention_shadow,
                        identifier_3=(
                            _a_dim_identifier_3 if _gs_cv("enable_a_dim_c_to_3", False) else None
                        ),
                        legacy=_a_dim_c,
                        attention_enabled=_gs_cv("enable_attention_a_dim", False),
                        factor_level_enabled=_gs_cv("enable_a_dim_factor_level", True),
                    )
                    logger.debug("[FO][a_dim] source=%s a_dim=%s", _a_dim_source, _a_dim)
                    # P0: 8 维影子通道（不改变 3 维生产 a_dim）
                    _a_dim8 = (_attention_shadow.get("dim8") or {}).get("A_dim8")
                except Exception as _att_e:  # noqa: BLE001 — 影子层 FAIL-OPEN
                    _attention_shadow = None
                    _a_dim = _a_dim_c
                    logger.debug("[FO][AttentionShadow] fail: %s", _att_e)

                # G_dim (过去主矛盾): Granger 因果检验, 从价格序列派生 3 维度因子
                _g_dim = None
                _g_conf = 0.0
                # 观测：G 侧供给状态（no_price_series / short_history /
                # no_significant_granger / ok），用于区分"降级"与"链路故障"
                _g_status = "switch_off"
                _g_min_p = None
                try:
                    if _gs_cv("enable_granger_pipeline", False):
                        from dreambuddy_evolution.core.granger_pipeline_adapter import (
                            GrangerPipelineAdapter,
                        )

                        _gpa = GrangerPipelineAdapter()
                        # 从价格序列派生因子 + 计算对数收益率
                        _closes = market_data.get("close") if market_data else None
                        if (
                            _closes is not None
                            and isinstance(_closes, (list, np.ndarray))
                            and len(_closes) >= 30
                        ):
                            _g_status = "short_history" if len(_closes) < 120 else "ok"
                            import numpy as _np_cv

                            _price = _np_cv.asarray(_closes, dtype=float)
                            _log_ret = (
                                _np_cv.diff(_np_cv.log(_price))
                                if len(_price) > 1
                                else _np_cv.array([])
                            )
                            _ret = _np_cv.diff(_price) / _np_cv.maximum(
                                _np_cv.abs(_price[:-1]), 1e-12
                            )
                            # 3 维度因子: 技术(动量) / 基本面(均值回归偏离) / 宏观(波动率)
                            _ma20 = _np_cv.convolve(_price, _np_cv.ones(20) / 20, mode="same")
                            _vol20 = _np_cv.array(
                                [
                                    _np_cv.std(_ret[max(0, i - 20) : i + 1]) if i >= 5 else 0.02
                                    for i in range(len(_ret))
                                ]
                            )
                            _factors_by_dim = {
                                "technical": _ret,
                                "fundamental": (
                                    (_price - _ma20)[:-1] if len(_price) > 1 else _np_cv.array([])
                                ),
                                "macro": _vol20,
                            }
                            _gr = _gpa.evaluate(_factors_by_dim, _log_ret)
                            _g_dim = _gr.get("G_dim")
                            _g_conf = _gr.get("G_confidence", 0.0)
                            _pvals = _gr.get("p_values") or {}
                            if _pvals:
                                _g_min_p = round(float(min(_pvals.values())), 6)
                            if _g_dim is None:
                                _g_status = "no_significant_granger"
                            else:
                                _g_status = "ok"
                        else:
                            _g_status = "no_price_series"
                except Exception as e:
                    _g_status = "error"
                    logger.debug("[FO] Granger 降级 fail: %s", e)  # FAIL-OPEN: 失败则降级

                # structural_break: 复用 Phase 2 结果
                _sb = getattr(self, "_last_structural_break", None)

                # 状态持久化：门禁实例缓存到 self。此前每周期新建实例，
                # divergence_count / SPRT / 冷却期全部归零，导致 persistence_threshold
                # 永不达成、质变判定与 head_multipliers 累积失效。
                _gate = getattr(self, "_cross_validation_gate", None)
                if _gate is None:
                    _gate = CrossValidationGate(
                        persistence_threshold=getattr(self, "_cv_persistence_threshold", 5),
                        structural_break_threshold=getattr(
                            self, "_cv_structural_break_threshold", 1.0
                        ),
                        enable_head_multipliers_mean_reversion=True,
                        # P1: 状态跨重启持久化；state_root 提供回放/测试隔离路径。
                        state_path=str(self.state_root / "cv_gate_state.json"),
                    )
                    self._cross_validation_gate = _gate
                cv_result = _gate.compare(
                    G_dim=_g_dim,
                    G_conf=_g_conf,
                    A_dim=_a_dim,
                    A_strength=_a_strength,
                    structural_break=_sb,
                    A_dim8=_a_dim8,
                    symbol=symbol,
                    persist=persist,
                )
                # 供给诊断：G 侧状态（区分正常降级与数据/统计不足）
                cv_result["g_dim_status"] = _g_status
                cv_result["g_min_p"] = _g_min_p
                # 供下一轮质变日志记录降级状态（P0 审计字段）
                self._last_cv_degraded_mode = cv_result.get("degraded_mode")

                # B-03: A_dim 双链路 shadow 诊断（不改变 gate 结果）
                if _attention_shadow is not None:
                    _attention_shadow["gate_a_dim"] = _a_dim
                    cv_result["attention_shadow"] = _attention_shadow

                # 质变事件 → 认知记录 (FAIL-OPEN)
                # quality_change 可能是 bool 或 dict，兼容两种格式
                _qc = cv_result.get("quality_change", False)
                _qc_detected = _qc if isinstance(_qc, bool) else _qc.get("detected", False)
                if _qc_detected:
                    try:
                        from dreambuddy_evolution.adapters.cognitive_bridge import CognitiveBridge

                        CognitiveBridge().record_quality_change(cv_result["quality_change"])
                    except Exception as e:
                        logger.debug("[FO] 质变认知记录 fail: %s", e)

                # 保存 head_multipliers 供下一轮路径发现传入 NeuralSDE (跨轮传递)
                try:
                    if _gs_cv("enable_head_multipliers_adjustment", False):
                        self._last_head_multipliers = _gate.head_adjustment_to_array(
                            cv_result.get("head_adjustment", {})
                        )
                except Exception:
                    self._last_head_multipliers = None

                # 质变事件 → 触发基因创新 (FTCEvolutionBridge.run_gene_innovation)
                if _qc_detected and _gs_cv("enable_gene_innovation", False):
                    try:
                        # 构建 FTCEvolutionBridge（复用现有 orchestrator/gene_root）
                        _bridge = self._get_ftc_evolution_bridge()
                        if _bridge is not None:
                            _shift = getattr(self, "_last_shift_result", None)
                            _bridge.run_gene_innovation(
                                ripple_signals=None,
                                reflection_insights=None,
                                ftc_ess_convergence=bool(
                                    _shift and _shift.get("shift_detected", False)
                                ),
                                knowledge_alignments=None,
                            )
                    except Exception as _e:
                        logger.debug("[FO-Phase2.5][GeneInnovation] fail: %s", _e)
                # S3 修复（SPEC-双链路可观测性与状态同步修复 §2.4）：
                # 交叉验证门禁周期性心跳日志（每 50 周期 1 条），确认双链路交汇在工作
                try:
                    self._cv_heartbeat_count = getattr(self, "_cv_heartbeat_count", 0) + 1
                    if self._cv_heartbeat_count % 50 == 0:
                        logger.info(
                            "[CrossValidation] heartbeat #%d G_dim=%s A_dim=%s conf_mult=%.2f shift=%s div=%d g=%s",
                            self._cv_heartbeat_count,
                            _g_dim,
                            _a_dim,
                            float(cv_result.get("confidence_mult", 1.0)),
                            bool(cv_result.get("shift_signal", False)),
                            int(cv_result.get("divergence_count", 0) or 0),
                            _g_status,
                        )
                except Exception as _hb_e:
                    logger.debug("[FO-Phase2.5][CV heartbeat] fail: %s", _hb_e)
        except Exception as _e:  # noqa: BLE001
            logger.debug("[FO-Phase2.5][CrossValidation] fail: %s", _e)
            cv_result = {
                "confidence_mult": 1.0,
                "shift_signal": False,
                "head_adjustment": {},
                "quality_change": {},
                "granger_reestimate_trigger": False,
            }

        # === Phase 3: 弹性约束 → 仓位倍数调整 ===
        try:
            _elastic = self._get_elastic_resolver()
            if _elastic is not None and primary_contradiction is not None:
                _all_evals = primary_contradiction.get("all_contradictions", {})
                # 找力量最强的两个矛盾
                _candidates = []
                for _dim, _tfs in _all_evals.items():
                    for _tf, _val in _tfs.items():
                        _candidates.append(
                            {
                                "dimension": _dim,
                                "timeframe": _tf,
                                "direction": primary_contradiction.get("direction", "neutral"),
                                "strength": abs(_val - 0.5) * 2.0,
                            }
                        )
                if len(_candidates) >= 2:
                    # §15 层级加权排序：tier_bonus 加权
                    TIER_WEIGHT = {"short": 0.2, "medium": 0.3, "long": 0.5}
                    _candidates.sort(
                        key=lambda c: c["strength"] + TIER_WEIGHT.get(c["timeframe"], 0.2) * 0.3,
                        reverse=True,
                    )
                    # §20 分层弹性约束：传入 timeframe
                    self._last_elastic_result = _elastic.resolve(
                        _candidates[0],
                        _candidates[1],
                        primary_tf=_candidates[0].get("timeframe", "medium"),
                        secondary_tf=_candidates[1].get("timeframe", "medium"),
                    )
        except Exception as _e:  # noqa: BLE001
            logger.debug("[FO-Phase3][Elastic] fail: %s", _e)

        # === HJB 值函数增强（矛盾调制传入）— 在矛盾识别之后 ===
        hjb_policy = None
        reflexivity_fuel = None  # 初始化，确保开关关闭时返回语句可访问
        try:
            from dreambuddy_evolution.agi_config import get_switch

            if get_switch("enable_hjb_solver", True):
                from dreambuddy_evolution.core.hjb_solver import HJBPathSolver

                start_price = float(r_out.get("_last_price", 100.0))
                vol = float(r_out.get("_last_vol", 0.02))
                solver = HJBPathSolver()

                # §14 反身性燃料偏移：从 ReflexivityMonitor 构造 fuel dict
                reflexivity_fuel = None
                try:
                    refl_monitor = self._get_reflexivity_monitor()
                    if refl_monitor is not None:
                        refl_result = refl_monitor.check_self_influence()
                        # 兼容两种字段名
                        detected = refl_result.get(
                            "self_influence_detected", refl_result.get("detected", False)
                        )
                        lambda_val = float(
                            refl_result.get("influence_coefficient", refl_result.get("lambda", 0.0))
                        )
                        if detected and lambda_val > 0.02:
                            reflexivity_fuel = {
                                "type": "leverage",  # P1 先行：默认杠杆型
                                "intensity": min(1.0, lambda_val),
                            }
                except Exception:
                    reflexivity_fuel = None  # FAIL-OPEN

                # §18 质变驱动路径切换：从 ContradictionShiftAccumulator 构造 shift_points
                shift_points = None
                try:
                    shift_acc = getattr(self, "_shift_accumulator", None)
                    if shift_acc is not None:
                        shift_result = getattr(shift_acc, "_last_shift_result", None)
                        if shift_result is not None and shift_result.get("shift_detected", False):
                            t_shift = int(shift_result.get("shift_time", 0))
                            new_primary = shift_result.get("new_primary")
                            if new_primary is not None:
                                shift_points = [(t_shift, new_primary)]
                except Exception:
                    shift_points = None  # FAIL-OPEN

                hjb_policy = solver.solve(
                    start_price=start_price,
                    horizon=20,
                    volatility=vol,
                    r_vector=r_out,
                    primary_contradiction=primary_contradiction,
                    reflexivity_fuel=reflexivity_fuel,
                    shift_points=shift_points,
                )
        except Exception as e:  # noqa: BLE001
            logger.debug("[FO-AGI-Pipeline][HJB] fail: %s", e)

        # === §19 认知函数：价格信息流更新认知状态 ===
        cognition_result = None
        try:
            # 直接使用 CognitiveFunction（不依赖 enable_reflexivity_monitor 开关）
            if not hasattr(self, "_cognitive_fn"):
                from dreambuddy_evolution.core.cognitive_function import CognitiveFunction

                self._cognitive_fn = CognitiveFunction()
            if self._cognitive_fn is not None:
                last_price = float(r_out.get("_last_price", 100.0))
                # 从 r_out 中提取前收盘价作为 prev_price
                _closes = r_out.get("close") or r_out.get("kline_close") or r_out.get("closes")
                prev_price = last_price
                if _closes is not None:
                    if isinstance(_closes, (list, tuple)) and len(_closes) >= 2:
                        prev_price = float(_closes[-2])
                    elif isinstance(_closes, (int, float)):
                        prev_price = float(_closes)
                # 价格信号: 涨→>0.5 利多, 跌→<0.5 利空
                if prev_price > 1e-6:
                    price_signal = 0.5 + min(0.5, max(-0.5, (last_price - prev_price) / prev_price))
                else:
                    price_signal = 0.5
                info_signals = [  # noqa: F841 — 预留多信号融合
                    {"type": "price", "signal": price_signal, "weight": 1.0}
                ]
                _prev_belief = self._cognitive_fn.get_cognition()
                _new_belief = self._cognitive_fn.update(price_signal, 1.0)
                cognition_result = {
                    "cognition": _new_belief,
                    "cognition_delta": _new_belief - _prev_belief,
                    "reflexivity_loop_active": True,
                }
        except Exception:
            cognition_result = None  # FAIL-OPEN

        # 计算评分（v3.0 扩展：HJB + 矛盾强度 + 趋势延续性）
        paths = self._normalize_path_returns(paths)
        scored = []
        for p in paths:
            score = (
                float(p["expected_return"])
                * float(p["confidence"])
                * (1.0 - float(p["resistance"]))
            )
            # HJB 增强: 值函数 V(start,0) 调整 score
            # 默认 30% 权重; enable_hjb_dominant=True 时 70% 权重
            if hjb_policy is not None:
                v_adjust = max(0.0, 1.0 - hjb_policy["total_cost"])
                hjb_weight = 0.70 if get_switch("enable_hjb_dominant", False) else 0.30
                score = score * ((1.0 - hjb_weight) + hjb_weight * v_adjust)

            # 矛盾强度增强: 对齐主要矛盾 → 加分, 逆向 → 减分
            if primary_contradiction is not None:
                pc_dir = primary_contradiction.get("direction", "neutral")
                pc_strength = float(primary_contradiction.get("strength", 0.0))
                if p.get("direction") == pc_dir and pc_dir != "neutral":
                    score = score * (1.0 + 0.2 * pc_strength)  # 对齐加分
                elif p.get("direction") != "neutral" and p.get("direction") != pc_dir:
                    score = score * (1.0 - 0.3 * pc_strength)  # 逆向减分

            # 交叉验证层 confidence_mult: 双链路一致→加分, 分歧→减分 (§5.1)
            _cv_mult = float(cv_result.get("confidence_mult", 1.0))
            if _cv_mult != 1.0:
                score = score * _cv_mult

            # 趋势延续性增强: 延续性高 → 加分
            cont = float(p.get("continuation_score", 0.5))  # HC-AGI-20: 缺失取 0.5
            score = score * (0.8 + 0.4 * cont)

            scored.append({**p, "score": round(score, 6)})

        # 按评分降序（argmax 作为 shadow 回退）
        scored.sort(key=lambda x: x["score"], reverse=True)

        argmax_best = scored[0]
        second = scored[1] if len(scored) > 1 else None

        # DEC-12 / T11: 成对矛盾对抗选择主导路径；argmax 仅作 shadow 回退。
        # DominanceResolver 用 Copeland 成对支配（对齐主要矛盾 0.45 + 强度 0.30 +
        # 延续性 0.15 + 置信度 0.10）选出主导者，避免纯 argmax 被单维度高分劫持。
        best = argmax_best  # 默认 argmax 回退
        dominance_shadow = None
        try:
            from dreambuddy_evolution.agi_config import get_switch as _gs_dom
            from dreambuddy_evolution.core.dominance_resolver import (
                resolve as _resolve_dominance,
            )

            if _gs_dom("enable_pairwise_dominance", True):
                _dom_result = _resolve_dominance(
                    scored,
                    primary_contradiction=primary_contradiction,
                    production_path_id=argmax_best.get("path_id"),
                )
                if _dom_result and _dom_result.get("dominant_path_id"):
                    _dom_id = str(_dom_result["dominant_path_id"])
                    _dom_path = next((p for p in scored if str(p.get("path_id")) == _dom_id), None)
                    if _dom_path is not None:
                        best = _dom_path
                        dominance_shadow = {
                            **_dom_result,
                            "shadow_only": False,
                            "applied": True,
                            "argmax_path_id": argmax_best.get("path_id"),
                            "agreement": str(argmax_best.get("path_id")) == _dom_id,
                        }
            # 若未启用 pairwise 或解析失败，保留 shadow 诊断（不改变 best=argmax）
            if dominance_shadow is None:
                from dreambuddy_evolution.core.dominance_resolver import resolve_shadow

                dominance_shadow = resolve_shadow(
                    scored,
                    primary_contradiction=primary_contradiction,
                    production_path_id=argmax_best.get("path_id"),
                    enabled=get_switch("enable_dominance_shadow", False),
                )
        except Exception as _dom_e:  # noqa: BLE001 — 成对支配 FAIL-OPEN → argmax 回退
            logger.debug("[FO-T11] pairwise dominance fail, fallback to argmax: %s", _dom_e)

        # D3: shadow 审计落盘，为 promote/回滚提供证据链
        self._log_dominance_shadow(dominance_shadow, market_data)

        # 统计验证
        # P3 修复（主矛盾→实质交易影响链路）：验证阈值与交叉验证乘数联动。
        # 分歧期间（conf_mult < 1.0）得分已被压低 ×conf_mult，若阈值不变则
        # 得分贴近阈值的路径仍会开仓；此处阈值按 1/conf_mult 上浮补偿，
        # 使分歧期间开仓标准实际收紧。一致期间（conf_mult ≥ 1.0）保持原阈值。
        _cv_mult_v = float(cv_result.get("confidence_mult", 1.0))
        _ret_scale = self._path_return_scale()
        _validate_threshold = (
            0.05 * _ret_scale / _cv_mult_v if 0.0 < _cv_mult_v < 1.0 else 0.05 * _ret_scale
        )
        validated = best["score"] > _validate_threshold
        low_conviction = (
            second is not None and (best["score"] - second["score"]) < 0.02 * _ret_scale
        )

        # Phase 3.5: 存储识别结果供 get_feedback() 回流使用
        self._last_primary_contradiction = primary_contradiction
        self._last_cross_validation = cv_result

        return {
            "optimal_path": best if validated else None,
            "all_paths": scored,
            "path_scores": [
                {
                    "path_id": p["path_id"],
                    "source": p["source"],
                    "direction": p["direction"],
                    "score": p["score"],
                }
                for p in scored
            ],
            "statistical_validation": {
                "validated": validated,
                "best_score": best["score"],
                "second_score": second["score"] if second else 0.0,
                "score_gap": best["score"] - (second["score"] if second else 0.0),
                "low_conviction": low_conviction,
                "reason": "validated" if validated else "score_below_threshold",
            },
            "hjb_policy": (
                {
                    "total_cost": hjb_policy["total_cost"],
                    "converged": hjb_policy["converged"],
                    "backend": hjb_policy["backend"],
                }
                if hjb_policy is not None
                else None
            ),
            "primary_contradiction": primary_contradiction,
            # 方向3: 每维度方向预测，供 ReverseDeriver 逆向推导
            "dimension_predictions": self._last_dimension_predictions,
            # Phase 1-3 新增返回字段
            "exogenous_pc": _exogenous_pc,
            "structural_break": self._last_structural_break,
            "shift_result": self._last_shift_result,
            "elastic_result": self._last_elastic_result,
            # §14+§19 新增：反身性燃料+认知函数
            "reflexivity_fuel": reflexivity_fuel,
            "cognition_result": cognition_result,
            # §5.1 交叉验证层输出
            "cross_validation": cv_result,
            # B-02: 成对支配 shadow 诊断
            "dominance_shadow": dominance_shadow,
            # B-04: 事件主矛盾 shadow 诊断
            "event_contradiction_shadow": event_contradiction_shadow,
            # B-05: W6 样本链路状态（只读）
            "w6_status": w6_status,
            # B-08: 自票上限 / 独立证据 shadow 诊断
            "self_vote_shadow": self_vote_shadow,
        }

    def _load_library(self):
        if self._library is None:
            from dreambuddy_evolution.core import strategy_gene as sgs

            self._library = sgs.load_gene_library(self.gene_root)
        return self._library

    def _path_return_scale(self) -> float:
        """P1-c 收益尺度：legacy=1.0；horizon=决策 horizon 小时 / 8760."""
        if os.getenv("EVOLUTION_PATH_RETURN_MODE", "legacy").lower() != "horizon":
            return 1.0
        horizon_h = float(os.getenv("EVOLUTION_DECISION_HORIZON", "20"))
        return max(horizon_h, 1.0) / 8760.0

    def _normalize_path_returns(self, paths: list[dict]) -> list[dict]:
        """P1-c：把年化 expected_return 统一到决策 horizon；neutral 不参与方向竞争.

        - annualized（l2_gene/trend/grid/bcrm/bdsm/strategic/synthesized）→ × H/8760
        - horizon（deep_reasoning）→ 保持不变
        - neutral/both → expected_return=0（当前 action 无法表达市场中性，避免 neutral 锁死 WAIT）
        """
        if os.getenv("EVOLUTION_PATH_RETURN_MODE", "legacy").lower() != "horizon":
            return paths
        scale = self._path_return_scale()
        for p in paths:
            md = p.setdefault("metadata", {})
            basis = str(md.get("return_basis", "annualized"))
            if str(p.get("direction", "")).lower() in ("neutral", "both", "wait"):
                p["expected_return"] = 0.0
            elif basis == "annualized":
                p["expected_return"] = float(p.get("expected_return", 0.0)) * scale
            md["return_basis"] = basis
            md["return_mode"] = "horizon"
        return paths

    def _resolve_action_direction(self, action_ids: list[str]) -> str:
        """从 action gene 解析方向 (long/short/both/neutral)."""
        try:
            act_dir = self.gene_root / "strategy_genes" / "actions"
            directions = []
            for aid in action_ids:
                f = act_dir / f"{aid}.json"
                if f.exists():
                    g = json.loads(f.read_text(encoding="utf-8"))
                    d = g.get("direction", "neutral")
                    if d != "both":
                        directions.append(d)
            # 优先取非 both 方向
            for d in directions:
                if d in ("long", "short"):
                    return d
            return directions[0] if directions else "neutral"
        except Exception as e:
            logger.warning("[FO] action direction resolve fail: %s", e)
            return "neutral"

    @staticmethod
    def _log_dominance_shadow(
        shadow: dict | None,
        market_data: dict | None,
        ledger_path: str | Path | None = None,
    ) -> None:
        """D3: 把 dominance shadow/applied 结果追加到审计链（FAIL-OPEN）."""
        if not shadow:
            return
        try:
            import time

            path = (
                Path(ledger_path)
                if ledger_path
                else Path(__file__).resolve().parent / "gene_data" / "dominance_shadow.jsonl"
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "ts": time.time(),
                "symbol": str((market_data or {}).get("symbol", "")),
                "argmax_path_id": shadow.get("argmax_path_id"),
                "dominant_path_id": shadow.get("dominant_path_id"),
                "agreement": shadow.get("agreement"),
                "applied": shadow.get("applied", False),
                "shadow_only": shadow.get("shadow_only", True),
                "primary_dim": (
                    (shadow.get("primary_contradiction") or {}).get("dimension")
                    if isinstance(shadow.get("primary_contradiction"), dict)
                    else None
                ),
            }
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _log_dr_direction_shadow(
        self,
        current_price: float,
        forecast_dir: str,
        path_dir: str,
        market_data: dict | None,
        ledger_path: str | Path | None = None,
    ) -> None:
        """B1: 记录 forecast 方向与最小阻力路径方向的分歧（FAIL-OPEN）。

        开关 enable_dr_direction_from_hjb 关闭时也要落盘——否则最小阻力方向被
        静默丢弃，永远无法累积切开关的命中率证据，D7 裁决②无法落地。
        """
        try:
            import time

            from dreambuddy_evolution.agi_config import get_switch

            switch_on = bool(get_switch("enable_dr_direction_from_hjb", False))
            path_directional = path_dir in ("long", "short")
            forecast_directional = forecast_dir in ("long", "short")
            agreed = path_directional and forecast_directional and path_dir == forecast_dir
            path = (
                Path(ledger_path)
                if ledger_path
                else Path(__file__).resolve().parent / "gene_data" / "dr_direction_shadow.jsonl"
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "ts": time.time(),
                "symbol": str((market_data or {}).get("symbol", "")),
                "current_price": float(current_price),
                "forecast_dir": forecast_dir,
                "path_dir": path_dir,
                "switch_enabled": switch_on,
                "path_directional": path_directional,
                "forecast_directional": forecast_directional,
                "agreed": agreed,
                "divergent": (
                    path_directional and forecast_directional and path_dir != forecast_dir
                ),
            }
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.debug("[FO] dr direction shadow fail: %s", e)

    @staticmethod
    def _direction_from_forecast(current_price: float, forecast: Any) -> str:
        """B1: 从 forecast 末端相对当前价推导方向（阈值 1%，与 _resolve_dr_direction 一致）."""
        try:
            if isinstance(forecast, (list, np.ndarray)) and len(forecast) > 0:
                end_price = float(np.asarray(forecast[-1]).item())
                if current_price <= 0 or not np.isfinite(end_price):
                    return "neutral"
                move = (end_price - float(current_price)) / float(current_price)
                if move > 0.01:
                    return "long"
                if move < -0.01:
                    return "short"
        except Exception as e:
            logger.debug("[FO] direction from forecast fail: %s", e)
        return "neutral"

    @staticmethod
    def _direction_from_resistance_path(current_price: float, path: Any) -> str:
        """D7: 从最小阻力价格路径末端推导方向."""
        try:
            arr = np.asarray(path, dtype=float).reshape(-1)
            if arr.size == 0 or not np.isfinite(arr[-1]) or current_price <= 0:
                return "neutral"
            move = (float(arr[-1]) - float(current_price)) / float(current_price)
            if move > 0.001:
                return "long"
            if move < -0.001:
                return "short"
        except Exception:
            pass
        return "neutral"

    @staticmethod
    def _resolve_dr_direction(
        current_price: float,
        forecast: Any,
        min_resistance_path: Any,
    ) -> str:
        """D7: 开关开启且路径可定向时，方向由 HJB/最小阻力路径决定；否则回退 forecast."""
        path_dir = EvolutionPipeline._direction_from_resistance_path(
            current_price, min_resistance_path
        )
        try:
            from dreambuddy_evolution.agi_config import get_switch

            if get_switch("enable_dr_direction_from_hjb", False) and path_dir in ("long", "short"):
                return path_dir
        except Exception:
            pass
        try:
            if isinstance(forecast, (list, np.ndarray)) and len(forecast) > 0:
                end_price = float(np.asarray(forecast[-1]).item())
                expected_move = (end_price - current_price) / current_price
                if expected_move > 0.01:
                    return "long"
                if expected_move < -0.01:
                    return "short"
        except Exception:
            pass
        return "neutral"

    @staticmethod
    def _confidence_from_resistance(min_res: float) -> float:
        """D6 定案：默认 exp(-res) 去饱和；开关关闭时回滚 1-res."""
        try:
            from dreambuddy_evolution.agi_config import get_switch

            if get_switch("enable_confidence_exp_calibration", True):
                return float(np.clip(np.exp(-float(min_res)), 0.0, 1.0))
        except Exception:
            pass
        return float(np.clip(1.0 - float(min_res), 0.0, 1.0))

    @staticmethod
    def _apply_dstar_alignment(
        d_star: str,
        ess_dir: str,
        optimal_dir: str,
        allow_path_override: bool,
    ) -> tuple[str, str]:
        """D1 定案：默认恢复蓝图口径（d* vs ESS 第一策略），路径覆盖仅开关开启时生效。

        Returns:
            (d_star_out, action)
        """
        _d = str(d_star or "").lower()
        _e = str(ess_dir or "").lower()
        _o = str(optimal_dir or "").lower()

        if allow_path_override:
            if _o in ("long", "short") and _d == _o:
                return _d, _d
            if _d == "wait" and _o in ("long", "short"):
                return _o, f"light_{_o}"
            if _d in ("long", "short") and _o in ("long", "short") and _o != _d:
                return _d, f"light_{_d}"
            return (_d if _d in ("long", "short") else "WAIT"), "WAIT"

        # 默认：d* 有方向时，必须与 ESS 第一策略一致；不一致 → WAIT
        if _d in ("long", "short") and _e in ("long", "short") and _d != _e:
            return _d, "WAIT"
        if _d in ("long", "short"):
            return _d, _d
        return "WAIT", "WAIT"

    def _enrich_microstructure_data(self, symbol: str, market_data: dict) -> None:
        """W1: 从 19-DAL 注入微观阻力数据到 market_data.

        读取 funding_rate / open_interest 等数据，注入到 market_data dict，
        供 ResistanceVector 微观阻力计算使用。FAIL-OPEN: 异常不阻塞。
        """
        try:
            from dreambuddy_evolution.agi_config import get_switch

            if not get_switch("enable_microstructure_resistance", False):
                return
            # 复用 exogenous_bridge 的 DAL 连接
            _bridge = self._get_exogenous_bridge()
            if _bridge is None:
                return
            _repo = _bridge.get_repo()
            if _repo is None:
                return
            from datetime import datetime, timedelta, timezone

            _now = datetime.now(timezone.utc)
            # funding_rate
            if "funding_rate" not in market_data:
                _rows = _repo.query_metric_by_time(
                    "funding_rate",
                    "funding_rate_pct",
                    _now - timedelta(hours=24),
                    _now,
                )
                if _rows:
                    market_data["funding_rate"] = _rows[-1][
                        2
                    ]  # value = (source, name, value, ts)[2]
            # open_interest (current + previous)
            if "oi_current" not in market_data:
                _rows = _repo.query_metric_by_time(
                    "open_interest",
                    "open_interest_value",
                    _now - timedelta(days=2),
                    _now,
                )
                if len(_rows) >= 2:
                    market_data["oi_current"] = float(_rows[-1][2])
                    market_data["oi_prev"] = float(_rows[-2][2])
                elif len(_rows) == 1:
                    market_data["oi_current"] = float(_rows[0][2])
            # positions (long/short ratio from long_short_ratio)
            if "okx_positions" not in market_data:
                try:
                    _l_rows = _repo.query_metric_by_time(
                        "long_short_ratio",
                        "long_account_pct",
                        _now - timedelta(days=2),
                        _now,
                    )
                    _s_rows = _repo.query_metric_by_time(
                        "long_short_ratio",
                        "short_account_pct",
                        _now - timedelta(days=2),
                        _now,
                    )
                    if _l_rows and _s_rows:
                        market_data["okx_positions"] = {
                            "long": float(_l_rows[-1][2]),
                            "short": float(_s_rows[-1][2]),
                        }
                except Exception as _e:
                    logger.debug("[W1] positions enrichment FAIL-OPEN: %s", _e)
            # orderbook depth (ccxt fetch_order_book)
            if "bids_depth" not in market_data or "asks_depth" not in market_data:
                try:
                    import ccxt as _ccxt

                    _ex = _ccxt.okx()
                    _swap = symbol.replace("/", "-") + "-SWAP" if "/" in symbol else symbol
                    _ob = _ex.fetch_order_book(_swap, limit=10)
                    _bids = sum(b[1] for b in _ob.get("bids", [])[:10])
                    _asks = sum(a[1] for a in _ob.get("asks", [])[:10])
                    market_data["bids_depth"] = _bids
                    market_data["asks_depth"] = _asks
                except Exception as _e:
                    logger.debug("[W1] orderbook enrichment FAIL-OPEN: %s", _e)
            # MAFIB: ma_200 + fib_0786 from close array
            if "ma_200" not in market_data:
                try:
                    import numpy as _np

                    _closes = _np.array(market_data.get("close", []), dtype=float)
                    if _closes.size >= 200:
                        market_data["ma_200"] = float(_np.mean(_closes[-200:]))
                    if _closes.size >= 50:
                        _hi = float(_np.max(_closes[-50:]))
                        _lo = float(_np.min(_closes[-50:]))
                        market_data["fib_retrace_0786"] = _hi - 0.786 * (_hi - _lo)
                except Exception as _e:
                    logger.debug("[W1] MAFIB enrichment FAIL-OPEN: %s", _e)
        except Exception as e:
            logger.debug("[W1] microstructure enrichment FAIL-OPEN: %s", e)

    def run_symbol(
        self, symbol: str, market_data: dict, rv=None, persist: bool = True
    ) -> dict[str, Any]:
        """
        单 symbol 全 pipeline 运行.
        完整进化闭环: L1→高阶调制→路径发现→寻优→argmin→统计验证→决策→L3/L4

        Args:
            persist: True=正常运行并写入 L3/L4（ShadowRL / Bellman）；
                False=只读回放模式，跳过所有持久化写入，不污染生产记忆。

        返回: {l1_r_vector, path_discovery, level0_d_star, action, l3_sample, l4_v, ...}
        """
        from dreambuddy_evolution.core import strategy_gene as sgs
        from dreambuddy_evolution.core.level0_path_cost import compute_d_star
        from dreambuddy_evolution.core.resistance_vector import ResistanceVector

        # 入口口径归一：closes/kline_close → close（否则 L1 与 G_dim 全链路拿不到序列）
        _normalize_close_key(market_data)
        # 刷新 23 自产因子（无 11 trader 时的高阶调制数据源）
        # 只读回放（persist=False）不写市场因子缓存
        if self._bridge is not None and persist:
            self._bridge.update_market(market_data, symbol)

        # ============ L1: 状态空间层 ============
        if rv is None:
            rv = ResistanceVector()
        # W1: 从 DAL 注入微观阻力数据（funding_rate / OI）
        self._enrich_microstructure_data(symbol, market_data)
        # W3: 使用上一轮矛盾识别结果做 RV 调制（首次运行时 None=不调制）
        _last_pc = getattr(self, "_last_primary_contradiction", None)
        r_out = rv.calculate(symbol, market_data, primary_contradiction=_last_pc)

        # ============ 高阶基因因子阻力调制 ============
        r_out = self._apply_high_order_factors(r_out, symbol)

        # ============ 路径发现层：多路径竞争 ============
        paths = self._discover_paths(r_out, market_data, symbol)

        # ============ Regime 检测（供返回） ============
        regime = "UNKNOWN"
        try:
            if self._regime_gate is not None:
                kline_data = market_data.get("kline_data", {})
                regime = self._regime_gate.detect_regime(kline_data)
        except Exception as e:
            logger.debug("[FO] regime 检测 fail: %s", e)  # FAIL-OPEN

        # ============ 路径寻优 → 统计验证 ============
        self._select_optimal_path_debug(paths, symbol)  # 调试日志
        path_selection = self._select_optimal_path(
            paths, r_out, market_data, symbol=symbol, persist=persist
        )
        optimal_path = path_selection["optimal_path"]
        stat_val = path_selection["statistical_validation"]

        # ============ 依据最优路径计算 argmin 最小阻力 ============
        d_star_result = compute_d_star(r_out)

        # D1: 对齐对象改为 ESS 第一策略方向；路径覆盖默认关闭
        ess_dir = ""
        try:
            from dreambuddy_evolution.core import strategy_gene as _sgs_d1

            _lib_d1 = self._load_library()
            _tops_d1 = _sgs_d1.top_combinations_by_ess(_lib_d1, min_sample=0)
            if _tops_d1:
                ess_dir = self._resolve_action_direction(_tops_d1[0].get("action_ids", []))
        except Exception as _e:
            logger.debug("[FO] D1 ess_dir load fail: %s", _e)

        _allow_path_override = False
        try:
            from dreambuddy_evolution.agi_config import get_switch as _gs_d1

            _allow_path_override = bool(_gs_d1("enable_dstar_path_override", False))
        except Exception:
            _allow_path_override = False

        optimal_dir = optimal_path["direction"] if optimal_path is not None else ""
        d_star, action = self._apply_dstar_alignment(
            d_star_result["d_star"], ess_dir, optimal_dir, _allow_path_override
        )

        # 统计验证低确信度 → 降仓
        if stat_val.get("low_conviction") and action in ("long", "short"):
            action = f"light_{d_star}"

        # D1-FAIL-OPEN: 数据不充分（close 序列过短）→ 禁止全仓，降级为轻仓。
        # 空/极短 K 线序列下 L1 阻力向量主要为 fallback，d_star 方向是噪声，
        # 即使 L2 基因库给出方向也不得全仓。
        _n_bars = 0
        try:
            _closes = market_data.get("close")
            if _closes is not None:
                _n_bars = len(_closes)
        except Exception:
            _n_bars = 0
        if _n_bars < _MIN_BARS_FOR_FULL_POSITION and action in ("long", "short"):
            action = f"light_{action}"

        aligned = action in ("long", "short") and action == d_star

        # ============ L2: 基因库 top_combo（保留兼容） ============
        library = self._load_library()
        top_combos = sgs.top_combinations_by_ess(library, min_sample=0)
        top_combo = top_combos[0] if top_combos else None
        if top_combo:
            resolved_dir = self._resolve_action_direction(top_combo.get("action_ids", []))
            top_combo["resolved_direction"] = resolved_dir

        # ============ AGI 增强点 G: StrategySynthesizer（只读，已在路径发现中调用） ============
        agi_strategy_synth = None
        for p in paths:
            if p["source"] == "synthesized":
                agi_strategy_synth = p.get("metadata", {})
                agi_strategy_synth["integrated"] = True
                break

        # ============ AGI 增强点 F: DeepReasoningEngine（只读，已在路径发现中调用） ============
        agi_deep_reasoning = None
        for p in paths:
            if p["source"] == "deep_reasoning":
                agi_deep_reasoning = p.get("metadata", {})
                break

        # ============ L3: Shadow-RL 记录 ============
        # Fix 1: 不再用 quality_score 作为 reward（数据质量≠方向正确性）
        # 真实 PnL reward 由 TradeSettlementBridge._record_real_pnl_reward 在平仓时注入
        # persist=False（只读回放）跳过写入，避免污染生产 shadow 样本
        if persist:
            self.shadow_rl.record(
                symbol=symbol,
                state={
                    "R_up": r_out["R_up"],
                    "R_down": r_out["R_down"],
                    "R_smooth": r_out["R_smooth"],
                    "R_flow": r_out["R_flow"],
                    "R_reflexivity": r_out["R_reflexivity"],
                    "quality_score": r_out.get("quality_score", 0.5),
                },
                action=action,
                reward=0.0,  # Fix 1: 占位，真实 reward 由平仓事件注入
                next_state={},
            )

        # ============ AGI 增强点 H: TransferLearner 跨资产迁移（只读） ============
        agi_transfer = None
        try:
            tl = self._get_transfer_learner()
            if tl is not None:
                # 用 market_data 中的收益率作为源/目标资产数据
                source_rets = market_data.get("source_returns", [])
                target_rets = market_data.get("target_returns", [])
                control_rets = market_data.get("control_returns", [])
                source_sym = market_data.get("source_asset", "BTC")
                target_sym = symbol
                if source_rets and target_rets and control_rets:
                    agi_transfer = self._agi_enhance(
                        "enable_transfer_learning",
                        fn=tl.transfer_pattern,
                        fallback=None,
                        source_asset=source_sym,
                        target_asset=target_sym,
                        source_returns=np.array(source_rets, dtype=float),
                        target_returns=np.array(target_rets, dtype=float),
                        control_returns=np.array(control_rets, dtype=float),
                    )
                    if agi_transfer and agi_transfer.get("valid"):
                        logger.info(
                            "[AGI-H] %s transfer: valid=%s sim=%.3f alpha=%.4f",
                            symbol,
                            agi_transfer.get("valid"),
                            agi_transfer.get("similarity", 0),
                            agi_transfer.get("counterfactual_alpha", 0),
                        )
        except Exception as e:
            logger.debug("[FO-AGI-H] transfer fail: %s", e)

        # ============ AGI 增强点 I: CounterfactualEvaluator 反事实评估（只读） ============
        agi_counterfactual = None
        try:
            cf = self._get_counterfactual()
            if cf is not None:
                target_rets = market_data.get("target_returns", [])
                control_rets = market_data.get("control_returns", [])
                actual_pnl = market_data.get("actual_pnl", 0.0)
                if target_rets and control_rets:
                    agi_counterfactual = self._agi_enhance(
                        "enable_counterfactual",
                        fn=cf.what_if_no_trade,
                        fallback=None,
                        target_returns=np.array(target_rets, dtype=float),
                        control_returns=np.array(control_rets, dtype=float),
                        actual_pnl=actual_pnl,
                    )
                    if agi_counterfactual:
                        logger.debug(
                            "[AGI-I] %s CF: alpha=%.4f beta=%.4f",
                            symbol,
                            agi_counterfactual.get("alpha", 0),
                            agi_counterfactual.get("beta", 0),
                        )
        except Exception as e:
            logger.debug("[FO-AGI-I] counterfactual fail: %s", e)

        # ============ L4: Bellman V(s) 更新 ============
        # T14: Bellman reward 使用真实 PnL（trade_settlement_bridge 同构：tanh(pnl/0.02)）；
        # actual_pnl 为 0/不可用时 fallback 到 quality_score-0.5（状态质量信号）。
        try:
            import math as _math_bell

            _pnl = float(actual_pnl or 0.0)
            _bellman_reward = (
                _math_bell.tanh(_pnl / 0.02)
                if _pnl != 0.0
                else float(r_out.get("quality_score", 0.5)) - 0.5
            )
        except Exception:
            _bellman_reward = float(r_out.get("quality_score", 0.5)) - 0.5
        # persist=False（只读回放）不更新 Bellman，避免回放序列改变生产状态
        if persist:
            self.bellman.td_update(symbol, reward=_bellman_reward, next_symbol=symbol)

        return {
            "symbol": symbol,
            "regime": regime,
            "l1_r_vector": r_out,
            # 路径发现层（含 path_info: primary/fuel/cognition/elastic/hjb）
            "path_discovery": {
                "all_paths": path_selection["all_paths"],
                "path_scores": path_selection["path_scores"],
                "optimal_path": optimal_path,
                "path_info": path_selection.get("path_info", {}),
                "statistical_validation": stat_val,
                "primary_contradiction": path_selection.get("primary_contradiction"),
                "cross_validation": path_selection.get("cross_validation"),
                "elastic_result": path_selection.get("elastic_result"),
                "n_paths": len(paths),
                # 方向3: 每维度方向预测，供 ReverseDeriver 逆向推导
                "dimension_predictions": path_selection.get("dimension_predictions", {}),
            },
            "level0_d_star": d_star,
            "level0_confidence": d_star_result["confidence"],
            "level0_costs": d_star_result["costs"],
            "l2_top_combo": top_combo,
            "aligned": aligned,
            "action": action,
            "l3_sample_count": self.shadow_rl.sample_count(),
            "l4_v": self.bellman.get_v(symbol),
            # AGI 阶段4 只读增强字段
            "agi_deep_reasoning": agi_deep_reasoning,
            "agi_strategy_synth": agi_strategy_synth,
            "agi_transfer": agi_transfer,
            "agi_counterfactual": agi_counterfactual,
        }

    def run_batch(self, symbols_data: dict[str, dict], rv=None) -> dict[str, dict]:
        """批量多 symbol pipeline."""
        results = {}
        for sym, data in symbols_data.items():
            try:
                results[sym] = self.run_symbol(sym, data, rv=rv)
            except Exception as e:  # FO-3 FAIL-OPEN
                logger.error("[FO-3] pipeline crash for %s: %s", sym, e)
                results[sym] = {
                    "symbol": sym,
                    "action": "WAIT",
                    "error": str(e),
                    "l1_r_vector": {},
                    "path_discovery": {
                        "all_paths": [],
                        "optimal_path": None,
                        "statistical_validation": {"validated": False},
                    },
                    "level0_d_star": "WAIT",
                    "l2_top_combo": None,
                    "aligned": False,
                    "agi_deep_reasoning": None,
                    "agi_strategy_synth": None,
                    "agi_transfer": None,
                    "agi_counterfactual": None,
                }
        return results

    def get_feedback(self) -> dict[str, Any]:
        """L3/L4 回馈摘要 → L2 ESS 调整 + L1 权重校准."""
        rl_stats = self.shadow_rl.get_stats()
        v_all = self.bellman.get_all_v()
        ess_adjusts = {sym: self.bellman.get_ess_adjustment(sym) for sym in v_all}

        # Phase 3.5: 矛盾反馈 — 用 L3 统计作为 outcome 调整矛盾权重
        contradiction_feedback_result = None
        try:
            _cf = self._get_contradiction_feedback()
            if _cf is not None and self.shadow_rl.sample_count() > 0:
                # Fix 2: 从 ShadowRL 样本反向计算真实 fail_streak
                _fail_streak = 0
                try:
                    _rewards = [s.get("reward", 0.0) for s in self.shadow_rl._samples]
                    for _r in reversed(_rewards):
                        if _r < 0:
                            _fail_streak += 1
                        else:
                            break
                except Exception:
                    _fail_streak = 0

                _outcome = {
                    "success": rl_stats.get("mean_reward", 0) > 0,
                    "pnl": rl_stats.get("mean_reward", 0),
                    "n_trials": rl_stats.get("sample_count", 0),
                    "fail_streak": _fail_streak,
                }
                _pc = getattr(self, "_last_primary_contradiction", None) or {}
                contradiction_feedback_result = _cf.adjust_weight(_pc, _outcome)
                # Fix 3: 按维度存储权重因子 + 持久化
                _wf_info = (contradiction_feedback_result or {}).get("weight_adjustment", {})
                _dim = _pc.get("dimension", "unknown")
                # Fix B: dimension 为 unknown 时跳过，避免污染权重字典
                if _dim != "unknown":
                    _new_wf = _wf_info.get("weight_factor", 1.0)
                    self._contradiction_weight_factors[_dim] = max(0.3, min(1.5, float(_new_wf)))
                    self._save_weight_factors()
        except Exception as _e:
            logger.debug("[FO] contradiction_feedback crash: %s", _e)

        return {
            "l3_stats": rl_stats,
            "l4_v_all": v_all,
            "l4_ess_adjustments": ess_adjusts,
            "contradiction_feedback": contradiction_feedback_result,
        }

    def _incremental_feedback(self, pc: dict, aligned: bool, pct: float) -> None:
        """Fix 6: K线级增量反馈 — EWMA 式更新按维度矛盾权重。

        Args:
            pc: 上次主要矛盾识别结果
            aligned: 当前K线涨跌是否验证了矛盾方向
            pct: 当前K线涨跌幅
        """
        try:
            _dim = pc.get("dimension", "unknown")
            # Fix B: dimension 为 unknown 时不写入，避免污染权重字典
            if _dim == "unknown":
                return
            _wf = self._contradiction_weight_factors.get(_dim, 1.0)
            _alpha = 0.05  # EWMA 学习率
            if aligned:
                _new_wf = _wf + _alpha * (1.1 - _wf)
            else:
                _new_wf = _wf + _alpha * (0.8 - _wf)
            self._contradiction_weight_factors[_dim] = max(0.3, min(1.5, _new_wf))
            # 持久化到 weight_factors.json，避免重启后K线级学习结果丢失
            self._save_weight_factors()
        except Exception as e:
            logger.debug("[FO] 矛盾权重更新 fail: %s", e)  # FAIL-OPEN
