# -*- coding: utf-8 -*-
"""贵金属/利率估值方法计算测试（P1 第一批）。"""

import math

import pytest
from force_vector.valuation.traditional_methods import (
    build_cot_z,
    build_gold_silver_ratio,
    build_rate_percentile,
    build_real_rate_anchor,
)


def _weekly(start, n, step=7):
    import datetime as dt

    base = dt.date(2024, 1, 1)
    return [(base + dt.timedelta(days=step * i)).isoformat() for i in range(n)]


def test_rate_percentile_reverse_makes_high_yield_cheap():
    dates = _weekly("2024-01-01", 20)
    points = [{"date": day, "value": 2.0 + i * 0.1} for i, day in enumerate(dates)]

    result, history = build_rate_percentile(
        "real_rate", points, as_of=None, min_weeks=12, confidence=0.6
    )

    assert result.available is True
    assert result.raw == pytest.approx(3.9)
    # 最高实际利率：反向后应为 0（最便宜），而不是 100（贵）。
    assert result.vertical_percentile == pytest.approx(0.0)
    assert result.normalized_percentile == pytest.approx(0.0)
    assert result.sample_size == 20
    assert len(history) == 20


def test_signed_rates_and_cot_keep_zero_and_negative_observations():
    dates = _weekly("2024-01-01", 20)
    points = [{"date": day, "value": -1.0 + i * 0.2} for i, day in enumerate(dates)]

    result, history = build_rate_percentile(
        "real_rate", points, as_of=None, min_weeks=12, confidence=0.6
    )

    assert result.available is True
    assert result.raw == pytest.approx(2.8)
    assert len(history) == 20
    assert history[0] == pytest.approx(-1.0)
    assert 0.0 in history

    cot_points = [
        {"date": day, "value": -100.0 + i * 10.0} for i, day in enumerate(_weekly("2023-01-02", 80))
    ]
    cot, cot_history = build_cot_z(cot_points)
    assert cot.available is True
    assert cot.raw is not None
    assert all(math.isfinite(value) for value in cot_history)


def test_rate_percentile_insufficient_history_is_unavailable():
    dates = _weekly("2024-01-01", 8)
    points = [{"date": day, "value": 2.0} for day in dates]

    result, history = build_rate_percentile(
        "term_spread", points, as_of=None, min_weeks=12, confidence=0.6
    )

    assert result.available is False
    assert result.vertical_percentile is None
    assert result.normalized_percentile is None
    assert "insufficient_history" in result.degraded
    assert history == []


def test_gold_silver_ratio_direction_differs_for_xau_and_xag():
    gold_days = _weekly("2024-01-01", 20)
    gold = [{"date": day, "value": 2000.0} for day in gold_days]
    silver = [{"date": day, "value": 23.8 - i * 0.2} for i, day in enumerate(gold_days)]

    xau, _ = build_gold_silver_ratio("XAU", gold, silver, min_weeks=12)
    xag, _ = build_gold_silver_ratio("XAG", gold, silver, min_weeks=12)

    assert xau.available and xag.available
    assert xau.raw == pytest.approx(2000.0 / 20.0)
    # 金银比随银价下跌而上升：对黄金是相对贵，对白银是相对便宜。
    assert xau.vertical_percentile > 80
    assert xag.vertical_percentile < 20


def test_gold_silver_ratio_not_emitted_for_xpt():
    result, history = build_gold_silver_ratio("XPT", [], [], min_weeks=12)
    assert result.available is False
    assert "not_applicable" in result.degraded
    assert history == []


def test_cot_z_requires_52_weeks_and_emits_z_history():
    dates = _weekly("2023-01-02", 80)
    points = [{"date": day, "value": float(i % 10)} for i, day in enumerate(dates)]

    result, history = build_cot_z(points, min_weeks=52)

    assert result.available is True
    assert result.raw is not None
    assert result.sample_size >= 12
    assert len(history) == result.sample_size
    assert all(math.isfinite(value) for value in history)


