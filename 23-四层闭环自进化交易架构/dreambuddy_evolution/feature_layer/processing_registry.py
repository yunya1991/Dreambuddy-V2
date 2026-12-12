"""WP-R2 技术化方法登记 SSoT。

逐因子冻结数据形态、经济依据、龙头资产与主验证端点；任何版本都必须先登记，
再运行关联验证。禁止根据 IC 结果回本表调参。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, replace


@dataclass(frozen=True)
class ProcessingSpec:
    factor_name: str
    transform_type: str
    feature_role: str
    leader_asset: str
    primary_endpoint: str
    delta_min: float
    lag_max_days: int
    rationale: str
    version: str = "r2.1"
    scale_type: str = "rolling_mad"
    transform_extra: dict = field(default_factory=dict)

    @property
    def method_id(self) -> str:
        return f"{self.factor_name}.{self.version}"


def _p(
    factor_name: str,
    transform_type: str,
    feature_role: str,
    primary_endpoint: str,
    delta_min: float,
    lag_max_days: int,
    rationale: str,
    transform_extra: dict | None = None,
    scale_type: str = "rolling_mad",
) -> ProcessingSpec:
    return ProcessingSpec(
        factor_name=factor_name,
        transform_type=transform_type,
        feature_role=feature_role,
        leader_asset="BTC",
        primary_endpoint=primary_endpoint,
        delta_min=delta_min,
        lag_max_days=lag_max_days,
        rationale=rationale,
        scale_type=scale_type,
        transform_extra=transform_extra or {},
    )


# 端点均为平稳化收益，不使用价格水平，避免非平稳伪相关。
PROCESSING_REGISTRY: dict[str, ProcessingSpec] = {
    # C1：流量围绕零轴；OI 为趋势存量；清算为零膨胀强度。
    "etf_total_flow": _p(
        "etf_total_flow",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "ETF净流刻画资金冲击状态",
    ),
    "funding_rate": _p(
        "funding_rate",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "资金费率刻画杠杆拥挤状态",
    ),
    "long_short_ratio": _p(
        "long_short_ratio",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "多空账户比刻画仓位情绪",
    ),
    "open_interest": _p(
        "open_interest",
        "diff1",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "OI存量先看杠杆增减",
    ),
    "exchange_inflow_24h": _p(
        "exchange_inflow_24h",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "交易所净流已是区间变化量",
    ),
    "liq_long_24h": _p(
        "liq_long_24h",
        "log",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "多头清算强度与波动状态相关",
        {"offset": 1.0},
    ),
    "liq_short_24h": _p(
        "liq_short_24h",
        "log",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "空头清算强度与波动状态相关",
        {"offset": 1.0},
    ),
    # C2：有界或已派生情绪量，不重复差分。
    "fear_greed": _p(
        "fear_greed",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "恐慌贪婪刻画情绪状态",
    ),
    "fg_momentum": _p(
        "fg_momentum", "none", "state", "btc_trailing_1d_log_return", 0.10, 10, "情绪动量已是派生量"
    ),
    "fg_volatility": _p(
        "fg_volatility",
        "none",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "情绪波动的对应端点为绝对收益",
    ),
    "fg_capital_flow": _p(
        "fg_capital_flow",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "情绪资金分量刻画资金状态",
    ),
    "fg_funding": _p(
        "fg_funding",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "情绪资金费率分量刻画杠杆状态",
    ),
    # C3：网络存量看变化；有界比例保留水平锚。
    "active_addresses": _p(
        "active_addresses",
        "diff1",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "活跃地址存量看网络活动变化",
    ),
    "tx_count_24h": _p(
        "tx_count_24h",
        "diff1",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "交易计数变化刻画网络活动冲击",
    ),
    "exchange_balance_chg": _p(
        "exchange_balance_chg",
        "none",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "余额变化率已是变化量",
    ),
    "profit_supply_pct": _p(
        "profit_supply_pct",
        "none",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "获利供给比例刻画持币状态",
    ),
    "hashrate": _p(
        "hashrate",
        "diff1",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "算力趋势存量看增长变化",
    ),
    "sth_supply_pct": _p(
        "sth_supply_pct",
        "none",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "短持供给比例刻画筹码状态",
    ),
    # C4：宏观水平看变化；低频发布按真实发布点计算。
    "cpi_z_momentum": _p(
        "cpi_z_momentum",
        "diff1",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        300,
        "CPI水平量先取月度变化",
    ),
    "ppi_z_momentum": _p(
        "ppi_z_momentum",
        "diff1",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        300,
        "PPI水平量先取月度变化",
    ),
    "fed_hike_prob": _p(
        "fed_hike_prob",
        "diff1",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "加息概率差分刻画政策重定价",
    ),
    "fed_hold_prob": _p(
        "fed_hold_prob",
        "diff1",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "维持概率差分刻画政策重定价",
    ),
    "fed_funds": _p(
        "fed_funds",
        "diff1",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        300,
        "政策利率看变化而非水平",
    ),
    "days_to_fomc": _p(
        "days_to_fomc",
        "none",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        0,
        "事件时间不适用动态或统计锚",
    ),
    # C6：价格派生估值只作滞后状态，不作前瞻因子。
    "mvrv": _p(
        "mvrv",
        "detrend_causal",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "MVRV刻画估值状态且需单边去趋势",
    ),
    "nupl": _p(
        "nupl",
        "detrend_causal",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "NUPL刻画盈亏状态且需单边去趋势",
    ),
    "puell_multiple": _p(
        "puell_multiple",
        "detrend_causal",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "Puell刻画发行收入状态且需单边去趋势",
    ),
    "reserve_risk": _p(
        "reserve_risk",
        "detrend_causal",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "储备风险为慢变量估值状态",
    ),
    # C7：稳定币净发行是流动性候选，历史结果只可作historical证据。
    "btc_dominance": _p(
        "btc_dominance",
        "diff1",
        "state",
        "btc_trailing_30d_log_return",
        0.10,
        10,
        "主导率份额看轮动变化",
    ),
    "stablecoin_total": _p(
        "stablecoin_total",
        "diff1",
        "forward",
        "btc_forward_7d_log_return",
        0.05,
        10,
        "稳定币净发行刻画潜在购买力",
    ),
    "global_change_24h": _p(
        "global_change_24h",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "全市场变化率已是区间量",
    ),
    # C8：利率/美元/VIX优先看变化，不预设交易方向。
    "us10y": _p(
        "us10y", "diff1", "state", "btc_trailing_1d_log_return", 0.10, 10, "美债收益率看利率冲击"
    ),
    "dxy_broad": _p(
        "dxy_broad", "diff1", "state", "btc_trailing_1d_log_return", 0.10, 10, "美元指数看美元变化"
    ),
    "vix": _p("vix", "diff1", "state", "btc_abs_1d_log_return", 0.10, 10, "VIX变化刻画风险状态"),
    # 新闻：计数为零膨胀或累计量，只验证注意力状态。
    "news_count_24h": _p(
        "news_count_24h",
        "log",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "新闻计数压缩重尾后刻画注意力",
        {"offset": 1.0},
    ),
    "total_news_records": _p(
        "total_news_records",
        "diff1",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "累计新闻记录看新增注意力",
    ),
    # ------------------------------------------------- C2 扩容（2026-12-12）
    # 双腿：DVOL/PCR 走长历史或自然累积；榜单 6 因子按 C1 模式先展示后训练。
    "dvol_btc": _p(
        "dvol_btc",
        "diff1",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "隐含波动指数看变化而非水平",
    ),
    "opt_put_call_oi_ratio": _p(
        "opt_put_call_oi_ratio",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "OI 加权持仓比是有界位置量，不重复差分",
    ),
    "social_sentiment_btc": _p(
        "social_sentiment_btc",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "社媒情绪已是 -1/0/+1 有界打分",
    ),
    "social_sentiment_breadth": _p(
        "social_sentiment_breadth",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "情绪宽度是 0-1 有界占比",
    ),
    "search_attention": _p(
        "search_attention",
        "log",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "搜索计数压缩重尾后刻画注意力",
        {"offset": 1.0},
    ),
    "smart_money_participation": _p(
        "smart_money_participation",
        "log",
        "state",
        "btc_abs_1d_log_return",
        0.10,
        10,
        "参与人数计数压缩重尾后看广度",
        {"offset": 1.0},
    ),
    "smart_buy_tx_ratio": _p(
        "smart_buy_tx_ratio",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "买入笔数占比是 0-1 有界量",
    ),
    "smart_holder_pct": _p(
        "smart_holder_pct",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "持仓占比是 0-1 有界位置量",
    ),
}


# 确定性诊断显示这些序列含大量真实零变化，MAD 频繁为 0；滚动 std 保留
# 零观测，不删点，也不根据任何关联结果选择。其余因子继续使用稳健 MAD。
ZERO_INFLATED_STD_FACTORS = frozenset(
    {"funding_rate", "cpi_z_momentum", "ppi_z_momentum", "fed_funds", "us10y", "dxy_broad", "vix"}
)
for _factor_name in ZERO_INFLATED_STD_FACTORS:
    PROCESSING_REGISTRY[_factor_name] = replace(
        PROCESSING_REGISTRY[_factor_name], scale_type="rolling_std"
    )

# FRED 日频为交易日观测：周末/假日不填值，变化量使用前一真实交易日。
BUSINESS_DAY_OBSERVATION_GAP_FACTORS = frozenset({"us10y", "dxy_broad", "vix"})
for _factor_name in BUSINESS_DAY_OBSERVATION_GAP_FACTORS:
    _spec = PROCESSING_REGISTRY[_factor_name]
    _extra = dict(_spec.transform_extra)
    _extra["allow_observation_gap"] = True
    PROCESSING_REGISTRY[_factor_name] = replace(_spec, transform_extra=_extra)


def get_processing(factor_name: str) -> ProcessingSpec:
    """未登记即报错，禁止隐式回退到统一变换。"""
    return PROCESSING_REGISTRY[factor_name]


def processing_registry_hash() -> str:
    """候选与参数冻结哈希，验证报告必须携带。"""
    payload = json.dumps(
        {k: asdict(v) for k, v in sorted(PROCESSING_REGISTRY.items())},
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
