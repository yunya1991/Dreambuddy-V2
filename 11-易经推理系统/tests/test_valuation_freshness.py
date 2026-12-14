# -*- coding: utf-8 -*-
"""P0-05：数据/产出物新鲜度门禁测试。"""

from datetime import datetime, timezone

from force_vector.valuation.freshness import (
    evaluate_artifact_freshness,
    evaluate_input_freshness,
    filter_usable_inputs,
    ttl_hours_for,
)
from force_vector.valuation.health import evaluate_snapshot_health

NOW = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)


def test_frequency_aware_ttls_cover_daily_weekly_quarterly_and_monthly():
    assert ttl_hours_for("fees_uniswap") == 48
    assert ttl_hours_for("chart_bitcoin") == 48
    assert ttl_hours_for("GOLD_FUTURES_COMEX") == 10 * 24
    assert ttl_hours_for("LME_COPPER_STOCK") == 7 * 24
    assert ttl_hours_for("stock_financials_NVDA") == 120 * 24
    assert ttl_hours_for("q3_2026") == 120 * 24
    assert ttl_hours_for("INDPRO") == 45 * 24
    assert ttl_hours_for("CPIAUCSL") == 45 * 24


def test_monthly_period_uses_month_end_not_month_start():
    result = evaluate_input_freshness(
        sub_category="INDPRO", data_at="2026-10", now=NOW
    )
    assert result["data_at"] == "2026-10-31T00:00:00+00:00"
    assert result["fresh"] is True


def test_old_business_period_is_stale_even_if_collected_now():
    result = evaluate_input_freshness(
        sub_category="GOLD_FUTURES_COMEX",
        data_at="2026-10-01",
        observed_at=NOW.isoformat(),
        now=NOW,
    )

    assert result["fresh"] is False
    assert result["stale"] is True
    assert "stale_input" in result["degraded"]
    assert result["age_hours"] > 10 * 24
    assert result["basis"] == "data_at"


def test_fresh_daily_input_and_unknown_age():
    fresh = evaluate_input_freshness(
        sub_category="fees_uniswap", data_at="2026-12-12", now=NOW
    )
    assert fresh["fresh"] is True
    assert fresh["stale"] is False

    unknown = evaluate_input_freshness(sub_category="fees_uniswap", now=NOW)
    assert unknown["fresh"] is False
    assert unknown["usable"] is False
    assert "input_age_unknown" in unknown["degraded"]


def test_filter_usable_inputs_excludes_stale_and_unknown_but_keeps_history():
    inputs = [
        {"name": "fees", "sub_category": "fees_uniswap", "data_at": "2026-12-12"},
        {"name": "cot", "sub_category": "GOLD_FUTURES_COMEX", "data_at": "2026-09-01"},
        {"name": "tvl", "sub_category": "historical_tvl_aave", "data_at": None},
    ]

    result = filter_usable_inputs(inputs, now=NOW)

    assert [item["name"] for item in result["usable"]] == ["fees"]
    assert {item["name"] for item in result["stale"]} == {"cot"}
    assert {item["name"] for item in result["unknown"]} == {"tvl"}
    assert result["degraded"] == ["stale_input", "input_age_unknown"]


def test_artifact_generated_at_is_checked_independently_of_input_period():
    artifact = evaluate_artifact_freshness(
        {"generated_at": "2026-12-10T00:00:00+00:00"},
        now=NOW,
        ttl_hours=48,
    )
    assert artifact["stale"] is True
    assert artifact["age_hours"] == 84.0

    missing = evaluate_artifact_freshness({}, now=NOW)
    assert missing["fresh"] is False
    assert "artifact_timestamp_missing" in missing["degraded"]


def test_snapshot_health_marks_stale_inputs_and_degrades_status():
    snapshot = {
        "generated_at": NOW.isoformat(),
        "coins": {"A": {"available": True, "valuation_percentile": 20.0}},
        "sector_valuation_summary": {"waterlines": [{"sector": "DEX"}]},
        "valuation_inputs": [
            {"name": "fees", "sub_category": "fees_uniswap", "data_at": "2026-12-12"},
            {
                "name": "financials",
                "sub_category": "stock_financials_NVDA",
                "data_at": "2025-01-31",
            },
        ],
    }

    health = evaluate_snapshot_health(snapshot, now=NOW)

    assert health["status"] == "partial"
    assert health["stale_inputs"] == ["financials"]
    assert health["usable_inputs"] == ["fees"]
    assert "stale_input" in health["degraded"]
    assert health["freshness"]["artifact"]["fresh"] is True
