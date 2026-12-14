"""DalSink — SilverRecord → 19-DAL 写入桥。

将 20-数据清洗中心的 SilverRecord 按 sub_category 路由到
19-数据访问层 MarketMacroRepository 的对应 upsert_* 方法。

设计原则：
  - gate_passed=False → 不写 DAL（仅 Bronze 审计）
  - 未知 sub_category → 跳过 + log.warning
  - upsert 异常 → fail-open（跳过该行，继续写入其余行）
  - 返回成功写入行数
"""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

import pandas as pd

from data_cleaning.contract import SilverRecord

logger = logging.getLogger(__name__)

# 多序列数据（PPI 分项 8 条、社融 flow/stock）在同一 timestamp 使用同名指标，
# 而 19 mm_metrics 主键含 metric_name；必须用 metrics["key"] 前缀消歧，否则互相覆盖。
MULTI_SERIES_PREFIX_SUB_CATEGORIES = frozenset({"ppi_component", "china_tsf"})

# 自动注入 19-数据访问层路径，使 dreambuddy_dal 可被 import（避免 ModuleNotFoundError）
# dal_sink.py 位于 20-数据清洗中心/data_cleaning/，向上 2 层到 dreambuddy-v2/，再加 19-数据访问层/
_DAL_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "19-数据访问层")
)
if os.path.isdir(_DAL_ROOT) and _DAL_ROOT not in sys.path:
    sys.path.insert(0, _DAL_ROOT)

# sub_category → (upsert 方法名, 所需列名列表)
_ROUTE_MAP: dict[str, tuple[str, list[str]]] = {
    "fear_greed": (
        "upsert_fear_greed",
        ["value", "value_classification", "timestamp"],
    ),
    "crypto_fear_greed": (  # fear_greed collector 实际产出的 sub_category
        "upsert_fear_greed",
        ["value", "value_classification", "timestamp"],
    ),
    "funding": (
        "upsert_funding_rate",
        ["funding_rate", "timestamp"],
    ),
    "open_interest": (
        "upsert_open_interest",
        ["open_interest", "sum_open_interest_value", "timestamp"],
    ),
    "long_short_ratio": (
        "upsert_long_short_ratio",
        ["long_account", "short_account", "long_short_ratio", "timestamp"],
    ),
    "taker_volume": (
        "upsert_taker_volume",
        ["buy_vol", "sell_vol", "buy_sell_volume_diff", "buy_sell_volume_ratio", "timestamp"],
    ),
    "liquidation": (
        "upsert_liquidation",
        ["order_quantity", "side", "price", "total_quantity", "timestamp"],
    ),
    # 🆕 P0-P2 通用指标路由：走 upsert_metric 通用 KV 存储
    "btc_onchain": ("upsert_metric", ["timestamp"]),
    "btc_metrics": ("upsert_metric", ["timestamp"]),
    "btc_basics": ("upsert_metric", ["timestamp"]),
    "btc_block": ("upsert_metric", ["timestamp"]),
    "eth_onchain": ("upsert_metric", ["timestamp"]),
    "eth_gas": ("upsert_metric", ["timestamp"]),
    "etf_flow": ("upsert_metric", ["timestamp"]),
    "etf_dashboard": ("upsert_metric", ["timestamp"]),
    "options": ("upsert_metric", ["timestamp"]),
    "cot": ("upsert_metric", ["timestamp"]),
    "stablecoins": ("upsert_metric", ["timestamp"]),
    "fear_greed_enhanced": ("upsert_metric", ["timestamp"]),
    "cmc_fear_greed": ("upsert_metric", ["timestamp"]),
    "search_trends": ("upsert_metric", ["timestamp"]),
    "crypto_sentiment": ("upsert_metric", ["timestamp"]),
}

# 字段名别名：collector 产出的字段名 → DAL 期望的字段名
_FIELD_ALIASES: dict[str, dict[str, str]] = {
    "crypto_fear_greed": {"classification": "value_classification"},
    "fear_greed": {"classification": "value_classification"},
}

# 需要 asset/symbol 列的 sub_category
_NEEDS_SYMBOL = {"funding", "open_interest", "long_short_ratio", "taker_volume", "liquidation"}

