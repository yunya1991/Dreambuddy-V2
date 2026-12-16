# -*- coding: utf-8 -*-
"""P1-07：v2 只读影子采集与旧链路隔离测试。"""

import sqlite3
from datetime import date, timedelta

import pytest
from force_vector.valuation.shadow_adapter import (
    build_historical_mc_tvl_points,
    build_historical_pf_points,
    build_shadow_methods,
)


def test_historical_pf_points_use_trailing_revenue_without_lookahead():
    chart = [{"date": f"2026-01-{day:02d}", "market_cap": 10_000.0} for day in range(1, 29)]
    # 只有 1 月最后一周才有 60 个有效收入点；1 月 1 日绝不能借用未来收入。
    fees = (
        [
            {"date": "2025-11-30", "holder_revenue_usd": 25.0},
        ]
        + [{"date": f"2025-12-{day:02d}", "holder_revenue_usd": 25.0} for day in range(1, 32)]
        + [{"date": f"2026-01-{day:02d}", "holder_revenue_usd": 25.0} for day in range(1, 29)]
    )

    points = build_historical_pf_points(chart, fees, as_of="2026-01-28")

    assert points
    assert all(point["date"] >= "2026-01-01" for point in points)
    assert points[-1]["multiple"] > 0
    # 25/day × 365 = 9125 annualized; 10000 / 9125.
    assert points[-1]["multiple"] == 10_000.0 / (25.0 * 365.0)
    assert len(points) <= 4


def test_build_shadow_methods_does_not_invent_nvt_or_quality(tmp_path, monkeypatch):
    monkeypatch.setenv("FV_STORE_BACKEND", "dal")
    db = tmp_path / "shadow.db"
    monkeypatch.setenv("FV_DAL_DB_PATH", str(db))
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE mm_metrics ("
        "source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER, "
        "PRIMARY KEY(source, sub_category, metric_name, timestamp))"
    )
    conn.commit()
    conn.close()

    methods, extras = build_shadow_methods(
        "UNI",
        db_path=str(db),
        normalized_revenue={
            "annualized_token_holder_revenue": 100.0,
            "usable_for_p_f": True,
            "degraded": [],
        },
        as_of="2026-12-13",
    )

    by_name = {item.method: item for item in methods}
    assert by_name["token_holder_p_f"].raw is None  # 空库无市值，不伪造
    assert by_name["nvt"].available is False
    assert by_name["mc_tvl"].available is False
    assert "quality" not in by_name or by_name["quality"].available is False
    assert extras["implied_growth"] is None


def test_backfill_cutoff_excludes_future_market_cap(monkeypatch):
    from force_vector.valuation import shadow_adapter as adapter

    monkeypatch.setattr(adapter, "_coin_mapping", lambda coin: ("uni", "uniswap"))
    monkeypatch.setattr(
        adapter,
        "_chart_points",
        lambda *args: [
            {"date": "2026-12-12", "market_cap": 1_000.0},
            {"date": "2026-12-13", "market_cap": 9_000.0},
        ],
    )
    monkeypatch.setattr(adapter, "_fee_points", lambda *args: [])
    monkeypatch.setattr(adapter, "_tvl", lambda *args: {})

    methods, _ = adapter.build_shadow_methods("UNI", as_of="2026-12-12")
    vertical = next(item for item in methods if item.method == "vertical_mc")
    assert vertical.raw == 1_000.0
    assert vertical.data_at == "2026-12-12"


def test_twelve_week_chart_emits_flagged_vertical_percentile(monkeypatch):
    from force_vector.valuation import shadow_adapter as adapter

    start = date(2026, 9, 21)
    chart = [
        {"date": (start + timedelta(days=7 * i)).isoformat(), "market_cap": 100.0 + i}
        for i in range(12)
    ]
    monkeypatch.setattr(adapter, "_freshness_degraded", lambda *args: [])

    result = adapter._build_vertical_mc(chart, "2026-12-13", "bitcoin")

    assert result.available is True
    assert result.vertical_percentile is not None
    assert result.sample_size == 12
    assert "short_history" in result.degraded
    assert result.confidence < 0.65


def test_stale_chart_blocks_vertical_method(monkeypatch):
    from force_vector.valuation import shadow_adapter as adapter

    monkeypatch.setattr(adapter, "_coin_mapping", lambda coin: ("uni", "uniswap"))
    monkeypatch.setattr(
        adapter,
        "_chart_points",
        lambda *args: [{"date": "2020-01-01", "market_cap": 1_000.0}],
    )
    monkeypatch.setattr(adapter, "_fee_points", lambda *args: [])
    monkeypatch.setattr(adapter, "_tvl", lambda *args: None)

    methods, _ = adapter.build_shadow_methods("UNI", as_of="2026-12-13")
    vertical = next(item for item in methods if item.method == "vertical_mc")
    assert vertical.raw == 1_000.0
    assert "stale_input" in vertical.degraded
    assert vertical.available is False


