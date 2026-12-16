# -*- coding: utf-8 -*-
"""P0-04：估值历史记录展开与幂等写入测试。"""

import sqlite3
from datetime import datetime, timezone

from dreambuddy_dal.valuation_backfill import (
    expand_record,
    write_metric_rows,
)


def _record(**overrides):
    record = {
        "source": "defillama",
        "category": "protocol",
        "sub_category": "fees_uniswap",
        "timestamp": "2026-12-13T12:00:00+00:00",
        "metrics": {
            "fees_24h": 900.0,
            "fees_30d": 25_000.0,
            "points": 2,
        },
        "timeseries": [
            {"date": "2026-12-11", "fees_usd": 800.0},
            {"date": "2026-12-12", "fees_usd": 1_000.0},
        ],
        "raw": {},
    }
    record.update(overrides)
    return record


def test_timeseries_expands_observations_at_their_own_dates_only():
    rows = expand_record(_record())

    by_key = {(name, ts): value for _, _, name, value, ts in rows}
    day11 = int(datetime(2026, 12, 11, tzinfo=timezone.utc).timestamp())
    day12 = int(datetime(2026, 12, 12, tzinfo=timezone.utc).timestamp())
    assert by_key[("fees_usd", day11)] == 800.0
    assert by_key[("fees_usd", day12)] == 1_000.0
    # 当前汇总值只落在采集时刻，不能复制到每个历史日期。
    collected = int(datetime(2026, 12, 13, tzinfo=timezone.utc).timestamp())
    assert by_key[("fees_30d", collected)] == 25_000.0
    assert ("fees_30d", day11) not in by_key
    assert ("points", collected) not in by_key  # 非估值所需计数不入库


def test_holder_revenue_and_financial_statement_fields_expand():
    holder = expand_record(
        _record(
            metrics={},
            timeseries=[{"date": "2026-12-12", "holder_revenue_usd": 250.0}],
        )
    )
    assert any(row[2] == "holder_revenue_usd" and row[3] == 250.0 for row in holder)

    financials = expand_record(
        _record(
            source="yfinance",
            sub_category="stock_financials_NVDA",
            metrics={"symbol": "NVDA", "quarters": 8},
            timeseries=[
                {
                    "date": "2026-09-30",
                    "revenue": 100.0,
                    "net_income": 40.0,
                    "ebitda": 50.0,
                    "diluted_eps": 1.2,
                }
            ],
        )
    )
    names = {row[2] for row in financials}
    assert {"revenue", "net_income", "ebitda", "diluted_eps"} <= names
    assert "quarters" not in names


def test_single_period_cot_uses_metrics_report_date_not_collection_time():
    rows = expand_record(
        _record(
            source="cftc",
            category="finance",
            sub_category="GOLD_FUTURES_COMEX",
            metrics={
                "market": "gold",
                "date": "2026-12-08",
                "noncomm_long": 100,
                "noncomm_short": 40,
                "noncomm_net": 60,
                "open_interest": 1_000,
            },
            timeseries=[],
        )
    )
    report_ts = int(datetime(2026, 12, 8, tzinfo=timezone.utc).timestamp())
    assert rows
    assert all(row[4] == report_ts for row in rows)
    assert {row[2] for row in rows} == {
        "noncomm_long",
        "noncomm_short",
        "noncomm_net",
        "open_interest",
    }


def test_write_is_idempotent_for_main_and_vintage_tables(tmp_path):
    db_path = tmp_path / "dal.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT NOT NULL, sub_category TEXT NOT NULL, metric_name TEXT NOT NULL, "
        "metric_value REAL, timestamp INTEGER NOT NULL, "
        "PRIMARY KEY(source, sub_category, metric_name, timestamp)) WITHOUT ROWID"
    )
    conn.commit()
    conn.close()

    rows = expand_record(_record())
    first = write_metric_rows(str(db_path), rows, observed_at=1_797_000_000)
    second = write_metric_rows(str(db_path), rows, observed_at=1_797_000_100)

    assert first["written_or_replaced"] == 4
    assert second["written_or_replaced"] == 4
    assert second["vintage_appended"] == 0
    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0] == 4
    assert conn.execute("SELECT COUNT(*) FROM mm_metric_vintages").fetchone()[0] == 4
    conn.close()


def test_loss_making_company_negative_eps_and_cash_flow_are_preserved():
    rows = expand_record(
        _record(
            source="yfinance",
            sub_category="stock_financials_TSLA",
            metrics={},
            timeseries=[
                {
                    "date": "2026-09-30",
                    "diluted_eps": -0.42,
                    "basic_eps": -0.42,
                    "free_cash_flow": -1000.0,
                    "operating_cash_flow": -500.0,
                    "net_income": -2000.0,
                }
            ],
        )
    )
    values = {row[2]: row[3] for row in rows}
    assert values["diluted_eps"] == -0.42
    assert values["free_cash_flow"] == -1000.0
    assert values["operating_cash_flow"] == -500.0
    assert values["net_income"] == -2000.0


def test_cot_net_position_negative_is_preserved():
    rows = expand_record(
        _record(
            source="cftc",
            sub_category="GOLD_FUTURES_COMEX",
            metrics={
                "date": "2026-12-08",
                "noncomm_long": 100,
                "noncomm_short": 140,
                "noncomm_net": -40,
                "comm_net": -20,
            },
        )
    )
    values = {row[2]: row[3] for row in rows}
    assert values["noncomm_net"] == -40
    assert values["comm_net"] == -20
    assert values["noncomm_long"] == 100
    assert values["noncomm_short"] == 140


def test_invalid_numbers_and_missing_dates_are_skipped():
    rows = expand_record(
        _record(
            metrics={"fees_30d": float("nan"), "fees_7d": None},
            timeseries=[
                {"date": None, "fees_usd": 10.0},
                {"date": "2026-12-12", "fees_usd": "not-a-number"},
                {"date": "2026-12-12", "fees_usd": -1.0},
            ],
        )
    )
    assert rows == []