# 🆕 通用指标 sub_category 集合（走 upsert_metric）
_GENERIC_METRIC_ROUTES = {
    "btc_onchain",
    "btc_metrics",
    "btc_basics",
    "btc_block",
    "eth_onchain",
    "eth_gas",
    "etf_flow",
    "etf_dashboard",
    "options",
    "cot",
    "stablecoins",
    "fear_greed_enhanced",
    "cmc_fear_greed",
    "search_trends",
    "crypto_sentiment",
}

# 币安 Web3 逐币记录不进 DAL（体量大且与 23/40 交易标的不同链），
# 只放行聚合条 web3_market —— 与 19/scripts/backfill_18_records.py 的白名单保持一致。
_WEB3_PER_TOKEN_SOURCES = {"binance_web3_market", "binance_web3_token"}
_WEB3_AGG_SOURCES = {"binance_web3_agg"}
_WEB3_AGG_SUB_CATEGORY = "web3_market"


class DalSink:
    """SilverRecord → DAL 写入桥。

    Args:
        mm_repo: MarketMacroRepository 实例。None 时尝试从 dreambuddy_dal 获取。
    """

    def __init__(self, mm_repo: Optional[Any] = None) -> None:
        if mm_repo is None:
            try:
                from dreambuddy_dal import get_market_macro_repo

                mm_repo = get_market_macro_repo()
            except Exception:
                logger.warning("[DalSink] 无法从 dreambuddy_dal 获取默认 repo，DAL 写入将不可用")
                mm_repo = None
        self.mm_repo = mm_repo

    def write_silver(
        self,
        silver: SilverRecord,
        *,
        source: str,
        category: str,
        sub_category: str,
    ) -> int:
        """将 SilverRecord.df 按行写入 DAL。

        Returns:
            成功写入的行数。
        """
        if not silver.gate_passed:
            return 0

        # 币安 Web3：逐币榜单快照（数百个 BSC 小币 × 20+ 指标）不进 mm_metrics，
        # 只放行 18 域 BinanceWeb3MarketAggregator 产出的横截面聚合条 web3_market。
        # 说明：19 回填脚本 backfill_18_records 有同名白名单，此处是 Silver 直写通道的对应闸门。
        if source in _WEB3_PER_TOKEN_SOURCES:
            return 0
        if source in _WEB3_AGG_SOURCES and sub_category != _WEB3_AGG_SUB_CATEGORY:
            return 0
        if silver.df is None or silver.df.empty:
            return 0
        if self.mm_repo is None:
            return 0

        route_key = sub_category.lower()
        # 未知 sub_category 自动走通用指标路由（upsert_metric），不再跳过
        if route_key not in _ROUTE_MAP:
            method_name = "upsert_metric"
        else:
            method_name, _ = _ROUTE_MAP[route_key]
        method = getattr(self.mm_repo, method_name, None)
        if method is None:
            logger.warning("[DalSink] repo 缺少方法 %s，跳过", method_name)
            return 0

        df = silver.df
        written = 0
        for _, row in df.iterrows():
            try:
                kwargs = self._build_kwargs(route_key, row, source, category, sub_category)
                if kwargs is not None:
                    # 🆕 通用指标路由返回 __written__ 标记
                    if "__written__" in kwargs:
                        written += kwargs["__written__"]
                    else:
                        method(**kwargs)
                        written += 1
            except Exception as exc:
                logger.warning(
                    "[DalSink] %s 写入失败（行跳过）: %s",
                    method_name,
                    exc,
                )

        return written

    def _build_kwargs(
        self,
        route_key: str,
        row: pd.Series,
        source: str,
        category: str,
        sub_category: str,
    ) -> Optional[dict[str, Any]]:
        """从 DataFrame 行构建 upsert 方法参数。"""
        # 未知 sub_category 或已注册通用路由 → 走 upsert_metric 展开
        is_generic = (route_key not in _ROUTE_MAP) or (route_key in _GENERIC_METRIC_ROUTES)
        if not is_generic:
            _, required_cols = _ROUTE_MAP[route_key]
        else:
            required_cols = ["timestamp"]

        # 应用字段名别名（collector 产出字段名 → DAL 期望字段名）
        aliases = _FIELD_ALIASES.get(route_key, {})
        if aliases:
            row = row.rename(index=aliases)

        # 检查必需列
        for col in required_cols:
            if col not in row.index:
                return None

        # 解析 timestamp。FRED 的 observation_ts 是真实观测期（月初），
        # timestamp/fetched_at 是采集时刻；只有前者可作为 mm_metrics.period。
        ts = _parse_ts(row["timestamp"])
        if source == "fred" and "observation_ts" in row.index:
            observation_ts = row.get("observation_ts")
            if isinstance(observation_ts, str) and observation_ts.strip():
                try:
                    period = datetime.fromisoformat(observation_ts.strip().replace("Z", "+00:00"))
                    if period.tzinfo is None:
                        period = period.replace(tzinfo=timezone.utc)
                    ts = period
                except ValueError:
                    logger.warning(
                        "[DalSink] FRED %s 非法 observation_ts=%r，回退采集时间",
                        sub_category,
                        observation_ts,
                    )

        if route_key in ("fear_greed", "crypto_fear_greed"):
            return dict(  # noqa: C408
                value=int(row["value"]),
                value_classification=str(row["value_classification"]),
                ts=ts,
            )

        # 以下需要 symbol
        symbol = str(row.get("asset", row.get("symbol", "")))

        if route_key == "funding":
            return dict(  # noqa: C408
                symbol=symbol,
                funding_rate=Decimal(str(row["funding_rate"])),
                funding_ts=ts,
            )

        if route_key == "open_interest":
            return dict(  # noqa: C408
                symbol=symbol,
                open_interest=Decimal(str(row["open_interest"])),
                sum_open_interest_value=Decimal(str(row["sum_open_interest_value"])),
                ts=ts,
            )

        if route_key == "long_short_ratio":
            return dict(  # noqa: C408
                symbol=symbol,
                long_account=Decimal(str(row["long_account"])),
                short_account=Decimal(str(row["short_account"])),
                long_short_ratio=Decimal(str(row["long_short_ratio"])),
                ts=ts,
            )

        if route_key == "taker_volume":
            return dict(  # noqa: C408
                symbol=symbol,
                buy_vol=Decimal(str(row["buy_vol"])),
                sell_vol=Decimal(str(row["sell_vol"])),
                buy_sell_volume_diff=Decimal(str(row["buy_sell_volume_diff"])),
                buy_sell_volume_ratio=Decimal(str(row["buy_sell_volume_ratio"])),
                ts=ts,
            )

        if route_key == "liquidation":
            return dict(  # noqa: C408
                symbol=symbol,
                order_quantity=Decimal(str(row["order_quantity"])),
                side=str(row["side"]),
                price=Decimal(str(row["price"])),
                total_quantity=Decimal(str(row["total_quantity"])),
                ts=ts,
            )

        # 🆕 通用指标路由：将 metrics dict 展开为多行 upsert_metric 调用
        if is_generic:
            count = 0
            skip_cols = {"timestamp", "source", "category", "sub_category"}
            prefix = ""
            if sub_category in MULTI_SERIES_PREFIX_SUB_CATEGORIES:
                prefix = str(
                    row.get("key") or row.get("series_id") or row.get("series") or ""
                ).strip()
            for col_name, col_val in row.items():
                if col_name in skip_cols:
                    continue
                try:
                    val = float(col_val)
                except (ValueError, TypeError):
                    continue  # 跳过非数值字段
                metric_name = f"{prefix}.{col_name}" if prefix else str(col_name)
                try:
                    self.mm_repo.upsert_metric(
                        source=source,
                        sub_category=sub_category,
                        metric_name=metric_name,
                        metric_value=val,
                        ts=ts,
                    )
                    count += 1
                except Exception:
                    pass
            # 返回特殊标记，让 write_silver 知道已写入
            return {"__written__": count} if count > 0 else None

        return None


def _parse_ts(v) -> datetime:
    """将各种时间类型解析为 datetime。"""
    if isinstance(v, datetime):
        return v
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if isinstance(v, str):
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    return datetime.utcnow()
