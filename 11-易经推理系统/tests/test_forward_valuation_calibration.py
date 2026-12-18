# -*- coding: utf-8 -*-
"""独立到期评分数学与样本/PIT 资格门禁测试；不修改原预测。"""

import copy
import hashlib
import json

import pytest
from force_vector.forward_valuation import calibration
from force_vector.forward_valuation.calibration import (
    brier_score,
    climatology_probabilities,
    evaluate_forecast_outcomes,
    interval_coverage,
    ordered_rps,
)

OUTCOME_ENVELOPE_SCHEMA = "valuation_forward.outcome.v1"
SCORING_CONTRACT_SCHEMA = "valuation_forward.outcome_scoring.v1"
DEFAULT_OUTCOME_POLICY_SHA256 = getattr(
    calibration, "DEFAULT_OUTCOME_POLICY_SHA256", "not-implemented"
)


def validate_outcome_envelope(*args, **kwargs):
    validator = getattr(calibration, "validate_outcome_envelope", None)
    if validator is None:
        pytest.fail("validate_outcome_envelope is not implemented")
    return validator(*args, **kwargs)


def evaluate_registered_outcomes(*args, **kwargs):
    evaluator = getattr(calibration, "evaluate_registered_outcomes", None)
    if evaluator is None:
        pytest.fail("evaluate_registered_outcomes is not implemented")
    return evaluator(*args, **kwargs)


def test_brier_score_known_answers():
    assert brier_score(0.7, 1) == pytest.approx(0.09)
    assert brier_score(0.7, 1.0) == pytest.approx(0.09)
    assert brier_score(0.7, 0) == pytest.approx(0.49)
    assert brier_score(0.0, 0) == pytest.approx(0.0)
    assert brier_score(1.0, 1) == pytest.approx(0.0)


@pytest.mark.parametrize("probability", [-0.01, 1.01, float("nan"), float("inf"), None])
def test_brier_score_rejects_invalid_probability(probability):
    with pytest.raises(ValueError, match="probability"):
        brier_score(probability, 1)


@pytest.mark.parametrize("outcome", [-1, 2, 0.5, float("nan"), None])
def test_brier_score_rejects_invalid_binary_outcome(outcome):
    with pytest.raises(ValueError, match="outcome"):
        brier_score(0.5, outcome)


def test_ordered_rps_known_answers_and_perfect_forecast():
    probabilities = [0.8, 0.1, 0.1]

    # K=3，只累加前 K-1=2 个累积分布差，并除以 2。
    assert ordered_rps(probabilities, 0) == pytest.approx(0.025)  # ((-0.2)^2 + (-0.1)^2) / 2
    assert ordered_rps(probabilities, 1) == pytest.approx(0.325)  # (0.8^2 + (-0.1)^2) / 2
    assert ordered_rps(probabilities, 2) == pytest.approx(0.725)  # (0.8^2 + 0.9^2) / 2
    assert ordered_rps([1.0, 0.0, 0.0], 0) == pytest.approx(0.0)
    assert ordered_rps([0.0, 1.0, 0.0], 0) == pytest.approx(0.5)


@pytest.mark.parametrize("observed_index", [-1, 3, 1.0, True])
def test_ordered_rps_rejects_invalid_observed_index(observed_index):
    with pytest.raises(ValueError, match="observed_index"):
        ordered_rps([0.8, 0.1, 0.1], observed_index)


@pytest.mark.parametrize(
    "probabilities",
    [
        [],
        [1.0],
        [0.2, 0.2, 0.2],
        [0.8, 0.3, 0.1],
        [-0.1, 0.6, 0.5],
        [0.8, float("nan"), 0.1],
        None,
    ],
)
def test_ordered_rps_rejects_invalid_probabilities(probabilities):
    with pytest.raises(ValueError, match="probabilit"):
        ordered_rps(probabilities, 0)


def test_interval_coverage_is_inclusive_and_validates_bounds():
    assert interval_coverage(80, 120, 80) is True
    assert interval_coverage(80, 120, 120) is True
    assert interval_coverage(80, 120, 100) is True
    assert interval_coverage(80, 120, 79.99) is False
    assert interval_coverage(80, 120, 120.01) is False

    with pytest.raises(ValueError, match="low must be less than or equal to high"):
        interval_coverage(120, 80, 100)
    with pytest.raises(ValueError, match="outcome"):
        interval_coverage(80, 120, float("inf"))


def test_climatology_probabilities_are_unsmoothed_empirical_frequencies():
    assert climatology_probabilities([0, 1, 1, 0]) == pytest.approx([0.5, 0.5])
    assert climatology_probabilities([0, 0, 1]) == pytest.approx([2 / 3, 1 / 3])
    assert climatology_probabilities([1, 1], n_categories=3) == pytest.approx([0.0, 1.0, 0.0])


def test_climatology_infers_observed_ordered_category_count_without_smoothing():
    assert climatology_probabilities([0, 1, 2, 2]) == pytest.approx([0.25, 0.25, 0.5])
    # 全为 0 时仍按二元基准保留第二个类别，不能把“未观察到 1”当成 K=1。
    assert climatology_probabilities([0, 0]) == pytest.approx([1.0, 0.0])


def test_climatology_rejects_invalid_or_empty_history():
    with pytest.raises(ValueError, match="at least one outcome"):
        climatology_probabilities([])
    with pytest.raises(ValueError, match="outcomes"):
        climatology_probabilities([0, 2], n_categories=2)


def _record(
    *,
    probabilities=(0.8, 0.1, 0.1),
    observed_index=0,
    low=80.0,
    high=120.0,
    outcome=100.0,
    **extra,
):
    record = {
        "probabilities": list(probabilities) if probabilities is not None else None,
        "observed_index": observed_index,
        "low": low,
        "high": high,
        "outcome": outcome,
        "horizon_days": 90,
        "asset": "BTC",
        "model_version": "model-v1",
        "assumption_version": "assumption-v1",
        "scoring_contract_sha256": "a" * 64,
        "pit_eligible": True,
        "scoring_as_of": "2027-01-02T00:00:00Z",
        "vintage_evidence": {
            "vintage_id": "vintage-001",
            "source_id": "forecast-source",
            "first_visible_at": "2026-09-30T12:00:00Z",
            "retrieved_at": "2026-10-01T00:00:00Z",
            "revision_id": "revision-001",
            "revised_at": "2026-10-01T00:00:00Z",
        },
    }
    record.update(extra)
    return record


def _records(count, **kwargs):
    return [_record(**kwargs) for _ in range(count)]


def test_evaluate_default_minimum_blocks_29_samples_even_for_strict_pit():
    result = evaluate_forecast_outcomes(_records(29), strict_pit=True)

    assert result["n"] == 29
    assert result["min_samples"] == 30
    assert result["status"] == "insufficient_samples"
    assert result["calibrated"] is False
    assert result["strict_calibrated"] is False
    assert result["min_samples_is_not_approval"] is True


