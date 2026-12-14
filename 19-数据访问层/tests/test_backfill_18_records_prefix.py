# -*- coding: utf-8 -*-
"""18 records → 19 mm_metrics 的多序列指标命名与文本排除测试。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


backfill = _load("backfill_18_records")


def test_ppi_component_metric_names_are_series_prefixed():
    assert (
        backfill._metric_name("ppi_component", {"key": "WPSFD4"}, "index_level")
        == "WPSFD4.index_level"
    )


def test_china_tsf_metric_names_distinguish_flow_and_stock():
    assert (
        backfill._metric_name("china_tsf", {"key": "actual_flow"}, "value") == "actual_flow.value"
    )
    assert (
        backfill._metric_name("china_tsf", {"key": "actual_stock"}, "growth_yoy_pct")
        == "actual_stock.growth_yoy_pct"
    )


def test_single_series_sub_category_keeps_metric_name():
    assert backfill._metric_name("nfp_vintage", {"key": "PAYEMS"}, "actual") == "actual"


def test_fed_text_is_excluded_from_numeric_metrics():
    assert backfill._is_text_sub_category("fed_text") is True
    assert backfill._is_text_sub_category("ppi_component") is False


def _expand(source: str, sub_category: str, entries: list[dict], *, legacy: bool = False):
    fn = backfill._expand_panewslab_timeseries if legacy else backfill._expand_point_timeseries
    return list(fn(source, sub_category, json.dumps(entries)))


def test_point_expansion_honors_target_subcategory_and_backfill_source():
    entries = [
        {
            "name": "profit_supply_pct",
            "target_sub_category": "utxo_age_distribution",
            "series": [
                {"ts": "2026-12-10T00:00:00Z", "v": 63.1, "backfill": True},
                {"ts": 1797033600000, "v": 64.2, "backfill": False},
            ],
        },
        {
            "name": "ex_bal_BTC_total",
            "target_sub_category": "exchanges_whales",
            "series": [{"ts": 1796947200000, "v": 100.0, "backfill": True}],
        },
    ]

    rows = _expand("panewslab", "cycle_signals", entries)

    assert rows == [
        ("panewslab_backfill", "utxo_age_distribution", "profit_supply_pct", 63.1, 1796860800),
        ("panewslab", "utxo_age_distribution", "profit_supply_pct", 64.2, 1797033600),
        (
            "panewslab_backfill",
            "exchanges_whales",
            "ex_bal_BTC_total_series",
            100.0,
            1796947200,
        ),
    ]


def test_legacy_panewslab_balance_series_name_is_aliased_to_distinct_metric():
    entries = [
        {
            "name": "ex_bal_BTC_total",
            "series": [{"ts": 1796947200000, "v": 100.0, "backfill": False}],
        }
    ]

    rows = _expand("panewslab", "exchanges_whales", entries)

    assert rows == [("panewslab", "exchanges_whales", "ex_bal_BTC_total_series", 100.0, 1796947200)]


def test_point_expansion_skips_none_bool_nan_inf_and_invalid_timestamps():
    entries = [
        {
            "name": "bad_values",
            "series": [
                {"ts": 1765497600, "v": None, "backfill": True},
                {"ts": 1765497600, "v": True, "backfill": True},
                {"ts": 1765497600, "v": "1.25", "backfill": True},
                {"ts": 1765497600, "v": float("nan"), "backfill": True},
                {"ts": 1765497600, "v": float("inf"), "backfill": True},
                {"ts": 1765497600, "v": float("-inf"), "backfill": True},
                {"ts": 1765497600, "v": 10**400, "backfill": True},
                {"ts": None, "v": 1.0, "backfill": True},
                {"ts": "not-a-time", "v": 1.0, "backfill": True},
                {"ts": float("nan"), "v": 1.0, "backfill": True},
                {"ts": 1797033600000, "v": 0, "backfill": False},
            ],
        }
    ]

    assert _expand("kote", "kote_onchain", entries) == [
        ("kote", "kote_onchain", "bad_values", 0.0, 1797033600)
    ]


def test_legacy_panewslab_points_without_backfill_keep_exact_source_and_subcategory():
    entries = [
        {
            "name": "btc_price",
            "series": [
                {"ts": "2026-12-10T00:00:00Z", "v": 90000.0},
                {"ts": 1797033600000, "v": 91000.0},
            ],
        },
        {"name": "coins_top10", "items": [{"symbol": "BTC"}]},
    ]

    expected = [
        ("panewslab", "overview_market", "btc_price", 90000.0, 1796860800),
        ("panewslab", "overview_market", "btc_price", 91000.0, 1797033600),
    ]
    assert _expand("panewslab", "overview_market", entries) == expected
    assert _expand("panewslab", "overview_market", entries, legacy=True) == expected


class _FakeCursor:
    def __init__(self, rows):
        self._rows = rows
        self.sql = ""

    def execute(self, sql, *_args, **_kwargs):
        self.sql = sql
        return None

    def __iter__(self):
        return iter(self._rows)


class _FakeConnection:
    def __init__(self, rows):
        self._cursor = _FakeCursor(rows)
        self.closed = False

    def cursor(self):
        return self._cursor

    def close(self):
        self.closed = True


def _record_row(source: str):
    ts_json = json.dumps(
        [
            {
                "name": "metric_a",
                "series": [{"ts": 1765497600, "v": 1.5, "backfill": False}],
            }
        ]
    )
    return (source, "test_sub", "2026-12-14T00:00:00+00:00", "{}", ts_json)


def test_iter_metric_rows_expands_only_panewslab_coinmetrics_and_kote(monkeypatch):
    sources = ["panewslab", "coinmetrics", "kote", "yfinance", "other"]
    conn = _FakeConnection([_record_row(source) for source in sources])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(backfill._iter_metric_rows("unused"))

    assert [row[0] for row in rows] == ["panewslab", "coinmetrics", "kote"]
    assert all(row[2:] == ("metric_a", 1.5, 1765497600) for row in rows)
    assert conn.closed is True


def test_iter_metric_rows_source_filter_applies_before_expansion(monkeypatch):
    conn = _FakeConnection([_record_row(source) for source in ("panewslab", "kote")])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(backfill._iter_metric_rows("unused", sources={"kote"}))

    assert [row[0] for row in rows] == ["kote"]


def test_iter_metric_rows_skips_point_series_that_collides_with_direct_metric(monkeypatch):
    ts_json = json.dumps(
        [
            {
                # 旧 PANews 趋势点没有 backfill 标记，使用正常 source。
                "name": "btc_price",
                "series": [{"ts": 1765497600, "v": 91000.0}],
            },
            {
                "name": "profit_supply_pct",
                "series": [{"ts": 1765497600, "v": 43.2, "backfill": True}],
            },
        ]
    )
    row = (
        "panewslab",
        "overview_market",
        "2026-12-14T00:00:00+00:00",
        json.dumps({"btc_price": 90000.0}),
        ts_json,
    )
    conn = _FakeConnection([row])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(backfill._iter_metric_rows("unused", sources={"panewslab"}))

    assert ("panewslab", "overview_market", "btc_price", 90000.0, 1797206400) in rows
    assert not any(row[2] == "btc_price" and row[3] == 91000.0 for row in rows)
    assert any(row[2] == "profit_supply_pct" for row in rows)


@pytest.mark.parametrize("series_only", [False, True])
def test_panewslab_normal_point_never_shares_direct_metric_namespace(monkeypatch, series_only):
    ts_json = json.dumps(
        [
            {
                "name": "btc_etf_daily_flow_usd",
                "series": [
                    {"ts": 1796860800, "v": -40_800_000.0, "backfill": True},
                    {"ts": 1796947200, "v": -197_200_000.0, "backfill": False},
                ],
            }
        ]
    )
    row = (
        "panewslab",
        "etf_institutional",
        "2026-12-14T07:00:00+00:00",
        json.dumps({"btc_etf_daily_flow_usd": -197_200_000.0}),
        ts_json,
    )
    conn = _FakeConnection([row])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(
        backfill._iter_metric_rows(
            "unused",
            sources={"panewslab"},
            metric_names={"btc_etf_daily_flow_usd"},
            series_only=series_only,
        )
    )

    assert (
        "panewslab_backfill",
        "etf_institutional",
        "btc_etf_daily_flow_usd",
        -40_800_000.0,
        1796860800,
    ) in rows
    assert not any(row[0] == "panewslab" and row[4] == 1796947200 for row in rows)
    direct = [row for row in rows if row[0] == "panewslab" and row[4] == 1797231600]
    assert len(direct) == (0 if series_only else 1)


def test_panewslab_balance_series_latest_point_remains_distinct_from_direct_metric(monkeypatch):
    ts_json = json.dumps(
        [
            {
                "name": "ex_bal_BTC_total_series",
                "series": [
                    {"ts": 1797127200, "v": 2656457.6, "backfill": True},
                    {"ts": 1797213600, "v": 2657749.2, "backfill": False},
                ],
            }
        ]
    )
    row = (
        "panewslab",
        "exchanges_whales",
        "2026-12-14T07:00:00+00:00",
        json.dumps({"ex_bal_BTC_total": 2639925.38}),
        ts_json,
    )
    conn = _FakeConnection([row])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(
        backfill._iter_metric_rows(
            "unused",
            sources={"panewslab"},
            metric_names={"ex_bal_BTC_total_series"},
            series_only=True,
        )
    )

    assert [(row[0], row[2], row[4]) for row in rows] == [
        ("panewslab_backfill", "ex_bal_BTC_total_series", 1797127200),
        ("panewslab", "ex_bal_BTC_total_series", 1797213600),
    ]


def test_iter_metric_rows_series_only_skips_direct_metrics(monkeypatch):
    ts_json = json.dumps(
        [
            {
                "name": "profit_supply_pct",
                "series": [{"ts": 1765497600, "v": 43.2, "backfill": True}],
            }
        ]
    )
    row = (
        "panewslab",
        "cycle_signals",
        "2026-12-14T00:00:00+00:00",
        json.dumps({"bottom_profit_supply_value": 43.0}),
        ts_json,
    )
    conn = _FakeConnection([row])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(backfill._iter_metric_rows("unused", sources={"panewslab"}, series_only=True))

    assert [row[2] for row in rows] == ["profit_supply_pct"]


def test_iter_metric_rows_metric_filter_skips_legacy_panewslab_metrics(monkeypatch):
    ts_json = json.dumps(
        [
            {
                "name": "profit_supply_pct",
                "series": [{"ts": 1765497600, "v": 43.2, "backfill": False}],
            },
            {
                "name": "btc_etf_daily_flow_usd",
                "series": [{"ts": 1765497600, "v": 1000.0, "backfill": True}],
            },
        ]
    )
    row = (
        "panewslab",
        "cycle_signals",
        "2026-12-14T00:00:00+00:00",
        json.dumps({"btc_price": 90000.0, "ex_bal_BTC_chg30d_pct": 0.4}),
        ts_json,
    )
    conn = _FakeConnection([row])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(
        backfill._iter_metric_rows(
            "unused",
            sources={"panewslab"},
            metric_names={"profit_supply_pct"},
        )
    )

    assert rows == [
        (
            "panewslab",
            "cycle_signals",
            "profit_supply_pct",
            43.2,
            1765497600,
        )
    ]


def test_iter_metric_rows_orders_record_revisions_deterministically(monkeypatch):
    conn = _FakeConnection([])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    assert list(backfill._iter_metric_rows("unused", sources={"panewslab"})) == []

    normalized = " ".join(conn._cursor.sql.upper().split())
    assert "ORDER BY TIMESTAMP ASC, ID ASC" in normalized


@pytest.mark.parametrize("bad_json", [None, "", "not-json", "{}", "[1, 2]"])
def test_point_expansion_tolerates_bad_json_and_non_entries(bad_json):
    assert list(backfill._expand_point_timeseries("kote", "test_sub", bad_json)) == []
