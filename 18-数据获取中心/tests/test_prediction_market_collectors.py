# ruff: noqa: E402  (sys.path 必须先于 data_center/dreambuddy_dal 导入)
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

DAL_ROOT = Path(__file__).resolve().parents[2] / "19-数据访问层"
if str(DAL_ROOT) not in sys.path:
    sys.path.insert(0, str(DAL_ROOT))

from data_center.collectors.prediction.kalshi_collector import (
    KalshiAdapter,
    KalshiCollector,
)
from data_center.collectors.prediction.polymarket_collector import (
    PolymarketAdapter,
    PolymarketCollector,
)
from data_center.core.contract import DataRecord
from data_center.core.dispatcher import DataCenter
from data_center.core.registry import Registry
from data_center.storage.cache import stable_id

from dreambuddy_dal.connection import get_sqlite_connection
from dreambuddy_dal.implementations.sqlite_unified.prediction_market_impl import (
    SqlitePredictionMarketRepository,
)
from dreambuddy_dal.implementations.sqlite_unified.schema_init import init_db_schema
from dreambuddy_dal.models.prediction_market import OutcomeHistoryQuery, ResolutionQuery

UTC = timezone.utc
RECEIVED = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SOURCE_TS = RECEIVED - timedelta(seconds=5)

POLYMARKET = {
    "id": "559651",
    "question": "Will BTC close above 100k in 2026?",
    "conditionId": "0xcondition",
    "slug": "btc-above-100k-2026",
    "outcomes": '["Yes", "No"]',
    "outcomePrices": '["0.625", "0.375"]',
    "clobTokenIds": '["yes-token", "no-token"]',
    "bestBid": 0.62,
    "bestAsk": 0.63,
    "lastTradePrice": 0.625,
    "volume24hr": 12000.5,
    "volumeNum": 50000,
    "openInterest": 8000,
    "liquidityNum": 2000,
    "endDate": "2026-12-31T23:59:00Z",
    "updatedAt": "2026-12-01T11:59:55Z",
    "active": True,
    "closed": False,
    "acceptingOrders": True,
    "description": "Resolves Yes if the specified condition holds.",
    "resolutionSource": "https://example.com/resolution",
    "category": "Crypto",
    "events": [
        {
            "id": "30828",
            "slug": "btc-2026",
            "title": "BTC 2026",
            "creationDate": "2026-01-01T00:00:00Z",
        }
    ],
}

KALSHI = {
    "ticker": "KXBTC-26DEC31-T100000",
    "event_ticker": "KXBTC-26DEC31",
    "title": "Will BTC close above 100k in 2026?",
    "yes_sub_title": "Yes",
    "no_sub_title": "No",
    "status": "active",
    "yes_bid": 62,
    "yes_ask": 63,
    "no_bid": 37,
    "no_ask": 38,
    "last_price": 62,
    "volume": 50000,
    "volume_24h": 12000,
    "open_interest": 8000,
    "liquidity_dollars": "2000.50",
    "close_time": "2026-12-31T23:59:00Z",
    "created_time": "2026-01-01T00:00:00Z",
    "updated_time": "2026-12-01T11:59:55Z",
    "rules_primary": "Resolves Yes if the specified condition holds.",
    "rules_secondary": "See the settlement source.",
    "response_price_units": "cents",
    "category": "Crypto",
}


def _repository(tmp_path) -> SqlitePredictionMarketRepository:
    path = tmp_path / "prediction.db"
    with get_sqlite_connection(str(path)) as conn:
        init_db_schema(conn)
    return SqlitePredictionMarketRepository(str(path))


class _Response:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_polymarket_adapter_preserves_outcome_identity_and_binary_quotes():
    normalized = PolymarketAdapter().normalize_market(POLYMARKET, received_at=RECEIVED)

    assert normalized.catalog.market_uid == "polymarket:559651"
    assert normalized.catalog.event_uid == "polymarket:30828"
    assert [item.source_outcome_id for item in normalized.catalog.outcomes] == [
        "yes-token",
        "no-token",
    ]
    assert normalized.catalog.received_at == RECEIVED
    assert normalized.catalog.available_at == RECEIVED
    assert normalized.catalog.source_updated_at == SOURCE_TS
    assert normalized.snapshot.volume_unit == "USD"
    assert normalized.snapshot.notional_usd == Decimal("12000.5")
    assert normalized.quotes[0].bid == Decimal("0.62")
    assert normalized.quotes[0].ask == Decimal("0.63")
    assert normalized.quotes[0].last == Decimal("0.625")
    assert normalized.quotes[1].bid == Decimal("0.37")
    assert normalized.quotes[1].ask == Decimal("0.38")
    assert normalized.quotes[1].derivation_method == "binary_complement_same_orderbook"


