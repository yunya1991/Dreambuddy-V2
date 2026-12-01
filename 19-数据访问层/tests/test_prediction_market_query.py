from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from dreambuddy_dal.connection import get_sqlite_connection
from dreambuddy_dal.implementations.sqlite_unified.schema_init import init_db_schema
from dreambuddy_dal.models.prediction_market import (
    HotlistQuery,
    MarketCatalogRecord,
    MarketLinkRecord,
    MarketSearchQuery,
    MarketSnapshotRecord,
    OutcomeHistoryQuery,
    OutcomeQuoteRecord,
    OutcomeRecord,
    PredictionCandleRecord,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
BASELINE = T0 - timedelta(hours=24)


def seed_market(
    repo,
    market_id: str,
    *,
    venue: str = "polymarket",
    question: str,
    volume: str,
    current_bid: str,
    current_ask: str,
    baseline_bid: str,
    baseline_ask: str,
    source_ts: datetime = T0,
    include_baseline: bool = True,
    volume_unit: str = "USD",
):
    event_id = f"event-{market_id}"
    catalog = MarketCatalogRecord(
        venue=venue,
        source_event_id=event_id,
        source_market_id=market_id,
        market_version_id=f"{market_id}-v1",
        event_title=f"Event {market_id}",
        question=question,
        outcomes=(
            OutcomeRecord("yes", "Yes", ordinal=0),
            OutcomeRecord("no", "No", ordinal=1),
        ),
        source_url=(
            f"https://polymarket.com/event/{market_id}"
            if venue == "polymarket"
            else f"https://kalshi.com/markets/{market_id}"
        ),
        received_at=BASELINE - timedelta(minutes=1),
        available_at=BASELINE - timedelta(minutes=1),
        source_updated_at=BASELINE - timedelta(minutes=2),
        close_time=T0 + timedelta(days=5),
        rules_text="Deterministic fixture rules",
        resolution_source="fixture-resolution",
        dedupe_key=f"catalog-{market_id}-v1",
        payload_hash=f"catalog-{market_id}-hash",
    )
    repo.write_catalog([catalog], batch_id=f"catalog-{market_id}")
    repo.append_market_snapshots(
        [
            MarketSnapshotRecord(
                venue=venue,
                source_market_id=market_id,
                status="active",
                is_tradeable=True,
                volume_24h=Decimal(volume),
                open_interest=Decimal("100"),
                liquidity=Decimal("20"),
                volume_unit=volume_unit,
                notional_usd=Decimal(volume) if volume_unit == "USD" else None,
                source_ts=source_ts,
                received_at=source_ts,
                available_at=source_ts,
                dedupe_key=f"snapshot-{market_id}-{source_ts.isoformat()}",
                payload_hash=f"snapshot-{market_id}-{volume}",
            )
        ],
        batch_id=f"snapshot-{market_id}",
    )
    quotes = []
    if include_baseline:
        for outcome, bid, ask in (
            ("yes", baseline_bid, baseline_ask),
            (
                "no",
                str(Decimal("1") - Decimal(baseline_ask)),
                str(Decimal("1") - Decimal(baseline_bid)),
            ),
        ):
            quotes.append(
                OutcomeQuoteRecord(
                    venue=venue,
                    source_market_id=market_id,
                    source_outcome_id=outcome,
                    bid=Decimal(bid),
                    ask=Decimal(ask),
                    last=None,
                    source_ts=BASELINE,
                    received_at=BASELINE,
                    available_at=BASELINE,
                    dedupe_key=f"quote-{market_id}-{outcome}-baseline",
                    payload_hash=f"quote-{market_id}-{outcome}-baseline-hash",
                )
            )
    current_pairs = [("yes", current_bid, current_ask)]
    if include_baseline:
        current_pairs.append(
            (
                "no",
                str(Decimal("1") - Decimal(current_ask)),
                str(Decimal("1") - Decimal(current_bid)),
            )
        )
    for outcome, bid, ask in current_pairs:
        quotes.append(
            OutcomeQuoteRecord(
                venue=venue,
                source_market_id=market_id,
                source_outcome_id=outcome,
                bid=Decimal(bid),
                ask=Decimal(ask),
                last=None,
                source_ts=source_ts,
                received_at=source_ts,
                available_at=source_ts,
                dedupe_key=f"quote-{market_id}-{outcome}-{source_ts.isoformat()}",
                payload_hash=f"quote-{market_id}-{outcome}-{bid}-{ask}",
            )
        )
    repo.append_outcome_quotes(quotes, batch_id=f"quotes-{market_id}")


@pytest.fixture
def repo(tmp_path):
    from dreambuddy_dal.implementations.sqlite_unified.prediction_market_impl import (
        SqlitePredictionMarketRepository,
    )

    path = tmp_path / "query.db"
    with get_sqlite_connection(str(path)) as conn:
        init_db_schema(conn)
    return SqlitePredictionMarketRepository(str(path))


@pytest.fixture
def service(repo):
    from dreambuddy_dal.services.prediction_market_query import PredictionMarketQueryService

    return PredictionMarketQueryService(repo)


def test_hotlist_golden_score_filter_group_and_exclusions(repo, service):
    seed_market(
        repo,
        "a",
        question="Will BTC exceed 100k?",
        volume="100",
        current_bid="0.50",
        current_ask="0.52",
        baseline_bid="0.40",
        baseline_ask="0.42",
    )
    seed_market(
        repo,
        "b",
        question="Will ETH exceed 5k?",
        volume="300",
        current_bid="0.69",
        current_ask="0.71",
        baseline_bid="0.59",
        baseline_ask="0.61",
    )
    seed_market(
        repo,
        "stale",
        question="Will SOL exceed 500?",
        volume="900",
        current_bid="0.30",
        current_ask="0.32",
        baseline_bid="0.20",
        baseline_ask="0.22",
        source_ts=T0 - timedelta(minutes=11),
    )
    seed_market(
        repo,
        "no-baseline",
        question="Will DOGE exceed 1?",
        volume="800",
        current_bid="0.30",
        current_ask="0.32",
        baseline_bid="0.20",
        baseline_ask="0.22",
        include_baseline=False,
    )

    result = service.hotlist(HotlistQuery(as_of=T0, group_by_market=True))
    assert [item.market_uid for item in result.items] == ["polymarket:b", "polymarket:a"]
    assert result.score_version == "pm_heat_v1"
    assert result.sample_sizes == {"polymarket|USD": 4}
    assert result.items[0].components["volume_component"] == Decimal(5) / Decimal(6)
    assert result.items[1].components["volume_component"] == Decimal(1) / Decimal(6)
    assert result.items[1].outcome_uid == "polymarket:a:no"
    assert result.items[1].probability_change_24h == Decimal("-0.10")
    assert result.excluded_summary["polymarket"]["stale_quote"] == 2
    assert result.excluded_summary["polymarket"]["missing_24h_baseline"] == 1
    assert all(len(item.market_uid) > 0 for item in result.items)

    expanded = service.hotlist(HotlistQuery(as_of=T0, group_by_market=False))
    assert len(expanded.items) == 4
    assert {item.outcome_uid for item in expanded.items} == {
        "polymarket:a:yes",
        "polymarket:a:no",
        "polymarket:b:yes",
        "polymarket:b:no",
    }


def test_all_filters_are_applied_before_volume_percentile(repo, service):
    seed_market(
        repo,
        "btc",
        question="Will BTC exceed 100k?",
        volume="100",
        current_bid="0.50",
        current_ask="0.52",
        baseline_bid="0.40",
        baseline_ask="0.42",
    )
    seed_market(
        repo,
        "eth",
        question="Will ETH exceed 5k?",
        volume="1000",
        current_bid="0.60",
        current_ask="0.62",
        baseline_bid="0.50",
        baseline_ask="0.52",
    )
    filtered = service.hotlist(HotlistQuery(as_of=T0, query="BTC", group_by_market=False))
    assert len(filtered.items) == 2
    assert filtered.sample_sizes == {"polymarket|USD": 2}
    assert filtered.items[0].components["volume_component"] == Decimal("0.5")


def test_search_and_detail_do_not_require_hotlist_eligibility(repo, service):
    seed_market(
        repo,
        "illiquid",
        question="Kalshi Fed cut in March?",
        venue="kalshi",
        volume="0",
        current_bid="0.20",
        current_ask="0.24",
        baseline_bid="0.10",
        baseline_ask="0.14",
        include_baseline=False,
    )
    hotlist = service.hotlist(HotlistQuery(as_of=T0))
    assert hotlist.items == ()
    assert hotlist.excluded_summary["kalshi"]["zero_volume"] == 1

    search = service.search(MarketSearchQuery(q="Fed cut", as_of=T0, active_only=False))
    assert len(search.items) == 1
    assert search.items[0].market_uid == "kalshi:illiquid"
    assert search.items[0].implied_probability == Decimal("0.22")
    assert "zero_volume" in search.items[0].quality_flags

    detail = service.detail("kalshi:illiquid", as_of=T0)
    assert detail is not None
    assert detail.rules_text == "Deterministic fixture rules"
    assert len(detail.outcomes) == 2
    assert detail.outcomes[1].quote is None


def test_history_has_no_future_points_or_interpolation(repo, service):
    seed_market(
        repo,
        "history",
        question="BTC history fixture?",
        volume="100",
        current_bid="0.50",
        current_ask="0.52",
        baseline_bid="0.40",
        baseline_ask="0.42",
    )
    outcome_uid = "polymarket:history:yes"
    result = service.history(
        OutcomeHistoryQuery(
            outcome_uid=outcome_uid,
            start=BASELINE - timedelta(hours=1),
            end=T0 + timedelta(hours=1),
            as_of=T0,
        )
    )
    assert [point.source_ts for point in result.points] == [BASELINE, T0]
    assert result.points[0].mid == Decimal("0.41")
    assert result.points[1].mid == Decimal("0.51")
    assert all(point.source_ts <= T0 for point in result.points)


def test_hotlist_falls_back_to_1h_candle_baseline_without_fabricating_quote(repo, service):
    seed_market(
        repo,
        "candle-baseline",
        question="Will BTC exceed 100k?",
        volume="100",
        current_bid="0.50",
        current_ask="0.52",
        baseline_bid="0.40",
        baseline_ask="0.42",
        include_baseline=False,
    )
    repo.append_candles(
        [
            PredictionCandleRecord(
                venue="polymarket",
                source_market_id="candle-baseline",
                source_outcome_id="yes",
                interval="1h",
                bucket_start=BASELINE,
                bucket_end=BASELINE + timedelta(hours=1),
                open=None,
                high=None,
                low=None,
                close=Decimal("0.41"),
                volume=None,
                is_complete=True,
                source_revision="fixture-v1",
                received_at=T0,
                available_at=T0,
                dedupe_key="candle-baseline-1h",
                payload_hash="candle-baseline-hash",
            )
        ],
        batch_id="candle-history",
    )

    result = service.hotlist(HotlistQuery(as_of=T0))

    assert len(result.items) == 1
    assert result.items[0].outcome_uid == "polymarket:candle-baseline:yes"
    assert result.items[0].probability_change_24h == Decimal("0.10")
    assert result.items[0].baseline_at == BASELINE


def test_high_confidence_symbol_mapping_drives_search(repo, service):
    seed_market(
        repo,
        "mapped",
        question="Will the target be reached?",
        volume="100",
        current_bid="0.50",
        current_ask="0.52",
        baseline_bid="0.40",
        baseline_ask="0.42",
    )
    repo.write_market_links(
        [
            MarketLinkRecord(
                venue="polymarket",
                source_market_id="mapped",
                target_type="symbol",
                target_id="BTC",
                relation="about",
                confidence=Decimal("0.95"),
                method="manual",
                status="active",
                valid_from=BASELINE,
                received_at=BASELINE,
                available_at=BASELINE,
                dedupe_key="mapped-btc-v1",
                payload_hash="mapped-btc-hash",
            )
        ],
        batch_id="mapping",
    )
    result = service.search(MarketSearchQuery(symbol="BTC", as_of=T0))
    assert len(result.items) == 1
    assert "symbol:BTC" in result.items[0].match_reasons


def test_high_confidence_standard_event_mapping_drives_search(repo, service):
    seed_market(
        repo,
        "fomc",
        question="Will the Fed cut rates at the next meeting?",
        volume="100",
        current_bid="0.60",
        current_ask="0.62",
        baseline_bid="0.50",
        baseline_ask="0.52",
    )
    repo.write_market_links(
        [
            MarketLinkRecord(
                venue="polymarket",
                source_market_id="fomc",
                target_type="standard_event",
                target_id="FOMC",
                relation="about",
                confidence=Decimal("0.95"),
                method="manual",
                status="active",
                valid_from=BASELINE,
                received_at=BASELINE,
                available_at=BASELINE,
                dedupe_key="fomc-standard-event-v1",
                payload_hash="fomc-standard-event-hash",
            )
        ],
        batch_id="standard-event-mapping",
    )

    result = service.search(MarketSearchQuery(standard_event="FOMC", as_of=T0))

    assert len(result.items) == 1
    assert result.items[0].market_uid == "polymarket:fomc"
    assert "standard_event:FOMC" in result.items[0].match_reasons


def test_query_rejects_unknown_score_version_and_invalid_limit():
    with pytest.raises(ValueError, match="score_version"):
        HotlistQuery(score_version="pm_heat_v0")
    with pytest.raises(ValueError, match="limit"):
        HotlistQuery(limit=101)
