"""
DataPipelineAdapter — 统一数据管线装配器
SPEC §3

将所有数据源组装为 KlineEventHandler.on_kline_close() 所需的 kline_data dict
FAIL-OPEN: 任一适配器异常 → 该字段缺失 → R 向量该维度走 0.5 兜底
性能预算: <1s
"""

from __future__ import annotations

import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from ..core.event_window_tracker import EventWindowTracker
from ..core.general_event_window_tracker import GeneralEventWindowTracker
from .capital_rotation import CapitalRotationAdapter
from .cognitive_bridge import CognitiveBridge
from .coin_scanner import CoinScanner
from .data_center import DataCenterAdapter
from .ess_provider import ESSDirectionProvider
from .ftc_executor import evaluate_ftc
from .ftc_orchestrator import FTCOrchestrator
from .narrative_adapter import NarrativeAdapter
from .okx_market import OKXMarketAdapter
from .path_library import PathLibrary
from .ripple_provider import RippleDataProvider
from .sentiment_bridge import SentimentBridge
from .subsystem_bridge import SubSystemBridge
from .traditional_finance import TraditionalFinanceBridge

logger = logging.getLogger(__name__)


def select_ftc_for_bar(
    orchestrator: Any,
    *,
    symbol: str,
    upstream_decision_id: str = "",
    seed: int | None = None,
    execution_mode: str = "shadow",
) -> dict[str, Any]:
    """Select one FTC for audit/shadow feedback, never for main direction."""
    import os

    if str(os.getenv("EVOLUTION_FTC_KILL_SWITCH", "0")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return {
            "top_ftc": "",
            "top_ftc_track": "",
            "top_ftc_direction": "",
            "top_ftc_selection_mode": "disabled",
            "top_ftc_selection_reason": "ftc_kill_switch",
            "top_ftc_epsilon": 0.0,
            "top_ftc_candidates": [],
        }
    if orchestrator is None:
        return {
            "top_ftc": "",
            "top_ftc_selection_mode": "unavailable",
            "top_ftc_selection_error": "ftc_orchestrator_unavailable",
        }
    if seed is None and upstream_decision_id:
        import hashlib

        digest = hashlib.sha256(str(upstream_decision_id).encode("utf-8")).digest()
        seed = int.from_bytes(digest[:8], "big") & 0x7FFFFFFF
    try:
        selection = orchestrator.select_ftc(
            top_n=1,
            seed=seed,
            context={"market": symbol, "execution_mode": execution_mode},
        )
        primary = getattr(selection, "primary", None)
        if primary is None and selection:
            primary = selection[0]
        metadata = selection.to_dict() if hasattr(selection, "to_dict") else {}
        candidate_reasons = dict(
            getattr(selection, "candidate_reasons", None) or metadata.get("candidate_reasons") or {}
        )
        reason = str(getattr(selection, "reason", "") or metadata.get("reason", ""))
        return {
            "top_ftc": str(getattr(primary, "ftc_id", "") or ""),
            "top_ftc_track": str(getattr(primary, "track", "") or ""),
            "top_ftc_direction": "",
            "top_ftc_ess": getattr(primary, "ess", None),
            "top_ftc_selection_mode": str(
                getattr(selection, "selection_mode", "")
                or metadata.get("selection_mode")
                or "unknown"
            ),
            "top_ftc_selection_reason": reason,
            "top_ftc_epsilon": float(getattr(selection, "epsilon", 0.0) or 0.0),
            "top_ftc_candidates": list(
                getattr(selection, "candidates", None) or metadata.get("candidates") or []
            ),
            "top_ftc_candidate_reasons": candidate_reasons,
            "top_ftc_rule_version": str(
                getattr(selection, "rule_version", "") or metadata.get("rule_version", "")
            ),
            "ftc_explore_candidate_empty": bool(
                getattr(selection, "explore_candidate_empty", False)
                or reason == "explore_candidate_empty"
            ),
        }
    except Exception as exc:  # noqa: BLE001 - FTC is advisory only
        logger.warning("[FO] FTC selection failed(FAIL-OPEN): %s", exc)
        return {
            "top_ftc": "",
            "top_ftc_selection_mode": "unavailable",
            "top_ftc_selection_error": f"{type(exc).__name__}: {exc}"[:500],
        }


class DataPipelineAdapter:
    """统一数据管线装配器"""

    def __init__(
        self,
        okx_client: Any,
        trader: Any = None,
        data_center_db: str | None = None,
        gene_data_root: str | None = None,
        sentiment_engine: Any = None,
        min_sample: int = 0,  # Phase 0 降级
        cognitive_db: str | None = None,
        cognitive_enabled: bool = False,  # Phase 3 解冻前默认关闭
        ftc_orchestrator: FTCOrchestrator | None = None,
        ftc_state_path: str | None = None,
    ) -> None:
        self._okx = OKXMarketAdapter(okx_client)
        self._data_center = DataCenterAdapter(data_center_db) if data_center_db else None
        self._sentiment = SentimentBridge(
            data_center_db=data_center_db,
            sentiment_engine=sentiment_engine,
        )
        self._ess = (
            ESSDirectionProvider(gene_data_root, min_sample=min_sample) if gene_data_root else None
        )
        self._subsystem = SubSystemBridge(trader)
        self._cognitive = CognitiveBridge(db_path=cognitive_db, enabled=cognitive_enabled)
        # Phase 2: odaily 叙事标签库（data_center_db 存在时启用）
        self._narrative = NarrativeAdapter(db_path=data_center_db) if data_center_db else None
        # Phase 4: 涟漪关联币数据提供器
        self._ripple = RippleDataProvider(okx_client)
        # Phase 5: 资金轮动检测器（UNI/PUMP 案例抽象）
        self._rotation = CapitalRotationAdapter(okx_client)
        # Phase 6: 传统金融桥接器（Regime/Kelly/Vol缩放/Sharpe）
        self._trad_fin = TraditionalFinanceBridge()
        # Phase 7: 最优路径库（传统/加密成熟经验参考，盈亏评分验证）
        self._path_lib = PathLibrary()
        # Phase 8: 全市场币种扫描器（50+ OKX 币种，信号发现）
        self._coin_scanner = CoinScanner(okx_client)
        # Phase 4(FTC): 金融思维链编排器 — 自进化最优路径
        try:
            self._ftc_orch = ftc_orchestrator or FTCOrchestrator(
                path_library=self._path_lib, state_path=ftc_state_path
            )
            if ftc_orchestrator is None:
                self._ftc_orch.initialize_seeds()
                # 回测只更新合成证据，不覆盖在线方向/执行统计。
                self._ftc_orch.run_backtest_all(symbol="BTC")
        except Exception as _e:
            logger.warning("[FO] FTCOrchestrator init failed: %s", _e)
            self._ftc_orch = None
        # Phase 9: 事件驱动策略 — FOMC 周期 + 宏观事件注入
        self._event_tracker = EventWindowTracker()
        # SPEC-Phase2 §8.3: 通用事件窗口追踪器（tech_upgrade/congressional_hearing 等轨道A事件）
        self._general_event_tracker = GeneralEventWindowTracker()

    def assemble(self, symbol: str, inst_id: str) -> dict[str, Any]:
        """
        组装完整 kline_data dict。

        Returns dict with all fields KlineEventHandler expects (失败的 key 缺失)。
        """
        t0 = time.time()
        kline_data: dict[str, Any] = {"symbol": symbol}

        # 1. OKX 行情 (kline + ticker + positions)
        try:
            okx_data = self._okx.fetch(symbol, inst_id, limit=200)
            kline_data.update(okx_data)
        except Exception as e:
            logger.warning("[FO] OKXMarketAdapter crash: %s", e)

        # 1b. 日线序列（趋势确认三条件专用，P0-2）：1H 主链无法提供 60 日 MA，
        #     必须单独拉 1D；失败不阻塞（下游 FAIL-CLOSED → trend_pending）。
        try:
            _daily = self._okx.get_kline(inst_id, bar="1D", limit=200)
            if isinstance(_daily, dict) and _daily.get("ok"):
                _candles = list(reversed(_daily.get("candles") or []))
                kline_data["daily_high"] = [float(c["h"]) for c in _candles]
                kline_data["daily_close"] = [float(c["c"]) for c in _candles]
        except Exception as e:
            logger.debug("[FO] daily kline for trend-confirm unavailable: %s", e)

        # 2. data_center.db 衍生品数据
        if self._data_center is not None:
            try:
                dc_data = self._data_center.query_latest_derivatives(symbol)
                kline_data.update(dc_data)
            except Exception as e:
                logger.warning("[FO] DataCenterAdapter crash: %s", e)
            # A1 斜率指标（D 方案双门禁 A 路输入）：数据不足/失败 → 0.0，A 路静默不阻塞
            try:
                kline_data["liq_accel"] = self._data_center.query_liq_accel(symbol)
            except Exception:
                kline_data["liq_accel"] = 0.0

        # 2b. 🆕 P1: 扩展数据源 — ETF/情绪/链上/期权/COT/Coinglass
        #     字段名对齐下游消费方（ExogenousStrengthEvaluator / ThreeFactorShort 等）
        if self._data_center is not None:
            try:
                # ETF 资金流 → etf_net_flow (float, 下游 ESE._eval_fundamental 期望)
                etf_data = self._data_center.query_etf_flow()
                if etf_data:
                    # 提取总净流入数值
                    etf_net = (
                        etf_data.get("total_net_flow")
                        or etf_data.get("net_flow")
                        or etf_data.get("total_inflow")
                        or 0.0
                    )
                    kline_data["etf_net_flow"] = float(etf_net)
                    kline_data["etf_flow_detail"] = etf_data
            except Exception as e:
                logger.debug("[FO] query_etf_flow fail: %s", e)
            try:
                # F&G 情绪指数 → fear_greed_value (float, 0-100)
                fg_data = self._data_center.query_fear_greed()
                if fg_data:
                    kline_data["fear_greed_value"] = float(fg_data.get("fear_greed", 0))
            except Exception as e:
                logger.debug("[FO] query_fear_greed fail: %s", e)
            try:
                # BTC 链上深度 → 展平为 ESE 期望的独立字段
                onchain = self._data_center.query_btc_onchain()
                if onchain:
                    kline_data["btc_onchain"] = onchain
                    # 展平到 ESE _eval_fundamental 期望的字段名
                    if "active_addresses" in onchain:
                        kline_data["active_addresses_now"] = float(onchain["active_addresses"])
                    if "exchange_netflow" in onchain:
                        kline_data["exchange_net_flow"] = float(onchain["exchange_netflow"])
                    # NVT ratio + 历史中位数（bgeometrics 有 nvt 字段时写入）
                    if "nvt" in onchain:
                        kline_data["nvt_ratio"] = float(onchain["nvt"])
                    elif "mvrv" in onchain:
                        # MVRV 作为 NVT 代理
                        kline_data["nvt_ratio"] = float(onchain["mvrv"])
                    # SOPR 映射到 utxo_turnover_rate（ESE 可能消费）
                    if "sopr" in onchain:
                        kline_data["utxo_turnover_rate"] = float(onchain["sopr"])
            except Exception as e:
                logger.debug("[FO] query_btc_onchain fail: %s", e)
            try:
                # Deribit 期权 → max_pain / put_call_ratio
                opt_data = self._data_center.query_options()
                if opt_data:
                    kline_data["options_data"] = opt_data
                    if "max_pain" in opt_data:
                        kline_data["options_max_pain"] = float(opt_data["max_pain"])
                    if "put_call_ratio" in opt_data or "pc_ratio" in opt_data:
                        kline_data["put_call_ratio"] = float(
                            opt_data.get("put_call_ratio") or opt_data.get("pc_ratio", 0)
                        )
            except Exception as e:
                logger.debug("[FO] query_options fail: %s", e)
            try:
                # CFTC COT → 机构净持仓
                cot_data = self._data_center.query_cot()
                if cot_data:
                    kline_data["cot_data"] = cot_data
                    if "non_comm_net" in cot_data:
                        kline_data["cot_net_position"] = float(cot_data["non_comm_net"])
            except Exception as e:
                logger.debug("[FO] query_cot fail: %s", e)
            try:
                # Coinglass 衍生品 → 补充 funding_rate / open_interest 交叉验证
                cg_data = self._data_center.query_coinglass_derivatives()
                if cg_data:
                    kline_data["coinglass"] = cg_data
                    # 如果 panewslab 没提供 funding_rate，用 coinglass 补充
                    if "funding_rate" not in kline_data:
                        for k, v in cg_data.items():
                            if "funding" in k.lower() and isinstance(v, (int, float)):
                                kline_data["funding_rate"] = float(v)
                                break
            except Exception as e:
                logger.debug("[FO] query_coinglass_derivatives fail: %s", e)

            try:
                # 19-DAL（PG records，18 实时采集）→ funding / OI / 多空比
                # 18 的存储后端已是 postgres；19 原只有 sqlite 实现，此处显式走 PG。
                _dal_root = os.path.abspath(
                    os.path.join(os.path.dirname(__file__), "..", "..", "..", "19-数据访问层")
                )
                if _dal_root not in sys.path:
                    sys.path.insert(0, _dal_root)
                from dreambuddy_dal import get_market_macro_repo

                _repo = get_market_macro_repo(backend="postgres")
                _end = datetime.now(timezone.utc)
                _start = _end - timedelta(days=1)
                if "funding_rate" not in kline_data:
                    _f = _repo.query_funding_by_time(symbol, _start, _end)
                    if _f:
                        kline_data["funding_rate"] = float(_f[-1][1])
                if "open_interest" not in kline_data:
                    _oi = _repo.query_open_interest_by_time(symbol, _start, _end)
                    if _oi:
                        kline_data["open_interest"] = float(_oi[-1][2])
                _ls = _repo.query_long_short_ratio_by_time(symbol, _start, _end)
                if _ls and "long_short_ratio" not in kline_data:
                    kline_data["long_short_ratio"] = float(_ls[-1][3])
            except Exception as e:
                logger.debug("[FO] 19-DAL funding/oi fail: %s", e)

        # 3. Sentiment (映射到 kline_event_handler 期望的 sentiment key)
        try:
            sent_score = self._sentiment.get_sentiment_score(symbol)
            kline_data["news_sentiment_score"] = sent_score
            kline_data["sentiment"] = sent_score  # apply_sentiment_modifier 用此字段
        except Exception as e:
            logger.warning("[FO] SentimentBridge crash: %s", e)

        # 3b. 29 news_shock 回写：该标的所属资产桶有事件 target 时覆盖，
        # 无 target / 29 不可用则保留上面 SentimentBridge 的原值（FAIL-OPEN）。
        try:
            _root29 = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..", "..", "..", "29-事件驱动策略系统")
            )
            if _root29 not in sys.path:
                sys.path.insert(0, _root29)
            from event_driven.news_writeback import get_news_sentiment_writer

            get_news_sentiment_writer().apply(kline_data)
        except Exception as e:
            logger.debug("[FO] 29 news writeback fail: %s", e)

        # 4. ESS top direction
        if self._ess is not None:
            try:
                ess_data = self._ess.get_top_direction()
                kline_data["ess_top_direction"] = ess_data["ess_top_direction"]
                kline_data["ess_top1_id"] = ess_data["ess_top1_id"]
                kline_data["ess_top1_score"] = ess_data["ess_top1_score"]
            except Exception as e:
                logger.warning("[FO] ESSDirectionProvider crash: %s", e)
                kline_data["ess_top_direction"] = ""

        # 5. SubSystem bridge (scale_class 是静态方法，不需要 trader)
        try:
            kline_data["scale_class"] = SubSystemBridge.get_scale_class(symbol)
        except Exception as e:
            # FAIL-OPEN: 计算失败时该字段缺失，下游走默认值
            logger.debug("[FO] scale_class compute fail: %s", e)

        if self._subsystem is not None:
            try:
                self._subsystem.update_market(kline_data, symbol)
                kline_data["bcrm_direction"] = self._subsystem.get_bcrm_direction()
                kline_data["bcrm_confidence"] = self._subsystem.get_bcrm_confidence()
                kline_data["bcrm_pattern"] = self._subsystem.get_bcrm_pattern()
                kline_data["war_state"] = self._subsystem.get_war_state()
                kline_data["ess_temperature"] = self._subsystem.get_ess_temperature()
                kline_data["five_scores"] = self._subsystem.get_five_scores()
                kline_data["position_cap"] = self._subsystem.get_position_cap()
                kline_data["btc_regime"] = self._subsystem.get_btc_regime()
                kline_data["bdsm_valuation"] = self._subsystem.get_bdsm_valuation()
                kline_data["direction_state"] = self._subsystem.get_direction_state()
                kline_data["direction_bias"] = self._subsystem.get_direction_bias()
            except Exception as e:
                logger.warning("[FO] SubSystemBridge crash: %s", e)

        # 5b. Capital flow (from OKX OI change) → apply_capital_modifier 用此字段
        capital_flow = self._compute_capital_flow(kline_data)
        if capital_flow is not None:
            kline_data["capital_flow"] = capital_flow

        # 5b-2. Capital rotation (Phase 5: 资金轮动检测，UNI/PUMP 案例抽象)
        #        从竞品组相对资金流推导本币强度，增强 capital_flow 信号
        try:
            rot_result = self._rotation.detect_rotation(symbol)
            kline_data["capital_rotation"] = rot_result["capital_rotation"]
            kline_data["capital_rotation_detail"] = rot_result
            # 轮动信号增强 capital_flow: 正轮动→流入，负轮动→流出
            if capital_flow is not None:
                kline_data["capital_flow"] = max(
                    -1.0, min(1.0, capital_flow + 0.5 * rot_result["capital_rotation"])
                )
        except Exception as e:
            logger.warning("[FO] CapitalRotationAdapter crash: %s", e)
            kline_data["capital_rotation"] = 0.0

        # 5b-3. 传统金融信号 (Phase 6: Regime/Kelly/Vol缩放/Sharpe)
        #        regime → 状态感知（趋势用动量、震荡用均值回归、危机降杠杆）
        #        kelly_fraction → 理论最优仓位
        #        vol_scalar → 波动率缩放（风险平价）
        try:
            tf_result = self._trad_fin.analyze(kline_data)
            kline_data["regime"] = tf_result["regime"]
            kline_data["trend_strength"] = tf_result["trend_strength"]
            kline_data["volatility_ratio"] = tf_result["volatility_ratio"]
            kline_data["adx"] = tf_result["adx"]
            kline_data["vol_scalar"] = tf_result["vol_scalar"]
            kline_data["kelly_fraction"] = tf_result["kelly_fraction"]
            kline_data["performance"] = tf_result["performance"]

            # Regime-aware capital_flow 调整:
            #   trend_up/down → 放大资金流信号（动量有效）
            #   ranging       → 衰减资金流信号（均值回归主导）
            #   crisis        → 抑制信号（降杠杆）
            regime = tf_result["regime"]
            regime_mult = {"trend_up": 1.3, "trend_down": 1.3, "ranging": 0.7, "crisis": 0.3}.get(
                regime, 1.0
            )
            if "capital_flow" in kline_data:
                kline_data["capital_flow"] = max(
                    -1.0, min(1.0, kline_data["capital_flow"] * regime_mult)
                )
        except Exception as e:
            logger.warning("[FO] TraditionalFinanceBridge crash: %s", e)
            kline_data["regime"] = "ranging"
            kline_data["vol_scalar"] = 1.0
            kline_data["kelly_fraction"] = 0.10

        # 5b-4. 最优路径评估 (Phase 7: 传统/加密成熟路径库)
        #        系统参考成熟路径，但必须用当前数据验证，盈亏作为评分标准
        try:
            triggered_paths = self._path_lib.evaluate_all(kline_data)
            kline_data["triggered_paths"] = triggered_paths
            # 取最强路径方向作为参考（不直接执行，供 d* 参考）
            if triggered_paths:
                top_path = triggered_paths[0]
                kline_data["top_path"] = top_path["path"]
                kline_data["top_path_direction"] = top_path["direction"]
                kline_data["top_path_confidence"] = top_path["confidence"]
            else:
                kline_data["top_path"] = ""
                kline_data["top_path_direction"] = "neutral"
                kline_data["top_path_confidence"] = 0.0
        except Exception as e:
            logger.warning("[FO] PathLibrary evaluate crash: %s", e)
            kline_data["triggered_paths"] = []
            kline_data["top_path"] = ""

        # 5b-5. FTC selection + independent shadow hypothesis evaluation.
        #        FTC never overwrites the main ESS/Ripple action or sizing.
        try:
            _bar_seed = None
            _closes = kline_data.get("close")
            if _closes is not None and len(_closes) > 0:
                import hashlib

                _seed_key = f"{symbol}:{_closes[-1]}:{len(_closes)}"
                _bar_seed = (
                    int.from_bytes(hashlib.sha256(_seed_key.encode("utf-8")).digest()[:8], "big")
                    & 0x7FFFFFFF
                )
            kline_data.update(
                select_ftc_for_bar(
                    self._ftc_orch,
                    symbol=symbol,
                    upstream_decision_id=str(
                        kline_data.get("upstream_decision_id")
                        or kline_data.get("decision_id")
                        or ""
                    ),
                    seed=_bar_seed,
                )
            )
            kline_data["top_ftcs"] = [kline_data["top_ftc"]] if kline_data.get("top_ftc") else []
            kline_data["top_ftc_direction_source"] = "evaluate_ftc"
            if kline_data.get("top_ftc") and self._ftc_orch is not None:
                selected = self._ftc_orch.get_ftc(kline_data["top_ftc"])
                signal = evaluate_ftc(selected, kline_data) if selected else None
                if signal and signal.get("signal") not in (None, "", "WAIT"):
                    kline_data["top_ftc_direction"] = signal["signal"]
                    kline_data["top_ftc_confidence"] = signal.get("confidence", 0.0)
                else:
                    kline_data["top_ftc_direction"] = ""
                    kline_data["top_ftc_confidence"] = 0.0
                    kline_data["top_ftc_direction_status"] = "direction_unavailable"
            else:
                kline_data["top_ftc_direction"] = ""
                kline_data["top_ftc_confidence"] = 0.0
        except Exception as e:
            logger.warning("[FO] FTC evaluate crash: %s", e)
            kline_data["top_ftc"] = ""
            kline_data["top_ftc_direction"] = ""
            kline_data["top_ftc_track"] = ""
            kline_data["top_ftc_selection_mode"] = "unavailable"
            kline_data["top_ftc_selection_error"] = str(e)[:500]

        # 5c. Narrative (Phase 2: odaily 叙事标签库 → R_narrative)
        if self._narrative is not None:
            try:
                narrative_score = self._narrative.get_narrative_score(symbol)
                kline_data["narrative"] = narrative_score
            except Exception as e:
                logger.warning("[FO] NarrativeAdapter crash: %s", e)
                kline_data["narrative"] = None
        else:
            kline_data["narrative"] = None

        # 5d. liq_index_change 代理（仅供 N9 诊断观测，不再参与源判定）：
        #     D 方案源判定改用 liq_accel + vol_proxy 双门禁（见 RippleEngine.detect_ripple_source_tagged），
        #     此处仅在 data_center 缺失时用量比填充 liq_index_change，不影响 is_source。
        if "liq_index_change" not in kline_data:
            vol_5 = float(kline_data.get("vol_5", 0) or 0)
            vol_20 = float(kline_data.get("vol_20", 1e-9) or 1e-9)
            if vol_20 > 0:
                vol_ratio = vol_5 / vol_20
                # vol_ratio=1.0 → 0.0, vol_ratio=1.3 → 0.30, vol_ratio=2.0 → 1.0, cap at 2.0
                kline_data["liq_index_change"] = max(0.0, min(2.0, vol_ratio - 1.0))
                kline_data["vol_ratio"] = round(vol_ratio, 4)  # 供 PathLibrary 使用

        # 5e. 事件驱动策略 event_context 注入（Phase 9）
        #    数据流：data_center.db → fedwatch(econ_calendar/fomc_calendar)
        #    → EventWindowTracker → cycle_phase/in_fomc_cycle/event_type/cesi
        #    供 EventDrivenStrategy.evaluate() 消费（影子模式）
        if self._data_center is not None:
            try:
                event_ctx, cesi = self._build_event_context()
                kline_data["event_context"] = event_ctx
                if cesi is not None:
                    kline_data["cesi"] = cesi
            except Exception as e:
                logger.warning("[FO] event_context injection crash: %s", e)
                kline_data["event_context"] = {}

        # 5f. 宏观约束上下文注入（40-周期神经网络系统 路径2）
        #    数据流：40 系统 cycle_state.json → macro_constraint_adapter（只读）
        #    单向依赖不回写；fail-open：40 产出物缺失/过期/异常时 available=False
        try:
            from dreambuddy_evolution.adapters.macro_constraint_adapter import load_macro_constraint

            _mc = load_macro_constraint()
            kline_data["macro_constraint"] = _mc
            # 40→23 周期上下文 trace：证明 23 每轮确实消费了 40 产出（缺失/过期同样留痕）
            logger.info(
                "[CycleContext] available=%s stale=%s age_h=%s state=%s transmission=%s",
                _mc.get("available"),
                _mc.get("stale"),
                _mc.get("age_hours"),
                _mc.get("real_cycle_state"),
                _mc.get("transmission_state"),
            )
        except Exception as e:
            logger.warning("[FO] macro_constraint injection crash: %s", e)
            kline_data["macro_constraint"] = {"available": False}
        # 5g. strategic_extension 信号注入（43-战略承接推演层 路径，经 42 层总线）
        #    数据流：43 层信号 → 42 层 SignalBus（bus_state.json）→ 本注入（只读）
        #    shadow 信号仅透传供矛盾识别参考，不参与裁决权重（42 层 SPEC §21.4）
        #    单向依赖不回写；fail-open：总线状态缺失/异常时 available=False
        try:
            kline_data["strategic_extension"] = self._load_strategic_extension_signal()
        except Exception as e:
            logger.warning("[FO] strategic_extension injection crash: %s", e)
            kline_data["strategic_extension"] = {"available": False}

        # 6. ripples (Phase 2: R1 hit 基于 ESS 方向 vs K线方向一致性)
        kline_data["ripples"] = self._build_ripples(kline_data)

        elapsed = time.time() - t0
        if elapsed > 1.0:
            logger.warning("[PERF] assemble took %.3fs (>1s budget)", elapsed)

        kline_data["_assemble_ms"] = round(elapsed * 1000, 1)
        return kline_data

    @staticmethod
    def _load_strategic_extension_signal() -> dict:
        """只读加载 42 层总线上的 strategic_extension 信号（fail-open）。

        数据流：43 层信号 → 42 层 SignalBus（bus_state.json）→ 本方法（只读）。
        shadow 信号仅透传供矛盾识别参考，不参与裁决权重。
        """
        import json as _json
        import os as _os

        # R-42-04/P1-03：DREAMBUDDY_ROOT 环境变量统一模块根路径；未设置时按 __file__ 推导
        _root = _os.environ.get("DREAMBUDDY_ROOT") or _os.path.dirname(
            _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
        )
        bus_path = _os.path.join(_root, "42-神经网络交易协调层", "runtime", "bus_state.json")
        try:
            if not _os.path.exists(bus_path):
                return {"available": False, "note": "42 层总线状态不存在（fail-open）"}
            with open(bus_path, encoding="utf-8") as f:
                bus = _json.load(f)
            for sig in bus.get("signals") or []:
                if sig.get("source") == "strategic_extension":
                    return {
                        "available": True,
                        "signal_id": sig.get("signal_id"),
                        "ts": sig.get("ts"),
                        "symbol": sig.get("symbol"),
                        "direction": sig.get("direction"),
                        "confidence": sig.get("confidence"),
                        "horizon": sig.get("horizon"),
                        "risk_exposure_hint": sig.get("risk_exposure_hint"),
                        "shadow": bool(sig.get("shadow", False)),
                        "payload": sig.get("payload") or {},
                    }
            return {"available": False, "note": "总线上无 strategic_extension 信号"}
        except Exception as e:
            logger.warning("[FO] strategic_extension load crash: %s", e)
            return {"available": False}

    @staticmethod
    def _compute_capital_flow(kline_data: dict) -> float | None:
        """
        从 OKX OI 变化计算 capital_flow ∈ [-1, +1]。
        正值=净流入(看多)，负值=净流出(看空)。
        """
        try:
            oi_change = kline_data.get("oi_change_pct")
            if oi_change is not None:
                return float(oi_change)
            # 降级：从 data_center open_interest 推断
            oi = kline_data.get("open_interest")
            if oi is not None and oi > 0:
                import math

                oi_log = math.log10(max(oi, 1))
                return max(-1.0, min(1.0, (oi_log - 6.0) / 2.0))
            return None
        except Exception:
            return None

    def _build_ripples(self, kline_data: dict) -> dict:
        """
        Phase 4 涟漪构造（R1/R2/R3 全激活）：
        - R1 hit: 当前 K线方向 与 ess_top_direction 一致 → hits=1
        - R2 hit: 核心关联币（BTC↔ETH↔SOL）4H 方向一致数
        - R3 hit: 板块大盘币 4H 方向一致数（板块扩散）
        """
        symbol = kline_data.get("symbol", "")
        ess_dir = kline_data.get("ess_top_direction", "")

        # --- R1: 同币方向一致性 ---
        r1_hits = 0
        try:
            close = kline_data.get("close")
            if close is not None and len(close) >= 2 and ess_dir:
                is_up = float(close[-1]) > float(close[-2])
                kline_dir = "long" if is_up else "short"
                if kline_dir == ess_dir.lower():
                    r1_hits = 1
        except Exception:
            r1_hits = 0

        # --- R2 / R3: 关联币方向一致性 ---
        r2_hits, r2_cands = 0, 1
        r3_hits, r3_cands = 0, 1
        try:
            ripple_hits = self._ripple.get_ripple_hits(symbol, ess_dir)
            r2 = ripple_hits.get("R2", {})
            r3 = ripple_hits.get("R3", {})
            r2_hits = int(r2.get("hits", 0))
            r2_cands = int(r2.get("candidates", 1))
            r3_hits = int(r3.get("hits", 0))
            r3_cands = int(r3.get("candidates", 1))
        except Exception as e:
            logger.debug("[FO] ripple R2/R3 compute fail: %s", e)

        return {
            "R1": {"hits": r1_hits, "candidates": 1, "delta_t_hours": 1, "tau": 1.0},
            "R2": {"hits": r2_hits, "candidates": r2_cands, "delta_t_hours": 4, "tau": 4.0},
            "R3": {"hits": r3_hits, "candidates": r3_cands, "delta_t_hours": 12, "tau": 12.0},
        }

    # ---------------------------------------------------------- 事件驱动策略
    def _build_event_context(self) -> tuple[dict[str, Any], float | None]:
        """构建 event_context dict + cesi 值（Phase 9 事件驱动策略注入）。

        数据流：
          data_center.db → fedwatch(hike_prob, meeting_date)
                         → econ_calendar(CPI/NFP/PPI actual/forecast/surprise)
                         → fomc_calendar(FOMC 会议日期)
          EventWindowTracker.get_context() → cycle_phase/in_fomc_cycle/repricing_sub_phase

        event_type 判定：
          - cycle_phase=="event" → "fomc"（FOMC 当天）
          - econ_calendar 记录 release_date 匹配今天 → cpi/nfp/ppi
          - econ_calendar 记录采集时间在 48h 内 → cpi/nfp/ppi（调度器当天采新发布数据）
          - 否则 → "none"（但在 FOMC 周期内仍会激活策略）

        Returns (event_context_dict, cesi_value)
        """
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)

        # 1. 查询 FedWatch 概率 + 会议日期
        fedwatch = self._data_center.query_fedwatch()
        hike_prob = fedwatch.get("hike_prob")
        cut_prob = fedwatch.get("cut_prob")
        meeting_date_str = fedwatch.get("meeting_date", "")

        # 2. 查询经济日历数据
        econ_cal = self._data_center.query_economic_calendar()

        # 3. 解析 next/last FOMC 时间
        next_fomc = None
        last_fomc = None

        # 优先用 fomc_calendar 记录
        fomc_cal = self._data_center.query_fomc_calendar()
        for item in fomc_cal:
            ts = item.get("timestamp", "")
            dt = None
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except Exception:
                md = item.get("meeting_date", "")
                if md:
                    try:
                        dt = datetime.strptime(md, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                    except ValueError:
                        continue
            if dt is None:
                continue
            if dt > now and (next_fomc is None or dt < next_fomc):
                next_fomc = dt
            elif dt <= now and (last_fomc is None or dt > last_fomc):
                last_fomc = dt

        # 降级：从 fedwatch meeting_date 解析 next_fomc
        if next_fomc is None and meeting_date_str:
            for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
                try:
                    next_fomc = datetime.strptime(meeting_date_str, fmt).replace(
                        tzinfo=timezone.utc
                    )
                    break
                except ValueError:
                    continue

        # 4. EventWindowTracker 计算 FOMC 周期阶段
        forecast = econ_cal.get("cpi", {}).get("forecast")
        previous = econ_cal.get("cpi", {}).get("previous")

        event_ctx = self._event_tracker.get_context(
            next_fomc=next_fomc,
            last_fomc=last_fomc,
            hike_prob=hike_prob,
            cut_prob=cut_prob,
            forecast=forecast,
            previous=previous,
        )

        # 5. 判定 event_type（fomc/nfp/cpi/ppi/none）
        event_type = "none"

        # FOMC 当天
        if event_ctx.get("cycle_phase") == "event":
            event_type = "fomc"

        # CPI/NFP/PPI 当日发布检测
        if event_type == "none":
            today_str = now.strftime("%Y-%m-%d")
            for indicator, et in (("cpi", "cpi"), ("nfp", "nfp"), ("ppi", "ppi")):
                data = econ_cal.get(indicator, {})
                # 方式1: release_date 匹配今天
                release_date = data.get("release_date", "")
                if release_date and release_date == today_str:
                    event_type = et
                    break
                # 方式2: 记录采集时间在 48h 内（调度器当天采新发布数据）
                rec_ts = data.get("_record_timestamp", "")
                if rec_ts:
                    try:
                        rec_dt = datetime.fromisoformat(rec_ts.replace("Z", "+00:00"))
                        if (now - rec_dt).total_seconds() < 48 * 3600:
                            event_type = et
                            break
                    except Exception as e:
                        # FAIL-OPEN: 时间戳解析失败则跳过该指标的时间判定
                        logger.debug("[FO] econ record timestamp parse fail: %s", e)

        event_ctx["event_type"] = event_type

        # 6. 计算 CESI（标准化超预期 z-score）
        # 优先用 metrics 中的 cesi（collector 已计算），否则用 surprise/|forecast| 代理
        cesi = None
        for indicator in ("cpi", "nfp", "ppi"):
            data = econ_cal.get(indicator, {})
            if "cesi" in data:
                cesi = data["cesi"]
                break
            surprise = data.get("surprise")
            forecast_val = data.get("forecast")
            if surprise is not None and forecast_val and abs(forecast_val) > 0:
                cesi = surprise / abs(forecast_val)
                break

        # 7. SPEC-Phase2 §8.3: 通用事件窗口路由（tech_upgrade 等轨道A事件）
        #    优先级：event 阶段 > expectation 阶段；通用事件活跃则覆盖 FOMC context
        event_ctx = self._route_general_events(event_ctx, now)

        return event_ctx, cesi

    def _route_general_events(self, event_ctx: dict[str, Any], now: datetime) -> dict[str, Any]:
        """SPEC-Phase2 §8.3: 通用事件窗口路由。

        查询 tech_upgrade（CoinMarketCal）/ congressional_hearing 等轨道A事件，
        用 GeneralEventWindowTracker 计算窗口，按阶段优先级与 FOMC context 竞争：
          - event 阶段优先级最高（4）
          - expectation 阶段次之（digest=3, rise=2, build=1）
          - post_event/repricing/pre_event=1
          - neutral=0
        若通用事件优先级 >= 当前 FOMC 阶段，则覆盖 event_ctx。

        FAIL-OPEN: 查询/解析失败返回原 event_ctx。
        """
        if self._data_center is None:
            return event_ctx

        # 收集所有轨道A事件（tech_upgrade + congressional_hearing）
        all_events: list[dict[str, Any]] = []
        try:
            all_events += [
                {**e, "_event_type": "tech_upgrade"}
                for e in self._data_center.query_coinmarketcal_events()
            ]
        except Exception as e:
            logger.debug("[FO] query_coinmarketcal_events fail: %s", e)
        try:
            all_events += [
                {**e, "_event_type": "congressional_hearing"}
                for e in self._data_center.query_congressional_hearings()
            ]
        except Exception as e:
            logger.debug("[FO] query_congressional_hearings fail: %s", e)

        if not all_events:
            return event_ctx

        # 阶段优先级
        phase_priority = {
            "event": 4,
            "expectation_digest": 3,
            "expectation_rise": 2,
            "expectation_build": 1,
            "post_event": 1,
            "repricing": 1,
            "pre_event": 1,
            "neutral": 0,
        }

        best_ctx: dict[str, Any] | None = None
        best_event_type: str = ""
        best_priority = phase_priority.get(event_ctx.get("cycle_phase", "neutral"), 0)

        for ev in all_events:
            event_date_str = ev.get("event_date", "")
            if not event_date_str:
                continue
            event_dt = None
            for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
                try:
                    if fmt == "%Y-%m-%d":
                        event_dt = datetime.strptime(event_date_str, fmt).replace(
                            tzinfo=timezone.utc
                        )
                    else:
                        event_dt = datetime.fromisoformat(event_date_str.replace("Z", "+00:00"))
                    break
                except Exception:
                    continue
            if event_dt is None:
                continue

            direction = ev.get("direction", "neutral")
            event_type = ev.get("_event_type", "tech_upgrade")
            try:
                gen_ctx = self._general_event_tracker.get_context(
                    event_type=event_type,
                    event_date=event_dt,
                    event_direction=direction,
                    now=now,
                )
            except Exception as e:
                logger.debug("[FO] GeneralEventWindowTracker.get_context fail: %s", e)
                continue

            if not gen_ctx.get("in_event_cycle", False):
                continue

            cur_phase = gen_ctx.get("cycle_phase", "neutral")
            cur_priority = phase_priority.get(cur_phase, 0)
            if cur_priority >= best_priority:
                best_priority = cur_priority
                best_ctx = gen_ctx
                best_event_type = event_type

        if best_ctx is not None:
            # 合并：保留 FOMC 的 raw/fedwatch 等字段，覆盖窗口关键字段
            merged = dict(event_ctx)
            for k in (
                "cycle_phase",
                "event_window",
                "in_event_cycle",
                "days_to_event",
                "days_since_event",
                "dominant_direction",
                "half_life",
            ):
                if k in best_ctx:
                    merged[k] = best_ctx[k]
            # GeneralEventWindowTracker 不返回 event_type，显式标注
            merged["event_type"] = best_event_type
            merged["raw"] = best_ctx.get("raw", {})
            return merged

        return event_ctx

    # ---------------------------------------------------------- 认知系统
    def get_cognitive_bridge(self) -> CognitiveBridge:
        """获取认知桥接器实例（供外部调用 record/verify）"""
        return self._cognitive

    # ---------------------------------------------------------- 叙事
    def get_narrative_adapter(self) -> NarrativeAdapter | None:
        """获取叙事适配器实例"""
        return self._narrative

    # ---------------------------------------------------------- 传统金融
    def get_traditional_finance_bridge(self) -> TraditionalFinanceBridge:
        """获取传统金融桥接器实例"""
        return self._trad_fin

    def record_trade_result(self, pnl_pct: float) -> None:
        """记录交易结果到绩效跟踪器（供 Sharpe/Sortino/Kelly 计算）"""
        self._trad_fin.record_trade(pnl_pct)

    # ---------------------------------------------------------- 最优路径库
    def get_path_library(self) -> PathLibrary:
        """获取最优路径库实例"""
        return self._path_lib

    def record_path_trade(self, path_name: str, pnl_pct: float) -> None:
        """记录路径交易盈亏，更新路径评分"""
        self._path_lib.record_trade(path_name, pnl_pct)

    # ---------------------------------------------------------- 币种扫描器
    def get_coin_scanner(self) -> CoinScanner:
        """获取币种扫描器实例"""
        return self._coin_scanner

    def scan_market(self, top_n: int = 20) -> list[dict[str, Any]]:
        """扫描全市场，返回信号最强的 top_n 币种"""
        return self._coin_scanner.scan(top_n=top_n)

    # ---------------------------------------------------------- FTC 金融思维链
    def get_ftc_orchestrator(self):
        """获取 FTC 编排器实例（可能为 None）"""
        return self._ftc_orch

    def get_ftc_track_multiplier(self, track: str) -> float:
        """
        根据 FTC 轨道返回仓位乘数（Phase 4 实盘分档）:
          exploit → 1.0 (25U 满仓)
          mixed   → 0.5 (12.5U 半仓)
          explore → 0.2 (5U 探索仓)
          discard → 0.0 (不开仓)
        """
        return {
            "exploit": 1.0,
            "mixed": 0.5,
            "explore": 0.2,
            "discard": 0.0,
        }.get(track, 1.0)
