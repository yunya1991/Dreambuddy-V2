"""编排/监控 CLI 测试：退出码即契约，输入错误不得静默通过。"""

from __future__ import annotations

import json

import pytest


@pytest.fixture(scope="module")
def orch_cli(orch_cli_mod):
    return orch_cli_mod


@pytest.fixture(scope="module")
def mon_cli(mon_cli_mod):
    return mon_cli_mod


def _write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _state(**overrides):
    base = {
        "spec_hash": "spec-29",
        "last_run_at": "2026-12-20T00:00:00+08:00",
        "last_run_spec_hash": "spec-29",
        "labeled_samples": 1500,
        "last_trained_samples": 1200,
        "now": "2026-12-23T12:00:00+08:00",
    }
    base.update(overrides)
    return base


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


def test_orchestrate_cli_run(orch_cli, tmp_path):
    state = _write(tmp_path / "s.json", _state())
    assert orch_cli.main(["--state", str(state)]) == 0


def test_orchestrate_cli_skip_on_cooldown(orch_cli, tmp_path):
    state = _write(tmp_path / "s.json", _state(last_run_at="2026-12-23T11:00:00+08:00"))
    assert orch_cli.main(["--state", str(state)]) == 2


def test_orchestrate_cli_json_output(orch_cli, tmp_path, capsys):
    state = _write(tmp_path / "s.json", _state())
    assert orch_cli.main(["--state", str(state), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["should_run"] is True and payload["sample_delta"] == 300


def test_orchestrate_cli_missing_state(orch_cli, tmp_path):
    assert orch_cli.main(["--state", str(tmp_path / "nope.json")]) == 1


def test_orchestrate_cli_bad_criteria(orch_cli, tmp_path):
    state = _write(tmp_path / "s.json", _state())
    bad = _write(tmp_path / "c.json", {"version": 1, "orchestrator": {"min_sample_delta": 0}})
    assert orch_cli.main(["--state", str(state), "--criteria", str(bad)]) == 1


def test_monitor_cli_green(mon_cli, tmp_path):
    metrics = _write(tmp_path / "m.json", _metrics())
    assert mon_cli.main(["--metrics", str(metrics)]) == 0


def test_monitor_cli_ticket(mon_cli, tmp_path):
    metrics = _write(tmp_path / "m.json", _metrics(latency_p95_ms=999))
    assert mon_cli.main(["--metrics", str(metrics), "--json"]) == 2


def test_monitor_cli_bad_input(mon_cli, tmp_path):
    bad = tmp_path / "m.json"
    bad.write_text("{not json", encoding="utf-8")
    assert mon_cli.main(["--metrics", str(bad)]) == 1
