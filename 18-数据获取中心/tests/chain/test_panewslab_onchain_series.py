"""PANews 链上历史点转换测试：全部 monkeypatch `_get`，不访问网络或数据库。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_MODULE_PATH = (
    Path(__file__).resolve().parents[2]
    / "data_center"
    / "collectors"
    / "chain"
    / "panewslab_collector.py"
)
_SPEC = importlib.util.spec_from_file_location("panewslab_collector_under_test", _MODULE_PATH)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_SPEC.loader.exec_module(_MODULE)

Collector = _MODULE.PanewslabCollector


def _collector_with_get(monkeypatch, get_json):
    collector = Collector()
    monkeypatch.setattr(collector, "_get", get_json)
    return collector


def _entries(record) -> dict[str, dict]:
    return {entry["name"]: entry for entry in record.timeseries}


def _bottom_payload(items: list[dict]) -> dict:
    return {
        "asOf": "2026-12-14T00:00:00Z",
        "source": "test",
        "summary": {},
        "items": items,
    }


def _mock_cycle_get(monkeypatch, items: list[dict]):
    bottom = _bottom_payload(items)

    def get(url, **_kwargs):
        if "/api/features/bottom-signals" in url:
            return bottom
        return {}

    return _collector_with_get(monkeypatch, get)


def test_cycle_adds_profit_supply_history_with_target_subcategory_and_latest_flag(monkeypatch):
    items = [
        {
            "slug": "profit-supply",
            "value": 64.2,
            "hit": False,
            "series": [
                {"timestamp": "2026-12-10T00:00:00Z", "value": 63.1},
                {"timestamp": "2026-12-12T00:00:00Z", "value": 64.2},
                {"timestamp": "2026-12-11T00:00:00Z", "value": 63.8},
            ],
        }
    ]
    record = _mock_cycle_get(monkeypatch, items)._fetch_cycle()

    entry = _entries(record)["profit_supply_pct"]
    assert entry["target_sub_category"] == "utxo_age_distribution"
    assert [point["ts"] for point in entry["series"]] == [
        "2026-12-10T00:00:00Z",
        "2026-12-12T00:00:00Z",
        "2026-12-11T00:00:00Z",
    ]
    assert [point["v"] for point in entry["series"]] == [63.1, 64.2, 63.8]
    assert [point["backfill"] for point in entry["series"]] == [True, False, True]
    assert all(set(point) == {"ts", "v", "backfill"} for point in entry["series"])
    assert record.metrics["bottom_profit-supply_value"] == 64.2


@pytest.mark.parametrize(
    "items",
    [
        [],
        [{"slug": "profit-supply", "series": []}],
        [
            {
                "slug": "another-signal",
                "series": [{"timestamp": "2026-12-12T00:00:00Z", "value": 1}],
            }
        ],
    ],
)
def test_cycle_omits_profit_supply_entry_without_matching_series(monkeypatch, items):
    record = _mock_cycle_get(monkeypatch, items)._fetch_cycle()

    assert "profit_supply_pct" not in _entries(record)


def test_cycle_profit_supply_history_skips_missing_bool_nan_and_invalid_timestamps(monkeypatch):
    items = [
        {
            "slug": "profit-supply",
            "value": 65.0,
            "series": [
                {"timestamp": "2026-12-10T00:00:00Z", "value": None},
                {"timestamp": "2026-12-11T00:00:00Z", "value": float("nan")},
                {"timestamp": "2026-12-12T00:00:00Z", "value": float("inf")},
                {"timestamp": "2026-12-13T00:00:00Z", "value": True},
                {"timestamp": None, "value": 64.0},
                {"timestamp": "not-a-time", "value": 64.1},
                {"timestamp": float("nan"), "value": 64.2},
                {"timestamp": 10**400, "value": 64.3},
                {"timestamp": "2026-12-14T00:00:00Z", "value": 65.0},
            ],
        }
    ]
    record = _mock_cycle_get(monkeypatch, items)._fetch_cycle()

    series = _entries(record)["profit_supply_pct"]["series"]
    assert series == [
        {"ts": "2026-12-14T00:00:00Z", "v": 65.0, "backfill": False},
    ]


def test_exchanges_converts_btc_balance_ms_series_without_fabricating_30d_history(monkeypatch):
    exchanges = {
        "asOf": "2026-12-14T00:00:00Z",
        "summary": {},
        "balances": [
            {
                "symbol": "BTC",
                "total": 100.0,
                "changePercent30d": -2.5,
                "series": [
                    {"timestamp": 1765411200000, "total": 100.0},
                    {"timestamp": 1765324800000, "total": 101.0},
                    {"timestamp": 1765238400000, "total": None},
                    {"timestamp": 1765152000000, "total": float("nan")},
                    {"timestamp": float("nan"), "total": 99.0},
                    {"timestamp": 10**400, "total": 98.0},
                ],
            }
        ],
    }
    whales = {"asOf": "2026-12-14T00:00:00Z", "transfers": []}

    def get(url, **_kwargs):
        if "whales" in url:
            return whales
        return exchanges

    record = _collector_with_get(monkeypatch, get)._fetch_exchanges()

    assert record.sub_category == "exchanges_whales"
    entry = _entries(record)["ex_bal_BTC_total_series"]
    assert [point["ts"] for point in entry["series"]] == [1765411200000, 1765324800000]
    assert [point["v"] for point in entry["series"]] == [100.0, 101.0]
    assert [point["backfill"] for point in entry["series"]] == [False, True]
    assert all(set(point) == {"ts", "v", "backfill"} for point in entry["series"])
    assert record.metrics["ex_bal_BTC_chg30d_pct"] == -2.5
    assert "ex_bal_BTC_chg30d_pct" not in _entries(record)


def _etf_payload() -> dict:
    return {
        "stale": False,
        "markets": {
            "btc": {
                "totalNetAssetsUsd": 1_000_000.0,
                "dailyFlowUsd": 3.0,
                "asOf": "2026-12-14",
                "series": [
                    {
                        "date": "2026-12-10",
                        "timestamp": 1765324800000,
                        "flowUsd": 1.0,
                        "netAssetsUsd": 100.0,
                    },
                    {
                        "date": "2026-12-12",
                        "timestamp": 1765497600000,
                        "flowUsd": 3.0,
                        "netAssetsUsd": 102.0,
                    },
                    {
                        "date": "2026-12-11",
                        "timestamp": 1765411200000,
                        "flowUsd": 2.0,
                        "netAssetsUsd": 101.0,
                    },
                    {"timestamp": 1765584000000, "flowUsd": None},
                ],
            },
            "eth": {
                "totalNetAssetsUsd": 500_000.0,
                "dailyFlowUsd": -1.0,
                "asOf": "2026-12-14",
                "series": [
                    {"timestamp": 1765324800000, "flowUsd": -1.5},
                    {"timestamp": 1765411200000, "flowUsd": -1.0},
                    {"timestamp": 1765497600000, "flowUsd": float("nan")},
                ],
            },
        },
    }


def test_etf_adds_independent_btc_eth_flow_entries_and_keeps_original_series(monkeypatch):
    etf = _etf_payload()
    treasury = {"stale": False, "asOf": "2026-12-14", "companies": []}

    def get(url, **_kwargs):
        if "treasury" in url:
            return treasury
        return etf

    record = _collector_with_get(monkeypatch, get)._fetch_etf()
    entries = _entries(record)

    btc = entries["btc_etf_daily_flow_usd"]
    assert [point["ts"] for point in btc["series"]] == [
        1765324800000,
        1765497600000,
        1765411200000,
    ]
    assert [point["v"] for point in btc["series"]] == [1.0, 3.0, 2.0]
    assert [point["backfill"] for point in btc["series"]] == [True, False, True]

    eth = entries["eth_etf_daily_flow_usd"]
    assert eth["series"] == [
        {"ts": 1765324800000, "v": -1.5, "backfill": True},
        {"ts": 1765411200000, "v": -1.0, "backfill": False},
    ]

    assert entries["btc_etf_series"]["series"][0] == {
        "ts": "2026-12-10",
        "aum_usd": 100.0,
        "flow_usd": 1.0,
    }
    assert all("backfill" not in point for point in entries["btc_etf_series"]["series"])
    assert record.metrics["btc_etf_daily_flow_usd"] == 3.0
    assert record.metrics["eth_etf_daily_flow_usd"] == -1.0
