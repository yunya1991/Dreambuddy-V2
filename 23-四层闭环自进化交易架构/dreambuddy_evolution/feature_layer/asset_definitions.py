"""多资产类别八维因子声明式矩阵（SPEC-20261216 P0-C）。

本模块是「资产类别 × 维度 × 数据源」的唯一声明处：

  - ``ASSET_CLASS_SPECS``：首期 6 类可点亮类别（crypto/precious_metal/
    industrial_metal/energy/us_index/us_stock）与其余 5 类灰显类别；
  - ``ASSET_DEFINITIONS``：非 crypto 类别的 own/proxy/public 因子清单，
    每项声明 (sub_category, metric_name, factor_name, dimension, 原生频率, 单位)；
  - ``DIMENSION_GAPS``：某类某维**确实无源**时的显式原因（unavailable，不占位伪造）；
  - ``PRICE_SERIES``：该类龙头用于价格上下文的序列键。

crypto 的 41 个定义仍由 ``exogenous_data_bridge.CROSS_ATTENTION_FACTOR_METRICS_P0``
（+ ``PANEL_EXTRA_FACTOR_METRICS``）承载，本模块不复制，避免双份 SSoT。

硬边界（SPEC §1.2）：
  - C3/C6 的加密原值与派生值禁止用于其他类；
  - VIX 属 C8 公共风险因子，禁止当个股/商品的 C2；
  - 周频（COT）/季频（WGC、SEC）序列由 day_agg 登记原生频率，物化层在
    **真实观测点**上加工（materializer 的 compact 路径），禁止日频前向填充；
  - 新因子一律 usage_scope=visual_only，入训练须另起 SPEC + A/B。
"""

from __future__ import annotations

from dataclasses import dataclass

# ── 取数优先级（声明顺序即降级顺序）────────────────────────────────
SOURCE_OWN = "own"  # 本类真实 realization
SOURCE_PROXY = "proxy"  # 同类替代源
SOURCE_PUBLIC = "public"  # 公共分量（C4/C8/市场级 news），逐资产只估 beta
SOURCE_KINDS = (SOURCE_OWN, SOURCE_PROXY, SOURCE_PUBLIC)

DEFAULT_ASSET_CLASS = "crypto"


@dataclass(frozen=True)
class AssetDefinition:
    """单个 (资产类别, 维度, 因子) 的声明。"""

    asset_class: str
    realization_id: str
    dimension: str
    factor_name: str
    sub_category: str
    metric_name: str
    display_name: str
    source_kind: str
    native_frequency: str  # 1d / 1w / 1M（1M 亦承载季频，靠 stale 阈值区分）
    unit: str
    note: str = ""

    def __post_init__(self) -> None:
        if self.source_kind not in SOURCE_KINDS:
            raise ValueError(f"unsupported source_kind: {self.source_kind}")
        if self.native_frequency not in {"1d", "1w", "1M"}:
            raise ValueError(f"unsupported native_frequency: {self.native_frequency}")


@dataclass(frozen=True)
class PriceSeries:
    """龙头价格上下文取数键。

    ``close_metric`` 必填；OHLC 三键为空表示该资产只有收盘价（has_ohlc=False，
    前端降级为收盘线图，不补高开低）。
    """

    sub_category: str
    close_metric: str
    volume_metric: str = ""
    open_metric: str = ""
    high_metric: str = ""
    low_metric: str = ""


@dataclass(frozen=True)
class AssetClassSpec:
    asset_class: str
    label: str
    leader: str
    members: tuple[str, ...]
    enabled: bool
    disabled_reason: str = ""


# ── 类别清单（顺序即面板选择器顺序）────────────────────────────────
ASSET_CLASS_SPECS: tuple[AssetClassSpec, ...] = (
    AssetClassSpec("crypto", "加密", "BTC", ("BTC", "ETH", "SOL"), True),
    AssetClassSpec("precious_metal", "贵金属", "XAU", ("XAU", "XAG"), True),
    AssetClassSpec("industrial_metal", "工业金属", "XCU", ("XCU",), True),
    AssetClassSpec("energy", "能源", "CL", ("CL", "BZ", "NG"), True),
    AssetClassSpec("us_index", "美股指数", "US500", ("US500", "US100", "DJIA"), True),
    AssetClassSpec(
        "us_stock", "美股个股", "NVDA", ("NVDA", "AAPL", "MSFT", "TSLA", "GOOGL", "META"), True
    ),
    AssetClassSpec("us_etf", "美股 ETF", "", (), False, "本类源未接"),
    AssetClassSpec("apac_index", "亚太指数", "", (), False, "本类源未接"),
    AssetClassSpec("cn_equity", "A 股", "", (), False, "本类源未接"),
    AssetClassSpec("fx", "外汇", "", (), False, "本类源未接"),
    AssetClassSpec("rates_credit", "利率信用", "", (), False, "本类源未接"),
)

