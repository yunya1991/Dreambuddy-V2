"""N2 跨场同命题单测（SPEC-29 §17.9）。"""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import pm_n2_cross_venue as n2  # noqa: E402
from pm_n2_cross_venue import (  # noqa: E402
    _daily_samples,
    _hourly_prices,
    _kalshi_mid,
    _kalshi_propositions,
    _poly_propositions,
)


def test_kalshi_cpi_rise_more_than_matches_poly_mom_threshold():
    poly = _poly_propositions(
        [
            {
                "market_uid": "polymarket:1",
                "question": "Will CPI be above 1.0% MoM in October 2026?",
                "close_time": "2026-11-10T12:00:00Z",
            }
        ]
    )
    kalshi = _kalshi_propositions(
        [
            {
                "ticker": "KXCPI-26OCT-T1.0",
                "title": "Will CPI rise more than 1.0% in October 2026?",
                "close_time": "2026-11-10T13:29:00Z",
                "series_ticker": "KXCPI",
            }
        ]
    )
    assert set(poly) & set(kalshi), "同命题（cpi/above/1.0/2026-10/mom）应匹配"
    key = next(iter(set(poly) & set(kalshi)))
    assert key == ("cpi", "above", 1.0, "2026-10", "mom")


def test_kalshi_unemployment_proposition():
    kalshi = _kalshi_propositions(
        [
            {
                "ticker": "KXU3-26OCT-T5.0",
                "title": "Will the unemployment rate (U-3) be above 5.0% in October?",
                "close_time": "2026-11-06T13:29:00Z",
                "series_ticker": "KXU3",
            }
        ]
    )
    assert ("u3", "above", 5.0, "2026-10", "rate") in kalshi


def test_kalshi_series_falls_back_to_event_ticker():
    kalshi = _kalshi_propositions(
        [
            {
                "ticker": "KXU3-26OCT-T5.0",
                "event_ticker": "KXU3-26OCT",
                "title": "Will the unemployment rate be above 5.0% in October 2026?",
                "close_time": "2026-11-06T13:29:00Z",
            }
        ]
    )
    assert next(iter(kalshi.values()))["series_ticker"] == "KXU3"


def test_kalshi_mid_dollars_and_cents():
    dollars = {
        "yes_bid": {"close_dollars": "0.0100"},
        "yes_ask": {"close_dollars": "0.0200"},
    }
    assert _kalshi_mid(dollars) == 0.015
    cents = {"yes_bid": {"close": "10"}, "yes_ask": {"close": "20"}}
    assert _kalshi_mid(cents) == 0.15
    fallback = {"price": {"close": "55"}}
    assert _kalshi_mid(fallback) == 0.55


def test_daily_samples_disp_and_forward_vol():
    poly = {hour: 0.5 + 0.01 * (hour % 5) for hour in range(0, 72)}
    kalshi = {hour: 0.4 + 0.01 * (hour % 5) for hour in range(0, 72)}
    samples = _daily_samples(poly, kalshi)
    assert len(samples) == 2  # 第 1、2 天有 disp，第 3 天无后续窗口
    assert all(abs(s["pm_cross_venue_disp"] - 0.1) < 1e-9 for s in samples)
    assert all(s["fwd_vol"] > 0 for s in samples)


def test_daily_samples_respects_min_points():
    poly = {0: 0.5, 1: 0.51}
    kalshi = {0: 0.4, 1: 0.41}
    assert _daily_samples(poly, kalshi) == []


def test_hourly_prices_aligns_by_hour():
    poly = [{"t": 3600, "p": 0.6}, {"t": 3700, "p": 0.61}]
    hourly = _hourly_prices(poly, venue="polymarket")
    assert hourly == {1: 0.61}


def test_poly_prices_splits_45_days_into_14_day_windows(monkeypatch):
    calls = []

    def fake_http(url):
        calls.append(url)
        return {"history": [{"t": len(calls), "p": 0.5}]}

    monkeypatch.setattr(n2, "_http_json", fake_http)
    points = n2._poly_prices("token", 0, 45 * 86400, {})
    assert len(calls) == 4
    assert [point["t"] for point in points] == [1, 2, 3, 4]
    assert all("startTs=0&endTs=3888000" not in url for url in calls)


def test_daily_samples_ignores_non_consecutive_forward_prices():
    poly = {0: 0.5, 1: 0.51, 2: 0.52, 24: 0.9, 26: 0.7, 27: 0.8}
    kalshi = {0: 0.4, 1: 0.41, 2: 0.42}
    assert _daily_samples(poly, kalshi) == []
