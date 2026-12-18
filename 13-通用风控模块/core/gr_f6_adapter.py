# -*- coding: utf-8 -*-
"""13 域 → 45 GR-F6 优化防过拟合门禁适配器。

跨域走 CLI 契约（不在 13 域 import 45 内部模块）：把 13 优化/走查证据映射为标准
GR-F6 journal，再调用 ``45-评测系统`` 的 ``evalctl optimize-gate`` 独立裁决。
任何执行错误均 fail-closed 为 ``verdict=error / allowed=False``，绝不因门禁不可用而放行。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

SCHEMA = "13.gr_f6.journal.v1"
DEFAULT_EVAL_ROOT = Path(__file__).resolve().parents[2] / "45-评测系统"


def _params_id(params: Any) -> str:
    payload = json.dumps(params, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]


def _trials(items: Iterable[Mapping[str, Any]], *, split: str) -> list[dict]:
    out: list[dict] = []
    for index, item in enumerate(items):
        metric = item.get("metric")
        if isinstance(metric, bool) or not isinstance(metric, (int, float)):
            continue
        out.append(
            {
                "trial_id": f"{split}-{index}",
                "params_id": _params_id(item.get("params") or {}),
                "split": split,
                "metric": float(metric),
            }
        )
    return out


def build_journal(
    *,
    strategy_id: str,
    run_id: str,
    n_trials: int,
    is_trials: Iterable[Mapping[str, Any]] = (),
    oos_trials: Iterable[Mapping[str, Any]] = (),
    pbo: Optional[float] = None,
    selection_split: str = "is",
    walk_forward_folds: Optional[int] = None,
    baseline_run_id: str = "",
) -> dict:
    """把 13 域证据映射为 GR-F6 journal（params 用摘要 id，metric 为该 trial 得分）。

    ``is_trials`` / ``oos_trials`` 每项形如 ``{"params": {...}, "metric": float}``。
    """
    is_rows = _trials(is_trials, split="is")
    oos_rows = _trials(oos_trials, split="oos")
    rows = is_rows + oos_rows
    if not rows:
        raise ValueError("无可用 trial（metric 缺失或为空），无法构造 GR-F6 journal")

    if is_rows:
        best = max(is_rows, key=lambda row: row["metric"])
        selected_trial_id = best["trial_id"]
    else:
        selected_trial_id = rows[0]["trial_id"]

    folds = walk_forward_folds if walk_forward_folds is not None else len(oos_rows)
    return {
        "schema": SCHEMA,
        "strategy_id": strategy_id,
        "run_id": run_id,
        "baseline_run_id": baseline_run_id,
        "n_trials": int(n_trials),
        "walk_forward_folds": int(folds),
        "selection_split": selection_split,
        "selected_trial_id": selected_trial_id,
        "pbo": pbo,
        "trials": rows,
    }


def journal_from_optimization(
    result: Mapping[str, Any],
    *,
    strategy_id: str,
    run_id: str,
    pbo: Optional[float] = None,
) -> dict:
    """从 ``optimize_exit_params.run_optimization`` 结果构造 journal。

    该优化器只在全样本上按 calmar 选参，无 OOS/PBO，故为 in-sample 证据
    （GR-F6 必然判 insufficient-evidence：缺样本外确认与 PBO）。
    """
    history = result.get("history") or []
    is_trials = [
        {"params": row.get("params") or {}, "metric": row.get("calmar", 0.0)} for row in history
    ]
    return build_journal(
        strategy_id=strategy_id,
        run_id=run_id,
        n_trials=int(result.get("n_trials") or len(is_trials)),
        is_trials=is_trials,
        pbo=pbo,
        selection_split="is",
    )


def journal_from_walk_forward(
    report: Mapping[str, Any],
    *,
    strategy_id: str,
    run_id: str,
    n_trials: int,
    pbo: Optional[float] = None,
) -> dict:
    """从 ``run_walk_forward`` 报告构造 journal（每折 OOS 得分作为样本外确认）。"""
    history = report.get("history") or []
    oos_trials = []
    for row in history:
        candidate = row.get("candidate") or {}
        metric = candidate.get("calmar", candidate.get("net_return", 0.0))
        oos_trials.append({"params": row.get("params") or {}, "metric": metric})
    return build_journal(
        strategy_id=strategy_id,
        run_id=run_id,
        n_trials=n_trials,
        oos_trials=oos_trials,
        pbo=pbo,
        selection_split="is",
        walk_forward_folds=int(report.get("folds") or len(oos_trials)),
    )


def _error(reason: str, detail: str = "") -> dict:
    return {
        "schema": SCHEMA,
        "allowed": False,
        "verdict": "error",
        "reason": reason,
        "exit_code": 4,
        "detail": detail[:500],
    }


def evaluate_gr_f6(
    journal: Mapping[str, Any],
    *,
    eval_root: Optional[str | os.PathLike[str]] = None,
    timeout_s: int = 120,
) -> dict:
    """调用 45 ``evalctl optimize-gate`` 裁决 journal；执行异常 fail-closed。"""
    root = Path(eval_root).expanduser() if eval_root else DEFAULT_EVAL_ROOT
    if not (root / "api" / "cli.py").is_file():
        return _error("eval_root_missing", f"45 评测系统目录不可用：{root}")

    with tempfile.TemporaryDirectory(prefix="grf6_") as tmp:
        tmp_dir = Path(tmp)
        journal_path = tmp_dir / "journal.json"
        decision_path = tmp_dir / "decision.json"
        journal_path.write_text(
            json.dumps(dict(journal), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["EVAL_STORE_PATH"] = str(tmp_dir / "eval_store.json")
        env.pop("EVAL_PG_DSN", None)
        command = [
            sys.executable,
            "-m",
            "api.cli",
            "optimize-gate",
            "--journal",
            str(journal_path),
            "--out",
            str(decision_path),
        ]
        try:
            proc = subprocess.run(
                command,
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
                timeout=max(1, int(timeout_s)),
                check=False,
            )
            decision = json.loads(decision_path.read_text(encoding="utf-8"))
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            return _error("gr_f6_gate_error", str(exc))

    expected = {"pass": 0, "reject": 2, "insufficient-evidence": 3}
    verdict = str(decision.get("verdict") or "")
    if (
        expected.get(verdict) != proc.returncode
        or type(decision.get("allowed")) is not bool
        or decision["allowed"] != (verdict == "pass")
    ):
        return _error(
            "gr_f6_gate_inconsistent",
            (proc.stderr or proc.stdout)[-500:],
        )
    decision["exit_code"] = int(proc.returncode)
    return decision
