#!/usr/bin/env python3
"""M1 模型族对照：同一事件级 walk-forward 口径下比较 Dummy/M0/线性/树模型。

目的：回答「为什么是 LightGBM、是否适合、有没有更好」。只做研究，不写模型、
不改 shadow_allowed，不接 live。

用法：
    python3 scripts/experiments/exp_29_model_zoo.py --horizon 24h
    python3 scripts/experiments/exp_29_model_zoo.py --horizon 4h --folds 4
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.m1_model import (  # noqa: E402
    CATEGORICAL_FEATURES,
    EMBARGO_DAYS,
    FEATURE_NAMES,
    build_feature_rows,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "runtime" / "m1_model_zoo.json"
LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "24h": ("forward_return_24h", "forward_return"),
    "4h": ("forward_return_4h",),
}
CATEGORICAL_SOURCES = ("event_type", "asset_class", "sub_type")


def load_samples(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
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


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _label(row: Mapping[str, Any], horizon: str) -> float | None:
    for key in LABEL_KEYS[horizon]:
        value = row.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    return None


def _vocab(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    rows = list(rows)
    return {
        source: {
            value: index
            for index, value in enumerate(sorted({str(row.get(source) or "") for row in rows}))
        }
        for source in CATEGORICAL_SOURCES
    }


def _matrix(
    rows: Sequence[Mapping[str, Any]], vocab: Mapping[str, Mapping[str, int]]
) -> np.ndarray:
    return np.asarray(
        [[feature[name] for name in FEATURE_NAMES] for feature in build_feature_rows(rows, vocab)],
        dtype=float,
    )


def _labels(rows: Sequence[Mapping[str, Any]], horizon: str) -> np.ndarray:
    return np.asarray([1 if (_label(row, horizon) or 0.0) > 0 else 0 for row in rows], dtype=int)


def _brier(prob: Sequence[float], labels: Sequence[int]) -> float:
    arr_p = np.asarray(prob, dtype=float)
    arr_y = np.asarray(labels, dtype=float)
    return float(np.mean((arr_p - arr_y) ** 2)) if len(arr_y) else float("nan")


def _safe_auc(prob: Sequence[float], labels: Sequence[int]) -> float | None:
    from sklearn.metrics import roc_auc_score  # noqa: PLC0415

    try:
        return float(roc_auc_score(labels, prob))
    except ValueError:
        return None


def _balanced_accuracy(prob: Sequence[float], labels: Sequence[int], threshold: float) -> float:
    arr_p = np.asarray(prob, dtype=float)
    arr_y = np.asarray(labels, dtype=int)
    pred = (arr_p >= threshold).astype(int)
    pos = arr_y == 1
    neg = ~pos
    tpr = float(np.mean(pred[pos] == 1)) if pos.any() else float("nan")
    tnr = float(np.mean(pred[neg] == 0)) if neg.any() else float("nan")
    if math.isnan(tpr) or math.isnan(tnr):
        return float("nan")
    return (tpr + tnr) / 2.0


def _best_threshold(prob: Sequence[float], labels: Sequence[int]) -> float:
    grid = [round(0.20 + 0.02 * step, 2) for step in range(31)]
    scored = [(_balanced_accuracy(prob, labels, t), t) for t in grid]
    scored = [item for item in scored if not math.isnan(item[0])]
    if not scored:
        return 0.5
    return max(scored, key=lambda item: (item[0], -abs(item[1] - 0.5)))[1]


def _calibrate_pair(
    raw_valid: np.ndarray, y_valid: np.ndarray, raw_test: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """在 valid 上拟合等渗校准，同时返回校准后的 valid/test 概率。"""
    if len({int(v) for v in y_valid}) < 2:
        return np.clip(raw_valid, 0.0, 1.0), np.clip(raw_test, 0.0, 1.0)
    from sklearn.isotonic import IsotonicRegression  # noqa: PLC0415

    calibrator = IsotonicRegression(out_of_bounds="clip")
    calibrator.fit(raw_valid, y_valid)
    return (
        np.clip(calibrator.predict(raw_valid), 0.0, 1.0),
        np.clip(calibrator.predict(raw_test), 0.0, 1.0),
    )


def _lgbm_fit_predict(
    x_fit: np.ndarray, y_fit: np.ndarray, x_valid: np.ndarray, x_test: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    import lightgbm as lgb  # noqa: PLC0415

    up = float(y_fit.sum())
    down = float(len(y_fit) - up)
    weight_up = len(y_fit) / (2.0 * up) if up else 1.0
    weight_down = len(y_fit) / (2.0 * down) if down else 1.0
    weights = np.asarray([weight_up if label == 1 else weight_down for label in y_fit])
    categorical_index = [FEATURE_NAMES.index(name) for name in CATEGORICAL_FEATURES]
    params = {
        "objective": "binary",
        "learning_rate": 0.1,
        "num_leaves": 7,
        "min_data_in_leaf": 10,
        "feature_fraction": 0.9,
        "verbose": -1,
        "seed": 42,
        "num_threads": 2,
    }
    booster = lgb.train(
        params,
        lgb.Dataset(x_fit, label=y_fit, weight=weights, categorical_feature=categorical_index),
        num_boost_round=30,
    )
    return booster.predict(x_valid), booster.predict(x_test)


def _extratrees_fit_predict(
    x_fit: np.ndarray, y_fit: np.ndarray, x_valid: np.ndarray, x_test: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    from sklearn.ensemble import ExtraTreesClassifier  # noqa: PLC0415

    model = ExtraTreesClassifier(
        n_estimators=300,
        min_samples_leaf=10,
        max_features="sqrt",
        class_weight="balanced",
        n_jobs=2,
        random_state=42,
    )
    model.fit(x_fit, y_fit)
    return model.predict_proba(x_valid)[:, 1], model.predict_proba(x_test)[:, 1]


def _xgboost_fit_predict(
    x_fit: np.ndarray, y_fit: np.ndarray, x_valid: np.ndarray, x_test: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    from xgboost import XGBClassifier  # noqa: PLC0415

    up = float(y_fit.sum())
    down = float(len(y_fit) - up)
    model = XGBClassifier(
        n_estimators=30,
        max_depth=3,
        learning_rate=0.1,
        subsample=0.9,
        colsample_bytree=0.9,
        reg_lambda=1.0,
        scale_pos_weight=(down / up if up else 1.0),
        eval_metric="logloss",
        n_jobs=2,
        random_state=42,
    )
    model.fit(x_fit, y_fit)
    return model.predict_proba(x_valid)[:, 1], model.predict_proba(x_test)[:, 1]


def _logreg_fit_predict(
    x_fit: np.ndarray, y_fit: np.ndarray, x_valid: np.ndarray, x_test: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    from sklearn.linear_model import LogisticRegression  # noqa: PLC0415
    from sklearn.pipeline import make_pipeline  # noqa: PLC0415
    from sklearn.preprocessing import StandardScaler  # noqa: PLC0415

    model = make_pipeline(
        StandardScaler(),
        LogisticRegression(C=1.0, class_weight="balanced", max_iter=2000, random_state=42),
    )
    model.fit(x_fit, y_fit)
    return model.predict_proba(x_valid)[:, 1], model.predict_proba(x_test)[:, 1]


def _logreg_l1_fit_predict(
    x_fit: np.ndarray, y_fit: np.ndarray, x_valid: np.ndarray, x_test: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    from sklearn.linear_model import LogisticRegression  # noqa: PLC0415
    from sklearn.pipeline import make_pipeline  # noqa: PLC0415
    from sklearn.preprocessing import StandardScaler  # noqa: PLC0415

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
    model.fit(x_fit, y_fit)
    return model.predict_proba(x_valid)[:, 1], model.predict_proba(x_test)[:, 1]


MODELS: dict[
    str, Callable[[np.ndarray, np.ndarray, np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]
] = {
    "logreg_l2": _logreg_fit_predict,
    "logreg_l1": _logreg_l1_fit_predict,
    "lightgbm": _lgbm_fit_predict,
    "extratrees": _extratrees_fit_predict,
    "xgboost": _xgboost_fit_predict,
}


def _event_folds(rows: Sequence[Mapping[str, Any]], folds: int, embargo_days: int) -> list[dict]:
    times: dict[str, datetime] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if event_id and moment is not None:
            times[event_id] = min(times.get(event_id, moment), moment)
    ordered = sorted(times, key=lambda event_id: (times[event_id], event_id))
    total = len(ordered)
    initial = int(total * 0.5)
    block = max(1, (total - initial) // folds)
    gap = timedelta(days=embargo_days)
    result: list[dict] = []
    for index in range(folds):
        train_end = initial + index * block
        test_start = train_end
        test_end = initial + (index + 1) * block if index < folds - 1 else total
        train_ids = ordered[:train_end]
        test_ids = ordered[test_start:test_end]
        if not train_ids or not test_ids:
            continue
        cut = max(1, int(len(train_ids) * 0.85))
        fit_ids = train_ids[:cut]
        valid_ids = [
            event_id for event_id in train_ids[cut:] if times[event_id] >= times[fit_ids[-1]] + gap
        ]
        test_ids = [
            event_id
            for event_id in test_ids
            if times[event_id] >= times[(valid_ids or fit_ids)[-1]] + gap
        ]
        if len(fit_ids) < 50 or len(valid_ids) < 20 or len(test_ids) < 20:
            continue
        result.append(
            {
                "fold": index + 1,
                "fit_ids": set(fit_ids),
                "valid_ids": set(valid_ids),
                "test_ids": set(test_ids),
                "test_start": times[test_ids[0]].isoformat(),
                "test_end": times[test_ids[-1]].isoformat(),
            }
        )
    return result


def _rows_for(rows: Sequence[Mapping[str, Any]], ids: set[str]) -> list[dict]:
    return [row for row in rows if str(row.get("event_id") or "") in ids]


def _pooled_bootstrap(
    pred: np.ndarray, base: np.ndarray, labels: np.ndarray, rounds: int = 1000
) -> dict:
    rng = np.random.default_rng(42)
    diff = (base - labels) ** 2 - (pred - labels) ** 2
    means = np.asarray(
        [diff[rng.integers(0, len(diff), len(diff))].mean() for _ in range(rounds)], dtype=float
    )
    return {
        "brier_diff_vs_base": float(diff.mean()),
        "ci95_low": float(np.percentile(means, 2.5)),
        "ci95_high": float(np.percentile(means, 97.5)),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M1 模型族 walk-forward 对照")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--folds", type=int, default=4)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)

    rows = [
        row for row in load_samples(Path(args.samples)) if _label(row, args.horizon) is not None
    ]
    if not rows:
        print("[ERROR] 无可用样本", file=sys.stderr)
        return 2
    folds = _event_folds(rows, args.folds, EMBARGO_DAYS)
    if not folds:
        print("[ERROR] 事件不足，无法形成 walk-forward 折", file=sys.stderr)
        return 2

    summary: dict[str, dict] = {}
    pooled: dict[str, list] = {}
    for name in ["dummy", "m0", *MODELS]:
        summary[name] = {"brier": [], "edge": [], "auc": [], "hit": [], "balanced": []}
        pooled[name] = []
    fold_details: list[dict] = []

    for fold in folds:
        fit_rows = _rows_for(rows, fold["fit_ids"])
        valid_rows = _rows_for(rows, fold["valid_ids"])
        test_rows = _rows_for(rows, fold["test_ids"])
        vocab = _vocab(fit_rows)
        x_fit = _matrix(fit_rows, vocab)
        x_valid = _matrix(valid_rows, vocab)
        x_test = _matrix(test_rows, vocab)
        y_fit = _labels(fit_rows, args.horizon)
        y_valid = _labels(valid_rows, args.horizon)
        y_test = _labels(test_rows, args.horizon)
        # 常数基准率必须用训练期估计，不能偷看 test 的类别比例；
        # 否则 dummy 变成 oracle 基准，模型对照会失真。
        base_rate = float(y_fit.mean())
        base_brier = base_rate * (1.0 - base_rate)
        base_prob = np.full(len(y_test), base_rate)
        test_base_rate = float(y_test.mean())
        m0_prob = np.asarray(
            [(float(row.get("matrix_score") or 0.0) + 1.0) / 2.0 for row in test_rows]
        )
        detail = {
            "fold": fold["fold"],
            "n_fit": len(fit_rows),
            "n_valid": len(valid_rows),
            "n_test": len(test_rows),
            "test_start": fold["test_start"],
            "test_end": fold["test_end"],
            "train_base_rate": round(base_rate, 4),
            "test_base_rate": round(test_base_rate, 4),
            "models": {},
        }
        predictions: dict[str, np.ndarray] = {
            "dummy": base_prob,
            "m0": np.clip(m0_prob, 0.0, 1.0),
        }
        thresholds: dict[str, float] = {"dummy": 0.5, "m0": 0.5}
        for name, fit_predict in MODELS.items():
            raw_valid, raw_test = fit_predict(x_fit, y_fit, x_valid, x_test)
            calibrated_valid, calibrated_test = _calibrate_pair(raw_valid, y_valid, raw_test)
            predictions[name] = calibrated_test
            thresholds[name] = _best_threshold(calibrated_valid, y_valid)
        for name, prob in predictions.items():
            threshold = thresholds[name]
            hit = float(np.mean((prob >= threshold).astype(int) == y_test))
            balanced = _balanced_accuracy(prob, y_test, threshold)
            brier = _brier(prob, y_test)
            auc = _safe_auc(prob, y_test)
            summary[name]["brier"].append(brier)
            summary[name]["edge"].append((base_brier - brier) / base_brier if base_brier else 0.0)
            summary[name]["hit"].append(hit)
            summary[name]["balanced"].append(balanced)
            if auc is not None:
                summary[name]["auc"].append(auc)
            pooled[name].append((prob, base_prob, y_test))
            detail["models"][name] = {
                "brier": round(brier, 5),
                "edge_vs_base": round((base_brier - brier) / base_brier, 4) if base_brier else None,
                "auc": round(auc, 4) if auc is not None else None,
                "hit": round(hit, 4),
                "balanced_acc": round(balanced, 4),
            }
        fold_details.append(detail)

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples": str(args.samples),
        "horizon": args.horizon,
        "folds": len(folds),
        "embargo_days": EMBARGO_DAYS,
        "summary": {},
        "fold_details": fold_details,
    }
    for name, values in summary.items():
        prob = np.concatenate([item[0] for item in pooled[name]])
        base = np.concatenate([item[1] for item in pooled[name]])
        labels = np.concatenate([item[2] for item in pooled[name]])
        output["summary"][name] = {
            "brier_mean": round(float(np.mean(values["brier"])), 5),
            "edge_vs_base_mean": round(float(np.mean(values["edge"])), 4),
            "auc_mean": round(float(np.mean(values["auc"])), 4) if values["auc"] else None,
            "hit_mean": round(float(np.mean(values["hit"])), 4),
            "balanced_acc_mean": round(float(np.mean(values["balanced"])), 4),
            "pooled_n": int(len(labels)),
            **_pooled_bootstrap(prob, base, labels),
        }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")

    order = sorted(output["summary"], key=lambda name: output["summary"][name]["brier_mean"])
    print(f"horizon={args.horizon} folds={len(folds)} samples={args.samples}")
    print(
        f"{'model':<12}{'brier':>9}{'edge':>9}{'auc':>8}{'hit':>8}{'bal':>8}{'Δbase':>9}{'CI95':>18}"
    )
    for name in order:
        item = output["summary"][name]
        auc = f"{item['auc_mean']:.4f}" if item["auc_mean"] is not None else "n/a"
        print(
            f"{name:<12}{item['brier_mean']:>9.5f}{item['edge_vs_base_mean']:>9.2%}"
            f"{auc:>8}{item['hit_mean']:>8.2%}{item['balanced_acc_mean']:>8.2%}"
            f"{item['brier_diff_vs_base']:>9.5f}"
            f"{('[' + format(item['ci95_low'], '.4f') + ',' + format(item['ci95_high'], '.4f') + ']'):>18}"
        )
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
