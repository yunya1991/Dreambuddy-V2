"""M3 夜间回写编排：顺序、失败停止与可追踪报告。"""

from __future__ import annotations

import importlib.util
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "run_event_cycle_nightly.py"
    spec = importlib.util.spec_from_file_location("run_event_cycle_nightly", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_nightly_pipeline_runs_all_steps_in_order(tmp_path):
    calls = []

    def runner(cmd, **kwargs):
        calls.append(Path(cmd[1]).name)
        return subprocess.CompletedProcess(cmd, 0, stdout='{"ok":true}', stderr="")

    script = _load_script()
    report = tmp_path / "last.json"
    result = script.run(
        report_path=report, runner=runner, now=datetime(2026, 12, 7, tzinfo=timezone.utc)
    )
    assert result["ok"] is True
    assert calls == [
        "backfill_event_results.py",
        "build_event_cases.py",
        "backfill_case_outcomes.py",
        "build_cycle_regime.py",
        "build_cycle_forecasts.py",
        "build_event_scenario_evidence.py",
        "build_event_fusion.py",
        "build_event_fusion_gate_calibration.py",
        "build_event_fusion_veto.py",
        "verify_fusion_consistency.py",
        "build_forecast_calibration.py",
        "build_cycle_snapshot.py",
        "archive_fusion_snapshot.py",
        "check_fusion_promotion_gate.py",
        "build_event_history.py",
        "build_history_regulator_report.py",
        "build_event_cycle_health.py",
    ]
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert len(payload["steps"]) == 17
    assert all(row["exit_code"] == 0 for row in payload["steps"])


def test_nightly_pipeline_stops_at_first_failure(tmp_path):
    calls = []

    def runner(cmd, **kwargs):
        calls.append(Path(cmd[1]).name)
        code = 1 if len(calls) == 2 else 0
        return subprocess.CompletedProcess(cmd, code, stdout="", stderr="boom")

    script = _load_script()
    report = tmp_path / "last.json"
    result = script.run(
        report_path=report, runner=runner, now=datetime(2026, 12, 7, tzinfo=timezone.utc)
    )
    assert result["ok"] is False
    assert len(calls) == 2
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["steps"][-1]["stderr"] == "boom"
    assert payload["steps"][-1]["exit_code"] == 1


def test_nightly_pipeline_runs_fusion_after_analog_forecasts():
    nightly = _load_script()
    names = [name for name, _, _ in nightly.PIPELINE]
    assert names.index("forecasts") < names.index("evidence")
    assert names.index("evidence") < names.index("fusion")
    assert names.index("fusion") < names.index("snapshot")


def test_nightly_pipeline_runs_gate_calibration_and_projection_before_snapshot():
    nightly = _load_script()
    names = [name for name, _, _ in nightly.PIPELINE]
    assert names.index("fusion") < names.index("gate_calibration")
    assert names.index("gate_calibration") < names.index("veto_projection")
    assert names.index("veto_projection") < names.index("snapshot")


def test_live_gate_flag_is_opt_in_and_passed_to_gate_steps(tmp_path):
    commands = {}

    def runner(cmd, **kwargs):
        commands[Path(cmd[1]).name] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

    nightly = _load_script()
    nightly.run(report_path=tmp_path / "shadow.json", runner=runner)
    assert "--live" not in commands["build_event_fusion_veto.py"]
    assert "--gate-mode" not in commands["build_event_fusion.py"]

    commands.clear()
    nightly.run(report_path=tmp_path / "live.json", runner=runner, fusion_gate_live=True)
    assert "--live" in commands["build_event_fusion_gate_calibration.py"]
    assert "--live-waiver" in commands["build_event_fusion_gate_calibration.py"]
    assert "--live" in commands["build_event_fusion_veto.py"]
    assert commands["build_event_fusion.py"][-2:] == ["--gate-mode", "live"]


def test_event_cycle_systemd_units_run_nightly_as_luke():
    root = Path(__file__).resolve().parents[2]
    service = (root / "deploy/systemd/dreambuddy-event-cycle.service").read_text(encoding="utf-8")
    timer = (root / "deploy/systemd/dreambuddy-event-cycle.timer").read_text(encoding="utf-8")

    assert "Type=oneshot" in service
    assert "User=luke" in service
    assert "Group=luke" in service
    assert "WorkingDirectory=/home/luke/dreambuddy/29-事件驱动策略系统" in service
    assert "run_event_cycle_nightly.py" in service
    assert "OnCalendar=*-*-* 05:40:00" in timer
    assert "Persistent=true" in timer
    assert "Unit=dreambuddy-event-cycle.service" in timer
    assert "WantedBy=timers.target" in timer


def test_live_gate_dropins_enable_fusion_enforcement():
    root = Path(__file__).resolve().parents[2]
    cycle = (
        root / "deploy/systemd/dreambuddy-event-cycle.service.d/10-fusion-live.conf"
    ).read_text(encoding="utf-8")
    chain = (
        root / "deploy/systemd/dreambuddy-nn-live-chain.service.d/60-event-fusion-veto.conf"
    ).read_text(encoding="utf-8")

    assert "ExecStart=" in cycle
    assert "--fusion-gate-live" in cycle
    assert "EVENT_FUSION_VETO_ENFORCE=1" in chain
