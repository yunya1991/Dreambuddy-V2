"""
K线级事件触发器 (Facade) — P1-2 拆分后

P1-2 拆分委托给:
  - EngineRouter: AGI增强 + 懒加载 getters + 路径发现层
  - EventReceiver: L1 R向量 + AGI-A签名 + 事件驱动状态
  - ResultAggregator: 建仓回调 + 宏观过滤 + L3/L4反馈

频率分层:
- L1/RippleEngine/Level0 = 每K线收盘 (1h/4h/1d)
- L2 = 6h 批 (ESS 更新后)
- L3/ReflectionEngine = 每笔 close + 6h 批
- L4 = 每笔 close + 6h 批

FAIL-OPEN: crash → 返回 WAIT + 不崩溃
"""

import logging
import os
from typing import Any

import numpy as np

from dreambuddy_evolution.adapters.macro_constraint_adapter import is_macro_constraint_live
from dreambuddy_evolution.core.exploration_policy import ExplorationPolicy, ri_tier
from dreambuddy_evolution.execution.chain_events import emit_stage, new_trace_id

logger = logging.getLogger(__name__)

# 40 宏观弹性调控归一：信号层 macro_mult 的唯一决策入口。
# signal=旧口径（live 时在信号层乘，回退用）／entry=收敛（交 entry_loop 唯一执行）／
# shadow=仍按旧口径但暴露 entry_would_be 供对比。默认 signal=行为中性。
_MACRO_MULT_SOURCES = ("signal", "shadow", "entry")


def macro_mult_source() -> str:
    """读取 40 宏观乘子应用源；非法/缺失 → signal（行为中性）。"""
    v = str(os.getenv("EVOLUTION_MACRO_MULT_SOURCE", "signal")).strip().lower()
    return v if v in _MACRO_MULT_SOURCES else "signal"


def resolve_macro_mult(
    base_position_mult: float,
    macro_mult: Any,
    *,
    source: str = "signal",
    live: bool = False,
    entry_layer_wired: bool = False,
) -> dict:
    """信号层 40 macro_mult 决策（唯一入口，只收紧不放松）。

    - 未 live（宏观 shadow）→ 信号层永不应用；
    - source="entry" 且执行层未接线（默认）→ **信号层兜底折叠**，避免乘子静默丢失
      （HOOD 2026-12-24：drop-in 设 entry，但 entry_loop 全链路不消费 macro_mult，
      0.55 的收紧彻底丢失，按 900U 满额开出）；
    - source="entry" 且 `entry_layer_wired=True` → 信号层不乘（交执行层唯一执行）；
    - source="signal"/"shadow" → live 时在信号层乘 macro_mult；
    - macro_mult 非法（越界/None/NaN）→ 按 1.0（FAIL-OPEN，不收紧）。

    返回 position_mult（实际采用）、signal_would_be（旧口径值）、entry_would_be（收敛口径值）、
    applied（是否真的收紧）、applied_at（signal / entry / ""）。
    """
    src = source if source in _MACRO_MULT_SOURCES else "signal"
    try:
        mm = float(macro_mult)
    except (TypeError, ValueError):
        mm = 1.0
    if not (0.0 <= mm <= 1.0):  # 覆盖越界与 NaN
        mm = 1.0
    base = max(0.0, float(base_position_mult or 0.0))
    signal_would = base * mm
    entry_would = base
    entry_fallback = bool(live and src == "entry" and not entry_layer_wired)
    apply_signal = (
        bool(live and src in ("signal", "shadow") and not entry_fallback) or entry_fallback
    )
    if not apply_signal or mm == 1.0:
        applied_at = ""
    elif entry_fallback:
        applied_at = "signal_fallback(entry_unwired)"
    else:
        applied_at = "signal"
    return {
        "position_mult": signal_would if apply_signal else base,
        "signal_would_be": signal_would,
        "entry_would_be": entry_would,
        "applied": bool(apply_signal and mm != 1.0),
        "applied_at": applied_at,
        "source": src,
        "macro_mult": mm,
    }


# Phase 1: 事件驱动策略模块级导入（支持测试 monkeypatch）
try:
    from event_driven import EventDrivenStrategy  # type: ignore[import]
except ImportError:  # event_driven 包不在 sys.path 时
    EventDrivenStrategy = None  # type: ignore[assignment]


def _decision_market_time(kline_data: dict[str, Any]):
    """Return a trustworthy decision anchor and its source.

    ``ts`` on an assembled kline document can be a bucket open time or an
    unrelated source timestamp; only explicitly named decision/event fields
    are accepted after the dedicated market timestamp.
    """
    from dreambuddy_evolution.execution.ftc_feedback import normalize_event_time

    for field in ("market_event_time", "event_time", "close_time"):
        parsed = normalize_event_time(kline_data.get(field))
        if parsed is not None:
            return parsed, field
    # ``timestamp`` is a generic envelope field in several producers and may
    # contain local wall-clock. Accept it only with an explicit market source.
    timestamp_source = str(kline_data.get("timestamp_source") or "").lower()
    if timestamp_source in {"exchange", "market", "ticker", "okx", "ccxt"}:
        parsed = normalize_event_time(kline_data.get("timestamp"))
        if parsed is not None:
            return parsed, "timestamp"
    return None, "missing"


