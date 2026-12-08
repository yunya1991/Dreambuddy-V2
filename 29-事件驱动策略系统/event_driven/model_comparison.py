"""model_comparison — 配对 event-cluster bootstrap 比较 challenger / analog / matrix。

* 重采样单位为 event_id 簇（同一事件跨 bucket/horizon 不视为独立），不退化为 iid；
* 指标：方向 Brier、区间 CRPS（=2*mean pinball，20d horizon）、80% coverage（p10–p90）；
* 差值符号：Brier/CRPS 报告 (基线 - 挑战者)，coverage 报告 (挑战者 - 基线) → 正值均表示挑战者更优；
* 输出 overall + per_group 的均值与 95% CI，可写 runtime/model_comparison.json。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from event_driven.challenger_quantile import coverage_80, quantile_crps
from event_driven.forecast_calibration import LABELS, multiclass_brier, summarize_prediction_group

__all__ = [
    "cluster_id",
    "bootstrap_cluster_indices",
    "paired_cluster_bootstrap",
    "compare",
    "promotion_recommendation",
    "group_heterogeneity",
    "challenger_group_summaries",
    "render_report",
]


def cluster_id(row: Mapping[str, Any]) -> str:
    eid = row.get("event_id")
    if eid:
        return str(eid)
    return f"{row.get('event_type')}:{row.get('release_at')}"


def _group_clusters(rows: Sequence[Mapping[str, Any]]) -> tuple[list[str], list[list[int]]]:
    """返回 (簇 id 列表, 每簇的行索引列表)，保持首次出现顺序。"""
    order: list[str] = []
    index: dict[str, int] = {}
    members: dict[str, list[int]] = {}
    for i, row in enumerate(rows):
        cid = cluster_id(row)
        if cid not in index:
            index[cid] = len(order)
            order.append(cid)
            members[cid] = []
        members[cid].append(i)
    return order, [members[cid] for cid in order]


def bootstrap_cluster_indices(
    rows: Sequence[Mapping[str, Any]], *, b: int = 1000, seed: int = 42
) -> list[list[int]]:
    """返回 b 个重采样副本，每个副本是被选中的**行索引**列表（含重复）。"""
    _order, clusters = _group_clusters(rows)
    rng = np.random.default_rng(seed)
    n_clusters = len(clusters)
    replicates: list[list[int]] = []
    if n_clusters == 0:
        return [[] for _ in range(b)]
    for _ in range(b):
        chosen = rng.choice(n_clusters, size=n_clusters, replace=True)
        row_idx: list[int] = []
        for c in chosen:
            row_idx.extend(clusters[c])
        replicates.append(row_idx)
    return replicates


def paired_cluster_bootstrap(
    rows: Sequence[Mapping[str, Any]],
    metric: Callable[[list[Mapping[str, Any]]], float],
    *,
    b: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    replicates = bootstrap_cluster_indices(rows, b=b, seed=seed)
    values: list[float] = []
    for row_idx in replicates:
        subset = [rows[i] for i in row_idx]
        values.append(float(metric(subset)))
    arr = np.asarray(values, dtype=float)
    ci_low = float(np.percentile(arr, 2.5)) if len(arr) else float("nan")
    ci_high = float(np.percentile(arr, 97.5)) if len(arr) else float("nan")
    return {
        "mean": float(np.mean(arr)) if len(arr) else float("nan"),
        "ci_low": ci_low,
        "ci_high": ci_high,
        "b": b,
        "seed": seed,
        "replicates": values,
    }


def _brier(label: str | None, prob: Mapping[str, float] | None) -> float | None:
    if not label or not prob:
        return None
    # multiclass_brier 契约为 (probabilities, label)：概率在前、标签在后。
    try:
        return float(
            multiclass_brier({lab: float(prob.get(lab, 0.0)) for lab in LABELS}, str(label))
        )
    except Exception:  # noqa: BLE001
        return None


def _crps(actual: float | None, quantiles: Mapping[str, float] | None) -> float | None:
    if actual is None or not quantiles:
        return None
    try:
        return float(quantile_crps(float(actual), dict(quantiles)))
    except Exception:  # noqa: BLE001
        return None


def _cov(actual: float | None, quantiles: Mapping[str, float] | None) -> float | None:
    if actual is None or not quantiles:
        return None
    return coverage_80(float(actual), dict(quantiles))


def _load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _join(challenger_rows: Sequence[dict], analog_rows: Sequence[dict]) -> list[dict[str, Any]]:
    analog_by_case = {r.get("case_id"): r for r in analog_rows if r.get("case_id")}
    joined: list[dict[str, Any]] = []
    for ch in challenger_rows:
        case_id = ch.get("case_id")
        an = analog_by_case.get(case_id)
        if not an:
            continue
        if ch.get("degraded"):
            continue
        chal_prob = ch.get("direction_prob")
        ana_prob = an.get("direction_prob")
        if not chal_prob or not ana_prob:
            continue
        label = ch.get("actual_label") or an.get("actual_label")
        actual_20d = (ch.get("actuals") or {}).get("20d")
        if actual_20d is None:
            an_actuals = an.get("actuals") or {}
            actual_20d = an_actuals.get("20d") or an_actuals.get("car_20d")
        chal_q = (ch.get("quantiles") or {}).get("20d")
        # 真实 analog record 把分位放在 forecasts 键（非 interval_forecast），两者都兼容。
        ana_q = (an.get("forecasts") or {}).get("20d")
        if ana_q is None:
            ana_q = ((an.get("interval_forecast") or {}).get("quantiles") or {}).get("20d")
        joined.append(
            {
                "event_id": cluster_id(ch),
                "group": (ch.get("event_type"), ch.get("bucket")),
                "case_id": case_id,
                "label": label,
                "actual_20d": actual_20d,
                "chal_brier": _brier(label, chal_prob),
                "ana_brier": _brier(label, ana_prob),
                "mat_brier": _brier(label, ch.get("matrix_direction_prob")),
                "chal_crps": _crps(actual_20d, chal_q),
                "ana_crps": _crps(actual_20d, ana_q),
                "chal_cov": _cov(actual_20d, chal_q),
                "ana_cov": _cov(actual_20d, ana_q),
            }
        )
    return joined


def _metric_block(
    rows: list[dict], base_key: str, chal_key: str, *, higher_better: bool, b: int, seed: int
) -> dict[str, Any]:
    def metric(subset):
        vals = []
        for r in subset:
            base = r.get(base_key)
            chal = r.get(chal_key)
            if base is None or chal is None:
                continue
            vals.append((chal - base) if higher_better else (base - chal))
        return float(np.mean(vals)) if vals else 0.0

    result = paired_cluster_bootstrap(rows, metric, b=b, seed=seed)
    n = sum(1 for r in rows if r.get(base_key) is not None and r.get(chal_key) is not None)
    return {
        "mean": result["mean"],
        "ci_low": result["ci_low"],
        "ci_high": result["ci_high"],
        "b": b,
        "seed": seed,
        "n": n,
    }


def _summarize(rows: list[dict], b: int, seed: int) -> dict[str, Any]:
    return {
        "n": len(rows),
        "n_clusters": len({cluster_id(r) for r in rows}),
        "brier_vs_analog": _metric_block(
            rows, "ana_brier", "chal_brier", higher_better=False, b=b, seed=seed
        ),
        "brier_vs_matrix": _metric_block(
            rows, "mat_brier", "chal_brier", higher_better=False, b=b, seed=seed
        ),
        "crps_vs_analog": _metric_block(
            rows, "ana_crps", "chal_crps", higher_better=False, b=b, seed=seed
        ),
        "coverage_vs_analog": _metric_block(
            rows, "ana_cov", "chal_cov", higher_better=True, b=b, seed=seed
        ),
    }


def compare(
    challenger_path: str | Path,
    analog_path: str | Path,
    *,
    b: int = 1000,
    seed: int = 42,
    min_clusters: int = 10,
    write_path: str | Path | None = None,
) -> dict[str, Any]:
    joined = _join(_load_jsonl(challenger_path), _load_jsonl(analog_path))
    overall = _summarize(joined, b=b, seed=seed) if joined else {}
    per_group: dict[str, Any] = {}
    groups: dict[tuple, list[dict]] = {}
    for row in joined:
        groups.setdefault(row["group"], []).append(row)
    for group_key, grows in groups.items():
        n_clusters = len({cluster_id(r) for r in grows})
        if n_clusters < min_clusters:
            per_group[f"{group_key[0]}/{group_key[1]}"] = {
                "n": len(grows),
                "n_clusters": n_clusters,
                "degraded": [f"insufficient_clusters:{n_clusters}<{min_clusters}"],
            }
            continue
        per_group[f"{group_key[0]}/{group_key[1]}"] = _summarize(grows, b=b, seed=seed)
    result = {
        "meta": {"b": b, "seed": seed, "min_clusters": min_clusters, "n_joined": len(joined)},
        "overall": overall,
        "per_group": per_group,
    }
    if write_path:
        path = Path(write_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def promotion_recommendation(
    eligible_admissions: Sequence[Mapping[str, Any]],
    brier_ci_low: float | None,
    crps_ci_low: float | None,
) -> dict[str, Any]:
    """晋升决策：仅当 (a) 所有 eligible 组过 admission_gate 且 (b) 总体配对 Brier 与 CRPS 改善 CI 下界均 > 0。"""
    passed_gate = bool(eligible_admissions) and all(
        bool(a.get("admitted")) for a in eligible_admissions
    )
    brier_positive = brier_ci_low is not None and brier_ci_low > 0
    crps_positive = crps_ci_low is not None and crps_ci_low > 0
    passed_paired = brier_positive and crps_positive
    reasons: list[str] = []
    if not eligible_admissions:
        reasons.append("no_eligible_groups")
    elif not passed_gate:
        bad = sum(1 for a in eligible_admissions if not bool(a.get("admitted")))
        reasons.append(f"gate_not_passed:{bad}/{len(eligible_admissions)}")
    if not brier_positive:
        reasons.append(f"brier_ci_low_not_positive:{brier_ci_low}")
    if not crps_positive:
        reasons.append(f"crps_ci_low_not_positive:{crps_ci_low}")
    if passed_gate and passed_paired:
        verdict = "promote"
    elif passed_gate or passed_paired:
        verdict = "shadow_only"
    else:
        verdict = "reject"
    return {
        "verdict": verdict,
        "passed_gate": passed_gate,
        "passed_paired": passed_paired,
        "reasons": reasons,
    }


def _challenger_to_calib(row: Mapping[str, Any]) -> dict[str, Any]:
    # 对齐 walk_forward_predictions 的 record 契约：actuals 键为 "1d"/"20d"（无 car_ 前缀），
    # 区间预测放在 forecasts 键下（非 interval_forecast）；summarize_prediction_group 按此读取，
    # 否则 coverage/CRPS 会因找不到键而对所有组退化为 n=0（假阴性）。
    actuals = row.get("actuals") or {}
    q = row.get("quantiles") or {}
    horizons = ("1d", "5d", "20d", "60d")
    return {
        "actual_label": row.get("actual_label"),
        "predicted_label": row.get("predicted_label"),
        "direction_prob": row.get("direction_prob"),
        "matrix_direction_prob": row.get("matrix_direction_prob"),
        "forecasts": {h: q.get(h) for h in horizons},
        "actuals": {h: actuals.get(h) for h in horizons},
    }


def group_heterogeneity(
    challenger_rows: Sequence[Mapping[str, Any]],
    *,
    icc_threshold: float = 0.10,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """T8：C1 组残差异质性分析，定量判定 C2（层级贝叶斯部分池化）是否启动。

    对 challenger 方向 Brier 按组分解为组间/组内方差：
    ICC = between / (between + within)；并做单因素 ANOVA。
    判据（预注册）：ICC >= icc_threshold 且 ANOVA p < alpha → 启动 C2；否则不启动。
    """
    import numpy as np
    from scipy import stats

    grouped: dict[str, list[float]] = {}
    for row in challenger_rows:
        if row.get("degraded") or not row.get("direction_prob"):
            continue
        label = row.get("actual_label")
        if label not in LABELS:
            continue
        loss = _brier(label, row.get("direction_prob"))
        if loss is None:
            continue
        grouped.setdefault(f"{row.get('event_type')}/{row.get('bucket')}", []).append(loss)

    groups = [g for g, ls in grouped.items() if len(ls) >= 2]
    if len(groups) < 2:
        return {
            "n_groups": len(groups),
            "icc": 0.0,
            "between": 0.0,
            "within": 0.0,
            "anova_f": None,
            "anova_p": None,
            "icc_threshold": icc_threshold,
            "decision": "no_start",
            "reason": "insufficient_groups",
        }
    means = np.array([np.mean(grouped[g]) for g in groups])
    sizes = np.array([len(grouped[g]) for g in groups], dtype=float)
    vars_ = np.array([np.var(grouped[g], ddof=1) for g in groups])
    grand = float(np.average(means, weights=sizes))
    between = float(np.average((means - grand) ** 2, weights=sizes))
    within = float(np.average(vars_, weights=sizes))
    denom = between + within
    icc = between / denom if denom > 0 else 0.0
    try:
        anova_f, anova_p = stats.f_oneway(*[grouped[g] for g in groups])
        anova_f, anova_p = float(anova_f), float(anova_p)
    except Exception:  # noqa: BLE001
        anova_f, anova_p = None, None
    start = (icc >= icc_threshold) and (anova_p is not None and anova_p < alpha)
    return {
        "n_groups": len(groups),
        "icc": icc,
        "between": between,
        "within": within,
        "anova_f": anova_f,
        "anova_p": anova_p,
        "icc_threshold": icc_threshold,
        "alpha": alpha,
        "decision": "start" if start else "no_start",
        "reason": "heterogeneity_significant" if start else "heterogeneity_insufficient",
    }


def challenger_group_summaries(
    challenger_rows: Sequence[Mapping[str, Any]],
    shadow_events: int,
    *,
    bootstrap_b: int = 1000,
) -> dict[str, dict[str, Any]]:
    groups: dict[tuple, list[dict]] = {}
    for row in challenger_rows:
        groups.setdefault((row.get("event_type"), row.get("bucket")), []).append(row)
    out: dict[str, dict[str, Any]] = {}
    for (event_type, bucket), rows in groups.items():
        predicted = [
            r for r in rows if r.get("direction_prob") is not None and not r.get("degraded")
        ]
        summary = (
            summarize_prediction_group(
                [_challenger_to_calib(r) for r in predicted],
                shadow_events=shadow_events,
                bootstrap_b=bootstrap_b,
            )
            if predicted
            else {}
        )
        out[f"{event_type}/{bucket}"] = {
            "event_type": event_type,
            "bucket": bucket,
            "n": len(rows),
            "n_predicted": len(predicted),
            "summary": summary,
        }
    return out


def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "—"
    if isinstance(value, Mapping):  # hit_rate 等为 {point, ci_low, ...} 结构，展示点估计
        value = value.get("point")
        if value is None:
            return "—"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _better(ci_low: float | None) -> str:
    return "是" if (ci_low is not None and ci_low > 0) else "否"


def render_report(
    comparison: Mapping[str, Any],
    challenger_summaries: Mapping[str, Mapping[str, Any]],
    analog_summaries: Mapping[str, Mapping[str, Any]],
    recommendation: Mapping[str, Any],
    meta: Mapping[str, Any],
    heterogeneity: Mapping[str, Any] | None = None,
) -> str:
    lines: list[str] = []
    lines.append("# 29 域挑战者模型对比报告（C1 池化 Elastic-net + 分位回归）")
    lines.append("")
    lines.append(f"- 窗口：{meta.get('window', '—')}")
    lines.append(
        f"- Bootstrap B={comparison.get('meta', {}).get('b')}, seed={comparison.get('meta', {}).get('seed')}"
    )
    lines.append(f"- 依赖：sklearn {meta.get('sklearn', '—')}")
    lines.append(
        f"- 配对样本（challenger∩analog）：n={comparison.get('meta', {}).get('n_joined', 0)}"
    )
    lines.append("")
    verdict = recommendation.get("verdict")
    verdict_label = {
        "promote": "建议晋升",
        "shadow_only": "仅观察（shadow_only）",
        "reject": "否决（reject）",
    }.get(verdict, str(verdict))
    lines.append(f"## 结论：{verdict_label}")
    lines.append("")
    lines.append(f"- 准入门通过：{recommendation.get('passed_gate')}")
    lines.append(f"- 配对 bootstrap 改善通过：{recommendation.get('passed_paired')}")
    lines.append(f"- 原因：{', '.join(recommendation.get('reasons', []) or ['无'])}")
    lines.append("")
    lines.append(
        "> 说明：挑战者晋升为 `primary_baseline` 当且仅当所有 eligible 组通过现有 `admission_gate`，"
    )
    lines.append("> 且总体配对 event-cluster bootstrap 的 Brier 与 CRPS 改善 95% CI 下界均 > 0。")
    lines.append(
        "> 本报告仅给出推荐，不自动修改 `EVAL_PLAN['primary_baseline']`（仍为 `analog`）。"
    )
    lines.append("")
    overall = comparison.get("overall") or {}
    lines.append("## 总体配对 bootstrap（差值 = 基线 − 挑战者，正值表示挑战者更优）")
    lines.append("")
    lines.append("| 指标 | 均值差 | CI 下界 | CI 上界 | n | 挑战者更优(CI下界>0) |")
    lines.append("|---|---|---|---|---|---|")
    for metric, label in (
        ("brier_vs_analog", "Brier vs analog"),
        ("brier_vs_matrix", "Brier vs matrix"),
        ("crps_vs_analog", "CRPS vs analog"),
        ("coverage_vs_analog", "Coverage vs analog (挑战者−基线)"),
    ):
        block = overall.get(metric) or {}
        lines.append(
            f"| {label} | {_fmt(block.get('mean'))} | {_fmt(block.get('ci_low'))} | "
            f"{_fmt(block.get('ci_high'))} | {block.get('n', '—')} | {_better(block.get('ci_low'))} |"
        )
    lines.append("")
    lines.append("## 逐组对比")
    lines.append("")
    lines.append(
        "| 组 | chal n | chal hit | chal 准入 | analog n | analog hit | analog 准入 | Brier差 CI | CRPS差 CI |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|")
    per_group = comparison.get("per_group") or {}
    all_groups = sorted(set(per_group) | set(challenger_summaries) | set(analog_summaries))
    for group in all_groups:
        cs = challenger_summaries.get(group, {}).get("summary") or {}
        ch_adm = cs.get("admission") or {}
        ans = analog_summaries.get(group) or {}
        an_adm = (ans.get("admission") or {}) if isinstance(ans, dict) else {}
        pg = per_group.get(group) or {}
        brier = pg.get("brier_vs_analog") or {}
        crps = pg.get("crps_vs_analog") or {}
        brier_ci = f"[{_fmt(brier.get('ci_low'))}, {_fmt(brier.get('ci_high'))}]" if brier else "—"
        crps_ci = f"[{_fmt(crps.get('ci_low'))}, {_fmt(crps.get('ci_high'))}]" if crps else "—"
        lines.append(
            f"| {group} | {challenger_summaries.get(group, {}).get('n', '—')} | "
            f"{_fmt(cs.get('hit_rate'), 3)} | {ch_adm.get('admitted', '—')} | "
            f"{ans.get('n', '—')} | {_fmt(ans.get('hit_rate'), 3)} | {an_adm.get('admitted', '—')} | "
            f"{brier_ci} | {crps_ci} |"
        )
    lines.append("")
    lines.append("## 失败/未过门组原因")
    lines.append("")
    has_failure = False
    for group, cs in challenger_summaries.items():
        adm = (cs.get("summary") or {}).get("admission") or {}
        if not adm.get("admitted"):
            has_failure = True
            reasons = adm.get("reasons") or []
            lines.append(
                f"- {group}: n={cs.get('n')} → {', '.join(str(r) for r in reasons) or '无'}"
            )
    if not has_failure:
        lines.append("- 无（所有组均通过准入门）")
    lines.append("")
    if heterogeneity:
        lines.append("## C2 启动决策（层级贝叶斯部分池化，条件启动）")
        lines.append("")
        lines.append(
            f"- 判据：ICC=between/(between+within) ≥ {_fmt(heterogeneity.get('icc_threshold'), 2)} 且 单因素 ANOVA p < {_fmt(heterogeneity.get('alpha', 0.05), 2)}"
        )
        lines.append(
            f"- 结果：groups={heterogeneity.get('n_groups')}，ICC={_fmt(heterogeneity.get('icc'), 4)}，"
            f"between={_fmt(heterogeneity.get('between'))}，within={_fmt(heterogeneity.get('within'))}，"
            f"ANOVA F={_fmt(heterogeneity.get('anova_f'), 3)}，p={_fmt(heterogeneity.get('anova_p'), 4)}"
        )
        if heterogeneity.get("decision") == "start":
            lines.append(
                "- 结论：组间异质性显著，**启动 C2**（层级贝叶斯多分类 + 分位/Student-t 部分池化），走 C1 相同 T5/T6/T7 流程。"
            )
        else:
            lines.append(
                "- 结论：**异质性不足，C2 不启动**（组内方差主导，部分池化无收益），依据见上量化判据。"
            )
        lines.append("")
    lines.append("## 晋升建议")
    lines.append("")
    if verdict == "promote":
        lines.append(
            "挑战者 C1 同时满足准入门与配对 bootstrap 改善，建议提交用户批准后晋升为 `primary_baseline`。"
        )
    elif verdict == "shadow_only":
        lines.append("挑战者 C1 仅部分条件满足，建议继续 shadow 观察、积累样本，暂不晋升。")
    else:
        lines.append(
            "挑战者 C1 未满足晋升条件，建议维持 `analog` 为主基线；考虑 C2（层级贝叶斯）或特征增强后再评估。"
        )
    lines.append("")
    return "\n".join(lines)
