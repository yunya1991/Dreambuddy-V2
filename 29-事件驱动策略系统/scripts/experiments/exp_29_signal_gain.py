#!/usr/bin/env python3
"""离线消融：29 域链路里「已计算但未进 M1」的信号是否带来增益。

背景
    现行 M1 只吃 ``matrix_score``（矩阵符号 /2）、``stat_score`` / ``stat_usable`` /
    ``zscore``、5 个价格特征、15 维证据、13 维微观。29 域运行链路实际还产出
    统计基线 CAR、事件历史样本量、融合冲突标记、timing/vol 技术状态等信号，
    这些要么已在样本行里（``stat``），要么可由同一批价格序列在 t0 精确重算。

做法
    * 样本：``ml_data/event_samples_365d_ev_micro_xasset.jsonl``（40 维基线）；
    * 逐行追加三组候选特征（只增不改，全部 t0 可知、无未来数据）：
        - stat：``stat_strength`` ``stat_car`` ``stat_car_t`` ``stat_history_n``
          ``stat_missing_n``（直接读样本里已有的 ``stat`` 字典）；
        - fusion：``fusion_score`` ``fusion_conflict``（matrix/stat 两路精确重算，
          与 ``direction_fusion.fuse`` 在 llm=None 时同口径）；
        - timing：``tv_momentum_z`` ``tv_drawdown_20d`` ``tv_atr_percentile``
          ``tv_atr_pct``（复用 ``timing_vol_gate.tech_state_from_klines``）；
    * 4 个扩张窗口（55%/70%/85%/100%），embargo 5 天，逐组对比 40 维基线；
    * 额外报告每个候选的非零覆盖率与对现有 40 维的最大 |Pearson r|（冗余度）。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_29_signal_gain.py

输出
    ``ml_data/experiments/exp_29_signal_gain.json``（不写模型、不联网）。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根与 scripts 加入 sys.path
import argparse
import bisect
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
for path in (str(BASE_DIR), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import event_driven.m1_model as m1  # noqa: E402
import shadow_replay  # noqa: E402
from eval_cross_asset_features import _load_series, load_rows  # noqa: E402
from event_driven.m1_model import EMBARGO_DAYS, _parse_ts, event_level_split, train_m1  # noqa: E402
from event_driven.timing_vol_gate import tech_state_from_klines  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_xasset.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "exp_29_signal_gain.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)

STAT_KEYS = ("stat_strength", "stat_car", "stat_car_t", "stat_history_n", "stat_missing_n")
FUSION_KEYS = ("fusion_score", "fusion_conflict")
TIMING_KEYS = ("tv_momentum_z", "tv_drawdown_20d", "tv_atr_percentile", "tv_atr_pct")
GROUPS: dict[str, tuple[str, ...]] = {
    "stat": STAT_KEYS,
    "fusion": FUSION_KEYS,
    "timing": TIMING_KEYS,
    "all": STAT_KEYS + FUSION_KEYS + TIMING_KEYS,
}
METRIC_KEYS = (
    "brier_m1_raw",
    "brier_m1_cal",
    "brier_base",
    "improvement",
    "edge_vs_base",
    "hit_rate",
    "balanced_acc_test",
    "shadow_allowed",
)

BASE_NAMES = m1.FEATURE_NAMES[
    : len(m1.FEATURE_NAMES) - len(m1.MICRO_FEATURE_NAMES) - len(m1.EVIDENCE_FEATURE_NAMES)
]
MICRO_NAMES = m1.MICRO_FEATURE_NAMES
ORIG_EVIDENCE = m1.EVIDENCE_FEATURE_NAMES
ORIG_FEATURE_NAMES = m1.FEATURE_NAMES


def _patch_feature_names(extra: tuple[str, ...]) -> None:
    """把候选特征临时并进特征清单（实验结束恢复）。"""
    evidence = ORIG_EVIDENCE + tuple(extra)
    m1.EVIDENCE_FEATURE_NAMES = evidence
    m1.FEATURE_NAMES = tuple(BASE_NAMES) + evidence + tuple(MICRO_NAMES)


def _restore_feature_names() -> None:
    m1.EVIDENCE_FEATURE_NAMES = ORIG_EVIDENCE
    m1.FEATURE_NAMES = ORIG_FEATURE_NAMES


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _close_extras(series: list, t0: datetime, window: int = 20) -> dict[str, float]:
    times = [moment for moment, _ in series]
    index = bisect.bisect_right(times, t0) - 1
    if index < window - 1:
        return {"tv_momentum_z": 0.0, "tv_drawdown_20d": 0.0}
    closes = [float(series[i][1]) for i in range(index - window + 1, index + 1)]
    mean = sum(closes) / len(closes)
    variance = sum((value - mean) ** 2 for value in closes) / len(closes)
    std = math.sqrt(variance)
    last = closes[-1]
    return {
        "tv_momentum_z": round((last - mean) / std, 6) if std > 0 else 0.0,
        "tv_drawdown_20d": round(last / max(closes) - 1.0, 6) if max(closes) > 0 else 0.0,
    }


def _atr_extras(bars: list, t0: datetime) -> dict[str, float]:
    moments = [bar[0] for bar in bars]
    index = bisect.bisect_right(moments, t0)
    if index < 40:
        return {"tv_atr_percentile": 0.0, "tv_atr_pct": 0.0}
    klines = [{"h": bar[2], "l": bar[3], "c": bar[4]} for bar in bars[:index]]
    state = tech_state_from_klines(klines)
    if not state:
        return {"tv_atr_percentile": 0.0, "tv_atr_pct": 0.0}
    return {
        "tv_atr_percentile": _to_float(state.get("atr_percentile")),
        "tv_atr_pct": _to_float(state.get("atr_pct")),
    }


def _fusion_extras(matrix: float, stat_score: float, stat_usable: bool) -> dict[str, float]:
    """与 direction_fusion 在 llm=None 时同口径：0.5/0.5 两路，强冲突归零。"""
    if not stat_usable:
        score = matrix
        conflict = 0.0
    elif abs(matrix) >= 0.75 and abs(stat_score) >= 0.75 and matrix * stat_score < 0:
        score = 0.0
        conflict = 1.0
    else:
        score = 0.5 * matrix + 0.5 * stat_score
        conflict = 0.0
    return {"fusion_score": round(score, 6), "fusion_conflict": conflict}


def _stat_extras(stat: dict) -> dict[str, float]:
    missing = stat.get("missing")
    return {
        "stat_strength": abs(_to_float(stat.get("strength"))),
        "stat_car": _to_float(stat.get("car")),
        "stat_car_t": _to_float(stat.get("car_t")),
        "stat_history_n": _to_float(stat.get("history_n")),
        "stat_missing_n": float(len(missing)) if isinstance(missing, (list, tuple)) else 0.0,
    }


def _enrich(rows: list[dict], series_by_bucket: dict) -> tuple[list[dict], dict]:
    bars_by_bucket: dict[str, list] = {}
    for bucket in series_by_bucket:
        leader = shadow_replay.BUCKET_LEADER.get(bucket)
        if not leader:
            continue
        bars = shadow_replay._load_kline_ohlcv(leader)
        if bars:
            bars_by_bucket[bucket] = bars

    enriched: list[dict] = []
    coverage = dict.fromkeys(STAT_KEYS + FUSION_KEYS + TIMING_KEYS, 0)
    for row in rows:
        item = copy.deepcopy(row)
        bucket = str(item.get("asset_class") or "")
        t0 = _parse_ts(item.get("ts"))
        stat = item.get("stat") if isinstance(item.get("stat"), dict) else {}
        extras = _stat_extras(stat)
        extras.update(
            _fusion_extras(
                _to_float(item.get("matrix_score")),
                _to_float(stat.get("score")),
                bool(stat.get("usable")),
            )
        )
        series = series_by_bucket.get(bucket) or []
        extras.update(
            _close_extras(series, t0)
            if (series and t0)
            else {"tv_momentum_z": 0.0, "tv_drawdown_20d": 0.0}
        )
        bars = bars_by_bucket.get(bucket) or []
        extras.update(
            _atr_extras(bars, t0)
            if (bars and t0)
            else {"tv_atr_percentile": 0.0, "tv_atr_pct": 0.0}
        )

        evidence = dict(item.get("evidence_features") or {})
        evidence.update(extras)
        item["evidence_features"] = evidence
        enriched.append(item)
        for key, value in extras.items():
            if abs(float(value)) > 1e-12:
                coverage[key] += 1
    total = len(enriched) or 1
    return enriched, {key: round(count / total, 4) for key, count in coverage.items()}


def _redundancy(rows: list[dict]) -> dict[str, dict]:
    """候选特征与现有 40 维的 Pearson r（用于判断冗余）。"""
    _patch_feature_names(())
    existing = m1.build_feature_rows(rows)
    _restore_feature_names()
    extras = {
        key: [_to_float((row.get("evidence_features") or {}).get(key)) for row in rows]
        for key in GROUPS["all"]
    }
    names = list(ORIG_FEATURE_NAMES)
    out: dict[str, dict] = {}
    for key, values in extras.items():
        best_name, best_r = None, 0.0
        for name in names:
            column = [_to_float(row.get(name)) for row in existing]
            r = _pearson(values, column)
            if abs(r) > abs(best_r):
                best_name, best_r = name, r
        out[key] = {"max_abs_r": round(best_r, 4), "closest": best_name}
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


def _metrics(result: dict) -> dict:
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics") or {}
    out = {key: metrics.get(key) for key in METRIC_KEYS}
    out["balanced_acc_test"] = metrics.get("balanced_accuracy")
    out["shadow_allowed"] = bool((manifest.get("gate") or {}).get("shadow_allowed", False))
    out["trained"] = bool(result.get("trained"))
    return out


def _event_cutoffs(rows: list[dict], fractions: list[float]) -> list[tuple[float, datetime]]:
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


def run(rows: list[dict], fractions: list[float], embargo_days: int, label_horizon: str) -> dict:
    series_by_bucket, _ = _load_series()
    enriched, coverage = _enrich(rows, series_by_bucket)
    redundancy = _redundancy(enriched)
    cutoffs = _event_cutoffs(rows, fractions)

    windows: list[dict] = []
    series: dict[str, dict[str, list]] = {"base": {key: [] for key in METRIC_KEYS}}
    for group in GROUPS:
        series[group] = {key: [] for key in METRIC_KEYS}
    deltas: dict[str, dict[str, list[float]]] = {
        group: {"delta_improvement": [], "delta_brier_cal": []} for group in GROUPS
    }

    for index, (fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in enriched if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        split = event_level_split(window_rows, embargo_days=embargo_days)
        entry: dict[str, Any] = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "events": len(split.get("train", []))
            + len(split.get("valid", []))
            + len(split.get("test", [])),
            "groups": {},
        }
        for group, extra in (("base", ()), *GROUPS.items()):
            _patch_feature_names(extra)
            try:
                result = train_m1(
                    copy.deepcopy(window_rows),
                    model_dir=None,
                    embargo_days=embargo_days,
                    label_horizon=label_horizon,
                )
            finally:
                _restore_feature_names()
            metrics = _metrics(result)
            entry["groups"][group] = metrics
            for key in METRIC_KEYS:
                series[group][key].append(metrics.get(key))
            if group != "base":
                base_imp = entry["groups"]["base"].get("improvement")
                base_cal = entry["groups"]["base"].get("brier_m1_cal")
                if isinstance(base_imp, (int, float)) and isinstance(
                    metrics.get("improvement"), (int, float)
                ):
                    deltas[group]["delta_improvement"].append(metrics["improvement"] - base_imp)
                if isinstance(base_cal, (int, float)) and isinstance(
                    metrics.get("brier_m1_cal"), (int, float)
                ):
                    deltas[group]["delta_brier_cal"].append(base_cal - metrics["brier_m1_cal"])
        windows.append(entry)

    summary: dict[str, Any] = {"base": {key: _summary(series["base"][key]) for key in METRIC_KEYS}}
    for group in GROUPS:
        summary[group] = {key: _summary(series[group][key]) for key in METRIC_KEYS}
        summary[group]["delta_improvement"] = _summary(deltas[group]["delta_improvement"])
        summary[group]["delta_brier_cal"] = _summary(deltas[group]["delta_brier_cal"])
        better = sum(
            1
            for window in windows
            if (window["groups"][group].get("improvement") or -1.0)
            > (window["groups"]["base"].get("improvement") or -1.0)
        )
        summary[group]["better_windows"] = better

    return {
        "dataset": "xasset",
        "label_horizon": label_horizon,
        "embargo_days": embargo_days,
        "base_feature_count": len(ORIG_FEATURE_NAMES),
        "fractions": fractions,
        "candidate_keys": {key: list(value) for key, value in GROUPS.items()},
        "coverage": coverage,
        "redundancy": redundancy,
        "windows": windows,
        "summary": summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 域未入模信号增益消融")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--fractions", default=",".join(str(v) for v in DEFAULT_FRACTIONS))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[exp] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[exp] 样本为空：{path}", file=sys.stderr)
        return 2
    fractions = [float(value) for value in str(args.fractions).split(",") if value.strip()]

    report = run(rows, fractions, args.embargo_days, args.label_horizon)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[exp] rows={len(rows)} groups={list(GROUPS)} → {out}")
    for group in ("stat", "fusion", "timing", "all"):
        item = report["summary"][group]
        print(
            f"  {group:7s} Δimp={item['delta_improvement']['mean']:+.6f} "
            f"Δcal={item['delta_brier_cal']['mean']:+.6f} "
            f"better={item['better_windows']}/{len(report['windows'])} "
            f"hit={item['hit_rate']['mean']:.4f} shadow={item['shadow_allowed']['mean']:.1f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
