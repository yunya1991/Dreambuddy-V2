from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from dreambuddy_dal.connection import get_sqlite_connection
from dreambuddy_dal.implementations.sqlite_unified.schema_init import init_db_schema
from dreambuddy_dal.models.prediction_market import (
    MarketCatalogRecord,
    MarketLinkRecord,
    MarketResolutionRecord,
    MarketSnapshotRecord,
    MarketViewQuery,
    OutcomeQuoteRecord,
    OutcomeRecord,
    PropositionLinkRecord,
    QuoteQuery,
    ResolutionQuery,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _catalog(
    *,
    question: str = "Will BTC close above 100k?",
    available_at: datetime = T0,
    received_at: datetime | None = None,
    source_updated_at: datetime | None = T0 - timedelta(minutes=1),
    version: str = "v1",
    payload_hash: str = "catalog-hash-1",
) -> MarketCatalogRecord:
    return MarketCatalogRecord(
        venue="polymarket",
        source_event_id="event-1",
        source_market_id="market-1",
        market_version_id=f"version-{version}",
        event_title="BTC 2026",
        question=question,
        outcomes=(
            OutcomeRecord("yes-token", "Yes", ordinal=0),
            OutcomeRecord("no-token", "No", ordinal=1),
        ),
        source_url="https://polymarket.com/event/btc-2026",
        received_at=received_at or available_at,
        available_at=available_at,
        source_updated_at=source_updated_at,
        close_time=T0 + timedelta(days=7),
        rules_text="Resolves using the specified source.",
        resolution_source="https://polymarket.com/event/btc-2026",
        rules_hash=f"rules-{version}",
        source_protocol_version="gamma-v1",
        dedupe_key=f"catalog-{version}",
        payload_hash=payload_hash,
    )


def _snapshot(
    *,
    source_ts: datetime = T0,
    received_at: datetime = T0,
    available_at: datetime = T0,
    volume: str = "12000",
    payload_hash: str = "snapshot-hash-1",
) -> MarketSnapshotRecord:
    return MarketSnapshotRecord(
        venue="polymarket",
        source_market_id="market-1",
        status="active",
        is_tradeable=True,
        volume_24h=Decimal(volume),
        volume_total=Decimal("50000"),
        open_interest=Decimal("8000"),
        liquidity=Decimal("2000"),
        volume_unit="USD",
        notional_usd=Decimal(volume),
        source_ts=source_ts,
        received_at=received_at,
        available_at=available_at,
        source_protocol_version="gamma-v1",
        dedupe_key=f"snapshot-{source_ts.isoformat()}",
        payload_hash=payload_hash,
    )


def _quote(
    outcome: str = "yes-token",
    *,
    bid: str = "0.55",
    ask: str = "0.57",
    last: str | None = "0.56",
    source_ts: datetime = T0,
    received_at: datetime = T0,
    available_at: datetime = T0,
    payload_hash: str = "quote-hash-1",
) -> OutcomeQuoteRecord:
    return OutcomeQuoteRecord(
        venue="polymarket",
        source_market_id="market-1",
        source_outcome_id=outcome,
        bid=Decimal(bid),
        ask=Decimal(ask),
        last=Decimal(last) if last is not None else None,
        source_ts=source_ts,
        received_at=received_at,
        available_at=available_at,
        source_protocol_version="gamma-v1",
        dedupe_key=f"quote-{outcome}-{source_ts.isoformat() if source_ts else 'received-only'}",
        payload_hash=payload_hash,
    )


@pytest.fixture
def repo(tmp_path):
    from dreambuddy_dal.implementations.sqlite_unified.prediction_market_impl import (
        SqlitePredictionMarketRepository,
    )

    db_path = tmp_path / "prediction.db"
    with get_sqlite_connection(str(db_path)) as conn:
        init_db_schema(conn)
    return SqlitePredictionMarketRepository(str(db_path))


def test_pm_schema_is_independent_and_idempotent(repo):
    with repo.connection() as conn:
        names = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'pm_%'"
            ).fetchall()
        }
    assert {
        "pm_markets",
        "pm_market_versions",
        "pm_outcomes",
        "pm_market_snapshots",
        "pm_outcome_quotes",
        "pm_trades",
        "pm_candles",
        "pm_market_links",
        "pm_ingestion_runs",
    }.issubset(names)


def test_catalog_quotes_are_idempotent_and_preserve_first_available_at(repo):
    catalog = _catalog()
    snapshot = _snapshot()
    quote = _quote()

    first = repo.write_catalog([catalog], batch_id="batch-1")
    assert first.written_count == 1
    repo.append_market_snapshots([snapshot], batch_id="batch-1")
    repo.append_outcome_quotes([quote], batch_id="batch-1")

    later = T0 + timedelta(hours=8)
    replay = _quote(received_at=later, available_at=later)
    repo.write_catalog([_catalog(received_at=later, available_at=later)], batch_id="batch-replay")
    repo.append_market_snapshots(
        [_snapshot(received_at=later, available_at=later)], batch_id="batch-replay"
    )
    repeated = repo.append_outcome_quotes([replay], batch_id="batch-replay")
    assert repeated.written_count == 0

    current = repo.load_outcome_quotes(
        QuoteQuery(outcome_uids=("polymarket:market-1:yes-token",), as_of=later)
    )
    assert len(current) == 1
    assert current[0].available_at == T0
    assert current[0].received_at == T0
    assert current[0].mid == Decimal("0.56")
    assert current[0].price_basis == "two_sided_mid"


