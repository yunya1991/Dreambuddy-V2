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
    leader_asset: str = "BTC",
) -> ProcessingSpec:
    return ProcessingSpec(
        factor_name=factor_name,
        transform_type=transform_type,
        feature_role=feature_role,
        leader_asset=leader_asset,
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
    "smart_buy_tx_ratio": _p(
        "smart_buy_tx_ratio",
        "none",
        "state",
        "btc_trailing_1d_log_return",
        0.10,
        10,
        "买入笔数占比是 0-1 有界量",
    ),
    # ===== 多资产类别 own 源（SPEC-20261216 P0-C）=====
    # COT 周频持仓：净持仓本身是位置状态（零轴=多空均衡），OI 存量看增减。
    "gold_cot_noncomm_net": _p(
        "gold_cot_noncomm_net",
        "none",
        "state",
        "xau_trailing_30d_log_return",
        0.10,
        30,
        "非商业净持仓刻画黄金期货投机仓位",
        leader_asset="XAU",
    ),
    "gold_cot_open_interest": _p(
        "gold_cot_open_interest",
        "diff1",
        "state",
        "xau_trailing_30d_log_return",
        0.10,
        30,
        "期货持仓量存量看增减",
        leader_asset="XAU",
    ),
    "copper_cot_noncomm_net": _p(
        "copper_cot_noncomm_net",
        "none",
        "state",
        "xcu_trailing_30d_log_return",
        0.10,
        30,
        "非商业净持仓刻画铜期货投机仓位",
        leader_asset="XCU",
    ),
    "wti_cot_noncomm_net": _p(
        "wti_cot_noncomm_net",
        "none",
        "state",
        "cl_trailing_30d_log_return",
        0.10,
        30,
        "非商业净持仓刻画原油期货投机仓位",
        leader_asset="CL",
    ),
    "sp500_cot_noncomm_net": _p(
        "sp500_cot_noncomm_net",
        "none",
        "state",
        "us500_trailing_30d_log_return",
        0.10,
        30,
        "非商业净持仓刻画股指期货投机仓位",
        leader_asset="US500",
    ),
    # WGC 季频供需：已是季度流量，不再差分。
    "gold_central_bank_demand": _p(
        "gold_central_bank_demand",
        "none",
        "state",
        "xau_trailing_30d_log_return",
        0.05,
        120,
        "央行购金是黄金需求的慢变量",
        leader_asset="XAU",
    ),
    "gold_etf_demand": _p(
        "gold_etf_demand",
        "none",
        "state",
        "xau_trailing_30d_log_return",
        0.05,
        120,
        "ETF 需求是黄金投资需求的季度流量",
        leader_asset="XAU",
    ),
    "real_rate_10y": _p(
        "real_rate_10y",
        "none",
        "state",
        "xau_trailing_30d_log_return",
        0.10,
        30,
        "实际利率是黄金的持有成本锚，水平对动态锚读偏离",
        leader_asset="XAU",
    ),
    "gold_volume_usd": _p(
        "gold_volume_usd",
        "log",
        "state",
        "xau_abs_1d_log_return",
        0.10,
        10,
        "成交额压缩重尾后刻画参与度",
        {"offset": 1.0},
        leader_asset="XAU",
    ),
    # LME 库存与期限结构。
    "lme_copper_stock": _p(
        "lme_copper_stock",
        "diff1",
        "state",
        "xcu_trailing_30d_log_return",
        0.10,
        30,
        "库存存量看周变化，累库压制铜价",
        leader_asset="XCU",
    ),
    "lme_copper_spread_3m_cash": _p(
        "lme_copper_spread_3m_cash",
        "none",
        "state",
        "xcu_trailing_30d_log_return",
        0.10,
        30,
        "3M-现货价差是期限结构位置量（零轴=平水）",
        leader_asset="XCU",
    ),
    # EIA 周度库存：周变化。
    "eia_crude_stocks": _p(
        "eia_crude_stocks",
        "diff1",
        "state",
        "cl_trailing_30d_log_return",
        0.10,
        30,
        "原油库存看周度累库/去库",
        leader_asset="CL",
    ),
    "eia_gasoline_stocks": _p(
        "eia_gasoline_stocks",
        "diff1",
        "state",
        "cl_trailing_30d_log_return",
        0.10,
        30,
        "汽油库存看周度累库/去库",
        leader_asset="CL",
    ),
    # CBOE put/call：有界位置量。
    "cboe_index_pc_ratio": _p(
        "cboe_index_pc_ratio",
        "none",
        "state",
        "us500_trailing_1d_log_return",
        0.10,
        10,
        "指数期权 put/call 是有界位置量，不重复差分",
        leader_asset="US500",
    ),
    "cboe_total_pc_ratio": _p(
        "cboe_total_pc_ratio",
        "none",
        "state",
        "us500_trailing_1d_log_return",
        0.10,
        10,
        "全市场 put/call 是有界位置量",
        leader_asset="US500",
    ),
    # 商品隐含波动率（SPEC-20261217 P0-D W1）：波动率水平是有界位置量，不重复差分。
    "gold_implied_vol": _p(
        "gold_implied_vol",
        "none",
        "state",
        "xau_trailing_1d_log_return",
        0.10,
        10,
        "GVZ 是黄金期权隐含波动率的水平量，按分位读恐慌拥挤度",
        leader_asset="XAU",
    ),
    "oil_implied_vol": _p(
        "oil_implied_vol",
        "none",
        "state",
        "cl_trailing_1d_log_return",
        0.10,
        10,
        "OVX 是原油期权隐含波动率的水平量，按分位读恐慌拥挤度",
        leader_asset="CL",
    ),
    # Brent−WTI 价差（P0-D W3-C6）：跨市场紧张度位置量，零轴=两油价平水。
    "brent_wti_spread": _p(
        "brent_wti_spread",
        "none",
        "state",
        "cl_trailing_30d_log_return",
        0.10,
        30,
        "Brent−WTI 价差走阔=非美现货紧张，属能源跨市场结构状态量",
        leader_asset="CL",
    ),
    # GDELT 关键词时间线（P0-D W2）：日频新闻条数零膨胀重尾，log1p 后只刻画注意力。
    "gold_news_volume": _p(
        "gold_news_volume",
        "log",
        "state",
        "xau_abs_1d_log_return",
        0.10,
        10,
        "黄金新闻条数压缩重尾后刻画注意力强度，不映射方向",
        {"offset": 1.0},
        leader_asset="XAU",
    ),
    "copper_news_volume": _p(
        "copper_news_volume",
        "log",
        "state",
        "xcu_abs_1d_log_return",
        0.10,
        10,
        "铜新闻条数压缩重尾后刻画注意力强度，不映射方向",
        {"offset": 1.0},
        leader_asset="XCU",
    ),
    "oil_news_volume": _p(
        "oil_news_volume",
        "log",
        "state",
        "cl_abs_1d_log_return",
        0.10,
        10,
        "原油新闻条数压缩重尾后刻画注意力强度，不映射方向",
        {"offset": 1.0},
        leader_asset="CL",
    ),
    "equity_news_volume": _p(
        "equity_news_volume",
        "log",
        "state",
        "us500_abs_1d_log_return",
        0.10,
        10,
        "美股新闻条数压缩重尾后刻画注意力强度，不映射方向",
        {"offset": 1.0},
        leader_asset="US500",
    ),
    "nvda_news_volume": _p(
        "nvda_news_volume",
        "log",
        "state",
        "nvda_abs_1d_log_return",
        0.10,
        10,
        "NVDA/半导体新闻条数压缩重尾后刻画注意力强度，不映射方向",
        {"offset": 1.0},
        leader_asset="NVDA",
    ),
    # energy C7 流动性代理（P0-D W3-C7）：持仓量是存量，先看增减；不冒充成交量。
    "wti_open_interest": _p(
        "wti_open_interest",
        "diff1",
        "state",
        "cl_trailing_30d_log_return",
        0.10,
        21,
        "WTI 期货持仓量作为流动性/参与度代理，按增减读，不是成交量",
        leader_asset="CL",
    ),
    # SEC 季度财报：营收重尾取对数；利润率是有界比例。
    "nvda_revenue": _p(
        "nvda_revenue",
        "log",
        "state",
        "nvda_trailing_30d_log_return",
        0.05,
        150,
        "季度营收压缩重尾后看增长",
        {"offset": 1.0},
        leader_asset="NVDA",
    ),
    "nvda_gross_margin_pct": _p(
        "nvda_gross_margin_pct",
        "none",
        "state",
        "nvda_trailing_30d_log_return",
        0.05,
        150,
        "毛利率是有界盈利质量比例",
        leader_asset="NVDA",
    ),
    "nvda_net_margin_pct": _p(
        "nvda_net_margin_pct",
        "none",
        "state",
        "nvda_trailing_30d_log_return",
        0.05,
        150,
        "净利率是有界盈利质量比例",
        leader_asset="NVDA",
    ),
    "nvda_volume": _p(
        "nvda_volume",
        "log",
        "state",
        "nvda_abs_1d_log_return",
        0.10,
        10,
        "成交量压缩重尾后刻画参与度",
        {"offset": 1.0},
        leader_asset="NVDA",
    ),
    "nvda_amount_usd": _p(
        "nvda_amount_usd",
        "log",
        "state",
        "nvda_abs_1d_log_return",
        0.10,
        10,
        "成交额压缩重尾后刻画参与度",
        {"offset": 1.0},
        leader_asset="NVDA",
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