def test_cot_z_unavailable_with_only_15_weeks():
    dates = _weekly("2024-01-01", 15)
    points = [{"date": day, "value": 100.0 + i} for i, day in enumerate(dates)]

    result, history = build_cot_z(points, min_weeks=52)

    assert result.available is False
    assert result.raw is None
    assert result.vertical_percentile is None
    assert history == []
    assert "insufficient_history" in result.degraded


def test_real_rate_anchor_walk_forward_deviation_no_lookahead():
    n = 90
    dates = _weekly("2023-01-02", n)
    rates = [{"date": day, "value": 1.0 + 0.01 * i} for i, day in enumerate(dates)]
    # 精确的负相关关系：log(P) = 8 - 2r，滚动残差应接近 0。
    prices = [
        {"date": day, "value": math.exp(8.0 - 2.0 * (1.0 + 0.01 * i))}
        for i, day in enumerate(dates)
    ]

    result, history = build_real_rate_anchor(prices, rates, min_weeks=52, max_weeks=180, as_of=None)

    assert result.available is True
    assert abs(result.raw) < 1e-6
    assert result.sample_size == n - 52 + 1
    assert len(history) == n - 52 + 1
    assert "regression_unstable" not in result.degraded


def test_real_rate_anchor_insufficient_overlap_is_unavailable():
    dates = _weekly("2024-01-01", 30)
    prices = [{"date": day, "value": 2000.0} for day in dates]
    rates = [{"date": day, "value": 2.0} for day in dates]

    result, history = build_real_rate_anchor(prices, rates, min_weeks=52, max_weeks=180)

    assert result.available is False
    assert result.raw is None
    assert history == []
    assert "insufficient_history" in result.degraded


def test_weekly_pairing_tolerates_holiday_date_mismatch():
    from datetime import date as dt_date

    from force_vector.valuation.traditional_methods import _pair_by_week

    prices = [(dt_date(2026, 12, 14), 2000.0), (dt_date(2026, 12, 21), 2010.0)]
    rates = [(dt_date(2026, 12, 15), 1.8), (dt_date(2026, 12, 22), 1.9)]

    pairs = _pair_by_week(prices, rates)

    assert len(pairs) == 2
    assert pairs[0][1:] == (2000.0, 1.8)
    assert pairs[1][1:] == (2010.0, 1.9)


def test_cot_history_mode_keeps_all_report_dates():
    from data_center.collectors.finance.cftc_cot_collector import CftcCotCollector

    cfg = {
        "exchange": "COMMODITY EXCHANGE",
        "contract": "GOLD",
        "sub_category": "GOLD_FUTURES_COMEX",
    }
    rows = [
        {
            "report_date_as_yyyy_mm_dd": f"2026-01-{day:02d}",
            "market_and_exchange_names": "COMMODITY EXCHANGE INC.",
            "contract_market_name": "GOLD",
            "noncomm_positions_long_all": 100,
            "noncomm_positions_short_all": 40,
            "comm_positions_long_all": 50,
            "comm_positions_short_all": 90,
            "open_interest_all": 1000,
        }
        for day in (6, 13, 20)
    ]

    latest_only = CftcCotCollector._build_records(rows, "gold", cfg)
    history = CftcCotCollector._build_records(rows, "gold", cfg, latest_only=False)

    assert len(latest_only) == 1
    assert len(history) == 3
    assert sorted(record.metrics["date"] for record in history) == [
        "2026-01-06",
        "2026-01-13",
        "2026-01-20",
    ]