def test_disabled_shadow_keeps_p0_shape_and_never_calls_adapter(monkeypatch):
    from force_vector import bdsm_snapshot_writer as writer
    from force_vector.valuation import shadow_adapter as adapter

    monkeypatch.delenv("ENABLE_VALUATION_V2", raising=False)

    def fail_if_called(*args, **kwargs):
        raise AssertionError("v2 adapter must not run while disabled")

    monkeypatch.setattr(adapter, "build_shadow_methods", fail_if_called)
    snapshot = writer._valuation_v2_shadow("UNI", 77.0, 66.0, 0.4)

    assert set(snapshot) == {
        "schema",
        "status",
        "peer_group",
        "leader",
        "fundamental_valuation_percentile",
        "technical_extension_percentile",
        "evidence_confidence",
        "normalized_revenue",
        "degraded",
    }
    assert snapshot["status"] == "disabled"


def test_shadow_exposes_bootstrap_histories_only_for_available_series(monkeypatch):
    from force_vector.valuation import shadow_adapter as adapter

    start = date(2023, 1, 2)
    chart = [
        {
            "date": (start + timedelta(days=7 * i)).isoformat(),
            "market_cap": 100.0 + i,
        }
        for i in range(180)
    ]
    pf_points = [
        {"date": point["date"], "multiple": 10.0 + i * 0.01} for i, point in enumerate(chart)
    ]
    monkeypatch.setattr(adapter, "_coin_mapping", lambda coin: ("uni", "uniswap"))
    monkeypatch.setattr(adapter, "_chart_points", lambda *args: chart)
    monkeypatch.setattr(adapter, "_fee_points", lambda *args: [])
    monkeypatch.setattr(adapter, "_tvl", lambda *args: {})
    monkeypatch.setattr(adapter, "_tvl_points", lambda *args: [])
    monkeypatch.setattr(adapter, "build_historical_pf_points", lambda *args, **kwargs: pf_points)

    _, extras = adapter.build_shadow_methods("UNI", as_of="2026-12-13")
    histories = extras["bootstrap_histories"]
    assert histories["token_holder_p_f"] == [point["multiple"] for point in pf_points]
    assert len(histories["vertical_mc"]) == 180
    assert "mc_tvl" not in histories


def test_historical_mc_tvl_points_pair_each_week_with_latest_prior_tvl():
    chart = [
        {"date": "2026-01-05", "market_cap": 1_000.0},
        {"date": "2026-01-12", "market_cap": 2_000.0},
        {"date": "2026-01-19", "market_cap": 3_000.0},
    ]
    tvl = [
        {"date": "2026-01-04", "tvl_usd": 100.0},
        {"date": "2026-01-12", "tvl_usd": 200.0},
        # 1-20 的 TVL 发生在 1-19 之后，不得被回填到 1-19 的倍数。
        {"date": "2026-01-20", "tvl_usd": 999.0},
    ]

    points = build_historical_mc_tvl_points(chart, tvl, as_of="2026-01-19")

    assert [point["date"] for point in points] == [
        "2026-01-05",
        "2026-01-12",
        "2026-01-19",
    ]
    assert points[0]["multiple"] == pytest.approx(1_000.0 / 100.0)
    assert points[1]["multiple"] == pytest.approx(2_000.0 / 200.0)
    assert points[2]["multiple"] == pytest.approx(3_000.0 / 200.0)


def test_historical_mc_tvl_points_skip_weeks_without_prior_tvl():
    chart = [
        {"date": "2026-01-05", "market_cap": 1_000.0},
        {"date": "2026-01-12", "market_cap": 2_000.0},
    ]
    tvl = [{"date": "2026-01-10", "tvl_usd": 100.0}]

    points = build_historical_mc_tvl_points(chart, tvl)

    # 1-05 之前没有 TVL，不能猜；1-12 复用 1-10 的最近值。
    assert [point["date"] for point in points] == ["2026-01-12"]
    assert points[0]["multiple"] == pytest.approx(2_000.0 / 100.0)


def test_historical_mc_tvl_points_reject_nonpositive_tvl():
    chart = [
        {"date": "2026-01-05", "market_cap": 100.0},
        {"date": "2026-01-12", "market_cap": 200.0},
    ]
    tvl = [
        {"date": "2026-01-05", "tvl_usd": 0.0},
        {"date": "2026-01-12", "tvl_usd": -5.0},
    ]

    assert build_historical_mc_tvl_points(chart, tvl) == []