def test_revision_is_retained_and_as_of_selects_only_visible_revision(repo):
    repo.write_catalog([_catalog()], batch_id="batch-1")
    repo.append_outcome_quotes([_quote()], batch_id="batch-1")

    revised_at = T0 + timedelta(hours=1)
    revised = _quote(
        bid="0.60",
        ask="0.62",
        last="0.61",
        received_at=revised_at,
        available_at=revised_at,
        payload_hash="quote-hash-2",
    )
    repo.append_outcome_quotes([revised], batch_id="batch-2")

    outcome_uid = "polymarket:market-1:yes-token"
    before = repo.load_outcome_quotes(
        QuoteQuery(outcome_uids=(outcome_uid,), as_of=T0 + timedelta(minutes=30))
    )
    after = repo.load_outcome_quotes(QuoteQuery(outcome_uids=(outcome_uid,), as_of=revised_at))
    assert before[0].mid == Decimal("0.56")
    assert after[0].mid == Decimal("0.61")

    with repo.connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM pm_outcome_quotes").fetchone()[0]
    assert count == 2


def test_first_late_backfill_is_invisible_to_historical_as_of(repo):
    received = T0 + timedelta(hours=12)
    historical_source = T0 - timedelta(hours=3)
    repo.write_catalog([_catalog()], batch_id="batch-catalog")
    repo.append_outcome_quotes(
        [
            _quote(
                source_ts=historical_source,
                received_at=received,
                available_at=received,
                payload_hash="late-backfill",
            )
        ],
        batch_id="batch-late",
    )

    outcome_uid = "polymarket:market-1:yes-token"
    assert repo.load_outcome_quotes(QuoteQuery(outcome_uids=(outcome_uid,), as_of=T0)) == []
    visible = repo.load_outcome_quotes(QuoteQuery(outcome_uids=(outcome_uid,), as_of=received))
    assert len(visible) == 1
    assert "late_backfill" in visible[0].quality_flags


def test_source_timestamp_in_future_is_never_visible_before_source_time(repo):
    future_source = T0 + timedelta(minutes=30)
    repo.write_catalog([_catalog()], batch_id="batch-catalog")
    repo.append_outcome_quotes(
        [_quote(source_ts=future_source, payload_hash="future-source")],
        batch_id="batch-future",
    )
    outcome_uid = "polymarket:market-1:yes-token"
    assert (
        repo.load_outcome_quotes(
            QuoteQuery(outcome_uids=(outcome_uid,), as_of=T0 + timedelta(minutes=10))
        )
        == []
    )
    assert (
        len(repo.load_outcome_quotes(QuoteQuery(outcome_uids=(outcome_uid,), as_of=future_source)))
        == 1
    )


def test_strict_history_excludes_received_only_timestamps(repo):
    repo.write_catalog([_catalog()], batch_id="batch-catalog")
    repo.append_outcome_quotes(
        [_quote(source_ts=None, payload_hash="received-only")], batch_id="batch-quote"
    )
    outcome_uid = "polymarket:market-1:yes-token"
    realtime = repo.load_outcome_quotes(QuoteQuery(outcome_uids=(outcome_uid,), as_of=T0))
    strict = repo.load_outcome_quotes(
        QuoteQuery(outcome_uids=(outcome_uid,), as_of=T0, strict_history=True)
    )
    assert len(realtime) == 1
    assert "received_only_time" in realtime[0].quality_flags
    assert strict == []


def test_market_view_keeps_multiple_outcomes_and_pit_links(repo):
    repo.write_catalog([_catalog()], batch_id="batch-catalog")
    repo.append_outcome_quotes(
        [_quote("yes-token"), _quote("no-token", bid="0.42", ask="0.44", last="0.43")],
        batch_id="batch-quotes",
    )
    link = MarketLinkRecord(
        venue="polymarket",
        source_market_id="market-1",
        target_type="symbol",
        target_id="BTC",
        relation="about",
        confidence=Decimal("0.95"),
        method="manual",
        status="active",
        valid_from=T0 - timedelta(days=1),
        received_at=T0 + timedelta(hours=1),
        available_at=T0 + timedelta(hours=1),
        dedupe_key="link-btc-v1",
        payload_hash="link-hash-v1",
    )
    repo.write_market_links([link], batch_id="batch-links")

    before_link = repo.load_market_view(MarketViewQuery(as_of=T0))
    current = repo.load_market_view(MarketViewQuery(as_of=T0 + timedelta(hours=1), symbol="BTC"))
    assert len(before_link.items) == 1
    assert before_link.items[0].links == ()
    assert len(current.items) == 1
    assert len(current.items[0].outcomes) == 2
    assert current.items[0].links[0].target_id == "BTC"


