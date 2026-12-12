"""八维因子日聚合登记 SSoT（WP-R1）。

每个面板因子必须显式登记原生频率、日聚合方式、统计语义与单位；
未登记因子在物化层直接判 unavailable，禁止隐式猜默认聚合规则。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DayAggregationSpec:
    native_frequency: str
    day_agg: str
    agg_semantic: str
    statistics_interval: str
    unit: str
    stale_threshold_days: int
    timezone: str = "UTC"
    requires_release_vintage: bool = False

    def __post_init__(self) -> None:
        if self.native_frequency not in {"1h", "2h", "4h", "1d", "1w", "1M"}:
            raise ValueError(f"unsupported native_frequency: {self.native_frequency}")
        if self.day_agg not in {"sum", "last", "mean"}:
            raise ValueError(f"unsupported day_agg: {self.day_agg}")
        if self.agg_semantic not in {"flow", "stock", "rolling_24h"}:
            raise ValueError(f"unsupported agg_semantic: {self.agg_semantic}")
        if self.agg_semantic == "rolling_24h" and self.day_agg != "last":
            raise ValueError("rolling_24h must use day_agg=last")
        if not self.statistics_interval or not self.unit:
            raise ValueError("statistics_interval and unit are required")


def _s(
    native_frequency: str,
    day_agg: str,
    agg_semantic: str,
    statistics_interval: str,
    unit: str,
    stale_threshold_days: int = 3,
    requires_release_vintage: bool = False,
) -> DayAggregationSpec:
    return DayAggregationSpec(
        native_frequency=native_frequency,
        day_agg=day_agg,
        agg_semantic=agg_semantic,
        statistics_interval=statistics_interval,
        unit=unit,
        stale_threshold_days=stale_threshold_days,
        requires_release_vintage=requires_release_vintage,
    )


# 键与 CROSS_ATTENTION_FACTOR_METRICS_P0 的 (sub_category, metric_name) 完全一致。
DAY_AGGREGATION_REGISTRY: dict[tuple[str, str], DayAggregationSpec] = {
    # C1 资金面
    ("etf_flow", "total_flow"): _s("1d", "sum", "flow", "1d", "USD"),
    ("okx_derivatives", "funding_rate_pct"): _s(
        "1d", "mean", "stock", "native_observation", "ratio"
    ),
    ("long_short_ratio", "long_short_ratio"): _s("1h", "mean", "stock", "point_in_time", "ratio"),
    ("derivatives_spot", "fut_open_interest_usd"): _s(
        "4h", "last", "stock", "point_in_time", "USD"
    ),
    ("exchanges_whales", "ex_summary_inflowUsd24h"): _s("4h", "last", "rolling_24h", "24h", "USD"),
    ("derivatives_spot", "fut_liq_long_24h_usd"): _s("4h", "last", "rolling_24h", "24h", "USD"),
    ("derivatives_spot", "fut_liq_short_24h_usd"): _s("4h", "last", "rolling_24h", "24h", "USD"),
    # C2 情绪面
    ("crypto_fear_greed", "value"): _s("1d", "last", "stock", "point_in_time", "index"),
    ("fear_greed_enhanced", "momentum"): _s("1h", "last", "stock", "point_in_time", "index"),
    ("fear_greed_enhanced", "volatility"): _s("1h", "last", "stock", "point_in_time", "index"),
    ("fear_greed_enhanced", "capital_flow"): _s("1h", "last", "stock", "point_in_time", "index"),
    ("fear_greed_enhanced", "funding"): _s("1h", "last", "stock", "point_in_time", "index"),
    # C3 链上活动
    ("btc_basics", "active_addresses"): _s("1d", "sum", "flow", "1d", "addresses"),
    ("btc_basics", "tx_count_24h"): _s("1d", "last", "rolling_24h", "24h", "transactions"),
    ("exchanges_whales", "ex_bal_BTC_chg30d_pct"): _s("4h", "last", "stock", "30d", "pct"),
    ("utxo_age_distribution", "profit_supply_pct"): _s(
        "4h", "last", "stock", "point_in_time", "pct"
    ),
    ("btc_basics", "hashrate"): _s("1d", "mean", "stock", "1d", "hash_per_second"),
    ("utxo_age_distribution", "short_term_holder_supply_pct"): _s(
        "4h", "last", "stock", "point_in_time", "pct"
    ),
    # C4 宏观与事件
    ("CPIAUCSL", "value"): _s("1M", "last", "stock", "1M", "index", 45, True),
    ("PPIACO", "value"): _s("1M", "last", "stock", "1M", "index", 45, True),
    ("fedwatch", "hike_prob"): _s("1h", "last", "stock", "point_in_time", "pct"),
    ("fedwatch", "hold_prob"): _s("1h", "last", "stock", "point_in_time", "pct"),
    ("FEDFUNDS", "value"): _s("1M", "last", "stock", "1M", "pct", 45, True),
    ("fomc_calendar", "timestamp"): _s("1d", "last", "stock", "event", "unix_seconds"),
    # C6 估值
    ("cycle_signals", "bottom_mvrv_value"): _s("1d", "last", "stock", "point_in_time", "ratio"),
    ("cycle_signals", "bottom_nupl_value"): _s("1d", "last", "stock", "point_in_time", "ratio"),
    ("cycle_signals", "bottom_puell-multiple_value"): _s(
        "1d", "last", "stock", "point_in_time", "ratio"
    ),
    ("cycle_signals", "bottom_reserve-risk_value"): _s(
        "4h", "last", "stock", "point_in_time", "ratio"
    ),
    # C7 市场广度
    ("overview_market", "btc_dominance_pct"): _s("4h", "last", "stock", "point_in_time", "pct"),
    ("stablecoin_supply", "total_circulating_usd_bln"): _s(
        "1d", "last", "stock", "point_in_time", "USD_bln"
    ),
    ("overview_market", "global_change24_pct"): _s("4h", "last", "rolling_24h", "24h", "pct"),
    # C8 跨市场
    ("DGS10", "value"): _s("1d", "last", "stock", "1d", "pct", 3, True),
    ("DTWEXBGS", "value"): _s("1d", "last", "stock", "1d", "index", 3, True),
    ("VIXCLS", "value"): _s("1d", "last", "stock", "1d", "index", 3, True),
    # 新闻
    ("social_volume", "news_count_24h"): _s("1h", "last", "rolling_24h", "24h", "articles"),
    ("social_volume", "total_news_records"): _s("1h", "last", "stock", "point_in_time", "articles"),
    # C2 扩容（2026-12-12）：DVOL 日频长历史 + 期权 PCR + 币安榜单 6 个快照指标
    ("deribit_dvol", "close"): _s("1d", "last", "stock", "point_in_time", "index"),
    ("options", "opt_put_call_oi_ratio"): _s("1h", "last", "stock", "point_in_time", "ratio"),
    ("web3_market", "web3_social_sentiment_btc"): _s(
        "1h", "last", "stock", "point_in_time", "score"
    ),
    ("web3_market", "web3_social_sentiment_breadth"): _s(
        "1h", "last", "stock", "point_in_time", "pct"
    ),
    ("web3_market", "web3_search_attention_med"): _s("1h", "last", "rolling_24h", "24h", "count"),
    ("web3_market", "web3_smart_money_participation"): _s(
        "1h", "last", "stock", "point_in_time", "traders"
    ),
    ("web3_market", "web3_smart_buy_tx_ratio"): _s("1h", "last", "stock", "point_in_time", "ratio"),
    ("web3_market", "web3_smart_holder_pct_med"): _s("1h", "last", "stock", "point_in_time", "pct"),
}


def get_day_aggregation(sub_category: str, metric_name: str) -> DayAggregationSpec | None:
    """读取登记规则；未登记返回 None，由物化层判 unavailable。"""
    return DAY_AGGREGATION_REGISTRY.get((sub_category, metric_name))
