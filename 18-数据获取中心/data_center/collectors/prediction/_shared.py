# ruff: noqa: E402  (sys.path 必须先于 data_center/dreambuddy_dal 导入)
"""预测市场采集共享契约：外部适配、统一 DTO 与 19 DAL 批次写入。"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

import requests

_DAL_ROOT = Path(__file__).resolve().parents[4] / "19-数据访问层"
if _DAL_ROOT.is_dir() and str(_DAL_ROOT) not in sys.path:
    sys.path.insert(0, str(_DAL_ROOT))

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record
from dreambuddy_dal import get_prediction_market_repo
from dreambuddy_dal.models.prediction_market import (
    IngestionRunRecord,
    MarketCatalogRecord,
    MarketResolutionRecord,
    MarketSnapshotRecord,
    OutcomeQuoteRecord,
    PredictionCandleRecord,
    WriteResult,
    decimal_value,
    iso_ts,
    parse_ts,
)


@dataclass(frozen=True)
class NormalizedMarket:
    catalog: MarketCatalogRecord
    snapshot: MarketSnapshotRecord
    quotes: tuple[OutcomeQuoteRecord, ...]
    resolution: MarketResolutionRecord | None = None


def runtime_watchlist_path() -> Path:
    """运行时 watchlist（由发现脚本写入，不纳入版本控制）；可用 env 覆盖。"""
    override = os.environ.get("PREDICTION_WATCHLIST_PATH")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3] / "runtime" / "prediction_watchlist.json"


def load_runtime_watchlist(venue: str) -> list[str]:
    path = runtime_watchlist_path()
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = payload.get(venue) if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    return [str(item).strip() for item in items if str(item).strip()]


def required_text(value: Any, field: str) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        raise ValueError(f"{field} 不能为空")
    return text


def optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def source_time(value: Any, field: str) -> datetime | None:
    if value in (None, ""):
        return None
    parsed = parse_ts(value)
    if parsed is None:
        raise ValueError(f"{field} 非法")
    return parsed


def epoch_time(value: Any, field: str) -> datetime:
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise ValueError(f"{field} 非法") from exc


def interval_for_minutes(value: Any) -> tuple[int, str]:
    minutes = int(value)
    if minutes <= 0:
        raise ValueError("历史粒度必须为正整数分钟")
    return minutes, {1: "1m", 60: "1h", 1440: "1d"}.get(minutes, f"{minutes}m")


def number(value: Any, field: str) -> Decimal | None:
    return decimal_value(value, field=field)


def json_list(value: Any, field: str) -> list[Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{field} 必须是 JSON 数组") from exc
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{field} 必须是数组")
    return list(value)


def content_hash(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def record_dedupe_key(
    venue: str,
    record_type: str,
    market_id: str,
    *,
    outcome_id: str = "",
    source_ts: datetime | None,
    sequence: str | None = None,
) -> str:
    return "|".join(
        (
            venue,
            record_type,
            market_id,
            outcome_id,
            iso_ts(source_ts) or "received-only",
            sequence or "",
        )
    )


def ensure_source_not_future(
    source_ts: datetime | None,
    received_at: datetime,
    allowed_clock_skew_s: int = 60,
) -> None:
    if source_ts is not None and source_ts > received_at + timedelta(seconds=allowed_clock_skew_s):
        raise ValueError("source_clock_skew")


def missing(names: list[str], values: dict[str, Any]) -> tuple[str, ...]:
    return tuple(name for name in names if values.get(name) is None)


def write_prediction_batch(
    repository,
    markets: list[NormalizedMarket],
    *,
    batch_id: str,
    venue: str,
    started_at: datetime,
    ended_at: datetime,
    read_count: int,
    rejected_count: int = 0,
    error_code: str | None = None,
    cursor: str | None = None,
) -> WriteResult:
    """仅经 19 公共 Repository 写入；同一批次的目录、快照和报价共享 batch_id。"""
    results = [
        repository.write_catalog([item.catalog for item in markets], batch_id=batch_id),
        repository.append_market_snapshots([item.snapshot for item in markets], batch_id=batch_id),
        repository.append_outcome_quotes(
            [quote for item in markets for quote in item.quotes], batch_id=batch_id
        ),
    ]
    resolutions = [item.resolution for item in markets if item.resolution is not None]
    if resolutions:
        results.append(repository.write_resolutions(resolutions, batch_id=batch_id))
    status = "complete"
    if rejected_count:
        status = "partial" if markets else "rejected"
    repository.upsert_ingestion_run(
        IngestionRunRecord(
            batch_id=batch_id,
            venue=venue,
            job="markets",
            status=status,
            started_at=started_at,
            ended_at=ended_at,
            cursor=cursor,
            read_count=read_count,
            written_count=sum(result.written_count for result in results),
            rejected_count=rejected_count,
            error_code=error_code,
        )
    )
    return WriteResult(
        batch_id=batch_id,
        read_count=read_count,
        written_count=sum(result.written_count for result in results),
        rejected_count=rejected_count,
        errors=(error_code,) if error_code else (),
    )


class BasePredictionMarketCollector(BaseCollector):
    """受控公共 REST 基类；无明确 market watchlist 时禁止触网。"""

    category = "prediction"
    endpoint = ""
    protocol_version = ""

    def __init__(
        self,
        config: dict | None = None,
        *,
        repository=None,
        http_get: Callable | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        super().__init__(config)
        self._repository = repository
        self._http_get = http_get or requests.get
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _get_repository(self):
        if self._repository is None:
            self._repository = get_prediction_market_repo()
        return self._repository

    def _watchlist(self, params: dict) -> list[str]:
        configured = params.get("market_ids")
        if configured is None:
            configured = self.config.get("market_ids")
        if configured is None:
            configured = self.config.get("watchlist", {}).get("market_ids", [])
        if not isinstance(configured, (list, tuple)):
            raise ValueError("market_ids 必须是数组")
        merged = list(configured) + load_runtime_watchlist(self.source)
        limit = int(params.get("limit") or self.config.get("max_active_markets", 50))
        return list(dict.fromkeys(required_text(item, "market_id") for item in merged))[:limit]

    def _request(self, market_ids: list[str], params: dict):
        raise NotImplementedError

    def _markets(self, payload: Any) -> list[dict]:
        raise NotImplementedError

    def fetch(self, params: dict) -> list[DataRecord]:
        if optional_text(params.get("job")) == "history":
            return self.fetch_history(params)
        market_ids = self._watchlist(params)
        if not market_ids:
            return []
        started_at = self._clock()
        batch_id = optional_text(params.get("batch_id")) or f"{self.source}:{uuid.uuid4().hex}"
        payload = self._request(market_ids, params)
        source_markets = self._markets(payload)
        normalized: list[NormalizedMarket] = []
        raw_by_uid: dict[str, dict] = {}
        errors: list[str] = []
        for market in source_markets:
            try:
                item = self.adapter.normalize_market(
                    market,
                    received_at=started_at,
                    allowed_clock_skew_s=int(self.config.get("allowed_clock_skew_s", 60)),
                )
                normalized.append(item)
                raw_by_uid[item.catalog.market_uid] = market
            except (TypeError, ValueError, KeyError) as exc:
                errors.append(str(exc))
        if source_markets:
            write_prediction_batch(
                self._get_repository(),
                normalized,
                batch_id=batch_id,
                venue=self.source,
                started_at=started_at,
                ended_at=self._clock(),
                read_count=len(source_markets),
                rejected_count=len(errors),
                error_code="validation_failed" if errors else None,
                cursor=optional_text(payload.get("cursor")) if isinstance(payload, dict) else None,
            )
        return [
            record
            for item in normalized
            for record in self._data_records(
                item, raw_by_uid[item.catalog.market_uid], batch_id=batch_id
            )
        ]

    def _history(
        self,
        market_ids: list[str],
        start: datetime,
        end: datetime,
        params: dict,
        received_at: datetime,
    ) -> list[PredictionCandleRecord]:
        raise NotImplementedError

    def fetch_history(self, params: dict) -> list[DataRecord]:
        market_ids = self._watchlist(params)
        if not market_ids:
            return []
        received_at = self._clock()
        end = source_time(params.get("end"), "end") or received_at
        start = source_time(params.get("start"), "start") or end - timedelta(
            hours=int(self.config.get("history_window_hours", 24))
        )
        if start >= end:
            raise ValueError("history start 必须早于 end")
        ensure_source_not_future(end, received_at, allowed_clock_skew_s=0)
        batch_id = (
            optional_text(params.get("batch_id")) or f"{self.source}:history:{uuid.uuid4().hex}"
        )
        candles = self._history(market_ids, start, end, params, received_at)
        repository = self._get_repository()
        result = repository.append_candles(candles, batch_id=batch_id)
        repository.upsert_ingestion_run(
            IngestionRunRecord(
                batch_id=batch_id,
                venue=self.source,
                job="history",
                window_start=start,
                window_end=end,
                status="complete",
                started_at=received_at,
                ended_at=self._clock(),
                read_count=len(candles),
                written_count=result.written_count,
            )
        )
        records = []
        for candle in candles:
            record = DataRecord(
                source=self.source,
                category=self.category,
                sub_category="candle",
                timestamp=iso_ts(candle.received_at),
                metrics={
                    "venue": self.source,
                    "record_type": "candle",
                    "market_id": candle.source_market_id,
                    "outcome_id": candle.source_outcome_id,
                    "source_ts": iso_ts(candle.bucket_start),
                    "sequence": candle.interval,
                    "batch_id": batch_id,
                },
                events=[],
                timeseries=[],
                raw={
                    "candle": {
                        "interval": candle.interval,
                        "bucket_start": iso_ts(candle.bucket_start),
                        "bucket_end": iso_ts(candle.bucket_end),
                        "source_revision": candle.source_revision,
                    }
                },
            )
            validate_record(record)
            records.append(record)
        return records

    def _data_records(
        self, item: NormalizedMarket, raw: dict, *, batch_id: str
    ) -> list[DataRecord]:
        records: list[DataRecord] = []
        entries = [("catalog", item.catalog, ""), ("market_snapshot", item.snapshot, "")]
        entries.extend(("quote", quote, quote.source_outcome_id) for quote in item.quotes)
        if item.resolution is not None:
            entries.append(
                ("resolution", item.resolution, item.resolution.resolved_outcome_id or "")
            )
        for record_type, dto, outcome_id in entries:
            source_ts = dto.source_updated_at if record_type == "catalog" else dto.source_ts
            record = DataRecord(
                source=self.source,
                category=self.category,
                sub_category=record_type,
                timestamp=iso_ts(item.catalog.received_at),
                metrics={
                    "venue": self.source,
                    "record_type": record_type,
                    "market_id": item.catalog.source_market_id,
                    "outcome_id": outcome_id,
                    "source_ts": iso_ts(source_ts) or "",
                    "batch_id": batch_id,
                },
                events=[],
                timeseries=[],
                raw={"market": raw},
            )
            validate_record(record)
            records.append(record)
        return records