def test_polymarket_rule_change_creates_new_catalog_version():
    adapter = PolymarketAdapter()
    first = adapter.normalize_market(POLYMARKET, received_at=RECEIVED)
    changed_payload = dict(POLYMARKET, description="A revised resolution rule.")
    changed = adapter.normalize_market(changed_payload, received_at=RECEIVED)

    assert changed.catalog.market_version_id != first.catalog.market_version_id
    assert changed.catalog.rules_hash != first.catalog.rules_hash
    assert changed.catalog.dedupe_key != first.catalog.dedupe_key


def test_polymarket_multi_outcome_requires_stable_source_ids():
    payload = dict(
        POLYMARKET,
        outcomes='["A", "B", "C"]',
        outcomePrices='["0.2", "0.3", "0.5"]',
        clobTokenIds="[]",
    )
    with pytest.raises(ValueError, match="unstable_outcome_identity"):
        PolymarketAdapter().normalize_market(payload, received_at=RECEIVED)


def test_kalshi_adapter_converts_cents_without_relabeling_contract_volume():
    normalized = KalshiAdapter().normalize_market(KALSHI, received_at=RECEIVED)

    assert normalized.catalog.market_uid == "kalshi:KXBTC-26DEC31-T100000"
    assert [item.source_outcome_id for item in normalized.catalog.outcomes] == ["yes", "no"]
    assert normalized.quotes[0].bid == Decimal("0.62")
    assert normalized.quotes[0].ask == Decimal("0.63")
    assert normalized.quotes[0].last == Decimal("0.62")
    assert normalized.quotes[1].bid == Decimal("0.37")
    assert normalized.quotes[1].ask == Decimal("0.38")
    assert normalized.snapshot.volume_unit == "contract"
    assert normalized.snapshot.volume_24h == Decimal("12000")
    assert normalized.snapshot.notional_usd is None
    assert normalized.snapshot.liquidity == Decimal("2000.50")


@pytest.mark.parametrize(
    ("adapter", "payload"),
    [
        (PolymarketAdapter(), dict(POLYMARKET, bestBid=0.7, bestAsk=0.6)),
        (KalshiAdapter(), dict(KALSHI, yes_bid=101)),
    ],
)
def test_adapters_reject_invalid_quotes(adapter, payload):
    with pytest.raises(ValueError):
        adapter.normalize_market(payload, received_at=RECEIVED)


def test_snapshot_status_change_creates_new_revision():
    adapter = PolymarketAdapter()
    first = adapter.normalize_market(POLYMARKET, received_at=RECEIVED)
    closed = dict(POLYMARKET, active=False, closed=True, acceptingOrders=False)
    changed = adapter.normalize_market(closed, received_at=RECEIVED)

    assert changed.snapshot.is_tradeable is False
    assert changed.snapshot.payload_hash != first.snapshot.payload_hash


def test_prediction_stable_id_includes_market_outcome_and_source_time():
    def record(outcome: str, source_ts: str) -> DataRecord:
        return DataRecord(
            source="polymarket",
            category="prediction",
            sub_category="quote",
            timestamp=RECEIVED.isoformat(),
            metrics={
                "venue": "polymarket",
                "record_type": "quote",
                "market_id": "559651",
                "outcome_id": outcome,
                "source_ts": source_ts,
            },
            events=[],
            timeseries=[],
            raw={},
        )

    yes = record("yes-token", "2026-12-01T11:59:55Z")
    assert "559651" in stable_id(yes)
    assert "yes-token" in stable_id(yes)
    assert stable_id(yes) != stable_id(record("no-token", "2026-12-01T11:59:55Z"))
    assert stable_id(yes) != stable_id(record("yes-token", "2026-12-01T11:59:56Z"))


