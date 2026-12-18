# -*- coding: utf-8 -*-
"""forward 只读数据选择、新鲜度与 PIT 资格测试。"""

from pathlib import Path

import pytest
from force_vector.forward_valuation import data_adapter as data_adapter_module
from force_vector.forward_valuation.data_adapter import (
    ASSET_DATA_MAPPINGS,
    ForwardDataUnavailable,
    build_market_snapshot,
    select_latest_observation,
)


def _row(ts, value, source="coingecko"):
    return {"timestamp": ts, "metric_value": value, "source": source}


def test_select_latest_observation_excludes_future_business_periods():
    rows = [
        _row(1765929600, 100),  # 2025-12-17
        _row(1766016000, 110),  # 2025-12-18
        _row(1766102400, 120),  # 2025-12-19
    ]
    obs = select_latest_observation(rows, as_of="2025-12-18")
    assert obs["value"] == 110
    assert obs["data_at"] == "2025-12-18"
    assert obs["source"] == "coingecko"
    assert obs["is_imputed"] is False
    assert obs["pit_eligible"] is False


def test_same_latest_timestamp_conflict_returns_null_without_value_or_source_tiebreak():
    rows = [
        {**_row(1766000000, 100), "sub_category": "bitcoin", "metric_name": "price"},
        {**_row(1766016000, 101), "sub_category": "bitcoin", "metric_name": "price"},
        {**_row(1766016000, 108, "other"), "sub_category": "bitcoin", "metric_name": "price"},
    ]
    obs = select_latest_observation(rows, as_of="2025-12-18")
    assert obs["value"] is None
    assert obs["same_day_conflict"] is True
    assert obs["conflict"] is True
    assert obs["conflicting_values"] == [101.0, 108.0]
    assert obs["conflicting_sources"] == ["coingecko", "other"]


def test_missing_observation_returns_none_not_zero():
    assert select_latest_observation([], as_of="2026-12-18") is None
    assert select_latest_observation([_row(1799999999, 1)], as_of="2026-12-18") is None


def test_nonpositive_supply_and_zero_max_supply_are_unavailable():
    assert select_latest_observation([_row(1766016000, 0)], as_of="2025-12-18") is None
    assert (
        select_latest_observation([_row(1766016000, 0)], as_of="2025-12-18", positive=True) is None
    )


class _FakeReader:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def query(self, sub_category, metric_name, as_of):
        self.calls.append((sub_category, metric_name, as_of))
        return self.responses.get(metric_name, [])


def test_build_snapshot_uses_asset_mapping_and_marks_stale_data():
    mapping = ASSET_DATA_MAPPINGS["ETH"]
    ts = 1765756800  # 2025-12-15, three days before as_of
    reader = _FakeReader(
        {
            mapping["price_metric"]: [_row(ts, 1400)],
            mapping["market_cap_metric"]: [_row(ts, 170_000_000_000)],
            mapping["circulating_supply_metric"]: [_row(ts, 120_000_000)],
        }
    )
    snapshot = build_market_snapshot(reader, "ETH", as_of="2025-12-18")
    assert snapshot["price"] == 1400
    assert snapshot["market_cap"] == 170_000_000_000
    assert snapshot["circulating_supply"] == 120_000_000
    assert any(item.startswith("market_data_stale") for item in snapshot["degraded"])
    assert snapshot["strict_pit_eligible"] is False
    assert "release_or_vintage_not_verified" in snapshot["pit_warnings"]
    assert len(reader.calls) == 5


def test_optional_supply_conflict_and_staleness_are_explicit_degradations():
    mapping = ASSET_DATA_MAPPINGS["BTC"]
    current_ts = 1766016000
    stale_ts = 1765756800
    reader = _FakeReader(
        {
            mapping["price_metric"]: [_row(current_ts, 45000)],
            mapping["market_cap_metric"]: [_row(current_ts, 900_000_000_000)],
            mapping["circulating_supply_metric"]: [_row(current_ts, 20_000_000)],
            mapping["total_supply_metric"]: [
                _row(current_ts, 20_500_000, "a"),
                _row(current_ts, 20_600_000, "b"),
            ],
            mapping["max_supply_metric"]: [_row(stale_ts, 21_000_000)],
        }
    )
    snapshot = build_market_snapshot(reader, "BTC", as_of="2025-12-18")
    assert snapshot["total_supply"] is None
    assert snapshot["observations"]["total_supply"]["conflict"] is True
    assert "total_supply_conflict" in snapshot["degraded"]
    assert "market_data_stale:max_supply" in snapshot["degraded"]


def test_incomplete_snapshot_does_not_fill_missing_supply():
    mapping = ASSET_DATA_MAPPINGS["BTC"]
    reader = _FakeReader(
        {
            mapping["price_metric"]: [_row(1766016000, 45000)],
            mapping["market_cap_metric"]: [_row(1766016000, 900_000_000_000)],
        }
    )
    with pytest.raises(ForwardDataUnavailable, match="circulating_supply"):
        build_market_snapshot(reader, "BTC", as_of="2025-12-18")


def test_new_adapter_has_no_direct_database_connection():
    source = Path(data_adapter_module.__file__).read_text(encoding="utf-8")
    assert "sqlite3.connect" not in source
    assert "sys.path.insert" not in source


def test_unknown_asset_is_rejected_without_cross_asset_proxy():
    reader = _FakeReader({})
    with pytest.raises(ForwardDataUnavailable, match="no data mapping"):
        build_market_snapshot(reader, "XAU", as_of="2026-12-18")