def test_evaluate_non_pit_30_samples_cannot_claim_strict_calibration():
    result = evaluate_forecast_outcomes(_records(30), strict_pit=False)

    assert result["n"] == 30
    assert result["status"] == "non_pit_not_calibratable"
    assert result["calibrated"] is False
    assert result["strict_calibrated"] is False
    # 非 PIT 禁止严格校准结论，但不禁止仅作描述的评分计算。
    assert result["mean_rps"] == pytest.approx(0.025)
    assert result["coverage_rate"] == pytest.approx(1.0)


def test_evaluate_strict_pit_scores_known_rps_coverage_and_width_without_calibration_claim():
    result = evaluate_forecast_outcomes(_records(30), strict_pit=True)

    assert result["n"] == 30
    assert result["status"] == "evaluated"
    assert result["mean_rps"] == pytest.approx(0.025)
    assert result["mean_brier"] is None  # 三类别记录没有唯一二元事件。
    assert result["coverage_rate"] == pytest.approx(1.0)
    assert result["mean_interval_width"] == pytest.approx(40.0)
    assert result["registration_verified"] is False
    assert result["pit_verified"] is False
    assert result["calibrated"] is False
    assert result["strict_calibrated"] is False
    assert "not" in result["calibration_conclusion"]


def test_evaluate_binary_records_reports_mean_brier_and_rps():
    records = _records(2, probabilities=(0.7, 0.3), observed_index=1, outcome=100)
    result = evaluate_forecast_outcomes(records, min_samples=2, strict_pit=True)

    assert result["status"] == "evaluated"
    assert result["mean_brier"] == pytest.approx(0.49)
    assert result["mean_rps"] == pytest.approx(0.49)


def test_min_samples_can_be_lowered_for_math_check_but_is_not_approval():
    result = evaluate_forecast_outcomes(_records(2), min_samples=2, strict_pit=True)

    assert result["status"] == "evaluated"
    assert result["calibrated"] is False
    assert result["min_samples_is_not_approval"] is True


def test_explicit_non_pit_record_vetoes_global_strict_pit_attestation():
    records = _records(30)
    records[7]["pit_eligible"] = False

    result = evaluate_forecast_outcomes(records, strict_pit=True)

    assert result["status"] == "non_pit_not_calibratable"
    assert result["strict_calibrated"] is False


def test_missing_observed_result_is_not_counted_as_a_zero_or_negative_outcome():
    records = _records(2)
    records[0]["observed_index"] = None

    result = evaluate_forecast_outcomes(records, min_samples=2, strict_pit=True)

    assert result["n"] == 1
    assert result["input_n"] == 2
    assert result["unresolved_n"] == 1
    assert result["status"] == "insufficient_samples"


def test_missing_required_record_field_is_rejected_instead_of_treated_as_unresolved():
    record = _record()
    del record["low"]

    with pytest.raises(ValueError, match="low"):
        evaluate_forecast_outcomes([record], min_samples=1, strict_pit=True)


def test_evaluate_rejects_invalid_probabilities_and_minimum():
    with pytest.raises(ValueError, match="probabilit"):
        evaluate_forecast_outcomes(
            [_record(probabilities=(0.2, 0.2, 0.2))], min_samples=1, strict_pit=True
        )
    with pytest.raises(ValueError, match="min_samples"):
        evaluate_forecast_outcomes([], min_samples=0, strict_pit=True)


def test_evaluation_is_pure_deterministic_and_never_rewrites_forecast_probabilities():
    records = _records(30)
    original = copy.deepcopy(records)

    first = evaluate_forecast_outcomes(records, strict_pit=True)
    second = evaluate_forecast_outcomes(records, strict_pit=True)

    assert records == original
    assert first == second
    assert all(record["probabilities"] == [0.8, 0.1, 0.1] for record in records)


@pytest.mark.parametrize("defect", ["missing_pit", "false_pit", "missing_vintage", "empty_vintage"])
def test_r5_strict_pit_requires_explicit_pit_and_vintage_evidence(defect):
    records = _records(2)
    if defect == "missing_pit":
        del records[0]["pit_eligible"]
    elif defect == "false_pit":
        records[0]["pit_eligible"] = False
    elif defect == "missing_vintage":
        del records[0]["vintage_evidence"]
    else:
        records[0]["vintage_evidence"] = {}

    result = evaluate_forecast_outcomes(records, min_samples=2, strict_pit=True)

    assert result["status"] == "non_pit_not_calibratable"
    group = result["groups"][0]
    assert group["status"] == "non_pit_not_calibratable"
    assert group["n"] == 2
    assert group["strict_calibrated"] is False
    assert group["calibrated"] is False


@pytest.mark.parametrize(
    "evidence", [{"nested": {}}, [""], {"revision": None, "observed_at": "  "}]
)
def test_r5_blank_nested_vintage_containers_are_not_evidence(evidence):
    records = _records(2)
    records[0]["vintage_evidence"] = evidence

    result = evaluate_forecast_outcomes(records, min_samples=2, strict_pit=True)

    assert result["groups"][0]["status"] == "non_pit_not_calibratable"
    assert any(
        failure["field"] == "vintage_evidence" for failure in result["groups"][0]["pit_failures"]
    )


@pytest.mark.parametrize(
    ("field", "other_value"),
    [
        ("horizon_days", 180),
        ("asset", "ETH"),
        ("model_version", "model-v2"),
        ("assumption_version", "assumption-v2"),
    ],
)
def test_r5_groups_by_each_audit_dimension_without_top_level_pooling(field, other_value):
    records = _records(2) + _records(2, **{field: other_value})

    result = evaluate_forecast_outcomes(records, min_samples=2, strict_pit=True)

    assert result["top_level_aggregate"] is False
    assert result["n"] is None
    assert result["mean_rps"] is None
    assert result["coverage_rate"] is None
    assert len(result["groups"]) == 2
    assert all(group["n"] == 2 for group in result["groups"])
    assert all(group["status"] == "evaluated" for group in result["groups"])
    assert {group["group_key"][field] for group in result["groups"]} == {
        _record()[field],
        other_value,
    }


@pytest.mark.parametrize("field", ["horizon_days", "asset", "model_version", "assumption_version"])
def test_r5_missing_audit_field_goes_to_invalid_audit_not_valid_group(field):
    records = _records(2)
    del records[0][field]

    result = evaluate_forecast_outcomes(records, min_samples=1, strict_pit=True)

    assert result["invalid_audit"]["status"] == "invalid_audit"
    assert result["invalid_audit"]["n"] == 1
    assert result["invalid_audit"]["records"][0]["index"] == 0
    assert field in result["invalid_audit"]["records"][0]["fields"]
    assert len(result["groups"]) == 1
    assert result["groups"][0]["n"] == 1
    assert result["n"] is None
    assert result["mean_rps"] is None