def test_prediction_collectors_are_registered_without_fetching():
    collectors = set(DataCenter().list_collectors())
    assert ("prediction", "polymarket") in collectors
    assert ("prediction", "kalshi") in collectors


@pytest.mark.parametrize("collector_cls", [PolymarketCollector, KalshiCollector])
def test_collectors_require_explicit_watchlist(collector_cls):
    def forbidden_http(*args, **kwargs):
        raise AssertionError("empty watchlist must not trigger HTTP")

    collector = collector_cls(http_get=forbidden_http)
    assert collector.fetch({}) == []


def test_prediction_dispatcher_bypasses_generic_silver_pipeline(monkeypatch):
    expected = DataRecord(
        source="fixture",
        category="prediction",
        sub_category="quote",
        timestamp=RECEIVED.isoformat(),
        metrics={"value": "0.62"},
        events=[],
        timeseries=[],
        raw={},
    )

    class StaticCollector:
        def __init__(self, config=None):
            pass

        def fetch(self, params):
            return [expected]

    class ForbiddenPipeline:
        def __init__(self, *args, **kwargs):
            raise AssertionError("prediction records must not enter generic Silver")

    registry = Registry()
    registry.register("prediction", "fixture", StaticCollector)
    monkeypatch.setenv("EN_SILVER", "true")
    monkeypatch.setenv("SILVER_FAIL_OPEN", "false")
    monkeypatch.setattr("data_cleaning.pipeline.DataCleaningPipeline", ForbiddenPipeline)

    assert DataCenter(registry=registry, env_path="").fetch("prediction", source="fixture") == [
        expected
    ]


def test_polymarket_collector_writes_through_dal_idempotently(tmp_path):
    repo = _repository(tmp_path)
    calls = []

    def http_get(url, *, params, timeout):
        calls.append((url, params, timeout))
        return _Response([POLYMARKET])

    collector = PolymarketCollector(
        repository=repo,
        http_get=http_get,
        clock=lambda: RECEIVED,
    )
    records = collector.fetch({"market_ids": ["559651"], "batch_id": "batch-1"})
    assert {item.sub_category for item in records} == {"catalog", "market_snapshot", "quote"}
    assert len(records) == 4
    assert {item.metrics["batch_id"] for item in records} == {"batch-1"}
    assert calls[0][1]["id"] == "559651"

    collector.fetch({"market_ids": ["559651"], "batch_id": "batch-1-replay"})
    with repo.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pm_market_versions").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM pm_market_snapshots").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM pm_outcome_quotes").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM pm_ingestion_runs").fetchone()[0] == 2

    revised = dict(POLYMARKET, bestBid=0.61, bestAsk=0.64, outcomePrices='["0.61", "0.39"]')
    collector = PolymarketCollector(
        repository=repo,
        http_get=lambda *args, **kwargs: _Response([revised]),
        clock=lambda: RECEIVED + timedelta(seconds=60),
    )
    collector.fetch({"market_ids": ["559651"], "batch_id": "batch-2"})
    with repo.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pm_outcome_quotes").fetchone()[0] == 4


def test_kalshi_collector_uses_watchlist_and_public_v2_endpoint(tmp_path):
    repo = _repository(tmp_path)
    calls = []

    def http_get(url, *, params, timeout):
        calls.append((url, params))
        return _Response({"markets": [KALSHI], "cursor": ""})

    collector = KalshiCollector(repository=repo, http_get=http_get, clock=lambda: RECEIVED)
    records = collector.fetch({"market_ids": [KALSHI["ticker"]], "batch_id": "kalshi-1"})

    assert len(records) == 4
    assert calls[0][0].endswith("/trade-api/v2/markets")
    assert calls[0][1]["tickers"] == KALSHI["ticker"]
    with repo.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pm_outcome_quotes").fetchone()[0] == 2


