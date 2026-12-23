"""r2_alt_labels — 换标签单元 / 换周期的探索性诊断（SPEC-29 §7.8）。

只做三件事，且都**只读**：

1. ``event_median_rows``：把逐资产行聚成**事件级**行（1 行/事件，``bucket="event"``），
   标签用跨资产收益的**中位数**——跨资产同号率只有 9.85%，逐资产口径把事件级信号
   稀释成了资产特异噪声。
2. ``remap_horizon``：把指定周期的前瞻收益搬到 ``forward_return_24h`` 键上，使
   ``r2_semantic`` 的既有管线（切分/死区/校准/指标）可以原样复用，不新造第二套。
3. ``compare_variants``：V0(24h 行级，基准) / V1(事件级中位数) / V2(4h) 的三变体对照，
   每窗给 acc、训练段多数基线、AUC、双腿命中、以及**事件级净收益 t**（扣成本）。

**性质是探索性诊断，不是准入**（SPEC §7.8）：本模块不写 ``gate``、不改 R2 结论；
判据只在 ``verdict_hint`` 里给「是否值得另开预注册」的提示。
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .m1_model import EMBARGO_DAYS, event_level_split
from .r2_semantic import (
    _signed_stats,
    build_label_rows,
    directional_metrics,
    fit_asset_models,
    predict_p_up,
)
from .three_ring import _window_fractions, _window_slices

__all__ = [
    "ALT_VARIANTS",
    "compare_variants",
    "event_median_rows",
    "remap_horizon",
]

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "experiments" / "event_samples_1400d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "config" / "r2_alt_labels.json"
EVENT_BUCKET = "event"
ALT_VARIANTS: tuple[str, ...] = ("V0_row_24h", "V1_event_median_24h", "V2_row_4h")

_HORIZON_KEYS: dict[str, str] = {
    "24h": "forward_return_24h",
    "4h": "forward_return_4h",
}


def remap_horizon(rows: Iterable[Mapping[str, Any]], horizon: str) -> list[dict[str, Any]]:
    """把 ``horizon`` 的前瞻收益搬到 ``forward_return_24h`` 键，复用既有管线；缺值行剔除。"""
    key = _HORIZON_KEYS[horizon]
    out: list[dict[str, Any]] = []
    for row in rows:
        value = row.get(key)
        if value is None:
            continue
        out.append({**row, "forward_return_24h": value})
    return out


def event_median_rows(
    rows: Iterable[Mapping[str, Any]], horizon: str = "24h"
) -> list[dict[str, Any]]:
    """逐资产行 → 事件级行（1 行/事件），``forward_return_24h`` 取该事件跨资产收益中位数。"""
    key = _HORIZON_KEYS[horizon]
    grouped: dict[str, dict[str, Any]] = {}
    values: dict[str, list[float]] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        value = row.get(key)
        if not event_id or value is None:
            continue
        values.setdefault(event_id, []).append(float(value))
        current = grouped.get(event_id)
        moment = str(row.get("ts") or "")
        if current is None or moment < str(current.get("ts") or ""):
            grouped[event_id] = {**row, "ts": moment or row.get("ts")}
    out: list[dict[str, Any]] = []
    for event_id, row in grouped.items():
        out.append(
            {
                **row,
                "event_id": event_id,
                "asset_class": EVENT_BUCKET,
                "forward_return_24h": statistics.median(values[event_id]),
                "_n_assets": len(values[event_id]),
            }
        )
    return out


def _majority_by_bucket(label_rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, list[int]] = {}
    for row in label_rows:
        if int(row["y"]) == 0:
            continue
        pair = counts.setdefault(str(row["bucket"]), [0, 0])
        pair[0 if int(row["y"]) > 0 else 1] += 1
    return {bucket: (1 if pair[0] >= pair[1] else -1) for bucket, pair in counts.items()}


def _evaluate(rows: Sequence[Mapping[str, Any]], close_cost: float) -> dict[str, Any]:
    """逐窗：训练段拟合 → test 段预测；同时算 acc 基线与事件级净收益 t。"""
    by_window: list[dict[str, Any]] = []
    for window in _window_slices(rows, _window_fractions(4)):
        split = event_level_split(window["rows"], embargo_days=EMBARGO_DAYS)
        train_rows, test_rows = list(split["train"]), list(split["test"])
        fitted = fit_asset_models(train_rows)
        thresholds = fitted["thresholds"]
        probability = predict_p_up(fitted, test_rows)
        labeled = build_label_rows(test_rows, thresholds)
        metrics = directional_metrics(probability, labeled)
        if not metrics.get("accuracy"):
            continue
        majority = _majority_by_bucket(build_label_rows(train_rows, thresholds))
        base_hits = [
            (majority.get(str(row["bucket"]), 1) * int(row["y"]) > 0)
            for row in labeled
            if int(row["y"]) != 0
        ]
        pairs = [
            (
                str(row["event_id"]),
                (1 if float(prob) > 0.5 else -1) * float(row["ret"]),
            )
            for prob, row in zip(probability, labeled, strict=False)
            if int(row["y"]) != 0 and row.get("ret") is not None
        ]
        by_window.append(
            {
                "window": window["window"],
                "n_test": metrics.get("n"),
                "accuracy": metrics["accuracy"],
                "baseline": round(sum(base_hits) / len(base_hits), 6) if base_hits else None,
                "auc": metrics.get("auc"),
                "long_hit": metrics.get("long_hit"),
                "short_hit": metrics.get("short_hit"),
                "signed": _signed_stats(pairs, close_cost),
            }
        )
    if not by_window:
        return {"trained": False, "by_window": []}
    accuracies = [float(row["accuracy"]) for row in by_window]
    baselines = [float(row["baseline"]) for row in by_window if row["baseline"] is not None]
    aucs = [float(row["auc"]) for row in by_window if row["auc"]]
    nets = [float(row["signed"]["net_bps"]) for row in by_window if row["signed"]["net_bps"]]
    t_values = [float(row["signed"]["t_net"]) for row in by_window if row["signed"]["t_net"]]
    mean_acc = statistics.fmean(accuracies)
    mean_base = statistics.fmean(baselines) if baselines else None
    delta = (mean_acc - mean_base) * 100.0 if mean_base is not None else None
    windows_positive = sum(
        1 for row in by_window if row["baseline"] is not None and row["accuracy"] > row["baseline"]
    )
    mean_auc = statistics.fmean(aucs) if aucs else None
    mean_net = statistics.fmean(nets) if nets else None
    mean_t = statistics.fmean(t_values) if t_values else None
    promising = bool(
        delta is not None
        and delta >= 1.5
        and mean_auc is not None
        and mean_auc >= 0.53
        and windows_positive >= 3
        and mean_t is not None
        and mean_t > 1.5
    )
    return {
        "trained": True,
        "by_window": by_window,
        "summary": {
            "mean_accuracy": round(mean_acc, 6),
            "mean_baseline": None if mean_base is None else round(mean_base, 6),
            "delta_pp": None if delta is None else round(delta, 4),
            "windows_positive": windows_positive,
            "n_windows": len(by_window),
            "mean_auc": None if mean_auc is None else round(mean_auc, 4),
            "mean_net_bps": None if mean_net is None else round(mean_net, 4),
            "mean_t_net": None if mean_t is None else round(mean_t, 4),
            "promising": promising,
        },
    }


def compare_variants(
    rows: Sequence[Mapping[str, Any]],
    *,
    close_cost: float = 0.001,
    variants: Sequence[str] = ALT_VARIANTS,
) -> dict[str, Any]:
    """V0(行级 24h) / V1(事件级中位数) / V2(4h) 三变体对照；只读、不落盘、不写 gate。"""
    prepared: dict[str, list[dict[str, Any]]] = {
        "V0_row_24h": remap_horizon(rows, "24h"),
        "V1_event_median_24h": event_median_rows(rows, "24h"),
        "V2_row_4h": remap_horizon(rows, "4h"),
    }
    result: dict[str, Any] = {
        "schema": "r2_alt_labels.v1",
        "close_cost": close_cost,
        "note": "探索性诊断（SPEC §7.8），不改 R2 结论、不写 gate",
        "variants": {},
    }
    for name in variants:
        data = prepared[name]
        block = _evaluate(data, close_cost)
        block["n_rows"] = len(data)
        result["variants"][name] = block
    return result


def load_rows(path: Path = DEFAULT_SAMPLES) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if text:
                rows.append(json.loads(text))
    rows.sort(key=lambda row: str(row.get("ts") or ""))
    return rows