def test_r6_equal_probability_rps_skill_and_unavailable_diagnostics_are_explicit():
    result = evaluate_forecast_outcomes(_records(2), min_samples=2, strict_pit=True)
    group = result["groups"][0]

    equal = group["baselines"]["equal_scenario_probabilities"]
    # q=(1/3,1/3,1/3), observed=0: RPS=((2/3)^2+(1/3)^2)/2=5/18.
    assert equal["status"] == "available"
    assert equal["mean_rps"] == pytest.approx(5 / 18)
    # 1 - 0.025 / (5/18) = 0.91.
    assert equal["rps_skill_score"] == pytest.approx(0.91)
    assert group["mean_interval_coverage"] == pytest.approx(1.0)
    assert group["mean_interval_width"] == pytest.approx(40.0)
    assert group["reliability"]["status"] == "unavailable"
    assert group["reliability"]["reason"]
    assert group["resolution"]["status"] == "unavailable"
    assert group["resolution"]["reason"]
    assert group["statistical_significance"]["status"] == "unavailable"
    assert group["statistical_significance"]["reason"]


def test_r6_climatology_uses_only_explicit_history_and_reports_paired_skill():
    result = evaluate_forecast_outcomes(
        _records(2),
        min_samples=2,
        strict_pit=True,
        climatology_outcomes=[0, 0, 1],
        min_climatology_samples=3,
    )
    climatology = result["groups"][0]["baselines"]["climatology"]

    # 固定模型 K=3，历史频率=(2/3,1/3,0)，observed=0：RPS=((1/3)^2+0^2)/2=1/18。
    assert climatology["status"] == "available"
    assert climatology["history_n"] == 3
    assert climatology["mean_rps"] == pytest.approx(1 / 18)
    # 1 - 0.025 / (1/18) = 0.55。
    assert climatology["rps_skill_score"] == pytest.approx(0.55)


def test_r6_climatology_missing_short_or_unpaired_history_is_unavailable():
    missing = evaluate_forecast_outcomes(_records(2), min_samples=2, strict_pit=True)
    missing_climatology = missing["groups"][0]["baselines"]["climatology"]
    assert missing_climatology["status"] == "unavailable"
    assert missing_climatology["mean_rps"] is None
    assert missing_climatology["rps_skill_score"] is None
    assert missing_climatology["reason"] == "missing_climatology_outcomes"

    short = evaluate_forecast_outcomes(
        _records(2),
        min_samples=2,
        strict_pit=True,
        climatology_outcomes=[0],
    )
    short_climatology = short["groups"][0]["baselines"]["climatology"]
    assert short_climatology["status"] == "unavailable"
    assert short_climatology["reason"] == "insufficient_climatology_outcomes"

    unpaired = evaluate_forecast_outcomes(
        _records(2),
        min_samples=2,
        strict_pit=True,
        climatology_outcomes={(180, "BTC", "model-v1", "assumption-v1"): [0, 0, 1]},
        min_climatology_samples=3,
    )
    unpaired_climatology = unpaired["groups"][0]["baselines"]["climatology"]
    assert unpaired_climatology["status"] == "unavailable"
    assert unpaired_climatology["reason"] == "no_matched_climatology_history_for_group"


def test_r6_climatology_history_must_be_group_scoped_for_multiple_groups():
    records = _records(2) + _records(2, horizon_days=180)
    history = {
        (90, "BTC", "model-v1", "assumption-v1", "a" * 64): [0, 0, 1],
        (180, "BTC", "model-v1", "assumption-v1", "a" * 64): [2, 2, 2],
    }

    result = evaluate_forecast_outcomes(
        records,
        min_samples=2,
        strict_pit=True,
        climatology_outcomes=history,
        min_climatology_samples=3,
    )

    by_horizon = {
        group["group_key"]["horizon_days"]: group["baselines"]["climatology"]
        for group in result["groups"]
    }
    assert by_horizon[90]["mean_rps"] == pytest.approx(1 / 18)
    assert by_horizon[180]["mean_rps"] == pytest.approx(1.0)  # q=(0,0,1), observed=0

    flat = evaluate_forecast_outcomes(
        records,
        min_samples=2,
        strict_pit=True,
        climatology_outcomes=[0, 0, 1],
        min_climatology_samples=3,
    )
    for group in flat["groups"]:
        assert group["baselines"]["climatology"]["status"] == "unavailable"
        assert (
            group["baselines"]["climatology"]["reason"]
            == "ambiguous_climatology_history_requires_group_mapping"
        )


def test_r6_zero_benchmark_makes_skill_none_not_infinite_or_perfect():
    result = evaluate_forecast_outcomes(
        _records(2, probabilities=(0.7, 0.3)),
        min_samples=2,
        strict_pit=True,
        climatology_outcomes=[0, 0],
        min_climatology_samples=2,
    )
    climatology = result["groups"][0]["baselines"]["climatology"]

    assert climatology["mean_rps"] == pytest.approx(0.0)
    assert climatology["rps_skill_score"] is None
    assert climatology["skill_status"] == "unavailable"
    assert climatology["skill_reason"] == "benchmark_score_zero"


def test_r6_insufficient_model_samples_make_baselines_unavailable():
    result = evaluate_forecast_outcomes(
        _records(1),
        min_samples=2,
        strict_pit=True,
        climatology_outcomes=[0, 0],
    )
    baselines = result["groups"][0]["baselines"]

    assert result["status"] == "insufficient_samples"
    assert baselines["equal_scenario_probabilities"]["status"] == "unavailable"
    assert baselines["equal_scenario_probabilities"]["reason"] == "insufficient_model_samples"
    assert baselines["climatology"]["status"] == "unavailable"
    assert baselines["climatology"]["reason"] == "insufficient_model_samples"


def test_r6_all_unresolved_group_still_reports_explicitly_unavailable_baselines():
    records = _records(2, observed_index=None)

    result = evaluate_forecast_outcomes(records, min_samples=1, strict_pit=True)
    baselines = result["groups"][0]["baselines"]

    assert result["groups"][0]["n"] == 0
    assert baselines["equal_scenario_probabilities"]["status"] == "unavailable"
    assert baselines["climatology"]["status"] == "unavailable"
    assert baselines["equal_scenario_probabilities"]["reason"] == "insufficient_model_samples"


def test_r5_pit_veto_takes_precedence_over_mixed_category_layout():
    records = [
        _record(),
        _record(probabilities=(0.5, 0.5)),
    ]
    del records[0]["vintage_evidence"]

    result = evaluate_forecast_outcomes(records, min_samples=1, strict_pit=True)

    assert result["groups"][0]["status"] == "non_pit_not_calibratable"
    assert result["groups"][0]["strict_calibrated"] is False


