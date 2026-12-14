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


def _fred_record(
    metrics: dict,
    collected_at: str = "2026-12-14T10:00:00+00:00",
    timeseries: list[dict] | None = None,
    raw: dict | None = None,
):
    return (
        "fred",
        "CPIAUCSL",
        collected_at,
        json.dumps(metrics),
        json.dumps(timeseries or []),
        json.dumps(raw or {}),
    )


def test_fred_direct_metric_uses_observation_date_instead_of_collection_time(monkeypatch):
    conn = _FakeConnection([_fred_record({"value": 337.196, "date": "2026-11-01"})])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(backfill._iter_metric_rows("unused", sources={"fred"}))

    expected_period = backfill._to_unix_sec("2026-11-01T00:00:00+00:00")
    assert rows == [("fred", "CPIAUCSL", "value", 337.196, expected_period)]


def test_fred_timeseries_observation_date_survives_cleaned_metrics(monkeypatch):
    row = _fred_record(
        {"asset": "", "value": 337.196},
        timeseries=[{"date": "2026-11-01", "value": 337.196}],
    )
    conn = _FakeConnection([row])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(backfill._iter_metric_rows("unused", sources={"fred"}))

    expected_period = backfill._to_unix_sec("2026-11-01T00:00:00+00:00")
    assert rows == [("fred", "CPIAUCSL", "value", 337.196, expected_period)]


def test_fred_multi_point_timeseries_does_not_reassign_historical_record(monkeypatch):
    collected_at = "2026-10-01T00:00:00+00:00"
    row = _fred_record(
        {"value": 337.476},
        collected_at=collected_at,
        timeseries=[
            {"date": "2026-10-01", "value": 337.476},
            {"date": "2026-11-01", "value": 337.196},
        ],
    )
    conn = _FakeConnection([row])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(backfill._iter_metric_rows("unused", sources={"fred"}))

    assert rows[0][4] == backfill._to_unix_sec(collected_at)


def test_fred_raw_latest_date_recovers_observation_for_multi_point_payload(monkeypatch):
    row = _fred_record(
        {"asset": "", "value": 337.196},
        timeseries=[
            {"date": "2026-10-01", "value": 337.476},
            {"date": "2026-11-01", "value": 337.196},
        ],
        raw={"series_id": "CPIAUCSL", "latest": {"date": "2026-11-01", "value": 337.196}},
    )
    conn = _FakeConnection([row])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    rows = list(backfill._iter_metric_rows("unused", sources={"fred"}))

    expected_period = backfill._to_unix_sec("2026-11-01T00:00:00+00:00")
    assert rows == [("fred", "CPIAUCSL", "value", 337.196, expected_period)]


def test_load_fred_observation_periods_uses_raw_latest_for_multi_point_payload(monkeypatch):
    collected_at = "2026-12-14T10:00:00+00:00"
    row = _fred_record(
        {"asset": "", "value": 337.196},
        collected_at=collected_at,
        timeseries=[
            {"date": "2026-10-01", "value": 337.476},
            {"date": "2026-11-01", "value": 337.196},
        ],
        raw={"latest": {"date": "2026-11-01", "value": 337.196}},
    )
    conn = _FakeConnection([row[1:]])
    monkeypatch.setattr(backfill, "_pg_conn", lambda: conn)

    mapping = backfill._load_fred_observation_periods({"CPIAUCSL"})

    collected = backfill._to_unix_sec(collected_at)
    expected_period = backfill._to_unix_sec("2026-11-01T00:00:00+00:00")
    assert mapping == {("CPIAUCSL", collected): expected_period}
    assert "timeseries, raw" in conn._cursor.sql
    assert conn.closed is True


def test_fred_record_without_valid_observation_date_keeps_legacy_timestamp(monkeypatch):
    collected_at = "2026-12-14T10:00:00+00:00"
    for metrics in ({"value": 337.196}, {"value": 337.196, "date": "not-a-date"}):
        conn = _FakeConnection([_fred_record(metrics, collected_at)])
        monkeypatch.setattr(backfill, "_pg_conn", lambda conn=conn: conn)

        rows = list(backfill._iter_metric_rows("unused", sources={"fred"}))

        assert rows[0][4] == backfill._to_unix_sec(collected_at)


