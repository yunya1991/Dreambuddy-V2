# -*- coding: utf-8 -*-
"""GR-F5 写入级准入适配器（23 逆向错误案例库）。

与 DreamOS 侧同构：只通过 45 ``evalctl case-admission-gate`` 子进程裁决，
不跨域 import；缺失/非 pass/异常均 fail-closed。
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

EVAL_DOMAIN = Path(__file__).resolve().parents[3] / "45-评测系统"
FORBIDDEN_KEYS = (
    "base_model_reproducible",
    "ssot_covered",
    "process_trace",
    "reverse_engineerable",
)
DIMENSIONS = ("correctness", "reusability", "incremental", "cost")
_EXPECTED_RC = {"pass": 0, "reject": 2, "insufficient-evidence": 3}

Runner = Callable[[dict, Path], Tuple[int, dict]]


class AdmissionDenied(PermissionError):
    def __init__(self, exit_code: int, reasons: list[str], decision: Optional[dict] = None):
        self.exit_code = int(exit_code)
        self.reasons = list(reasons) or ["admission_denied"]
        self.decision = decision or {}
        super().__init__("; ".join(self.reasons))


def build_reverse_case_admission(
    *,
    case_id: str,
    derive_result: Any,
    snapshot: dict[str, Any],
    outcome: dict[str, Any],
    existing_cases: Optional[list[dict[str, Any]]] = None,
) -> dict:
    """为逆向错误案例自动生成 GR-F5 记录（只陈述可核验事实）。

    * 正确性：错误维度非空、根因/置信度齐备、outcome 已闭环；
      若 outcome 带 ``realized_pnl_pct`` 与 ``expected_pnl_pct``，核对一致。
    * 可复用性：错误维度、根因类型、标的/动作/快照摘要完整。
    * 增量：同一 ``wrong_dimensions`` 组合（集合）已存在 → 0 分；
      与既有案例有部分维度重叠 → 0.7；全新组合 → 0.9。
    * 成本：按案例 JSON 字节数评分。
    """
    wrong_dims = [str(d) for d in (getattr(derive_result, "wrong_dimensions", []) or [])]
    root_cause = getattr(derive_result, "root_cause", "")
    root_type = getattr(derive_result, "root_cause_type", "unknown")
    confidence = getattr(derive_result, "confidence", None)
    real_outcome = outcome.get("real_outcome") if isinstance(outcome, dict) else None

    correctness_problems: list[str] = []
    if not wrong_dims:
        correctness_problems.append("wrong_dimensions_empty")
    if not isinstance(root_cause, str) or not root_cause.strip():
        correctness_problems.append("root_cause_missing")
    if not isinstance(root_type, str) or not root_type.strip():
        correctness_problems.append("root_cause_type_missing")
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not math.isfinite(float(confidence))
        or not 0.0 <= float(confidence) <= 1.0
    ):
        correctness_problems.append("confidence_invalid")
    if not isinstance(real_outcome, str) or not real_outcome.strip():
        correctness_problems.append("real_outcome_missing")

    if correctness_problems:
        correctness = 0.0
        correctness_evidence = "自动核验失败：" + ",".join(correctness_problems)
    else:
        correctness = 0.8
        correctness_evidence = (
            f"错误维度 {','.join(wrong_dims)}、根因 {root_type}、"
            f"置信度 {float(confidence):.3f}、真实结果 {real_outcome} 已闭环；"
            "未提供交易所成交回执时不做外部盈亏核对"
        )
        expected = outcome.get("expected_pnl_pct")
        realized = outcome.get("realized_pnl_pct")
        if expected is not None and realized is not None:
            try:
                expected_value = float(expected)
                realized_value = float(realized)
                if not (math.isfinite(expected_value) and math.isfinite(realized_value)):
                    raise ValueError("pnl_not_finite")
                deviation = abs(expected_value - realized_value)
            except (TypeError, ValueError):
                deviation = float("inf")
            if deviation > 0.0005:
                correctness = 0.0
                correctness_evidence += f"；预期/实际盈亏不一致 deviation={deviation:.6f}"
            else:
                correctness = 1.0
                correctness_evidence += f"；预期/实际盈亏一致 deviation={deviation:.6f}"

    symbol = snapshot.get("symbol") if isinstance(snapshot, dict) else None
    action = snapshot.get("action") if isinstance(snapshot, dict) else None
    reusable_parts = [
        bool(wrong_dims),
        isinstance(root_cause, str) and bool(root_cause.strip()),
        isinstance(symbol, str) and bool(symbol.strip()),
        isinstance(action, str) and bool(action.strip()),
        bool(getattr(derive_result, "optimization_action", "")),
    ]
    reusability = round(0.6 + 0.08 * sum(reusable_parts[1:]), 6) if reusable_parts[0] else 0.0
    reuse_evidence = (
        f"错误维度={wrong_dims}，根因/标的/动作/优化建议完整性 "
        f"{sum(reusable_parts)}/{len(reusable_parts)}"
    )

    target = set(wrong_dims)
    same_combo = False
    max_overlap = 0
    for existing in existing_cases or []:
        if not isinstance(existing, dict):
            continue
        if existing.get("case_id") == case_id:
            continue
        dims = {str(d) for d in (existing.get("wrong_dimensions") or [])}
        if dims == target:
            same_combo = True
            break
        max_overlap = max(max_overlap, len(dims & target))
    if same_combo:
        incremental = 0.0
        incremental_evidence = f"相同错误维度组合 {sorted(target)} 已入库，重复错误模式不重复写入"
    elif max_overlap:
        incremental = 0.7
        incremental_evidence = f"与既有案例部分维度重叠（{max_overlap} 个），组合不同"
    else:
        incremental = 0.9
        incremental_evidence = "库内无相同/重叠错误维度组合"

    try:
        size = len(
            json.dumps(
                {"dims": wrong_dims, "root_cause": root_cause, "snapshot": snapshot},
                ensure_ascii=False,
                default=str,
            ).encode("utf-8")
        )
    except (TypeError, ValueError):
        size = 262144
    cost = 1.0 if size <= 4096 else max(0.0, 1.0 - size / 262144.0)
    cost_evidence = f"案例摘要约 {size} bytes"

    return {
        "case_id": case_id,
        "forbidden": dict.fromkeys(FORBIDDEN_KEYS, False),
        "dimensions": {
            "correctness": {"score": round(correctness, 6), "evidence": correctness_evidence},
            "reusability": {"score": reusability, "evidence": reuse_evidence},
            "incremental": {"score": incremental, "evidence": incremental_evidence},
            "cost": {"score": round(cost, 6), "evidence": cost_evidence},
        },
    }


def verify_admission(
    record: Any,
    *,
    case_id: Optional[str] = None,
    runner: Optional[Runner] = None,
    timeout_s: int = 120,
) -> dict:
    if record is None:
        raise AdmissionDenied(3, ["admission_record_missing"])
    if not isinstance(record, dict):
        raise AdmissionDenied(4, ["admission_record_invalid:root_not_object"])
    rid = record.get("case_id")
    if not isinstance(rid, str) or not rid.strip():
        raise AdmissionDenied(4, ["admission_record_invalid:case_id_missing"])
    if case_id is not None and rid.strip() != str(case_id):
        raise AdmissionDenied(4, [f"case_id_mismatch:{rid}!={case_id}"])

    problems = _validate_record(record)
    if problems:
        raise AdmissionDenied(3, [f"admission_record_invalid:{p}" for p in problems])

    run = runner or (lambda rec, base: _cli_runner(rec, base, timeout_s))
    try:
        rc, decision = run(record, EVAL_DOMAIN)
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        raise AdmissionDenied(4, [f"admission_gate_error:{exc}"]) from exc

    if not isinstance(decision, dict):
        raise AdmissionDenied(4, ["admission_gate_inconsistent:decision_not_object"])
    verdict = str(decision.get("verdict") or "")
    allowed = decision.get("allowed")
    if (
        _EXPECTED_RC.get(verdict) != rc
        or not isinstance(allowed, bool)
        or allowed != (verdict == "pass")
    ):
        raise AdmissionDenied(
            4,
            [f"admission_gate_inconsistent:rc={rc},verdict={verdict},allowed={allowed}"],
            decision,
        )
    if verdict != "pass":
        reasons = decision.get("reasons") or [f"admission_{verdict}"]
        raise AdmissionDenied(rc if rc in (2, 3) else 2, reasons, decision)
    return decision


def _validate_record(record: dict) -> list[str]:
    problems: list[str] = []
    forbidden = record.get("forbidden")
    if not isinstance(forbidden, dict):
        problems.append("forbidden_missing")
    else:
        for key in FORBIDDEN_KEYS:
            if not isinstance(forbidden.get(key), bool):
                problems.append(f"forbidden.{key}_undeclared")

    dimensions = record.get("dimensions")
    if not isinstance(dimensions, dict):
        return problems + ["dimensions_missing"]
    for dim in DIMENSIONS:
        entry = dimensions.get(dim)
        if not isinstance(entry, dict):
            problems.append(f"dim.{dim}_missing")
            continue
        score = entry.get("score")
        if (
            isinstance(score, bool)
            or not isinstance(score, (int, float))
            or not math.isfinite(float(score))
            or not 0.0 <= float(score) <= 1.0
        ):
            problems.append(f"dim.{dim}_score_invalid")
        if not isinstance(entry.get("evidence"), str) or not entry["evidence"].strip():
            problems.append(f"dim.{dim}_evidence_missing")
    return problems


def _cli_runner(record: dict, root: Path, timeout_s: int = 120) -> Tuple[int, dict]:
    if not (root / "api" / "cli.py").is_file():
        raise OSError(f"45 评测系统目录不可用：{root}")
    with tempfile.TemporaryDirectory(prefix="gr_f5_reverse_") as tmp:
        tmp_dir = Path(tmp)
        record_path = tmp_dir / "record.json"
        decision_path = tmp_dir / "decision.json"
        record_path.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["EVAL_STORE_PATH"] = str(tmp_dir / "eval_store.json")
        env.pop("EVAL_PG_DSN", None)
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "api.cli",
                "case-admission-gate",
                "--record",
                str(record_path),
                "--out",
                str(decision_path),
            ],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if decision_path.is_file():
            decision = json.loads(decision_path.read_text(encoding="utf-8"))
        else:
            text = (proc.stdout or "").strip() or (proc.stderr or "").strip()
            decision = json.loads(text.splitlines()[-1]) if text else {}
        return proc.returncode, decision