class KlineEventHandler:
    """K线收盘事件处理器 — Phase 2 连续在线更新 (Facade)"""

    def __init__(
        self,
        mode: str = "MVP",
        build_position_callback: Any = None,
        settlement_bridge: Any = None,
        ripple_kwargs: dict | None = None,
        reflection_scanner: Any = None,
        project_root: str | None = None,
        pipeline: Any = None,
        ess_provider: Any = None,
        exploration_store: Any = None,
        ftc_feedback: Any = None,
    ):
        """
        mode: "MVP" = 松耦合(Lark人工), "Phase2" = 紧耦合(自动推断+小仓)

        P2-S4b 参数:
        - build_position_callback: auto_execute=True 时调用的建仓回调
        - settlement_bridge: TradeSettlementBridge 实例
        - ripple_kwargs: 透传给 RippleEngine 的门槛参数
        - reflection_scanner: ReflectionScanner 实例
        - project_root: 项目根目录
        - pipeline: Phase 4 P0-2 DI 注入
        """
        self.mode = mode
        self._build_position_callback = build_position_callback
        self._bridge = settlement_bridge
        self._pipeline = pipeline
        self._project_root = project_root

        self._exploration_policy = ExplorationPolicy()
        self._exploration_store = exploration_store
        # Per-cycle error marker; a transient lock must not poison later bars.
        self._exploration_store_error = ""
        self._ftc_feedback = ftc_feedback

        from dreambuddy_evolution.core.level0_path_cost import compute_d_star
        from dreambuddy_evolution.core.resistance_vector import ResistanceVector
        from dreambuddy_evolution.engines.engine_router import EngineRouter
        from dreambuddy_evolution.engines.event_receiver import EventReceiver
        from dreambuddy_evolution.engines.result_aggregator import ResultAggregator
        from dreambuddy_evolution.engines.ripple_engine import RippleEngine

        self._rv = ResistanceVector()
        self._compute_d_star = compute_d_star
        self._ripple = RippleEngine(**(ripple_kwargs or {}))
        # C 方案第二阶段（P1-B，2026-12-07）：soft 模式下 dir_mismatch 解锁的源打 ri 折扣降权。
        # 默认 0.6，env EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT 可调；strict 默认下
        # dir_mismatch_penalty 恒 False（ripple_engine 直接阻断），故此系数不生效（零回归）。
        self._dir_mismatch_ri_mult = float(
            os.getenv("EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT", "0.6")
        )

        # P1-2: 创建拆分组件（共享同一个 EngineRouter）
        self._router = EngineRouter()
        self._router._project_root = project_root
        self._router._reflection_scanner = reflection_scanner
        self._receiver = EventReceiver(mode=mode, router=self._router)
        self._aggregator = ResultAggregator(
            build_position_callback=build_position_callback,
            settlement_bridge=settlement_bridge,
            pipeline=pipeline,
            router=self._router,
            ess_provider=ess_provider,
        )

        # 向后兼容实例变量（旧测试引用）
        self._reflection_scanner = reflection_scanner
        self._trader: Any = None
        self._last_agi_pattern: dict | None = None
        self._last_dimension_predictions: dict = {}
        self._sig_engine: Any = None
        self._pattern_detector: Any = None
        self._regime_classifier: Any = None
        self._path_integral_engine: Any = None
        self._uncertainty_quant: Any = None
        self._meta_cognition_gate: Any = None
        self._evolution_pipeline: Any = None
        self._subsystem_bridge: Any = None
        self._event_driven_strategy: Any = None
        self._path_layer_enabled: bool = False

    def set_build_position_callback(self, callback: Any) -> None:
        """注入建仓回调，并同步到 ResultAggregator。

        aggregator 在构造期缓存回调，若只改 handler 属性，回调名存实亡，
        N10 信号会与执行段断裂（chain_id 无法贯通）。
        """
        self._build_position_callback = callback
        self._aggregator._build_position_callback = callback

    # ==================================================================
    # 委托方法 — EngineRouter
    # ==================================================================

    def _agi_enhance(self, switch: str, fn: Any, fallback: Any, **kw: Any) -> Any:
        return self._router.agi_enhance(switch, fn, fallback, **kw)

    def _get_sig_engine(self) -> Any:
        return self._router.get_sig_engine()

    def _get_pattern_detector(self) -> Any:
        return self._router.get_pattern_detector()

    def _get_regime_classifier(self) -> Any:
        return self._router.get_regime_classifier()

    def _get_path_integral_engine(self) -> Any:
        return self._router.get_path_integral_engine()

    def _get_uncertainty_quant(self) -> Any:
        return self._router.get_uncertainty_quant()

    def _get_meta_cognition_gate(self) -> Any:
        return self._router.get_meta_cognition_gate()

    def _get_evolution_pipeline(self) -> Any:
        return self._router.get_evolution_pipeline()

    def _get_event_driven_strategy(self) -> Any:
        return self._router.get_event_driven_strategy()

    def _get_subsystem_bridge(self) -> Any:
        return self._router.get_subsystem_bridge()

    def _get_reflection_scanner(self) -> Any:
        return self._router.get_reflection_scanner()

    def _get_bridge(self) -> Any:
        return self._aggregator._get_bridge()

    # ==================================================================
    # 委托方法 — EventReceiver
    # ==================================================================

    def _write_heartbeat(self, symbol: str) -> None:
        self._receiver.write_heartbeat(symbol)

    # ==================================================================
    # 委托方法 — ResultAggregator
    # ==================================================================

    def attach_trader(self, trader: Any) -> None:
        self._trader = trader
        self._router.attach_trader(trader)
        self._aggregator.attach_trader(trader)

    def _store_pre_trade_snapshot(
        self,
        symbol: str,
        action: str,
        d_star: str,
        ess_dir: str,
        ri: float,
        position_mult: float = 1.0,
        ess_id: str = "",
        cluster_id: str = "",
        cbr_sim: float | None = None,
        cbr_top1_outcome: str = "unknown",
        decision_id: str = "",
        snapshot_out: dict | None = None,
    ) -> str:
        return self._aggregator.store_pre_trade_snapshot(
            symbol,
            action,
            d_star,
            ess_dir,
            ri,
            position_mult,
            ess_id=ess_id,
            cluster_id=cluster_id,
            cbr_sim=cbr_sim,
            cbr_top1_outcome=cbr_top1_outcome,
            decision_id=decision_id,
            snapshot_out=snapshot_out,
        )

    @staticmethod
    def _snapshot_float(value: Any, default: float) -> float:
        return float(default) if value is None else float(value)

    @staticmethod
    def _extract_price_atr_pct(kline_data: dict[str, Any]) -> tuple[float, float]:
        """从 K 线提取最新价与 ATR%（14 周期 True Range 均值 / 价格）。

        数据不足或异常时返回 (0.0, 0.0)，执行侧按自身行情兜底。
        """
        try:
            closes = list(kline_data.get("close") or [])
            highs = list(kline_data.get("high") or [])
            lows = list(kline_data.get("low") or [])
            if not closes:
                return 0.0, 0.0
            price = float(closes[-1] or 0.0)
            if price <= 0:
                return 0.0, 0.0
            if len(highs) < 15 or len(lows) < 15 or len(closes) < 15:
                return price, 0.0
            trs = []
            for i in range(len(closes) - 14, len(closes)):
                tr = max(
                    float(highs[i]) - float(lows[i]),
                    abs(float(highs[i]) - float(closes[i - 1])),
                    abs(float(lows[i]) - float(closes[i - 1])),
                )
                trs.append(tr)
            atr = sum(trs) / len(trs)
            return price, round(max(atr, 0.0) / price, 6)
        except Exception as e:  # noqa: BLE001 — 提取失败不阻断交易
            logger.debug("[FO] extract price/atr fail: %s", e)
            return 0.0, 0.0

    def _trigger_build_position(
        self,
        symbol: str,
        action: str,
        d_star: str,
        ri: float,
        position_mult: float = 1.0,
        tier: str = "standard",
        source_tag: str | None = None,
        price: float = 0.0,
        atr_pct: float = 0.0,
        regime: str = "",
        l4_v: float = 0.0,
        path_info: dict[str, Any] | None = None,
        trace_id: str | None = None,
        decision_id: str | None = None,
        exploration: dict[str, Any] | None = None,
    ) -> None:
        _pipeline = self._get_evolution_pipeline()
        _pi = path_info or {}
        # 优先使用本次决策的返回值，避免批量 symbol 下私有属性 last-write-wins
        _pc = _pi.get("primary_contradiction")
        _cv = _pi.get("cross_validation")
        _el = _pi.get("elastic_result")
        if _pc is None:
            _pc = getattr(_pipeline, "_last_primary_contradiction", None) if _pipeline else None
        if _cv is None:
            _cv = getattr(_pipeline, "_last_cross_validation", None) if _pipeline else None
        if _el is None:
            _el = getattr(_pipeline, "_last_elastic_result", None) if _pipeline else None
        self._aggregator.trigger_build_position(
            symbol,
            action,
            d_star,
            ri,
            position_mult,
            tier,
            source_tag,
            price=price,
            atr_pct=atr_pct,
            primary_contradiction=_pc,
            cross_validation=_cv,
            elastic_result=_el,
            regime=regime,
            l4_v=l4_v,
            trace_id=trace_id,
            decision_id=decision_id,
            exploration=exploration,
        )

    def _apply_macro_event_filter(
        self, kline_data: dict[str, Any], d_star: str, ri: float
    ) -> tuple[str | None, float, dict[str, Any]]:
        # 旧签名: (kline_data, d_star, ri) → 委托 aggregator 保持兼容
        return self._aggregator.apply_macro_event_filter(
            kline_data=kline_data, action=d_star, d_star=d_star, ri=ri
        )

    def get_evolution_feedback(self) -> dict[str, Any]:
        return self._aggregator.get_evolution_feedback()

    def _run_path_discovery(
        self,
        symbol: str,
        r_vector: dict[str, Any],
        d_star: str,
        ri: float,
        kline_data: dict[str, Any],
    ) -> tuple[str, float, dict[str, Any]]:
        """路径发现层 — 委托给 EngineRouter 并适配返回格式."""
        # 转发 handler 级状态到 router（测试兼容：测试直接设 handler._evolution_pipeline）
        if self._evolution_pipeline is not None:
            self._router._evolution_pipeline = self._evolution_pipeline
        if self._path_layer_enabled:
            self._router._path_layer_enabled = self._path_layer_enabled
        self._router._trader = self._trader

        result = self._router.run_path_discovery(
            symbol=symbol,
            d_star=d_star,
            r_vector=r_vector,
            kline_data=kline_data,
            mode=self.mode,
            ri=ri,
            event_driven_strategy_cls=EventDrivenStrategy,  # 模块级变量（支持测试 monkeypatch）
        )
        self._last_dimension_predictions = self._router._last_dimension_predictions
        return (
            result.get("d_star_adjusted", d_star),
            result.get("ri_adjusted", ri),
            result,
        )

    # ==================================================================
    # 主链路
    # ==================================================================

    def on_kline_close(
        self,
        kline_data: dict[str, Any],
        alpha: float = 0.0,
        beta: float = 0.0,
        gamma: float = 0.0,
    ) -> dict[str, Any]:
        """K线收盘 → L1 R 向量 → 修饰子 → Level0 d* → RippleEngine RI."""
        # Reset per-bar degradation before any store access; a previous lock
        # must not be reported after the store has recovered.
        self._exploration_store_error = ""
        try:
            # 同步 handler 级 AGI 状态到 router（测试兼容：测试直接设 handler._sig_engine 等）
            for _a in (
                "_sig_engine",
                "_pattern_detector",
                "_regime_classifier",
                "_path_integral_engine",
                "_uncertainty_quant",
                "_meta_cognition_gate",
            ):
                _v = getattr(self, _a, None)
                if _v is not None:
                    setattr(self._router, _a, _v)

            symbol = str(kline_data.get("symbol", "UNKNOWN"))
            # G1：优先复用上游（N0）已生成的 trace_id，保证推理段可串联
            _trace_id = str(kline_data.get("trace_id") or "") or new_trace_id(symbol)
            emit_stage(
                "N1",
                "kline_event_handler.on_kline_close",
                symbol,
                "enter",
                trace_id=_trace_id,
                data={
                    "universe": str(kline_data.get("universe") or "unknown"),
                    "pool_size": int(kline_data.get("pool_size") or 0),
                },
            )

            # ============ 1. L1 R 向量 + AGI-A 签名 ============
            recv = self._receiver.receive_kline(kline_data, self._rv)
            r_vector = recv["r_vector"]
            agi_signature = recv["agi_signature"]

            # ============ N2 阻力向量 观测 ============
            _rv_flags = r_vector.get("fallback_flags") or {}
            _rv_n_fb = len(_rv_flags) if isinstance(_rv_flags, dict) else 0
            # 反射性分项诊断（用于定位 R_reflexivity 恒定；FAIL-OPEN 不影响主链路）
            _refl_detail: dict = {}
            try:
                _detail_fn = getattr(self._rv, "last_reflexivity_detail", None)
                if callable(_detail_fn):
                    _refl_detail = _detail_fn() or {}
            except Exception:  # noqa: BLE001
                _refl_detail = {}
            emit_stage(
                "N2",
                "resistance_vector.calculate",
                symbol,
                "degraded" if _rv_n_fb >= 3 else "pass",
                trace_id=_trace_id,
                data={
                    "R_up": r_vector.get("R_up"),
                    "R_down": r_vector.get("R_down"),
                    "R_smooth": r_vector.get("R_smooth"),
                    "R_flow": r_vector.get("R_flow"),
                    "R_reflexivity": r_vector.get("R_reflexivity"),
                    "quality_score": r_vector.get("quality_score"),
                    "fallback_flags": sorted(_rv_flags) if isinstance(_rv_flags, dict) else [],
                    "r_inputs": {
                        "news_sentiment_score": kline_data.get("news_sentiment_score"),
                        "bid_ask_spread_bps": kline_data.get("bid_ask_spread_bps"),
                        "refl_components": _refl_detail,
                    },
                },
            )

            # ============ AGI 增强点 B: PathIntegralEngine 蒙特卡洛路径复核 ============
            agi_path_integral = None
            try:
                closes_raw = kline_data.get("close", [])
                if isinstance(closes_raw, (list, np.ndarray)) and len(closes_raw) >= 10:
                    pi_engine = self._get_path_integral_engine()
                    if pi_engine is not None:
                        closes_arr = np.array(closes_raw, dtype=float)
                        start_price = float(closes_arr[-1])
                        rets = np.diff(closes_arr) / np.maximum(closes_arr[:-1], 1e-9)
                        vol = max(float(np.std(rets)) if len(rets) >= 2 else 0.02, 0.001)
                        horizon = min(len(closes_arr), 20)

                        def _run_path_integral():
                            paths = pi_engine.sample_paths(
                                start_price=start_price,
                                horizon=horizon,
                                volatility=vol,
                                drift=0.0,
                            )
                            best_idx, best_action = pi_engine.find_least_resistance_path(paths)
                            exp_path = pi_engine.expected_path(paths, temperature=1.0)
                            return {
                                "n_paths": len(paths),
                                "horizon": horizon,
                                "volatility": round(vol, 6),
                                "min_resistance_action": round(float(best_action), 6),
                                "expected_end_price": round(float(exp_path[-1]), 6),
                                "start_price": round(start_price, 6),
                            }

                        agi_path_integral = self._agi_enhance(
                            "enable_path_integral",
                            fn=_run_path_integral,
                            fallback=None,
                        )
            except Exception as e:
                logger.debug("[FO-AGI-B] path_integral fail: %s", e)

            # ============ 2. 三修饰子应用 ============
            modifiers_applied = False
            if alpha > 0 or beta > 0 or gamma > 0:
                from dreambuddy_evolution.engines.modifiers import apply_all_modifiers

                sentiment = kline_data.get("sentiment")
                capital_flow = kline_data.get("capital_flow")
                narrative = kline_data.get("narrative")
                if any(v is not None for v in [sentiment, capital_flow, narrative]):
                    r_vector_mod = apply_all_modifiers(
                        {
                            "R_up": r_vector["R_up"],
                            "R_down": r_vector["R_down"],
                            "R_smooth": r_vector["R_smooth"],
                            "R_flow": r_vector["R_flow"],
                            "R_reflexivity": r_vector["R_reflexivity"],
                        },
                        sentiment=sentiment,
                        capital_flow=capital_flow,
                        narrative=narrative,
                        alpha=alpha,
                        beta=beta,
                        gamma=gamma,
                    )
                    r_vector = {**r_vector, **r_vector_mod}
                    modifiers_applied = True

            # ============ 3. Level0 d* 计算 ============
            d_star_result = self._compute_d_star(r_vector)
            d_star = d_star_result["d_star"]
            # F4: wait 口径影子对比（EVOLUTION_DSTAR_WAIT_MODE 默认 legacy）
            _dstar_shadow = {
                "d_star_calibrated": d_star_result.get("d_star_calibrated"),
                "wait_mode": d_star_result.get("wait_mode"),
                "wait_mode_effective": d_star_result.get(
                    "wait_mode_effective"
                ),  # F10: auto 实际生效模式
                "wait_margin": d_star_result.get("wait_margin"),
                "costs": d_star_result.get("costs"),
                "costs_calibrated": d_star_result.get("costs_calibrated"),
                # F4.1 量纲归一化可观测（未启用时为 None / 1.0）
                "R_reflexivity_pct": d_star_result.get("R_reflexivity_pct"),
                "wait_scale": d_star_result.get("wait_scale"),
                # F10 auto 切换依据（监控用）
                "R_smooth": d_star_result.get("R_smooth"),
                "smooth_threshold": d_star_result.get("smooth_threshold"),
            }
            # ============ 3b. 路径发现层 ============
            path_info: dict[str, Any] = {
                "path_count": 0,
                "optimal_source": None,
                "optimal_score": 0.0,
                "validated": False,
                "low_conviction": False,
                "d_star_original": d_star,
                "d_star_adjusted": d_star,
                "primary_contradiction": None,
                "d_star_shadow": _dstar_shadow,
            }
            try:
                if (
                    r_vector
                    and r_vector.get("R_up") is not None
                    and r_vector.get("R_down") is not None
                ):
                    if d_star in ("long", "short"):
                        d_star, ri_path_adjusted, path_info = self._run_path_discovery(
                            symbol, r_vector, d_star, 0.5, kline_data
                        )
                    elif d_star == "WAIT":
                        _, _, _wait_info = self._run_path_discovery(
                            symbol, r_vector, "neutral", 0.5, kline_data
                        )
                        if isinstance(_wait_info, dict):
                            path_info.update(_wait_info)
            except Exception as e:
                logger.debug("[PathLayer] %s outer crash: %s", symbol, e)
            # 交易分支的 path_info 由 router 新建，需补回影子字段（监控/复盘依赖）
            if not path_info.get("d_star_shadow"):
                path_info["d_star_shadow"] = _dstar_shadow

            # ============ 3c. N3/N4/N5/N6/N7 语义节点事件 ============
            # N3 在 EngineRouter 内完成（开关 EVOLUTION_N3_HIGH_ORDER 默认 off，
            # 关闭时仅影子对比 n3_compare，不参与决策）
            _hif = path_info.get("high_order_factors")
            _rv_mod = path_info.get("r_vector_modulated") or {}
            if _rv_mod:
                r_vector.update(_rv_mod)
            _n3_on = bool(path_info.get("n3_enabled"))
            emit_stage(
                "N3",
                "pipeline.high_order_factors",
                symbol,
                "pass" if (_n3_on and _hif) else "skip",
                trace_id=_trace_id,
                data={
                    "enabled": _n3_on,
                    "high_order_factors": _hif or {},
                    "n3_compare": path_info.get("n3_compare") or {},
                },
            )
            emit_stage(
                "N4",
                "pipeline.path_discovery",
                symbol,
                "pass" if int(path_info.get("path_count") or 0) > 0 else "skip",
                trace_id=_trace_id,
                data={
                    "path_count": int(path_info.get("path_count") or 0),
                    "optimal_source": path_info.get("optimal_source"),
                    "optimal_score": path_info.get("optimal_score"),
                    "validated": bool(path_info.get("validated")),
                    "low_conviction": bool(path_info.get("low_conviction")),
                    "d_star_original": path_info.get("d_star_original"),
                    "d_star_adjusted": path_info.get("d_star_adjusted"),
                    "d_star_shadow": path_info.get("d_star_shadow") or {},
                },
            )
            _pc = path_info.get("primary_contradiction")
            _cv = path_info.get("cross_validation")
            emit_stage(
                "N5",
                "pipeline.primary_contradiction",
                symbol,
                "pass" if _pc else "skip",
                trace_id=_trace_id,
                data={"primary_contradiction": _pc or {}},
            )
            emit_stage(
                "N6",
                "pipeline.cross_validation",
                symbol,
                "pass" if _cv else "skip",
                trace_id=_trace_id,
                data={"cross_validation": _cv or {}},
            )
            _sv = path_info.get("statistical_validation") or {}
            emit_stage(
                "N7",
                "pipeline.statistical_validation",
                symbol,
                "pass" if _sv.get("validated") else "skip",
                trace_id=_trace_id,
                data={
                    "validated": bool(_sv.get("validated")),
                    "best_score": _sv.get("best_score"),
                    "score_gap": _sv.get("score_gap"),
                    "low_conviction": bool(_sv.get("low_conviction")),
                    "reason": _sv.get("reason"),
                },
            )

            # ============ 4. RippleEngine RI 检测 ============
            ess_dir = str(kline_data.get("ess_top_direction", "")).lower()
            source = {
                "symbol": symbol,
                "r_vector": r_vector,
                "ess_top_direction": ess_dir,
                "vol_5": kline_data.get("vol_5", 0),
                "vol_20": kline_data.get("vol_20", 1e-9),
                "liq_index_change": kline_data.get("liq_index_change", 0),
                "liq_accel": kline_data.get("liq_accel", 0.0),
                "scale_class": kline_data.get("scale_class", ""),
            }
            # 20 日已实现波动率动态校准放量门槛（替代固定 2.0）
            vol_threshold = self._ripple.calibrate_vol_threshold(kline_data.get("close"))
            # D 方案双门禁 OR + 路径归因（is_source / ripple_source_path / liq_floor_hit）
            _tagged = self._ripple.detect_ripple_source_tagged(
                source, vol_ratio_threshold=vol_threshold
            )
            is_source = bool(_tagged.get("is_source"))
            ripple_source_path = str(_tagged.get("ripple_source_path", "none"))
            ripple_ri = (
                self._ripple.compute_ri(kline_data.get("ripples", {})) if is_source else 0.50
            )
            # C 方案第二阶段：soft 模式下 dir_mismatch 解锁的源打 ri 折扣（FAIL-OPEN：
            # 缺字段/False 不打折），clamp 到 [0,1]，供 ri 与 signal_source 选择降权。
            dir_mismatch_penalty = bool(_tagged.get("dir_mismatch_penalty"))
            if dir_mismatch_penalty:
                ripple_ri = max(0.0, min(1.0, ripple_ri * self._dir_mismatch_ri_mult))

            # ============ 4b. ReflectionScanner ============
            reflection_ri = 0.50
            reflection_eligible = False
            try:
                scanner = self._get_reflection_scanner()
                if scanner is not None:
                    stats = scanner.get_coin_stats(symbol)
                    reflection_eligible = stats.get("eligible", False)
                    reflection_ri = stats.get("reflection_ri", 0.50)
            except Exception as e:
                logger.debug("[FO] reflection_scan fail: %s", e)

            ri = max(ripple_ri, reflection_ri)
            signal_source = "ripple" if ripple_ri >= reflection_ri else "reflection"

            # ============ AGI 增强点 C: UncertaintyQuantifier ============
            agi_uncertainty = None
            try:
                uq_inst = self._get_uncertainty_quant()
                if uq_inst is not None:
                    ensemble_std = abs(ripple_ri - reflection_ri)
                    feature_noise = max(0.0, 1.0 - ri)
                    agi_uncertainty = self._agi_enhance(
                        "enable_uncertainty_quant",
                        fn=uq_inst.quantify_uncertainty,
                        fallback=None,
                        prediction=ri,
                        ensemble_std=ensemble_std,
                        conformal_width=None,
                        feature_noise=feature_noise,
                    )
            except Exception as e:
                logger.debug("[FO-AGI-C] uncertainty fail: %s", e)

            # ============ AGI 增强点 D: MetaCognitionGate ============
            agi_gate_decision = None
            try:
                mcg_inst = self._get_meta_cognition_gate()
                if mcg_inst is not None and agi_uncertainty is not None:
                    unc_score = agi_uncertainty.get("uncertainty_score", 0.5)
                    agi_gate_decision = self._agi_enhance(
                        "enable_meta_cognition",
                        fn=mcg_inst.gate_decision,
                        fallback=None,
                        uncertainty_score=unc_score,
                        base_confidence=ri,
                        strategy_sharpe=None,
                        position_size=1.0,
                    )
            except Exception as e:
                logger.debug("[FO-AGI-D] gate_decision fail: %s", e)

            # ============ 5. 推断 + 动作（三层仓位分级） ============
            regime = str(kline_data.get("regime", "")).upper()
            _regime_position_mult = 1.0
            if regime in ("TREND_UP_STRONG", "STRONG_TREND_BULL"):
                _regime_position_mult = 1.20
            elif regime in ("TREND_UP_MILD", "TREND_BULL"):
                _regime_position_mult = 1.05
            elif regime in ("BREAKOUT",):
                _regime_position_mult = 1.10
            elif regime in ("RANGE_BOUND", "RANGING"):
                _regime_position_mult = 0.80
            elif regime in ("CONSOLIDATION", "MEAN_REVERTING"):
                _regime_position_mult = 0.70
            elif regime in ("VOLATILE_DROP", "STRONG_TREND_BEAR"):
                _regime_position_mult = 0.35
            elif regime in ("REVERSAL", "TREND_BEAR"):
                _regime_position_mult = 0.50

            PROBE_THRESHOLD = 0.50

            tier, base_position_mult = ri_tier(ri)

            # HOOD 复盘 P0-2：tier=trend 必须由日线三条件（站上支撑 + 连续 3 日不破 +
            # 回踩不破 + 价≥MA60）确认，未确认降级 trend_pending 且仓位乘数封顶 0.4。
            from dreambuddy_evolution.core.trend_confirmation import (
                downgrade_tier_if_unconfirmed,
            )

            tier, base_position_mult, _tc_info = downgrade_tier_if_unconfirmed(
                tier, base_position_mult, kline_data, symbol=symbol
            )

            position_mult = base_position_mult * _regime_position_mult

            # ============ T7: 40 宏观仓位带（默认 shadow，只观测不降权） ============
            # live 乘数链：position_mult = base × regime_mult × macro_mult
            # 13 position_modifier 在执行层最终钳位（不可放宽）
            try:
                _bridge = self._get_subsystem_bridge()
                if _bridge is not None:
                    _live = is_macro_constraint_live()
                    _mv = resolve_macro_mult(
                        position_mult,
                        _bridge.get_macro_mult(),
                        source=macro_mult_source(),
                        live=_live,
                    )
                    position_mult = _mv["position_mult"]
                    if not _live:
                        logger.info(
                            "[macro-shadow] %s macro_mult=%.2f position_mult=%.4f would_be=%.4f",
                            symbol,
                            _mv["macro_mult"],
                            position_mult,
                            _mv["signal_would_be"],
                        )
                    elif _mv["source"] in ("shadow", "entry"):
                        logger.info(
                            "[macro-converge] %s source=%s base=%.4f macro_mult=%.4f "
                            "signal_would=%.4f entry_would=%.4f applied=%s applied_at=%s",
                            symbol,
                            _mv["source"],
                            _mv["entry_would_be"],
                            _mv["macro_mult"],
                            _mv["signal_would_be"],
                            _mv["entry_would_be"],
                            _mv["applied"],
                            _mv.get("applied_at", ""),
                        )
            except Exception as _e:
                logger.debug("[FO-T7] macro_mult apply fail: %s", _e)

            # ============ AGI 增强点 E: PatternDetector + RegimeClassifier ============
            agi_pattern = None
            agi_btc_regime = None
            try:
                closes_raw = kline_data.get("close", [])
                if isinstance(closes_raw, (list, np.ndarray)) and len(closes_raw) >= 30:
                    pd_inst = self._get_pattern_detector()
                    if pd_inst is not None:
                        klines_for_pattern = [{"close": float(c)} for c in closes_raw]
                        agi_pattern = self._agi_enhance(
                            "enable_pattern_detection",
                            fn=pd_inst.bcrm_technical_assessment,
                            fallback=None,
                            klines=klines_for_pattern,
                        )
                        if agi_pattern and agi_pattern.get("is_reversal_signal"):
                            logger.info(
                                "[AGI-E] %s pattern=%s dir=%s conf=%.2f factor=%.2f",
                                symbol,
                                agi_pattern.get("pattern"),
                                agi_pattern.get("direction"),
                                agi_pattern.get("confidence", 0),
                                agi_pattern.get("pattern_factor", 0),
                            )
                btc_rets = kline_data.get("btc_returns", [])
                spy_rets = kline_data.get("spy_returns", [])
                if btc_rets and spy_rets:
                    rc_inst = self._get_regime_classifier()
                    if rc_inst is not None:
                        agi_btc_regime = self._agi_enhance(
                            "enable_btc_regime_classifier",
                            fn=rc_inst.classify,
                            fallback="NEUTRAL",
                            btc_returns=btc_rets,
                            spy_returns=spy_rets,
                        )
                        if agi_btc_regime and agi_btc_regime != "NEUTRAL":
                            _bridge = self._get_subsystem_bridge()
                            if _bridge is not None:
                                _bridge.set_btc_regime(agi_btc_regime)
            except Exception as e:
                logger.debug("[FO-AGI-E] pattern/regime fail: %s", e)

            self._last_agi_pattern = agi_pattern
            inference_formed = ri >= PROBE_THRESHOLD
            _upstream_decision_id = str(
                kline_data.get("upstream_decision_id") or kline_data.get("decision_id") or ""
            ).strip()
            if not _upstream_decision_id:
                from dreambuddy_evolution.execution.decision_signal import (
                    _new_decision_id,
                    _utc_now,
                )

                _upstream_decision_id = _new_decision_id(symbol, "open", _utc_now())
                kline_data["upstream_decision_id"] = _upstream_decision_id
            try:
                _case_count, _case_source = (
                    self._exploration_store.case_count()
                    if self._exploration_store is not None
                    else (None, "unknown")
                )
            except Exception as exc:
                # Admission annealing is advisory.  An unavailable store must
                # not turn a valid normal-chain signal into a dropped cycle.
                _case_count, _case_source = None, "unknown"
                self._exploration_store_error = type(exc).__name__
                logger.warning(
                    "[EXPLORATION] case baseline unavailable %s: %s",
                    _upstream_decision_id,
                    exc,
                )
            exploration = self._exploration_policy.evaluate_admission(
                ri,
                case_count=_case_count,
                case_count_source=_case_source,
                normal_probe_threshold=PROBE_THRESHOLD,
            )
            _ftc_track = str(kline_data.get("top_ftc_track") or "").strip()
            exploration.update(
                case_count=_case_count,
                case_count_source=_case_source,
                upstream_decision_id=_upstream_decision_id,
                ftc_id=str(kline_data.get("top_ftc") or ""),
                ftc_track=_ftc_track,
                ftc_direction=str(kline_data.get("top_ftc_direction") or ""),
                ftc_confidence=kline_data.get("top_ftc_confidence"),
                ftc_rule_version=str(kline_data.get("top_ftc_rule_version") or ""),
                ftc_shadow_direction=str(kline_data.get("top_ftc_direction") or ""),
                ftc_selection_mode=str(
                    kline_data.get("top_ftc_selection_mode")
                    or ("pipeline_top" if kline_data.get("top_ftc") else "none")
                ),
                ftc_selection_reason=str(kline_data.get("top_ftc_selection_reason") or ""),
                ftc_candidates=list(kline_data.get("top_ftc_candidates") or []),
                ftc_candidate_reasons=dict(kline_data.get("top_ftc_candidate_reasons") or {}),
                epsilon_ftc=float(kline_data.get("top_ftc_epsilon") or 0.0),
                track_multiplier_shadow={
                    "exploit": 1.0,
                    "mixed": 0.5,
                    "explore": 0.2,
                    "discard": 0.0,
                }.get(_ftc_track, 1.0),
                track_sizing_applied=str(os.getenv("EVOLUTION_FTC_TRACK_SIZING_ENABLED", "0"))
                .strip()
                .lower()
                in {"1", "true", "yes", "on"},
            )
            exploration["track_multiplier"] = (
                exploration["track_multiplier_shadow"]
                if exploration["track_sizing_applied"]
                else 1.0
            )
            if self._exploration_store is not None and _upstream_decision_id:
                try:
                    _decision_record = self._exploration_store.get_or_create(
                        _upstream_decision_id,
                        {
                            **exploration,
                            "symbol": symbol,
                            "direction": d_star,
                            "signal_ri": ri,
                            "d_star": d_star,
                            "action": d_star,
                            "ess_id": str(kline_data.get("ess_top1_id", "") or ""),
                            "cluster_id": str(kline_data.get("cluster_id", "") or ""),
                            "cbr_sim": kline_data.get("cbr_sim"),
                            "cbr_top1_outcome": str(
                                kline_data.get("cbr_top1_outcome") or "unknown"
                            ),
                        },
                    )
                    exploration["selection_reused"] = not bool(_decision_record.get("created"))
                    _saved_snapshot = _decision_record.get("snapshot") or {}
                    if _decision_record.get("created") is False and _saved_snapshot:
                        # 整份首次快照恢复，避免新增审计字段后逐字段漏恢复。
                        # 只覆盖探索命名空间；主 action/direction/RI 仍由本次主链计算。
                        exploration.update(_saved_snapshot)
                        exploration.update(
                            upstream_decision_id=_upstream_decision_id,
                            exploration_enabled=bool(_decision_record.get("exploration_enabled")),
                            normal_probe_threshold=float(
                                _decision_record.get("normal_probe_threshold")
                                if _decision_record.get("normal_probe_threshold") is not None
                                else _saved_snapshot.get("normal_probe_threshold", 0.50)
                            ),
                            case_count=_decision_record.get("case_count"),
                            case_count_source=str(
                                _decision_record.get("case_count_source") or "unknown"
                            ),
                            admission_mode=str(_decision_record.get("admission_mode") or "normal"),
                            admission_reason=str(_decision_record.get("admission_reason") or ""),
                            epsilon_admission=self._snapshot_float(
                                _decision_record.get("epsilon_admission"), 0.0
                            ),
                            epsilon=self._snapshot_float(
                                _saved_snapshot.get("epsilon"),
                                self._snapshot_float(
                                    _decision_record.get("epsilon_admission"), 0.0
                                ),
                            ),
                            ftc_id=str(_decision_record.get("ftc_id") or ""),
                            ftc_track=str(_decision_record.get("ftc_track") or ""),
                            ftc_selection_mode=str(
                                _decision_record.get("ftc_selection_mode") or "none"
                            ),
                            epsilon_ftc=self._snapshot_float(
                                _decision_record.get("epsilon_ftc"), 0.0
                            ),
                            track_multiplier=self._snapshot_float(
                                _decision_record.get("track_multiplier"), 1.0
                            ),
                            selection_reused=True,
                        )
                except Exception as exc:
                    exploration["reason"] = "state_unavailable"
                    exploration["state_error"] = type(exc).__name__
                    exploration["snapshot_status"] = "state_unavailable"
                    self._exploration_store_error = type(exc).__name__
                    logger.warning(
                        "[EXPLORATION] decision snapshot unavailable %s: %s",
                        _upstream_decision_id,
                        exc,
                    )
            elif self._exploration_store_error:
                exploration["reason"] = "state_unavailable"
                exploration["state_error"] = self._exploration_store_error
                exploration["snapshot_status"] = "state_unavailable"
            elif self._exploration_store is not None:
                exploration["snapshot_status"] = "missing_upstream_decision_id"

            if self._ftc_feedback is not None and _upstream_decision_id:
                _ftc_direction = str(exploration.get("ftc_direction") or "").lower()
                if exploration.get("ftc_id") and _ftc_direction in {"long", "short"}:
                    try:
                        _decision_price, _ = self._extract_price_atr_pct(kline_data)
                        _observed_at, _time_source = _decision_market_time(kline_data)
                        exploration["ftc_observed_at_source"] = _time_source
                        if _observed_at is None:
                            exploration["ftc_direction_status"] = "missing_event_time"
                        else:
                            self._ftc_feedback.observe_direction(
                                _upstream_decision_id,
                                ftc_id=str(exploration["ftc_id"]),
                                symbol=symbol,
                                direction=_ftc_direction,
                                observed_at=_observed_at,
                                entry_px=_decision_price or None,
                            )
                            exploration["ftc_direction_status"] = "observed"
                    except Exception as exc:
                        exploration["ftc_direction_status"] = "unavailable"
                        logger.warning(
                            "[EXPLORATION] FTC direction observation failed %s: %s",
                            _upstream_decision_id,
                            exc,
                        )

            if exploration.get("admission_mode") == "shadow_below_threshold":
                inference_formed = False
                exploration["shadow_recorded"] = False
                if self._exploration_store is not None and _upstream_decision_id:
                    try:
                        _shadow_observed_at, _shadow_time_source = _decision_market_time(kline_data)
                        _shadow_price, _ = self._extract_price_atr_pct(kline_data)
                        exploration["shadow_recorded"] = (
                            self._exploration_store.record_admission_shadow(
                                _upstream_decision_id,
                                {
                                    **exploration,
                                    "symbol": symbol,
                                    "direction": d_star,
                                    "signal_ri": ri,
                                    "observed_at_epoch": _shadow_observed_at,
                                    "observed_at_source": _shadow_time_source,
                                    "entry_px": _shadow_price or None,
                                    "horizons_min": [60, 240, 1440],
                                    "evaluation_only": "admission_shadow",
                                    "counts_as_live_case": False,
                                },
                            )
                        )
                        if _shadow_observed_at is None:
                            exploration["shadow_status"] = "missing_event_time"
                    except Exception as exc:
                        exploration["shadow_status"] = "unavailable"
                        logger.warning(
                            "[EXPLORATION] admission shadow unavailable %s: %s",
                            _upstream_decision_id,
                            exc,
                        )

            action = "WAIT"
            auto_execute = False
            aligned = False

            # ============ 宏观事件过滤器 ============
            _macro_source_tag: str | None = None
            _macro_dir, _macro_conv, _macro_info = self._apply_macro_event_filter(
                kline_data, d_star, ri
            )
            if _macro_info.get("active"):
                try:
                    from dreambuddy_evolution.agi_config import is_enabled as _is_en

                    if _is_en("enable_conviction_position_mapper"):
                        _pp = _macro_info.get("position_params") or {}
                        _macro_tier = str(_pp.get("tier", "") or "").lower()
                        if _macro_tier in ("trend_set", "trend"):
                            tier = "trend"
                            base_position_mult = 1.0
                        elif _macro_tier == "standard":
                            tier = "standard"
                            base_position_mult = 0.7
                        # P0-2：宏观 remap 后同样要过日线三条件确认，防止绕过降级
                        tier, base_position_mult, _ = downgrade_tier_if_unconfirmed(
                            tier, base_position_mult, kline_data, symbol=symbol
                        )
                        position_mult = base_position_mult * _regime_position_mult
                        # T7: tier 重映射后走统一入口再决策 40 macro_mult（shadow/entry 可对比/收敛）
                        try:
                            _bridge = self._get_subsystem_bridge()
                            if _bridge is not None and is_macro_constraint_live():
                                _mv = resolve_macro_mult(
                                    position_mult,
                                    _bridge.get_macro_mult(),
                                    source=macro_mult_source(),
                                    live=True,
                                )
                                position_mult = _mv["position_mult"]
                                if _mv["source"] in ("shadow", "entry"):
                                    logger.info(
                                        "[macro-converge] %s(tier) source=%s base=%.4f "
                                        "macro_mult=%.4f signal_would=%.4f entry_would=%.4f applied=%s",
                                        symbol,
                                        _mv["source"],
                                        _mv["entry_would_be"],
                                        _mv["macro_mult"],
                                        _mv["signal_would_be"],
                                        _mv["entry_would_be"],
                                        _mv["applied"],
                                    )
                        except Exception:
                            pass
                except Exception as _e:
                    logger.debug("[FO-MacroFilter] conviction tier remap fail: %s", _e)
                if _macro_info.get("direction") == d_star and d_star in ("long", "short"):
                    _macro_source_tag = "event_arbitrage"

            if (
                inference_formed
                and exploration.get("allowed_to_order", True)
                and d_star in ("long", "short")
            ):
                aligned = (d_star == ess_dir) if ess_dir else True
                if not aligned:
                    # 可观测性：方向错配是"d* 有方向但不出信号"的主因之一
                    logger.info(
                        "[ALIGN] %s d_star=%s ess_dir=%s ri=%.3f tier=%s → WAIT（方向错配）",
                        symbol,
                        d_star,
                        ess_dir or "-",
                        ri,
                        tier,
                    )
                if aligned:
                    # 43 仅通过仓位带/配比影响决策，不直接拦截 23 开仓
                    action = d_star
                    if self.mode == "Phase2":
                        # 23 决策信号的价格锚点（供 SL/TP 定价，缺失时执行侧兜底）
                        _signal_price, _signal_atr_pct = self._extract_price_atr_pct(kline_data)
                        auto_execute = True
                    _learning_snapshot: dict[str, Any] = {}
                    _decision_id = self._store_pre_trade_snapshot(
                        symbol,
                        action,
                        d_star,
                        ess_dir,
                        ri,
                        position_mult,
                        ess_id=str(kline_data.get("ess_top1_id", "") or ""),
                        cluster_id=str(kline_data.get("cluster_id", "") or ""),
                        cbr_sim=kline_data.get("cbr_sim"),
                        cbr_top1_outcome=str(kline_data.get("cbr_top1_outcome") or "unknown"),
                        decision_id=_upstream_decision_id,
                        snapshot_out=_learning_snapshot,
                    )
                    if self._exploration_store is not None and _decision_id:
                        try:
                            self._exploration_store.attach_learning_snapshot(
                                _decision_id, _learning_snapshot
                            )
                        except Exception as exc:
                            exploration["learning_snapshot_status"] = "unavailable"
                            logger.warning(
                                "[EXPLORATION] learning snapshot unavailable %s: %s",
                                _decision_id,
                                exc,
                            )
                    _l4_v_pre = 0.0
                    try:
                        _p = self._get_evolution_pipeline()
                        if _p is not None:
                            _l4_v_pre = float(_p.bellman.get_v(symbol))
                    except Exception as _e:  # noqa: BLE001
                        logger.debug("[FO] l4_v pre-read fail: %s", _e)
                    self._trigger_build_position(
                        symbol,
                        action,
                        d_star,
                        ri,
                        position_mult,
                        tier,
                        source_tag=_macro_source_tag,
                        price=_signal_price,
                        atr_pct=_signal_atr_pct,
                        regime=regime,
                        l4_v=_l4_v_pre,
                        path_info=path_info,
                        trace_id=_trace_id,
                        decision_id=_decision_id,
                        exploration=exploration,
                    )
                    if self.mode == "MVP" and ri >= 0.75:
                        pass

            # ============ L3/L4/AGI-H/I ============
            agi_transfer = None
            agi_counterfactual = None
            l3_sample_count = 0
            l4_v = 0.0
            try:
                _pipeline = self._get_evolution_pipeline()
                if _pipeline is not None:
                    _l3_state = {
                        "R_up": r_vector.get("R_up"),
                        "R_down": r_vector.get("R_down"),
                        "R_smooth": r_vector.get("R_smooth"),
                        "R_flow": r_vector.get("R_flow"),
                        "R_reflexivity": r_vector.get("R_reflexivity"),
                        "quality_score": r_vector.get("quality_score"),
                    }
                    _pipeline.shadow_rl.record(
                        symbol=symbol,
                        state=_l3_state,
                        action=action,
                        reward=0.0,
                        next_state={},
                    )
                    l3_sample_count = _pipeline.shadow_rl.sample_count()
                    try:
                        _last_pc = getattr(_pipeline, "_last_primary_contradiction", None)
                        _dir_map = {
                            "bull": "long",
                            "bear": "short",
                            "long": "long",
                            "short": "short",
                        }
                        _pc_dir = _dir_map.get((_last_pc or {}).get("direction", ""), "")
                        if _last_pc and _pc_dir in ("long", "short"):
                            _open_raw = kline_data.get("open", 0)
                            _close_raw = kline_data.get("close", 0)
                            if isinstance(_open_raw, (list, tuple)):
                                _open_px = float(_open_raw[-1]) if _open_raw else 0.0
                            elif hasattr(_open_raw, "size") and hasattr(_open_raw, "__getitem__"):
                                _open_px = float(_open_raw[-1]) if len(_open_raw) > 0 else 0.0
                            else:
                                _open_px = float(_open_raw or 0)
                            if isinstance(_close_raw, (list, tuple)):
                                _close_px = float(_close_raw[-1]) if _close_raw else 0.0
                            elif hasattr(_close_raw, "size") and hasattr(_close_raw, "__getitem__"):
                                _close_px = float(_close_raw[-1]) if len(_close_raw) > 0 else 0.0
                            else:
                                _close_px = float(_close_raw or 0)
                            if _open_px > 0:
                                _pct = (_close_px - _open_px) / _open_px
                                _aligned = (_pct > 0 and _pc_dir == "long") or (
                                    _pct < 0 and _pc_dir == "short"
                                )
                                _pipeline._incremental_feedback(_last_pc, _aligned, _pct)
                    except Exception as e:
                        logger.debug("[FO] 主矛盾增量反馈 fail: %s", e)
                    try:
                        _tl = _pipeline._get_transfer_learner()
                        if _tl is not None:
                            _s_rets = kline_data.get("source_returns", [])
                            _t_rets = kline_data.get("target_returns", [])
                            _c_rets = kline_data.get("control_returns", [])
                            if _s_rets and _t_rets and _c_rets:
                                agi_transfer = self._agi_enhance(
                                    "enable_transfer_learning",
                                    fn=_tl.transfer_pattern,
                                    fallback=None,
                                    source_asset=kline_data.get("source_asset", "BTC"),
                                    target_asset=symbol,
                                    source_returns=np.array(_s_rets, dtype=float),
                                    target_returns=np.array(_t_rets, dtype=float),
                                    control_returns=np.array(_c_rets, dtype=float),
                                )
                    except Exception as _h:
                        logger.debug("[FO-AGI-H] transfer fail: %s", _h)
                    try:
                        _cf = _pipeline._get_counterfactual()
                        if _cf is not None:
                            _t_rets = kline_data.get("target_returns", [])
                            _c_rets = kline_data.get("control_returns", [])
                            if _t_rets and _c_rets:
                                agi_counterfactual = self._agi_enhance(
                                    "enable_counterfactual",
                                    fn=_cf.what_if_no_trade,
                                    fallback=None,
                                    target_returns=np.array(_t_rets, dtype=float),
                                    control_returns=np.array(_c_rets, dtype=float),
                                    actual_pnl=kline_data.get("actual_pnl", 0.0),
                                )
                    except Exception as _i:
                        logger.debug("[FO-AGI-I] counterfactual fail: %s", _i)
                    # T14: Bellman reward 使用真实 PnL（tanh(pnl/0.02)），
                    # actual_pnl 为 0/不可用时 fallback 到 quality_score-0.5
                    try:
                        import math as _math_bell

                        _pnl = float(kline_data.get("actual_pnl", 0.0) or 0.0)
                        _bellman_r = (
                            _math_bell.tanh(_pnl / 0.02)
                            if _pnl != 0.0
                            else float(r_vector.get("quality_score", 0.5)) - 0.5
                        )
                    except Exception:
                        _bellman_r = float(r_vector.get("quality_score", 0.5)) - 0.5
                    _pipeline.bellman.td_update(symbol, reward=_bellman_r, next_symbol=symbol)
                    l4_v = _pipeline.bellman.get_v(symbol)
            except Exception as _e:
                logger.warning("[FO] L3/L4/AGI-H/I record crash(FAIL-OPEN): %s", _e)

            # ============ N9 L3/L4 记录观测（含 ri/tier 诊断字段）============
            _v5_diag = float(kline_data.get("vol_5") or 0)
            _v20_diag = float(kline_data.get("vol_20") or 0)
            _vol_ratio_diag = round(_v5_diag / _v20_diag, 4) if _v20_diag > 0 else None
            emit_stage(
                "N9",
                "pipeline.l3_l4_record",
                symbol,
                "pass" if int(l3_sample_count or 0) > 0 else "skip",
                trace_id=_trace_id,
                data={
                    "l3_sample_count": int(l3_sample_count or 0),
                    "l4_v": round(float(l4_v or 0.0), 6),
                    "ri": round(float(ri), 4),
                    "tier": tier,
                    "ess_top_direction": str(kline_data.get("ess_top_direction") or ""),
                    "vol_ratio": _vol_ratio_diag,
                    "vol_threshold": round(float(vol_threshold), 4),
                    # 诊断增强（fail-open：缺数据落 None，不编造）：
                    # 补 ripple 判定关键输入，便于定位 is_source=False 的具体拦截项
                    "liq_index_change": (
                        round(float(kline_data["liq_index_change"]), 6)
                        if isinstance(kline_data.get("liq_index_change"), (int, float))
                        else None
                    ),
                    "scale_class": str(kline_data.get("scale_class") or "") or None,
                    "r_up": (
                        round(float(r_vector.get("R_up")), 6)
                        if isinstance(r_vector.get("R_up"), (int, float))
                        else None
                    ),
                    "r_down": (
                        round(float(r_vector.get("R_down")), 6)
                        if isinstance(r_vector.get("R_down"), (int, float))
                        else None
                    ),
                    "ripple_is_source": bool(is_source),
                    "ripple_ri": round(float(ripple_ri), 4),
                    "reflection_ri": round(float(reflection_ri), 4),
                    "reflection_eligible": bool(reflection_eligible),
                    # D 方案归因：ripple 源由哪条门禁触发（liq_accel/vol_proxy/both/none）
                    "ripple_source_path": ripple_source_path,
                    "liq_accel": (
                        round(float(kline_data["liq_accel"]), 6)
                        if isinstance(kline_data.get("liq_accel"), (int, float))
                        else None
                    ),
                    "liq_floor_hit": bool(_tagged.get("liq_floor_hit")),
                    "vol_proxy_hit": bool(_tagged.get("vol_proxy_hit")),
                    "dir_mismatch_penalty": dir_mismatch_penalty,
                },
            )

            # ===== entry23 独立心跳（29 影子状态已退役）=====
            try:
                self._write_heartbeat(symbol)
            except Exception as _e:
                logger.warning("[Heartbeat] integration crash (FAIL-OPEN): %s", _e)

            # ============ N8 决策节点事件（含主动 WAIT 归因） ============
            _wait_reason = ""
            if action == "WAIT":
                if not inference_formed:
                    _wait_reason = "low_ri"
                elif d_star not in ("long", "short"):
                    _wait_reason = "d_star_wait"
                elif not aligned:
                    _wait_reason = "direction_conflict"
                else:
                    _wait_reason = "unknown"
            emit_stage(
                "N8",
                "pipeline.decision",
                symbol,
                "skip" if action == "WAIT" else "pass",
                trace_id=_trace_id,
                data={
                    "action": action,
                    "d_star": d_star,
                    "ri": round(float(ri), 6),
                    "tier": tier,
                    "aligned": bool(aligned),
                    "reason_category": _wait_reason,
                },
            )

            return {
                "symbol": symbol,
                "trace_id": _trace_id,
                "r_vector": r_vector,
                "d_star": d_star,
                "action": action,
                "ri": ri,
                "ripple_ri": ripple_ri,
                "reflection_ri": reflection_ri,
                "reflection_eligible": reflection_eligible,
                "signal_source": signal_source,
                "tier": tier,
                "position_mult": round(position_mult, 4),
                "regime": regime,
                "regime_position_mult": round(_regime_position_mult, 4),
                "modifiers_applied": modifiers_applied,
                "auto_execute": auto_execute,
                "inference_formed": inference_formed,
                "exploration": exploration,
                "is_ripple_source": is_source,
                "ripple_source_path": ripple_source_path,
                "liq_floor_hit": bool(_tagged.get("liq_floor_hit")),
                "dir_mismatch_penalty": dir_mismatch_penalty,
                "agi_signature": agi_signature,
                "agi_pattern": agi_pattern,
                "agi_btc_regime": agi_btc_regime,
                "agi_path_integral": agi_path_integral,
                "agi_uncertainty": agi_uncertainty,
                "agi_gate_decision": agi_gate_decision,
                "path_info": path_info,
                "l3_sample_count": l3_sample_count,
                "l4_v": round(l4_v, 6),
                "agi_transfer": agi_transfer,
                "agi_counterfactual": agi_counterfactual,
                "elastic_position_mult": path_info.get("elastic_position_mult"),
                "structural_break": path_info.get("structural_break"),
                "shift_result": path_info.get("shift_result"),
            }
        except Exception as e:
            logger.warning("[FO] on_kline_close crash: %s", e)
            return {
                "symbol": str(kline_data.get("symbol", "UNKNOWN")),
                "r_vector": {},
                "d_star": "WAIT",
                "action": "WAIT",
                "ri": 0.50,
                "ripple_ri": 0.50,
                "reflection_ri": 0.50,
                "reflection_eligible": False,
                "signal_source": "none",
                "modifiers_applied": False,
                "auto_execute": False,
                "inference_formed": False,
                "is_ripple_source": False,
                "ripple_source_path": "none",
                "liq_floor_hit": False,
                "dir_mismatch_penalty": False,
                "agi_signature": None,
                "agi_pattern": None,
                "agi_btc_regime": None,
                "agi_path_integral": None,
                "agi_uncertainty": None,
                "agi_gate_decision": None,
                "path_info": {},
                "l3_sample_count": 0,
                "l4_v": 0.0,
                "agi_transfer": None,
                "agi_counterfactual": None,
                "elastic_position_mult": None,
                "structural_break": None,
                "shift_result": None,
            }
