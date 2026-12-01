# -*- coding: utf-8 -*-
"""预测市场热点联想：19 高置信映射、54 排序去重与 FAIL-OPEN。"""

from __future__ import annotations

import os
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

_MODULE_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_DAL_ROOT = os.path.join(_MODULE_ROOT, "..", "19-数据访问层")
for _path in (_MODULE_ROOT, _DAL_ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from l1agg.prediction_market import PredictionMarketProvider  # noqa: E402

from dreambuddy_dal.models.prediction_market import (  # noqa: E402
    MarketSearchItem,
    MarketSearchResult,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _item(market_id: str, *, reasons=(), flags=()) -> MarketSearchItem:
    return MarketSearchItem(
        market_uid=f"polymarket:{market_id}",
        outcome_uid=f"polymarket:{market_id}:yes",
        venue="polymarket",
        event_title=f"Event {market_id}",
        market_question=f"Question {market_id}",
        outcome_label="Yes",
        implied_probability=Decimal("0.62"),
        bid=Decimal("0.61"),
        ask=Decimal("0.63"),
        last=Decimal("0.62"),
        quote_ts=T0,
        close_time=T0 + timedelta(days=2),
        quality_flags=tuple(flags),
        match_reasons=tuple(reasons),
        source_url=f"https://polymarket.com/event/{market_id}",
    )


class _Service:
    def __init__(self, items=(), *, error=False):
        self.items = tuple(items)
        self.error = error
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        if self.error:
            raise RuntimeError("19 unavailable")
        reasons = tuple(
            f"{kind}:{value}"
            for kind, value in (
                ("topic", query.topic),
                ("symbol", query.symbol),
                ("entity", query.entity),
                ("standard_event", query.standard_event),
            )
            if value
        )
        return MarketSearchResult(
            items=tuple(replace(item, match_reasons=reasons) for item in self.items),
            as_of=T0,
            query_id="fixture-query",
        )


def test_symbol_association_returns_at_most_three_public_19_items():
    service = _Service([_item(name) for name in ("a", "b", "c", "d")])
    provider = PredictionMarketProvider(service)

    items = provider.associate(intent="event_listing", symbol="BTC", as_of=T0)

    assert 0 < len(items) <= 3
    assert len(service.queries) == 1
    query = service.queries[0]
    assert query.symbol == "BTC"
    assert query.q is None
    assert query.as_of == T0
    assert all(item["implied_probability"] == pytest.approx(0.62) for item in items)
    assert all(item["association_id"] and item["evidence_ref"] for item in items)


def test_standard_event_and_topic_are_independent_high_confidence_filters():
    service = _Service([_item("fed")])
    provider = PredictionMarketProvider(service)

    items = provider.associate(
        intent="event_analysis",
        topic="rates_policy",
        standard_event="FOMC",
        as_of=T0,
    )

    assert [(query.topic, query.standard_event) for query in service.queries] == [
        ("rates_policy", None),
        (None, "FOMC"),
    ]
    assert len(items) == 1
    assert set(items[0]["match_reasons"]) == {
        "topic:rates_policy",
        "standard_event:FOMC",
    }


def test_association_uses_existing_session_deduplication():
    service = _Service([_item("a"), _item("b")])
    provider = PredictionMarketProvider(service)

    items = provider.associate(
        intent="event_listing",
        symbol="BTC",
        as_of=T0,
        asked=[("prediction_market_detail", "polymarket:a")],
    )

    assert [item["market_uid"] for item in items] == ["polymarket:b"]


@pytest.mark.parametrize("intent", ["price_query", "technical_indicator", "risk_control"])
def test_non_event_context_never_queries_19(intent):
    service = _Service([_item("a")], error=True)
    provider = PredictionMarketProvider(service)

    assert provider.associate(intent=intent, symbol="BTC", as_of=T0) == []
    assert service.queries == []


def test_no_match_or_19_failure_omits_association():
    assert (
        PredictionMarketProvider(_Service()).associate(
            intent="event_listing", symbol="BTC", as_of=T0
        )
        == []
    )
    assert (
        PredictionMarketProvider(_Service(error=True)).associate(
            intent="event_listing", symbol="BTC", as_of=T0
        )
        == []
    )


def test_unqualified_quote_is_not_attached():
    service = _Service(
        [
            _item("stale", flags=("stale_quote",)),
            _item("wide", flags=("wide_spread",)),
            _item("ok"),
        ]
    )

    items = PredictionMarketProvider(service).associate(
        intent="event_listing", symbol="BTC", as_of=T0
    )

    assert [item["market_uid"] for item in items] == ["polymarket:ok"]


class _ShadowService(_Service):
    def __init__(self, item, *, with_history=True):
        super().__init__([item])
        self.with_history = with_history

    def detail(self, market_uid, *, as_of=None):
        quote = SimpleNamespace(
            mid=Decimal("0.62"),
            bid=Decimal("0.61"),
            ask=Decimal("0.63"),
            spread=Decimal("0.02"),
            price_basis="two_sided_mid",
            source_ts=T0,
            received_at=T0,
            available_at=T0,
            quality_flags=(),
            missing_fields=(),
        )
        outcome = SimpleNamespace(outcome_uid=f"{market_uid}:yes", quote=quote)
        links = tuple(
            SimpleNamespace(
                target_type=kind, target_id=value, confidence=Decimal("0.95"), status="active"
            )
            for kind, value in (
                ("standard_event", "FOMC"),
                ("topic", "rates_policy"),
                ("symbol", "BTC"),
            )
        )
        return SimpleNamespace(
            market_uid=market_uid,
            venue="polymarket",
            question="Will BTC go up today?",
            outcomes=(outcome,),
            snapshot=SimpleNamespace(
                volume_24h=Decimal("1000"),
                open_interest=Decimal("50"),
                liquidity=Decimal("20"),
                quality_flags=(),
                missing_fields=(),
            ),
            links=links,
        )

    def history(self, query):
        hours = int((T0 - query.end).total_seconds() // 3600)
        value = {1: Decimal("0.60"), 24: Decimal("0.55")}.get(hours)
        points = ()
        if self.with_history and value is not None:
            points = (
                SimpleNamespace(
                    mid=value,
                    close=None,
                    is_complete=True,
                    source_ts=query.end,
                    available_at=query.end,
                ),
            )
        return SimpleNamespace(points=points)


def test_shadow_evidence_has_pit_quality_deltas_and_self_reference():
    service = _ShadowService(_item("btc-up"))

    items = PredictionMarketProvider(service).shadow(
        intent="event_analysis", symbol="BTC", standard_event="FOMC", as_of=T0
    )

    assert len(items) == 1
    item = items[0]
    assert item["evidence_id"].startswith("EV-PM-")
    assert item["capability_id"] == "prediction_market"
    assert item["method_id"] == "pm_shadow_v1"
    assert item["value"] == pytest.approx(0.62)
    assert item["implied_probability"] == pytest.approx(0.62)
    assert item["price_basis"] == "two_sided_mid"
    assert item["delta_1h"] == pytest.approx(0.02)
    assert item["delta_24h"] == pytest.approx(0.07)
    assert item["volume_24h"] == 1000
    assert item["open_interest"] == 50
    assert item["liquidity"] == 20
    assert item["spread"] == pytest.approx(0.02)
    assert item["quote_age_s"] == 0
    assert item["source_ts"] == "2026-12-01T12:00:00Z"
    assert item["available_at"] == "2026-12-01T12:00:00Z"
    assert item["as_of"] == "2026-12-01T12:00:00Z"
    assert item["standard_event_id"] == "FOMC"
    assert item["topics"] == ["rates_policy"]
    assert item["symbols"] == ["BTC"]
    assert item["sample_n"] == 3
    assert item["source_count"] == 1
    assert item["shadow_only"] is True
    assert item["eligible_for_stat"] is False
    assert "self_reference" in item["quality_flags"]


def test_shadow_missing_history_is_none_with_explicit_reasons():
    service = _ShadowService(_item("btc-up"), with_history=False)

    item = PredictionMarketProvider(service).shadow(
        intent="event_analysis", symbol="BTC", as_of=T0
    )[0]

    assert item["delta_1h"] is None
    assert item["delta_24h"] is None
    assert {"missing_1h_baseline", "missing_24h_baseline"} <= set(item["quality_flags"])
    assert {"delta_1h", "delta_24h"} <= set(item["missing_fields"])
    assert item["sample_n"] == 1
    assert item["degraded"] is True


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
