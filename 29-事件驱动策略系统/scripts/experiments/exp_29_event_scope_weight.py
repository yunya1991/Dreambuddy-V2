#!/usr/bin/env python3
"""exp_29_event_scope_weight — 事件作用域分层/权重消融（4 扩张窗 + embargo）。

背景（TECHNICAL_DESIGN §7.7 / RESEARCH-事件作用域分层与权重 §4）
    用户框架把事件按影响半径分为六层（0 情绪 / 1 个股 / 2 资金流 / 3 赛道 /
    4 宏观全局 / 5 地缘系统性）。本脚本回答两个问题：
        1. 把 tier/weight 作为**特征**是否带来增量；
        2. 把 weight 作为**训练样本权重**是否带来增量。

预注册门禁（运行前固定，不因结果放宽）
    * 分类覆盖率 ≥90%（已知 canonical 类型且 tier>0 的行占比）；
    * 层级方差：至少 2 个层级各占 ≥10% 行（避免近似常量特征）；
    * 4 个扩张窗中 ≥3 窗相对 base 的 improvement 改善；
    * 通过仅代表“可进候选”，仍需 veto 经济验收；29 保持 shadow。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_29_event_scope_weight.py
    python3 scripts/experiments/exp_29_event_scope_weight.py --label-horizon 24h
"""

from __future__ import annotations