ASSET_CLASS_ORDER: tuple[str, ...] = tuple(s.asset_class for s in ASSET_CLASS_SPECS)
SUPPORTED_ASSET_CLASSES: tuple[str, ...] = tuple(
    s.asset_class for s in ASSET_CLASS_SPECS if s.enabled
)

_ASSET_CLASS_BY_ID = {s.asset_class: s for s in ASSET_CLASS_SPECS}


def asset_class_spec(asset_class: str) -> AssetClassSpec:
    return _ASSET_CLASS_BY_ID[asset_class]


def is_supported(asset_class: str) -> bool:
    spec = _ASSET_CLASS_BY_ID.get(asset_class)
    return bool(spec and spec.enabled)


def resolve_asset(asset_class: str, asset: str | None = None) -> str:
    """选定标的：未传/不在类内时回退该类龙头；不跨类代填。"""
    spec = asset_class_spec(asset_class)
    if asset and asset in spec.members:
        return asset
    return spec.leader


# 首期 own 序列只覆盖龙头；其他成员暂无本类定义（见 realized_asset）。
OWN_REALIZED_ASSETS: dict[str, tuple[str, ...]] = {
    spec.asset_class: (spec.leader,) for spec in ASSET_CLASS_SPECS if spec.enabled and spec.leader
}


def realized_asset(asset_class: str, asset: str | None = None) -> str:
    """实际能提供 own 序列的标的（首期只有龙头）。

    类内其他成员（XAG/ETH/BZ/US100/AAPL…）尚无本类 own 定义，
    **禁止换名不换数**：回退龙头并在 payload 标注 requested_asset ≠ asset。
    """
    spec = asset_class_spec(asset_class)
    candidate = asset if asset and asset in spec.members else spec.leader
    return candidate if candidate in OWN_REALIZED_ASSETS.get(asset_class, ()) else spec.leader


# ── 价格上下文序列键（无条目 = 该类暂无可用价格序列，上下文为空）────
PRICE_SERIES: dict[str, PriceSeries] = {
    "BTC": PriceSeries("BTC/USDT", "close_1d", "volume_1d", "open_1d", "high_1d", "low_1d"),
    "XAU": PriceSeries("XAU", "close_usd", ""),
    "NVDA": PriceSeries("NVDA", "close_usd", "volume"),
    "XCU": PriceSeries("XCU", "close_usd", ""),
}


# ── 非 crypto 类别定义 ────────────────────────────────────────────
def _d(
    asset_class: str,
    dimension: str,
    factor_name: str,
    sub_category: str,
    metric_name: str,
    display_name: str,
    source_kind: str,
    native_frequency: str,
    unit: str,
    note: str = "",
) -> AssetDefinition:
    return AssetDefinition(
        asset_class=asset_class,
        realization_id=asset_class,
        dimension=dimension,
        factor_name=factor_name,
        sub_category=sub_category,
        metric_name=metric_name,
        display_name=display_name,
        source_kind=source_kind,
        native_frequency=native_frequency,
        unit=unit,
        note=note,
    )


# 公共分量：C4 宏观日历 + C8 跨市场风险（逐资产只估 beta，语义同 crypto 口径）。
_PUBLIC_FACTORS: tuple[tuple[str, str, str, str], ...] = (
    # (dimension, factor_name, sub_category, metric_name)
    ("C4", "cpi_z_momentum", "CPIAUCSL", "value"),
    ("C4", "ppi_z_momentum", "PPIACO", "value"),
    ("C4", "fed_hike_prob", "fedwatch", "hike_prob"),
    ("C4", "fed_hold_prob", "fedwatch", "hold_prob"),
    ("C4", "fed_funds", "FEDFUNDS", "value"),
    ("C8", "us10y", "DGS10", "value"),
    ("C8", "dxy_broad", "DTWEXBGS", "value"),
    ("C8", "vix", "VIXCLS", "value"),
)


