"""PLAN-64：grade_analog 与 grade_phase 的合成规则（SPEC-64 §6.3）。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))  # noqa: guard-sys-path

import cycle_predict as cp  # noqa: E402


@pytest.mark.parametrize(
    "pp,expected",
    [(None, 0), (0.4, 0), (0.99, 0), (1.0, 1), (2.0, 1), (2.01, 2), (-1.0, -1), (-3.0, -2)],
)
def test_grade_from_pp_thresholds(pp, expected):
    assert cp.grade_from_pp(pp) == expected


def test_compose_same_sign_takes_smaller():
    got = cp.compose_grade(2, 1)
    assert got["grade_final"] == 1
    assert got["reason"] == "dual_confirmed"


def test_compose_opposite_sign_goes_zero_with_conflict():
    got = cp.compose_grade(2, -1)
    assert got["grade_final"] == 0
    assert got["reason"] == "signal_conflict"


def test_compose_negative_same_sign_keeps_sign():
    assert cp.compose_grade(-2, -1)["grade_final"] == -1


def test_compose_phase_missing_marked_not_conflict():
    got = cp.compose_grade(0, 1)
    assert got["grade_final"] == 0
    assert got["reason"] == "phase_weight_unavailable"


def test_compose_both_zero_is_single_signal_missing():
    assert cp.compose_grade(0, 0)["reason"] == "single_signal_missing"


@pytest.mark.parametrize(
    "grade,expected",
    [(0, [0.0, 0.0]), (1, [1.0, 2.0]), (2, [2.0, 3.0]), (-1, [-2.0, -1.0]), (-2, [-3.0, -2.0])],
)
def test_pp_range_from_grade_not_a_point(grade, expected):
    assert cp.pp_range_from_grade(grade) == expected
