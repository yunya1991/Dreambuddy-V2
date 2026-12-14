"""Kote Charts 链上指标采集器测试（全部使用注入响应，不访问网络/数据库）。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from data_center.core.contract import validate_record

_MODULE_PATH = (
    Path(__file__).resolve().parents[2]
    / "data_center"
    / "collectors"
    / "chain"
    / "kote_onchain_collector.py"
)
_SPEC = importlib.util.spec_from_file_location("kote_onchain_collector_under_test", _MODULE_PATH)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_SPEC.loader.exec_module(_MODULE)

Collector = _MODULE.KoteOnchainCollector
DEFAULT_CHART_IDS = _MODULE.DEFAULT_CHART_IDS


@pytest.fixture(autouse=True)
def _no_coinmetrics_network(monkeypatch):
    monkeypatch.setattr(_MODULE, "fetch_sply_cur_daily", lambda *a, **k: {})


def _payload(rows: list[dict], *, success: bool = True) -> dict:
    return {"success": success, "data": {"series": rows}}


def _entries(record) -> dict[str, dict]:
    return {entry["name"]: entry for entry in record.timeseries}


def _get_json_for(payload_by_chart: dict[str, dict], calls: list | None = None):
    def get_json(url, params, headers):
        if calls is not None:
            calls.append({"url": url, "params": dict(params), "headers": dict(headers)})
        chart_id = url.rstrip("/").rsplit("/", 1)[-1]
        payload = payload_by_chart[chart_id]
        if isinstance(payload, Exception):
            raise payload
        return payload

    return get_json


def test_missing_api_key_uses_anonymous_mcp(monkeypatch):
    monkeypatch.delenv("KOTE_API_KEY", raising=False)
    calls: list = []
    mcp_result = {
        "content": [
            {
                "type": "text",
                "text": ('{"series":[{"t":"2026-01-01","sopr":1.01}],' '"asOf":"2026-01-01"}'),
            }
        ]
    }

    def get_json(url, params, headers):
        calls.append({"url": url, "params": dict(params), "headers": dict(headers)})
        return {"result": mcp_result}

    collector = Collector(get_json=get_json)

    assert collector.is_available() is True
    records = collector.fetch({"chart_ids": ["sopr"]})
    assert _entries(records[0])["sopr"]["series"][0]["v"] == 1.01
    assert len(calls) == 1
    assert calls[0]["url"] == "https://kotecharts.com/api/v1/mcp"
    assert calls[0]["headers"]["Accept"] == "application/json, text/event-stream"
    assert "X-API-Key" not in calls[0]["headers"]
    assert calls[0]["params"]["method"] == "tools/call"
    assert calls[0]["params"]["params"]["name"] == "get_chart"
    assert calls[0]["params"]["params"]["arguments"]["id"] == "sopr"
    assert records[0].raw["request"]["transport"] == "mcp_anonymous"


def test_mcp_jsonrpc_error_fails_only_that_chart(monkeypatch):
    monkeypatch.delenv("KOTE_API_KEY", raising=False)

    def get_json(url, params, headers):
        if params["params"]["arguments"]["id"] == "sopr":
            return {"error": {"code": -32602, "message": "unknown chart"}}
        return {
            "result": {
                "content": [
                    {"type": "text", "text": '{"series":[{"t":"2026-01-01","sthNupl":0.1}]}'}
                ]
            }
        }

    collector = Collector(get_json=get_json)
    records = collector.fetch({"chart_ids": ["sopr", "sth-nupl"]})

    assert len(records) == 1
    assert "sth_nupl" in _entries(records[0])
    assert "sopr" not in _entries(records[0])


def test_config_and_params_api_key_enable_requests(monkeypatch):
    monkeypatch.delenv("KOTE_API_KEY", raising=False)
    calls: list = []
    get_json = _get_json_for({"sopr": _payload([{"t": "2026-01-01", "sopr": 1.01}])}, calls)

    configured = Collector(config={"api_key": "config-secret"}, get_json=get_json)
    assert configured.is_available() is True
    records = configured.fetch({"chart_ids": ["sopr"]})
    assert records[0].source == "kote"
    assert calls[-1]["headers"]["X-API-Key"] == "config-secret"

    param_collector = Collector(get_json=get_json)
    assert param_collector.is_available() is True
    assert param_collector.is_available({"api_key": "param-secret"}) is True
    param_collector.fetch({"api_key": "param-secret", "chart_ids": ["sopr"]})
    assert calls[-1]["headers"]["X-API-Key"] == "param-secret"


def test_request_shape_and_small_raw_metadata(monkeypatch):
    monkeypatch.setenv("KOTE_API_KEY", "env-secret")
    calls: list = []
    rows = [{"t": "2026-01-02", "sopr": 1.02, "large_unmapped": "x" * 10000}]
    get_json = _get_json_for({"sopr": _payload(rows)}, calls)

    records = Collector(get_json=get_json).fetch(
        {"chart_ids": "sopr", "from": "2026-01-01", "to": "2026-01-02"}
    )

    assert len(records) == 1
    record = records[0]
    validate_record(record)
    assert record.category == "chain"
    assert record.sub_category == "kote_onchain"
    assert record.metrics == {}
    assert record.events == []
    assert record.timestamp.endswith("+00:00")

    call = calls[0]
    assert call["url"] == "https://kotecharts.com/api/v1/public/charts/sopr"
    assert call["params"] == {
        "granularity": "day",
        "from": "2026-01-01",
        "to": "2026-01-02",
        "includePartial": "false",
    }
    assert call["headers"]["X-API-Key"] == "env-secret"

    assert record.raw["methodology"] == "UTXO age <155d / >=155d; not Glassnode entity cohort"
    assert record.raw["license_note"] == (
        "Kote Charts non-commercial with attribution; commercial use requires permission"
    )
    assert "attribution" in record.raw
    assert record.raw["request"]["from"] == "2026-01-01"
    assert record.raw["request"]["to"] == "2026-01-02"
    assert "data" not in record.raw
    assert "series" not in record.raw
    assert "large_unmapped" not in str(record.raw)


@pytest.mark.parametrize(
    ("chart_id", "field", "metric_name", "value"),
    [
        ("lth-supply", "sthSupplyBtc", "sth_supply_btc", 123.5),
        ("lth-supply", "lthSupplyBtc", "lth_supply_btc", 456.5),
        ("sth-mvrv", "sthRealizedPriceUsd", "sth_realized_price_usd", 32100.25),
        ("sth-mvrv", "sthMvrv", "sth_mvrv", 1.23),
        ("sth-nupl", "sthNupl", "sth_nupl", 0.22),
        ("exchange-inflow-cdd", "exInCddDays", "exchange_inflow_cdd_btc_days", 987.0),
        ("binary-cdd", "binaryCdd", "binary_cdd", 1.0),
        ("binary-cdd", "saCdd", "supply_adjusted_cdd", 0.002),
        ("binary-cdd", "saCddAvg", "supply_adjusted_cdd_avg", 0.003),
        ("sopr", "sopr", "sopr", 1.01),
        ("stxo-og-5y", "stxoOgBtc", "stxo_og_5y_btc", 77.0),
    ],
)
def test_chart_field_mapping(chart_id, field, metric_name, value):
    payload = _payload([{"t": "2026-02-03", field: value}])
    collector = Collector(get_json=_get_json_for({chart_id: payload}))

    records = collector.fetch({"api_key": "k", "chart_ids": [chart_id]})

    entries = _entries(records[0])
    assert metric_name in entries
    entry = entries[metric_name]
    assert entry["series"] == [{"ts": "2026-02-03T00:00:00+00:00", "v": value, "backfill": False}]
    assert "target_sub_category" not in entry


def test_sell_side_risk_maps_all_five_camel_case_fields():
    row = {
        "t": "2026-02-03",
        "sellSideRiskPct": 11.0,
        "sellSideRiskSma7Pct": 12.0,
        "sellSideRiskSma30Pct": 13.0,
        "sthSellSideRiskSma30Pct": 14.0,
        "lthSellSideRiskSma30Pct": 15.0,
    }
    collector = Collector(get_json=_get_json_for({"sell-side-risk-ratio": _payload([row])}))

    entries = _entries(collector.fetch({"api_key": "k", "chart_ids": ["sell-side-risk-ratio"]})[0])

    expected = {
        "sell_side_risk_pct": 11.0,
        "sell_side_risk_sma7_pct": 12.0,
        "sell_side_risk_sma30_pct": 13.0,
        "sth_sell_side_risk_sma30_pct": 14.0,
        "lth_sell_side_risk_sma30_pct": 15.0,
    }
    for name, value in expected.items():
        assert entries[name]["series"][0]["v"] == value


def test_invalid_values_are_skipped_and_backfill_is_per_metric_latest():
    rows = [
        {"t": "2026-01-01", "sopr": 1.0},
        {"t": "2026-01-02", "sopr": None},
        {"t": "2026-01-03", "sopr": "NaN"},
        {"t": "2026-01-04", "sopr": 1.1},
    ]
    collector = Collector(get_json=_get_json_for({"sopr": _payload(rows)}))

    entry = _entries(collector.fetch({"api_key": "k", "chart_ids": ["sopr"]})[0])["sopr"]

    assert [point["v"] for point in entry["series"]] == [1.0, 1.1]
    assert [point["backfill"] for point in entry["series"]] == [True, False]


def test_sth_supply_pct_uses_same_day_splycur_and_skips_missing_or_nonpositive_denominator(
    monkeypatch,
):
    rows = [
        {"t": "2026-01-01", "sthSupplyBtc": 250.0, "lthSupplyBtc": 750.0},
        {"t": "2026-01-02", "sthSupplyBtc": 300.0, "lthSupplyBtc": 700.0},
        {"t": "2026-01-03", "sthSupplyBtc": 400.0, "lthSupplyBtc": 600.0},
        {"t": "2026-01-04", "sthSupplyBtc": 500.0, "lthSupplyBtc": 500.0},
        {"t": "2026-01-05", "sthSupplyBtc": 600.0, "lthSupplyBtc": 400.0},
    ]
    sply = {
        "2026-01-01": 1000.0,
        "2026-01-02": 0.0,
        "2026-01-04": 2000.0,
        "2026-01-05": float("nan"),
    }
    requested: list[dict] = []

    def sply_fetcher(params, **_kwargs):
        requested.append(dict(params))
        return sply

    monkeypatch.setattr(_MODULE, "fetch_sply_cur_daily", sply_fetcher)
    collector = Collector(get_json=_get_json_for({"lth-supply": _payload(rows)}))

    record = collector.fetch(
        {
            "api_key": "k",
            "chart_ids": ["lth-supply"],
            "from": "2026-01-01",
            "to": "2026-01-05",
        }
    )[0]
    entries = _entries(record)

    pct = entries["short_term_holder_supply_pct"]
    assert pct["target_sub_category"] == "utxo_age_distribution"
    assert [(point["ts"][:10], point["v"]) for point in pct["series"]] == [
        ("2026-01-01", 25.0),
        ("2026-01-04", 25.0),
    ]
    assert entries["sth_supply_btc"].get("target_sub_category") is None
    assert entries["lth_supply_btc"]["series"][0]["v"] == 750.0
    assert requested and requested[0]["from"] == "2026-01-01"
    assert requested[0]["to"] == "2026-01-05"


def test_non_finite_sth_pct_is_skipped(monkeypatch):
    monkeypatch.setattr(
        _MODULE,
        "fetch_sply_cur_daily",
        lambda *a, **k: {"2026-01-01": 1e-308},
    )
    payload = _payload([{"t": "2026-01-01", "sthSupplyBtc": 1e308}])
    collector = Collector(get_json=_get_json_for({"lth-supply": payload}))

    record = collector.fetch({"api_key": "k", "chart_ids": ["lth-supply"]})[0]

    assert "short_term_holder_supply_pct" not in _entries(record)


def test_missing_splycur_skips_only_pct(monkeypatch):
    monkeypatch.setattr(_MODULE, "fetch_sply_cur_daily", lambda *a, **k: {})
    payload = _payload([{"t": "2026-01-01", "sthSupplyBtc": 250.0}])
    collector = Collector(get_json=_get_json_for({"lth-supply": payload}))

    entries = _entries(collector.fetch({"api_key": "k", "chart_ids": ["lth-supply"]})[0])

    assert "sth_supply_btc" in entries
    assert "short_term_holder_supply_pct" not in entries


def test_envelope_failure_and_http_error_fail_open():
    bad_envelope = Collector(get_json=_get_json_for({"sopr": _payload([], success=False)}))
    assert bad_envelope.fetch({"api_key": "k", "chart_ids": ["sopr"]}) == []

    http_error = Collector(get_json=_get_json_for({"sopr": RuntimeError("HTTP 500")}))
    assert http_error.fetch({"api_key": "k", "chart_ids": ["sopr"]}) == []


def test_sleeps_between_chart_requests(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(_MODULE.time, "sleep", sleeps.append)
    payloads = {
        "sopr": _payload([{"t": "2026-01-01", "sopr": 1.0}]),
        "sth-nupl": _payload([{"t": "2026-01-01", "sthNupl": 0.1}]),
    }
    collector = Collector(get_json=_get_json_for(payloads))

    collector.fetch({"api_key": "k", "chart_ids": ["sopr", "sth-nupl"]})

    assert sleeps == [0.4]


def test_default_chart_ids_cover_required_eight_charts():
    assert tuple(DEFAULT_CHART_IDS) == (
        "lth-supply",
        "sth-mvrv",
        "sth-nupl",
        "exchange-inflow-cdd",
        "binary-cdd",
        "sell-side-risk-ratio",
        "sopr",
        "stxo-og-5y",
    )