def _public_definitions(asset_class: str) -> list[AssetDefinition]:
    out = []
    for dim, factor_name, sub, metric in _PUBLIC_FACTORS:
        freq = "1M" if sub in {"CPIAUCSL", "PPIACO", "FEDFUNDS"} else "1d"
        unit = "index" if sub in {"CPIAUCSL", "PPIACO"} else "pct"
        out.append(
            _d(
                asset_class,
                dim,
                factor_name,
                sub,
                metric,
                factor_name,
                SOURCE_PUBLIC,
                freq,
                unit,
                note="公共分量：逐资产只估 beta，不冒充本类 realization",
            )
        )
    return out


_PRECIOUS_METAL: tuple[AssetDefinition, ...] = (
    _d(
        "precious_metal",
        "C2",
        "gold_implied_vol",
        "CBOE_GVZ",
        "close",
        "黄金隐含波动率 GVZ",
        SOURCE_OWN,
        "1d",
        "index",
        note="CBOE GVZ 日频（2009-09 起）；本类 own 情绪源，VIX 属 C8 禁止替代",
    ),
    _d(
        "precious_metal",
        "C1",
        "gold_cot_noncomm_net",
        "GOLD_FUTURES_COMEX",
        "noncomm_net",
        "黄金非商业净持仓",
        SOURCE_OWN,
        "1w",
        "contracts",
        note="CFTC COT 周频，发布点为周五 20:30Z",
    ),
    _d(
        "precious_metal",
        "C1",
        "gold_cot_open_interest",
        "GOLD_FUTURES_COMEX",
        "open_interest",
        "黄金期货持仓量",
        SOURCE_OWN,
        "1w",
        "contracts",
    ),
    _d(
        "precious_metal",
        "C3",
        "gold_central_bank_demand",
        "GOLD_SUPPLY_DEMAND",
        "central_banks",
        "央行购金需求",
        SOURCE_OWN,
        "1M",
        "tonnes",
        note="WGC 季频，事件锚；禁止日频前向填充",
    ),
    _d(
        "precious_metal",
        "C1",
        "gold_etf_demand",
        "GOLD_SUPPLY_DEMAND",
        "gold_etfs",
        "黄金 ETF 需求",
        SOURCE_OWN,
        "1M",
        "tonnes",
        note="WGC 季频",
    ),
    _d(
        "precious_metal",
        "C6",
        "real_rate_10y",
        "DFII10",
        "value",
        "10 年期实际利率",
        SOURCE_OWN,
        "1d",
        "pct",
        note="黄金估值锚：实际利率上行压制金价",
    ),
    _d(
        "precious_metal",
        "C7",
        "gold_volume_usd",
        "XAU",
        "volume_usd",
        "黄金成交额",
        SOURCE_OWN,
        "1d",
        "USD",
    ),
    _d(
        "precious_metal",
        "news",
        "gold_news_volume",
        "GDELT_GOLD",
        "article_count",
        "黄金市场新闻量（GDELT）",
        SOURCE_PUBLIC,
        "1d",
        "articles",
        note="市场级 news：关键词日频时间线，逐资产只估 beta；只表征注意力，不指多空",
    ),
)

_INDUSTRIAL_METAL: tuple[AssetDefinition, ...] = (
    _d(
        "industrial_metal",
        "C1",
        "copper_cot_noncomm_net",
        "COPPER_FUTURES_COMEX",
        "noncomm_net",
        "铜非商业净持仓",
        SOURCE_OWN,
        "1w",
        "contracts",
    ),
    _d(
        "industrial_metal",
        "C3",
        "lme_copper_stock",
        "LME_COPPER_STOCK",
        "stock",
        "LME 铜库存",
        SOURCE_OWN,
        "1d",
        "tonnes",
    ),
    _d(
        "industrial_metal",
        "C6",
        "lme_copper_spread_3m_cash",
        "LME_COPPER_STOCK",
        "spread_3m_cash",
        "LME 铜 3M-现货价差",
        SOURCE_OWN,
        "1d",
        "USD",
        note="期限结构：contango 为正，backwardation 为负",
    ),
    _d(
        "industrial_metal",
        "news",
        "copper_news_volume",
        "GDELT_COPPER",
        "article_count",
        "铜市场新闻量（GDELT）",
        SOURCE_PUBLIC,
        "1d",
        "articles",
        note="市场级 news：关键词日频时间线，逐资产只估 beta；只表征注意力，不指多空",
    ),
)

