"""CoinMetrics 交易所流入/流出与供给时序采集器测试。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from data_center.core.contract import validate_record
from data_center.core.errors import RateLimitError

_MODULE_PATH = (
    Path(__file__).resolve().parents[2]
    / "data_center"
    / "collectors"
    / "chain"
    / "coinmetrics_exchange_collector.py"
)
_SPEC = importlib.util.spec_from_file_location(
    "coinmetrics_exchange_collector_under_test", _MODULE_PATH
)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_SPEC.loader.exec_module(_MODULE)

Collector = _MODULE.CoinMetricsExchangeCollector
METRIC_NAMES = _MODULE.METRIC_NAMES


def _row(ts: str, **values) -> dict:
    return {"time": ts, **values}


def _entries(record) -> dict[str, dict]:
    return {entry["name"]: entry for entry in record.timeseries}


def _values(entry: dict) -> list[float]:
    return [point["v"] for point in entry["series"]]


def test_parse_flows_derives_signed_netflow_and_marks_only_latest_open():
    rows = [
        _row(
            "2026-01-01T00:00:00Z",
            FlowInExNtv="100",
            FlowOutExNtv="40",
            SplyCur="1000",
        ),
        _row(
            "2026-01-02T00:00:00Z",
            FlowInExNtv=120.0,
            FlowOutExNtv=50.0,
            SplyCur=1001.0,
        ),
        _row(
            "2026-01-03T00:00:00Z",
            FlowInExNtv=None,
            FlowOutExNtv="not-a-number",
            SplyCur=float("nan"),
            FlowInExUSD=float("inf"),
            FlowOutExUSD=None,
        ),
    ]

    def get_json(_url, _params):
        return {"data": rows}

    records = Collector(get_json=get_json).fetch({})

    assert len(records) == 1
    record = records[0]
    assert record.source == "coinmetrics"
    assert record.category == "chain"
    assert record.sub_category == "coinmetrics_exchange"
    assert record.timestamp.endswith("+00:00")
    assert record.events == []
    validate_record(record)

    entries = _entries(record)
    assert _values(entries["FlowInExNtv"]) == [100.0, 120.0]
    assert _values(entries["FlowOutExNtv"]) == [40.0, 50.0]
    assert _values(entries["exchange_netflow_btc"]) == [60.0, 70.0]
    assert _values(entries["SplyCur"]) == [1000.0, 1001.0]

    for name in ("FlowInExNtv", "FlowOutExNtv", "exchange_netflow_btc", "SplyCur"):
        series = entries[name]["series"]
        assert [point["backfill"] for point in series] == [True, False]
        assert all(point["ts"].endswith("+00:00") for point in series)

    assert "FlowInExUSD" not in entries
    assert "FlowOutExUSD" not in entries
    assert all(point["v"] != 0 for entry in record.timeseries for point in entry["series"])
    assert record.raw["request"]["assets"] == "btc"
    assert "data" not in record.raw


def test_usd_netflow_requires_both_values_on_same_day():
    rows = [
        _row("2026-01-01T00:00:00Z", FlowInExUSD=100.0, FlowOutExUSD=40.0),
        _row("2026-01-02T00:00:00Z", FlowInExUSD=200.0, FlowOutExUSD=None),
        _row("2026-01-03T00:00:00Z", FlowInExUSD=None, FlowOutExUSD=80.0),
        _row("2026-01-04T00:00:00Z", FlowInExUSD=300.0, FlowOutExUSD=120.0),
    ]

    records = Collector(get_json=lambda *_: {"data": rows}).fetch({})

    entry = _entries(records[0])["exchange_netflow_usd"]
    assert _values(entry) == [60.0, 180.0]
    assert [point["ts"][:10] for point in entry["series"]] == ["2026-01-01", "2026-01-04"]


def test_pagination_uses_next_page_token_and_requests_all_metrics():
    calls: list[tuple[str, dict]] = []

    def get_json(url, params):
        calls.append((url, dict(params)))
        if "next_page_token" not in params:
            return {
                "data": [_row("2026-01-01T00:00:00Z", SplyCur=10.0)],
                "next_page_token": "cursor-1",
            }
        return {"data": [_row("2026-01-02T00:00:00Z", SplyCur=11.0)]}

    records = Collector(get_json=get_json).fetch(
        {"start_time": "2026-01-01", "end_time": "2026-01-02"}
    )

    assert len(calls) == 2
    first_params = calls[0][1]
    assert first_params["assets"] == "btc"
    assert first_params["frequency"] == "1d"
    assert first_params["page_size"] == 10000
    assert first_params["metrics"] == ",".join(METRIC_NAMES)
    assert first_params["start_time"].startswith("2026-01-01")
    assert first_params["end_time"].startswith("2026-01-02")
    assert calls[1][1]["next_page_token"] == "cursor-1"

    series = _entries(records[0])["SplyCur"]["series"]
    assert [point["v"] for point in series] == [10.0, 11.0]


def test_non_finite_derived_netflow_is_skipped():
    rows = [
        _row(
            "2026-01-01T00:00:00Z",
            FlowInExNtv=1e308,
            FlowOutExNtv=-1e308,
        )
    ]

    records = Collector(get_json=lambda *_: {"data": rows}).fetch({})

    entries = _entries(records[0])
    assert "FlowInExNtv" in entries
    assert "exchange_netflow_btc" not in entries


def test_request_window_uses_coinmetrics_supported_naive_utc_format():
    calls: list[dict] = []

    def get_json(_url, params):
        calls.append(dict(params))
        return {"data": []}

    Collector(get_json=get_json).fetch(
        {"start_time": "2026-01-01T00:00:00Z", "end_time": "2026-01-02T00:00:00Z"}
    )

    assert calls
    assert calls[0]["start_time"] == "2026-01-01T00:00:00"
    assert calls[0]["end_time"] == "2026-01-02T00:00:00"
    for key in ("start_time", "end_time"):
        value = calls[0][key]
        assert "+00:00" not in value and not value.endswith("Z")


def test_http_failure_fails_open(caplog):
    caplog.set_level("WARNING")

    def get_json(_url, _params):
        raise RuntimeError("HTTP 500")

    assert Collector(get_json=get_json).fetch({}) == []
    assert "CoinMetrics fetch failed" in caplog.text


def test_429_uses_rate_limit_error():
    def get_json(_url, _params):
        raise RateLimitError("429")

    with pytest.raises(RateLimitError):
        Collector(get_json=get_json).fetch({})