def test_build_shadow_methods_wires_mc_tvl_history(monkeypatch):
    from force_vector.valuation import shadow_adapter as adapter

    start = date(2026, 1, 5)
    chart = [
        {
            "date": (start + timedelta(days=7 * i)).isoformat(),
            "market_cap": 1_000.0 + i,
        }
        for i in range(20)
    ]
    tvl_series = [
        {"date": (start + timedelta(days=7 * i)).isoformat(), "tvl_usd": 100.0} for i in range(20)
    ]
    monkeypatch.setattr(adapter, "_coin_mapping", lambda coin: ("uniswap", "uniswap"))
    monkeypatch.setattr(adapter, "_chart_points", lambda *args: chart)
    monkeypatch.setattr(adapter, "_fee_points", lambda *args: [])
    monkeypatch.setattr(
        adapter,
        "_tvl",
        lambda *args: {
            "value": 100.0,
            "data_at": chart[-1]["date"],
            "sub_category": "protocol_tvl_uniswap",
        },
    )
    monkeypatch.setattr(adapter, "_tvl_points", lambda *args: tvl_series)
    monkeypatch.setattr(adapter, "_freshness_degraded", lambda *args: [])

    methods, extras = adapter.build_shadow_methods("UNI", as_of="2026-05-25")

    mc_tvl = next(item for item in methods if item.method == "mc_tvl")
    assert mc_tvl.available is True
    assert mc_tvl.vertical_percentile is not None
    assert len(extras["bootstrap_histories"]["mc_tvl"]) == 20


def test_bdsm_shadow_switch_builds_full_snapshot_without_replacing_legacy(monkeypatch):
    from force_vector import bdsm_snapshot_writer as writer
    from force_vector.valuation.types import MethodResult

    monkeypatch.setenv("ENABLE_VALUATION_V2", "1")
    monkeypatch.setattr(
        "force_vector.valuation.shadow_adapter.build_shadow_methods",
        lambda *args, **kwargs: (
            [
                MethodResult(
                    method="token_holder_p_f",
                    available=True,
                    raw=12.0,
                    vertical_percentile=20.0,
                    confidence=0.8,
                )
            ],
            {"quality": {"score": 0.8, "available": True}, "implied_growth": None},
        ),
    )

    snapshot = writer._valuation_v2_shadow(
        "UNI",
        77.0,
        66.0,
        0.4,
        normalized_revenue={"usable_for_p_f": True},
        db_path="/tmp/read-only.db",
        asset_class="crypto_usdt",
    )

    assert snapshot["schema"] == "valuation_v2.snapshot.v1"
    assert snapshot["status"] == "shadow"
    assert snapshot["composite"]["undervalued_score"] == pytest.approx(0.6)
    assert snapshot["fundamental_valuation_percentile"] == 77.0
    assert snapshot["technical_extension_percentile"] == 66.0
    assert snapshot["evidence_confidence"] == 0.4
    assert snapshot["macro"]["macro_support"] == 0.0
    assert snapshot["health"]["legacy_fields_unchanged"] is True


def test_chart_points_merge_long_history_only_for_missing_days(monkeypatch):
    """P0-B：CoinGecko 优先，缺失日期才用 Coin Metrics 长历史市值补齐。"""
    import json

    from force_vector.valuation import shadow_adapter as adapter

    chart_payload = json.dumps(
        [
            {"date": "2026-12-14", "market_cap": 3_800_000_000.0},
            {"date": "2026-12-15", "market_cap": 3_900_000_000.0},
        ]
    )
    hist_payload = json.dumps(
        [
            {"date": "2020-09-18", "market_cap": 6_995_452_038.0},
            {"date": "2026-12-14", "market_cap": 1.0},
        ]
    )
    calls = {}

    def fake_chart(coin_id, db_path, switch=""):
        calls["chart"] = (coin_id, db_path, switch)
        return chart_payload

    def fake_record(db_path, source, category, sub_category, switch="", columns=""):
        calls["record"] = (source, category, sub_category, switch, columns)
        return {"timeseries": hist_payload}

    monkeypatch.setattr(adapter, "fetch_chart_timeseries_json", fake_chart)
    monkeypatch.setattr(adapter, "fetch_latest_record", fake_record)

    points = adapter._chart_points("uniswap", "/tmp/read-only.db")

    assert [point["date"] for point in points] == ["2020-09-18", "2026-12-14", "2026-12-15"]
    # 同日以 CoinGecko 为准，长历史不得覆盖
    assert points[1]["market_cap"] == pytest.approx(3_800_000_000.0)
    assert calls["record"] == (
        "coinmetrics",
        "coin",
        "mcap_hist_uniswap",
        "VALUATION_V2",
        "timeseries",
    )


def test_chart_points_tolerate_mcap_hist_backend_failure(monkeypatch):
    from force_vector.valuation import shadow_adapter as adapter

    monkeypatch.setattr(
        adapter,
        "fetch_chart_timeseries_json",
        lambda *args, **kwargs: '[{"date": "2026-12-15", "market_cap": 100.0}]',
    )

    def boom(*args, **kwargs):
        raise RuntimeError("dal unavailable")

    monkeypatch.setattr(adapter, "fetch_latest_record", boom)

    points = adapter._chart_points("uniswap", "/tmp/read-only.db")

    assert points == [{"date": "2026-12-15", "market_cap": 100.0}]
