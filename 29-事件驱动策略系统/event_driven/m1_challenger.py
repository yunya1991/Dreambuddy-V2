"""m1_challenger — 固定挑战者 logreg_l1（只在 valid 比较，test 只记一次）。

口径与 M1 训练一致：事件时间 70/15/15 + embargo；类别权重平衡；等渗校准；
阈值在 valid 上选。挑战者**永不写模型、永不参与晋升**，只作为预注册对照，
避免每月换模型族的临时决策。
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping, Sequence

from .m1_model import EMBARGO_DAYS, FEATURE_NAMES, build_feature_rows, event_level_split

__all__ = ["CHALLENGER_NAME", "evaluate_logreg_challenger"]

CHALLENGER_NAME = "logreg_l1"
_CATEGORICAL_SOURCES = ("event_type", "asset_class", "sub_type")
_LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "24h": ("forward_return_24h", "forward_return"),
    "4h": ("forward_return_4h",),
}


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _label(row: Mapping[str, Any], horizon: str) -> float | None:
    for key in _LABEL_KEYS.get(horizon, _LABEL_KEYS["24h"]):
        if row.get(key) is not None:
            return _to_float(row.get(key))
    return None


def _labels(rows: Sequence[Mapping[str, Any]], horizon: str) -> list[int]:
    return [1 if (_label(row, horizon) or 0.0) > 0 else 0 for row in rows]


def _vocab(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    rows = list(rows)
    return {
        source: {
            value: index
            for index, value in enumerate(sorted({str(row.get(source) or "") for row in rows}))
        }
        for source in _CATEGORICAL_SOURCES
    }


def _brier(probabilities: Sequence[float], labels: Sequence[int]) -> float:
    pairs = list(zip(probabilities, labels, strict=False))
    return float(sum((p - y) ** 2 for p, y in pairs) / len(pairs)) if pairs else 0.0


def _auc(probabilities: Sequence[float], labels: Sequence[int]) -> float | None:
    from sklearn.metrics import roc_auc_score  # noqa: PLC0415

    try:
        return float(roc_auc_score(labels, probabilities))
    except ValueError:
        return None


def _balanced_accuracy(
    probabilities: Sequence[float], labels: Sequence[int], threshold: float
) -> float:
    tp = tn = fp = fn = 0
    for probability, label in zip(probabilities, labels, strict=False):
        predicted = 1 if probability >= threshold else 0
        if predicted and label:
            tp += 1
        elif predicted and not label:
            fp += 1
        elif not predicted and label:
            fn += 1
        else:
            tn += 1
    tpr = tp / (tp + fn) if (tp + fn) else float("nan")
    tnr = tn / (tn + fp) if (tn + fp) else float("nan")
    if math.isnan(tpr) or math.isnan(tnr):
        return float("nan")
    return (tpr + tnr) / 2.0


def _best_threshold(probabilities: Sequence[float], labels: Sequence[int]) -> float:
    grid = [round(0.20 + 0.02 * step, 2) for step in range(31)]
    scored = [(_balanced_accuracy(probabilities, labels, item), item) for item in grid]
    scored = [pair for pair in scored if not math.isnan(pair[0])]
    if not scored:
        return 0.5
    return max(scored, key=lambda pair: (pair[0], -abs(pair[1] - 0.5)))[1]


def _metrics(
    probabilities: Sequence[float],
    labels: Sequence[int],
    threshold: float,
    *,
    base_probability: float,
) -> dict[str, Any]:
    brier = _brier(probabilities, labels)
    brier_base = base_probability * (1.0 - base_probability)
    hit = (
        sum(
            1.0
            for probability, label in zip(probabilities, labels, strict=False)
            if (probability >= threshold) == (label == 1)
        )
        / len(labels)
        if labels
        else 0.0
    )
    auc = _auc(probabilities, labels)
    return {
        "n": len(labels),
        "brier": round(brier, 6),
        "brier_base": round(brier_base, 6),
        "edge_vs_base": round((brier_base - brier) / brier_base, 4) if brier_base else None,
        "auc": round(auc, 4) if auc is not None else None,
        "hit_rate": round(hit, 4),
        "balanced_accuracy": round(_balanced_accuracy(probabilities, labels, threshold), 4),
    }


def evaluate_logreg_challenger(
    samples: Iterable[Mapping[str, Any]],
    *,
    horizon: str = "24h",
    embargo_days: int = EMBARGO_DAYS,
) -> dict[str, Any]:
    """训练 logreg_l1 挑战者并返回 valid/test 指标；不落盘任何模型。"""
    rows = [
        row
        for row in samples or []
        if isinstance(row, Mapping) and _label(row, horizon) is not None
    ]
    if len(rows) < 100:
        return {
            "model": CHALLENGER_NAME,
            "trained": False,
            "reason": f"insufficient_samples:{len(rows)}",
        }
    split = event_level_split(rows, embargo_days=embargo_days)
    train_rows = split["train"]
    valid_rows = split["valid"]
    test_rows = split["test"]
    if not train_rows or not valid_rows or not test_rows:
        return {
            "model": CHALLENGER_NAME,
            "trained": False,
            "reason": "empty_split",
        }

    from sklearn.isotonic import IsotonicRegression  # noqa: PLC0415
    from sklearn.linear_model import LogisticRegression  # noqa: PLC0415
    from sklearn.pipeline import make_pipeline  # noqa: PLC0415
    from sklearn.preprocessing import StandardScaler  # noqa: PLC0415

    vocab = _vocab(train_rows)
    x_train = [
        [row[name] for name in FEATURE_NAMES] for row in build_feature_rows(train_rows, vocab)
    ]
    x_valid = [
        [row[name] for name in FEATURE_NAMES] for row in build_feature_rows(valid_rows, vocab)
    ]
    x_test = [[row[name] for name in FEATURE_NAMES] for row in build_feature_rows(test_rows, vocab)]
    y_train = _labels(train_rows, horizon)
    y_valid = _labels(valid_rows, horizon)
    y_test = _labels(test_rows, horizon)
    if len(set(y_train)) < 2 or len(set(y_valid)) < 2:
        return {
            "model": CHALLENGER_NAME,
            "trained": False,
            "reason": "single_class_train_or_valid",
        }

    model = make_pipeline(
        StandardScaler(),
        LogisticRegression(
            penalty="l1",
            solver="liblinear",
            C=0.2,
            class_weight="balanced",
            max_iter=2000,
            random_state=42,
        ),
    )
    model.fit(x_train, y_train)
    raw_valid = [float(value) for value in model.predict_proba(x_valid)[:, 1]]
    raw_test = [float(value) for value in model.predict_proba(x_test)[:, 1]]

    calibrator = IsotonicRegression(out_of_bounds="clip")
    calibrator.fit(raw_valid, y_valid)
    valid_prob = [float(value) for value in calibrator.predict(raw_valid)]
    test_prob = [float(value) for value in calibrator.predict(raw_test)]
    threshold = _best_threshold(valid_prob, y_valid)
    train_base = sum(y_train) / len(y_train)

    return {
        "model": CHALLENGER_NAME,
        "trained": True,
        "params": {"penalty": "l1", "C": 0.2, "class_weight": "balanced"},
        "n_train": len(train_rows),
        "n_valid": len(valid_rows),
        "n_test": len(test_rows),
        "threshold": threshold,
        "train_base_rate": round(train_base, 4),
        "metrics_valid": _metrics(valid_prob, y_valid, threshold, base_probability=train_base),
        "metrics_test": _metrics(test_prob, y_test, threshold, base_probability=train_base),
    }
