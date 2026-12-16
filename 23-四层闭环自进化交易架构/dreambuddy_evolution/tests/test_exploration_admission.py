"""Admission exploration semantics approved in SPEC D1."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from dreambuddy_evolution.core.exploration_policy import ExplorationPolicy, ri_tier


@pytest.fixture
def enabled_policy():
    with patch.dict("os.environ", {"ENABLE_EVOLUTION_EXPLORATION": "1"}):
        yield ExplorationPolicy()


@pytest.mark.parametrize(
    ("ri", "expected"),
    [
        (0.4999, ("none", 0.0)),
        (0.50, ("probe", 0.4)),
        (0.5999, ("probe", 0.4)),
        (0.60, ("standard", 0.7)),
        (0.6999, ("standard", 0.7)),
        (0.70, ("trend", 1.0)),
    ],
)
def test_main_chain_ri_tier_boundaries_are_frozen(ri, expected):
    assert ri_tier(ri) == expected


def test_legacy_threshold_methods_keep_their_own_semantics(enabled_policy):
    assert enabled_policy.get_probe_threshold(0) == 0.50
    assert enabled_policy.get_probe_threshold(150) == 0.55
    assert enabled_policy.get_exploration_probe_threshold() == 0.40


def test_disabled_or_unknown_case_count_never_random_explores(enabled_policy):
    with patch.dict("os.environ", {"ENABLE_EVOLUTION_EXPLORATION": ""}):
        disabled = ExplorationPolicy()
    disabled_result = disabled.evaluate_admission(0.49, case_count=0, case_count_source="settled")
    assert disabled_result["admission_mode"] == "disabled"
    assert disabled_result["exploration_hit"] is False
    assert disabled_result["allowed_to_order"] is False
    unknown = enabled_policy.evaluate_admission(
        0.61, case_count=None, case_count_source="unknown", rng_seed=1
    )
    assert unknown["epsilon"] == 0.0
    assert unknown["admission_mode"] == "normal"
    assert unknown["reason"] == "case_count_unknown"


@pytest.mark.parametrize("ri", [0.4999, 0.40])
def test_below_probe_is_shadow_only_when_exploration_hits(enabled_policy, ri):
    result = enabled_policy.evaluate_admission(
        ri, case_count=0, case_count_source="settled", rng_seed=42
    )
    # Find a seed that actually hits epsilon=0.30 deterministically.
    for seed in range(100):
        candidate = enabled_policy.evaluate_admission(
            ri, case_count=0, case_count_source="settled", rng_seed=seed
        )
        if candidate["exploration_hit"]:
            result = candidate
            break
    assert result["exploration_hit"] is True
    assert result["admission_mode"] == "shadow_below_threshold"
    assert result["allowed_to_order"] is False
    assert result["counts_as_live_case"] is False


def test_eligible_signal_can_be_live_explore_without_relaxing_threshold(enabled_policy):
    for seed in range(100):
        result = enabled_policy.evaluate_admission(
            0.50, case_count=0, case_count_source="settled", rng_seed=seed
        )
        if result["exploration_hit"]:
            break
    assert result["admission_mode"] == "live_explore"
    assert result["allowed_to_order"] is True
    assert result["normal_probe_threshold"] == 0.50
    assert result["effective_probe_threshold"] == 0.50
    assert result["counts_as_live_case"] is True


@pytest.mark.parametrize(
    ("count", "expected"),
    [(0, 0.30), (9, 0.30), (10, 0.20), (29, 0.20), (30, 0.10), (99, 0.10), (100, 0.05)],
)
def test_admission_epsilon_uses_approved_case_bands(enabled_policy, count, expected):
    result = enabled_policy.evaluate_admission(
        0.61, case_count=count, case_count_source="settled", rng_seed=0
    )
    assert result["epsilon"] == expected
    assert result["effective_probe_threshold"] == 0.50
    assert result["exploration_enabled"] is True


@pytest.mark.parametrize("count", [-1, "not-a-number"])
def test_invalid_case_count_is_not_treated_as_zero(enabled_policy, count):
    result = enabled_policy.evaluate_admission(
        0.49, case_count=count, case_count_source="settled", rng_seed=0
    )
    assert result["epsilon"] == 0.0
    assert result["exploration_hit"] is False
    assert result["allowed_to_order"] is False


def test_live_explore_tag_does_not_relax_threshold_or_case_accounting(enabled_policy):
    with patch.object(enabled_policy, "should_explore", return_value=True):
        result = enabled_policy.evaluate_admission(0.50, case_count=0, case_count_source="settled")

    assert result["admission_mode"] == "live_explore"
    assert result["allowed_to_order"] is True
    assert result["counts_as_live_case"] is True
    assert result["effective_probe_threshold"] == 0.50


def test_no_hit_below_threshold_stays_rejected(enabled_policy):
    for seed in range(100):
        result = enabled_policy.evaluate_admission(
            0.49, case_count=0, case_count_source="settled", rng_seed=seed
        )
        if not result["exploration_hit"]:
            break
    assert result["admission_mode"] == "normal"
    assert result["allowed_to_order"] is False
    assert result["reason"] == "below_normal_probe"