def test_polymarket_history_uses_data_api_v2_and_writes_each_outcome_idempotently(tmp_path):
    repo = _repository(tmp_path)
    calls = []

    def http_get(url, *, params, timeout):
        calls.append((url, params))
        if url.endswith("/markets"):
            return _Response([POLYMARKET])
        if url.endswith("/v2/prices-history"):
            price = "0.55" if params["token_id"] == "yes-token" else "0.45"
            return _Response(
                {
                    "data": [{"t": int((RECEIVED - timedelta(hours=2)).timestamp()), "p": price}],
                    "pagination": {"next_cursor": None},
                }
            )
        raise AssertionError(url)

    collector = PolymarketCollector(repository=repo, http_get=http_get, clock=lambda: RECEIVED)
    params = {"job": "history", "market_ids": ["559651"], "batch_id": "poly-history"}
    records = collector.fetch(params)

    assert len(records) == 2
    assert {item.sub_category for item in records} == {"candle"}
    history_calls = [item for item in calls if item[0].endswith("/v2/prices-history")]
    assert {item[1]["token_id"] for item in history_calls} == {"yes-token", "no-token"}
    assert all(item[1]["bucket_seconds"] == 3600 for item in history_calls)
    with repo.connection() as conn:
        rows = conn.execute(
            "SELECT outcome_uid, close, open, interval, batch_id FROM pm_candles ORDER BY outcome_uid"
        ).fetchall()
        assert len(rows) == 2
        assert all(row[2] is None for row in rows)
        assert {row[3] for row in rows} == {"1h"}
        assert {row[4] for row in rows} == {"poly-history"}
        run = conn.execute(
            "SELECT job, window_start, window_end, status FROM pm_ingestion_runs WHERE batch_id = 'poly-history'"
        ).fetchone()
        assert run[0] == "history"
        assert run[1] and run[2] and run[3] == "complete"

    collector.fetch(dict(params, batch_id="poly-history-replay"))
    with repo.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pm_candles").fetchone()[0] == 2


def test_polymarket_history_rejects_incomplete_cursor_coverage(tmp_path):
    def http_get(url, *, params, timeout):
        if url.endswith("/markets"):
            return _Response([POLYMARKET])
        return _Response(
            {
                "data": [{"t": int((RECEIVED - timedelta(hours=2)).timestamp()), "p": "0.55"}],
                "pagination": {"next_cursor": "unfinished"},
            }
        )

    collector = PolymarketCollector(
        {"request_budget": 1},
        repository=_repository(tmp_path),
        http_get=http_get,
        clock=lambda: RECEIVED,
    )
    with pytest.raises(ValueError, match="incomplete_history_window"):
        collector.fetch({"job": "history", "market_ids": ["559651"]})


def test_kalshi_history_selects_live_or_historical_by_cutoff(tmp_path):
    repo = _repository(tmp_path)
    archived = dict(
        KALSHI,
        ticker="KXOLD-26JAN01-T1",
        event_ticker="KXOLD-26JAN01",
        title="Archived fixture?",
        status="settled",
        settled_at="2026-11-01T00:00:00Z",
    )
    active = dict(KALSHI, series_ticker="KXBTC")
    calls = []

    def http_get(url, *, params, timeout):
        calls.append((url, params))
        if url.endswith("/markets"):
            return _Response({"markets": [active, archived], "cursor": ""})
        if url.endswith("/historical/cutoff"):
            return _Response({"market_settled_ts": "2026-11-30T00:00:00Z"})
        if "/candlesticks" in url:
            return _Response(
                {
                    "ticker": params.get("ticker", ""),
                    "candlesticks": [
                        {
                            "end_period_ts": int((RECEIVED - timedelta(hours=1)).timestamp()),
                            "price": {
                                "open_dollars": "0.50",
                                "low_dollars": "0.45",
                                "high_dollars": "0.60",
                                "close_dollars": "0.55",
                            },
                            "volume_fp": "12.50",
                        }
                    ],
                }
            )
        raise AssertionError(url)

    collector = KalshiCollector(repository=repo, http_get=http_get, clock=lambda: RECEIVED)
    records = collector.fetch(
        {
            "job": "history",
            "market_ids": [active["ticker"], archived["ticker"]],
            "batch_id": "kalshi-history",
        }
    )

    assert len(records) == 2
    assert all(item.sub_category == "candle" for item in records)
    urls = [url for url, _ in calls]
    assert any("/series/KXBTC/markets/KXBTC-26DEC31-T100000/candlesticks" in url for url in urls)
    assert any("/historical/markets/KXOLD-26JAN01-T1/candlesticks" in url for url in urls)
    candle_calls = [params for url, params in calls if "/candlesticks" in url]
    assert all(item["period_interval"] == 60 for item in candle_calls)
    with repo.connection() as conn:
        rows = conn.execute(
            "SELECT outcome_uid, close, volume, interval FROM pm_candles ORDER BY outcome_uid"
        ).fetchall()
        assert len(rows) == 2
        assert {row[0].rsplit(":", 1)[1] for row in rows} == {"yes"}
        assert {row[3] for row in rows} == {"1h"}
    for market_id in (active["ticker"], archived["ticker"]):
        points = repo.load_outcome_history(
            OutcomeHistoryQuery(
                outcome_uid=f"kalshi:{market_id}:yes",
                start=RECEIVED - timedelta(hours=24),
                end=RECEIVED,
                as_of=RECEIVED,
                interval="1h",
            )
        )
        assert len(points) == 1
        assert points[0].close == Decimal("0.55")
        assert points[0].volume == Decimal("12.50")