def test_traditional_adapter_dispatches_precious_metals_and_marks_stale(monkeypatch):
    from force_vector.valuation import shadow_adapter as adapter

    days = _weekly("2024-01-01", 60)
    series = [{"date": day, "value": 2000.0 + i} for i, day in enumerate(days)]

    def fake_records(db_path, source, category, sub_category, switch="", columns=""):
        if sub_category == "XAU":
            return [
                {
                    "metrics": "{}",
                    "timeseries": __import__("json").dumps(
                        [{"date": p["date"], "close_usd": 2000.0 + i} for i, p in enumerate(series)]
                    ),
                }
            ]
        if sub_category == "XAG":
            return [
                {
                    "metrics": "{}",
                    "timeseries": __import__("json").dumps(
                        [{"date": p["date"], "close_usd": 24.0} for p in series]
                    ),
                }
            ]
        if sub_category == "DFII10":
            return [
                {
                    "metrics": "{}",
                    "timeseries": __import__("json").dumps(
                        [{"date": p["date"], "value": 2.0} for p in series]
                    ),
                }
            ]
        if sub_category == "GOLD_FUTURES_COMEX":
            return [
                {
                    "metrics": "{}",
                    "timeseries": __import__("json").dumps(
                        [{"date": p["date"], "noncomm_net": 1000 + i} for i, p in enumerate(series)]
                    ),
                }
            ]
        return []

    monkeypatch.setattr(adapter, "fetch_all_records", fake_records)

    methods, extras = adapter.build_shadow_methods(
        "XAU", asset_class="precious_metal", as_of=days[-1]
    )

    by_name = {method.method: method for method in methods}
    assert set(by_name) == {"real_rate_anchor", "gold_silver_ratio", "mining_cost", "cot_z"}
    assert by_name["gold_silver_ratio"].available is True
    assert by_name["mining_cost"].available is False
    assert "no_source" in by_name["mining_cost"].degraded
    # 只有 60 周 COT，不满足 52 周原始观测？这里恰好 60 周，z 序列仅 49 个，
    # 满足 12 个 z 样本；确认接线读取的是 noncomm_net 而不是 value。
    assert by_name["cot_z"].raw is not None
    assert extras["bootstrap_histories"]["gold_silver_ratio"]


def test_xag_ratio_uses_xau_numerator_not_silver_twice(monkeypatch):
    import json

    from force_vector.valuation import shadow_adapter as adapter

    days = _weekly("2024-01-01", 60)

    def fake_records(db_path, source, category, sub_category, switch="", columns=""):
        value = {"XAU": 2000.0, "XAG": 25.0}.get(sub_category)
        if value is None:
            return []
        payload = [{"date": day, "close_usd": value} for day in days]
        return [{"metrics": "{}", "timeseries": json.dumps(payload)}]

    monkeypatch.setattr(adapter, "fetch_all_records", fake_records)

    methods, _ = adapter.build_shadow_methods("XAG", asset_class="precious_metal", as_of=days[-1])
    ratio = next(method for method in methods if method.method == "gold_silver_ratio")

    assert ratio.available is True
    assert ratio.raw == pytest.approx(80.0)


def test_traditional_adapter_preserves_negative_rate_values(monkeypatch):
    import json

    from force_vector.valuation import shadow_adapter as adapter

    days = _weekly("2023-01-02", 130)

    def fake_records(db_path, source, category, sub_category, switch="", columns=""):
        if sub_category != "DFII10":
            return []
        payload = [{"date": day, "value": -1.0 + i * 0.01} for i, day in enumerate(days)]
        return [{"metrics": "{}", "timeseries": json.dumps(payload)}]

    monkeypatch.setattr(adapter, "fetch_all_records", fake_records)

    methods, _ = adapter.build_shadow_methods("TLT", asset_class="rates_credit", as_of=days[-1])
    real_rate = next(method for method in methods if method.method == "real_rate")
    assert real_rate.available is True
    assert real_rate.raw == pytest.approx(0.29)
    assert real_rate.sample_size == 130


def test_traditional_adapter_rates_credit_emits_three_methods(monkeypatch):
    import json

    from force_vector.valuation import shadow_adapter as adapter

    days = _weekly("2023-01-02", 130)

    def fake_records(db_path, source, category, sub_category, switch="", columns=""):
        value = {"DFII10": 2.0, "T10Y2Y": 0.5, "BAMLH0A0HYM2": 3.0}[sub_category]
        payload = [{"date": day, "value": value + i * 0.001} for i, day in enumerate(days)]
        return [{"metrics": "{}", "timeseries": json.dumps(payload)}]

    monkeypatch.setattr(adapter, "fetch_all_records", fake_records)

    methods, extras = adapter.build_shadow_methods(
        "TLT", asset_class="rates_credit", as_of=days[-1]
    )

    assert {method.method for method in methods} == {
        "real_rate",
        "term_spread",
        "credit_spread",
    }
    assert all(method.available for method in methods)
    assert len(extras["bootstrap_histories"]) == 3
