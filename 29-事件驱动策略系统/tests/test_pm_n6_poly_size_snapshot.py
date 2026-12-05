"""Polymarket 规模快照采集单测（SPEC-29 / P2）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
for _path in (BASE_DIR, BASE_DIR / "scripts"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import pm_n6_poly_size_snapshot as size  # noqa: E402


def test_select_size_priority_and_fallbacks():
    assert size.select_size({"volume24hr": 5, "openInterest": 9, "volumeNum": 100}) == {
        "size": 5.0,
        "source": "volume_24h",
    }
    assert size.select_size({"openInterest": "7", "volumeNum": "100"}) == {
        "size": 7.0,
        "source": "open_interest",
    }
    assert size.select_size({"volumeNum": "100"}) == {"size": 100.0, "source": "volume_total"}
    assert size.select_size({"liquidity": "3"}) == {"size": 3.0, "source": "liquidity"}
    assert size.select_size({}) is None
    assert size.select_size({"volume24hr": 0, "volumeNum": 0}) is None


def test_merge_snapshot_replaces_same_timestamp_and_sorts():
    series = [{"as_of_ts": 2, "size": 20.0}]
    series = size.merge_snapshot(series, {"as_of_ts": 1, "size": 10.0})
    series = size.merge_snapshot(series, {"as_of_ts": 2, "size": 22.0})
    assert [item["as_of_ts"] for item in series] == [1, 2]
    assert series[0]["size"] == pytest.approx(10.0)
    assert series[1]["size"] == pytest.approx(22.0)