def test_polymarket_closed_market_emits_resolution(tmp_path):
    repo = _repository(tmp_path)
    resolved = {
        **POLYMARKET,
        "closed": True,
        "active": False,
        "acceptingOrders": False,
        "outcomePrices": '["1", "0"]',
        "closedTime": "2026-12-01T10:00:00Z",
    }
    collector = PolymarketCollector(
        repository=repo, http_get=lambda *a, **k: _Response([resolved]), clock=lambda: RECEIVED
    )
    records = collector.fetch({"market_ids": [POLYMARKET["id"]], "batch_id": "poly-resolved"})

    assert any(item.sub_category == "resolution" for item in records)
    resolutions = repo.load_resolutions(_resolution_query())
    assert len(resolutions) == 1
    assert resolutions[0].resolved_outcome_id == "yes-token"
    assert resolutions[0].resolved_outcome_label == "Yes"
    assert resolutions[0].resolution_status == "resolved"


def test_polymarket_unfinished_market_emits_no_resolution(tmp_path):
    repo = _repository(tmp_path)
    collector = PolymarketCollector(
        repository=repo, http_get=lambda *a, **k: _Response([POLYMARKET]), clock=lambda: RECEIVED
    )
    records = collector.fetch({"market_ids": [POLYMARKET["id"]], "batch_id": "poly-active"})

    assert all(item.sub_category != "resolution" for item in records)
    assert repo.load_resolutions(_resolution_query()) == []


def test_kalshi_settled_market_emits_resolution(tmp_path):
    repo = _repository(tmp_path)
    settled = {
        **KALSHI,
        "status": "settled",
        "result": "no",
        "settled_at": "2026-12-01T10:00:00Z",
    }
    collector = KalshiCollector(
        repository=repo,
        http_get=lambda *a, **k: _Response({"markets": [settled]}),
        clock=lambda: RECEIVED,
    )
    collector.fetch({"market_ids": [KALSHI["ticker"]], "batch_id": "kalshi-resolved"})

    resolutions = repo.load_resolutions(_resolution_query())
    assert len(resolutions) == 1
    assert resolutions[0].resolved_outcome_id == "no"
    assert resolutions[0].resolved_outcome_label == "No"


def _resolution_query():
    return ResolutionQuery(as_of=RECEIVED, venues=("polymarket", "kalshi"))


def test_watchlist_merges_runtime_file(tmp_path, monkeypatch):
    runtime = tmp_path / "watchlist.json"
    runtime.write_text(json.dumps({"polymarket": ["runtime-1", "runtime-1"]}), encoding="utf-8")
    monkeypatch.setenv("PREDICTION_WATCHLIST_PATH", str(runtime))
    collector = PolymarketCollector({"watchlist": {"market_ids": ["cfg-1"]}})

    assert collector._watchlist({}) == ["cfg-1", "runtime-1"]
    assert collector._watchlist({"market_ids": ["explicit-1"]}) == ["explicit-1", "runtime-1"]
