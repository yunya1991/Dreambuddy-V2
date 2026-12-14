# -*- coding: utf-8 -*-
"""P1-06：只读快照/价格对齐与非重叠远期收益测试。"""

from datetime import date, timedelta

import pytest

from force_vector.valuation import backtest_data as bd
from force_vector.valuation.backtest_data import (
    build_forward_return,
    select_nonoverlapping_events,
    snapshot_v2_waterline,
)


def test_snapshot_waterline_never_falls_back_to_legacy_percentile():
    coin = {
        "valuation_percentile": 95.0,
        "valuation_v2": {
            "composite": {
                "composite_allowed": False,
                "weighted_percentile": 99.0,
            }
        },
    }
    assert snapshot_v2_waterline(coin) is None
    coin["valuation_v2"]["composite"]["composite_allowed"] = True
    assert snapshot_v2_waterline(coin) == 99.0


def test_forward_return_uses_closed_prices_and_requires_horizon():
    start = date(2026, 1, 1)
    prices = [
        {"date": (start + timedelta(days=i)).isoformat(), "price": 100.0 + i}
        for i in range(45)
    ]
    result = build_forward_return(prices, "2026-01-01", horizon_days=30)
    assert result["entry_date"] == "2026-01-02"
    assert result["exit_date"] == "2026-01-31"
    assert result["forward_30d_return_pct"] == pytest.approx(
        (130.0 / 101.0 - 1.0) * 100.0
    )

    late = build_forward_return(prices, "2026-01-20", horizon_days=30)
    assert late is None


def test_nonoverlap_selection_prevents_inflated_n():
    events = [
        {"symbol": "UNI", "signal_date": "2026-01-01", "forward_30d_return_pct": -5},
        {"symbol": "UNI", "signal_date": "2026-01-10", "forward_30d_return_pct": -4},
        {"symbol": "UNI", "signal_date": "2026-02-01", "forward_30d_return_pct": -3},
        {"symbol": "AAVE", "signal_date": "2026-01-05", "forward_30d_return_pct": -2},
    ]
    selected = select_nonoverlapping_events(events, min_gap_days=30)
    assert {(e["symbol"], e["signal_date"]) for e in selected} == {
        ("UNI", "2026-01-01"),
        ("UNI", "2026-02-01"),
        ("AAVE", "2026-01-05"),
    }


def test_build_h2_dataset_drops_incomplete_and_overlapping(monkeypatch):
    events = [
        {"symbol": "UNI", "signal_date": "2026-01-01", "v2_waterline": 90},
        {"symbol": "UNI", "signal_date": "2026-01-10", "v2_waterline": 91},
        {"symbol": "UNI", "signal_date": "2026-02-01", "v2_waterline": 92},
    ]
    monkeypatch.setattr(bd, "load_snapshot_events", lambda *a, **k: (events, {}))
    monkeypatch.setattr(bd, "load_chart_prices", lambda *a, **k: [])

    def fake_forward(prices, signal_date, **kwargs):
        return {"forward_30d_return_pct": -1.0 if signal_date == "2026-01-01" else -2.0}

    monkeypatch.setattr(bd, "build_forward_return", fake_forward)
    dataset = bd.build_h2_dataset("unused", "unused.db")
    assert dataset["h2_events_nonoverlapping"] is True
    assert dataset["h2_forward_30d_returns_pct"] == [-1.0, -2.0]
    assert dataset["h2_raw_events"] == 3
    assert dataset["h2_selected_events"] == 2