def test_r6_default_climatology_minimum_is_descriptive_not_approval():
    result = evaluate_forecast_outcomes(
        _records(30),
        strict_pit=True,
        climatology_outcomes=[0, 0, 1],
    )
    climatology = result["groups"][0]["baselines"]["climatology"]

    assert climatology["status"] == "unavailable"
    assert climatology["reason"] == "insufficient_climatology_outcomes"
    assert climatology["history_n"] == 3
    assert climatology["min_history_samples"] == 30
    assert climatology["min_history_is_not_approval"] is True


def _canonical_digest(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _vintage(**overrides):
    evidence = {
        "vintage_id": "vintage-btc-20261001-001",
        "source_id": "coingecko",
        "first_visible_at": "2026-09-30T12:00:00Z",
        "retrieved_at": "2026-10-01T00:00:00Z",
        "revision_id": "revision-001",
        "revised_at": "2026-10-01T00:00:00Z",
    }
    evidence.update(overrides)
    return evidence


def _price(date_text, price, **overrides):
    value = {
        "date": date_text,
        "price": price,
        "currency": "USD",
        "quote_unit": "BTC/USD",
        "source_id": "coingecko",
        "series_id": "coingecko-btc-usd-daily",
        "source_url": "https://example.invalid/btc-prices",
        "observed_at": f"{date_text}T00:00:00Z",
        "published_at": f"{date_text}T01:00:00Z",
    }
    value.update(overrides)
    return value


def _registered_artifact(*, horizon_days=90, with_scoring=True):
    from datetime import date, timedelta

    as_of = date(2026, 10, 1)
    target_date = as_of + timedelta(days=horizon_days)
    scenarios = [
        {
            "name": "bear",
            "probability": 0.2,
            "target_price": {"low": 80.0, "mid": 90.0, "high": 95.0},
        },
        {
            "name": "base",
            "probability": 0.5,
            "target_price": {"low": 95.0, "mid": 105.0, "high": 115.0},
        },
        {
            "name": "bull",
            "probability": 0.3,
            "target_price": {"low": 115.0, "mid": 125.0, "high": 140.0},
        },
    ]
    scoring = {
        "schema": SCORING_CONTRACT_SCHEMA,
        "category_names": ["bear", "base", "bull"],
        "return_boundaries": [-0.2, 0.2],
        "return_basis": "entry_to_exit_price_return",
        "boundary_convention": "lower_bound_inclusive_upper_bound_exclusive_except_last",
    }
    forecast = {
        "schema": "valuation_forward.v1",
        "asset": "BTC",
        "as_of": as_of.isoformat(),
        "target_date": target_date.isoformat(),
        "currency": "USD",
        "model_version": "model-v1",
        "assumption_version": "assumption-v1",
        "comparison_context": {
            "asset": "BTC",
            "as_of": as_of.isoformat(),
            "target_date": target_date.isoformat(),
            "horizon_days": horizon_days,
            "currency": "USD",
            "return_basis": "price_return_only",
            "model_version": "model-v1",
            "assumption_version": "assumption-v1",
        },
        "outcome_scoring": scoring if with_scoring else None,
        "scenarios": scenarios,
    }
    data_quality = {
        "strict_pit_eligible": True,
        "as_of": as_of.isoformat(),
        "observations": {
            field: {
                "value": 100.0,
                "source": "coingecko",
                "pit_eligible": True,
                "vintage_evidence": _vintage(vintage_id=f"forecast-{field}-vintage"),
            }
            for field in ("price", "market_cap", "circulating_supply")
        },
    }
    artifact = {
        "schema": "valuation_forward.shadow.v1",
        "input_sha256": "a" * 64,
        "forecast": forecast,
        "data_quality": data_quality,
    }
    artifact["artifact_sha256"] = _canonical_digest(artifact)
    return artifact


def _outcome_envelope(artifact, **overrides):
    forecast = artifact["forecast"]
    scoring = forecast["outcome_scoring"]
    envelope = {
        "schema": OUTCOME_ENVELOPE_SCHEMA,
        "artifact_sha256": artifact["artifact_sha256"],
        "input_sha256": artifact["input_sha256"],
        "forecast_sha256": _canonical_digest(forecast),
        "scoring_contract_sha256": _canonical_digest(scoring),
        "outcome_policy_sha256": DEFAULT_OUTCOME_POLICY_SHA256,
        "forecast_binding": {
            "asset": forecast["asset"],
            "as_of": forecast["as_of"],
            "target_date": forecast["target_date"],
            "horizon_days": 90,
            "model_version": forecast["model_version"],
            "assumption_version": forecast["assumption_version"],
            "currency": forecast["currency"],
        },
        "entry": _price("2026-10-02", 100.0),
        "exit": _price("2026-12-30", 110.0),
        "exit_availability": {
            "schema": "valuation_forward.exit_availability.v1",
            "series_id": "coingecko-btc-usd-daily",
            "source_id": "coingecko",
            "target_date": "2026-12-30",
            "first_available_date": "2026-12-30",
            "query_start": "2026-12-30",
            "query_end": "2026-12-30",
            "observations_between_target_and_exit": 0,
            "empty_window_confirmed": True,
            "source_url": "https://example.invalid/btc-prices?from=2026-12-30&to=2026-12-30",
        },
        "evaluated_at": "2027-01-02T00:00:00Z",
        "pit_eligible": True,
        "vintage_evidence": _vintage(),
    }
    envelope.update(overrides)
    if overrides.get("exit") is not None and "exit_availability" not in overrides:
        exit_day = overrides["exit"].get("date") if isinstance(overrides["exit"], dict) else None
        if exit_day:
            envelope["exit_availability"].update(
                {
                    "first_available_date": exit_day,
                    "query_end": exit_day,
                }
            )
    return envelope


def _registration(artifact=None, envelope=None):
    artifact = artifact or _registered_artifact()
    envelope = envelope or _outcome_envelope(artifact)
    return {"artifact": artifact, "outcome": envelope}


def test_f6_valid_envelope_recomputes_return_category_and_artifact_interval():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact)

    record = validate_outcome_envelope(artifact, envelope)

    assert record["status"] == "resolved"
    assert record["outcome"] == pytest.approx(0.10)
    assert record["observed_index"] == 1
    assert record["probabilities"] == [0.2, 0.5, 0.3]
    # RPS 使用收益率；区间覆盖仍按 artifact 的目标价包络与实际退出价比较。
    assert record["low"] == pytest.approx(80.0)
    assert record["high"] == pytest.approx(140.0)
    assert record["exit_price"] == pytest.approx(110.0)
    assert record["interval_basis"] == "target_price_envelope_in_quote_currency"
    assert record["artifact_sha256"] == artifact["artifact_sha256"]

    scored = evaluate_registered_outcomes(
        [_registration(artifact, envelope)], min_samples=1, strict_pit=True
    )
    assert scored["coverage_rate"] == pytest.approx(1.0)
    assert scored["mean_interval_width"] == pytest.approx(60.0)


