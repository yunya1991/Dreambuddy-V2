"""预测市场统一 DTO：写入、As-Of 查询与只读视图。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

PM_SCHEMA_VERSION = "pm_v1"
PM_HEAT_VERSION = "pm_heat_v1"
VENUES = ("polymarket", "kalshi")


def ensure_utc(value: datetime | None, *, field: str = "timestamp") -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError(f"{field} 必须是带时区的 datetime")
    return value.astimezone(timezone.utc)


def iso_ts(value: datetime | None) -> str | None:
    value = ensure_utc(value)
    if value is None:
        return None
    return value.isoformat().replace("+00:00", "Z")


def parse_ts(value: str | datetime | None) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return ensure_utc(value)
    return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def decimal_value(value: Decimal | int | float | str | None, *, field: str) -> Decimal | None:
    if value is None:
        return None
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except Exception as exc:
        raise ValueError(f"{field} 必须是十进制数") from exc
    if not result.is_finite():
        raise ValueError(f"{field} 不得为 NaN 或 Infinity")
    return result


def as_dict(value: Any) -> Any:
    if isinstance(value, datetime):
        return iso_ts(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (tuple, list)):
        return [as_dict(item) for item in value]
    if isinstance(value, dict):
        return {key: as_dict(item) for key, item in value.items()}
    if hasattr(value, "__dataclass_fields__"):
        return {field.name: as_dict(getattr(value, field.name)) for field in fields(value)}
    return value


class ToDictMixin:
    def to_dict(self) -> dict[str, Any]:
        return as_dict(self)


def _identity(value: str, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 不能为空")


def _venue(value: str) -> None:
    if value not in VENUES:
        raise ValueError(f"venue 必须为 {VENUES}")


def _price(value: Decimal | None, field: str) -> None:
    if value is not None and not Decimal("0") <= value <= Decimal("1"):
        raise ValueError(f"{field} 必须位于 [0, 1]")


@dataclass(frozen=True)
class OutcomeRecord:
    source_outcome_id: str
    label: str
    ordinal: int = 0
    outcome_type: str = "binary"

    def __post_init__(self) -> None:
        _identity(self.source_outcome_id, "source_outcome_id")
        if self.ordinal < 0:
            raise ValueError("ordinal 不得为负数")


@dataclass(frozen=True)
class MarketCatalogRecord:
    venue: str
    source_event_id: str
    source_market_id: str
    market_version_id: str
    event_title: str
    question: str
    outcomes: tuple[OutcomeRecord, ...]
    source_url: str
    received_at: datetime
    available_at: datetime
    dedupe_key: str
    payload_hash: str
    description: str = ""
    source_category: str | None = None
    canonical_category: str | None = None
    close_time: datetime | None = None
    rules_text: str | None = None
    resolution_source: str | None = None
    rules_hash: str = ""
    source_updated_at: datetime | None = None
    source_published_at: datetime | None = None
    source_protocol_version: str = ""
    schema_version: str = PM_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _venue(self.venue)
        for field_name in (
            "source_event_id",
            "source_market_id",
            "market_version_id",
            "question",
            "dedupe_key",
            "payload_hash",
        ):
            _identity(getattr(self, field_name), field_name)
        if not self.outcomes:
            raise ValueError("outcomes 不能为空")
        if len({item.source_outcome_id for item in self.outcomes}) != len(self.outcomes):
            raise ValueError("同一目录版本的 source_outcome_id 必须唯一")
        for field_name in (
            "received_at",
            "available_at",
            "close_time",
            "source_updated_at",
            "source_published_at",
        ):
            ensure_utc(getattr(self, field_name), field=field_name)
        if self.available_at < self.received_at:
            raise ValueError("available_at 不得早于 received_at")
        if self.schema_version != PM_SCHEMA_VERSION:
            raise ValueError(f"schema_version 必须为 {PM_SCHEMA_VERSION}")

    @property
    def event_uid(self) -> str:
        return f"{self.venue}:{self.source_event_id}"

    @property
    def market_uid(self) -> str:
        return f"{self.venue}:{self.source_market_id}"


@dataclass(frozen=True)
class MarketSnapshotRecord:
    venue: str
    source_market_id: str
    status: str
    is_tradeable: bool
    source_ts: datetime | None
    received_at: datetime
    available_at: datetime
    dedupe_key: str
    payload_hash: str
    volume_24h: Decimal | None = None
    volume_total: Decimal | None = None
    open_interest: Decimal | None = None
    liquidity: Decimal | None = None
    volume_unit: str | None = None
    notional_usd: Decimal | None = None
    quality_flags: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    source_protocol_version: str = ""
    schema_version: str = PM_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _venue(self.venue)
        _identity(self.source_market_id, "source_market_id")
        _identity(self.dedupe_key, "dedupe_key")
        _identity(self.payload_hash, "payload_hash")
        for field_name in ("source_ts", "received_at", "available_at"):
            ensure_utc(getattr(self, field_name), field=field_name)
        if self.available_at < self.received_at:
            raise ValueError("available_at 不得早于 received_at")
        for field_name in (
            "volume_24h",
            "volume_total",
            "open_interest",
            "liquidity",
            "notional_usd",
        ):
            value = decimal_value(getattr(self, field_name), field=field_name)
            if value is not None and value < 0:
                raise ValueError(f"{field_name} 不得为负数")

    @property
    def market_uid(self) -> str:
        return f"{self.venue}:{self.source_market_id}"


@dataclass(frozen=True)
class OutcomeQuoteRecord:
    venue: str
    source_market_id: str
    source_outcome_id: str
    bid: Decimal | None
    ask: Decimal | None
    last: Decimal | None
    source_ts: datetime | None
    received_at: datetime
    available_at: datetime
    dedupe_key: str
    payload_hash: str
    quality_flags: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    derivation_method: str | None = None
    source_protocol_version: str = ""
    schema_version: str = PM_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _venue(self.venue)
        _identity(self.source_market_id, "source_market_id")
        _identity(self.source_outcome_id, "source_outcome_id")
        _identity(self.dedupe_key, "dedupe_key")
        _identity(self.payload_hash, "payload_hash")
        for field_name in ("bid", "ask", "last"):
            value = decimal_value(getattr(self, field_name), field=field_name)
            _price(value, field_name)
        if self.bid is not None and self.ask is not None and self.bid > self.ask:
            raise ValueError("bid 不得大于 ask，且二者必须位于 [0, 1]")
        for field_name in ("source_ts", "received_at", "available_at"):
            ensure_utc(getattr(self, field_name), field=field_name)
        if self.available_at < self.received_at:
            raise ValueError("available_at 不得早于 received_at")

    @property
    def market_uid(self) -> str:
        return f"{self.venue}:{self.source_market_id}"

    @property
    def outcome_uid(self) -> str:
        return f"{self.market_uid}:{self.source_outcome_id}"


@dataclass(frozen=True)
class PredictionTradeRecord:
    venue: str
    source_market_id: str
    source_outcome_id: str
    source_trade_id: str | None
    price: Decimal
    size: Decimal
    side: str | None
    source_ts: datetime
    received_at: datetime
    available_at: datetime
    dedupe_key: str
    payload_hash: str
    sequence: str | None = None
    schema_version: str = PM_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _venue(self.venue)
        _identity(self.source_market_id, "source_market_id")
        _identity(self.source_outcome_id, "source_outcome_id")
        _price(decimal_value(self.price, field="price"), "price")
        if decimal_value(self.size, field="size") < 0:
            raise ValueError("size 不得为负数")

    @property
    def outcome_uid(self) -> str:
        return f"{self.venue}:{self.source_market_id}:{self.source_outcome_id}"


@dataclass(frozen=True)
class PredictionCandleRecord:
    venue: str
    source_market_id: str
    source_outcome_id: str
    interval: str
    bucket_start: datetime
    bucket_end: datetime
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal | None
    volume: Decimal | None
    is_complete: bool
    source_revision: str
    received_at: datetime
    available_at: datetime
    dedupe_key: str
    payload_hash: str
    schema_version: str = PM_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _venue(self.venue)
        _identity(self.source_market_id, "source_market_id")
        _identity(self.source_outcome_id, "source_outcome_id")
        _identity(self.interval, "interval")
        ensure_utc(self.bucket_start, field="bucket_start")
        ensure_utc(self.bucket_end, field="bucket_end")
        if self.bucket_end < self.bucket_start:
            raise ValueError("bucket_end 不得早于 bucket_start")
        for field_name in ("open", "high", "low", "close"):
            _price(decimal_value(getattr(self, field_name), field=field_name), field_name)

    @property
    def outcome_uid(self) -> str:
        return f"{self.venue}:{self.source_market_id}:{self.source_outcome_id}"


@dataclass(frozen=True)
class MarketLinkRecord:
    venue: str
    source_market_id: str
    target_type: str
    target_id: str
    relation: str
    confidence: Decimal
    method: str
    status: str
    valid_from: datetime
    received_at: datetime
    available_at: datetime
    dedupe_key: str
    payload_hash: str
    valid_to: datetime | None = None
    schema_version: str = PM_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _venue(self.venue)
        _identity(self.source_market_id, "source_market_id")
        if self.target_type not in {"topic", "symbol", "entity", "standard_event"}:
            raise ValueError("target_type 非法")
        _identity(self.target_id, "target_id")
        confidence = decimal_value(self.confidence, field="confidence")
        if not Decimal("0") <= confidence <= Decimal("1"):
            raise ValueError("confidence 必须位于 [0, 1]")
        for field_name in ("valid_from", "valid_to", "received_at", "available_at"):
            ensure_utc(getattr(self, field_name), field=field_name)

    @property
    def market_uid(self) -> str:
        return f"{self.venue}:{self.source_market_id}"


@dataclass(frozen=True)
class PropositionLinkRecord:
    """命题级配对（N0）与到期评测（N1）记录。

    ``link_id`` 由「市场 + 双侧命题 + 新闻发布时间」自然键确定性生成，
    重复运行命中同一 ID，配合 ``INSERT OR REPLACE`` 实现幂等写入。
    """

    venue: str
    source_market_id: str
    entity: str
    news_action: str
    news_value: Decimal
    market_action: str
    market_value: Decimal
    match_score: Decimal
    received_at: datetime
    available_at: datetime
    dedupe_key: str
    payload_hash: str
    news_period: str = ""
    market_period: str = ""
    kind: str = ""
    news_title: str = ""
    news_published_at: datetime | None = None
    event_time: datetime | None = None
    market_question: str = ""
    event_title: str = ""
    group_item_title: str = ""
    market_value_hi: Decimal | None = None
    close_time: datetime | None = None
    hours_to_expiry: float | None = None
    resolution_outcome: str | None = None
    outcome_label: int | None = None
    news_rule_label: int | None = None
    p_pre: Decimal | None = None
    pm_mom_24h: Decimal | None = None
    expiry_return: Decimal | None = None
    evaluation_bucket: str | None = None
    evidence_json: str = "{}"
    schema_version: str = PM_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _venue(self.venue)
        _identity(self.source_market_id, "source_market_id")
        _identity(self.entity, "entity")
        _identity(self.news_action, "news_action")
        _identity(self.market_action, "market_action")
        _identity(self.dedupe_key, "dedupe_key")
        _identity(self.payload_hash, "payload_hash")
        score = decimal_value(self.match_score, field="match_score")
        if not Decimal("0") <= score <= Decimal("1"):
            raise ValueError("match_score 必须位于 [0, 1]")
        _price(decimal_value(self.p_pre, field="p_pre"), "p_pre")
        if self.outcome_label not in (None, 0, 1):
            raise ValueError("outcome_label 必须为 0/1/None")
        if self.news_rule_label not in (None, 0, 1):
            raise ValueError("news_rule_label 必须为 0/1/None")
        for field_name in (
            "news_published_at",
            "event_time",
            "close_time",
            "received_at",
            "available_at",
        ):
            ensure_utc(getattr(self, field_name), field=field_name)
        if self.schema_version != PM_SCHEMA_VERSION:
            raise ValueError(f"schema_version 必须为 {PM_SCHEMA_VERSION}")

    @property
    def market_uid(self) -> str:
        return f"{self.venue}:{self.source_market_id}"

    @property
    def link_id(self) -> str:
        key = "|".join(
            (
                self.market_uid,
                self.entity,
                self.news_action,
                str(self.news_value),
                self.news_period,
                self.kind,
                iso_ts(self.news_published_at) or "",
                self.news_title,
            )
        )
        return "pml:" + hashlib.sha1(key.encode("utf-8")).hexdigest()


RESOLUTION_STATUSES = ("resolved", "void", "invalid")


@dataclass(frozen=True)
class MarketResolutionRecord:
    """市场结算结果写入记录；resolved_at 为源站结算时间，available_at 为 PIT 可用时间。"""

    venue: str
    source_market_id: str
    resolved_at: datetime
    received_at: datetime
    available_at: datetime
    dedupe_key: str
    payload_hash: str
    resolved_outcome_id: str | None = None
    resolved_outcome_label: str | None = None
    resolution_status: str = "resolved"
    resolution_source: str | None = None
    source_ts: datetime | None = None
    quality_flags: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    source_protocol_version: str = ""
    schema_version: str = PM_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _venue(self.venue)
        _identity(self.source_market_id, "source_market_id")
        _identity(self.dedupe_key, "dedupe_key")
        _identity(self.payload_hash, "payload_hash")
        if self.resolution_status not in RESOLUTION_STATUSES:
            raise ValueError(f"resolution_status 必须为 {RESOLUTION_STATUSES}")
        if self.resolution_status == "resolved":
            _identity(self.resolved_outcome_id, "resolved_outcome_id")
        for field_name in ("resolved_at", "received_at", "available_at", "source_ts"):
            ensure_utc(getattr(self, field_name), field=field_name)
        if self.available_at < self.received_at:
            raise ValueError("available_at 不得早于 received_at")
        if self.schema_version != PM_SCHEMA_VERSION:
            raise ValueError(f"schema_version 必须为 {PM_SCHEMA_VERSION}")

    @property
    def market_uid(self) -> str:
        return f"{self.venue}:{self.source_market_id}"

    @property
    def resolved_outcome_uid(self) -> str | None:
        if not self.resolved_outcome_id:
            return None
        return f"{self.market_uid}:{self.resolved_outcome_id}"


@dataclass(frozen=True)
class ResolutionQuery:
    as_of: datetime
    market_uids: tuple[str, ...] = ()
    venues: tuple[str, ...] = ()
    resolved_after: datetime | None = None
    resolved_before: datetime | None = None
    include_void: bool = False
    strict_history: bool = False

    def __post_init__(self) -> None:
        ensure_utc(self.as_of, field="as_of")
        ensure_utc(self.resolved_after, field="resolved_after")
        ensure_utc(self.resolved_before, field="resolved_before")
        for venue in self.venues:
            _venue(venue)


@dataclass(frozen=True)
class MarketResolution(ToDictMixin):
    market_uid: str
    venue: str
    resolved_outcome_id: str | None
    resolved_outcome_uid: str | None
    resolved_outcome_label: str | None
    resolution_status: str
    resolved_at: datetime
    source_ts: datetime | None
    received_at: datetime
    available_at: datetime
    ingested_at: datetime
    resolution_source: str | None
    quality_flags: tuple[str, ...]
    missing_fields: tuple[str, ...]
    dedupe_key: str
    payload_hash: str
    batch_id: str


@dataclass(frozen=True)
class WriteResult(ToDictMixin):
    batch_id: str
    read_count: int
    written_count: int
    rejected_count: int = 0
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class MarketViewQuery:
    as_of: datetime
    venues: tuple[str, ...] = ()
    category: str | None = None
    topic: str | None = None
    symbol: str | None = None
    entity: str | None = None
    standard_event: str | None = None
    query: str | None = None
    close_after: datetime | None = None
    close_before: datetime | None = None
    market_uids: tuple[str, ...] = ()
    strict_history: bool = False

    def __post_init__(self) -> None:
        ensure_utc(self.as_of, field="as_of")
        for venue in self.venues:
            _venue(venue)


@dataclass(frozen=True)
class QuoteQuery:
    outcome_uids: tuple[str, ...]
    as_of: datetime
    strict_history: bool = False


@dataclass(frozen=True)
class OutcomeHistoryQuery:
    outcome_uid: str
    start: datetime
    end: datetime
    as_of: datetime
    interval: str = "raw"
    strict_history: bool = False

    def __post_init__(self) -> None:
        _identity(self.outcome_uid, "outcome_uid")
        if self.end < self.start:
            raise ValueError("end 不得早于 start")


@dataclass(frozen=True)
class OutcomeQuote(ToDictMixin):
    outcome_uid: str
    market_uid: str
    venue: str
    bid: Decimal | None
    ask: Decimal | None
    last: Decimal | None
    mid: Decimal | None
    spread: Decimal | None
    price_basis: str
    source_ts: datetime | None
    received_at: datetime
    available_at: datetime
    ingested_at: datetime
    quality_flags: tuple[str, ...]
    missing_fields: tuple[str, ...]
    dedupe_key: str
    payload_hash: str
    batch_id: str
    derivation_method: str | None = None


@dataclass(frozen=True)
class MarketSnapshot(ToDictMixin):
    market_uid: str
    venue: str
    status: str
    is_tradeable: bool
    volume_24h: Decimal | None
    volume_total: Decimal | None
    open_interest: Decimal | None
    liquidity: Decimal | None
    volume_unit: str | None
    notional_usd: Decimal | None
    source_ts: datetime | None
    received_at: datetime
    available_at: datetime
    ingested_at: datetime
    quality_flags: tuple[str, ...]
    missing_fields: tuple[str, ...]


@dataclass(frozen=True)
class MarketLink(ToDictMixin):
    market_uid: str
    target_type: str
    target_id: str
    relation: str
    confidence: Decimal
    method: str
    status: str
    valid_from: datetime
    valid_to: datetime | None
    available_at: datetime


@dataclass(frozen=True)
class OutcomeView(ToDictMixin):
    outcome_uid: str
    source_outcome_id: str
    label: str
    ordinal: int
    outcome_type: str
    quote: OutcomeQuote | None


@dataclass(frozen=True)
class MarketView(ToDictMixin):
    market_uid: str
    event_uid: str
    venue: str
    source_market_id: str
    market_version_id: str
    event_title: str
    question: str
    description: str
    source_category: str | None
    canonical_category: str | None
    close_time: datetime | None
    rules_text: str | None
    resolution_source: str | None
    rules_hash: str
    source_url: str
    source_updated_at: datetime | None
    catalog_available_at: datetime
    source_protocol_version: str
    schema_version: str
    outcomes: tuple[OutcomeView, ...]
    snapshot: MarketSnapshot | None
    links: tuple[MarketLink, ...]


@dataclass(frozen=True)
class MarketViewBatch(ToDictMixin):
    items: tuple[MarketView, ...]
    as_of: datetime


@dataclass(frozen=True)
class OutcomeHistoryPoint(ToDictMixin):
    outcome_uid: str
    source_ts: datetime
    available_at: datetime
    received_at: datetime
    mid: Decimal | None = None
    bid: Decimal | None = None
    ask: Decimal | None = None
    close: Decimal | None = None
    open: Decimal | None = None
    high: Decimal | None = None
    low: Decimal | None = None
    volume: Decimal | None = None
    interval: str = "raw"
    is_complete: bool = True
    quality_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class HotlistQuery:
    venues: tuple[str, ...] = ()
    category: str | None = None
    topic: str | None = None
    symbol: str | None = None
    query: str | None = None
    close_after: datetime | None = None
    close_before: datetime | None = None
    sort: str = "heat"
    order: str | None = None
    limit: int = 20
    group_by_market: bool = True
    as_of: datetime | None = None
    score_version: str = PM_HEAT_VERSION

    def __post_init__(self) -> None:
        if self.score_version != PM_HEAT_VERSION:
            raise ValueError(f"不支持的 score_version: {self.score_version}")
        if not 1 <= self.limit <= 100:
            raise ValueError("limit 必须位于 [1, 100]")
        if self.sort not in {"heat", "abs_probability_change", "volume_24h", "close_time"}:
            raise ValueError("sort 非法")
        if self.order is not None and self.order not in {"asc", "desc"}:
            raise ValueError("order 必须为 asc 或 desc")
        for venue in self.venues:
            _venue(venue)


@dataclass(frozen=True)
class HotlistItem(ToDictMixin):
    rank: int
    market_uid: str
    outcome_uid: str
    venue: str
    event_title: str
    market_question: str
    outcome_label: str
    canonical_category: str | None
    topics: tuple[str, ...]
    symbols: tuple[str, ...]
    implied_probability: Decimal
    price_basis: str
    bid: Decimal
    ask: Decimal
    spread: Decimal
    last: Decimal | None
    probability_change_24h: Decimal
    baseline_at: datetime
    volume_24h: Decimal
    volume_unit: str | None
    notional_usd: Decimal | None
    open_interest: Decimal | None
    liquidity: Decimal | None
    close_time: datetime
    quote_ts: datetime
    received_at: datetime
    quote_age_s: int
    snapshot_age_s: int
    heat_score: Decimal
    score_version: str
    components: dict[str, Decimal]
    quality_flags: tuple[str, ...]
    missing_fields: tuple[str, ...]
    degraded: bool
    source_url: str


@dataclass(frozen=True)
class HotlistResult(ToDictMixin):
    items: tuple[HotlistItem, ...]
    as_of: datetime
    score_version: str
    excluded_summary: dict[str, dict[str, int]]
    sample_sizes: dict[str, int]
    ranking_sample: str
    query_id: str
    source_status: tuple[dict[str, str], ...] = ()
    stale: bool = False
    last_success_at: datetime | None = None
    schema_version: str = PM_SCHEMA_VERSION


@dataclass(frozen=True)
class MarketSearchQuery:
    q: str | None = None
    venues: tuple[str, ...] = ()
    category: str | None = None
    topic: str | None = None
    symbol: str | None = None
    entity: str | None = None
    standard_event: str | None = None
    active_only: bool = True
    limit: int = 20
    as_of: datetime | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= 100:
            raise ValueError("limit 必须位于 [1, 100]")


@dataclass(frozen=True)
class MarketSearchItem(ToDictMixin):
    market_uid: str
    outcome_uid: str | None
    venue: str
    event_title: str
    market_question: str
    outcome_label: str | None
    implied_probability: Decimal | None
    bid: Decimal | None
    ask: Decimal | None
    last: Decimal | None
    quote_ts: datetime | None
    close_time: datetime | None
    quality_flags: tuple[str, ...]
    match_reasons: tuple[str, ...]
    source_url: str


@dataclass(frozen=True)
class MarketSearchResult(ToDictMixin):
    items: tuple[MarketSearchItem, ...]
    as_of: datetime
    query_id: str
    schema_version: str = PM_SCHEMA_VERSION


@dataclass(frozen=True)
class OutcomeHistoryResult(ToDictMixin):
    outcome_uid: str
    interval: str
    start: datetime
    end: datetime
    as_of: datetime
    points: tuple[OutcomeHistoryPoint, ...]
    quality_flags: tuple[str, ...]
    gaps: tuple[dict[str, datetime], ...] = ()
    schema_version: str = PM_SCHEMA_VERSION


# 详情在 P0 复用完整 MarketView；独立名称保留公共查询语义。
MarketDetail = MarketView


@dataclass(frozen=True)
class IngestionRunRecord:
    batch_id: str
    venue: str
    job: str
    status: str
    started_at: datetime
    ended_at: datetime | None = None
    cursor: str | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    read_count: int = 0
    written_count: int = 0
    rejected_count: int = 0
    error_code: str | None = None