def test_invalid_quote_and_unstable_outcome_identity_are_rejected(repo):
    with pytest.raises(ValueError, match="bid.*ask|0.*1"):
        _quote(bid="0.80", ask="0.70")
    with pytest.raises(ValueError, match="source_outcome_id"):
        OutcomeRecord("", "Untitled outcome")


def _resolution(
    *,
    outcome: str | None = "yes-token",
    status: str = "resolved",
    resolved_at: datetime = T0,
    received_at: datetime = T0,
    available_at: datetime = T0,
    payload_hash: str = "resolution-hash-1",
) -> MarketResolutionRecord:
    return MarketResolutionRecord(
        venue="polymarket",
        source_market_id="market-1",
        resolved_outcome_id=outcome,
        resolved_outcome_label="Yes" if outcome == "yes-token" else None,
        resolution_status=status,
        resolved_at=resolved_at,
        received_at=received_at,
        available_at=available_at,
        resolution_source="https://polymarket.com/event/btc-2026",
        source_ts=resolved_at,
        source_protocol_version="gamma-v1",
        dedupe_key=f"resolution-{payload_hash}",
        payload_hash=payload_hash,
    )


def test_resolution_is_pit_and_idempotent(repo):
    first = repo.write_resolutions([_resolution()], batch_id="batch-resolution")
    assert first.written_count == 1
    repeated = repo.write_resolutions([_resolution()], batch_id="batch-resolution-replay")
    assert repeated.written_count == 0

    assert repo.load_resolutions(ResolutionQuery(as_of=T0 - timedelta(minutes=1))) == []
    visible = repo.load_resolutions(ResolutionQuery(as_of=T0))
    assert len(visible) == 1
    assert visible[0].resolved_outcome_id == "yes-token"
    assert visible[0].resolved_outcome_uid == "polymarket:market-1:yes-token"
    assert visible[0].resolution_status == "resolved"


def test_void_resolution_is_excluded_by_default(repo):
    repo.write_resolutions([_resolution(outcome=None, status="void")], batch_id="batch-void")
    assert repo.load_resolutions(ResolutionQuery(as_of=T0)) == []
    included = repo.load_resolutions(ResolutionQuery(as_of=T0, include_void=True))
    assert len(included) == 1
    assert included[0].resolved_outcome_id is None


def test_latest_resolution_by_resolved_at_wins(repo):
    revised_at = T0 + timedelta(hours=2)
    repo.write_resolutions([_resolution()], batch_id="batch-1")
    repo.write_resolutions(
        [
            _resolution(
                outcome="no-token",
                resolved_at=revised_at,
                received_at=revised_at,
                available_at=revised_at,
                payload_hash="resolution-hash-2",
            )
        ],
        batch_id="batch-2",
    )
    before = repo.load_resolutions(ResolutionQuery(as_of=revised_at - timedelta(minutes=1)))
    after = repo.load_resolutions(ResolutionQuery(as_of=revised_at))
    assert before[0].resolved_outcome_id == "yes-token"
    assert after[0].resolved_outcome_id == "no-token"


def _proposition_link(**overrides) -> PropositionLinkRecord:
    payload = {
        "venue": "polymarket",
        "source_market_id": "market-1",
        "entity": "cpi",
        "news_action": "print",
        "news_value": Decimal("3.0"),
        "market_action": "above",
        "market_value": Decimal("3.0"),
        "match_score": Decimal("0.95"),
        "received_at": T0,
        "available_at": T0,
        "news_period": "2026-09",
        "market_period": "2026-09",
        "kind": "yoy",
        "news_title": "美国9月CPI年率3.0%",
        "news_published_at": T0,
        "event_time": T0,
        "market_question": "Will CPI be above 3.0% in September?",
        "close_time": T0 + timedelta(days=30),
        "hours_to_expiry": 720.0,
        "dedupe_key": "proposition-link-1",
        "payload_hash": "proposition-link-hash-1",
    }
    payload.update(overrides)
    return PropositionLinkRecord(**payload)


def test_proposition_link_upsert_is_idempotent_and_updates_enrichment(repo):
    first = repo.upsert_proposition_links([_proposition_link()], batch_id="batch-n0")
    assert first.written_count == 1

    replay = repo.upsert_proposition_links([_proposition_link()], batch_id="batch-n0-replay")
    assert replay.written_count == 1  # INSERT OR REPLACE 覆盖同一 link_id

    rows = repo.load_proposition_links()
    assert len(rows) == 1
    assert rows[0]["outcome_label"] is None
    assert rows[0]["link_id"].startswith("pml:")

    enriched = repo.upsert_proposition_links(
        [
            _proposition_link(
                outcome_label=1,
                news_rule_label=1,
                p_pre=Decimal("0.62"),
                expiry_return=Decimal("0.38"),
                evaluation_bucket="short",
                resolution_outcome="yes",
            )
        ],
        batch_id="batch-n1",
    )
    assert enriched.written_count == 1
    rows = repo.load_proposition_links(entity="cpi")
    assert len(rows) == 1
    assert rows[0]["outcome_label"] == 1
    assert rows[0]["p_pre"] == "0.62"
    assert rows[0]["evaluation_bucket"] == "short"
