"""三层监控测试（SPEC §15.6：system / data / model；阈值版本化，漂移只开验证单）。"""

from __future__ import annotations

import json

import pytest


def _metrics(**overrides):
    base = {
        "load_ms": 800,
        "latency_p95_ms": 120,
        "error_rate": 0.002,
        "missing_rate": 0.01,
        "schema_changed": False,
        "feature_psi": 0.04,
        "primary_metric": 0.182,
        "baseline_metric": 0.183,
        "calibration_drift": 0.01,
        "regime_degradation": 0.02,
    }
    base.update(overrides)
    return base


def _thresholds(**overrides):
    base = {
        "version": 1,
        "system": {"max_load_ms": 2000, "max_latency_p95_ms": 500, "max_error_rate": 0.01},
        "data": {"max_missing_rate": 0.05, "psi_warn": 0.1, "psi_block": 0.25},
        "model": {
            "max_primary_degradation": 0.1,
            "max_calibration_drift": 0.05,
            "max_regime_degradation": 0.15,
        },
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------- 全绿


def test_all_green(mon_mod):
    result = mon_mod.evaluate(_metrics(), _thresholds())
    assert result["ok"] is True
    assert result["actions"] == []
    assert result["tickets"] == []
    assert result["thresholds_version"] == 1


# ---------------------------------------------------------------- system 层


def test_system_latency_triggers_fallback(mon_mod):
    result = mon_mod.evaluate(_metrics(latency_p95_ms=900), _thresholds())
    assert result["ok"] is False
    assert "fallback" in result["actions"]
    assert result["layers"]["system"]["breaches"] == ["latency_p95_ms"]
    ticket = result["tickets"][0]
    assert ticket["layer"] == "system" and ticket["requires_human_confirmation"] is False


def test_system_error_rate_triggers_fallback(mon_mod):
    result = mon_mod.evaluate(_metrics(error_rate=0.2), _thresholds())
    assert "fallback" in result["actions"]
    assert result["layers"]["system"]["ok"] is False


# ---------------------------------------------------------------- data 层


def test_data_missing_rate_opens_ticket_not_retrain(mon_mod):
    result = mon_mod.evaluate(_metrics(missing_rate=0.3), _thresholds())
    assert result["ok"] is False
    assert "open_ticket" in result["actions"]
    assert "retrain" not in result["actions"]
    assert result["layers"]["data"]["ok"] is False


def test_schema_change_opens_ticket(mon_mod):
    result = mon_mod.evaluate(_metrics(schema_changed=True), _thresholds())
    assert "open_ticket" in result["actions"]
    assert any(t["metric"] == "schema_changed" for t in result["tickets"])


def test_psi_warn_does_not_fail_but_is_reported(mon_mod):
    result = mon_mod.evaluate(_metrics(feature_psi=0.15), _thresholds())
    assert result["ok"] is True
    assert result["layers"]["data"]["warnings"]
    assert result["tickets"] == []


def test_psi_block_opens_ticket(mon_mod):
    result = mon_mod.evaluate(_metrics(feature_psi=0.3), _thresholds())
    assert result["ok"] is False
    assert any(t["metric"] == "feature_psi" for t in result["tickets"])


# ---------------------------------------------------------------- model 层


def test_model_metric_degradation_requires_human(mon_mod):
    # brier 越低越好：0.32 vs 0.18 → 退化 0.14 > 阈值 0.1
    result = mon_mod.evaluate(_metrics(primary_metric=0.32, baseline_metric=0.18), _thresholds())
    assert result["ok"] is False
    ticket = [t for t in result["tickets"] if t["layer"] == "model"][0]
    assert ticket["requires_human_confirmation"] is True


def test_model_calibration_and_regime(mon_mod):
    result = mon_mod.evaluate(
        _metrics(calibration_drift=0.2, regime_degradation=0.5), _thresholds()
    )
    metrics = {t["metric"] for t in result["tickets"]}
    assert {"calibration_drift", "regime_degradation"} <= metrics


# ---------------------------------------------------------------- PSI 原语


def test_psi_identical_distribution_is_zero(mon_mod):
    assert mon_mod.population_stability_index([0.2, 0.3, 0.5], [0.2, 0.3, 0.5]) == pytest.approx(
        0.0, abs=1e-9
    )


def test_psi_shift_is_large(mon_mod):
    value = mon_mod.population_stability_index([0.2, 0.3, 0.5], [0.5, 0.3, 0.2])
    assert value > 0.25


def test_psi_rejects_bad_input(mon_mod):
    with pytest.raises(ValueError):
        mon_mod.population_stability_index([0.5, 0.5], [1.0])
    with pytest.raises(ValueError):
        mon_mod.population_stability_index([-0.1, 1.1], [0.5, 0.5])


# ---------------------------------------------------------------- 阈值版本化


def test_threshold_override_takes_effect(mon_mod):
    strict = _thresholds(
        system={"max_load_ms": 500, "max_latency_p95_ms": 100, "max_error_rate": 0.0}
    )
    result = mon_mod.evaluate(_metrics(), strict)
    assert result["ok"] is False
    assert "fallback" in result["actions"]


def test_load_thresholds_from_lock(mon_mod, tmp_path):
    lock = tmp_path / "criteria.lock.json"
    lock.write_text(
        json.dumps({"version": 7, "orchestrator": {}, "monitor": _thresholds(version=7)}),
        encoding="utf-8",
    )
    thresholds = mon_mod.load_thresholds(lock)
    assert thresholds["version"] == 7
    result = mon_mod.evaluate(_metrics(), thresholds)
    assert result["thresholds_version"] == 7


def test_default_thresholds_file_exists(mon_mod):
    thresholds = mon_mod.load_thresholds(mon_mod.DEFAULT_THRESHOLDS_PATH)
    assert thresholds["system"]["max_latency_p95_ms"] > 0
    assert thresholds["data"]["psi_block"] > thresholds["data"]["psi_warn"]


# ---------------------------------------------------------------- 多层共存


def test_tickets_do_not_mask_each_other(mon_mod):
    result = mon_mod.evaluate(
        _metrics(latency_p95_ms=999, missing_rate=0.4, primary_metric=0.3),
        _thresholds(),
    )
    layers = {t["layer"] for t in result["tickets"]}
    assert {"system", "data", "model"} <= layers
    assert len(result["actions"]) == 2 and "fallback" in result["actions"]
