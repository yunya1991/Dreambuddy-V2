"""P3 校准器测试：isotonic / platt / shrink / none 的拟合、落盘与重建。"""

from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    # 29 域根目录含中文，非合法包名；与同目录既有测试一致（B-003 可审计豁免）
    sys.path.insert(0, str(BASE))  # noqa: guard-sys-path

from event_driven.m1_model import (  # noqa: E402
    _calibrator_payload,
    _fit_calibrator,
    _load_calibrator,
)

SCORES = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]
LABELS = [0, 0, 1, 0, 1, 1, 1, 1]


def _round_trip(calibrator, values=SCORES) -> list[float]:
    payload = _calibrator_payload(calibrator)
    rebuilt = _load_calibrator(payload)
    assert rebuilt is not None, payload
    return rebuilt.predict(values)


def test_isotonic_fit_and_round_trip():
    cal = _fit_calibrator(SCORES, LABELS, "isotonic")
    assert _calibrator_payload(cal)["type"] == "isotonic"
    original = cal.predict(SCORES)
    rebuilt = _round_trip(cal)
    for left, right in zip(original, rebuilt, strict=False):
        assert abs(left - right) < 1e-6


def test_platt_fit_and_round_trip():
    cal = _fit_calibrator(SCORES, LABELS, "platt")
    payload = _calibrator_payload(cal)
    assert payload["type"] == "platt"
    assert "coef" in payload and "intercept" in payload
    original = cal.predict(SCORES)
    rebuilt = _round_trip(cal)
    for left, right in zip(original, rebuilt, strict=False):
        assert abs(left - right) < 1e-6
        assert 0.0 <= right <= 1.0
    # 单调增（LABELS 随 SCORES 上升）
    assert original[0] <= original[-1]


def test_shrink_pulls_toward_base():
    cal = _fit_calibrator(SCORES, LABELS, "shrink", shrink_weight=0.5)
    payload = _calibrator_payload(cal)
    assert payload["type"] == "shrink"
    assert payload["weight"] == 0.5
    iso = _fit_calibrator(SCORES, LABELS, "isotonic")
    shrunk = cal.predict(SCORES)
    full = iso.predict(SCORES)
    base = sum(LABELS) / len(LABELS)
    for value, target, full_value in zip(shrunk, [base] * len(SCORES), full, strict=False):
        assert abs(value - (0.5 * full_value + 0.5 * target)) < 1e-6


def test_none_is_identity():
    cal = _fit_calibrator(SCORES, LABELS, "none")
    assert cal.predict(SCORES) == SCORES
    assert _calibrator_payload(cal)["type"] == "none"
    assert _load_calibrator({"type": "none"}).predict([0.3]) == [0.3]


def test_single_class_falls_back_to_identity():
    cal = _fit_calibrator(SCORES, [1] * len(SCORES), "platt")
    assert cal.predict([0.2, 0.8]) == [0.2, 0.8]


def test_empty_inputs_are_safe():
    cal = _fit_calibrator([], [], "isotonic")
    assert cal.predict([]) == []


def test_load_missing_params_returns_none():
    assert _load_calibrator({"type": "platt"}) is None
    assert _load_calibrator({"type": "isotonic"}) is None
