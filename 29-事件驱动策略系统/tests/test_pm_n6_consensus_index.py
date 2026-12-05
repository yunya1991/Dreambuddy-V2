"""多场 PM 加权共识 P1 评测单测（SPEC-29 / P1）。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
for _path in (BASE_DIR, BASE_DIR / "scripts"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import pm_n6_consensus_index as n6  # noqa: E402
from event_driven.pm_proposition import Proposition, extract_market_proposition  # noqa: E402

T_EVENT = 1_800_000_000
SNAPSHOT = T_EVENT - 24 * 3600


def _hourly(points: list[tuple[int, float]]) -> dict[int, float]:
    return {int(ts) // 3600: price for ts, price in points}


def _candles(points: list[tuple[int, float, float]]) -> list[dict]:
    return [
        {
            "end_period_ts": ts,
            "volume_fp": str(volume),
            "open_interest_fp": str(open_interest),
        }
        for ts, volume, open_interest in points
    ]


def _venue(
    name: str,
    price: float,
    *,
    close_ts: int = T_EVENT,
    candles: list[dict] | None = None,
    outcome: int | None = None,
    quote_ts: int = SNAPSHOT - 3600,
    size_series: list[dict] | None = None,
) -> dict:
    return {
        "venue": name,
        "uid": name,
        "close_ts": close_ts,
        "hourly": _hourly([(quote_ts, price)]),
        "candles": candles or [],
        "size_series": size_series or [],
        "outcome": outcome,
    }


def test_latest_quote_rejects_future_stale_and_settled_prices():
    hourly = _hourly([(SNAPSHOT - 3600, 0.3), (SNAPSHOT, 0.4), (SNAPSHOT + 3600, 0.9)])
    quote = n6.latest_quote(hourly, SNAPSHOT)
    assert quote is not None
    assert quote["price"] == pytest.approx(0.4)

    assert n6.latest_quote(_hourly([(SNAPSHOT - 25 * 3600, 0.3)]), SNAPSHOT) is None
    assert n6.latest_quote(_hourly([(SNAPSHOT - 3600, 1.0)]), SNAPSHOT) is None
    assert n6.latest_quote(_hourly([(SNAPSHOT + 3600, 0.3)]), SNAPSHOT) is None


def test_size_at_snapshot_is_pit_and_prefers_recent_volume():
    candles = _candles(
        [
            (SNAPSHOT - 30 * 3600, 500.0, 7.0),  # 超出 24h 窗，不计成交量
            (SNAPSHOT - 2 * 3600, 100.0, 10.0),
            (SNAPSHOT - 3600, 50.0, 20.0),
            (SNAPSHOT + 3600, 9999.0, 9999.0),  # 未来蜡烛，必须剔除
        ]
    )
    sized = n6.size_at_snapshot(candles, SNAPSHOT)
    assert sized is not None
    assert sized["size"] == pytest.approx(150.0)
    assert sized["source"] == "volume_24h"
    assert sized["snapshot_ts"] <= SNAPSHOT

    zero_volume = n6.size_at_snapshot(_candles([(SNAPSHOT - 3600, 0.0, 42.0)]), SNAPSHOT)
    assert zero_volume is not None
    assert zero_volume["size"] == pytest.approx(42.0)
    assert zero_volume["source"] == "open_interest"

    assert n6.size_at_snapshot(_candles([(SNAPSHOT + 3600, 1.0, 1.0)]), SNAPSHOT) is None


def test_proposition_key_matches_across_venues_and_keeps_value_hi():
    close = datetime(2026, 10, 15, tzinfo=timezone.utc)
    poly = extract_market_proposition("Core CPI MoM above 0.6% in October 2026?", close_time=close)
    kalshi = extract_market_proposition(
        "Will CPI Core rise more than 0.6% in October?", close_time=close
    )
    assert poly and kalshi
    assert n6.proposition_key(poly[0]) == n6.proposition_key(kalshi[0])

    ranged = Proposition("nfp", "between", 10.0, "2026-01", "wan", value_hi=12.5)
    single = Proposition("nfp", "between", 10.0, "2026-01", "wan")
    assert n6.proposition_key(ranged) != n6.proposition_key(single)


def test_consensus_for_key_builds_weighted_schemes():
    key = ("cpi", "above", 0.6, "2026-10", "core_mom", None)
    venues = [
        _venue("polymarket", 0.2, candles=_candles([(SNAPSHOT - 3600, 900.0, 0.0)])),
        _venue("kalshi", 0.8, candles=_candles([(SNAPSHOT - 3600, 100.0, 0.0)]), outcome=0),
    ]
    record = n6.consensus_for_key(key, T_EVENT, venues, snapshot_sec=24 * 3600, cap=0.7)
    assert record["status"] == "ok"
    assert record["sizes_used"] is True
    assert record["snapshot_ts"] == SNAPSHOT
    assert record["consensus"]["W2"]["p_mkt"] == pytest.approx(0.35)
    assert record["consensus"]["W3"]["weights"] == pytest.approx([0.7, 0.3])
    assert record["p_mkt"] == pytest.approx(0.38)
    assert record["outcome"] == 0


def test_consensus_for_key_degrades_to_equal_without_size():
    key = ("cpi", "above", 0.6, "2026-10", "core_mom", None)
    venues = [
        _venue("polymarket", 0.2),
        _venue("kalshi", 0.8, candles=_candles([(SNAPSHOT - 3600, 100.0, 0.0)])),
    ]
    record = n6.consensus_for_key(key, T_EVENT, venues, snapshot_sec=24 * 3600)
    assert record["sizes_used"] is False
    assert "size_missing" in record["degraded"]
    assert record["p_mkt"] == pytest.approx(0.5)


def test_consensus_for_key_needs_two_valid_venues():
    key = ("cpi", "above", 0.6, "2026-10", "core_mom", None)
    venues = [
        _venue("polymarket", 0.3),
        _venue("kalshi", 0.7, close_ts=SNAPSHOT),  # 快照时已停止交易
    ]
    record = n6.consensus_for_key(key, T_EVENT, venues, snapshot_sec=24 * 3600)
    assert record["status"] == "insufficient_venues"
    assert record["valid_venues"] == 1
    assert record["skipped"][0]["reason"] == "closed_at_snapshot"

    post_event = [
        _venue("polymarket", 0.3),
        _venue("kalshi", 0.7, quote_ts=SNAPSHOT + 3600),
    ]
    record = n6.consensus_for_key(key, T_EVENT, post_event, snapshot_sec=24 * 3600)
    assert record["status"] == "insufficient_venues"


def _flat_record(index: int, outcome: int) -> dict:
    return {
        "event_ts": index,
        "outcome": outcome,
        "consensus": {scheme: {"p_mkt": 0.5} for scheme in n6.SCHEME_ORDER},
        "venues": [],
    }


def test_expanding_brier_prefers_equal_on_tie():
    records = [_flat_record(index, index % 2) for index in range(10)]
    result = n6.expanding_brier(records, warmup=5)
    assert result["status"] == "ok"
    assert all(value == pytest.approx(0.25) for value in result["static"].values())
    assert result["adaptive"] == pytest.approx(0.25)
    assert set(result["adaptive_picks"]) == {"W0"}


def test_expanding_brier_selection_uses_only_past():
    def record(index: int, p_equal: float, p_weighted: float, outcome: int) -> dict:
        return {
            "event_ts": index,
            "outcome": outcome,
            "consensus": {
                "W0": {"p_mkt": p_equal},
                "W1": {"p_mkt": p_equal},
                "W2": {"p_mkt": p_weighted},
                "W3": {"p_mkt": p_weighted},
            },
            "venues": [],
        }

    # warmup 内 W2/W3 完美、W0/W1 全错；样本外相反。选择器只能用历史，
    # 同分按 W0→W3 顺序取 W2，于是样本外全错，证明没有用未来信息挑方案。
    records = [record(index, 1.0, 0.0, 0) for index in range(5)]
    records += [record(index, 1.0, 0.0, 1) for index in range(5, 10)]
    result = n6.expanding_brier(records, warmup=5)
    assert result["adaptive"] == pytest.approx(1.0)
    assert result["adaptive_counts"]["W2"] == 5
    assert result["static"]["W0"] == pytest.approx(0.0)


def test_gates_fail_honestly_on_small_sample():
    coverage = n6._coverage_gate(2, 100)
    assert coverage["pass"] is False
    assert coverage["flag"] == "insufficient_multi_venue"

    dispersion = n6.dispersion_gate([{"event_ts": 1, "disp": 0.1, "fwd_vol": 0.1}])
    assert dispersion["pass"] is False
    assert dispersion["reason"] == "insufficient_sample"

    pit = n6.pit_gate(
        [{"snapshot_ts": SNAPSHOT, "key": ["x"], "venues": [{"venue": "kalshi", "size": None}]}]
    )
    assert pit["pass"] is True
    assert pit["size_missing_venues"] == 1


def test_pit_gate_detects_future_size_snapshot():
    record = {
        "snapshot_ts": SNAPSHOT,
        "key": ["x"],
        "venues": [{"venue": "kalshi", "size": 10.0, "size_ts": SNAPSHOT + 1}],
    }
    gate = n6.pit_gate([record])
    assert gate["pass"] is False
    assert gate["violations"][0]["venue"] == "kalshi"


def test_dispersion_gate_detects_stable_positive_ic():
    records = [
        {"event_ts": index, "disp": index / 100.0, "fwd_vol": index / 100.0} for index in range(40)
    ]
    gate = n6.dispersion_gate(records, min_n=30)
    assert gate["pass"] is True
    assert gate["ic"] == pytest.approx(1.0)
    assert gate["positive_windows"] == 4


def test_poly_size_snapshot_after_event_is_rejected():
    key = ("cpi", "above", 0.6, "2026-10", "core_mom", None)
    venues = [
        _venue(
            "polymarket",
            0.2,
            size_series=[{"as_of_ts": SNAPSHOT + 1, "size": 1000.0, "source": "volume_total"}],
        ),
        _venue("kalshi", 0.8, candles=_candles([(SNAPSHOT - 3600, 100.0, 0.0)])),
    ]
    record = n6.consensus_for_key(key, T_EVENT, venues, snapshot_sec=24 * 3600)
    assert record["sizes_used"] is False
    assert "size_missing" in record["degraded"]
    poly = next(venue for venue in record["venues"] if venue["venue"] == "polymarket")
    assert poly["size_note"] == "size_snapshot_after_event"


def test_poly_size_snapshot_before_event_is_used():
    key = ("cpi", "above", 0.6, "2026-10", "core_mom", None)
    venues = [
        _venue(
            "polymarket",
            0.2,
            size_series=[{"as_of_ts": SNAPSHOT - 86400, "size": 900.0, "source": "volume_total"}],
        ),
        _venue("kalshi", 0.8, candles=_candles([(SNAPSHOT - 3600, 100.0, 0.0)])),
    ]
    record = n6.consensus_for_key(key, T_EVENT, venues, snapshot_sec=24 * 3600)
    assert record["sizes_used"] is True
    assert record["consensus"]["W2"]["p_mkt"] == pytest.approx(0.35)
    poly = next(venue for venue in record["venues"] if venue["venue"] == "polymarket")
    assert poly["size_source"] == "volume_total"
    assert poly["size_ts"] == SNAPSHOT - 86400


def test_weighting_gate_requires_no_worse_than_equal_and_single():
    passing = {
        "status": "ok",
        "static": {"W0": 0.2, "W1": 0.2, "W2": 0.2, "W3": 0.2},
        "best_single_brier": 0.25,
    }
    assert n6.weighting_gate(passing)["pass"] is True

    worse_than_equal = {
        "status": "ok",
        "static": {"W0": 0.2, "W1": 0.3, "W2": 0.3, "W3": 0.3},
        "best_single_brier": 0.25,
    }
    assert n6.weighting_gate(worse_than_equal)["pass"] is False

    insufficient = n6.weighting_gate({"status": "insufficient_sample"})
    assert insufficient["pass"] is False
    assert insufficient["reason"] == "insufficient_sample"
