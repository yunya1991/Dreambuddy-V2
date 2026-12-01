"""R0-06: bus_reader 测试（42 bus_state → evidence）。"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from adapters.bus_reader import load_evidences, load_source_health, to_evidence


def test_signal_maps_to_evidence():
    signal = {
        "signal_id": "sig_11-bdsm_BTC_20261108",
        "source": "11-bdsm",
        "ts": "2026-11-08T00:00:00Z",
        "symbol": "BTC-USDT-SWAP",
        "direction": "long",
        "confidence": 0.7,
        "horizon": "days",
        "risk_exposure_hint": 0.2,
        "expires_at": "2026-11-09T00:00:00Z",
        "payload": {"direction_constraint": "long", "dimension_hint": "C6"},
        "shadow": False,
    }
    evidence = to_evidence(signal)
    assert evidence["source"] == "11-bdsm"
    assert evidence["provenance"] == "42-bus"
    assert evidence["dimension_hint"] == "C6"
    assert evidence["granularity"] == "per_symbol"


def test_load_evidences_from_file(tmp_path):
    bus = {
        "bus_id": "bus_test",
        "generated_at": "2026-11-08T00:00:00Z",
        "signal_count": 1,
        "sources": ["11-bdsm"],
        "signals": [
            {
                "signal_id": "s1",
                "source": "11-bdsm",
                "ts": "2026-11-08T00:00:00Z",
                "symbol": "ETH-USDT-SWAP",
                "direction": "long",
                "confidence": 0.6,
                "horizon": "days",
                "expires_at": "2026-11-09T00:00:00Z",
                "payload": {},
            }
        ],
    }
    path = tmp_path / "bus_state.json"
    path.write_text(json.dumps(bus), encoding="utf-8")
    evidences = load_evidences(str(path))
    assert len(evidences) == 1
    assert evidences[0]["symbol"] == "ETH-USDT-SWAP"
    assert evidences[0]["provenance"] == "42-bus"


def test_missing_file_returns_empty(tmp_path):
    assert load_evidences(str(tmp_path / "nope.json")) == []


def _signal(source: str) -> dict:
    return {
        "signal_id": "s_{}".format(source),
        "source": source,
        "ts": "2026-12-01T16:05:00Z",
        "symbol": "BTC-USDT-SWAP",
        "direction": "long",
        "confidence": 0.7,
        "horizon": "hours",
        "expires_at": "2026-12-02T16:05:00Z",
        "payload": {},
    }


def test_source_health_snapshot(tmp_path):
    bus = {
        "generated_at": "2026-12-01T16:05:00Z",
        "signal_count": 3,
        "sources": ["bdsm", "11-bcrm-tactical", "29-event"],
        "signals": [
            _signal("bdsm"),
            _signal("11-bcrm-tactical"),
            _signal("29-event"),
        ],
    }
    metrics = {
        "generated_at": "2026-12-01T16:05:00Z",
        "source_counts": {"bdsm": 1, "11-bcrm-tactical": 1, "29-event": 1},
        "alert": {"empty_bus": False},
    }
    bus_path = tmp_path / "bus_state.json"
    metrics_path = tmp_path / "metrics.json"
    bus_path.write_text(json.dumps(bus), encoding="utf-8")
    metrics_path.write_text(json.dumps(metrics), encoding="utf-8")

    health = load_source_health(
        str(bus_path), str(metrics_path), now=datetime(2026, 12, 1, 16, 10, tzinfo=timezone.utc)
    )
    assert health["signal_count"] == 3
    assert health["bus_stale"] is False
    assert health["bus_age_hours"] == 0.083
    assert "11-bdsm" in health["present_sources"], "别名 bdsm 必须归一为 11-bdsm"
    assert "11-washout" in health["missing_sources"]
    assert "11-event-arbitrage" in health["missing_sources"]
    assert health["unmapped_sources"] == []
    assert health["empty_bus"] is False


def test_source_health_missing_files_fail_open(tmp_path):
    health = load_source_health(
        str(tmp_path / "nope_bus.json"), str(tmp_path / "nope_metrics.json")
    )
    assert health["signal_count"] == 0
    assert health["empty_bus"] is True
    assert health["bus_stale"] is True
    assert health["missing_sources"], "缺失源必须显式列出"


def test_source_health_detects_stale_and_unmapped(tmp_path):
    bus = {
        "generated_at": "2026-11-30T00:00:00Z",
        "sources": ["11-washout_entry"],
        "signals": [_signal("11-washout_entry")],
    }
    bus_path = tmp_path / "bus_state.json"
    bus_path.write_text(json.dumps(bus), encoding="utf-8")

    health = load_source_health(
        str(bus_path),
        str(tmp_path / "no_metrics.json"),
        max_age_hours=4,
        now=datetime(2026, 12, 1, 16, 0, tzinfo=timezone.utc),
    )
    assert health["bus_stale"] is True
    assert health["empty_bus"] is False, "metrics 缺失时应按 signal_count 退化判断"
    assert health["unmapped_sources"] == ["11-washout_entry"]
