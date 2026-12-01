"""Kalshi Trade API v2 公共 REST 适配器与受控 watchlist 采集器。"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from data_center.collectors.prediction._shared import (
    BasePredictionMarketCollector,
    NormalizedMarket,
    content_hash,
    ensure_source_not_future,
    epoch_time,
    interval_for_minutes,
    missing,
    number,
    optional_text,
    record_dedupe_key,
    required_text,
    source_time,
)
from data_center.core.errors import RateLimitError
from dreambuddy_dal.models.prediction_market import (
    MarketCatalogRecord,
    MarketResolutionRecord,
    MarketSnapshotRecord,
    OutcomeQuoteRecord,
    OutcomeRecord,
    PredictionCandleRecord,
)


class KalshiAdapter:
    protocol_version = "trade-api-v2"

    @staticmethod
    def _price(market: dict, name: str) -> Decimal | None:
        dollar_value = market.get(f"{name}_dollars")
        if dollar_value is not None:
            return number(dollar_value, f"{name}_dollars")
        value = market.get(name)
        if value is None:
            return None
        unit = market.get("response_price_units") or "cents"
        parsed = number(value, name)
        if unit == "cents":
            return parsed / Decimal("100")
        if unit in {"usd", "dollars"}:
            return parsed
        raise ValueError(f"无法识别的 Kalshi 价格单位: {unit}")

    def normalize_market(
        self,
        market: dict,
        *,
        received_at: datetime,
        available_at: datetime | None = None,
        allowed_clock_skew_s: int = 60,
    ) -> NormalizedMarket:
        available_at = available_at or received_at
        market_id = required_text(market.get("ticker"), "Kalshi ticker")
        event_id = required_text(market.get("event_ticker"), "Kalshi event_ticker")
        updated_at = source_time(market.get("updated_time"), "updated_time")
        ensure_source_not_future(updated_at, received_at, allowed_clock_skew_s)
        close_time = source_time(
            market.get("close_time") or market.get("expiration_time"), "close_time"
        )
        rules_text = "\n".join(
            part
            for part in (
                optional_text(market.get("rules_primary")),
                optional_text(market.get("rules_secondary")),
            )
            if part
        )
        resolution_source = optional_text(market.get("resolution_source"))
        rules_hash = content_hash(
            {
                "rules_text": rules_text,
                "resolution_source": resolution_source,
                "close_time": close_time,
            }
        )
        outcomes = (
            OutcomeRecord("yes", optional_text(market.get("yes_sub_title")) or "Yes", ordinal=0),
            OutcomeRecord("no", optional_text(market.get("no_sub_title")) or "No", ordinal=1),
        )
        source_category = optional_text(market.get("category"))
        catalog_payload = {
            "event_id": event_id,
            "market_id": market_id,
            "title": market.get("title"),
            "rules_text": rules_text,
            "resolution_source": resolution_source,
            "source_category": source_category,
            "close_time": close_time,
            "outcomes": [(item.source_outcome_id, item.label) for item in outcomes],
            "updated_at": updated_at,
        }
        catalog_hash = content_hash(catalog_payload)
        catalog = MarketCatalogRecord(
            venue="kalshi",
            source_event_id=event_id,
            source_market_id=market_id,
            market_version_id=f"{market_id}:{catalog_hash}",
            event_title=required_text(market.get("title"), "title"),
            question=required_text(market.get("title"), "title"),
            outcomes=outcomes,
            source_url=f"https://kalshi.com/markets/{event_id}/{market_id}",
            received_at=received_at,
            available_at=available_at,
            dedupe_key=record_dedupe_key(
                "kalshi", "catalog", market_id, source_ts=updated_at, sequence=rules_hash
            ),
            payload_hash=catalog_hash,
            source_category=source_category,
            canonical_category=(
                source_category.lower().replace(" ", "_") if source_category else None
            ),
            close_time=close_time,
            rules_text=rules_text or None,
            resolution_source=resolution_source,
            rules_hash=rules_hash,
            source_updated_at=updated_at,
            source_published_at=source_time(market.get("created_time"), "created_time"),
            source_protocol_version=self.protocol_version,
        )

        volume_24h = number(market.get("volume_24h"), "volume_24h")
        volume_total = number(market.get("volume"), "volume")
        open_interest = number(market.get("open_interest"), "open_interest")
        liquidity = number(market.get("liquidity_dollars"), "liquidity_dollars")
        snapshot_values = {
            "volume_24h": volume_24h,
            "volume_total": volume_total,
            "open_interest": open_interest,
            "liquidity": liquidity,
        }
        status = required_text(market.get("status"), "status")
        snapshot = MarketSnapshotRecord(
            venue="kalshi",
            source_market_id=market_id,
            status=status,
            is_tradeable=status in {"active", "open"},
            volume_24h=volume_24h,
            volume_total=volume_total,
            open_interest=open_interest,
            liquidity=liquidity,
            volume_unit="contract",
            notional_usd=None,
            source_ts=updated_at,
            received_at=received_at,
            available_at=available_at,
            dedupe_key=record_dedupe_key(
                "kalshi", "market_snapshot", market_id, source_ts=updated_at
            ),
            payload_hash=content_hash(snapshot_values | {"status": status}),
            missing_fields=missing(list(snapshot_values), snapshot_values),
            source_protocol_version=self.protocol_version,
        )

        yes_bid = self._price(market, "yes_bid")
        yes_ask = self._price(market, "yes_ask")
        no_bid = self._price(market, "no_bid")
        no_ask = self._price(market, "no_ask")
        yes_last = self._price(market, "last_price")
        quote_values = (
            ("yes", yes_bid, yes_ask, yes_last, None),
            (
                "no",
                no_bid,
                no_ask,
                Decimal("1") - yes_last if yes_last is not None else None,
                "binary_complement_same_market" if yes_last is not None else None,
            ),
        )
        quotes = []
        for outcome_id, bid, ask, last, derivation_method in quote_values:
            values = {"bid": bid, "ask": ask, "last": last}
            quotes.append(
                OutcomeQuoteRecord(
                    venue="kalshi",
                    source_market_id=market_id,
                    source_outcome_id=outcome_id,
                    bid=bid,
                    ask=ask,
                    last=last,
                    source_ts=updated_at,
                    received_at=received_at,
                    available_at=available_at,
                    dedupe_key=record_dedupe_key(
                        "kalshi",
                        "quote",
                        market_id,
                        outcome_id=outcome_id,
                        source_ts=updated_at,
                    ),
                    payload_hash=content_hash(values),
                    missing_fields=missing(list(values), values),
                    derivation_method=derivation_method,
                    source_protocol_version=self.protocol_version,
                )
            )
        return NormalizedMarket(
            catalog,
            snapshot,
            tuple(quotes),
            resolution=self._resolution_from_market(
                market,
                market_id=market_id,
                status=status,
                close_time=close_time,
                updated_at=updated_at,
                received_at=received_at,
                available_at=available_at,
                resolution_source=resolution_source,
            ),
        )

    def _resolution_from_market(
        self,
        market: dict,
        *,
        market_id: str,
        status: str,
        close_time: datetime | None,
        updated_at: datetime | None,
        received_at: datetime,
        available_at: datetime,
        resolution_source: str | None,
    ) -> MarketResolutionRecord | None:
        """Kalshi 仅在 settled 且 result ∈ {yes,no} 时产出结算结果。"""
        result = optional_text(market.get("result"))
        if status not in {"settled", "finalized", "determined"} or result not in {"yes", "no"}:
            return None
        settled_at = source_time(
            market.get("settled_at") or market.get("settlement_time"), "settled_at"
        )
        resolved_at = settled_at or close_time or updated_at or available_at
        return MarketResolutionRecord(
            venue="kalshi",
            source_market_id=market_id,
            resolved_outcome_id=result,
            resolved_outcome_label="Yes" if result == "yes" else "No",
            resolution_status="resolved",
            resolved_at=resolved_at,
            source_ts=updated_at,
            received_at=received_at,
            available_at=available_at,
            resolution_source=resolution_source,
            dedupe_key=record_dedupe_key("kalshi", "resolution", market_id, source_ts=resolved_at),
            payload_hash=content_hash({"result": result, "resolved_at": resolved_at}),
            source_protocol_version=self.protocol_version,
        )

    def normalize_history(
        self,
        payload: dict,
        *,
        market_id: str,
        received_at: datetime,
        window_end: datetime,
        period_minutes: int,
        source_layer: str,
    ) -> list[PredictionCandleRecord]:
        if not isinstance(payload, dict) or not isinstance(payload.get("candlesticks"), list):
            raise ValueError("Kalshi candlesticks 响应结构非法")
        minutes, interval = interval_for_minutes(period_minutes)
        if minutes not in {1, 60, 1440}:
            raise ValueError("Kalshi period_interval 仅支持 1/60/1440")
        candles = []
        for item in payload["candlesticks"]:
            if not isinstance(item, dict) or not isinstance(item.get("price"), dict):
                raise ValueError("Kalshi candlestick price 必须为对象")
            bucket_end = epoch_time(item.get("end_period_ts"), "Kalshi end_period_ts")
            bucket_start = bucket_end - timedelta(minutes=minutes)
            ensure_source_not_future(bucket_start, received_at, allowed_clock_skew_s=0)
            price = item["price"]
            close = self._price(price, "close")
            if close is None:
                raise ValueError("Kalshi candlestick close 不能为空")
            volume = number(
                item.get("volume_fp") if item.get("volume_fp") is not None else item.get("volume"),
                "Kalshi candlestick volume",
            )
            candles.append(
                PredictionCandleRecord(
                    venue="kalshi",
                    source_market_id=market_id,
                    source_outcome_id="yes",
                    interval=interval,
                    bucket_start=bucket_start,
                    bucket_end=bucket_end,
                    open=self._price(price, "open"),
                    high=self._price(price, "high"),
                    low=self._price(price, "low"),
                    close=close,
                    volume=volume,
                    is_complete=bucket_end <= min(window_end, received_at),
                    source_revision=f"trade-api-v2:{source_layer}",
                    received_at=received_at,
                    available_at=received_at,
                    dedupe_key=record_dedupe_key(
                        "kalshi",
                        "candle",
                        market_id,
                        outcome_id="yes",
                        source_ts=bucket_start,
                        sequence=interval,
                    ),
                    payload_hash=content_hash(item),
                )
            )
        return candles


class KalshiCollector(BasePredictionMarketCollector):
    source = "kalshi"
    endpoint = "https://api.elections.kalshi.com/trade-api/v2/markets"
    api_base = "https://api.elections.kalshi.com/trade-api/v2"
    protocol_version = KalshiAdapter.protocol_version

    def __init__(self, config: dict | None = None, **kwargs):
        super().__init__(config, **kwargs)
        self.adapter = KalshiAdapter()

    def _request(self, market_ids: list[str], params: dict):
        response = self._http_get(
            self.endpoint,
            params={"tickers": ",".join(market_ids), "limit": len(market_ids)},
            timeout=int(self.config.get("request_timeout_s", 20)),
        )
        if response.status_code == 429:
            raise RateLimitError("Kalshi 429 限流")
        response.raise_for_status()
        return response.json()

    def _markets(self, payload: Any) -> list[dict]:
        if isinstance(payload, dict) and isinstance(payload.get("markets"), list):
            return [item for item in payload["markets"] if isinstance(item, dict)]
        raise ValueError("Kalshi markets 响应结构非法")

    def _history(self, market_ids, start, end, params, received_at):
        markets = self._markets(self._request(market_ids, params))
        period = int(params.get("period_interval") or self.config.get("history_period_minutes", 60))
        if period not in {1, 60, 1440}:
            raise ValueError("Kalshi period_interval 仅支持 1/60/1440")
        budget = int(params.get("request_budget") or self.config.get("request_budget", 10))
        timeout = int(self.config.get("request_timeout_s", 20))
        used = 0

        def get_json(url, query):
            nonlocal used
            if used >= budget:
                raise ValueError("incomplete_history_window: request budget exhausted")
            response = self._http_get(url, params=query, timeout=timeout)
            used += 1
            if response.status_code == 429:
                raise RateLimitError("Kalshi history 429 限流")
            response.raise_for_status()
            return response.json()

        cutoff_payload = get_json(f"{self.api_base}/historical/cutoff", {})
        cutoff = source_time(cutoff_payload.get("market_settled_ts"), "market_settled_ts")
        if cutoff is None:
            raise ValueError("market_settled_ts 不能为空")
        candles = []
        for market in markets:
            market_id = required_text(market.get("ticker"), "Kalshi ticker")
            settled_at = source_time(
                market.get("settled_at") or market.get("settlement_time"),
                "Kalshi settled_at",
            )
            status = optional_text(market.get("status")) or ""
            historical = settled_at is not None and settled_at < cutoff
            if settled_at is None and status not in {"active", "open"}:
                close_time = source_time(
                    market.get("close_time") or market.get("expiration_time"),
                    "Kalshi close_time",
                )
                historical = close_time is not None and close_time < cutoff
            query = {
                "start_ts": int(start.timestamp()),
                "end_ts": int(end.timestamp()),
                "period_interval": period,
            }
            if historical:
                url = f"{self.api_base}/historical/markets/{market_id}/candlesticks"
                layer = "historical"
            else:
                configured_series = self.config.get("series_by_market", {}).get(market_id)
                series = required_text(
                    market.get("series_ticker") or configured_series,
                    "Kalshi series_ticker",
                )
                url = f"{self.api_base}/series/{series}/markets/{market_id}/candlesticks"
                layer = "live"
            candles.extend(
                self.adapter.normalize_history(
                    get_json(url, query),
                    market_id=market_id,
                    received_at=received_at,
                    window_end=end,
                    period_minutes=period,
                    source_layer=layer,
                )
            )
        unique = {
            (item.outcome_uid, item.interval, item.bucket_start, item.payload_hash): item
            for item in candles
        }
        return list(unique.values())
