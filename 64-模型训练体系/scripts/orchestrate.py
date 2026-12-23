"""编排决策 CLI：读状态快照 → 判定该不该重训（不执行训练）。

用法：
    python3 64-模型训练体系/scripts/orchestrate.py --state /tmp/orch_state.json
    python3 64-模型训练体系/scripts/orchestrate.py --state /tmp/orch_state.json --json

state 必填 ``spec_hash``；可选 ``last_run_at`` / ``last_run_spec_hash`` /
``labeled_samples`` / ``last_trained_samples`` / ``psi`` / ``drift_confirmed`` /
``manual`` / ``now``。字段口径见 pipeline/orchestrator.py。

退出码：0=应重训；2=不重训（未触发或冷却）；1=输入/阈值错误。
"""

from __future__ import annotations

import argparse
import json
import sys
from importlib import util as import_util
from pathlib import Path
from typing import Sequence

BASE = Path(__file__).resolve().parents[1]
DEFAULT_CRITERIA = BASE / "registry" / "criteria.lock.json"


def _load(name: str, relpath: str):
    spec = import_util.spec_from_file_location(name, BASE / relpath)
    module = import_util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="64 域 L3 编排：判定该不该重训")
    parser.add_argument("--state", required=True, help="状态快照 JSON 路径")
    parser.add_argument("--criteria", default=str(DEFAULT_CRITERIA))
    parser.add_argument("--json", action="store_true", help="输出完整决策 JSON")
    args = parser.parse_args(argv)

    state_path = Path(args.state)
    if not state_path.is_file():
        print(f"[orchestrate] 状态文件不存在: {state_path}", file=sys.stderr)
        return 1

    orch_mod = _load("db64_orchestrator_cli", "pipeline/orchestrator.py")
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        criteria = orch_mod.load_criteria(args.criteria)
        decision = orch_mod.should_run(state, criteria)
    except (ValueError, json.JSONDecodeError, FileNotFoundError) as error:
        print(f"[orchestrate] 输入不合法: {error}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(decision, ensure_ascii=False, indent=2))
    else:
        verdict = "RUN" if decision["should_run"] else "SKIP"
        triggers = ",".join(decision["triggers"]) or "-"
        print(
            f"[orchestrate] {verdict} spec={decision['spec_hash']} "
            f"triggers={triggers} cooldown={decision['cooldown']['active']} "
            f"criteria_v={decision['criteria_version']}"
        )
        for reason in decision["reasons"]:
            print(f"[orchestrate]   依据: {reason}")

    return 0 if decision["should_run"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
