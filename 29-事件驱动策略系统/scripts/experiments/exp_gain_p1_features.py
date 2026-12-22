#!/usr/bin/env python3
"""离线消融：P1「来源门四维 + 即时冲击」是否给 M1 带来增益。

背景（DIAGNOSIS-29-M1 §3.3）
    M1 现行特征只有「事件前」的价格/统计量，来源可信度体系（importance /
    credibility / source_count / actor）与事件后首根 bar 的即时冲击完全缺失。
    本脚本量化这两组特征的真实增量，决定是否并入 ``FEATURE_NAMES``。

做法
    * 样本：``ml_data/event_samples_365d_ev_micro_xasset.jsonl``（需含
      ``importance`` / ``actor`` / ``credibility`` / ``source_count``）；
    * 标签：``excess``（t0 起算，P0 已确认口径）或 ``excess_confirm``
      （entry bar 起算，评估即时冲击时**必须**用它，否则特征窗口落在标签窗口内）；
    * 校准：``platt``（P3 已确认口径）；
    * 4 个扩张窗口（55%/70%/85%/100%）+ embargo 5 天，逐窗口对比 4 组：
      ``base`` / ``source`` / ``shock`` / ``both``；
    * 统计每个候选列的取值分布（degenerate 检查）与对现有特征的最大 |Pearson r|。

环境要求
    ``shock`` 组需要**小时线**序列（事件后首根 bar 距事件 ≤2h）。本地 klines 多为
    日线，覆盖率不足 3%，必须在云端（83 个 ``_1H.csv``）运行才有意义。

判据
    某组在 **≥3/4 窗口** ``improvement`` 更优，且 Δimprovement 均值 > 0，
    且无退化列 → 建议纳入 ``FEATURE_NAMES``；否则只保留在样本上、不入模。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_gain_p1_features.py
    python3 scripts/experiments/exp_gain_p1_features.py --label-horizon 4h

输出
    ``ml_data/experiments/gain_p1_features.json``（只读样本，不落盘模型）。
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
SCRIPTS_DIR = BASE_DIR / "scripts"
# 29 域根目录含中文，非合法包名；沿用 scripts/ 既有入口模式（B-003 可审计豁免）
for path in (str(BASE_DIR), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)  # noqa: guard-sys-path

import event_driven.m1_model as m1  # noqa: E402
from event_driven.abc_replay import load_samples  # noqa: E402
from event_driven.abc_sample_builder import attach_excess_labels  # noqa: E402
from event_driven.m1_model import EMBARGO_DAYS, _parse_ts, event_level_split, train_m1  # noqa: E402
from event_driven.shock_features import (  # noqa: E402
    NEUTRAL_VALUES as SHOCK_NEUTRAL,
)
from event_driven.shock_features import (
    SHOCK_FEATURE_NAMES,
    extract_shock_features,
)
from event_driven.source_features import (  # noqa: E402
    NEUTRAL_VALUES as SOURCE_NEUTRAL,
)
from event_driven.source_features import (
    SOURCE_FEATURE_NAMES,
    extract_source_features,
)
from shadow_replay import BUCKET_LEADER, KLINE_DIR, _load_kline, load_price_series  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_xasset_2026.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "gain_p1_features.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
GROUPS: dict[str, tuple[str, ...]] = {
    "base": (),
    "source": SOURCE_FEATURE_NAMES,
    "shock": SHOCK_FEATURE_NAMES,
    "both": SOURCE_FEATURE_NAMES + SHOCK_FEATURE_NAMES,
}
CANDIDATE_KEYS = SOURCE_FEATURE_NAMES + SHOCK_FEATURE_NAMES
NEUTRALS: dict[str, float] = {**SOURCE_NEUTRAL, **SHOCK_NEUTRAL}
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


def _patch_feature_names(extra: tuple[str, ...]) -> None:
    m1.FEATURE_NAMES = ORIG_FEATURE_NAMES + tuple(extra)


def _restore_feature_names() -> None:
    m1.FEATURE_NAMES = ORIG_FEATURE_NAMES


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _enrich(rows: list[dict], series_by_bucket: dict[str, list]) -> tuple[list[dict], dict]:
    """逐行补 source_features / shock_features，并统计覆盖率。"""
    enriched: list[dict] = []
    collected: dict[str, list[float]] = {key: [] for key in CANDIDATE_KEYS}
    source_ok = 0
    shock_ok = 0
    for row in rows:
        item = copy.deepcopy(row)
        source = extract_source_features(item)
        series = series_by_bucket.get(str(item.get("asset_class") or "")) or []
        moment = _parse_ts(item.get("ts"))
        shock = (
            extract_shock_features(series, moment) if (series and moment) else dict(SHOCK_NEUTRAL)
        )
        if source != SOURCE_NEUTRAL:
            source_ok += 1
        if shock != SHOCK_NEUTRAL:
            shock_ok += 1
        item["source_features"] = source
        item["shock_features"] = shock
        enriched.append(item)
        for key in CANDIDATE_KEYS:
            collected[key].append(source.get(key, shock.get(key, 0.0)))
    total = len(enriched) or 1
    return enriched, {
        "rows": len(enriched),
        "source_non_neutral_rate": round(source_ok / total, 4),
        "shock_non_neutral_rate": round(shock_ok / total, 4),
        "columns": _coverage(collected, total),
    }


def _coverage(collected: dict[str, list[float]], total: int) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for key, values in collected.items():
        default = float(NEUTRALS.get(key, 0.0))
        non_default = sum(1 for value in values if abs(value - default) > 1e-9)
        mean = statistics.fmean(values) if values else 0.0
        std = statistics.pstdev(values) if len(values) > 1 else 0.0
        out[key] = {
            "neutral": round(default, 6),
            "mean": round(mean, 6),
            "std": round(std, 6),
            "distinct": len({round(value, 6) for value in values}),
            "non_neutral_rate": round(non_default / total, 4),
            "degenerate": bool(std <= 1e-12),
        }
    return out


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


def _redundancy(enriched: list[dict]) -> dict[str, dict]:
    """候选特征与现有特征的最大 |r|（判断是否与既有信号重复）。"""
    _patch_feature_names(())
    existing = m1.build_feature_rows(enriched)
    _restore_feature_names()
    out: dict[str, dict] = {}
    for key in CANDIDATE_KEYS:
        values: list[float] = []
        for row in enriched:
            block = (
                row.get("source_features")
                if key in SOURCE_FEATURE_NAMES
                else row.get("shock_features")
            )
            values.append(_to_float((block or {}).get(key), NEUTRALS.get(key, 0.0)))
        best_name, best_r = None, 0.0
        for name in ORIG_FEATURE_NAMES:
            column = [float(row.get(name, 0.0)) for row in existing]
            r = _pearson(values, column)
            if abs(r) > abs(best_r):
                best_name, best_r = name, r
        out[key] = {"max_abs_r": round(best_r, 4), "closest": best_name}
    return out


def _metrics(result: dict) -> dict:
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics") or {}
    out = {key: metrics.get(key) for key in METRIC_KEYS}
    out["shadow_allowed"] = bool((manifest.get("gate") or {}).get("shadow_allowed", False))
    out["trained"] = bool(result.get("trained"))
    return out


def _label_key(label_mode: str, horizon: str) -> str:
    tables = {
        "excess": {
            "24h": "forward_return_excess_24h",
            "4h": "forward_return_excess_4h",
        },
        "excess_confirm": {
            "24h": "forward_return_excess_confirm_24h",
            "4h": "forward_return_excess_confirm_4h",
        },
    }
    table = tables.get(str(label_mode)) or tables["excess"]
    return table.get(horizon, table["24h"])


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


def _summary(values: list[float | None]) -> dict:
    clean = [float(v) for v in values if isinstance(v, (int, float))]
    if not clean:
        return {"mean": None, "std": None, "n": 0}
    return {
        "mean": round(statistics.fmean(clean), 6),
        "std": round(statistics.pstdev(clean), 6) if len(clean) > 1 else 0.0,
        "n": len(clean),
    }


def _run(rows, enriched, fractions, embargo_days, label_horizon, label_mode="excess") -> dict:
    cutoffs = _event_cutoffs(rows, fractions)
    windows: list[dict] = []
    series: dict[str, dict[str, list]] = {
        group: {key: [] for key in METRIC_KEYS} for group in GROUPS
    }
    deltas: dict[str, dict[str, list[float]]] = {
        group: {"improvement": [], "brier_cal": [], "edge_vs_base": []}
        for group in GROUPS
        if group != "base"
    }

    for index, (fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in enriched if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        split = event_level_split(window_rows, embargo_days=embargo_days)
        entry: dict[str, Any] = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "events": len(split["train"]) + len(split["valid"]) + len(split["test"]),
            "groups": {},
        }
        for group, extra in GROUPS.items():
            _patch_feature_names(extra)
            try:
                result = train_m1(
                    copy.deepcopy(window_rows),
                    model_dir=None,
                    embargo_days=embargo_days,
                    label_horizon=label_horizon,
                    label_mode=label_mode,
                    calibrator_kind="platt",
                )
            finally:
                _restore_feature_names()
            metrics = _metrics(result)
            entry["groups"][group] = metrics
            for key in METRIC_KEYS:
                series[group][key].append(metrics.get(key))

        base = entry["groups"]["base"]
        for group in deltas:
            current = entry["groups"][group]
            for key, field in (
                ("improvement", "improvement"),
                ("brier_cal", "brier_m1_cal"),
                ("edge_vs_base", "edge_vs_base"),
            ):
                base_value, current_value = base.get(field), current.get(field)
                if isinstance(base_value, (int, float)) and isinstance(current_value, (int, float)):
                    deltas[group][key].append(current_value - base_value)
        windows.append(entry)

    summary: dict[str, dict] = {}
    for group in GROUPS:
        summary[group] = {key: _summary(series[group][key]) for key in METRIC_KEYS}
        if group == "base":
            continue
        for key, values in deltas[group].items():
            summary[group][f"delta_{key}"] = _summary(values)
        summary[group]["better_windows"] = sum(
            1
            for window in windows
            if (window["groups"][group].get("improvement") or -1.0)
            > (window["groups"]["base"].get("improvement") or -1.0)
        )
        summary[group]["windows"] = len(windows)
    return {"windows": windows, "summary": summary}


def _bar_hours(series: list) -> float:
    if len(series) < 2:
        return float("inf")
    span = (series[-1][0] - series[0][0]).total_seconds() / 3600.0
    return span / max(1, len(series) - 1)


def _load_finest_series() -> tuple[dict[str, list], list[str]]:
    """按桶取**最细**的价格序列（小时线优先），即时冲击特征才有意义。

    默认的 ``load_price_series`` 取「结束最晚」的源，日线 DB 常赢过小时线 klines，
    导致首根 bar 滞后 >2h 而整组中性。本函数在 klines 小时线确实更细时替换。
    """
    series_by_bucket, missing = load_price_series()
    for bucket, leader in BUCKET_LEADER.items():
        if not (KLINE_DIR / f"{leader}_1H.csv").exists():
            continue
        finer = _load_kline(leader)
        if not finer:
            continue
        current = series_by_bucket.get(bucket) or []
        if not current or _bar_hours(finer) < _bar_hours(current):
            series_by_bucket[bucket] = finer
    return series_by_bucket, missing


def run(
    rows: list[dict],
    fractions: tuple[float, ...] = DEFAULT_FRACTIONS,
    embargo_days: int = EMBARGO_DAYS,
    label_horizon: str = "24h",
    series_by_bucket: dict[str, list] | None = None,
    label_mode: str = "excess",
) -> dict:
    if series_by_bucket is None:
        series_by_bucket, missing = _load_finest_series()
    else:
        missing = []
    source_mode = "confirm" if label_mode == "excess_confirm" else "return"
    counts = attach_excess_labels(rows, source_mode=source_mode)
    label_key = _label_key(label_mode, label_horizon)
    eligible = [row for row in rows if row.get(label_key) is not None]
    dropped = len(rows) - len(eligible)
    enriched, coverage = _enrich(eligible, series_by_bucket)
    result = _run(eligible, enriched, fractions, embargo_days, label_horizon, label_mode)

    degenerate = sorted(key for key, item in coverage["columns"].items() if item["degenerate"])
    verdicts: dict[str, dict] = {}
    for group in GROUPS:
        if group == "base":
            continue
        summary = result["summary"][group]
        delta = summary["delta_improvement"]["mean"]
        better = summary["better_windows"]
        include = bool(
            better >= 3
            and isinstance(delta, (int, float))
            and delta > 0
            and not (set(GROUPS[group]) & set(degenerate))
        )
        verdicts[group] = {
            "recommend_include": include,
            "better_windows": better,
            "windows": summary["windows"],
            "delta_improvement_mean": delta,
            "delta_brier_cal_mean": summary["delta_brier_cal"]["mean"],
            "delta_edge_vs_base_mean": summary["delta_edge_vs_base"]["mean"],
            "degenerate_keys": sorted(set(GROUPS[group]) & set(degenerate)),
        }

    return {
        "label_horizon": label_horizon,
        "label_mode": label_mode,
        "calibrator": "platt",
        "embargo_days": embargo_days,
        "base_feature_count": len(ORIG_FEATURE_NAMES),
        "candidate_keys": list(CANDIDATE_KEYS),
        "fractions": list(fractions),
        "rows_total": len(rows),
        "rows_labeled": len(eligible),
        "rows_dropped_unlabeled": dropped,
        "excess_label_counts": counts,
        "missing_buckets": missing,
        "coverage": coverage,
        "redundancy": _redundancy(enriched),
        "degenerate_keys": degenerate,
        "verdicts": verdicts,
        "rule": "≥3/4 窗口 improvement 更优 且 Δimprovement 均值>0 且无退化列 → 纳入 FEATURE_NAMES",
        **result,
    }


def _fmt(value: float | None) -> str:
    return f"{value:+.6f}" if isinstance(value, (int, float)) else "n/a"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P1 来源门四维 + 即时冲击增益消融")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument(
        "--label-mode",
        default="excess",
        choices=["excess", "excess_confirm"],
        help="excess=t0 起算的超额收益；excess_confirm=entry bar 起算（与即时冲击特征不重叠）",
    )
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

    report = run(rows, fractions, args.embargo_days, args.label_horizon, label_mode=args.label_mode)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"[exp] rows={len(rows)} horizon={args.label_horizon} label_mode={args.label_mode} → {out}"
    )
    print(
        f"  labeled={report['rows_labeled']} dropped_unlabeled={report['rows_dropped_unlabeled']}"
    )
    print(
        f"  coverage: source={report['coverage']['source_non_neutral_rate']:.1%} "
        f"shock={report['coverage']['shock_non_neutral_rate']:.1%}"
    )
    for key, item in report["coverage"]["columns"].items():
        print(
            f"    {key:22s} mean={item['mean']:+.4f} std={item['std']:.4f} "
            f"non_neutral={item['non_neutral_rate']:.1%} degenerate={item['degenerate']}"
        )
    for key, item in report["redundancy"].items():
        print(f"    redundancy {key:22s} |r|max={abs(item['max_abs_r']):.3f} vs {item['closest']}")
    for group, verdict in report["verdicts"].items():
        delta_imp = verdict["delta_improvement_mean"]
        delta_edge = verdict["delta_edge_vs_base_mean"]
        print(
            f"  {group:7s} Δimp={_fmt(delta_imp)} Δedge={_fmt(delta_edge)} "
            f"better={verdict['better_windows']}/{verdict['windows']} "
            f"include={verdict['recommend_include']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
