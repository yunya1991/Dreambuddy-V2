"""test_compare_event_sources.py — P0 覆盖对照纯函数。"""

from __future__ import annotations

from datetime import datetime, timezone

from tools.compare_event_sources import compare

_NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def _bus(*signals) -> dict:
    return {"generated_at": _NOW.isoformat(), "signals": list(signals)}


def _sig(source, symbol, direction, confidence) -> dict:
    return {"source": source, "symbol": symbol, "direction": direction, "confidence": confidence}


def test_no_overlap_fails_all_gates():
    bus = _bus(
        _sig("11-event-arbitrage", "GOOGL", "short", 1.0),
        _sig("11-event-arbitrage", "AMZN", "short", 0.9),
        _sig("29-event", "TSM", "long", 0.65),
    )
    record = compare(bus, {}, now=_NOW)
    assert record["overlap"] == []
    assert record["coverage_weighted"] == 0.0
    assert record["direction_agreement"] is None
    assert record["presence"] == 0.0
    assert record["symbol_count"] == 3
    assert record["gates"]["coverage"] is False
    assert record["gates"]["all"] is False
    assert record["source_29_origin"] == "bus"


def test_overlap_metrics_and_direction_agreement():
    bus = _bus(
        _sig("11-event-arbitrage", "GOOGL", "short", 0.9),
        _sig("29-event", "GOOGL", "short", 0.6),
        _sig("29-event", "AMZN", "long", 0.8),
    )
    record = compare(bus, {}, now=_NOW)
    assert record["overlap"] == ["GOOGL"]
    assert record["coverage_weighted"] == round(0.6 / 0.9, 4)
    assert record["direction_agreement"] == 1.0
    assert record["presence"] == 1.0
    assert record["symbol_count"] == 2
    assert record["gates"]["direction"] is True
    assert record["gates"]["presence"] is True
    # P1：两条 29 信号都缺 event_signal.v1 payload → 计入 samples 但 schema_mismatch。
    assert record["schema"]["samples"] == 2
    assert record["schema"]["admitted"] == 0
    assert record["schema"]["reasons"]["schema_mismatch"] == 2


def test_veto_state_is_fallback_when_bus_has_no_29():
    bus = _bus(_sig("11-event-arbitrage", "GOOGL", "short", 0.9))
    veto = {
        "updated_at": _NOW.isoformat(),
        "symbol_targets": [{"symbol": "GOOGL", "direction": "short", "strength": 0.95}],
    }
    record = compare(bus, veto, now=_NOW)
    assert record["source_29_origin"] == "veto_state"
    assert record["overlap"] == ["GOOGL"]
    assert record["coverage_weighted"] == round(0.95 / 0.9, 4)


def test_direction_conflict_is_counted_as_disagreement():
    bus = _bus(
        _sig("11-event-arbitrage", "GOOGL", "short", 0.9),
        _sig("29-event", "GOOGL", "long", 0.6),
    )
    record = compare(bus, {}, now=_NOW)
    assert record["direction_agreement"] == 0.0
    assert record["gates"]["direction"] is False
