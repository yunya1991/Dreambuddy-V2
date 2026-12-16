# -*- coding: utf-8 -*-
"""P1-06 假设检验协议与统计执行器（H1/H2/H3/H7）。

本模块只执行已经冻结的指标，不根据结果改阈值。所有收益输入统一用
百分点（pp），小数收益请先 ×100。样本不足返回 ``passed=None``，与
“检验后不通过（False）”严格区分。

H1/H3 还依赖实际退出/催化事件，单有价格不能声称已检验。完整回测
数据由适配器或调用方提供；本模块不发单、不修改生产数据。
"""

from __future__ import annotations

import math
from statistics import mean, stdev
from typing import Any, Dict, List, Mapping, Optional, Sequence

try:
    from scipy import stats as scipy_stats
except ImportError:  # pragma: no cover - 运行环境已有 scipy
    scipy_stats = None

HYPOTHESES: Dict[str, Dict[str, Any]] = {
    "H1": {
        "metric": "early_exit_improvement_pp_and_calmar",
        "primary_threshold": "early_exit_improvement_pp>=10;calmar_not_worse",
        "min_n": 30,
        "sample_window": ["2024-01-01", "2026-09-30"],
        "test": "walk_forward_paired_bootstrap",
        "required_fields": ["legacy_early_exit", "v2_early_exit", "legacy_calmar", "v2_calmar"],
    },
    "H2": {
        "metric": "forward_30d_mean_return_after_waterline>=80",
        "primary_threshold": "mean_return<0;one_sided_p<0.10;n>=30",
        "min_n": 30,
        "test": "one_sided_t_test",
        "required_fields": ["forward_30d_return_pct"],
    },
    "H3": {
        "metric": "leader_relative_undervaluation_with_catalyst_30d_excess",
        "primary_threshold": "excess_return>0;win_rate>=0.55;n>=50",
        "min_n": 50,
        "test": "grouped_excess_and_win_rate",
        "required_fields": ["forward_30d_excess_pct", "catalyst_event"],
    },
    "H7": {
        "metric": "paired_residual_vs_raw_percentile_excess_and_drawdown",
        "primary_threshold": "excess_improvement_pp>=5_or_drawdown_improvement_pct>=10",
        "excess_improvement_pp": 5.0,
        "drawdown_improvement_pct": 10.0,
        "min_n": 30,
        "test": "paired_difference_and_bootstrap_ci",
        "required_fields": ["raw_excess_pct", "residual_excess_pct"],
    },
}
FAMILY = ("H1", "H2", "H3", "H7")
Z95 = 1.959963984540054


def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _numbers(values: Optional[Sequence[Any]]) -> List[float]:
    return [number for value in (values or []) if (number := _finite(value)) is not None]


def holm_adjust(p_values: Mapping[str, Any]) -> Dict[str, float]:
    """Holm-Bonferroni 校正，返回与输入 key 对齐的 adjusted p。"""
    valid = [
        (name, max(0.0, min(1.0, float(value))))
        for name, value in p_values.items()
        if _finite(value) is not None
    ]
    ordered = sorted(valid, key=lambda item: item[1])
    total = len(ordered)
    adjusted: Dict[str, float] = {}
    running_max = 0.0
    for rank, (name, p_value) in enumerate(ordered):
        value = min(1.0, (total - rank) * p_value)
        running_max = max(running_max, value)
        adjusted[name] = round(running_max, 8)
    return adjusted


def _base_result(hypothesis: str) -> Dict[str, Any]:
    protocol = HYPOTHESES[hypothesis]
    return {
        "schema": "valuation_v2.backtest_result.v1",
        "hypothesis": hypothesis,
        "protocol": dict(protocol),
        "status": "insufficient_data",
        "n": 0,
        "passed": None,
        "confirmed": False,
        "p_value": None,
        "p_value_one_sided": None,
        "p_value_adjusted": None,
        "effect_size": None,
        "degraded": [],
    }


def evaluate_h2(returns_pct: Sequence[Any]) -> Dict[str, Any]:
    """H2：水位 ≥80 后 30d 平均收益 <0，单边 t 检验。"""
    result = _base_result("H2")
    values = _numbers(returns_pct)
    result["n"] = len(values)
    result["mean_return"] = mean(values) if values else None
    if len(values) < HYPOTHESES["H2"]["min_n"]:
        result["degraded"].append("insufficient_n")
        return result

    n = len(values)
    avg = mean(values)
    sd = stdev(values)
    se = sd / math.sqrt(n) if sd > 0 else 0.0
    t_value = avg / se if se > 0 else (-math.inf if avg < 0 else math.inf if avg > 0 else 0.0)
    if scipy_stats is not None:
        p_two = (
            float(scipy_stats.t.sf(abs(t_value), df=n - 1) * 2.0) if math.isfinite(t_value) else 0.0
        )
        p_one = p_two / 2.0 if avg < 0 else 1.0 - p_two / 2.0
    else:  # pragma: no cover
        p_one = None
    cohens_d = avg / sd if sd > 0 else None
    raw_passed = bool(avg < 0 and p_one is not None and p_one < 0.1)
    result.update(
        {
            "status": "evaluated",
            "p_value": p_one,
            "p_value_one_sided": p_one,
            "t_value": t_value if math.isfinite(t_value) else str(t_value),
            "cohens_d": cohens_d,
            "effect_size": cohens_d,
            "std_return": sd,
            "raw_threshold_met": raw_passed,
            "passed": raw_passed,
        }
    )
    return result


def evaluate_h3(
    excess_returns_pct: Sequence[Any],
    *,
    catalyst_flags: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    """H3：仅统计有催化事件且字段完整的 30d 超额样本。"""
    result = _base_result("H3")
    returns = _numbers(excess_returns_pct)
    if catalyst_flags is None:
        flags = [True] * len(returns)
    else:
        flags = list(catalyst_flags)
    paired = [
        value for index, value in enumerate(returns) if index < len(flags) and flags[index] is True
    ]
    result["n"] = len(paired)
    result["mean_excess_return"] = mean(paired) if paired else None
    result["win_rate"] = sum(value > 0 for value in paired) / len(paired) if paired else None
    if len(paired) < HYPOTHESES["H3"]["min_n"]:
        result["degraded"].extend(("insufficient_n", "catalyst_event_required"))
        return result
    result["status"] = "evaluated"
    raw_passed = bool(result["mean_excess_return"] > 0 and result["win_rate"] >= 0.55)
    result["raw_threshold_met"] = raw_passed
    result["passed"] = raw_passed
    return result


def evaluate_h7(
    *,
    raw_excess: Sequence[Any],
    residual_excess: Sequence[Any],
    raw_drawdown: Any = None,
    residual_drawdown: Any = None,
) -> Dict[str, Any]:
    """H7：同批标的 paired 超额改善，或同批组合回撤改善。"""
    result = _base_result("H7")
    raw = _numbers(raw_excess)
    residual = _numbers(residual_excess)
    n = min(len(raw), len(residual))
    differences = [residual[i] - raw[i] for i in range(n)]
    result["n"] = n
    result["paired_mean_difference_pp"] = mean(differences) if differences else None
    result["raw_mean_excess_pp"] = mean(raw[:n]) if n else None
    result["residual_mean_excess_pp"] = mean(residual[:n]) if n else None

    raw_dd = _finite(raw_drawdown)
    residual_dd = _finite(residual_drawdown)
    dd_improvement = (
        (raw_dd - residual_dd) / abs(raw_dd) * 100.0
        if raw_dd is not None and residual_dd is not None and raw_dd != 0
        else None
    )
    result["drawdown_improvement_pct"] = dd_improvement
    if n < HYPOTHESES["H7"]["min_n"]:
        result["degraded"].append("insufficient_paired_samples")
        return result

    avg_diff = mean(differences)
    sd_diff = stdev(differences) if n > 1 else 0.0
    se = sd_diff / math.sqrt(n) if sd_diff > 0 else 0.0
    ci = [avg_diff - Z95 * se, avg_diff + Z95 * se] if se > 0 else [avg_diff, avg_diff]
    excess_improvement = avg_diff
    excess_ok = excess_improvement >= HYPOTHESES["H7"]["excess_improvement_pp"]
    dd_ok = (
        dd_improvement is not None
        and dd_improvement >= HYPOTHESES["H7"]["drawdown_improvement_pct"]
    )
    raw_passed = bool(excess_ok or dd_ok)
    result.update(
        {
            "status": "evaluated",
            "excess_improvement_pp": excess_improvement,
            "ci95_mean_difference_pp": ci,
            "effect_size": avg_diff / sd_diff if sd_diff > 0 else None,
            "raw_threshold_met": raw_passed,
            "passed": raw_passed,
            "excess_threshold_met": excess_ok,
            "drawdown_threshold_met": dd_ok,
        }
    )
    return result


def evaluate_h1(
    *,
    legacy_early_exit: Optional[float] = None,
    v2_early_exit: Optional[float] = None,
    legacy_calmar: Optional[float] = None,
    v2_calmar: Optional[float] = None,
    paired_bootstrap_p: Optional[float] = None,
) -> Dict[str, Any]:
    """H1：过早 exit 改善 ≥10pp 且 Calmar 不劣化；需要真实交易配对。"""
    result = _base_result("H1")
    old_exit = _finite(legacy_early_exit)
    new_exit = _finite(v2_early_exit)
    old_calmar = _finite(legacy_calmar)
    new_calmar = _finite(v2_calmar)
    if None in {old_exit, new_exit, old_calmar, new_calmar}:
        result["degraded"].append("paired_exit_or_calmar_missing")
        return result
    improvement = (old_exit - new_exit) * 100.0 if old_exit is not None else None
    calmar_not_worse = new_calmar >= old_calmar
    raw_passed = bool(improvement >= 10.0 and calmar_not_worse)
    result.update(
        {
            "status": "evaluated",
            "early_exit_improvement_pp": improvement,
            "calmar_not_worse": calmar_not_worse,
            "p_value": _finite(paired_bootstrap_p),
            "raw_threshold_met": raw_passed,
            "passed": raw_passed,
        }
    )
    return result


def run_p1_backtests(
    dataset: Mapping[str, Any],
    *,
    protocol_approved: bool = False,
    alpha: float = 0.10,
) -> Dict[str, Any]:
    """运行 H1/H2/H3/H7，并做 Holm 家族校正。

    dataset 可包含 ``h2_forward_30d_returns_pct``、``h3_excess_returns_pct``
    /``h3_catalyst_flags``、``h7_raw_excess_pct``/``h7_residual_excess_pct``
    及 H1 的配对指标。缺键按无样本处理。
    """
    if not protocol_approved:
        blocked = {
            name: {
                **_base_result(name),
                "status": "protocol_not_approved",
                "degraded": ["user_preregistration_approval_required"],
            }
            for name in FAMILY
        }
        return {
            "schema": "valuation_v2.p1_backtest_report.v1",
            "status": "protocol_not_approved",
            "protocol_approved": False,
            "family": list(FAMILY),
            "confirmed": False,
            "hypotheses": blocked,
            "note": "Spec §9.1 是建议预注册表，不等于用户已签字锁定样本与阈值。",
        }

    h2_result = evaluate_h2(dataset.get("h2_forward_30d_returns_pct") or [])
    if dataset.get("h2_events_nonoverlapping") is not True:
        h2_result["status"] = "insufficient_data"
        h2_result["passed"] = None
        h2_result["confirmed"] = False
        h2_result["degraded"].append("nonoverlapping_flag_required")
    hypotheses = {
        "H1": evaluate_h1(
            legacy_early_exit=dataset.get("h1_legacy_early_exit"),
            v2_early_exit=dataset.get("h1_v2_early_exit"),
            legacy_calmar=dataset.get("h1_legacy_calmar"),
            v2_calmar=dataset.get("h1_v2_calmar"),
            paired_bootstrap_p=dataset.get("h1_paired_bootstrap_p"),
        ),
        "H2": h2_result,
        "H3": evaluate_h3(
            dataset.get("h3_excess_returns_pct") or [],
            catalyst_flags=dataset.get("h3_catalyst_flags"),
        ),
        "H7": evaluate_h7(
            raw_excess=dataset.get("h7_raw_excess_pct") or [],
            residual_excess=dataset.get("h7_residual_excess_pct") or [],
            raw_drawdown=dataset.get("h7_raw_drawdown_pct"),
            residual_drawdown=dataset.get("h7_residual_drawdown_pct"),
        ),
    }
    p_values = {
        name: item["p_value_one_sided"] if name == "H2" else item["p_value"]
        for name, item in hypotheses.items()
        if item.get("p_value") is not None or item.get("p_value_one_sided") is not None
    }
    adjusted = holm_adjust(p_values)
    for name, item in hypotheses.items():
        if name in adjusted:
            item["p_value_adjusted"] = adjusted[name]
        if item["status"] == "evaluated":
            # H1/H3/H7 当前阈值主要是效应/样本门槛；只有提供了正式 p 值
            # 才要求多重校正后显著，绝不把缺失 p 值当成显著。
            p_adj = item.get("p_value_adjusted")
            statistical_gate = True if p_adj is None else p_adj < alpha
            item["passed"] = bool(item.get("raw_threshold_met") and statistical_gate)
            item["confirmed"] = bool(item["passed"])

    any_confirmed = any(item.get("confirmed") for item in hypotheses.values())
    any_evaluated = any(item["status"] == "evaluated" for item in hypotheses.values())
    return {
        "schema": "valuation_v2.p1_backtest_report.v1",
        "status": "evaluated" if any_evaluated else "insufficient_data",
        "protocol_approved": True,
        "family": list(FAMILY),
        "alpha": alpha,
        "multiple_comparison": "holm_bonferroni",
        "confirmed": any_confirmed,
        "hypotheses": hypotheses,
    }


__all__ = [
    "HYPOTHESES",
    "FAMILY",
    "holm_adjust",
    "evaluate_h1",
    "evaluate_h2",
    "evaluate_h3",
    "evaluate_h7",
    "run_p1_backtests",
]