def test_f6_interval_coverage_uses_exit_price_not_return_against_price_bounds():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, exit=_price("2026-12-30", 150.0))
    result = evaluate_registered_outcomes(
        [_registration(artifact, envelope)], min_samples=1, strict_pit=True
    )

    assert result["n"] == 1
    assert result["coverage_rate"] == pytest.approx(0.0)


def test_f6_missing_exit_before_target_date_can_be_pending_but_early_exit_cannot_score():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, evaluated_at="2026-11-01T00:00:00Z", exit=None)
    record = validate_outcome_envelope(artifact, envelope, strict_pit=False)
    assert record["status"] == "unresolved"

    envelope = _outcome_envelope(
        artifact,
        evaluated_at="2026-11-01T00:00:00Z",
        exit=_price("2026-11-01", 110.0),
    )
    with pytest.raises(ValueError, match="target_date|evaluated"):
        validate_outcome_envelope(artifact, envelope, strict_pit=False)


def test_f6_missing_exit_is_unresolved_not_zero_return():
    artifact = _registered_artifact()
    for exit_value in (
        None,
        {},
        {"price": None, "date": None},
        {"date": "2026-12-30"},
        {"price": 110.0},
    ):
        envelope = _outcome_envelope(artifact, exit=exit_value)
        record = validate_outcome_envelope(artifact, envelope)
        assert record["status"] == "unresolved"
        assert record["unresolved_reason"] == "missing_exit"


@pytest.mark.parametrize("horizon", [1, 91, 366])
def test_f6_rejects_horizon_outside_frozen_preregistration(horizon):
    artifact = _registered_artifact(horizon_days=horizon)
    envelope = _outcome_envelope(artifact)
    envelope["forecast_binding"]["horizon_days"] = horizon

    with pytest.raises(ValueError, match="horizon"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_legacy_math_entry_still_accepts_91_days_but_is_not_registration():
    record = _record(horizon_days=91)
    record["scoring_as_of"] = "2027-01-02T00:00:00Z"
    record["vintage_evidence"] = _vintage()

    result = evaluate_forecast_outcomes([record], min_samples=1, strict_pit=True)

    assert result["groups"][0]["n"] == 1


@pytest.mark.parametrize("mutation", ["artifact_digest", "forecast_snapshot", "input_digest"])
def test_f6_artifact_and_snapshot_binding_mismatch_is_invalid(mutation):
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact)
    if mutation == "artifact_digest":
        envelope["artifact_sha256"] = "b" * 64
    elif mutation == "forecast_snapshot":
        envelope["forecast_sha256"] = "c" * 64
    else:
        envelope["input_sha256"] = "d" * 64

    with pytest.raises(ValueError, match=mutation.split("_")[0] + "|sha256|binding"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_tampered_artifact_is_detected_even_if_envelope_digest_is_unchanged():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact)
    artifact["forecast"]["model_version"] = "tampered-model"

    with pytest.raises(ValueError, match="artifact_sha256"):
        validate_outcome_envelope(artifact, envelope)


@pytest.mark.parametrize(
    ("entry_date", "exit_date"),
    [
        ("2026-10-01", "2026-12-30"),  # same-day as_of close forbidden
        ("2026-10-05", "2026-12-30"),  # more than three calendar days after as_of
        ("2026-10-02", "2026-12-29"),  # before target_date
    ],
)
def test_f6_entry_and_exit_date_rules_are_enforced(entry_date, exit_date):
    artifact = _registered_artifact()
    envelope = _outcome_envelope(
        artifact,
        entry=_price(entry_date, 100.0),
        exit=_price(exit_date, 110.0),
    )

    with pytest.raises(ValueError, match="entry|exit|target"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_registration_cannot_predate_entry_or_exit_date():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(
        artifact,
        evaluated_at="2026-10-02T12:00:00Z",
        entry=_price("2026-10-03", 100.0),
    )
    with pytest.raises(ValueError, match="evaluated|target_date|entry.date|scoring_as_of"):
        validate_outcome_envelope(artifact, envelope)

    envelope = _outcome_envelope(
        artifact,
        evaluated_at="2026-12-30T00:00:00Z",
        exit=_price("2026-12-31", 110.0, observed_at=None, published_at=None),
    )
    with pytest.raises(ValueError, match="evaluated|exit.date|scoring_as_of|cutoff"):
        validate_outcome_envelope(artifact, envelope)


@pytest.mark.parametrize(
    "override",
    [
        {"entry_price": 99.0},
        {"entry_date": "2026-10-03"},
        {"exit_price": 111.0},
        {"exit_date": "2026-12-31"},
    ],
)
def test_f6_conflicting_flat_and_nested_price_fields_are_invalid(override):
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, **override)
    with pytest.raises(ValueError, match="conflicting"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_missing_price_source_or_currency_unit_is_invalid():
    artifact = _registered_artifact()
    for field, value in (("source_url", None), ("source_id", " "), ("quote_unit", "ETH/USD")):
        exit_price = _price("2026-12-30", 110.0)
        exit_price[field] = value
        envelope = _outcome_envelope(artifact, exit=exit_price)
        with pytest.raises(ValueError, match="source|currency|quote_unit"):
            validate_outcome_envelope(artifact, envelope)


def test_f6_inverse_quote_unit_is_not_accepted_as_usd_price():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, exit=_price("2026-12-30", 110.0, quote_unit="USD/BTC"))
    with pytest.raises(ValueError, match="quote_unit"):
        validate_outcome_envelope(artifact, envelope)


