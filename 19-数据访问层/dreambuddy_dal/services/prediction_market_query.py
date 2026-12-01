"""预测市场统一只读查询：hotlist/search/detail/history。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import cmp_to_key

from dreambuddy_dal.models.prediction_market import (
    PM_HEAT_VERSION,
    HotlistItem,
    HotlistQuery,
    HotlistResult,
    MarketSearchItem,
    MarketSearchQuery,
    MarketSearchResult,
    MarketView,
    MarketViewQuery,
    OutcomeHistoryQuery,
    OutcomeHistoryResult,
    OutcomeView,
    ensure_utc,
)


@dataclass
class _Candidate:
    view: MarketView
    outcome: OutcomeView
    baseline_at: datetime
    change_24h: Decimal
    quote_age_s: int
    snapshot_age_s: int
    quality_flags: tuple[str, ...]
    missing_fields: tuple[str, ...]
    components: dict[str, Decimal]
    heat_score: Decimal = Decimal("0")


class PredictionMarketQueryService:
    def __init__(self, repository):
        self.repository = repository

    def hotlist(self, query: HotlistQuery) -> HotlistResult:
        as_of = ensure_utc(query.as_of) or datetime.now(timezone.utc)
        batch = self.repository.load_market_view(
            MarketViewQuery(
                as_of=as_of,
                venues=query.venues,
                category=query.category,
                topic=query.topic,
                symbol=query.symbol,
                query=query.query,
                close_after=query.close_after,
                close_before=query.close_before,
            )
        )
        excluded: dict[str, dict[str, int]] = {}
        candidates: list[_Candidate] = []
        for view in batch.items:
            for outcome in view.outcomes:
                candidate = self._candidate(view, outcome, as_of, excluded)
                if candidate is not None:
                    candidates.append(candidate)

        groups: dict[str, list[_Candidate]] = {}
        for candidate in candidates:
            snapshot = candidate.view.snapshot
            key = f"{candidate.view.venue}|{snapshot.volume_unit or 'unknown'}"
            groups.setdefault(key, []).append(candidate)
        sample_sizes = {key: len(items) for key, items in sorted(groups.items())}
        for items in groups.values():
            volumes = sorted(item.view.snapshot.volume_24h for item in items)
            for item in items:
                volume = item.view.snapshot.volume_24h
                if len(items) == 1:
                    component = Decimal("0")
                else:
                    lower = volumes.index(volume) + 1
                    upper = len(volumes) - volumes[::-1].index(volume)
                    avg_rank = Decimal(lower + upper) / Decimal("2")
                    component = avg_rank - 1
                    component /= Decimal(len(items) - 1)
                item.components["volume_component"] = component
                item.heat_score = Decimal("100") * (
                    Decimal("0.40") * component
                    + Decimal("0.30") * item.components["change_component"]
                    + Decimal("0.20") * item.components["quote_quality_component"]
                    + Decimal("0.10") * item.components["freshness_component"]
                )

        candidates.sort(key=cmp_to_key(lambda left, right: self._compare(left, right, query)))
        if query.group_by_market:
            grouped: list[_Candidate] = []
            seen: set[str] = set()
            for candidate in candidates:
                if candidate.view.market_uid in seen:
                    continue
                seen.add(candidate.view.market_uid)
                grouped.append(candidate)
            candidates = grouped

        items = tuple(
            self._hotlist_item(candidate, rank=index)
            for index, candidate in enumerate(candidates[: query.limit], start=1)
        )
        venues = query.venues or tuple(sorted({view.venue for view in batch.items}))
        present = {view.venue for view in batch.items}
        source_status = tuple(
            {"venue": venue, "status": "ok" if venue in present else "no_data"} for venue in venues
        )
        return HotlistResult(
            items=items,
            as_of=as_of,
            score_version=PM_HEAT_VERSION,
            excluded_summary=excluded,
            sample_sizes=sample_sizes,
            ranking_sample="small" if len(candidates) < 2 else "normal",
            query_id=str(uuid.uuid4()),
            source_status=source_status,
            last_success_at=as_of,
        )

    def _candidate(
        self,
        view: MarketView,
        outcome: OutcomeView,
        as_of: datetime,
        excluded: dict[str, dict[str, int]],
    ) -> _Candidate | None:
        quote = outcome.quote
        if quote is None:
            return self._exclude(view, "missing_quote", excluded)
        snapshot = view.snapshot
        if snapshot is None:
            return self._exclude(view, "missing_snapshot", excluded)
        if (
            view.close_time is None
            or view.close_time <= as_of
            or snapshot.status != "active"
            or not snapshot.is_tradeable
        ):
            return self._exclude(view, "inactive_or_closed", excluded)
        if quote.bid is None or quote.ask is None or quote.mid is None:
            return self._exclude(view, "one_sided_quote", excluded)
        if quote.spread is None or quote.spread > Decimal("0.15"):
            return self._exclude(view, "wide_spread", excluded)
        quote_ts = quote.source_ts or quote.received_at
        snapshot_ts = snapshot.source_ts or snapshot.received_at
        quote_age = int((as_of - quote_ts).total_seconds())
        snapshot_age = int((as_of - snapshot_ts).total_seconds())
        if not 0 <= quote_age <= 600 or not 0 <= snapshot_age <= 600:
            return self._exclude(view, "stale_quote", excluded)
        if snapshot.volume_24h is None:
            return self._exclude(view, "missing_volume_24h", excluded)
        if snapshot.volume_24h <= 0:
            return self._exclude(view, "zero_volume", excluded)
        supplied_activity = [
            value for value in (snapshot.open_interest, snapshot.liquidity) if value is not None
        ]
        if supplied_activity and all(value == 0 for value in supplied_activity):
            return self._exclude(view, "zero_oi_liquidity", excluded)

        baseline_end = as_of - timedelta(hours=24)
        history = self.repository.load_outcome_history(
            OutcomeHistoryQuery(
                outcome_uid=outcome.outcome_uid,
                start=baseline_end - timedelta(hours=2),
                end=baseline_end,
                as_of=as_of,
            )
        )
        valid_baseline = [point for point in history if point.mid is not None]
        if not valid_baseline:
            candles = self.repository.load_outcome_history(
                OutcomeHistoryQuery(
                    outcome_uid=outcome.outcome_uid,
                    start=baseline_end - timedelta(hours=2),
                    end=baseline_end,
                    as_of=as_of,
                    interval="1h",
                )
            )
            valid_baseline = [
                point for point in candles if point.close is not None and point.is_complete
            ]
        if not valid_baseline:
            return self._exclude(view, "missing_24h_baseline", excluded)
        baseline = valid_baseline[-1]
        baseline_value = baseline.mid if baseline.mid is not None else baseline.close
        change = quote.mid - baseline_value
        quality_flags = tuple(sorted(set(quote.quality_flags + snapshot.quality_flags)))
        missing_fields = tuple(sorted(set(quote.missing_fields + snapshot.missing_fields)))
        components = {
            "volume_component": Decimal("0"),
            "change_component": min(abs(change) / Decimal("0.20"), Decimal("1")),
            "quote_quality_component": max(
                Decimal("0"), Decimal("1") - quote.spread / Decimal("0.15")
            ),
            "freshness_component": max(
                Decimal("0"), Decimal("1") - Decimal(quote_age) / Decimal("600")
            ),
        }
        return _Candidate(
            view=view,
            outcome=outcome,
            baseline_at=baseline.source_ts,
            change_24h=change,
            quote_age_s=quote_age,
            snapshot_age_s=snapshot_age,
            quality_flags=quality_flags,
            missing_fields=missing_fields,
            components=components,
        )

    @staticmethod
    def _exclude(view: MarketView, reason: str, excluded: dict[str, dict[str, int]]) -> None:
        venue = excluded.setdefault(view.venue, {})
        venue[reason] = venue.get(reason, 0) + 1
        return None

    @staticmethod
    def _compare(left: _Candidate, right: _Candidate, query: HotlistQuery) -> int:
        order = query.order or ("asc" if query.sort == "close_time" else "desc")

        def value(candidate: _Candidate):
            if query.sort == "heat":
                return candidate.heat_score
            if query.sort == "abs_probability_change":
                return abs(candidate.change_24h)
            if query.sort == "volume_24h":
                return candidate.view.snapshot.volume_24h
            return candidate.view.close_time

        left_value, right_value = value(left), value(right)
        if left_value is None and right_value is not None:
            return 1
        if left_value is not None and right_value is None:
            return -1
        if left_value is not None and right_value is not None and left_value != right_value:
            result = -1 if left_value < right_value else 1
            return -result if order == "desc" else result
        if query.sort == "heat" and left.view.snapshot.volume_24h != right.view.snapshot.volume_24h:
            return -1 if left.view.snapshot.volume_24h > right.view.snapshot.volume_24h else 1
        if left.view.market_uid != right.view.market_uid:
            return -1 if left.view.market_uid < right.view.market_uid else 1
        if left.outcome.outcome_uid != right.outcome.outcome_uid:
            return -1 if left.outcome.outcome_uid < right.outcome.outcome_uid else 1
        return 0

    @staticmethod
    def _hotlist_item(candidate: _Candidate, *, rank: int) -> HotlistItem:
        view, outcome, quote, snapshot = (
            candidate.view,
            candidate.outcome,
            candidate.outcome.quote,
            candidate.view.snapshot,
        )
        active_links = [
            link
            for link in view.links
            if link.status == "active" and link.confidence >= Decimal("0.8")
        ]
        return HotlistItem(
            rank=rank,
            market_uid=view.market_uid,
            outcome_uid=outcome.outcome_uid,
            venue=view.venue,
            event_title=view.event_title,
            market_question=view.question,
            outcome_label=outcome.label,
            canonical_category=view.canonical_category,
            topics=tuple(link.target_id for link in active_links if link.target_type == "topic"),
            symbols=tuple(link.target_id for link in active_links if link.target_type == "symbol"),
            implied_probability=quote.mid,
            price_basis=quote.price_basis,
            bid=quote.bid,
            ask=quote.ask,
            spread=quote.spread,
            last=quote.last,
            probability_change_24h=candidate.change_24h,
            baseline_at=candidate.baseline_at,
            volume_24h=snapshot.volume_24h,
            volume_unit=snapshot.volume_unit,
            notional_usd=snapshot.notional_usd,
            open_interest=snapshot.open_interest,
            liquidity=snapshot.liquidity,
            close_time=view.close_time,
            quote_ts=quote.source_ts or quote.received_at,
            received_at=quote.received_at,
            quote_age_s=candidate.quote_age_s,
            snapshot_age_s=candidate.snapshot_age_s,
            heat_score=candidate.heat_score,
            score_version=PM_HEAT_VERSION,
            components=candidate.components,
            quality_flags=candidate.quality_flags,
            missing_fields=candidate.missing_fields,
            degraded=bool(candidate.quality_flags or candidate.missing_fields),
            source_url=view.source_url,
        )

    def search(self, query: MarketSearchQuery) -> MarketSearchResult:
        as_of = ensure_utc(query.as_of) or datetime.now(timezone.utc)
        batch = self.repository.load_market_view(
            MarketViewQuery(
                as_of=as_of,
                venues=query.venues,
                category=query.category,
                topic=query.topic,
                symbol=query.symbol,
                entity=query.entity,
                standard_event=query.standard_event,
                query=query.q,
            )
        )
        items = []
        for view in batch.items:
            if query.active_only and not self._is_active(view, as_of):
                continue
            outcome = self._primary_outcome(view)
            reasons = []
            if query.q:
                reasons.append(f"query:{query.q}")
            for kind, value in (
                ("topic", query.topic),
                ("symbol", query.symbol),
                ("entity", query.entity),
                ("standard_event", query.standard_event),
            ):
                if value and any(
                    link.target_type == kind
                    and link.target_id == value
                    and link.status == "active"
                    and link.confidence >= Decimal("0.8")
                    for link in view.links
                ):
                    reasons.append(f"{kind}:{value}")
            items.append(self._search_item(view, outcome, tuple(reasons), as_of))
        items.sort(key=lambda item: item.market_uid)
        return MarketSearchResult(tuple(items[: query.limit]), as_of, str(uuid.uuid4()))

    @staticmethod
    def _is_active(view: MarketView, as_of: datetime) -> bool:
        return bool(
            view.snapshot
            and view.snapshot.status == "active"
            and view.snapshot.is_tradeable
            and view.close_time
            and view.close_time > as_of
        )

    @staticmethod
    def _primary_outcome(view: MarketView) -> OutcomeView | None:
        with_mid = [
            outcome for outcome in view.outcomes if outcome.quote and outcome.quote.mid is not None
        ]
        if with_mid:
            return min(
                with_mid, key=lambda item: (item.quote.spread, item.ordinal, item.outcome_uid)
            )
        return min(view.outcomes, key=lambda item: (item.ordinal, item.outcome_uid), default=None)

    @staticmethod
    def _search_item(
        view: MarketView,
        outcome: OutcomeView | None,
        reasons: tuple[str, ...],
        as_of: datetime,
    ) -> MarketSearchItem:
        quote = outcome.quote if outcome else None
        snapshot = view.snapshot
        flags = set(snapshot.quality_flags if snapshot else ())
        flags.update(quote.quality_flags if quote else ())
        if snapshot and snapshot.volume_24h == 0:
            flags.add("zero_volume")
        if quote and quote.spread is not None and quote.spread > Decimal("0.15"):
            flags.add("wide_spread")
        if quote:
            quote_ts = quote.source_ts or quote.received_at
            if not 0 <= (as_of - quote_ts).total_seconds() <= 600:
                flags.add("stale_quote")
        return MarketSearchItem(
            market_uid=view.market_uid,
            outcome_uid=outcome.outcome_uid if outcome else None,
            venue=view.venue,
            event_title=view.event_title,
            market_question=view.question,
            outcome_label=outcome.label if outcome else None,
            implied_probability=quote.mid if quote else None,
            bid=quote.bid if quote else None,
            ask=quote.ask if quote else None,
            last=quote.last if quote else None,
            quote_ts=(quote.source_ts or quote.received_at) if quote else None,
            close_time=view.close_time,
            quality_flags=tuple(sorted(flags)),
            match_reasons=reasons,
            source_url=view.source_url,
        )

    def detail(self, market_uid: str, *, as_of: datetime | None = None) -> MarketView | None:
        timestamp = ensure_utc(as_of) or datetime.now(timezone.utc)
        batch = self.repository.load_market_view(
            MarketViewQuery(as_of=timestamp, market_uids=(market_uid,))
        )
        return batch.items[0] if batch.items else None

    def history(self, query: OutcomeHistoryQuery) -> OutcomeHistoryResult:
        points = tuple(self.repository.load_outcome_history(query))
        flags = () if points else ("incomplete_window",)
        gaps: list[dict[str, datetime]] = []
        if query.interval != "raw" and len(points) > 1:
            step = self._interval_delta(query.interval)
            if step is not None:
                for previous, current in zip(points, points[1:], strict=False):
                    if current.source_ts - previous.source_ts > step:
                        gaps.append({"start": previous.source_ts, "end": current.source_ts})
        if gaps:
            flags = tuple(sorted(set(flags + ("incomplete_window",))))
        return OutcomeHistoryResult(
            outcome_uid=query.outcome_uid,
            interval=query.interval,
            start=query.start,
            end=query.end,
            as_of=query.as_of,
            points=points,
            quality_flags=flags,
            gaps=tuple(gaps),
        )

    @staticmethod
    def _interval_delta(interval: str) -> timedelta | None:
        units = {"m": "minutes", "h": "hours", "d": "days"}
        try:
            return timedelta(**{units[interval[-1]]: int(interval[:-1])})
        except (KeyError, ValueError):
            return None
