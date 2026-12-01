"""Polymarket Gamma 公共 REST 适配器与受控 watchlist 采集器。"""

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
    json_list,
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


class PolymarketAdapter:
    protocol_version = "gamma-v1"

    def normalize_market(
        self,
        market: dict,
        *,
        received_at: datetime,
        available_at: datetime | None = None,
        allowed_clock_skew_s: int = 60,
    ) -> NormalizedMarket:
        available_at = available_at or received_at
        market_id = required_text(market.get("id"), "polymarket market id")
        event = (market.get("events") or [{}])[0]
        event_id = required_text(event.get("id") or market.get("eventId"), "polymarket event id")
        labels = [
            required_text(item, "outcome label")
            for item in json_list(market.get("outcomes"), "outcomes")
        ]
        token_ids = [
            optional_text(item)
            for item in json_list(market.get("clobTokenIds") or [], "clobTokenIds")
        ]
        if token_ids and len(token_ids) != len(labels):
            raise ValueError("clobTokenIds 与 outcomes 数量不一致")
        if not token_ids:
            if len(labels) == 2 and {item.lower() for item in labels} == {"yes", "no"}:
                token_ids = [item.lower() for item in labels]
            else:
                raise ValueError("unstable_outcome_identity")
        if len(set(token_ids)) != len(token_ids) or not all(token_ids):
            raise ValueError("unstable_outcome_identity")
        prices_raw = json_list(market.get("outcomePrices") or [], "outcomePrices")
        if prices_raw and len(prices_raw) != len(labels):
            raise ValueError("outcomePrices 与 outcomes 数量不一致")
        outcome_prices = [number(value, "outcomePrice") for value in prices_raw]
        updated_at = source_time(market.get("updatedAt") or market.get("updated_at"), "updatedAt")
        ensure_source_not_future(updated_at, received_at, allowed_clock_skew_s)
        close_time = source_time(market.get("endDate"), "endDate")
        description = market.get("description") or event.get("description") or ""
        resolution_source = optional_text(
            market.get("resolutionSource") or event.get("resolutionSource")
        )
        rules_hash = content_hash(
            {
                "description": description,
                "resolution_source": resolution_source,
                "close_time": close_time,
            }
        )
        source_category = optional_text(market.get("category") or event.get("category"))
        canonical_category = source_category.lower().replace(" ", "_") if source_category else None
        event_slug = optional_text(event.get("slug") or market.get("slug")) or event_id
        catalog_payload = {
            "event_id": event_id,
            "market_id": market_id,
            "event_title": event.get("title") or market.get("question"),
            "question": market.get("question"),
            "description": description,
            "source_category": source_category,
            "close_time": close_time,
            "resolution_source": resolution_source,
            "outcomes": list(zip(token_ids, labels, strict=False)),
            "updated_at": updated_at,
        }
        catalog_hash = content_hash(catalog_payload)
        catalog = MarketCatalogRecord(
            venue="polymarket",
            source_event_id=event_id,
            source_market_id=market_id,
            market_version_id=f"{market_id}:{catalog_hash}",
            event_title=required_text(event.get("title") or market.get("question"), "event_title"),
            question=required_text(market.get("question"), "question"),
            outcomes=tuple(
                OutcomeRecord(token_id, label, ordinal=index)
                for index, (token_id, label) in enumerate(zip(token_ids, labels, strict=False))
            ),
            source_url=f"https://polymarket.com/event/{event_slug}",
            received_at=received_at,
            available_at=available_at,
            dedupe_key=record_dedupe_key(
                "polymarket", "catalog", market_id, source_ts=updated_at, sequence=rules_hash
            ),
            payload_hash=catalog_hash,
            description=description,
            source_category=source_category,
            canonical_category=canonical_category,
            close_time=close_time,
            rules_text=description or None,
            resolution_source=resolution_source,
            rules_hash=rules_hash,
            source_updated_at=updated_at,
            source_published_at=source_time(
                event.get("creationDate") or market.get("createdAt"), "creationDate"
            ),
            source_protocol_version=self.protocol_version,
        )

        volume_24h = number(market.get("volume24hr"), "volume24hr")
        volume_total = number(market.get("volumeNum"), "volumeNum")
        open_interest = number(
            (
                market.get("openInterest")
                if market.get("openInterest") is not None
                else event.get("openInterest")
            ),
            "openInterest",
        )
        liquidity = number(market.get("liquidityNum"), "liquidityNum")
        snapshot_values = {
            "volume_24h": volume_24h,
            "volume_total": volume_total,
            "open_interest": open_interest,
            "liquidity": liquidity,
        }
        closed = bool(market.get("closed"))
        active = bool(market.get("active"))
        status = "closed" if closed else "active" if active else "inactive"
        is_tradeable = active and not closed and bool(market.get("acceptingOrders"))
        snapshot = MarketSnapshotRecord(
            venue="polymarket",
            source_market_id=market_id,
            status=status,
            is_tradeable=is_tradeable,
            volume_24h=volume_24h,
            volume_total=volume_total,
            open_interest=open_interest,
            liquidity=liquidity,
            volume_unit="USD",
            notional_usd=volume_24h,
            source_ts=updated_at,
            received_at=received_at,
            available_at=available_at,
            dedupe_key=record_dedupe_key(
                "polymarket", "market_snapshot", market_id, source_ts=updated_at
            ),
            payload_hash=content_hash(
                snapshot_values | {"status": status, "is_tradeable": is_tradeable}
            ),
            quality_flags=(),
            missing_fields=missing(list(snapshot_values), snapshot_values),
            source_protocol_version=self.protocol_version,
        )

        best_bid = number(market.get("bestBid"), "bestBid")
        best_ask = number(market.get("bestAsk"), "bestAsk")
        last_trade = number(market.get("lastTradePrice"), "lastTradePrice")
        is_yes_no = len(labels) == 2 and {item.lower() for item in labels} == {"yes", "no"}
        yes_index = next((index for index, label in enumerate(labels) if label.lower() == "yes"), 0)
        quotes = []
        for index, outcome_id in enumerate(token_ids):
            is_yes = is_yes_no and index == yes_index
            is_no = is_yes_no and index != yes_index
            bid = (
                best_bid
                if is_yes
                else Decimal("1") - best_ask if is_no and best_ask is not None else None
            )
            ask = (
                best_ask
                if is_yes
                else Decimal("1") - best_bid if is_no and best_bid is not None else None
            )
            if last_trade is not None and is_yes_no:
                last = last_trade if is_yes else Decimal("1") - last_trade
            else:
                last = outcome_prices[index] if outcome_prices else None
            values = {"bid": bid, "ask": ask, "last": last}
            quotes.append(
                OutcomeQuoteRecord(
                    venue="polymarket",
                    source_market_id=market_id,
                    source_outcome_id=outcome_id,
                    bid=bid,
                    ask=ask,
                    last=last,
                    source_ts=updated_at,
                    received_at=received_at,
                    available_at=available_at,
                    dedupe_key=record_dedupe_key(
                        "polymarket",
                        "quote",
                        market_id,
                        outcome_id=outcome_id,
                        source_ts=updated_at,
                    ),
                    payload_hash=content_hash(values),
                    missing_fields=missing(list(values), values),
                    derivation_method=(
                        "binary_complement_same_orderbook"
                        if is_no and (bid is not None or last_trade is not None)
                        else None
                    ),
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
                labels=labels,
                token_ids=token_ids,
                outcome_prices=outcome_prices,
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
        labels: list[str],
        token_ids: list[str],
        outcome_prices: list[Decimal | None],
        updated_at: datetime | None,
        received_at: datetime,
        available_at: datetime,
        resolution_source: str | None,
    ) -> MarketResolutionRecord | None:
        """仅在 closed 且恰好一个 outcome 结算价为 1 时产出一条 resolved；否则不造数。"""
        closed = bool(market.get("closed"))
        if not closed or not outcome_prices or any(item is None for item in outcome_prices):
            return None
        winners = [index for index, price in enumerate(outcome_prices) if price == Decimal("1")]
        if len(winners) != 1 or winners[0] >= len(token_ids) or winners[0] >= len(labels):
            return None
        winner = winners[0]
        resolved_at = (
            source_time(
                market.get("closedTime")
                or market.get("closed_time")
                or market.get("resolutionDate"),
                "closedTime",
            )
            or updated_at
            or available_at
        )
        return MarketResolutionRecord(
            venue="polymarket",
            source_market_id=market_id,
            resolved_outcome_id=token_ids[winner],
            resolved_outcome_label=labels[winner],
            resolution_status="resolved",
            resolved_at=resolved_at,
            source_ts=updated_at,
            received_at=received_at,
            available_at=available_at,
            resolution_source=resolution_source,
            dedupe_key=record_dedupe_key(
                "polymarket", "resolution", market_id, source_ts=resolved_at
            ),
            payload_hash=content_hash(
                {
                    "outcome_prices": [str(item) for item in outcome_prices],
                    "labels": labels,
                    "resolved_at": resolved_at,
                }
            ),
            source_protocol_version=self.protocol_version,
        )

    def normalize_history(
        self,
        payload: dict,
        *,
        market_id: str,
        outcome_id: str,
        received_at: datetime,
        window_end: datetime,
        fidelity_minutes: int,
    ) -> list[PredictionCandleRecord]:
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("Polymarket prices-history 响应结构非法")
        minutes, interval = interval_for_minutes(fidelity_minutes)
        candles = []
        for point in payload["data"]:
            if not isinstance(point, dict):
                raise ValueError("Polymarket history point 必须为对象")
            bucket_start = epoch_time(
                point.get("t", point.get("timestamp", point.get("time"))),
                "Polymarket history timestamp",
            )
            ensure_source_not_future(bucket_start, received_at, allowed_clock_skew_s=0)
            close = number(
                point.get("p", point.get("price", point.get("close"))),
                "Polymarket history price",
            )
            if close is None:
                raise ValueError("Polymarket history price 不能为空")
            bucket_end = bucket_start + timedelta(minutes=minutes)
            candles.append(
                PredictionCandleRecord(
                    venue="polymarket",
                    source_market_id=market_id,
                    source_outcome_id=outcome_id,
                    interval=interval,
                    bucket_start=bucket_start,
                    bucket_end=bucket_end,
                    open=None,
                    high=None,
                    low=None,
                    close=close,
                    volume=None,
                    is_complete=bucket_end <= min(window_end, received_at),
                    source_revision=f"data-api-v2:{minutes * 60}",
                    received_at=received_at,
                    available_at=received_at,
                    dedupe_key=record_dedupe_key(
                        "polymarket",
                        "candle",
                        market_id,
                        outcome_id=outcome_id,
                        source_ts=bucket_start,
                        sequence=interval,
                    ),
                    payload_hash=content_hash(point),
                )
            )
        return candles


class PolymarketCollector(BasePredictionMarketCollector):
    source = "polymarket"
    endpoint = "https://gamma-api.polymarket.com/markets"
    history_endpoint = "https://data-api.polymarket.com/v2/prices-history"
    protocol_version = PolymarketAdapter.protocol_version

    def __init__(self, config: dict | None = None, **kwargs):
        super().__init__(config, **kwargs)
        self.adapter = PolymarketAdapter()

    def _request(self, market_ids: list[str], params: dict):
        response = self._http_get(
            self.endpoint,
            params={
                "id": market_ids[0] if len(market_ids) == 1 else market_ids,
                "limit": len(market_ids),
            },
            timeout=int(self.config.get("request_timeout_s", 20)),
        )
        if response.status_code == 429:
            raise RateLimitError("Polymarket 429 限流")
        response.raise_for_status()
        return response.json()

    def _markets(self, payload: Any) -> list[dict]:
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict) and isinstance(payload.get("markets"), list):
            return payload["markets"]
        raise ValueError("Polymarket markets 响应结构非法")

    def _history(self, market_ids, start, end, params, received_at):
        payload = self._request(market_ids, params)
        fidelity = int(params.get("fidelity") or self.config.get("history_fidelity_minutes", 60))
        budget = int(params.get("request_budget") or self.config.get("request_budget", 10))
        timeout = int(self.config.get("request_timeout_s", 20))
        candles = []
        used = 0
        for market in self._markets(payload):
            normalized = self.adapter.normalize_market(market, received_at=received_at)
            market_id = normalized.catalog.source_market_id
            for outcome in normalized.catalog.outcomes:
                cursor = None
                seen_cursors = set()
                while True:
                    if used >= budget:
                        raise ValueError("incomplete_history_window: request budget exhausted")
                    query = (
                        {"cursor": cursor}
                        if cursor
                        else {
                            "token_id": outcome.source_outcome_id,
                            "start": int(start.timestamp()),
                            "end": int(end.timestamp()),
                            "bucket_seconds": fidelity * 60,
                            "limit": int(self.config.get("history_page_limit", 10000)),
                        }
                    )
                    response = self._http_get(self.history_endpoint, params=query, timeout=timeout)
                    used += 1
                    if response.status_code == 429:
                        raise RateLimitError("Polymarket history 429 限流")
                    response.raise_for_status()
                    page = response.json()
                    candles.extend(
                        self.adapter.normalize_history(
                            page,
                            market_id=market_id,
                            outcome_id=outcome.source_outcome_id,
                            received_at=received_at,
                            window_end=end,
                            fidelity_minutes=fidelity,
                        )
                    )
                    pagination = page.get("pagination") or {}
                    cursor = optional_text(pagination.get("next_cursor"))
                    if not cursor:
                        break
                    if cursor in seen_cursors:
                        raise ValueError("incomplete_history_window: repeated cursor")
                    seen_cursors.add(cursor)
        return candles
