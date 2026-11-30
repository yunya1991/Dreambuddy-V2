#!/usr/bin/env python3
"""evaluate_m1 — M1 模型预测准确率独立验证（SPEC-29 §5.7）。

与训练同一口径复现「按事件时间 70/15/15 + embargo」切分，用落盘模型对**留出集**
（默认 test）推理，输出命中率/准确率、Brier、AUC、混淆矩阵、校准分箱与分桶
表现，并与 ``model_manifest.json`` 记录值做一致性比对。

用法：
    python3 scripts/evaluate_m1.py --horizon 24h
    python3 scripts/evaluate_m1.py --horizon 4h --split test
    python3 scripts/evaluate_m1.py --out runtime/m1_eval_24h.json

只读：不训练、不改模型、不写生产状态（除显式 --out）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.m1_model import (  # noqa: E402
    EMBARGO_DAYS,
    FEATURE_NAMES,
    build_feature_rows,
    event_level_split,
    load_m1,
    predict_matrix,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev.jsonl"
DEFAULT_MODEL_DIRS: dict[str, Path] = {"24h": BASE_DIR / "models", "4h": BASE_DIR / "models_4h"}
LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "24h": ("forward_return_24h", "forward_return"),
    "4h": ("forward_return_4h",),
}


def load_samples(path: Path) -> list[dict]:
    rows: list[dict] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def _label(row: Mapping[str, Any], horizon: str) -> float | None:
    for key in LABEL_KEYS.get(horizon, LABEL_KEYS["24h"]):
        value = row.get(key)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    return None


def _labels(rows: Sequence[Mapping[str, Any]], horizon: str) -> list[int]:
    return [1 if (_label(row, horizon) or 0.0) > 0 else 0 for row in rows]


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _brier(probs: Sequence[float], labels: Sequence[int]) -> float:
    pairs = list(zip(probs, labels, strict=False))
    return _mean([(p - label) ** 2 for p, label in pairs])


def _accuracy(probs: Sequence[float], labels: Sequence[int], threshold: float = 0.5) -> float:
    pairs = list(zip(probs, labels, strict=False))
    return _mean([1.0 if (p >= threshold) == (label == 1) else 0.0 for p, label in pairs])


def _auc(probs: Sequence[float], labels: Sequence[int]) -> float | None:
    """秩和法 AUC（对并列概率取平均秩）。标签单一类别时返回 None。"""
    pairs = sorted(zip(probs, labels, strict=False), key=lambda item: item[0])
    n = len(pairs)
    n_pos = sum(1 for _, label in pairs if label == 1)
    n_neg = n - n_pos
    if n_pos == 0 or n_neg == 0:
        return None
    ranks = [0.0] * n
    index = 0
    while index < n:
        end = index
        while end + 1 < n and pairs[end + 1][0] == pairs[index][0]:
            end += 1
        avg_rank = (index + 1 + end + 1) / 2.0
        for pos in range(index, end + 1):
            ranks[pos] = avg_rank
        index = end + 1
    rank_pos = sum(ranks[pos] for pos in range(n) if pairs[pos][1] == 1)
    return (rank_pos - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def _confusion(
    probs: Sequence[float], labels: Sequence[int], threshold: float = 0.5
) -> dict[str, Any]:
    tp = fp = tn = fn = 0
    for p, label in zip(probs, labels, strict=False):
        predicted_up = p >= threshold
        if predicted_up and label == 1:
            tp += 1
        elif predicted_up and label == 0:
            fp += 1
        elif not predicted_up and label == 1:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    return {
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": round(precision, 4) if precision is not None else None,
        "recall": round(recall, 4) if recall is not None else None,
    }


def _reliability(
    probs: Sequence[float], labels: Sequence[int], bins: int = 10
) -> list[dict[str, Any]]:
    """校准分箱：每箱样本数、平均预测概率、实际上涨率（理想二者接近）。"""
    acc = [
        {"lo": round(i / bins, 2), "hi": round((i + 1) / bins, 2), "_n": 0, "_p": 0.0, "_up": 0}
        for i in range(bins)
    ]
    for p, label in zip(probs, labels, strict=False):
        idx = min(bins - 1, max(0, int(p * bins)))
        acc[idx]["_n"] += 1
        acc[idx]["_p"] += p
        acc[idx]["_up"] += 1 if label == 1 else 0
    out: list[dict[str, Any]] = []
    for item in acc:
        n = item.pop("_n")
        p_sum = item.pop("_p")
        up = item.pop("_up")
        item["n"] = n
        item["avg_p"] = round(p_sum / n, 4) if n else None
        item["up_rate"] = round(up / n, 4) if n else None
        out.append(item)
    return out


def _group_metrics(
    rows: Sequence[Mapping[str, Any]],
    probs: Sequence[float],
    labels: Sequence[int],
    key: str,
    threshold: float = 0.5,
) -> dict[str, dict[str, Any]]:
    buckets: dict[str, dict[str, list]] = {}
    for row, p, label in zip(rows, probs, labels, strict=False):
        name = str(row.get(key) or "")
        bucket = buckets.setdefault(name, {"p": [], "y": []})
        bucket["p"].append(p)
        bucket["y"].append(label)
    return {
        name: {
            "n": len(item["p"]),
            "accuracy": round(_accuracy(item["p"], item["y"], threshold), 4),
            "brier": round(_brier(item["p"], item["y"]), 6),
            "up_rate": round(_mean([float(y) for y in item["y"]]), 4),
        }
        for name, item in sorted(buckets.items())
    }


def evaluate_subset(
    rows: Sequence[Mapping[str, Any]],
    result: Mapping[str, Any],
    *,
    horizon: str,
    threshold: float = 0.5,
) -> dict[str, Any]:
    if not rows:
        return {"n": 0}
    features = build_feature_rows(rows, result.get("vocab"))
    probs = predict_matrix(result, features)
    labels = _labels(rows, horizon)
    m0 = [(_to_float(row.get("matrix_score")) + 1.0) / 2.0 for row in rows]
    brier = _brier(probs, labels)
    brier_m0 = _brier(m0, labels)
    base_rate = _mean([float(label) for label in labels])
    brier_base = base_rate * (1.0 - base_rate)
    return {
        "n": len(rows),
        "up_rate": round(base_rate, 4),
        "accuracy": round(_accuracy(probs, labels, threshold), 4),
        "auc": (round(auc, 4) if (auc := _auc(probs, labels)) is not None else None),
        "brier": round(brier, 6),
        "brier_m0": round(brier_m0, 6),
        "brier_base": round(brier_base, 6),
        "improvement_vs_m0": round((brier_m0 - brier) / brier_m0, 4) if brier_m0 else None,
        "edge_vs_base": round((brier_base - brier) / brier_base, 4) if brier_base else None,
        "confusion": _confusion(probs, labels, threshold),
        "reliability": _reliability(probs, labels),
        "per_bucket": _group_metrics(rows, probs, labels, "asset_class", threshold),
        "per_event_type": _group_metrics(rows, probs, labels, "event_type", threshold),
    }


def _to_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def evaluate(
    samples: Iterable[Mapping[str, Any]],
    result: Mapping[str, Any],
    *,
    horizon: str,
    embargo_days: int = EMBARGO_DAYS,
    threshold: float = 0.5,
) -> dict[str, Any]:
    """按训练同口径切分并评估 train/valid/test 三段。"""
    keys = LABEL_KEYS.get(horizon, LABEL_KEYS["24h"])
    rows = [
        row
        for row in samples or []
        if isinstance(row, Mapping) and any(row.get(key) is not None for key in keys)
    ]
    split = event_level_split(rows, embargo_days=embargo_days)
    manifest = result.get("manifest") or {}
    manifest_metrics = manifest.get("metrics") or {}
    report = {
        "label_horizon": horizon,
        "manifest_hash": manifest.get("manifest_hash"),
        "feature_n": len(FEATURE_NAMES),
        "embargo_days": embargo_days,
        "threshold": threshold,
        "splits": {
            name: evaluate_subset(split[name], result, horizon=horizon, threshold=threshold)
            for name in ("train", "valid", "test")
        },
    }
    test = report["splits"]["test"]
    report["manifest_check"] = {
        "manifest_hit_rate": manifest_metrics.get("hit_rate"),
        "computed_accuracy": test.get("accuracy"),
        "delta_hit_rate": (
            round((test.get("accuracy") or 0.0) - float(manifest_metrics.get("hit_rate") or 0.0), 4)
            if manifest_metrics.get("hit_rate") is not None
            else None
        ),
        "manifest_brier_cal": manifest_metrics.get("brier_m1_cal"),
        "computed_brier": test.get("brier"),
        "consistent": (
            manifest_metrics.get("hit_rate") is not None
            and abs((test.get("accuracy") or 0.0) - float(manifest_metrics["hit_rate"])) <= 0.01
        ),
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 M1 预测准确率独立验证")
    parser.add_argument("--horizon", default="24h", choices=["24h", "4h"])
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--model-dir", default=None)
    parser.add_argument("--threshold", type=float, default=None, help="判定阈值（缺省取 manifest）")
    parser.add_argument("--out", default=None, help="可选：完整报告 JSON 输出路径")
    args = parser.parse_args(argv)

    samples_path = Path(args.samples)
    if not samples_path.is_file():
        print(f"[ERROR] 样本缺失：{samples_path}", file=sys.stderr)
        return 2
    model_dir = Path(args.model_dir) if args.model_dir else DEFAULT_MODEL_DIRS[args.horizon]
    result = load_m1(model_dir)
    if result is None:
        print(f"[ERROR] 模型不可加载：{model_dir}", file=sys.stderr)
        return 2

    if args.threshold is not None:
        threshold = args.threshold
    else:
        manifest = result.get("manifest") or {}
        metrics = manifest.get("metrics") or {}
        gate = manifest.get("gate") or {}
        threshold = float(
            metrics.get("decision_threshold") or gate.get("decision_threshold") or 0.5
        )

    samples = load_samples(samples_path)
    report = evaluate(samples, result, horizon=args.horizon, threshold=threshold)
    report["samples"] = str(samples_path)
    report["model_dir"] = str(model_dir)

    test = report["splits"]["test"]
    print(
        json.dumps(
            {
                "horizon": args.horizon,
                "samples": str(samples_path),
                "n_test": test.get("n"),
                "accuracy": test.get("accuracy"),
                "auc": test.get("auc"),
                "brier": test.get("brier"),
                "brier_base": test.get("brier_base"),
                "edge_vs_base": test.get("edge_vs_base"),
                "improvement_vs_m0": test.get("improvement_vs_m0"),
                "confusion": test.get("confusion"),
                "manifest_check": report["manifest_check"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[saved] {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
