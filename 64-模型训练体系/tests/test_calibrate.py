"""S4 校准件测试（SPEC §6 S4、C5：只允许 train 段拟合）。"""

from __future__ import annotations

import pytest

PROBS = [0.05, 0.1, 0.2, 0.35, 0.5, 0.65, 0.8, 0.9, 0.95, 0.4, 0.6, 0.3]
LABELS = [0, 0, 0, 1, 0, 1, 1, 1, 1, 0, 1, 0]


def test_fit_none_is_identity(calibrate_mod):
    calibration = calibrate_mod.fit("none", PROBS, LABELS)
    assert calibration["method"] == "none"
    assert calibration["fit_on"] == "train_only"
    assert calibrate_mod.apply(calibration, PROBS) == pytest.approx(PROBS)


def test_fit_rejects_non_train_segment(calibrate_mod):
    with pytest.raises(ValueError, match="C5"):
        calibrate_mod.fit("platt", PROBS, LABELS, fit_on="all")


def test_single_class_rejected(calibrate_mod):
    with pytest.raises(ValueError, match="单一类别"):
        calibrate_mod.fit_platt([0.1, 0.2, 0.3], [1, 1, 1])


def test_unknown_method_rejected(calibrate_mod):
    with pytest.raises(ValueError):
        calibrate_mod.fit("beta", PROBS, LABELS)


def test_platt_outputs_valid_probabilities_and_monotone(calibrate_mod):
    calibration = calibrate_mod.fit_platt(PROBS, LABELS)
    applied = calibrate_mod.apply(calibration, sorted(PROBS))
    assert all(0.0 <= value <= 1.0 for value in applied)
    assert all(left <= right + 1e-12 for left, right in zip(applied, applied[1:], strict=False))


def test_platt_reduces_log_loss_on_overconfident_scores(calibrate_mod):
    probs = [0.01, 0.02, 0.98, 0.99] * 25
    labels = [0, 0, 1, 1] * 25
    calibration = calibrate_mod.fit_platt(probs, labels)
    before = calibrate_mod.log_loss(probs, labels)
    after = calibrate_mod.log_loss(calibrate_mod.apply(calibration, probs), labels)
    assert after <= before + 1e-9


def test_isotonic_is_monotone_and_bounded(calibrate_mod):
    calibration = calibrate_mod.fit_isotonic(PROBS, LABELS)
    xs = sorted({*PROBS, 0.0, 1.0})
    applied = calibrate_mod.apply(calibration, xs)
    assert all(0.0 <= value <= 1.0 for value in applied)
    assert all(left <= right + 1e-12 for left, right in zip(applied, applied[1:], strict=False))


def test_isotonic_params_are_sorted(calibrate_mod):
    calibration = calibrate_mod.fit_isotonic(PROBS, LABELS)
    xs = calibration["params"]["x"]
    assert xs == sorted(xs)


def test_temperature_is_positive_and_monotone(calibrate_mod):
    calibration = calibrate_mod.fit_temperature(PROBS, LABELS)
    assert calibration["params"]["temperature"] > 0
    applied = calibrate_mod.apply(calibration, sorted(PROBS))
    assert all(left <= right + 1e-12 for left, right in zip(applied, applied[1:], strict=False))


def test_temperature_grid_must_be_positive(calibrate_mod):
    with pytest.raises(ValueError):
        calibrate_mod.fit_temperature(PROBS, LABELS, grid=[0.0, 1.0])


def test_apply_rejects_method_mismatch(calibrate_mod):
    calibration = calibrate_mod.fit_platt(PROBS, LABELS)
    with pytest.raises(ValueError, match="不匹配"):
        calibrate_mod.apply_platt(calibrate_mod.fit_isotonic(PROBS, LABELS), PROBS)
    # method 与 params 不自洽（被改标）时不得静默产出
    relabeled = dict(calibration, method="isotonic")
    with pytest.raises(ValueError, match="缺参数"):
        calibrate_mod.apply(relabeled, PROBS)
    with pytest.raises(ValueError, match="未知校准方法"):
        calibrate_mod.apply({"method": "beta", "params": {"a": 1}}, PROBS)


def test_input_validation(calibrate_mod):
    with pytest.raises(ValueError):
        calibrate_mod.fit_platt([0.1, 0.2], [0])
    with pytest.raises(ValueError):
        calibrate_mod.fit_platt([1.2, 0.2], [0, 1])
    with pytest.raises(ValueError):
        calibrate_mod.fit_platt([0.2, 0.3], [0, 2])


def test_calibration_is_json_serializable(calibrate_mod):
    import json

    for method in ("platt", "isotonic", "temperature"):
        payload = calibrate_mod.fit(method, PROBS, LABELS)
        assert json.loads(json.dumps(payload)) == payload
