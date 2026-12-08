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
        "build_forecast_calibration.py",
        "build_cycle_snapshot.py",
    ]
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert len(payload["steps"]) == 7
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
