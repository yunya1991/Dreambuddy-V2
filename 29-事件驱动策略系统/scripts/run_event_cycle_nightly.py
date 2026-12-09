#!/usr/bin/env python3
"""run_event_cycle_nightly — 29 历史周期推演本地/云端只读链路夜间编排。

只写 29 runtime；不安装定时器、不写 18/19 生产表。每步记录 exit_code 与日志，
失败即停止，避免继续生成看似完整的下游快照。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_REPORT = BASE_DIR / "runtime" / "event_cycle_nightly_last_run.json"
DEFAULT_PROMOTION_VERDICT = BASE_DIR / "runtime" / "event_fusion_promotion_verdict.json"
PIPELINE = (
    ("event_results", "backfill_event_results.py", True),
    ("cases", "build_event_cases.py", True),
    ("outcomes", "backfill_case_outcomes.py", False),
    ("regime", "build_cycle_regime.py", True),
    ("forecasts", "build_cycle_forecasts.py", True),
    ("evidence", "build_event_scenario_evidence.py", True),
    ("fusion", "build_event_fusion.py", False),
    ("gate_calibration", "build_event_fusion_gate_calibration.py", False),
    ("veto_projection", "build_event_fusion_veto.py", False),
    ("consistency", "verify_fusion_consistency.py", True),
    ("calibration", "build_forecast_calibration.py", False),
    ("snapshot", "build_cycle_snapshot.py", False),
    ("archive", "archive_fusion_snapshot.py", False),
    ("promotion_gate", "check_fusion_promotion_gate.py", False),
    ("history", "build_event_history.py", True),
    ("history_regulator_report", "build_history_regulator_report.py", True),
    ("cycle_health", "build_event_cycle_health.py", True),
)
_STEP_ARGS = {
    "promotion_gate": ("--report-only", "--out", str(DEFAULT_PROMOTION_VERDICT)),
}

# 融合门禁 live 只在显式开关下启用；缺省全部走 shadow，不触碰生产门禁文件。
_LIVE_GATE_ARGS = {
    "fusion": ("--gate-mode", "live"),
    "gate_calibration": ("--live", "--live-waiver"),
    "veto_projection": ("--live",),
}


def _persist(report: dict[str, Any], report_path: str | Path) -> None:
    path = Path(report_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def run(
    *,
    report_path: str | Path = DEFAULT_REPORT,
    runner: Callable[..., Any] = subprocess.run,
    now: datetime | None = None,
    fusion_gate_live: bool = False,
) -> dict[str, Any]:
    moment = now or datetime.now(timezone.utc)
    as_of = moment.isoformat()
    report: dict[str, Any] = {
        "ok": True,
        "as_of": as_of,
        "fusion_gate_live": fusion_gate_live,
        "steps": [],
    }
    for name, script, accepts_as_of in PIPELINE:
        command = [sys.executable, str(BASE_DIR / "scripts" / script)]
        if accepts_as_of:
            command += ["--as-of", as_of]
        command += list(_STEP_ARGS.get(name, ()))
        if fusion_gate_live:
            command += list(_LIVE_GATE_ARGS.get(name, ()))
        try:
            completed = runner(command, cwd=BASE_DIR, capture_output=True, text=True, timeout=600)
            step = {
                "name": name,
                "script": script,
                "command": command,
                "exit_code": int(completed.returncode),
                "stdout": str(completed.stdout or "")[-4000:],
                "stderr": str(completed.stderr or "")[-4000:],
            }
        except Exception as exc:  # noqa: BLE001 - 失败必须落审计报告
            step = {
                "name": name,
                "script": script,
                "command": command,
                "exit_code": None,
                "error": f"{type(exc).__name__}: {exc}",
            }
        report["steps"].append(step)
        if step["exit_code"] != 0:
            report["ok"] = False
            report["failed_step"] = name
        # 每步落盘：cycle_health 作为最后一步需要读到本次运行而非上一晚的报告
        _persist(report, report_path)
        if step["exit_code"] != 0:
            break
    path = Path(report_path)
    _persist(report, report_path)
    report["report_path"] = str(path)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 历史周期推演夜间回写入口")
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument(
        "--fusion-gate-live",
        action="store_true",
        help="融合门禁切 live（写 runtime/event_fusion_veto_state.json），缺省 shadow",
    )
    args = parser.parse_args(argv)
    report = run(report_path=args.report, fusion_gate_live=args.fusion_gate_live)
    print(
        json.dumps(
            {
                "ok": report["ok"],
                "as_of": report["as_of"],
                "steps": len(report["steps"]),
                "fusion_gate_live": report["fusion_gate_live"],
                "failed_step": report.get("failed_step"),
                "report": report["report_path"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