@pytest.mark.parametrize(
    ("location", "field", "value"),
    [
        ("envelope", "unexpected", {"nested": 1}),
        ("forecast_binding", "action", "buy"),
        ("entry", "observed_index", 2),
        ("exit", "action", "sell"),
        ("exit", "stop_loss", 1.0),
    ],
)
def test_f6_envelope_binding_and_price_points_have_closed_schemas(location, field, value):
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact)
    target = envelope if location == "envelope" else envelope[location]
    target[field] = value

    with pytest.raises(ValueError, match="unknown|forbidden"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_future_exit_date_after_cutoff_is_invalid_even_without_exit_price():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(
        artifact,
        evaluated_at="2026-12-30T23:59:59Z",
        exit={"date": "2026-12-31"},
    )
    with pytest.raises(ValueError, match="cutoff|scoring_as_of|evaluated|exit.date"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_exit_after_target_date_cutoff_without_price_timestamps_is_invalid():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(
        artifact,
        evaluated_at="2026-12-30T23:59:59Z",
        exit=_price("2026-12-31", 110.0, observed_at=None, published_at=None),
    )
    with pytest.raises(ValueError, match="cutoff|scoring_as_of|evaluated|exit.date"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_entry_timestamps_cannot_predate_entry_date():
    artifact = _registered_artifact()
    entry = _price(
        "2026-10-02",
        100.0,
        observed_at="2026-10-01T23:59:59Z",
        published_at="2026-10-01T23:59:59Z",
    )
    envelope = _outcome_envelope(artifact, entry=entry)
    with pytest.raises(ValueError, match="entry.(observed_at|published_at).*entry.date"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_future_price_timestamp_is_invalid():
    artifact = _registered_artifact()
    exit_price = _price(
        "2026-12-30",
        110.0,
        observed_at=None,
        published_at=None,
        retrieved_at="2027-01-03T00:00:00Z",
    )
    envelope = _outcome_envelope(artifact, exit=exit_price)
    with pytest.raises(ValueError, match="retrieved_at.*scoring_as_of"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_outcome_cannot_be_self_reported_or_published_before_exit():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, outcome=0.99, observed_index=2)
    with pytest.raises(ValueError, match="outcome|observed_index|tamper"):
        validate_outcome_envelope(artifact, envelope)

    early_exit = _price(
        "2026-12-30",
        110.0,
        observed_at="2026-12-29T23:59:59Z",
        published_at="2026-12-29T23:59:59Z",
    )
    envelope = _outcome_envelope(artifact, exit=early_exit)
    with pytest.raises(ValueError, match="observed_at|published_at|exit"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_rejects_tampered_interval_and_policy_binding():
    artifact = _registered_artifact()
    for mutation in ({"low": -0.5}, {"high": 99.0}, {"outcome_policy_sha256": "0" * 64}):
        envelope = _outcome_envelope(artifact, **mutation)
        with pytest.raises(ValueError, match="low|high|outcome_policy|policy"):
            validate_outcome_envelope(artifact, envelope)


def test_f6_boundary_convention_is_lower_inclusive_upper_exclusive():
    artifact = _registered_artifact()
    for exit_price, expected in ((80.0, 1), (120.0, 2)):
        envelope = _outcome_envelope(artifact, exit=_price("2026-12-30", exit_price))
        record = validate_outcome_envelope(artifact, envelope)
        # 80/100-1 == -0.2 belongs to category 1; 120/100-1 == 0.2 belongs to 2.
        assert record["observed_index"] == expected


def test_f6_category_boundary_uses_decimal_entry_exit_values_without_isclose_snap():
    artifact = _registered_artifact()
    for exit_price, expected in (
        ("79.99999999999999", 0),
        (80.0, 1),
        ("119.99999999999999", 1),
        (120.0, 2),
    ):
        envelope = _outcome_envelope(
            artifact,
            entry=_price("2026-10-02", "100.0"),
            exit=_price("2026-12-30", exit_price),
        )
        record = validate_outcome_envelope(artifact, envelope)
        assert record["observed_index"] == expected, exit_price

    # 浮点构造的 120/100-1 略小于 0.2；不得用 isclose 将其误降到 base。
    envelope = _outcome_envelope(artifact, exit=_price("2026-12-30", 120.0))
    assert validate_outcome_envelope(artifact, envelope)["observed_index"] == 2

    mismatched_index = _outcome_envelope(
        artifact,
        exit=_price("2026-12-30", 80.0),
        observed_index=0,
    )
    with pytest.raises(ValueError, match="observed_index.*boundaries"):
        validate_outcome_envelope(artifact, mismatched_index)


def _rehash_artifact(artifact):
    artifact["artifact_sha256"] = _canonical_digest(
        {key: value for key, value in artifact.items() if key != "artifact_sha256"}
    )
    return artifact


def test_f10_strict_registration_inherits_forecast_pit_and_rejects_future_trigger():
    artifact = _registered_artifact()
    artifact["data_quality"]["strict_pit_eligible"] = False
    _rehash_artifact(artifact)
    with pytest.raises(ValueError, match="strict_pit_eligible.*required"):
        validate_outcome_envelope(artifact, _outcome_envelope(artifact))

    artifact = _registered_artifact()
    artifact["data_quality"]["observations"].pop("market_cap")
    _rehash_artifact(artifact)
    with pytest.raises(ValueError, match="data_quality|market_cap|vintage"):
        validate_outcome_envelope(artifact, _outcome_envelope(artifact))

    artifact = _registered_artifact()
    artifact["forecast"]["falsification_triggers"] = [
        {"metric": "revenue", "observed_at": "2026-12-19T00:00:00Z"}
    ]
    _rehash_artifact(artifact)
    with pytest.raises(ValueError, match="observed_at.*after forecast as_of"):
        validate_outcome_envelope(artifact, _outcome_envelope(artifact))


def test_f11_late_exit_requires_first_available_series_proof():
    artifact = _registered_artifact()
    late_exit = _price("2027-06-30", 110.0)
    evaluated_at = "2027-07-01T00:00:00Z"
    envelope = _outcome_envelope(artifact, exit=late_exit, evaluated_at=evaluated_at)
    envelope.pop("exit_availability")
    with pytest.raises(ValueError, match="exit_availability.*required"):
        validate_outcome_envelope(artifact, envelope)

    envelope = _outcome_envelope(artifact, exit=late_exit, evaluated_at=evaluated_at)
    envelope["exit_availability"]["observations_between_target_and_exit"] = 1
    with pytest.raises(ValueError, match="must be 0|earlier available"):
        validate_outcome_envelope(artifact, envelope)

    envelope["exit_availability"]["observations_between_target_and_exit"] = 0
    envelope["exit_availability"]["series_id"] = "another-series"
    with pytest.raises(ValueError, match="series_id.*match"):
        validate_outcome_envelope(artifact, envelope)

    envelope = _outcome_envelope(artifact, exit=late_exit, evaluated_at=evaluated_at)
    envelope["exit_availability"].update(
        {
            "query_start": "2026-12-30",
            "query_end": "2027-06-30",
            "empty_window_confirmed": True,
        }
    )
    record = validate_outcome_envelope(artifact, envelope)
    assert record["status"] == "resolved"
    assert record["exit_date"] == "2027-06-30"


def test_f12_different_scoring_contracts_are_separate_groups_without_pooling():
    first = _registered_artifact()
    second = _registered_artifact()
    second["forecast"]["outcome_scoring"]["return_boundaries"] = [-0.1, 0.1]
    _rehash_artifact(second)

    result = evaluate_registered_outcomes(
        [_registration(first), _registration(second)], min_samples=1, strict_pit=True
    )

    assert result["invalid_outcome_n"] == 0
    assert result["n"] is None
    assert result["top_level_aggregate"] is False
    assert len(result["groups"]) == 2
    assert {group["group_key"]["scoring_contract_sha256"] for group in result["groups"]} == {
        _canonical_digest(first["forecast"]["outcome_scoring"]),
        _canonical_digest(second["forecast"]["outcome_scoring"]),
    }


def test_f12_legacy_math_record_requires_scoring_contract_digest():
    records = _records(1)
    records[0].pop("scoring_contract_sha256")
    result = evaluate_forecast_outcomes(records, min_samples=1, strict_pit=True)
    assert result["groups"] == []
    assert "scoring_contract_sha256" in result["invalid_audit"]["records"][0]["fields"]


def test_f15_decimal_json_loader_preserves_high_precision_exit_boundary(tmp_path):
    from decimal import Decimal

    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact)
    raw = json.dumps(envelope)
    # Replace only the exit occurrence; entry is the first price.
    marker = raw.index('"exit"')
    head, tail = raw[:marker], raw[marker:]
    tail = tail.replace('"price": 110.0', '"price": 119.999999999999999999', 1)
    path = tmp_path / "outcome.json"
    path.write_text(head + tail, encoding="utf-8")

    loaded = calibration.load_outcome_json(path)
    assert isinstance(loaded["exit"]["price"], Decimal)
    record = validate_outcome_envelope(artifact, loaded)
    assert record["observed_index"] == 1
    assert record["outcome"] == pytest.approx(0.2)

    default_lossy = json.loads(path.read_text(encoding="utf-8"))
    assert default_lossy["exit"]["price"] == 120.0


def test_f6_allowed_assets_override_is_explicit_and_does_not_relax_default():
    artifact = _registered_artifact()
    forecast = artifact["forecast"]
    forecast["asset"] = "XMP_HYPOTHETICAL"
    forecast["comparison_context"]["asset"] = "XMP_HYPOTHETICAL"
    artifact["artifact_sha256"] = _canonical_digest(
        {key: value for key, value in artifact.items() if key != "artifact_sha256"}
    )
    envelope = _outcome_envelope(artifact)
    envelope["forecast_binding"]["asset"] = "XMP_HYPOTHETICAL"
    envelope["entry"]["quote_unit"] = "XMP_HYPOTHETICAL/USD"
    envelope["exit"]["quote_unit"] = "XMP_HYPOTHETICAL/USD"

    with pytest.raises(ValueError, match="asset"):
        validate_outcome_envelope(artifact, envelope)

    with pytest.raises(ValueError, match="outcome_policy_sha256"):
        validate_outcome_envelope(artifact, envelope, allowed_assets=["XMP_HYPOTHETICAL"])

    envelope["outcome_policy_sha256"] = None
    record = validate_outcome_envelope(artifact, envelope, allowed_assets=["XMP_HYPOTHETICAL"])
    assert record["asset"] == "XMP_HYPOTHETICAL"


def test_f6_strict_vintage_must_match_each_price_source_and_supports_split_legs():
    artifact = _registered_artifact()
    mismatched = _outcome_envelope(
        artifact,
        vintage_evidence=_vintage(source_id="unrelated-forecast-vintage"),
    )
    with pytest.raises(ValueError, match="vintage_evidence.source_id must match entry.source_id"):
        validate_outcome_envelope(artifact, mismatched)

    different_exit_source = _price("2026-12-30", 110.0, source_id="other-exit-source")
    without_split = _outcome_envelope(artifact, exit=different_exit_source)
    with pytest.raises(ValueError, match="exit_vintage_evidence|vintage_evidence.source_id"):
        validate_outcome_envelope(artifact, without_split)

    split = _outcome_envelope(
        artifact,
        exit=different_exit_source,
        vintage_evidence=None,
        exit_availability={
            **_outcome_envelope(artifact)["exit_availability"],
            "source_id": "other-exit-source",
        },
        entry_vintage_evidence=_vintage(),
        exit_vintage_evidence=_vintage(
            source_id="other-exit-source",
            vintage_id="vintage-exit-001",
        ),
    )
    record = validate_outcome_envelope(artifact, split)
    assert record["status"] == "resolved"
    assert record["exit_source_id"] == "other-exit-source"

    mixed_shared = _outcome_envelope(
        artifact,
        entry_vintage_evidence=_vintage(),
        exit_vintage_evidence=_vintage(source_id="coingecko"),
    )
    with pytest.raises(ValueError, match="cannot be combined"):
        validate_outcome_envelope(artifact, mixed_shared)


def test_f6_unresolved_strict_registration_still_requires_entry_source_vintage():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(
        artifact,
        exit=None,
        vintage_evidence=_vintage(source_id="unrelated-forecast-vintage"),
    )
    with pytest.raises(ValueError, match="entry.source_id"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_non_strict_pit_relaxes_only_vintage_not_price_provenance():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, vintage_evidence={"vintage_id": "minimal"})
    record = validate_outcome_envelope(artifact, envelope, strict_pit=False)
    assert record["status"] == "resolved"

    envelope["exit"]["source_url"] = None
    envelope["exit"]["source_reference"] = None
    with pytest.raises(ValueError, match="source"):
        validate_outcome_envelope(artifact, envelope, strict_pit=False)


def test_f6_scoring_categories_require_strictly_increasing_target_price_mids():
    artifact = _registered_artifact()
    scenarios = artifact["forecast"]["scenarios"]
    scenarios[0]["target_price"] = copy.deepcopy(scenarios[1]["target_price"])
    artifact["artifact_sha256"] = _canonical_digest(
        {key: value for key, value in artifact.items() if key != "artifact_sha256"}
    )
    envelope = _outcome_envelope(artifact)

    with pytest.raises(ValueError, match="target_price.mid.*strictly increasing"):
        validate_outcome_envelope(artifact, envelope)


@pytest.mark.parametrize("location", ["forecast", "diagnostic"])
def test_f6_rehashed_artifact_cannot_hide_forbidden_trade_fields(location):
    artifact = _registered_artifact()
    if location == "forecast":
        artifact["forecast"]["action"] = "buy"
    else:
        artifact["data_quality"] = {"diagnostic": {"position_size": 1.0}}
    # 摘要本身合法，必须由递归禁用字段门禁拒绝，而不是因篡改摘要失败。
    artifact["artifact_sha256"] = _canonical_digest(
        {key: value for key, value in artifact.items() if key != "artifact_sha256"}
    )
    envelope = _outcome_envelope(artifact)

    with pytest.raises(ValueError, match="forbidden field"):
        validate_outcome_envelope(artifact, envelope)


@pytest.mark.parametrize("defect", ["artifact_schema", "scoring_unknown", "mid_outside_range"])
def test_f6_artifact_schema_and_scoring_contract_are_closed(defect):
    artifact = _registered_artifact()
    if defect == "artifact_schema":
        artifact["schema"] = "valuation_forward.unknown.v1"
    elif defect == "scoring_unknown":
        artifact["forecast"]["outcome_scoring"]["unexpected"] = True
    else:
        artifact["forecast"]["scenarios"][0]["target_price"]["mid"] = 200.0
    artifact["artifact_sha256"] = _canonical_digest(
        {key: value for key, value in artifact.items() if key != "artifact_sha256"}
    )
    envelope = _outcome_envelope(artifact)

    with pytest.raises(ValueError, match="schema|unknown|low <= mid <= high"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_missing_or_mismatched_outcome_scoring_contract_cannot_be_scored():
    artifact = _registered_artifact(with_scoring=False)
    envelope = _outcome_envelope(artifact)
    envelope["scoring_contract_sha256"] = _canonical_digest(None)
    with pytest.raises(ValueError, match="outcome_scoring|scoring contract"):
        validate_outcome_envelope(artifact, envelope)

    artifact = _registered_artifact()
    artifact["forecast"]["outcome_scoring"]["category_names"] = ["bear", "bull", "base"]
    artifact["artifact_sha256"] = _canonical_digest(
        {key: value for key, value in artifact.items() if key != "artifact_sha256"}
    )
    envelope = _outcome_envelope(artifact)
    with pytest.raises(ValueError, match="category_names|scoring"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_evaluate_registered_outcomes_returns_invalid_and_unresolved_separately():
    artifact = _registered_artifact()
    valid = _registration(artifact)
    invalid_envelope = _outcome_envelope(artifact, artifact_sha256="f" * 64)
    invalid = _registration(artifact, invalid_envelope)
    unresolved_artifact = _registered_artifact()
    forecast = unresolved_artifact["forecast"]
    # 同一审计组、不同 as_of 的另一条预测；不能与已登记 forecast 重复。
    forecast["as_of"] = "2026-10-02"
    forecast["target_date"] = "2026-12-31"
    forecast["comparison_context"].update({"as_of": "2026-10-02", "target_date": "2026-12-31"})
    unresolved_artifact["data_quality"]["as_of"] = "2026-10-02"
    for observation in unresolved_artifact["data_quality"]["observations"].values():
        observation["vintage_evidence"] = _vintage(
            vintage_id="unresolved-forecast-vintage",
            first_visible_at="2026-10-01T00:00:00Z",
            retrieved_at="2026-10-02T00:00:00Z",
            revision_id="unresolved-revision-001",
        )
    unresolved_artifact["artifact_sha256"] = _canonical_digest(
        {key: value for key, value in unresolved_artifact.items() if key != "artifact_sha256"}
    )
    unresolved_envelope = _outcome_envelope(unresolved_artifact, exit=None)
    unresolved_envelope["forecast_binding"].update(
        {"as_of": "2026-10-02", "target_date": "2026-12-31"}
    )
    unresolved_envelope["entry"] = _price("2026-10-03", 100.0)
    unresolved = _registration(unresolved_artifact, unresolved_envelope)

    result = evaluate_registered_outcomes(
        [valid, invalid, unresolved], min_samples=1, strict_pit=True
    )

    assert result["status"] == "invalid_outcome"
    assert result["invalid_outcome_n"] == 1
    assert result["invalid_outcomes"][0]["index"] == 1
    assert result["unresolved_n"] == 1
    assert result["n"] is None  # invalid record prevents top-level aggregate
    assert result["groups"][0]["n"] == 1
    assert result["groups"][0]["unresolved_n"] == 1
    assert result["groups"][0]["status"] == "evaluated"


def test_f6_strict_registered_evaluation_rejects_bad_vintage_instead_of_scoring_it():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, vintage_evidence={"vintage_id": "minimal"})

    result = evaluate_registered_outcomes(
        [_registration(artifact, envelope)], min_samples=1, strict_pit=True
    )

    assert result["invalid_outcome_n"] == 1
    assert result["groups"] == []
    assert result["n"] is None
    assert result["mean_rps"] is None
    assert result["coverage_rate"] is None
    assert "vintage" in result["invalid_outcomes"][0]["reason"]


def test_f6_duplicate_artifact_registration_is_rejected():
    artifact = _registered_artifact()
    result = evaluate_registered_outcomes(
        [_registration(artifact), _registration(artifact)], min_samples=1
    )

    assert result["invalid_outcome_n"] == 1
    assert "duplicate" in result["invalid_outcomes"][0]["reason"]


def test_f6_artifact_digest_is_required_not_optional():
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, artifact_sha256=None)

    with pytest.raises(ValueError, match="artifact_sha256"):
        validate_outcome_envelope(artifact, envelope)


@pytest.mark.parametrize(
    "exit_value",
    [
        {"date": "not-a-date"},
        {"date": "2026-12-29"},
        {"price": 0, "date": "2026-12-30"},
    ],
)
def test_f6_missing_exit_field_is_unresolved_but_supplied_bad_values_are_invalid(
    exit_value,
):
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, exit=exit_value)

    with pytest.raises(ValueError, match="exit|price|target|date"):
        validate_outcome_envelope(artifact, envelope)


def test_f6_same_forecast_cannot_be_registered_under_rehashed_artifact_copy():
    artifact = _registered_artifact()
    changed = copy.deepcopy(artifact)
    changed["archive_copy"] = True
    changed["artifact_sha256"] = _canonical_digest(
        {key: value for key, value in changed.items() if key != "artifact_sha256"}
    )

    result = evaluate_registered_outcomes(
        [_registration(artifact), _registration(changed)], min_samples=1
    )

    assert result["invalid_outcome_n"] == 1
    assert "duplicate" in result["invalid_outcomes"][0]["reason"]


@pytest.mark.parametrize(
    "evidence",
    [
        {"vintage_id": "vintage-001"},
        {"vintage_id": 123},
        _vintage(first_visible_at="2027-01-03T00:00:00Z"),
        _vintage(retrieved_at="2027-01-03T00:00:00Z"),
        _vintage(revised_at="2026-09-29T00:00:00Z"),
        _vintage(source_id=""),
    ],
)
def test_f5_strict_vintage_requires_complete_time_bound_revision_evidence(evidence):
    artifact = _registered_artifact()
    envelope = _outcome_envelope(artifact, vintage_evidence=evidence)

    with pytest.raises(ValueError, match="vintage|first_visible|retrieved|revised|source_id"):
        validate_outcome_envelope(artifact, envelope)


def test_f5_legacy_minimal_vintage_no_longer_passes_strict_math_entry():
    records = _records(1)
    records[0]["scoring_as_of"] = "2027-01-02T00:00:00Z"
    records[0]["vintage_evidence"] = {"vintage_id": "vintage-001"}

    result = evaluate_forecast_outcomes(records, min_samples=1, strict_pit=True)

    assert result["groups"][0]["status"] == "non_pit_not_calibratable"
    assert any(
        failure["field"] == "vintage_evidence" for failure in result["groups"][0]["pit_failures"]
    )
