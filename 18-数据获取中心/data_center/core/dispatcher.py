"""DataCenter — 统一对外入口，对齐 TECHNICAL_DESIGN.md §5.1。

DataCenter.fetch(category, source=..., ...) 路由到注册的 collector（SDK 轨）；
category="web" 走爬虫轨（M3 实现）。

M5 新增：通过 monitoring 参数注入 MonitoringBundle，实现调用统计、数据质量、告警三
件套的非侵入式埋点；monitoring 为 None 时启用默认 bundle。
"""

from __future__ import annotations

import os
import sys
import time
from typing import TYPE_CHECKING, Optional

from dotenv import load_dotenv

from data_center.core.contract import DataRecord
from data_center.core.errors import SourceUnavailableError
from data_center.core.registry import Registry, default_registry
from data_center.monitoring.quality import (
    CALENDAR_SUB_CATEGORIES,
    HETEROGENEOUS_MACRO_SUB_CATEGORIES,
    TEXT_SUB_CATEGORIES,
)

# 自动注入 20-数据清洗中心路径，使 data_cleaning 可被 import（Silver 清洗链依赖）
# dispatcher.py 位于 18-数据获取中心/data_center/core/，向上 3 层到 dreambuddy-v2/，再加 20-数据清洗中心/
_CLEANING_ROOT = os.path.abspath(
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        os.pardir,
        os.pardir,
        os.pardir,
        "20-数据清洗中心",
    )
)
if os.path.isdir(_CLEANING_ROOT) and _CLEANING_ROOT not in sys.path:
    sys.path.insert(0, _CLEANING_ROOT)

if TYPE_CHECKING:
    from data_center.monitoring import MonitoringBundle

# 默认 .env 路径：18-数据获取中心/config/.env（相对 dispatcher.py 上溯两级）
_DEFAULT_ENV = os.path.join(os.path.dirname(__file__), "..", "..", "config", ".env")


