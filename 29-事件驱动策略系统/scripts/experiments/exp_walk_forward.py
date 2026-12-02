#!/usr/bin/env python3
"""离线实验：7 维跨资产特征在 4 个扩张窗口上的稳健性（walk-forward）。

目的
    单次 70/15/15 切分显示校准 Brier 0.3044→0.2753、命中率 45.8%→52.1%，
    本脚本用 4 个扩张窗口（expanding walk-forward）确认增益不是单次切分偶然。

做法
    * 样本：``ml_data/event_samples_365d_ev_micro.jsonl``（若行内尚无 ev_x_*，
      复用 ``scripts/eval_cross_asset_features.py`` 的 enrich 逻辑补 7 维跨资产特征，
      只读该脚本、不修改）；
    * 窗口：按事件时间排序后取前缀 55% / 70% / 85% / 100% 四个扩张窗口；
    * 每窗口交给 ``train_m1`` 做 70/15/15（valid 校准、test 约 15%），
      embargo 5 天由 ``event_level_split`` 保证；测试段严格在训练段之后；
    * 每窗口对比「基线（无跨资产，33 个有效维）」vs「+7 维跨资产（40 维）」；
    * 汇总 Brier(raw/cal)、improvement、hit_rate、edge_vs_base、shadow_allowed
      的均值 / 总体标准差与逐窗口结果。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_walk_forward.py
    python3 scripts/experiments/exp_walk_forward.py --fractions 0.55,0.70,0.85,1.0

输出
    ``29-事件驱动策略系统/ml_data/experiments/walk_forward.json``（不写模型、不联网）。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根加入 sys.path 才能导入 event_driven
import argparse
import copy
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.m1_model import (  # noqa: E402
    EMBARGO_DAYS,
    FEATURE_NAMES,
    _parse_ts,
    event_level_split,
    train_m1,
)
from scripts.eval_cross_asset_features import (  # noqa: E402
    CROSS_KEYS,
    _load_series,
    enrich,
    load_rows,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "walk_forward.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
METRIC_KEYS = (
    "brier_m0",
    "brier_m1_raw",
    "brier_m1_cal",
    "brier_base",
    "improvement",
    "edge_vs_base",
    "hit_rate",
    "balanced_acc_test",
    "shadow_allowed",
)
# 基线行不含跨资产键 → 7 列恒 0，有效信息维 = 40 - 7 = 33。
BASELINE_INFORMATIVE_DIMS = len(FEATURE_NAMES) - len(CROSS_KEYS)


def _metrics(result: dict) -> dict:
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics") or {}
    out = {key: metrics.get(key) for key in METRIC_KEYS}
    out["balanced_acc_test"] = metrics.get("balanced_accuracy")
    out["trained"] = bool(result.get("trained"))
    out["reason"] = result.get("reason")
    gate = manifest.get("gate") or {}
    out["shadow_allowed"] = bool(gate.get("shadow_allowed", False))
    out["feature_count"] = len(manifest.get("feature_names") or FEATURE_NAMES)
    out["n_events"] = manifest.get("n_events")
    out["n_samples"] = manifest.get("n_samples")
    return out


def _event_ids_by_time(rows: list[dict]) -> list[str]:
    times: dict[str, datetime] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if not event_id or moment is None:
            continue
        current = times.get(event_id)
        if current is None or moment < current:
            times[event_id] = moment
    return sorted(times, key=lambda event_id: (times[event_id], event_id))


def _window_rows(rows: list[dict], cutoff_ts: datetime) -> list[dict]:
    return [row for row in rows if (_parse_ts(row.get("ts")) or cutoff_ts) <= cutoff_ts]


def _split_dates(split: dict) -> dict:
    def _fmt(value: Any) -> str | None:
        return value.date().isoformat() if isinstance(value, datetime) else None

    gap_days = None
    if split.get("train_last_ts") and split.get("test_first_ts"):
        gap_days = (split["test_first_ts"] - split["train_last_ts"]).total_seconds() / 86400.0
    return {
        "train_last": _fmt(split.get("train_last_ts")),
        "valid_first": _fmt(split.get("valid_first_ts")),
        "valid_last": _fmt(split.get("valid_last_ts")),
        "test_first": _fmt(split.get("test_first_ts")),
        "train_to_test_gap_days": round(gap_days, 2) if gap_days is not None else None,
        "n_train": len(split.get("train") or []),
        "n_valid": len(split.get("valid") or []),
        "n_test": len(split.get("test") or []),
    }


def _summary(values: list[float | None]) -> dict:
    clean = [float(value) for value in values if isinstance(value, (int, float))]
    if not clean:
        return {"mean": None, "std": None, "n": 0}
    return {
        "mean": round(statistics.fmean(clean), 6),
        "std": round(statistics.pstdev(clean), 6) if len(clean) > 1 else 0.0,
        "n": len(clean),
    }


def run(
    rows: list[dict],
    enriched: list[dict],
    fractions: list[float],
    embargo_days: int,
    label_horizon: str,
) -> dict:
    event_ids = _event_ids_by_time(rows)
    total_events = len(event_ids)
    event_ts = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if event_id and moment is not None:
            current = event_ts.get(event_id)
            if current is None or moment < current:
                event_ts[event_id] = moment

    windows: list[dict] = []
    baseline_series: dict[str, list] = {key: [] for key in METRIC_KEYS}
    candidate_series: dict[str, list] = {key: [] for key in METRIC_KEYS}
    delta_improvement: list[float] = []
    delta_brier_cal: list[float] = []

    for index, fraction in enumerate(fractions, start=1):
        cutoff_idx = min(total_events, max(1, int(round(total_events * fraction))))
        cutoff_ts = event_ts[event_ids[cutoff_idx - 1]]

        base_window = _window_rows(rows, cutoff_ts)
        cand_window = _window_rows(enriched, cutoff_ts)

        base_result = train_m1(
            copy.deepcopy(base_window),
            model_dir=None,
            embargo_days=embargo_days,
            label_horizon=label_horizon,
        )
        cand_result = train_m1(
            copy.deepcopy(cand_window),
            model_dir=None,
            embargo_days=embargo_days,
            label_horizon=label_horizon,
        )
        base_metrics = _metrics(base_result)
        cand_metrics = _metrics(cand_result)

        split = event_level_split(base_window, embargo_days=embargo_days)
        split_info = _split_dates(split)

        for key in METRIC_KEYS:
            base_value = base_metrics.get(key)
            cand_value = cand_metrics.get(key)
            if isinstance(base_value, (int, float)):
                baseline_series[key].append(float(base_value))
            else:
                baseline_series[key].append(None)
            if isinstance(cand_value, (int, float)):
                candidate_series[key].append(float(cand_value))
            else:
                candidate_series[key].append(None)

        delta_imp = None
        if isinstance(base_metrics.get("improvement"), (int, float)) and isinstance(
            cand_metrics.get("improvement"), (int, float)
        ):
            delta_imp = float(cand_metrics["improvement"]) - float(base_metrics["improvement"])
            delta_improvement.append(delta_imp)
        delta_cal = None
        if isinstance(base_metrics.get("brier_m1_cal"), (int, float)) and isinstance(
            cand_metrics.get("brier_m1_cal"), (int, float)
        ):
            delta_cal = float(base_metrics["brier_m1_cal"]) - float(cand_metrics["brier_m1_cal"])
            delta_brier_cal.append(delta_cal)

        windows.append(
            {
                "window": index,
                "fraction": round(float(fraction), 4),
                "cutoff_ts": cutoff_ts.isoformat(),
                "events": cutoff_idx,
                "rows": len(base_window),
                "split": split_info,
                "baseline": base_metrics,
                "candidate": cand_metrics,
                "delta_improvement": None if delta_imp is None else round(delta_imp, 6),
                "delta_brier_cal": None if delta_cal is None else round(delta_cal, 6),
                "candidate_better_brier": None if delta_cal is None else delta_cal > 0,
            }
        )

    summary = {
        "baseline": {key: _summary(baseline_series[key]) for key in METRIC_KEYS},
        "candidate": {key: _summary(candidate_series[key]) for key in METRIC_KEYS},
        "delta_improvement": _summary(delta_improvement),
        "delta_brier_cal": _summary(delta_brier_cal),
    }
    trained_windows = [
        window
        for window in windows
        if window["baseline"]["trained"] and window["candidate"]["trained"]
    ]
    wins_brier = sum(1 for window in trained_windows if window["candidate_better_brier"])
    wins_improvement = sum(
        1 for window in trained_windows if (window["delta_improvement"] or 0.0) > 0.0
    )
    summary["stability"] = {
        "n_windows": len(windows),
        "n_trained_windows": len(trained_windows),
        "brier_cal_better_windows": wins_brier,
        "improvement_better_windows": wins_improvement,
        "gain_stable": bool(
            trained_windows
            and wins_brier == len(trained_windows)
            and wins_improvement == len(trained_windows)
        ),
    }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "label_horizon": label_horizon,
        "embargo_days": embargo_days,
        "n_features_total": len(FEATURE_NAMES),
        "baseline_informative_dims": BASELINE_INFORMATIVE_DIMS,
        "candidate_informative_dims": len(FEATURE_NAMES),
        "cross_keys": list(CROSS_KEYS),
        "fractions": [round(float(value), 4) for value in fractions],
        "windows": windows,
        "summary": summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="7 维跨资产特征 4 窗口 walk-forward 稳健性实验")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument(
        "--fractions",
        default=",".join(str(value) for value in DEFAULT_FRACTIONS),
        help="逗号分隔的扩张窗口前缀比例",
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
    rows.sort(key=lambda row: str(row.get("ts") or ""))

    fractions = [float(value) for value in args.fractions.split(",") if value.strip()]

    # 行内若尚无 ev_x_*（全 0），复用 eval 脚本 enrich 补 7 维跨资产特征。
    sample_ev = rows[0].get("evidence_features") or {}
    has_cross = all(key in sample_ev for key in CROSS_KEYS) and any(
        abs(float((row.get("evidence_features") or {}).get(key) or 0.0)) > 1e-12
        for row in rows[:50]
        for key in CROSS_KEYS
    )
    series_by_bucket, missing = _load_series()
    from event_driven.evidence_features import EvidenceFeatureBuilder  # noqa: PLC0415

    builder = EvidenceFeatureBuilder(series_by_bucket)
    if has_cross:
        enriched = [copy.deepcopy(row) for row in rows]
        coverage = {"reused_existing": True}
    else:
        print("[walk_forward] 行内缺少跨资产特征，开始 enrich ...", file=sys.stderr)
        enriched, coverage = enrich(rows, builder)
        coverage["reused_existing"] = False
    coverage["missing_price_buckets"] = sorted(missing)
    coverage["cross_keys"] = list(CROSS_KEYS)

    payload = run(rows, enriched, fractions, args.embargo_days, args.label_horizon)
    payload = {
        "samples": str(path),
        "rows": len(rows),
        "events": len({str(row.get("event_id") or "") for row in rows}),
        **payload,
        "coverage": coverage,
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload["summary"], ensure_ascii=False, indent=2))
    print(f"[walk_forward] 输出：{out}")
    return 0 if payload["summary"]["stability"]["n_trained_windows"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
