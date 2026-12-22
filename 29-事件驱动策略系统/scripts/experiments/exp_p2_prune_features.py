#!/usr/bin/env python3
"""离线消融：P2「删零增益特征 + 合并同源统计特征」是否给 M1 带来增益。

背景（DIAGNOSIS-29-M1 §3.2 / §3.4）
    * 零增益特征 4 个：``mv_cycle_pos`` / ``mv_oi_change`` / ``mv_long_short`` /
      ``mv_vol_regime``（特征重要度长期为 0）；
    * 7 路同源统计：``matrix_score`` / ``stat_score`` / ``zscore`` / ``ev_zscore`` /
      ``ev_percentile`` / ``ev_x_matrix_corr`` / ``ev_x_dir_score``。
      云端实测相关结构只支持合并一部分（见报告 ``correlation``）：
      ``ev_zscore`` ↔ ``ev_percentile`` |r|=0.974（同一变量的两种刻度）；
      ``zscore`` ↔ ``ev_zscore`` 0.551；其余 ≤0.65，且 ``ev_x_matrix_corr``
      与任何方向量的 |r|≤0.21（它是相关性聚合，不是同源方向量）。

变体
    * ``base``  ：现行 FEATURE_NAMES；
    * ``drop4`` ：删 4 个零增益微观特征；
    * ``merge`` ：``zscore`` + ``ev_zscore`` + ``ev_percentile`` → ``z_consensus``
                  （同尺度 z 分数取均值，删掉 0.974 的分位重复项）；
    * ``both``  ：drop4 + merge。

判据
    ≥3/4 窗口 ``improvement`` 更优 且 Δimprovement 均值 > 0 → 建议落地。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_p2_prune_features.py \\
        --samples /tmp/p1_samples_365d.jsonl
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根与 scripts 加入 sys.path
import argparse
import copy
import json
import math
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))  # noqa: guard-sys-path

import event_driven.m1_model as m1  # noqa: E402
from event_driven.abc_replay import load_samples  # noqa: E402
from event_driven.abc_sample_builder import attach_excess_labels  # noqa: E402
from event_driven.m1_model import EMBARGO_DAYS, _parse_ts, train_m1  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "gain_p2_prune.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)

ZERO_GAIN = ("mv_cycle_pos", "mv_oi_change", "mv_long_short", "mv_vol_regime")
Z_MERGE_SOURCES = ("zscore", "ev_zscore", "ev_percentile")
Z_MERGE_TARGET = "z_consensus"
SEVEN = (
    "matrix_score",
    "stat_score",
    "zscore",
    "ev_zscore",
    "ev_percentile",
    "ev_x_matrix_corr",
    "ev_x_dir_score",
)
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
ORIG_FEATURE_NAMES = m1.FEATURE_NAMES


def _drop(names: tuple[str, ...], drop: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(name for name in names if name not in set(drop))


def _variants() -> dict[str, tuple[str, ...]]:
    merged = _drop(ORIG_FEATURE_NAMES, Z_MERGE_SOURCES)
    merged = merged + (Z_MERGE_TARGET,)
    # 拆解 merge：分位重复项（|r|=0.974）与 z 双口径（|r|=0.551）分别验证，
    # 避免「合并」整体被判负却掩盖其中某一项是无损的。
    drop_pct = _drop(ORIG_FEATURE_NAMES, ("ev_percentile",))
    merge_z = _drop(ORIG_FEATURE_NAMES, ("zscore", "ev_zscore")) + (Z_MERGE_TARGET,)
    return {
        "base": ORIG_FEATURE_NAMES,
        "drop4": _drop(ORIG_FEATURE_NAMES, ZERO_GAIN),
        "drop_pct": drop_pct,
        "merge_z": merge_z,
        "merge": merged,
        "both": _drop(merged, ZERO_GAIN),
    }


def _patch(names: tuple[str, ...]) -> None:
    m1.FEATURE_NAMES = names


def _restore() -> None:
    m1.FEATURE_NAMES = ORIG_FEATURE_NAMES


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 1e-15 or syy <= 1e-15:
        return 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    return sxy / math.sqrt(sxx * syy)


def _correlation(rows: list[dict], labels: list[int]) -> dict:
    """7 路同源特征的两两相关 + 与标签相关 + 退化统计。"""
    _patch(ORIG_FEATURE_NAMES)
    feats = m1.build_feature_rows(rows)
    _restore()
    cols = {name: [_to_float(row.get(name)) for row in feats] for name in SEVEN}
    matrix: dict[str, dict[str, float]] = {}
    for name, values in cols.items():
        matrix[name] = {other: round(_pearson(values, cols[other]), 4) for other in SEVEN}
    label_stats: dict[str, float] = {}
    for name, values in cols.items():
        mean = sum(values) / len(values)
        std = (sum((value - mean) ** 2 for value in values) / len(values)) ** 0.5
        label_stats[name] = {
            "std": round(std, 6),
            "r_label": round(_pearson(values, labels), 4),
        }
    return {"pairwise": matrix, "univariate": label_stats}


def _metrics(result: dict) -> dict:
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics") or {}
    out = {key: metrics.get(key) for key in METRIC_KEYS}
    out["shadow_allowed"] = bool((manifest.get("gate") or {}).get("shadow_allowed", False))
    out["trained"] = bool(result.get("trained"))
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
    return [
        (fraction, times[ordered[min(total, max(1, int(round(total * fraction)))) - 1]])
        for fraction in fractions
    ]


def _summary(values: list[float | None]) -> dict:
    clean = [float(v) for v in values if isinstance(v, (int, float))]
    if not clean:
        return {"mean": None, "std": None, "n": 0}
    return {
        "mean": round(statistics.fmean(clean), 6),
        "std": round(statistics.pstdev(clean), 6) if len(clean) > 1 else 0.0,
        "n": len(clean),
    }


def run(
    rows: list[dict],
    *,
    horizon: str = "24h",
    label_mode: str = "excess",
    fractions: tuple[float, ...] = DEFAULT_FRACTIONS,
    embargo_days: int = EMBARGO_DAYS,
) -> dict:
    attach_excess_labels(
        rows, source_mode="confirm" if label_mode == "excess_confirm" else "return"
    )
    variants = _variants()
    labels = [1 if _to_float(row.get("forward_return_excess_24h")) > 0 else 0 for row in rows]
    correlation = _correlation(rows, labels)

    cutoffs = _event_cutoffs(rows, fractions)
    windows: list[dict] = []
    series: dict[str, dict[str, list]] = {
        name: {key: [] for key in METRIC_KEYS} for name in variants
    }
    deltas: dict[str, list[float]] = {name: [] for name in variants if name != "base"}

    for index, (fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in rows if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        entry: dict[str, Any] = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "groups": {},
        }
        for name, names in variants.items():
            _patch(names)
            try:
                result = train_m1(
                    copy.deepcopy(window_rows),
                    model_dir=None,
                    embargo_days=embargo_days,
                    label_horizon=horizon,
                    label_mode=label_mode,
                    calibrator_kind="platt",
                )
            finally:
                _restore()
            metrics = _metrics(result)
            metrics["n_features"] = len(names)
            entry["groups"][name] = metrics
            for key in METRIC_KEYS:
                series[name][key].append(metrics.get(key))

        base_improvement = entry["groups"]["base"].get("improvement")
        for name in deltas:
            current = entry["groups"][name].get("improvement")
            if isinstance(base_improvement, (int, float)) and isinstance(current, (int, float)):
                deltas[name].append(current - base_improvement)
        windows.append(entry)

    summary: dict[str, dict] = {}
    for name in variants:
        summary[name] = {key: _summary(series[name][key]) for key in METRIC_KEYS}
        summary[name]["n_features"] = len(variants[name])
        if name == "base":
            continue
        summary[name]["delta_improvement"] = _summary(deltas[name])
        summary[name]["better_windows"] = sum(
            1
            for window in windows
            if (window["groups"][name].get("improvement") or -1.0)
            > (window["groups"]["base"].get("improvement") or -1.0)
        )
        summary[name]["windows"] = len(windows)

    verdicts: dict[str, dict] = {}
    for name in variants:
        if name == "base":
            continue
        item = summary[name]
        delta = item["delta_improvement"]["mean"]
        better = item["better_windows"]
        verdicts[name] = {
            "recommend_land": bool(better >= 3 and isinstance(delta, (int, float)) and delta > 0),
            "better_windows": better,
            "windows": item["windows"],
            "delta_improvement_mean": delta,
            "n_features": item["n_features"],
            "dropped": sorted(set(ORIG_FEATURE_NAMES) - set(variants[name])),
            "added": sorted(set(variants[name]) - set(ORIG_FEATURE_NAMES)),
        }

    return {
        "label_horizon": horizon,
        "label_mode": label_mode,
        "calibrator": "platt",
        "embargo_days": embargo_days,
        "rows": len(rows),
        "fractions": list(fractions),
        "base_feature_count": len(ORIG_FEATURE_NAMES),
        "correlation": correlation,
        "rule": "≥3/4 窗口 improvement 更优 且 Δimprovement 均值>0 → 落地",
        "verdicts": verdicts,
        "summary": summary,
        "windows": windows,
    }


def _fmt(value: Any) -> str:
    return f"{value:+.6f}" if isinstance(value, (int, float)) else "n/a"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P2 特征降冗余增益消融")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--label-mode", default="excess", choices=["excess", "excess_confirm"])
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--fractions", default=",".join(str(v) for v in DEFAULT_FRACTIONS))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[exp] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_samples(path)
    if not rows:
        print(f"[exp] 样本为空：{path}", file=sys.stderr)
        return 2
    fractions = tuple(float(v) for v in str(args.fractions).split(",") if v.strip())

    report = run(
        rows,
        horizon=args.label_horizon,
        label_mode=args.label_mode,
        fractions=fractions,
        embargo_days=args.embargo_days,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"[exp] rows={report['rows']} horizon={args.label_horizon} "
        f"features={report['base_feature_count']} → {out}"
    )
    for name, item in report["correlation"]["univariate"].items():
        print(f"    {name:20s} std={item['std']:8.4f} r_label={item['r_label']:+.4f}")
    for name, verdict in report["verdicts"].items():
        print(
            f"  {name:6s} n_feat={verdict['n_features']:2d} "
            f"Δimp={_fmt(verdict['delta_improvement_mean'])} "
            f"better={verdict['better_windows']}/{verdict['windows']} "
            f"land={verdict['recommend_land']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