def test_cleanup_fred_snapshots_only_removes_non_period_rows_and_their_pit_evidence(tmp_path):
    import sqlite3

    db = tmp_path / "core.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE mm_metrics (
            source TEXT NOT NULL, sub_category TEXT NOT NULL, metric_name TEXT NOT NULL,
            metric_value REAL, timestamp INTEGER NOT NULL,
            PRIMARY KEY (source, sub_category, metric_name, timestamp)
        ) WITHOUT ROWID;
        CREATE TABLE mm_metric_release_calendar (
            sub_category TEXT NOT NULL, metric_name TEXT NOT NULL, timestamp INTEGER NOT NULL,
            release_ts INTEGER NOT NULL, vintage TEXT NOT NULL, basis TEXT NOT NULL,
            PRIMARY KEY (sub_category, metric_name, timestamp)
        ) WITHOUT ROWID;
        CREATE TABLE mm_metric_vintages (
            source TEXT NOT NULL, sub_category TEXT NOT NULL, metric_name TEXT NOT NULL,
            period_ts INTEGER NOT NULL, observed_at INTEGER NOT NULL, metric_value REAL,
            PRIMARY KEY (source, sub_category, metric_name, period_ts, observed_at)
        ) WITHOUT ROWID;
        """)
    utc_period = backfill._to_unix_sec("2026-10-01T00:00:00+00:00")
    tz8_period = backfill._to_unix_sec("2026-09-30T16:00:00+00:00")
    sep_period = backfill._to_unix_sec("2026-09-01T00:00:00+00:00")
    latest_period = backfill._to_unix_sec("2026-11-01T00:00:00+00:00")
    snapshot = backfill._to_unix_sec("2026-12-14T10:00:00+00:00")
    day_one_snapshot = backfill._to_unix_sec("2026-12-01T10:00:00+00:00")
    false_month_start = backfill._to_unix_sec("2026-12-01T00:00:00+00:00")
    other_series_ts = backfill._to_unix_sec("2026-12-14T10:00:00+00:00")
    rows = [
        ("fred", "CPIAUCSL", "value", 337.196, utc_period),
        ("fred", "CPIAUCSL", "value", 336.0, tz8_period),
        ("fred", "CPIAUCSL", "value", 335.0, sep_period),
        ("fred", "CPIAUCSL", "value", 337.196, snapshot),
        ("fred", "CPIAUCSL", "value", 337.196, day_one_snapshot),
        ("fred", "CPIAUCSL", "value", 337.476, false_month_start),
        ("fred", "DGS10", "value", 4.1, other_series_ts),
    ]
    conn.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    conn.executemany(
        "INSERT INTO mm_metric_release_calendar VALUES (?,?,?,?,?,?)",
        [
            ("CPIAUCSL", "value", ts, ts, "ingest", "observed_ingest")
            for ts in (
                utc_period,
                tz8_period,
                sep_period,
                snapshot,
                day_one_snapshot,
                false_month_start,
            )
        ]
        + [("DGS10", "value", other_series_ts, other_series_ts, "ingest", "observed_ingest")],
    )
    conn.executemany(
        "INSERT INTO mm_metric_vintages VALUES (?,?,?,?,?,?)",
        [
            ("fred", "CPIAUCSL", "value", ts, ts + 10, 337.196)
            for ts in (utc_period, tz8_period, snapshot, day_one_snapshot, false_month_start)
        ],
    )
    conn.commit()

    periods = {
        ("CPIAUCSL", snapshot): latest_period,
        ("CPIAUCSL", day_one_snapshot): latest_period,
        ("CPIAUCSL", false_month_start): latest_period,
    }
    valid_days = {"CPIAUCSL": {"2026-09-01", "2026-10-01", "2026-11-01"}}
    preview = backfill.cleanup_fred_snapshots(
        conn,
        series={"CPIAUCSL"},
        apply=False,
        observation_periods=periods,
        valid_period_days=valid_days,
    )
    assert preview["CPIAUCSL"]["delete_mm_metrics"] == 4
    assert preview["CPIAUCSL"]["insert_mm_metrics"] == 1
    assert preview["CPIAUCSL"]["move_release_calendar"] == 1
    assert conn.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0] == 7

    applied = backfill.cleanup_fred_snapshots(
        conn,
        series={"CPIAUCSL"},
        apply=True,
        observation_periods=periods,
        valid_period_days=valid_days,
    )
    conn.commit()
    assert applied["CPIAUCSL"]["delete_mm_metrics"] == 4
    assert applied["CPIAUCSL"]["insert_mm_metrics"] == 1
    assert applied["CPIAUCSL"]["delete_release_calendar"] == 3
    assert applied["CPIAUCSL"]["move_release_calendar"] == 1
    assert applied["CPIAUCSL"]["move_vintages"] == 4
    remaining = {
        row[0]
        for row in conn.execute(
            "SELECT timestamp FROM mm_metrics WHERE source='fred' AND sub_category='CPIAUCSL'"
        )
    }
    assert remaining == {utc_period, sep_period, latest_period}
    latest_value = conn.execute(
        "SELECT metric_value FROM mm_metrics WHERE sub_category='CPIAUCSL' AND timestamp=?",
        (latest_period,),
    ).fetchone()[0]
    assert latest_value == 337.196
    assert (
        conn.execute("SELECT COUNT(*) FROM mm_metrics WHERE sub_category='DGS10'").fetchone()[0]
        == 1
    )
    cal_ts = {row[0] for row in conn.execute("SELECT timestamp FROM mm_metric_release_calendar")}
    assert cal_ts == {utc_period, sep_period, latest_period, other_series_ts}
    assert conn.execute("SELECT COUNT(*) FROM mm_metric_vintages").fetchone()[0] == 5
    moved_periods = {
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT period_ts FROM mm_metric_vintages WHERE sub_category='CPIAUCSL'"
        )
    }
    assert moved_periods == {utc_period, latest_period}

    again = backfill.cleanup_fred_snapshots(
        conn,
        series={"CPIAUCSL"},
        apply=True,
        observation_periods=periods,
        valid_period_days=valid_days,
    )
    assert again["CPIAUCSL"]["delete_mm_metrics"] == 0
    conn.close()


def test_fred_observation_days_parser_reads_csv_and_skips_invalid_rows():
    text = "observation_date,CPIAUCSL\n2026-10-01,337.476\n2026-11-01,337.196\nbad,.\n"
    assert backfill._parse_fred_observation_days(text) == {"2026-10-01", "2026-11-01"}
