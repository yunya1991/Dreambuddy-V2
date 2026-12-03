import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from dreambuddy_evolution.scripts.audit_factor_coverage import audit_factor_metrics

NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)


def _make_db(path):
    con = sqlite3.connect(path)
    con.execute("""
        CREATE TABLE mm_metrics (
            source TEXT NOT NULL,
            sub_category TEXT NOT NULL,
            metric_name TEXT NOT NULL,
            metric_value REAL,
            timestamp INTEGER NOT NULL,
            PRIMARY KEY (source, sub_category, metric_name, timestamp)
        )
        """)
    rows = [
        # C4: 长历史，最新 1 小时前 → 充足
        ("s", "CPIAUCSL", "value", 1.0, int((NOW - timedelta(days=400)).timestamp())),
        ("s", "CPIAUCSL", "value", 1.1, int((NOW - timedelta(hours=1)).timestamp())),
        # C4: 只有 30 天 → 该维度不足
        ("s", "PPIACO", "value", 2.0, int((NOW - timedelta(days=30)).timestamp())),
        ("s", "PPIACO", "value", 2.1, int((NOW - timedelta(hours=1)).timestamp())),
        # C1: 有数据但滞后 100 小时 → 不足
        (
            "s",
            "funding_rate",
            "funding_rate_pct",
            0.01,
            int((NOW - timedelta(days=200)).timestamp()),
        ),
        (
            "s",
            "funding_rate",
            "funding_rate_pct",
            0.02,
            int((NOW - timedelta(hours=100)).timestamp()),
        ),
        # C3: 完全缺失
    ]
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()


def test_audit_reports_per_dimension_coverage(tmp_path):
    db = tmp_path / "core.db"
    _make_db(db)
    metrics = [
        ("CPIAUCSL", "value", "cpi", "C4"),
        ("PPIACO", "value", "ppi", "C4"),
        ("funding_rate", "funding_rate_pct", "funding", "C1"),
        ("btc_basics", "active_addresses", "active", "C3"),
    ]

    result = audit_factor_metrics(str(db), metrics, min_days=180, max_lag_hours=72, now=NOW)

    by_name = {f["name"]: f for f in result["factors"]}
    assert by_name["cpi"]["coverage_days"] == pytest.approx(400 - 1 / 24, abs=0.05)
    assert by_name["cpi"]["lag_hours"] == pytest.approx(1.0, abs=0.01)
    assert by_name["ppi"]["coverage_days"] == pytest.approx(30 - 1 / 24, abs=0.05)
    assert by_name["active"]["has_data"] is False
    assert by_name["active"]["count"] == 0

    dims = {d["dimension"]: d for d in result["dimensions"]}
    assert dims["C4"]["metrics"] == 2
    assert dims["C4"]["metrics_with_data"] == 2
    assert dims["C4"]["coverage_days_min"] == pytest.approx(30 - 1 / 24, abs=0.05)
    assert dims["C4"]["sufficient"] is False
    assert dims["C1"]["sufficient"] is False  # 滞后 100h
    assert dims["C1"]["lag_hours_max"] == pytest.approx(100.0, abs=0.01)
    assert dims["C3"]["metrics_with_data"] == 0
    assert dims["C3"]["sufficient"] is False


def test_audit_marks_dimension_sufficient_when_all_metrics_cover_window(tmp_path):
    db = tmp_path / "core.db"
    _make_db(db)
    metrics = [("CPIAUCSL", "value", "cpi", "C4")]

    result = audit_factor_metrics(str(db), metrics, min_days=180, max_lag_hours=72, now=NOW)

    dim = result["dimensions"][0]
    assert dim["dimension"] == "C4"
    assert dim["sufficient"] is True
    assert dim["lag_hours_max"] == pytest.approx(1.0, abs=0.01)


def test_audit_price_series_is_reported(tmp_path):
    db = tmp_path / "core.db"
    _make_db(db)
    price = tmp_path / "closes.json"
    price.write_text("[1.0, 2.0, 3.0]")
    metrics = [("CPIAUCSL", "value", "cpi", "C4")]

    result = audit_factor_metrics(
        str(db),
        metrics,
        now=NOW,
        price_series_path=str(price),
    )

    assert result["price_series"]["count"] == 3
    assert result["price_series"]["approx_days_hourly"] == pytest.approx(0.1)


def test_funding_factor_binds_to_okx_derivatives():
    """funding_rate 因子必须以 okx_derivatives 为数据源。

    旧绑定 (funding_rate, funding_rate_pct) 在 DAL 中为空列，
    会导致 C1 的 funding 因子恒 0（审计已确认 okx_derivatives 有 410 行）。
    """
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        CROSS_ATTENTION_FACTOR_METRICS_P0,
    )

    binding = {name: (sub, metric) for sub, metric, name, _ in CROSS_ATTENTION_FACTOR_METRICS_P0}
    assert binding["funding_rate"] == ("okx_derivatives", "funding_rate_pct")


def test_stablecoin_factor_binds_to_defillama_long_history():
    """C7 稳定币总量必须绑长历史源（stablecoin_supply，2023-08 起）。

    旧绑定 stablecoins_top_10/total_circulating_usd_bln 云端 2026-09-28 起，
    早于训练段截止后被整列置 0 → C7 从未获得梯度。改绑 defillama 长历史。
    """
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        CROSS_ATTENTION_FACTOR_METRICS_P0,
    )

    binding = {name: (sub, metric) for sub, metric, name, _ in CROSS_ATTENTION_FACTOR_METRICS_P0}
    assert binding["stablecoin_total"] == ("stablecoin_supply", "total_circulating_usd_bln")
