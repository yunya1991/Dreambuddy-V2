# -*- coding: utf-8 -*-
"""VS2-P1-03：peer leader / class center 与龙头相对估值测试。"""

import pytest
from force_vector.valuation.leader_center import (
    build_peer_center,
    build_relative_to_leader,
    harmonic_mean,
    weighted_median,
)


def test_weighted_median_and_harmonic_mean_respect_right_skew():
    assert weighted_median([(10.0, 1.0), (20.0, 1.0), (80.0, 1.0)]) == 20.0
    assert harmonic_mean([10.0, 20.0, 40.0]) == pytest.approx(120.0 / 7.0)
    assert harmonic_mean([]) is None
    assert weighted_median([]) is None


def test_class_center_excludes_leader_when_four_nonleaders_exist():
    result = build_peer_center(
        leader="L",
        members=["L", "A", "B", "C", "D", "E"],
        multiples={"L": 100.0, "A": 10.0, "B": 20.0, "C": 30.0, "D": 40.0},
        vertical_percentiles={
            "L": 99.0,
            "A": 20.0,
            "B": 40.0,
            "C": 60.0,
            "D": 80.0,
        },
        evidence_confidence=dict.fromkeys(("L", "A", "B", "C", "D"), 0.8),
        pooled_history=[10.0, 20.0, 30.0, 40.0],
        min_pooled_samples=4,
    )

    assert result["leader_center"] == 99.0
    assert result["leader_included"] is False
    assert result["members_used"] == 4
    assert result["class_median_pct"] == 40.0
    assert result["center_h"] == pytest.approx(19.2)
    assert result["center_h_pct"] == 25.0
    assert result["class_center"] == 32.5
    assert result["relative_to_class"]["A"] == pytest.approx(__import__("math").log(10.0 / 19.2))
    assert "L" not in result["member_weights"]


def test_small_group_includes_leader_with_fixed_one_over_n_weight():
    result = build_peer_center(
        leader="L",
        members=["L", "A", "B"],
        multiples={"L": 10.0, "A": 20.0, "B": 80.0},
        vertical_percentiles={"L": 10.0, "A": 20.0, "B": 80.0},
        evidence_confidence={"L": 0.01, "A": 1.0, "B": 1.0},
        pooled_history=[10.0, 20.0, 80.0],
        min_pooled_samples=3,
    )

    assert result["leader_included"] is True
    assert result["members_used"] == 3
    assert result["member_weights"]["L"] == pytest.approx(1.0 / 3.0)
    assert result["member_weights"]["A"] == pytest.approx(1.0 / 3.0)
    assert result["member_weights"]["B"] == pytest.approx(1.0 / 3.0)
    assert result["class_median_pct"] == 20.0


def test_missing_class_evidence_is_null_not_neutral_50():
    result = build_peer_center(
        leader="L",
        members=["L", "A"],
        multiples={"L": 10.0},
        vertical_percentiles={"L": 70.0},
        evidence_confidence={"L": 0.8},
    )
    assert result["leader_center"] == 70.0
    assert result["class_median_pct"] is None
    assert result["class_center"] is None
    assert "insufficient_peers" in result["degraded"]


def test_relative_to_leader_requires_five_valid_members():
    small = build_relative_to_leader(leader="L", multiples={"L": 10.0, "A": 20.0})
    assert small["available"] is False
    assert small["relative_to_leader"] == {}
    assert small["leader_relative_pct"] == {}
    assert "insufficient_peers" in small["degraded"]

    result = build_relative_to_leader(
        leader="L",
        multiples={"L": 10.0, "A": 20.0, "B": 30.0, "C": 40.0, "D": 50.0},
    )
    assert result["available"] is True
    assert result["relative_to_leader"]["A"] == pytest.approx(__import__("math").log(2.0))
    assert result["leader_relative_pct"]["A"] == 40.0