def _register_defaults(reg: Registry) -> None:
    """注册内置 collector（延迟 import 避免循环依赖）。"""
    from data_center.collectors.bdsm.aave_native_collector import AaveNativeCollector
    from data_center.collectors.bdsm.circle_native_collector import CircleNativeCollector
    from data_center.collectors.bdsm.hype_native_collector import HypeNativeCollector

    # 🆕 Phase G：BDSM 原生数据采集器（项目官网爬虫）
    from data_center.collectors.bdsm.pump_native_collector import PumpNativeCollector
    from data_center.collectors.bdsm.solana_native_collector import SolanaNativeCollector
    from data_center.collectors.bdsm.uniswap_native_collector import UniswapNativeCollector
    from data_center.collectors.chain.bgeometrics_collector import BGeometricsCollector
    from data_center.collectors.chain.binance_funding_rate_collector import (
        BinanceFundingRateCollector,
    )
    from data_center.collectors.chain.binance_web3_aggregator import (
        BinanceWeb3MarketAggregator,
    )
    from data_center.collectors.chain.binance_web3_market_collector import (
        BinanceWeb3MarketCollector,
    )
    from data_center.collectors.chain.binance_web3_token_collector import (
        BinanceWeb3TokenCollector,
    )
    from data_center.collectors.chain.blockchain_info_collector import BlockchainInfoCollector
    from data_center.collectors.chain.blockscout_collector import BlockscoutCollector
    from data_center.collectors.chain.ccxt_collector import CcxtCollector
    from data_center.collectors.chain.coinglass_collector import CoinglassCollector
    from data_center.collectors.chain.coinmetrics_exchange_collector import (
        CoinMetricsExchangeCollector,
    )
    from data_center.collectors.chain.defillama_collector import DeFiLlamaCollector

    # 🆕 P1 数据源补全
    from data_center.collectors.chain.deribit_options_collector import DeribitOptionsCollector
    from data_center.collectors.chain.etherscan_collector import EtherscanCollector

    # 🆕 P0 数据源补全
    from data_center.collectors.chain.fear_greed_collector import FearGreedCollector
    from data_center.collectors.chain.fear_greed_enhanced_collector import (
        FearGreedEnhancedCollector,
    )
    from data_center.collectors.chain.gold_supply_demand_collector import (
        GoldSupplyDemandCollector,
    )

    # 🆕 P2 数据源补全
    from data_center.collectors.chain.google_trends_collector import GoogleTrendsCollector
    from data_center.collectors.chain.kote_onchain_collector import KoteOnchainCollector

    # 🆕 P0 基本面缺失数据补全（Binance 免费 API + 派生）
    from data_center.collectors.chain.long_short_ratio_collector import LongShortRatioCollector
    from data_center.collectors.chain.mempool_collector import MempoolCollector
    from data_center.collectors.chain.okx_derivatives_collector import OkxDerivativesCollector
    from data_center.collectors.chain.panewslab_collector import PanewslabCollector
    from data_center.collectors.chain.social_volume_collector import SocialVolumeCollector
    from data_center.collectors.chain.stablecoin_transparency_collector import (
        StablecoinTransparencyCollector,
    )
    from data_center.collectors.chain.utxo_age_collector import UTXOAgeDistributionCollector
    from data_center.collectors.chain.vix_collector import VixCollector
    from data_center.collectors.coin.coingecko_collector import CoinGeckoCollector
    from data_center.collectors.coin.coinmarketcap_collector import CoinMarketCapCollector
    from data_center.collectors.finance.cboe_put_call_collector import CboePutCallCollector
    from data_center.collectors.finance.cboe_vol_index_collector import CboeVolIndexCollector
    from data_center.collectors.finance.cftc_cot_collector import CftcCotCollector
    from data_center.collectors.finance.eia_weekly_stocks_collector import (
        EiaWeeklyStocksCollector,
    )
    from data_center.collectors.finance.energy_term_structure_collector import (
        EnergyTermStructureCollector,
    )
    from data_center.collectors.finance.etf_flow_collector import EtfFlowCollector
    from data_center.collectors.finance.gdelt_timeline_collector import GdeltTimelineCollector
    from data_center.collectors.finance.sec_edgar_companyfacts_collector import (
        SecEdgarCompanyfactsCollector,
    )
    from data_center.collectors.finance.sosovalue_collector import SoSoValueCollector
    from data_center.collectors.finance.westmetall_lme_collector import (
        WestmetallLmeCollector,
    )
    from data_center.collectors.finance.yfinance_collector import YFinanceCollector
    from data_center.collectors.macro.adp_employment_collector import AdpEmploymentCollector

    # SPEC-Phase2 §6.1: 加密技术升级事件（CoinMarketCal）
    from data_center.collectors.macro.coinmarketcal_collector import CoinMarketCalCollector

    # SPEC-Phase2 §6.4: 国会听证会（加密监管相关）
    from data_center.collectors.macro.congressional_hearing_collector import (
        CongressionalHearingCollector,
    )
    from data_center.collectors.macro.fed_event_collector import FedEventCollector
    from data_center.collectors.macro.fed_text_collector import FedTextCollector
    from data_center.collectors.macro.fred_collector import FredCollector
    from data_center.collectors.macro.nfp_vintage_collector import NfpVintageCollector
    from data_center.collectors.macro.pboc_tsf_collector import PbocTsfCollector
    from data_center.collectors.macro.ppi_component_collector import PpiComponentCollector

    # SPEC-Phase2 §6.3: SEC 执法行动 / 加密政策事件
    from data_center.collectors.macro.sec_rss_collector import SecRssCollector
    from data_center.collectors.macro.treasury_auction_collector import TreasuryAuctionCollector
    from data_center.collectors.news.cointelegraph_cn import CointelegraphCnCollector
    from data_center.collectors.news.cryptopanic_collector import CryptoPanicCollector
    from data_center.collectors.news.feedparser_collector import FeedparserCollector
    from data_center.collectors.news.gdelt_collector import GdeltCollector
    from data_center.collectors.news.odaily_newsflash import OdailyNewsflashCollector
    from data_center.collectors.news.odaily_post import OdailyPostCollector
    from data_center.collectors.news.odaily_post_content import OdailyPostContentCollector

    # 🆕 Scrapling 增强新闻源
    from data_center.collectors.news.okx_announcement import OkxAnnouncementCollector
    from data_center.collectors.news.rsshub_collector import RsshubCollector
    from data_center.collectors.news.tavily_collector import TavilyCollector
    from data_center.collectors.news.theblockbeats_dataview import TheBlockBeatsDataviewCollector
    from data_center.collectors.prediction.kalshi_collector import KalshiCollector
    from data_center.collectors.prediction.polymarket_collector import PolymarketCollector

    reg.register("macro", "fred", FredCollector)
    reg.register("macro", "alfred", NfpVintageCollector)
    reg.register("macro", "adp", AdpEmploymentCollector)
    reg.register("macro", "fed_text", FedTextCollector)
    reg.register("macro", "pboc", PbocTsfCollector)
    reg.register("macro", "bls_ppi", PpiComponentCollector)
    reg.register("macro", "treasury_auction", TreasuryAuctionCollector)
    reg.register("macro", "cme", FedEventCollector)
    # SPEC-Phase2 §6.1: CoinMarketCal 加密技术升级事件
    reg.register("protocol", "coinmarketcal", CoinMarketCalCollector)
    # SPEC-Phase2 §6.3: SEC RSS 执法行动事件
    reg.register("news", "sec", SecRssCollector)
    # SPEC-Phase2 §6.4: 国会听证会事件
    reg.register("macro", "congress", CongressionalHearingCollector)
    reg.register("finance", "yfinance", YFinanceCollector)
    reg.register("chain", "ccxt", CcxtCollector)
    reg.register("chain", "etherscan", EtherscanCollector)
    reg.register("chain", "defillama", DeFiLlamaCollector)
    reg.register("chain", "panewslab", PanewslabCollector)
    # SPEC-EMERGENCE-FINANCIAL-ENV §5.2.1（P1-B）：VIX 三件套唯一实现
    reg.register("chain", "vix", VixCollector)
    reg.register("chain", "stablecoin_transparency", StablecoinTransparencyCollector)
    # 🆕 P0 数据源补全
    reg.register("chain", "fear_greed", FearGreedCollector)
    reg.register("chain", "mempool", MempoolCollector)
    reg.register("chain", "bgeometrics", BGeometricsCollector)
    reg.register("chain", "coinglass", CoinglassCollector)
    reg.register("chain", "coinmetrics", CoinMetricsExchangeCollector)
    reg.register("chain", "kote", KoteOnchainCollector)
    reg.register("finance", "etf_flow", EtfFlowCollector)
    # 🆕 P1 数据源补全
    reg.register("chain", "deribit", DeribitOptionsCollector)
    reg.register("chain", "blockscout", BlockscoutCollector)
    reg.register("chain", "fear_greed_enhanced", FearGreedEnhancedCollector)
    reg.register("finance", "cftc_cot", CftcCotCollector)
    # EIA 周度石油库存（替代 FRED 已下线的 WCESTUS1/WGTSTUS1）
    reg.register("finance", "eia", EiaWeeklyStocksCollector)
    # SPEC-20261216 P0-B：CBOE put/call（us_index C2）与 SEC companyfacts（us_stock C3/C6）
    reg.register("finance", "cboe", CboePutCallCollector)
    reg.register("finance", "sec_edgar", SecEdgarCompanyfactsCollector)
    # SPEC-20261217 P0-D W1/W3-C6：GVZ/OVX（金/油 C2 own）+ Brent−WTI 价差（energy C6）
    reg.register("finance", "cboe_vol", CboeVolIndexCollector)
    reg.register("finance", "energy_term_structure", EnergyTermStructureCollector)
    # SPEC-20261217 P0-D W2：GDELT 关键词时间线（日频新闻量/语调，各类 news 维）
    reg.register("finance", "gdelt_timeline", GdeltTimelineCollector)
    reg.register("finance", "gold_supply_demand", GoldSupplyDemandCollector)
    reg.register("finance", "westmetall_lme", WestmetallLmeCollector)
    # 🆕 P2 数据源补全
    reg.register("chain", "google_trends", GoogleTrendsCollector)
    reg.register("chain", "blockchain_info", BlockchainInfoCollector)
    reg.register("coin", "coinmarketcap", CoinMarketCapCollector)
    reg.register("news", "cryptopanic", CryptoPanicCollector)
    reg.register("finance", "sosovalue", SoSoValueCollector)
    reg.register("news", "feedparser", FeedparserCollector)
    reg.register("news", "rsshub", RsshubCollector)
    reg.register("news", "tavily", TavilyCollector)
    reg.register("news", "gdelt", GdeltCollector)
    reg.register("news", "theblockbeats_dataview", TheBlockBeatsDataviewCollector)
    reg.register("news", "odaily_newsflash", OdailyNewsflashCollector)
    # 🆕 深度文章：与 odaily_newsflash 互补的长文源（/post/page）
    reg.register("news", "odaily_post", OdailyPostCollector)
    # 🆕 P0 叙事原语前置：深度文章正文二次爬取（/post/{id} 详情页）
    reg.register("news", "odaily_post_content", OdailyPostContentCollector)
    # 🆕 Scrapling 增强新闻源
    reg.register("news", "okx_announcement", OkxAnnouncementCollector)
    reg.register("news", "cointelegraph_cn", CointelegraphCnCollector)
    # 🆕 Phase A4：CoinFundamentalRanker 数据源
    reg.register("coin", "coingecko", CoinGeckoCollector)
    # 🆕 Phase G：BDSM 原生采集器（项目官网爬虫，E5/E6/E7 信号数据源）
    reg.register("bdsm", "pump", PumpNativeCollector)
    reg.register("bdsm", "aave", AaveNativeCollector)
    reg.register("bdsm", "hype", HypeNativeCollector)
    reg.register("bdsm", "uniswap", UniswapNativeCollector)
    reg.register("bdsm", "circle", CircleNativeCollector)
    reg.register("bdsm", "solana", SolanaNativeCollector)
    # 🆕 P0 基本面缺失数据补全（Binance 免费 API + 派生）
    reg.register("chain", "long_short_ratio", LongShortRatioCollector)
    reg.register("chain", "binance_funding_rate", BinanceFundingRateCollector)
    reg.register("chain", "okx_derivatives", OkxDerivativesCollector)
    reg.register("chain", "utxo_age_distribution", UTXOAgeDistributionCollector)
    reg.register("chain", "social_volume", SocialVolumeCollector)
    # 币安 Web3 公开榜单/画像（crypto-market-rank + query-token-*）
    reg.register("chain", "binance_web3_market", BinanceWeb3MarketCollector)
    # 横截面聚合：仅此一条记录会进 19-DAL mm_metrics 作为因子（逐币记录不进）
    reg.register("chain", "binance_web3_agg", BinanceWeb3MarketAggregator)
    reg.register("chain", "binance_web3_token", BinanceWeb3TokenCollector)
    reg.register("prediction", "polymarket", PolymarketCollector)
    reg.register("prediction", "kalshi", KalshiCollector)


