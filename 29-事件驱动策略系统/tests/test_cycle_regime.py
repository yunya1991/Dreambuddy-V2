"""M2 四象限 regime：as-of 扩张窗、软分类、稳定化、转移矩阵与案例回填。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.cycle_regime import (
    CycleRegime,
    backfill_case_regimes,
    build_cycle_regime,
    build_transition_matrix,
    quadrant_probabilities,
    stabilize_regimes,
)

UTC = timezone.utc


def _monthly(start_year: int, months: int, value) -> list[tuple[datetime, float]]:
    rows = []
    year, month = start_year, 1
    for i in range(months):
        rows.append(
            (datetime(year, month, 1, tzinfo=UTC), float(value(i) if callable(value) else value))
        )
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return rows


def _daily_dates(start: datetime, n: int) -> list[datetime]:
    return [start + timedelta(days=i) for i in range(n)]


def _raw(day: int, quadrant: str) -> dict:
    if quadrant == "unknown":
        return {"trade_date": f"2020-01-{day + 1:02d}", "quadrant": "unknown", "prob": None}
    probs = dict.fromkeys(("reflation", "recovery", "overheat", "stagflation"), 0.0)
    probs[quadrant] = 1.0
    growth = "up" if quadrant in ("recovery", "overheat") else "down"
    inflation = "up" if quadrant in ("overheat", "stagflation") else "down"
    return {
        "trade_date": f"2020-01-{day + 1:02d}",
        "quadrant": quadrant,
        "growth": growth,
        "inflation": inflation,
        "growth_score": 1.0 if growth == "up" else 0.0,
        "inflation_score": 1.0 if inflation == "up" else 0.0,
        "prob": probs,
    }


def test_quadrant_probability_mapping_and_normalization():
    prob = quadrant_probabilities(0.75, 0.25)
    assert prob == pytest.approx(
        {"reflation": 0.1875, "recovery": 0.5625, "overheat": 0.1875, "stagflation": 0.0625}
    )
    assert sum(prob.values()) == pytest.approx(1.0)
    assert quadrant_probabilities(None, 0.5) is None


def test_monthly_macro_uses_one_period_release_lag():
    engine = CycleRegime(
        indpro=_monthly(2010, 130, 100.0),
        cpi=_monthly(2010, 130, 100.0),
        icsa=[],
        min_history_days=365,
    )
    snap = engine.snapshot(datetime(2020, 2, 15, tzinfo=UTC))
    # 2020-02 观测要到 2020-03-01 才可用，因此最新仍为 2020-01。
    assert snap["components"]["indpro"]["source_date"] == "2020-01-01"
    assert snap["components"]["cpi"]["source_date"] == "2020-01-01"
    assert snap["revised"] is True
    assert "pmi_missing" in snap["degraded"]


def test_expanding_window_thresholds_ignore_future_values():
    as_of = datetime(2020, 1, 15, tzinfo=UTC)
    past = _monthly(2010, 120, lambda i: 100.0 + (i % 7))
    future = _monthly(2020, 12, 10000.0)
    common = {"icsa": [], "min_history_days": 365}
    baseline = CycleRegime(indpro=past, cpi=past, **common).snapshot(as_of)
    with_future = CycleRegime(indpro=past + future, cpi=past + future, **common).snapshot(as_of)
    assert baseline["growth_score"] == with_future["growth_score"]
    assert baseline["inflation_score"] == with_future["inflation_score"]
    assert (
        baseline["components"]["indpro"]["thresholds"]
        == with_future["components"]["indpro"]["thresholds"]
    )


def test_insufficient_history_returns_unknown_without_fabrication():
    engine = CycleRegime(
        indpro=_monthly(2019, 13, 100.0),
        cpi=_monthly(2019, 13, 100.0),
        icsa=[],
        min_history_days=1095,
    )
    snap = engine.snapshot(datetime(2020, 2, 15, tzinfo=UTC))
    assert snap["quadrant"] == "unknown"
    assert snap["prob"] is None
    assert "short_history" in snap["degraded"]
    assert snap["growth_score"] is None and snap["inflation_score"] is None


def test_two_day_confirmation_hysteresis_and_duration():
    raw = [
        _raw(0, "recovery"),
        _raw(1, "recovery"),
        _raw(2, "overheat"),
        _raw(3, "overheat"),
        _raw(4, "stagflation"),
        _raw(5, "recovery"),
        _raw(6, "recovery"),
    ]
    stable = stabilize_regimes(raw, confirmation_days=2)
    assert [row["quadrant"] for row in stable] == [
        "unknown",
        "recovery",
        "recovery",
        "overheat",
        "overheat",
        "overheat",
        "recovery",
    ]
    assert stable[3]["duration_days"] == 1
    assert stable[4]["duration_days"] == 2
    assert stable[6]["duration_days"] == 1


def test_transition_matrix_reports_counts_and_low_n_and_unknown_breaks_chain():
    history = [
        _raw(0, "recovery"),
        _raw(1, "recovery"),
        _raw(2, "overheat"),
        _raw(3, "unknown"),
        _raw(4, "stagflation"),
    ]
    matrix = build_transition_matrix(history, alpha=1.0)
    assert matrix["order"] == ["reflation", "recovery", "overheat", "stagflation"]
    assert matrix["counts"]["recovery"]["recovery"] == 1
    assert matrix["counts"]["recovery"]["overheat"] == 1
    assert matrix["counts"]["overheat"]["stagflation"] == 0  # unknown 隔断，不得跨洞连接
    assert matrix["prob"]["recovery"]["recovery"] == pytest.approx(1 / 3)
    assert sum(matrix["prob"]["recovery"].values()) == pytest.approx(1.0)
    assert "stagflation" in matrix["low_n"]["recovery"]


def test_cycle_regime_outputs_two_threshold_sensitivities():
    dates = _daily_dates(datetime(2020, 1, 15, tzinfo=UTC), 3)
    result = build_cycle_regime(
        indpro=_monthly(2010, 130, lambda i: 100.0 + (i % 11)),
        cpi=_monthly(2010, 130, lambda i: 100.0 + (i % 5)),
        icsa=[],
        dates=dates,
        min_history_days=365,
    )
    assert set(result["transitions"]) == {"p40_p60", "p30_p70"}
    assert result["daily"][0]["sensitivity"]["p30_p70"]["quadrant"] in {
        "reflation",
        "recovery",
        "overheat",
        "stagflation",
        "unknown",
    }


def test_backfill_case_regime_is_asof_and_idempotent():
    history = [_raw(0, "recovery"), _raw(1, "overheat")]
    cases = [
        {
            "case_id": "a",
            "release_at": "2020-01-02T12:00:00+00:00",
            "regime": None,
            "meta": {"degraded": ["regime_pending_m2", "nfci_missing"]},
        }
    ]
    once = backfill_case_regimes(cases, history)
    twice = backfill_case_regimes(once, history)
    assert once[0]["regime"]["quadrant"] == "overheat"
    assert "regime_pending_m2" not in once[0]["meta"]["degraded"]
    assert once == twice
