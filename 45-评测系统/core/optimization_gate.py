# -*- coding: utf-8 -*-
"""GR-F6 优化防过拟合门禁：参数调优不得调成过拟合。

裁决为统计三态 ``pass`` / ``reject`` / ``insufficient-evidence``。门禁消费一次
参数优化（如 13 域贝叶斯搜索）产出的 journal，检查：

1. 试验次数必须登记（未登记即数据窥探）；
2. 选参不得在样本外/测试集上进行（否则等于用答案调参）；
3. 过拟合概率 PBO 不得越过红线；
4. walk-forward 折数满足下限；
5. 必须存在样本外确认；
6. 样本内最优参数必须在样本外不塌陷（IS>0 且 OOS<=0 即典型过拟合）。

折数下限与 PBO 红线复用 45 金融回测 SSoT（``evaluators/finance/backtest.py``），
本模块不重复定义阈值。非 pass 一律不得晋级参数。
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Callable

from evaluators.finance.backtest import MIN_WF_FOLDS, PBO_MAX
from storage.repo import zulu

VERSION = "gr-f6-optimization-gate.v1"
SPLITS = ("is", "oos")


class OptimizationGateError(ValueError):
    """journal 结构非法（属执行错误，不等同于三态语义拒绝）。"""


def judge(
    journal: dict[str, Any],
    *,
    clock: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """对一次参数优化 journal 做防过拟合三态裁决。"""
    record = _validate(journal)
    checks: dict[str, str] = {}
    reasons: list[str] = []

    # 1. 试验次数必须登记（未登记 = 数据窥探）
    if record["n_trials"] <= 0:
        checks["n_trials_registered"] = "reject"
        reasons.append("f6_n_trials_missing")
    else:
        checks["n_trials_registered"] = "pass"

    # 2. 选参不得在样本外/测试集上进行（否则等于用答案调参）
    if record["selection_split"] == "oos":
        checks["selection_on_is"] = "reject"
        reasons.append("f6_selected_on_oos")
    else:
        checks["selection_on_is"] = "pass"

    # 3. 过拟合概率 PBO 红线
    pbo = record.get("pbo")
    if pbo is None:
        checks["pbo"] = "insufficient-evidence"
        reasons.append("f6_pbo_missing")
    elif pbo > PBO_MAX:
        checks["pbo"] = "reject"
        reasons.append(f"f6_pbo_exceeded:{pbo:g}")
    else:
        checks["pbo"] = "pass"

    # 4. walk-forward 折数下限
    folds = record["walk_forward_folds"]
    if folds < MIN_WF_FOLDS:
        checks["walk_forward_folds"] = "insufficient-evidence"
        reasons.append(f"f6_folds_low:{folds}")
    else:
        checks["walk_forward_folds"] = "pass"

    # 5. 必须存在样本外确认
    oos_by_params = record["oos_by_params"]
    if not oos_by_params:
        checks["oos_confirmation"] = "insufficient-evidence"
        reasons.append("f6_no_oos_confirmation")
    else:
        checks["oos_confirmation"] = "pass"

    # 6. 样本内最优必须能在样本外存活（IS>0 且 OOS<=0 即典型过拟合）
    winner = record["is_winner_params_id"]
    winner_is = record["is_by_params"].get(winner) if winner is not None else None
    winner_oos_values = oos_by_params.get(winner) if winner is not None else None
    if winner is None:
        checks["winner_oos"] = "insufficient-evidence"
        reasons.append("f6_no_is_winner")
    elif not winner_oos_values:
        checks["winner_oos"] = "insufficient-evidence"
        reasons.append("f6_winner_oos_missing")
    else:
        winner_oos = _mean(winner_oos_values)
        if winner_is is not None and winner_is > 0 and winner_oos <= 0:
            checks["winner_oos"] = "reject"
            reasons.append("f6_winner_oos_collapsed")
        else:
            checks["winner_oos"] = "pass"

    values = set(checks.values())
    if "reject" in values:
        verdict = "reject"
    elif "insufficient-evidence" in values:
        verdict = "insufficient-evidence"
    else:
        verdict = "pass"

    return {
        "version": VERSION,
        "strategy_id": record["strategy_id"],
        "run_id": record["run_id"],
        "baseline_run_id": record["baseline_run_id"],
        "selected_trial_id": record["selected_trial_id"],
        "evaluated_at": zulu((clock or (lambda: datetime.now(timezone.utc)))()),
        "verdict": verdict,
        "allowed": verdict == "pass",
        "reasons": reasons,
        "checks": checks,
        "input": journal,
    }


def _validate(journal: Any) -> dict[str, Any]:
    if not isinstance(journal, dict):
        raise OptimizationGateError("journal 必须是对象")
    strategy_id = _required_text(journal, "strategy_id")
    run_id = _required_text(journal, "run_id")
    selected_trial_id = _required_text(journal, "selected_trial_id")
    baseline_run_id = journal.get("baseline_run_id") or ""
    if not isinstance(baseline_run_id, str):
        raise OptimizationGateError("baseline_run_id 必须是字符串")

    n_trials = journal.get("n_trials")
    if isinstance(n_trials, bool) or not isinstance(n_trials, int):
        raise OptimizationGateError("n_trials 必须是整数")

    folds = journal.get("walk_forward_folds")
    if isinstance(folds, bool) or not isinstance(folds, int):
        raise OptimizationGateError("walk_forward_folds 必须是整数")

    selection_split = journal.get("selection_split")
    if selection_split not in SPLITS:
        raise OptimizationGateError("selection_split 必须为 is / oos")

    pbo = journal.get("pbo")
    if pbo is not None:
        if isinstance(pbo, bool) or not isinstance(pbo, (int, float)):
            raise OptimizationGateError("pbo 必须是数值或 null")
        pbo = float(pbo)
        if not math.isfinite(pbo) or not 0.0 <= pbo <= 1.0:
            raise OptimizationGateError("pbo 必须落在 [0, 1]")

    trials = journal.get("trials")
    if not isinstance(trials, list) or not trials:
        raise OptimizationGateError("trials 必须是非空列表")

    is_by_params: dict[str, float] = {}
    oos_by_params: dict[str, list[float]] = {}
    trial_ids: set[str] = set()
    for trial in trials:
        parsed = _validate_trial(trial)
        if parsed["trial_id"] in trial_ids:
            raise OptimizationGateError(f"trial_id 重复：{parsed['trial_id']}")
        trial_ids.add(parsed["trial_id"])
        params_id = parsed["params_id"]
        if parsed["split"] == "is":
            # 同一参数集多次样本内评估取最高分（最优配置得分）
            is_by_params[params_id] = max(is_by_params.get(params_id, -math.inf), parsed["metric"])
        else:
            oos_by_params.setdefault(params_id, []).append(parsed["metric"])

    if selected_trial_id not in trial_ids:
        raise OptimizationGateError(f"selected_trial_id 不在 trials 中：{selected_trial_id}")

    is_winner = max(is_by_params, key=lambda key: is_by_params[key]) if is_by_params else None

    return {
        "strategy_id": strategy_id,
        "run_id": run_id,
        "baseline_run_id": baseline_run_id,
        "selected_trial_id": selected_trial_id,
        "n_trials": n_trials,
        "walk_forward_folds": folds,
        "selection_split": selection_split,
        "pbo": pbo,
        "is_by_params": is_by_params,
        "oos_by_params": oos_by_params,
        "is_winner_params_id": is_winner,
    }


def _validate_trial(trial: Any) -> dict[str, Any]:
    if not isinstance(trial, dict):
        raise OptimizationGateError("trial 必须是对象")
    trial_id = _required_text(trial, "trial_id")
    params_id = _required_text(trial, "params_id")
    split = trial.get("split")
    if split not in SPLITS:
        raise OptimizationGateError(f"trial.split 必须为 is / oos：{trial_id}")
    metric = trial.get("metric")
    if isinstance(metric, bool) or not isinstance(metric, (int, float)):
        raise OptimizationGateError(f"trial.metric 必须是数值：{trial_id}")
    metric = float(metric)
    if not math.isfinite(metric):
        raise OptimizationGateError(f"trial.metric 必须是有限数值：{trial_id}")
    return {"trial_id": trial_id, "params_id": params_id, "split": split, "metric": metric}


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _required_text(raw: dict[str, Any], field: str) -> str:
    value = raw.get(field)
    if not isinstance(value, str) or not value.strip():
        raise OptimizationGateError(f"{field} 必须是非空字符串")
    return value.strip()
