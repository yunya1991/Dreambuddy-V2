"""M2 analog_forecast：缺失维、象限过滤、收缩、退化与周期先验。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from event_driven.analog_forecast import (
    DEFAULT_WEIGHTS,
    analog_forecast,
    analog_sensitivity,
    cycle_prior,
    min_n_for_event,
    parallel_forecast,
    scenario_label,
)

UTC = timezone.utc
AS_OF = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _case(
    idx: str,
    *,
    days_old: int = 100,
    event_type: str = "other",
    bucket: str = "us_index",
    quadrant: str = "recovery",
    ma200: float = 0.1,
    vol: float = 0.5,
    car1: float = 0.01,
    car20: float = 0.02,
    phase: str = "pre",
    pm: float | None = None,
    consensus: float | None = None,
    actual: float | None = None,
    event_subtype: str | None = None,
    snapshot_as_of: datetime = AS_OF,
) -> dict:
    release = AS_OF - timedelta(days=days_old)
    return {
        "case_id": idx,
        "event_type": event_type,
        "event_subtype": event_subtype,
        "bucket": bucket,
        "release_at": release.isoformat(),
        "phase": phase,
        "consensus": consensus,
        "actual": actual,
        "surprise": None if consensus is None or actual is None else actual - consensus,
        "surprise_z": None,
        "pm_implied_bps": pm,
        "features": {"ma200_dev_pct": ma200, "vol_20d_pct_rank": vol, "corr_cluster": None},
        "regime": {
            "quadrant": quadrant,
            "prob": {
                q: float(q == quadrant)
                for q in ("reflation", "recovery", "overheat", "stagflation")
            },
        },
        "prediction": {"direction": "long"},
        "outcome": {
            "car_1d": car1,
            "car_5d": car1 * 2,
            "car_20d": car20,
            "car_60d": car1 * 4,
            "label": "up" if car20 >= 0.005 else ("down" if car20 <= -0.005 else "neutral"),
        },
        "meta": {"as_of": snapshot_as_of.isoformat()},
    }


def _target(**overrides) -> dict:
    target = {
        "case_id": "target",
        "event_type": "other",
        "bucket": "us_index",
        "release_at": (AS_OF + timedelta(days=1)).isoformat(),
        "phase": "pre",
        "surprise_z": None,
        "pm_implied_bps": None,
        "features": {"ma200_dev_pct": 0.1, "vol_20d_pct_rank": 0.5, "corr_cluster": None},
        "regime": {"quadrant": "recovery", "prob": {"recovery": 1.0}},
        "prediction": {"direction": "long"},
        "outcome": None,
        "meta": {"as_of": AS_OF.isoformat()},
    }
    target.update(overrides)
    return target


def test_missing_dimensions_drop_and_weights_renormalize():
    cases = [_case(str(i), days_old=30 + i, ma200=0.1 + i * 0.01) for i in range(8)]
    result = analog_forecast(_target(), cases)
    assert result["baseline"] == "analog"
    assert result["dimensions"] == ["ma200_dev_pct", "vol_20d_pct_rank", "phase"]
    assert result["weights"] == pytest.approx(
        {"ma200_dev_pct": 0.5, "vol_20d_pct_rank": 0.25, "phase": 0.25}
    )
    assert sum(result["weights"].values()) == pytest.approx(1.0)
    assert {"surprise_z_missing", "pm_missing", "corr_cluster_missing"} <= set(result["degraded"])
    assert result["weight_status"] == "待标定"
    assert DEFAULT_WEIGHTS["surprise_z"] == 0.25


def test_quadrant_mismatch_future_and_later_snapshot_are_excluded():
    cases = [
        _case("keep-a", days_old=30, ma200=0.1),
        _case("keep-b", days_old=40, ma200=0.2),
        _case("wrong-quadrant", days_old=20, quadrant="overheat", ma200=0.1),
        _case("future", days_old=-2, ma200=0.1),
        _case("later-snapshot", days_old=10, snapshot_as_of=AS_OF + timedelta(days=1)),
    ]
    result = analog_forecast(_target(), cases, k=2, min_neighbors=2, min_n=2)
    assert result["n_pool"] == 2
    assert {row["case_id"] for row in result["neighbors"]} == {"keep-a", "keep-b"}


def test_low_n_uses_unconditional_baseline():
    cases = [_case(str(i), days_old=30 + i, quadrant="overheat", car1=-0.02) for i in range(3)]
    result = analog_forecast(_target(), cases, k=4, min_neighbors=2, min_n=4)
    assert result["baseline"] == "unconditional"
    assert result["n"] == 3
    assert "low_n" in result["degraded"]
    assert {row["case_id"] for row in result["neighbors"]} == {"0", "1", "2"}
    assert result["horizons"]["1d"]["p50"] == pytest.approx(-0.02)


def test_k_below_12_shrinks_20pct_to_unconditional_distribution():
    matching = [_case(f"m{i}", days_old=30 + i, car1=1.0) for i in range(8)]
    others = [_case(f"o{i}", days_old=30 + i, quadrant="overheat", car1=-1.0) for i in range(8)]
    result = analog_forecast(_target(), matching + others)
    assert result["baseline"] == "analog"
    assert result["n"] == 8
    assert "shrink_20pct" in result["degraded"]
    # 近邻中位数 1.0，无条件中位数 -1.0 → 0.8*1 + 0.2*(-1)。
    assert result["horizons"]["1d"]["p50"] == pytest.approx(0.6)


def test_time_decay_reports_effective_sample_size():
    cases = [
        _case("recent", days_old=1, car1=0.02),
        _case("old", days_old=round(365.25 * 5), car1=-0.02),
    ]
    result = analog_forecast(_target(), cases, k=2, min_neighbors=2, min_n=2)
    assert result["n_eff"] == pytest.approx(1.8, abs=0.002)
    assert result["horizons"]["1d"]["n"] == 2
    no_decay = analog_forecast(_target(), cases, k=2, min_neighbors=2, min_n=2, time_decay=False)
    assert no_decay["n_eff"] == pytest.approx(2.0)


def test_p0_min_n_and_sensitivity_matrix():
    assert min_n_for_event("cpi") == 20
    assert min_n_for_event("nfp") == 20
    assert min_n_for_event("fomc") == 20
    assert min_n_for_event("pmi") == 8
    cases = [_case(str(i), days_old=30 + i, pm=10.0 + i) for i in range(8)]
    target = _target(pm_implied_bps=12.0)
    variants = analog_sensitivity(target, cases)
    assert set(variants) == {"baseline", "no_pm", "equal_weights", "no_time_decay"}
    assert variants["baseline"]["time_decay"] is True
    assert variants["no_time_decay"]["time_decay"] is False


def _matrix() -> dict:
    order = ["reflation", "recovery", "overheat", "stagflation"]
    counts = {q: dict.fromkeys(order, 0) for q in order}
    counts["recovery"]["overheat"] = 9
    prob = {q: dict.fromkeys(order, 0.0) for q in order}
    prob["recovery"]["overheat"] = 1.0
    return {
        "order": order,
        "counts": counts,
        "row_n": {"recovery": 9},
        "prob": prob,
        "low_n": {q: [] for q in order},
    }


def test_cycle_prior_uses_next_quadrant_mixture_and_medians():
    cases = [
        _case("hot-1", quadrant="overheat", car1=0.03),
        _case("hot-2", quadrant="overheat", car1=0.05),
        _case("recovery", quadrant="recovery", car1=-0.04),
    ]
    result = cycle_prior(_target(), cases, _matrix())
    assert result["next_quadrant"]["overheat"] == pytest.approx(1.0)
    assert result["n"] == 2  # recovery 的下一象限概率为 0，不混入分布
    assert result["horizons"]["1d"]["p50"] == pytest.approx(0.03)
    assert result["per_quadrant"]["overheat"]["n"] == 2
    assert result["per_quadrant"]["overheat"]["horizons"]["1d"]["p50"] == pytest.approx(0.04)
    assert "low_n" in result["degraded"]


def test_current_analog_cycle_are_parallel_not_fused():
    cases = [_case(str(i), days_old=30 + i) for i in range(8)]
    result = parallel_forecast(_target(), cases, _matrix())
    assert set(result) == {"current", "analog", "cycle"}
    assert result["current"] == {"direction": "long"}
    assert result["analog"]["method"] == "analog"
    assert result["cycle"]["method"] == "cycle_prior"


def test_direction_probabilities_cover_three_states():
    cases = [
        _case("up", days_old=30, car20=0.02),
        _case("down", days_old=40, car20=-0.02),
    ]
    result = analog_forecast(_target(), cases, k=2, min_neighbors=2, min_n=2, time_decay=False)
    assert result["direction_prob"] == pytest.approx({"up": 0.5, "down": 0.5, "neutral": 0.0})


def test_no_history_returns_none_availability_not_exception():
    result = analog_forecast(_target(), [])
    assert result["availability"] == "none"
    assert result["n"] == 0
    assert "no_data" in result["degraded"]
    assert result["horizons"]["60d"]["p50"] is None


def test_scenario_distributions_require_consensus_and_preserve_weighted_samples():
    cases = [
        _case("above-a", days_old=30, consensus=1.0, actual=2.0, car20=0.02),
        _case("above-b", days_old=40, consensus=1.0, actual=1.5, car20=-0.02),
        _case("inline", days_old=50, consensus=1.0, actual=1.0, car20=0.0),
        _case("below", days_old=60, consensus=1.0, actual=0.5, car20=-0.01),
        _case("unlabeled", days_old=70, actual=100.0, car20=0.5),
    ]
    result = analog_forecast(_target(), cases, k=5, min_neighbors=2, min_n=2, time_decay=False)

    assert result["direction_prob"]["up"] > 0  # 原 analog 输出仍存在
    assert result["scenario_coverage"] == {"labeled": 4, "unlabeled": 1}
    above = result["scenario_distributions"]["above"]
    assert above["n"] == 2
    assert above["direction_prob"] == {"up": 0.5, "down": 0.5, "neutral": 0.0}
    assert [s["weight"] for s in above["samples"]] == pytest.approx([0.5, 0.5])
    assert {s["case_id"] for s in above["samples"]} == {"above-a", "above-b"}
    by_id = {s["case_id"]: s for s in above["samples"]}
    assert by_id["above-a"]["returns"]["20d"] == 0.02
    assert result["scenario_distributions"]["in_line"]["n"] == 1
    assert result["scenario_distributions"]["below"]["n"] == 1


def test_scenario_actual_sign_does_not_replace_missing_consensus():
    result = analog_forecast(
        _target(),
        [_case("actual-only", consensus=None, actual=100.0)],
        min_neighbors=1,
        min_n=1,
    )
    assert result["scenario_distributions"] == {
        "above": None,
        "in_line": None,
        "below": None,
    }
    assert result["scenario_reasons"] == {
        "above": "scenario_unlabeled",
        "in_line": "scenario_unlabeled",
        "below": "scenario_unlabeled",
    }


def test_scenario_reasons_none_when_scenario_has_data():
    cases = [
        _case("above-a", days_old=30, consensus=1.0, actual=2.0, car20=0.02),
        _case("above-b", days_old=40, consensus=1.0, actual=1.5, car20=-0.02),
    ]
    result = analog_forecast(_target(), cases, k=5, min_neighbors=2, min_n=2, time_decay=False)
    assert result["scenario_reasons"]["above"] is None
    assert result["scenario_reasons"]["in_line"] == "scenario_unlabeled"
    assert result["scenario_reasons"]["below"] == "scenario_unlabeled"


# ---- P2 #1: FOMC 场景标注（decision → above/in_line/below）----
# FOMC 无 consensus forecast，场景由决议（event_subtype=decision）标注：
#   hike → above, hold → in_line, cut → below。
# 不得用 actual 正负号代替（AC-2），决议缺失时保持 unlabeled。


@pytest.mark.parametrize(
    "decision,expected",
    [("hike", "above"), ("hold", "in_line"), ("cut", "below")],
)
def test_scenario_label_fomc_decision_maps_to_scenario(decision, expected):
    case = {"event_type": "fomc", "event_subtype": decision, "actual": 4.5, "consensus": None}
    assert scenario_label(case) == expected


def test_scenario_label_fomc_without_decision_stays_unlabeled():
    # actual 有值但无决议 → 不得用 actual 符号标场景
    assert scenario_label({"event_type": "fomc", "event_subtype": None, "actual": 4.5}) is None
    assert (
        scenario_label({"event_type": "fomc", "event_subtype": "hold", "actual": -99}) == "in_line"
    )


def test_scenario_label_cpi_nfp_still_uses_consensus_not_decision():
    assert (
        scenario_label(
            {"event_type": "cpi", "event_subtype": "hike", "actual": 3.8, "consensus": 3.7}
        )
        == "above"
    )
    assert (
        scenario_label(
            {"event_type": "cpi", "event_subtype": None, "actual": 3.8, "consensus": None}
        )
        is None
    )


def test_fomc_neighbors_labeled_by_decision_produce_scenario_distributions():
    cases = [
        _case("fh", event_type="fomc", event_subtype="hike", actual=4.5, car20=0.03),
        _case("fi", event_type="fomc", event_subtype="hold", actual=4.5, car20=0.0),
        _case("fc", event_type="fomc", event_subtype="cut", actual=4.25, car20=-0.02),
        _case("fu", event_type="fomc", event_subtype=None, actual=4.5, car20=0.5),
    ]
    result = analog_forecast(
        _target(event_type="fomc"), cases, k=4, min_neighbors=1, min_n=1, time_decay=False
    )
    assert result["scenario_coverage"] == {"labeled": 3, "unlabeled": 1}
    assert result["scenario_distributions"]["above"]["n"] == 1
    assert result["scenario_distributions"]["in_line"]["n"] == 1
    assert result["scenario_distributions"]["below"]["n"] == 1
    assert result["scenario_reasons"]["above"] is None