class DataCenter:
    def __init__(
        self,
        config: dict | None = None,
        registry: Registry | None = None,
        env_path: str = _DEFAULT_ENV,
        monitoring: Optional["MonitoringBundle"] = None,
    ):
        # 加载 .env（存在才加载，override=True 让显式 env 仍可覆盖文件值）
        if env_path and os.path.exists(env_path):
            load_dotenv(env_path, override=True)
        self.config: dict = config or {}
        self.registry = registry if registry is not None else default_registry
        if registry is None:
            _register_defaults(self.registry)

        # M5: 监控三件套，默认启用（Lark 需显式配置）
        if monitoring is None:
            from data_center.monitoring import default_monitoring_bundle

            self.monitoring = default_monitoring_bundle()
        else:
            self.monitoring = monitoring

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    def fetch(self, category: str, **params) -> list[DataRecord]:
        if category == "web":
            return self._fetch_monitored(category, "crawler", params, self._fetch_web)
        source = params.pop("source", None)
        if not source:
            raise SourceUnavailableError("fetch 需要 source 参数")
        cls = self.registry.get(category, source)

        def _collector_runner(inner_params: dict) -> list[DataRecord]:
            collector = cls(config=self.config)
            return collector.fetch(inner_params)

        return self._fetch_monitored(category, source, params, _collector_runner)

    def list_collectors(self) -> list[tuple[str, str]]:
        return self.registry.list()

    # ------------------------------------------------------------------
    # 爬虫轨
    # ------------------------------------------------------------------
    def _fetch_web(self, params: dict) -> list[DataRecord]:
        """爬虫轨：CrawlerRunner 读 sites.yaml → 分发 → DataRecord(category=web)。"""
        from data_center.crawler.runner import CrawlerRunner

        config_path = params.get("config")
        if not config_path:
            return []
        site_name = params.get("site")
        runner = CrawlerRunner(config_path=config_path)
        return runner.run(site_name)

    # ------------------------------------------------------------------
    # M5: 统一监控包装（before/after/error hooks）
    # ------------------------------------------------------------------
    def _fetch_monitored(
        self,
        category: str,
        source: str,
        params: dict,
        runner,
    ) -> list[DataRecord]:
        """在 runner 前后埋点：记录 metric + 质量检查 + 告警。"""
        bundle = self.monitoring
        start_ns = time.perf_counter_ns()
        # DSH trace 标志位（EN_DSH_TRACE=true 启用，供 34-前端应用训练系统 P1 采集器消费）
        _en_dsh_trace = os.environ.get("EN_DSH_TRACE", "false").lower() in {
            "1",
            "true",
            "on",
            "yes",
        }
        _dsh = (
            {
                "runner_error": None,
                "silver_attempted": False,
                "silver_gate_passed": None,
                "silver_error": None,
                "dal_write_attempted": False,
            }
            if _en_dsh_trace
            else None
        )
        try:
            result = runner(params)
        except Exception as exc:
            # —— 异常分支 ——
            if _dsh is not None:
                _dsh["runner_error"] = type(exc).__name__
            duration_ms = (time.perf_counter_ns() - start_ns) / 1_000_000
            if bundle is not None:
                from data_center.monitoring.alerting import Alert, AlertLevel
                from data_center.monitoring.metrics import InvocationMetric

                metric = InvocationMetric.new_error(
                    source=source,
                    category=category,
                    duration_ms=duration_ms,
                    exc=exc,
                )
                bundle.metrics.record(metric)

                bundle.alerts.emit(
                    Alert(
                        level=AlertLevel.ERROR,
                        title=f"采集异常: {source}/{category}",
                        message=(
                            f"{type(exc).__name__}: {exc}" f" — duration_ms={round(duration_ms, 2)}"
                        ),
                        tags=["fetch_error", source, category, type(exc).__name__],
                    )
                )
            if _dsh is not None:
                self._emit_dsh_trace(category, source, _dsh, duration_ms, 0)
            raise

        # —— 正常分支 ——
        # H1 · Silver 中间件（Spec§E3）：EN_SILVER=true 时 result→清洗链→再回原链路
        # 默认 EN_SILVER=true（生产开启）；SILVER_FAIL_OPEN=true（fail-open兜底，秒级回滚）
        # ★ 硬门禁：QualityGate 未通过或清洗链异常 → 拦截，返回空列表（异常数据仅保留在Bronze层审计）
        _en_silver = os.environ.get("EN_SILVER", "true").lower() not in {"0", "false", "off", "no"}
        # SILVER_ALLOW_BRONZE_FALLBACK=true 时紧急回退到 Bronze（仅用于故障演练，默认关闭）
        _allow_bronze_fallback = os.environ.get(
            "SILVER_ALLOW_BRONZE_FALLBACK", "false"
        ).lower() in {"1", "true", "on", "yes"}
        # 日历类数据（fomc_calendar 等）：多行独立事件、无数值 value 列，
        # Silver DF 转换会把整批压成 1 行 NaN（线上实测 53→1），必须绕过清洗链，
        # 原始 records 直接落库；质量告警仍由 scheduler 侧 QualityChecker 承担。
        _is_calendar = bool(result) and result[0].sub_category in CALENDAR_SUB_CATEGORIES
        # 原文类（Fed 声明/纪要/讲话）：DF 转换会丢正文，直接绕过 Silver 落原始记录。
        _is_text = bool(result) and result[0].sub_category in TEXT_SUB_CATEGORIES
        # 异构 macro（treasury_auction 等）：仍走 Silver（需 DalSink 写 mm_metrics），
        # 但跳过 Cleaner 链（事件日戳 + 同日多条 + 稀疏，清洗会篡改/捏造数据）。
        _het_macro = bool(result) and result[0].sub_category in HETEROGENEOUS_MACRO_SUB_CATEGORIES
        if _en_silver and result and category != "prediction" and not _is_calendar and not _is_text:
            if _dsh is not None:
                _dsh["silver_attempted"] = True
            _fail_open = os.environ.get("SILVER_FAIL_OPEN", "true").lower() not in {
                "0",
                "false",
                "off",
                "no",
            }
            try:
                from data_cleaning.pipeline import DataCleaningPipeline, PipelineConfig

                _hours = int(os.environ.get("SILVER_FRESHNESS_HOURS", "48"))
                from datetime import timedelta as _td

                _pipe = DataCleaningPipeline(
                    PipelineConfig(
                        enforce_hard_block=False,
                        fail_open=_fail_open,
                        freshness_threshold=_td(hours=_hours),
                        category=category,  # ← news → DedupAlign FLAT 模式，保留每条 sub_category 语义
                        skip_cleaners=_het_macro,  # 异构 macro 跳清洗，仅 gate + DalSink
                    )
                )
                _silver = _pipe.clean(result, source=source, category=category)
                # Gate passed → 用 Silver DF 还原 records + 写入 DAL
                if _silver.gate_passed:
                    if _dsh is not None:
                        _dsh["silver_gate_passed"] = True
                    from data_cleaning.adapters import cleaned_df_to_records as _to_recs

                    _orig_records = result
                    result = _to_recs(
                        _silver.df,
                        source=source,
                        category=category,
                        sub_category=result[0].sub_category if result else "",
                    )
                    # Silver 重建对「非 OHLCV 且 chain/finance」的记录会丢 timeseries/raw
                    # （如 defillama fees 的日序列、protocols 的 per-protocol 列表），
                    # 按 sub_category 从采集原记录回补，避免下游读不到时序数据。
                    if result and _orig_records:
                        _orig_by_sub: dict = {}
                        for _r in _orig_records:
                            if getattr(_r, "timeseries", None):
                                _orig_by_sub.setdefault(_r.sub_category, _r)
                        if _orig_by_sub:
                            for _r in result:
                                _o = _orig_by_sub.get(_r.sub_category)
                                if _o is None:
                                    continue
                                if not getattr(_r, "timeseries", None):
                                    _r.timeseries = _o.timeseries
                                if not getattr(_r, "raw", None) and getattr(_o, "raw", None):
                                    _r.raw = _o.raw
                    # P1 打通：Silver → 19-DAL 写入（fail-open）
                    try:
                        from data_cleaning.dal_sink import DalSink

                        _sub = result[0].sub_category if result else ""
                        if _dsh is not None:
                            _dsh["dal_write_attempted"] = True
                        DalSink().write_silver(
                            _silver, source=source, category=category, sub_category=_sub
                        )
                    except Exception:  # noqa: BLE001
                        pass  # DAL 写入失败不影响主链路
                else:
                    if _dsh is not None:
                        _dsh["silver_gate_passed"] = False
                    # ★ 硬门禁拦截：QualityGate 未通过 → 丢弃原始 Bronze 数据，返回空列表
                    # 异常数据仅保留在 Bronze 层（sink_sqlite.records）用于审计，不进入交易热路径
                    import logging as _logging

                    _silver_issues = _silver.quality_report or []
                    _logging.getLogger(__name__).warning(
                        "[Silver硬门禁] QualityGate未通过, 拦截Bronze数据: source=%s category=%s issues=%s",
                        source,
                        category,
                        [(i.code.value, str(i.message)[:80]) for i in _silver_issues][:3],
                    )
                    # 把 Silver 检测到的 quality issues 转发给 monitoring bundle 发出告警
                    # （否则拦截后 result=[]，后续 quality.check_all 只会发 EMPTY_RESULT，丢失 CONTRACT_INVALID 等告警）
                    if self.monitoring is not None and _silver_issues:
                        from data_center.monitoring.alerting import Alert, AlertLevel

                        for _issue in _silver_issues:
                            _issue_level = (
                                AlertLevel.ERROR
                                if _issue.code.value == "CONTRACT_INVALID"
                                else AlertLevel.WARNING
                            )
                            self.monitoring.alerts.emit(
                                Alert(
                                    level=_issue_level,
                                    title=f"质量告警: {_issue.code.value}",
                                    message=_issue.message,
                                    tags=[
                                        "quality",
                                        _issue.code.value,
                                        source,
                                        category,
                                        "silver_gate_blocked",
                                    ],
                                )
                            )
                    result = [] if not _allow_bronze_fallback else result
            except Exception as _silver_exc:  # noqa: BLE001
                if not _fail_open:
                    raise
                if _dsh is not None:
                    _dsh["silver_error"] = type(_silver_exc).__name__
                # fail-open: Silver 清洗链异常 → 同样拦截，返回空（不回退到Bronze脏数据）
                import logging as _logging

                _logging.getLogger(__name__).warning(
                    "[Silver硬门禁] 清洗链异常, 拦截Bronze数据: source=%s category=%s",
                    source,
                    category,
                )
                result = [] if not _allow_bronze_fallback else result

        duration_ms = (time.perf_counter_ns() - start_ns) / 1_000_000
        # DSH trace 输出（EN_DSH_TRACE=true 启用，供 P1 采集器消费）
        if _dsh is not None:
            self._emit_dsh_trace(category, source, _dsh, duration_ms, len(result))
        if bundle is not None:
            from data_center.monitoring.alerting import Alert, AlertLevel
            from data_center.monitoring.metrics import InvocationMetric

            records_count = len(result)
            metric = InvocationMetric.new_ok(
                source=source,
                category=category,
                duration_ms=duration_ms,
                records_count=records_count,
            )
            bundle.metrics.record(metric)

            # 质量检查（数据契约 / 重复 / 新鲜度 / 空列表）
            # is_degraded = True → 空列表不触发 EMPTY_RESULT（允许级源）
            degraded_flag = self._is_source_degraded(source)
            issues = bundle.quality.check_all(
                result,
                source=source,
                category=category,
                is_degraded=degraded_flag,
            )
            for issue in issues:
                issue_level = (
                    AlertLevel.ERROR
                    if issue.code.value == "CONTRACT_INVALID"
                    else AlertLevel.WARNING
                )
                bundle.alerts.emit(
                    Alert(
                        level=issue_level,
                        title=f"质量告警: {issue.code.value}",
                        message=issue.message,
                        tags=[
                            "quality",
                            issue.code.value,
                            source,
                            category,
                        ],
                    )
                )

        return result

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _is_source_degraded(source: str) -> bool:
        """仅用于 EMPTY_RESULT allowlist 判断：glassnode / gdelt 等源通常可空。

        与 QualityChecker 的 allow_empty_degraded_sources 一致。
        """
        return source in {"glassnode", "gdelt"}

    @staticmethod
    def _emit_dsh_trace(
        category: str, source: str, dsh: dict, duration_ms: float, result_count: int
    ) -> None:
        """EN_DSH_TRACE=true 时输出路由链路 JSON 行到 stderr（供 P1 采集器消费）。

        node_sequence 组装:
          基础: [dispatcher.fetch, registry.get, _fetch_monitored, collector.fetch]
          runner_error → collector.error (failure)
          silver_attempted → + silver.clean
            silver_error → + silver.error (failure)
            silver_gate_passed=True → + silver.gate_pass (+ dal.write_silver) (success)
            silver_gate_passed=False → + silver.gate_block (failure)
        """
        import json as _json

        nodes = ["dispatcher.fetch", "registry.get", "_fetch_monitored", "collector.fetch"]
        if dsh.get("runner_error"):
            nodes[-1] = "collector.error"
            outcome = "failure"
        elif dsh.get("silver_attempted"):
            nodes.append("silver.clean")
            if dsh.get("silver_error"):
                nodes.append("silver.error")
                outcome = "failure"
            elif dsh.get("silver_gate_passed"):
                nodes.append("silver.gate_pass")
                if dsh.get("dal_write_attempted"):
                    nodes.append("dal.write_silver")
                outcome = "success"
            else:
                nodes.append("silver.gate_block")
                outcome = "failure"
        else:
            outcome = "success"
        _line = (
            _json.dumps(
                {
                    "event": "dsh_trace",
                    "category": category,
                    "source": source,
                    "node_sequence": nodes,
                    "outcome": outcome,
                    "duration_ms": round(duration_ms, 2),
                    "result_count": result_count,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        sys.stderr.write(_line)
        sys.stderr.flush()
