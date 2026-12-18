"""DataRecord 统一数据契约 — 对齐 TECHNICAL_DESIGN.md §3.1。

所有采集器（SDK 轨 + 爬虫轨）产出统一 DataRecord，便于跨子系统消费与去重缓存。
约束：metrics 仅存 number/string，不嵌套对象；raw 保留上游原始响应以便溯源。
"""

from __future__ import annotations

import numbers
from dataclasses import dataclass
from datetime import datetime

from data_center.core.errors import ContractError

# 合法的 category 域
# 🆕 Phase A1：新增 "protocol" 用于 per-protocol TVL/费用数据（CoinFundamentalRanker 数据源）
# 🆕 Phase A2：新增 "coin" 用于 per-coin market_cap/supply 数据（CoinFundamentalRanker 数据源）
CATEGORIES = ("macro", "finance", "chain", "news", "web", "protocol", "coin", "bdsm", "prediction")

_ADJUSTMENTS = ("forward", "backward", "unadjusted", "not_applicable")
_UNIVERSE_POLICIES = ("point_in_time", "not_applicable")
_SEMANTIC_REQUIRED = ("event_time", "available_at", "adjustment", "unit", "universe_policy")


@dataclass
class DataRecord:
    source: str  # "fred"|"akshare"|"ccxt"|"etherscan"|"rsshub"|"scrapy"...
    category: str  # CATEGORIES 之一
    sub_category: str  # "cpi"|"ohlcv"|"whale"|"rss"...
    timestamp: str  # ISO8601 采集时间
    metrics: dict  # 扁平 number/string（core/breakdown）
    events: list[dict]  # 事件流（新闻/巨鲸/政策）
    timeseries: list[dict]  # 时序列（行情/指标）
    raw: dict  # 原始 payload（溯源）
    schema_version: str = "1.0"


def validate_record(rec: DataRecord) -> None:
    """校验 DataRecord 契约，违规抛 ContractError。"""
    if not rec.source or not rec.category or not rec.sub_category:
        raise ContractError("source/category/sub_category 不能为空")
    if rec.category not in CATEGORIES:
        raise ContractError(f"category {rec.category!r} 非法，应为 {CATEGORIES}")
    _validate_timestamp(rec.timestamp)
    _validate_metrics(rec.metrics)
    _validate_financial_semantics(rec.raw)


def _parse_aware_timestamp(ts: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, AttributeError) as e:
        raise ContractError(f"{field} 非合法 ISO8601: {ts!r}") from e
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ContractError(f"{field} 必须带时区: {ts!r}")
    return parsed


def _validate_timestamp(ts: str) -> None:
    _parse_aware_timestamp(ts, "timestamp")


def _validate_financial_semantics(raw: dict) -> None:
    """校验已声明的金融语义；存量无语义记录兼容，语义声明必须完整且合规。"""
    if not isinstance(raw, dict) or "semantics" not in raw:
        return
    semantics = raw["semantics"]
    if not isinstance(semantics, dict):
        raise ContractError("raw.semantics 必须是对象")
    missing = [field for field in _SEMANTIC_REQUIRED if field not in semantics]
    if missing:
        raise ContractError(f"金融语义缺少必填字段: {missing}")

    event_time = _parse_aware_timestamp(semantics["event_time"], "semantics.event_time")
    available_at = _parse_aware_timestamp(semantics["available_at"], "semantics.available_at")
    if available_at < event_time:
        raise ContractError(
            f"PIT 前视违规: available_at({available_at.isoformat()}) 早于 "
            f"event_time({event_time.isoformat()})"
        )

    adjustment = semantics["adjustment"]
    if adjustment not in _ADJUSTMENTS:
        raise ContractError(f"复权 adjustment={adjustment!r} 非法，应为 {_ADJUSTMENTS}")
    unit = semantics["unit"]
    if not isinstance(unit, str) or not unit.strip():
        raise ContractError("金融数据单位 unit 必须是非空字符串")

    universe_policy = semantics["universe_policy"]
    if universe_policy not in _UNIVERSE_POLICIES:
        raise ContractError(
            f"幸存者偏差策略 universe_policy={universe_policy!r} 非法，"
            f"应为 {_UNIVERSE_POLICIES}"
        )
    if universe_policy == "point_in_time" and not semantics.get("universe_as_of"):
        raise ContractError("point_in_time 标的池必须提供 universe_as_of，防幸存者偏差")


def _validate_metrics(metrics: dict) -> None:
    # numbers.Number 覆盖 Python int/float、numpy int64/float32、pandas Int64 等
    # bool 是 int 子类自动被允许；str 单独放行
    for k, v in metrics.items():
        if isinstance(v, (dict, list)):
            raise ContractError(f"metrics[{k!r}] 禁止嵌套 {type(v).__name__}，仅允许 number/string")
        if not isinstance(v, (numbers.Number, str)):
            raise ContractError(
                f"metrics[{k!r}] 类型 {type(v).__name__} 非法，仅允许 number/string"
            )