# ruff: noqa: E402 — 先把 29 根目录加入 sys.path 才能导入 event_driven
import argparse
import copy
import json
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import event_driven.m1_model as m1  # noqa: E402
from event_driven.event_scope_tier import (  # noqa: E402
    SCOPE_FEATURE_NAMES,
    TIER_NAMES,
    classify_event,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "event_scope_weight_gain.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
EMBARGO_DAYS = m1.EMBARGO_DAYS

COVERAGE_GATE = 0.90
TIER_SHARE_GATE = 0.10
MIN_DISTINCT_TIERS = 2
BETTER_WINDOWS_GATE = 3

METRIC_KEYS = (
    "brier_m1_raw",
    "brier_m1_cal",
    "brier_base",
    "improvement",
    "edge_vs_base",
    "hit_rate",
    "balanced_accuracy",
    "shadow_allowed",
)

_BASE_NAMES = m1.FEATURE_NAMES[
    : len(m1.FEATURE_NAMES) - len(m1.MICRO_FEATURE_NAMES) - len(m1.EVIDENCE_FEATURE_NAMES)
]
_ORIG_EVIDENCE = m1.EVIDENCE_FEATURE_NAMES
_ORIG_FEATURE_NAMES = m1.FEATURE_NAMES


def _patch_feature_names(extra: Sequence[str]) -> None:
    evidence = _ORIG_EVIDENCE + tuple(extra)
    m1.EVIDENCE_FEATURE_NAMES = evidence
    m1.FEATURE_NAMES = tuple(_BASE_NAMES) + evidence + tuple(m1.MICRO_FEATURE_NAMES)


def _restore_feature_names() -> None:
    m1.EVIDENCE_FEATURE_NAMES = _ORIG_EVIDENCE
    m1.FEATURE_NAMES = _ORIG_FEATURE_NAMES


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def attach_scope(rows: list[dict]) -> dict[str, Any]:
    """给每行写入作用域特征与顶层权重；返回分类统计。"""
    tier_counts: Counter = Counter()
    type_tier: Counter = Counter()
    classified = 0
    for row in rows:
        scope = classify_event(
            str(row.get("event_type") or ""),
            row.get("sub_type"),
            title=str(row.get("title") or "") or None,
        )
        features = scope.as_features(importance=row.get("importance"))
        evidence = dict(row.get("evidence_features") or {})
        evidence.update(features)
        row["evidence_features"] = evidence
        row["event_scope_weight"] = features["event_scope_weight"]
        tier_counts[scope.tier] += 1
        type_tier[(str(row.get("event_type") or ""), scope.tier)] += 1
        if scope.classified:
            classified += 1
    total = len(rows) or 1
    shares = {
        TIER_NAMES[tier]: round(count / total, 4) for tier, count in sorted(tier_counts.items())
    }
    eligible_tiers = [name for name, share in shares.items() if share >= TIER_SHARE_GATE]
    return {
        "rows": len(rows),
        "classified_rows": classified,
        "coverage_ratio": round(classified / total, 4),
        "tier_counts": {str(tier): count for tier, count in sorted(tier_counts.items())},
        "tier_shares": shares,
        "distinct_tiers_above_gate": len(eligible_tiers),
        "distinct_tiers_gate": MIN_DISTINCT_TIERS,
        "type_tier_counts": {
            f"{event_type}:{tier}": count for (event_type, tier), count in sorted(type_tier.items())
        },
    }


# 变体：名称 → (注入特征, 样本权重键)
VARIANTS: dict[str, tuple[tuple[str, ...], str | None]] = {
    "scope_features": (SCOPE_FEATURE_NAMES, None),
    "scope_tier_only": (("event_scope_tier",), None),
    "scope_weight_only": (("event_scope_weight",), None),
    "scope_sample_weight": ((), "event_scope_weight"),
}


def _metrics(result: Mapping[str, Any]) -> dict:
    metrics = (result.get("manifest") or {}).get("metrics") or {}
    out = {key: metrics.get(key) for key in METRIC_KEYS}
    out["trained"] = bool(result.get("trained"))
    out["reason"] = result.get("reason")
    return out


def _event_cutoffs(rows: list[dict], fractions: tuple[float, ...]) -> list[tuple[float, datetime]]:
    times: dict[str, datetime] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if not event_id or moment is None:
            continue
        if event_id not in times or moment < times[event_id]:
            times[event_id] = moment
    ordered = sorted(times, key=lambda eid: (times[eid], eid))
    total = len(ordered)
    cutoffs: list[tuple[float, datetime]] = []
    for fraction in fractions:
        index = min(total, max(1, int(round(total * fraction))))
        cutoffs.append((fraction, times[ordered[index - 1]]))
    return cutoffs


def _train(
    rows: Sequence[Mapping[str, Any]],
    *,
    label_horizon: str,
    weight_key: str | None,
) -> dict:
    return _metrics(
        m1.train_m1(
            copy.deepcopy(list(rows)),
            model_dir=None,
            label_horizon=label_horizon,
            sample_weight_key=weight_key,
        )
    )


def run(rows: list[dict], fractions: tuple[float, ...], label_horizon: str) -> dict:
    windows: list[dict] = []
    for index, (fraction, cutoff) in enumerate(_event_cutoffs(rows, fractions), start=1):
        window_rows = [row for row in rows if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        base = _train(window_rows, label_horizon=label_horizon, weight_key=None)
        entry: dict[str, Any] = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "base": base,
            "variants": {},
            "delta_improvement": {},
            "delta_brier_cal": {},
        }
        for name, (features, weight_key) in VARIANTS.items():
            _patch_feature_names(features)
            try:
                result = _train(window_rows, label_horizon=label_horizon, weight_key=weight_key)
            finally:
                _restore_feature_names()
            entry["variants"][name] = result
            if isinstance(base.get("improvement"), (int, float)) and isinstance(
                result.get("improvement"), (int, float)
            ):
                entry["delta_improvement"][name] = round(
                    result["improvement"] - base["improvement"], 6
                )
            if isinstance(base.get("brier_m1_cal"), (int, float)) and isinstance(
                result.get("brier_m1_cal"), (int, float)
            ):
                entry["delta_brier_cal"][name] = round(
                    base["brier_m1_cal"] - result["brier_m1_cal"], 6
                )
        windows.append(entry)

    summaries: dict[str, dict] = {}
    for name in VARIANTS:
        better = sum(
            1
            for window in windows
            if (window["variants"][name].get("improvement") or -1.0)
            > (window["base"].get("improvement") or -1.0)
        )
        deltas = [
            window["delta_improvement"][name]
            for window in windows
            if window.get("delta_improvement", {}).get(name) is not None
        ]
        briers = [
            window["delta_brier_cal"][name]
            for window in windows
            if window.get("delta_brier_cal", {}).get(name) is not None
        ]
        summaries[name] = {
            "better_windows": better,
            "total_windows": len(windows),
            "better_windows_gate": BETTER_WINDOWS_GATE,
            "better_windows_passed": better >= BETTER_WINDOWS_GATE,
            "mean_delta_improvement": round(statistics.fmean(deltas), 6) if deltas else None,
            "mean_delta_brier_cal": round(statistics.fmean(briers), 6) if briers else None,
        }
    return {"windows": windows, "summary": summaries}


def build_verdict(coverage: dict, ablation: Mapping[str, Any]) -> dict:
    coverage_ok = coverage["coverage_ratio"] >= COVERAGE_GATE
    variance_ok = coverage["distinct_tiers_above_gate"] >= MIN_DISTINCT_TIERS
    groups = {
        name: {
            "better_windows": summary["better_windows"],
            "total_windows": summary["total_windows"],
            "passed": bool(
                summary["better_windows_passed"]
                and coverage_ok
                and variance_ok
                and (summary.get("mean_delta_improvement") or -1.0) > 0.0
            ),
            "mean_delta_improvement": summary["mean_delta_improvement"],
            "mean_delta_brier_cal": summary["mean_delta_brier_cal"],
        }
        for name, summary in ablation["summary"].items()
    }
    passed_names = [name for name, item in groups.items() if item["passed"]]
    if passed_names:
        verdict = f"可进候选：{'/'.join(passed_names)} 过预注册门禁，需再做 veto 经济验收"
    elif not coverage_ok:
        verdict = f"不进 M1：分类覆盖率 {coverage['coverage_ratio']:.2%} < {COVERAGE_GATE:.0%}"
    elif not variance_ok:
        verdict = "不进 M1：层级方差不足（<2 个层级各占 ≥10%），特征近似常量"
    else:
        verdict = "不进 M1：4 窗改善不足 3 窗或平均改善 ≤0，增量落在噪声带"
    return {
        "coverage_gate_passed": coverage_ok,
        "variance_gate_passed": variance_ok,
        "groups": groups,
        "eligible_for_m1_candidate": bool(passed_names),
        "verdict": verdict,
        "note": (
            "tier/weight 是影响半径先验；本实验不改变生产开关，29 仍为 shadow。"
            "预注册门禁（2026-12-02）：覆盖率 + 层级方差 + ≥3/4 窗改善 + 平均改善>0。"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="事件作用域分层/权重消融")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="4h", choices=["4h", "24h"])
    parser.add_argument(
        "--fractions",
        default=",".join(str(value) for value in DEFAULT_FRACTIONS),
        help="扩张窗口比例（逗号分隔）",
    )
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2

    fractions = tuple(float(part) for part in args.fractions.split(",") if part.strip())
    coverage = attach_scope(rows)
    ablation = run(rows, fractions, args.label_horizon)
    verdict = build_verdict(coverage, ablation)

    payload = {
        "status": "ok",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples": str(path),
        "label_horizon": args.label_horizon,
        "fractions": list(fractions),
        "embargo_days": EMBARGO_DAYS,
        "features": {name: list(features) for name, (features, _) in VARIANTS.items()},
        "gate_definition": {
            "coverage": f"可分类（非 unknown_event_type）行占比 ≥{COVERAGE_GATE:.0%}",
            "variance": f"至少 {MIN_DISTINCT_TIERS} 个层级各占 ≥{TIER_SHARE_GATE:.0%} 行",
            "ablation": f"4 个扩张窗中 ≥{BETTER_WINDOWS_GATE} 窗改善且平均改善>0",
            "registered_at": "2026-12-02",
        },
        "coverage": coverage,
        "ablation": ablation,
        "verdict": verdict,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"[scope] rows={coverage['rows']} coverage={coverage['coverage_ratio']:.2%} "
        f"tiers={coverage['tier_counts']}"
    )
    for name, summary in ablation["summary"].items():
        print(
            f"  {name}: better_windows={summary['better_windows']}/{summary['total_windows']} "
            f"mean_delta_improvement={summary['mean_delta_improvement']} "
            f"mean_delta_brier_cal={summary['mean_delta_brier_cal']}"
        )
    print(f"  verdict={verdict['verdict']} out={out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