_ENERGY: tuple[AssetDefinition, ...] = (
    _d(
        "energy",
        "C2",
        "oil_implied_vol",
        "CBOE_OVX",
        "close",
        "原油隐含波动率 OVX",
        SOURCE_OWN,
        "1d",
        "index",
        note="CBOE OVX 日频（2009-09 起）；本类 own 情绪源，VIX 属 C8 禁止替代",
    ),
    _d(
        "energy",
        "C6",
        "brent_wti_spread",
        "CL_BZ_SPREAD",
        "brent_wti_spread",
        "Brent−WTI 价差",
        SOURCE_OWN,
        "1d",
        "USD",
        note=(
            "派生：DCOILBRENTEU−DCOILWTICO，只取交集交易日；"
            "WTI 自 1986、Brent 自 1987 起，跨度差异见 lineage"
        ),
    ),
    _d(
        "energy",
        "C1",
        "wti_cot_noncomm_net",
        "WTI_CRUDE_FUTURES_NYMEX",
        "noncomm_net",
        "WTI 非商业净持仓",
        SOURCE_OWN,
        "1w",
        "contracts",
    ),
    _d(
        "energy",
        "C3",
        "eia_crude_stocks",
        "EIA_CRUDE_OIL_STOCKS",
        "stocks_kbbl",
        "EIA 原油库存",
        SOURCE_OWN,
        "1w",
        "kbbl",
        note="EIA 周表，发布时间 = 周五截止 + 下周三 15:30Z",
    ),
    _d(
        "energy",
        "C3",
        "eia_gasoline_stocks",
        "EIA_GASOLINE_STOCKS",
        "stocks_kbbl",
        "EIA 汽油库存",
        SOURCE_OWN,
        "1w",
        "kbbl",
    ),
    _d(
        "energy",
        "news",
        "oil_news_volume",
        "GDELT_OIL",
        "article_count",
        "原油市场新闻量（GDELT）",
        SOURCE_PUBLIC,
        "1d",
        "articles",
        note="市场级 news：关键词日频时间线，逐资产只估 beta；只表征注意力，不指多空",
    ),
    _d(
        "energy",
        "C7",
        "wti_open_interest",
        "WTI_CRUDE_FUTURES_NYMEX",
        "open_interest",
        "WTI 持仓量（流动性代理）",
        SOURCE_PROXY,
        "1w",
        "contracts",
        note=(
            "CFTC COT 周频持仓量：C7 流动性代理，不是成交量；"
            "yfinance CL=F 成交量实测被 Yahoo 429 阻断，按 SPEC W3-C7 二选一降级"
        ),
    ),
)

_US_INDEX: tuple[AssetDefinition, ...] = (
    _d(
        "us_index",
        "C1",
        "sp500_cot_noncomm_net",
        "SP500_FUTURES_CME",
        "noncomm_net",
        "E-mini S&P500 非商业净持仓",
        SOURCE_OWN,
        "1w",
        "contracts",
    ),
    _d(
        "us_index",
        "C2",
        "cboe_index_pc_ratio",
        "CBOE_INDEX_PUT_CALL",
        "pc_ratio",
        "CBOE 指数期权 Put/Call",
        SOURCE_OWN,
        "1d",
        "ratio",
    ),
    _d(
        "us_index",
        "C2",
        "cboe_total_pc_ratio",
        "CBOE_TOTAL_PUT_CALL",
        "pc_ratio",
        "CBOE 全市场 Put/Call",
        SOURCE_OWN,
        "1d",
        "ratio",
    ),
    _d(
        "us_index",
        "news",
        "equity_news_volume",
        "GDELT_EQUITY",
        "article_count",
        "美股市场新闻量（GDELT）",
        SOURCE_PUBLIC,
        "1d",
        "articles",
        note="市场级 news：关键词日频时间线，逐资产只估 beta；只表征注意力，不指多空",
    ),
)

