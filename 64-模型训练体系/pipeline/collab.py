"""多智能体协作产物契约落地（SPEC §16.3 / §17.6）。

为什么放在 64：这四类产物是「谁提案、谁执行、谁裁决、谁审查」的留痕口径，
与具体模型无关，属于通用域；agent 运行时仍归 59/46/53，本模块不跑任何 agent。

硬口径：
- 提案**必须**预注册：`falsify_condition` 与 `expected_direction` 非空，且跑后不得修改；
- `n_trials` **必须** ≥1（多 agent 并行探索会抬高选择偏差，不登即判无效，C21）；
- 台账**只增不删**，被拒提案必须写 `reject_reason`；
- 一次召唤一个 `program_id`，program 的目标必须可判定（含 metric/target/direction）。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

CHANGE_TYPES = ("feature", "split", "criteria", "impl")
DIRECTIONS = ("increase", "decrease")
CONCLUSIONS = ("positive", "negative", "inconclusive")
LEVELS = ("L0", "L1", "L2")
LEDGER_STATUS = ("accepted", "rejected", "superseded")
SEVERITY = ("low", "medium", "high")
PROGRAM_STATUS = ("planned", "running", "blocked", "done", "aborted")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _require_text(payload: dict, field: str, where: str) -> None:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}.{field} 必须是非空字符串")


def _require_positive_int(payload: dict, field: str, where: str) -> None:
    value = payload.get(field)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{where}.{field} 必须是 ≥1 的整数")


# ---------------------------------------------------------------- 提案


def validate_proposal(proposal: dict) -> None:
    if not isinstance(proposal, dict):
        raise ValueError("proposal 必须是对象")
    for field in ("proposal_id", "domain", "hypothesis", "falsify_condition"):
        _require_text(proposal, field, "proposal")
    if proposal.get("change_type") not in CHANGE_TYPES:
        raise ValueError(f"proposal.change_type 必须是 {CHANGE_TYPES}")
    if proposal.get("expected_direction") not in DIRECTIONS:
        raise ValueError(f"proposal.expected_direction 必须是 {DIRECTIONS}")
    budget = proposal.get("budget")
    if not isinstance(budget, dict):
        raise ValueError("proposal.budget 必须是对象（含 max_iters / max_cpu_min）")
    _require_positive_int(budget, "max_iters", "proposal.budget")
    _require_positive_int(budget, "max_cpu_min", "proposal.budget")
    if proposal.get("pre_registered") is not True:
        raise ValueError("proposal.pre_registered 必须为 true（预注册是硬要求，§16.3）")


def prereg_guard(original: dict, updated: dict) -> None:
    """跑后不得改预注册字段（治"事后讲故事"）。"""
    for payload, label in ((original, "original"), (updated, "updated")):
        if not isinstance(payload, dict):
            raise ValueError(f"{label} 必须是对象")
    for field in ("falsify_condition", "expected_direction"):
        before = original.get(field)
        after = updated.get(field)
        if before is None or after is None:
            raise ValueError(f"预注册字段 {field} 缺失")
        if str(before).strip() != str(after).strip():
            raise ValueError(f"预注册字段 {field} 禁止修改（§16.3 预注册）")


# ---------------------------------------------------------------- 执行 / 裁决 / 审查


def validate_sandbox_run(run: dict) -> None:
    if not isinstance(run, dict):
        raise ValueError("sandbox_run 必须是对象")
    for field in ("run_id", "patch_hash", "worktree_ref"):
        _require_text(run, field, "sandbox_run")
    exit_code = run.get("exit_code")
    if not isinstance(exit_code, int) or isinstance(exit_code, bool):
        raise ValueError("sandbox_run.exit_code 必须是整数")
    duration = run.get("duration_min")
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or duration < 0:
        raise ValueError("sandbox_run.duration_min 必须是非负数")
    artifacts = run.get("artifacts")
    if not isinstance(artifacts, list) or not all(isinstance(item, str) for item in artifacts):
        raise ValueError("sandbox_run.artifacts 必须是字符串列表")


def validate_verdict(verdict: dict) -> None:
    if not isinstance(verdict, dict):
        raise ValueError("verdict 必须是对象")
    _require_text(verdict, "criteria_version", "verdict")
    _require_positive_int(verdict, "n_trials", "verdict")
    metrics = verdict.get("metrics")
    if not isinstance(metrics, dict) or not metrics:
        raise ValueError("verdict.metrics 必须是非空对象")
    win_rate = verdict.get("paired_win_rate")
    if not isinstance(win_rate, (int, float)) or isinstance(win_rate, bool):
        raise ValueError("verdict.paired_win_rate 必须是数值")
    if not 0.0 <= float(win_rate) <= 1.0:
        raise ValueError(f"verdict.paired_win_rate 必须在 [0,1]，当前 {win_rate}")
    if verdict.get("conclusion") not in CONCLUSIONS:
        raise ValueError(f"verdict.conclusion 必须是 {CONCLUSIONS}")
    _require_text(verdict, "reason", "verdict")


def validate_critique(critique: dict) -> None:
    if not isinstance(critique, dict):
        raise ValueError("critique 必须是对象")
    _require_text(critique, "target_proposal", "critique")
    if critique.get("severity") not in SEVERITY:
        raise ValueError(f"critique.severity 必须是 {SEVERITY}")
    concerns = critique.get("concerns")
    if not isinstance(concerns, list) or not concerns:
        raise ValueError("critique.concerns 必须是非空列表")
    for index, concern in enumerate(concerns):
        if not isinstance(concern, dict) or not str(concern.get("text", "")).strip():
            raise ValueError(f"critique.concerns[{index}] 缺 text")
        if concern.get("severity") not in SEVERITY:
            raise ValueError(f"critique.concerns[{index}].severity 必须是 {SEVERITY}")


# ---------------------------------------------------------------- 研发程序（§17.6）


def validate_program(program: dict) -> None:
    if not isinstance(program, dict):
        raise ValueError("program 必须是对象")
    _require_text(program, "program_id", "program")
    scope = program.get("domain_scope")
    if isinstance(scope, str):
        if not scope.strip():
            raise ValueError("program.domain_scope 不能为空")
    elif not isinstance(scope, list) or not scope:
        raise ValueError("program.domain_scope 必须是字符串或非空列表")
    if program.get("level") not in LEVELS:
        raise ValueError(f"program.level 必须是 {LEVELS}")
    objective = program.get("objective")
    if not isinstance(objective, dict):
        raise ValueError("program.objective 必须是对象（目标必须可判定）")
    for field in ("statement", "metric"):
        if not str(objective.get(field, "")).strip():
            raise ValueError(f"program.objective.{field} 不能为空，目标不可判定时禁止启动")
    if objective.get("direction") not in DIRECTIONS:
        raise ValueError(f"program.objective.direction 必须是 {DIRECTIONS}")
    target = objective.get("target")
    if not isinstance(target, (int, float)) or isinstance(target, bool):
        raise ValueError("program.objective.target 必须是数值（可判定指标的目标值）")
    budget = program.get("budget")
    if not isinstance(budget, dict):
        raise ValueError("program.budget 必须是对象")
    _require_positive_int(budget, "max_iters", "program.budget")
    _require_positive_int(budget, "max_cpu_min", "program.budget")
    role_cast = program.get("role_cast")
    if not isinstance(role_cast, dict) or not role_cast:
        raise ValueError("program.role_cast 必须是非空对象（角色必须分派到人/agent）")
    for field in ("stage_plan", "exit_criteria"):
        value = program.get(field)
        if not isinstance(value, list) or not value:
            raise ValueError(f"program.{field} 必须是非空列表")
    if program.get("status") not in PROGRAM_STATUS:
        raise ValueError(f"program.status 必须是 {PROGRAM_STATUS}")
    _require_text(program, "created_by", "program")


# ---------------------------------------------------------------- 台账（只增不删）


def _append_jsonl(path: Path | str, record: dict) -> dict:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    entry = {**record, "recorded_at": record.get("recorded_at") or _now()}
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return entry


def validate_proposal_ledger_entry(entry: dict) -> None:
    if not isinstance(entry, dict):
        raise ValueError("proposal_ledger 条目必须是对象")
    _require_text(entry, "proposal_id", "ledger")
    _require_text(entry, "domain", "ledger")
    if entry.get("status") not in LEDGER_STATUS:
        raise ValueError(f"ledger.status 必须是 {LEDGER_STATUS}")
    if entry.get("status") == "rejected":
        _require_text(entry, "reject_reason", "ledger")


def append_proposal_ledger(path: Path | str, entry: dict) -> dict:
    validate_proposal_ledger_entry(entry)
    return _append_jsonl(path, entry)


def append_program_ledger(path: Path | str, program: dict) -> dict:
    validate_program(program)
    return _append_jsonl(path, program)


def read_jsonl(path: Path | str) -> list[dict]:
    target = Path(path)
    if not target.is_file():
        return []
    rows: list[dict] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows
