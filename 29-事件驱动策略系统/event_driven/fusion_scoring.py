"""fusion_scoring — §7 融合层独立评分（场景/方向 Brier+log loss、区间 CRPS/coverage、三系统配对 bootstrap）。

复用已验证原语：forecast_calibration.multiclass_brier/LABELS、challenger_quantile.quantile_crps/
coverage_80、model_comparison.cluster_id/paired_cluster_bootstrap。仅补 §7 缺口：
- 场景 (above/in_line/below) 评分（multiclass_brier 只认方向 LABELS，不能直接复用）；
- 可复用的 multiclass_log_loss（forecast_calibration 中为内联实现）；
- 三系统对照：fusion vs analog-only、fusion vs 实时场景-only（差值为正表示融合更优）；
- 事件落地前快照与成熟结果按 forecast_id 对齐。

设计为纯评分引擎：输入为已对齐行（含三系统预测 + 成熟 outcome），不触网、不读 runtime；
全量历史回放评估待云端数据落地后由编排脚本喂入对齐行调用 compare。
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from event_driven.challenger_quantile import coverage_80, quantile_crps
from event_driven.forecast_calibration import LABELS, multiclass_brier
from event_driven.model_comparison import cluster_id, paired_cluster_bootstrap

SCENARIOS = ("above", "in_line", "below")
DIRECTIONS = LABELS
EPS = 1e-12  # 与 forecast_calibration._prob 一致，避免 log(0)
DEFAULT_HORIZON = "20d"

# metric -> (higher_better,) ；lower-better 差值 = 基线 − 融合，higher-better 差值 = 融合 − 基线，
# 两种约定下正值均表示融合更优（与 model_comparison 一致）。
_METRICS: dict[str, tuple[bool, ...]] = {
    "scenario_brier": (False,),
    "scenario_logloss": (False,),
    "direction_brier": (False,),
    "direction_logloss": (False,),
    "crps": (False,),
    "coverage": (True,),
}

__all__ = [
    "SCENARIOS",
    "DIRECTIONS",
    "DEFAULT_HORIZON",
    "multiclass_log_loss",
    "scenario_brier",
    "scenario_log_loss",
    "direction_brier",
    "direction_log_loss",
    "interval_crps",
    "interval_coverage",
    "score_row",
    "align_by_forecast_id",
    "compare",
]


def multiclass_log_loss(
    probabilities: Mapping[str, Any] | None,
    label: str | None,
    classes: Sequence[str],
    *,
    eps: float = EPS,
) -> float | None:
    """严格适当的多分类 log loss = -log(p_label)，两端裁剪 [eps, 1-eps]。

    label 为空或不在 classes 中返回 None（不合成）。与 forecast_calibration.direction_metrics
    内联的 -log(_prob(p[label])) 数值一致。
    """
    if not label or not probabilities or label not in classes:
        return None
    try:
        p = float(probabilities.get(label) or 0.0)
    except (TypeError, ValueError):
        p = 0.0
    p = min(max(p, eps), 1.0 - eps)
    return -math.log(p)


def _class_brier(probabilities: Mapping[str, Any], label: str, classes: Sequence[str]) -> float:
    return sum(
        (min(max(float(probabilities.get(key) or 0.0), 0.0), 1.0) - float(key == label)) ** 2
        for key in classes
    )


def scenario_brier(
    scenario_prob: Mapping[str, Any] | None, actual_scenario: str | None
) -> float | None:
    if not scenario_prob or not actual_scenario or actual_scenario not in SCENARIOS:
        return None
    return float(_class_brier(scenario_prob, actual_scenario, SCENARIOS))


def scenario_log_loss(
    scenario_prob: Mapping[str, Any] | None, actual_scenario: str | None
) -> float | None:
    return multiclass_log_loss(scenario_prob, actual_scenario, SCENARIOS)


def direction_brier(
    direction_prob: Mapping[str, Any] | None, actual_label: str | None
) -> float | None:
    if not direction_prob or not actual_label or actual_label not in LABELS:
        return None
    return float(multiclass_brier(direction_prob, actual_label))


def direction_log_loss(
    direction_prob: Mapping[str, Any] | None, actual_label: str | None
) -> float | None:
    return multiclass_log_loss(direction_prob, actual_label, LABELS)


def interval_crps(
    actual_return: float | None, quantiles: Mapping[str, float] | None
) -> float | None:
    if actual_return is None or not quantiles:
        return None
    val = quantile_crps(float(actual_return), dict(quantiles))
    if val != val:  # NaN（无可用分位）
        return None
    return float(val)


def interval_coverage(
    actual_return: float | None, quantiles: Mapping[str, float] | None
) -> float | None:
    if actual_return is None or not quantiles:
        return None
    return coverage_80(float(actual_return), dict(quantiles))


def _sys_pred(row: Mapping[str, Any], system: str) -> dict[str, Any]:
    pred = row.get(system)
    return pred if isinstance(pred, dict) else {}


def score_row(row: Mapping[str, Any], *, horizon: str = DEFAULT_HORIZON) -> dict[str, Any]:
    """把一条对齐行展开为三系统的扁平指标；缺失输入留 None，不合成。"""
    actual_returns = row.get("actual_returns")
    actual_return = actual_returns.get(horizon) if isinstance(actual_returns, Mapping) else None
    actual_scenario = row.get("actual_scenario")
    actual_label = row.get("actual_label")
    event_type = row.get("event_type")
    bucket = row.get("bucket")
    out: dict[str, Any] = {
        "forecast_id": row.get("forecast_id"),
        "event_id": row.get("event_id") or f"{event_type}:{row.get('release_at')}",
        "event_type": event_type,
        "bucket": bucket,
        "group": (event_type, bucket),
        "release_at": row.get("release_at"),
        "actual_scenario": actual_scenario,
        "actual_label": actual_label,
    }
    for system in ("fusion", "analog", "scenario"):
        pred = _sys_pred(row, system)
        sp = pred.get("scenario_prob") if isinstance(pred.get("scenario_prob"), Mapping) else None
        dp = pred.get("direction_prob") if isinstance(pred.get("direction_prob"), Mapping) else None
        quantiles = pred.get("quantiles")
        horizon_q = quantiles.get(horizon) if isinstance(quantiles, Mapping) else None
        horizon_q = horizon_q if isinstance(horizon_q, Mapping) else None
        out[f"{system}_scenario_brier"] = scenario_brier(sp, actual_scenario)
        out[f"{system}_scenario_logloss"] = scenario_log_loss(sp, actual_scenario)
        out[f"{system}_direction_brier"] = direction_brier(dp, actual_label)
        out[f"{system}_direction_logloss"] = direction_log_loss(dp, actual_label)
        out[f"{system}_crps"] = interval_crps(actual_return, horizon_q)
        out[f"{system}_coverage"] = interval_coverage(actual_return, horizon_q)
    return out


def _row_key(row: Mapping[str, Any]) -> str:
    return str(row.get("forecast_id") or row.get("case_id") or "")


def align_by_forecast_id(
    fusion_rows: Sequence[Mapping[str, Any]],
    analog_rows: Sequence[Mapping[str, Any]],
    scenario_rows: Sequence[Mapping[str, Any]],
    outcomes: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """按 forecast_id（缺省回退 case_id）对齐三系统预测快照与成熟结果。

    任一系统缺失或无成熟 outcome 的 forecast_id 被丢弃；不补全、不合成。
    """

    def index(rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
        return {_row_key(r): r for r in rows if _row_key(r)}

    fusion = index(fusion_rows)
    analog = index(analog_rows)
    scenario = index(scenario_rows)
    aligned: list[dict[str, Any]] = []
    for fid, fu in fusion.items():
        if fid not in analog or fid not in scenario:
            continue
        outcome = outcomes.get(fid) if isinstance(outcomes, Mapping) else None
        if not outcome:
            continue
        an, sc = analog[fid], scenario[fid]
        aligned.append(
            {
                "forecast_id": fid,
                "event_id": fu.get("event_id") or an.get("event_id") or sc.get("event_id"),
                "event_type": fu.get("event_type"),
                "bucket": fu.get("bucket"),
                "release_at": fu.get("release_at"),
                "actual_scenario": outcome.get("actual_scenario"),
                "actual_label": outcome.get("actual_label"),
                "actual_returns": outcome.get("actual_returns"),
                "fusion": dict(fu),
                "analog": dict(an),
                "scenario": dict(sc),
            }
        )
    return aligned


def _diff_block(
    scored_rows: Sequence[Mapping[str, Any]],
    base_key: str,
    sys_key: str,
    *,
    higher_better: bool,
    b: int,
    seed: int,
) -> dict[str, Any]:
    def metric(subset: list[Mapping[str, Any]]) -> float:
        vals: list[float] = []
        for r in subset:
            base = r.get(base_key)
            sys = r.get(sys_key)
            if base is None or sys is None:
                continue
            vals.append((sys - base) if higher_better else (base - sys))
        return float(sum(vals) / len(vals)) if vals else 0.0

    result = paired_cluster_bootstrap(scored_rows, metric, b=b, seed=seed)
    n = sum(1 for r in scored_rows if r.get(base_key) is not None and r.get(sys_key) is not None)
    return {
        "mean": result["mean"],
        "ci_low": result["ci_low"],
        "ci_high": result["ci_high"],
        "b": b,
        "seed": seed,
        "n": n,
        "positive_means_fusion_better": True,
    }


def compare(
    rows: Sequence[Mapping[str, Any]],
    *,
    b: int = 1000,
    seed: int = 42,
    horizon: str = DEFAULT_HORIZON,
    min_clusters: int = 5,
) -> dict[str, Any]:
    """三系统配对 event-cluster bootstrap：fusion vs analog-only、fusion vs scenario-only。

    rows 为已对齐行（见 align_by_forecast_id / score_row 契约）。每个指标块给出
    mean/ci_low/ci_high/n，正值表示融合更优。簇不足 min_clusters 的组标 degraded。
    """
    scored = [score_row(r, horizon=horizon) for r in rows]

    def versus(baseline: str, subset: Sequence[Mapping[str, Any]] = scored) -> dict[str, Any]:
        return {
            metric: _diff_block(
                subset,
                f"{baseline}_{metric}",
                f"fusion_{metric}",
                higher_better=meta[0],
                b=b,
                seed=seed,
            )
            for metric, meta in _METRICS.items()
        }

    n_clusters = len({cluster_id(r) for r in scored})
    per_group: dict[str, Any] = {}
    groups: dict[tuple[Any, Any], list[Mapping[str, Any]]] = {}
    for r in scored:
        groups.setdefault(r.get("group"), []).append(r)  # type: ignore[arg-type]
    for group_key, grows in groups.items():
        gc = len({cluster_id(r) for r in grows})
        label = (
            f"{group_key[0]}/{group_key[1]}"
            if isinstance(group_key, tuple) and len(group_key) == 2
            else str(group_key)
        )
        if gc < min_clusters:
            per_group[label] = {
                "n": len(grows),
                "n_clusters": gc,
                "degraded": [f"insufficient_clusters:{gc}<{min_clusters}"],
            }
            continue
        per_group[label] = {
            "fusion_vs_analog": versus("analog", grows),
            "fusion_vs_scenario": versus("scenario", grows),
        }
    return {
        "meta": {
            "b": b,
            "seed": seed,
            "horizon": horizon,
            "min_clusters": min_clusters,
            "n_rows": len(scored),
            "n_clusters": n_clusters,
        },
        "overall": {
            "fusion_vs_analog": versus("analog"),
            "fusion_vs_scenario": versus("scenario"),
        },
        "per_group": per_group,
    }