_US_STOCK: tuple[AssetDefinition, ...] = (
    _d(
        "us_stock",
        "C3",
        "nvda_revenue",
        "SEC_FUNDAMENTALS_NVDA",
        "revenue",
        "NVDA 季度营收",
        SOURCE_OWN,
        "1M",
        "USD",
        note="SEC EDGAR companyfacts 季频；Q4=年度−Q1~Q3",
    ),
    _d(
        "us_stock",
        "C3",
        "nvda_gross_margin_pct",
        "SEC_FUNDAMENTALS_NVDA",
        "gross_margin_pct",
        "NVDA 毛利率",
        SOURCE_OWN,
        "1M",
        "pct",
    ),
    _d(
        "us_stock",
        "C6",
        "nvda_net_margin_pct",
        "SEC_FUNDAMENTALS_NVDA",
        "net_margin_pct",
        "NVDA 净利率",
        SOURCE_OWN,
        "1M",
        "pct",
        note="盈利质量代理；PE 派生需股价/每股收益对齐，属后续工作包",
    ),
    _d(
        "us_stock",
        "C7",
        "nvda_volume",
        "NVDA",
        "volume",
        "NVDA 成交量",
        SOURCE_OWN,
        "1d",
        "shares",
    ),
    _d(
        "us_stock",
        "C7",
        "nvda_amount_usd",
        "NVDA",
        "amount_usd",
        "NVDA 成交额",
        SOURCE_OWN,
        "1d",
        "USD",
    ),
    _d(
        "us_stock",
        "news",
        "nvda_news_volume",
        "GDELT_NVDA",
        "article_count",
        "NVDA/半导体新闻量（GDELT）",
        SOURCE_PUBLIC,
        "1d",
        "articles",
        note="市场级 news：行业关键词日频时间线，逐资产只估 beta；只表征注意力，不指多空",
    ),
)


ASSET_DEFINITIONS: dict[str, tuple[AssetDefinition, ...]] = {
    "crypto": (),  # crypto 由 P0 清单承载，勿在此复制
    "precious_metal": _PRECIOUS_METAL + tuple(_public_definitions("precious_metal")),
    "industrial_metal": _INDUSTRIAL_METAL + tuple(_public_definitions("industrial_metal")),
    "energy": _ENERGY + tuple(_public_definitions("energy")),
    "us_index": _US_INDEX + tuple(_public_definitions("us_index")),
    "us_stock": _US_STOCK + tuple(_public_definitions("us_stock")),
}


# ── 无源维度的显式原因（不注册假因子、不占位）──────────────────────
DIMENSION_GAPS: dict[str, dict[str, str]] = {
    "crypto": {},
    "precious_metal": {},
    "industrial_metal": {
        "C2": "前置条件=COMEX/LME 铜期权隐含波动率商业源；P2 工作包：商业源评估后接入",
        "C7": "铜无成交量序列（现仅 close_usd）",
    },
    "energy": {},
    "us_index": {
        "C3": "前置条件=成分股快照表；P2 工作包：成分聚合盈利（≥8 季）",
        "C6": "前置条件=成分聚合管线；P2 工作包：指数级 EPS/PE 长历史",
        "C7": "前置条件=成分快照表；P2 工作包：成分日线广度派生",
    },
    "us_stock": {
        "C1": "OKX 代币化美股永续未采集（funding/OI 缺失）",
        "C2": "个股情绪无源；VIX 属 C8 公共风险因子，禁止当个股 C2",
    },
}


def definitions_for(asset_class: str) -> tuple[AssetDefinition, ...]:
    """该类别的声明式定义（crypto 返回空，由 P0 清单承载）。"""
    return ASSET_DEFINITIONS.get(asset_class, ())


def factor_names_for(asset_class: str) -> frozenset[str]:
    return frozenset(d.factor_name for d in definitions_for(asset_class))


def dimension_gap(asset_class: str, dimension: str) -> str:
    return DIMENSION_GAPS.get(asset_class, {}).get(dimension, "")


def price_series_for(asset: str) -> PriceSeries | None:
    return PRICE_SERIES.get(asset)


def asset_class_payload() -> list[dict]:
    """前端两级选择器的数据源（前端不硬编码类别/标的）。"""
    return [
        {
            "asset_class": spec.asset_class,
            "label": spec.label,
            "leader": spec.leader,
            "members": list(spec.members),
            "enabled": spec.enabled,
            "disabled_reason": spec.disabled_reason,
            "dimension_gaps": dict(DIMENSION_GAPS.get(spec.asset_class, {})),
        }
        for spec in ASSET_CLASS_SPECS
    ]
