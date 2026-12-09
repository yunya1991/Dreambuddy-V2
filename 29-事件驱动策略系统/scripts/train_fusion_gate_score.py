#!/usr/bin/env python3
"""train_fusion_gate_score — 用多特征重建融合门禁分数并做时间外回测。

特征：方向置信度 / 概率边际 / surprise_z / PM 隐含 bps / phase / 方向。
目标：``P(预测方向错误)``，作为 gate_score；分数越高越应否决该方向。
模型：标准化 + L2 逻辑回归（纯 numpy，梯度下降），无外部训练依赖。

回测与 ``evaluate_fusion_veto_edge`` 同口径：前 70% 训练、后 30% 评估，
通过条件 ``n>=30 且 拦截方向正确率>=0.55 且 平均避免亏损>0``。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import numpy as np

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven.case_outcomes import NEUTRAL_BAND  # noqa: E402
from event_driven.forecast_calibration import walk_forward_predictions  # noqa: E402

DEFAULT_RUNTIME = BASE_DIR / "runtime"
DEFAULT_OUT = DEFAULT_RUNTIME / "event_fusion_gate_score_eval.json"
SCHEMA_VERSION = "event_fusion_gate_score_eval.v1"
CALIBRATION_PLAN = {
    "window": {"start": "2000-01-01T00:00:00Z", "end": "2100-01-01T00:00:00Z"},
    "embargo_trading_days": 60,
    "outcome_horizon_trading_days": 60,
}
THRESHOLDS = (0.50, 0.55, 0.60, 0.65, 0.70)


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _label(probabilities: Any) -> str | None:
    if not isinstance(probabilities, Mapping):
        return None
    best, confidence = None, 0.0
    for name in ("up", "down", "neutral"):
        try:
            value = float(probabilities.get(name) or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if value > confidence:
            best, confidence = name, value
    return best


def _actual(case: Mapping[str, Any], horizon: str) -> tuple[str, float] | None:
    outcome = case.get("outcome") if isinstance(case.get("outcome"), Mapping) else {}
    try:
        car = float(outcome.get(f"car_{horizon}"))
    except (TypeError, ValueError):
        return None
    if abs(car) < NEUTRAL_BAND:
        return "neutral", car
    return ("up" if car > 0 else "down"), car


def _number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _dataset(cases: list[dict[str, Any]], horizon: str) -> list[dict[str, Any]]:
    missing = []
    for case in cases:
        prediction = case.get("prediction") if isinstance(case.get("prediction"), Mapping) else {}
        if not isinstance(prediction.get("direction_prob"), Mapping):
            missing.append(case)
    rebuilt = {
        (str(row.get("event_type")), str(row.get("bucket")), str(row.get("release_at"))): row
        for row in walk_forward_predictions(missing, eval_plan=CALIBRATION_PLAN)
    }

    rows = []
    for case in cases:
        prediction = case.get("prediction") if isinstance(case.get("prediction"), Mapping) else {}
        probs = prediction.get("direction_prob")
        if not isinstance(probs, Mapping):
            record = rebuilt.get(
                (
                    str(case.get("event_type")),
                    str(case.get("bucket")),
                    str(case.get("release_at")),
                )
            )
            probs = (record or {}).get("direction_prob")
        predicted = _label(probs)
        actual = _actual(case, horizon)
        if predicted not in ("up", "down") or actual is None or actual[0] == "neutral":
            continue
        values = sorted(
            (_number(probs.get(name), 0.0) for name in ("up", "down", "neutral")), reverse=True
        )
        surprise = _number(case.get("surprise_z"), 0.0)
        pm_bps = _number(case.get("pm_implied_bps"), 0.0)
        rows.append(
            {
                "release_at": str(case.get("release_at") or ""),
                "predicted": predicted,
                "wrong": 1.0 if actual[0] != predicted else 0.0,
                "car": actual[1],
                "features": [
                    values[0],
                    values[0] - values[1],
                    max(min(surprise, 3.0), -3.0) / 3.0,
                    max(min(pm_bps, 100.0), -100.0) / 100.0,
                    1.0 if str(case.get("phase") or "pre") == "pre" else 0.0,
                    1.0 if predicted == "up" else 0.0,
                ],
            }
        )
    rows.sort(key=lambda row: row["release_at"])
    return rows


def _fit_logistic(
    x: np.ndarray, y: np.ndarray, *, epochs: int = 600, lr: float = 0.15
) -> np.ndarray:
    mean, std = x.mean(axis=0), x.std(axis=0)
    std[std == 0] = 1.0
    z = (x - mean) / std
    z = np.hstack([np.ones((len(z), 1)), z])
    weights = np.zeros(z.shape[1])
    for _ in range(epochs):
        prob = 1.0 / (1.0 + np.exp(-np.clip(z @ weights, -30, 30)))
        gradient = z.T @ (prob - y) / len(y) + 0.01 * weights
        weights -= lr * gradient
    return weights, mean, std


def _predict(weights, mean, std, x: np.ndarray) -> np.ndarray:
    z = (x - mean) / std
    z = np.hstack([np.ones((len(z), 1)), z])
    return 1.0 / (1.0 + np.exp(-np.clip(z @ weights, -30, 30)))


def build(
    *,
    cases_path: str | Path,
    horizon: str = "20d",
    train_ratio: float = 0.7,
    min_veto_n: int = 30,
    min_precision: float = 0.55,
) -> dict[str, Any]:
    rows = _dataset(_load_jsonl(Path(cases_path)), horizon)
    cut = int(len(rows) * train_ratio)
    train, test = rows[:cut], rows[cut:]
    if not train or not test:
        return {
            "schema_version": SCHEMA_VERSION,
            "passed": False,
            "reason": "insufficient_samples",
            "samples": {"train": len(train), "test": len(test)},
        }

    weights, mean, std = _fit_logistic(
        np.asarray([row["features"] for row in train], dtype=float),
        np.asarray([row["wrong"] for row in train], dtype=float),
    )
    scores = _predict(
        weights, mean, std, np.asarray([row["features"] for row in test], dtype=float)
    )

    grid = []
    for threshold in THRESHOLDS:
        picked = [row for row, score in zip(test, scores, strict=False) if score >= threshold]
        pnl = [(-1.0 if row["predicted"] == "up" else 1.0) * row["car"] for row in picked]
        n = len(pnl)
        precision = (sum(1 for value in pnl if value > 0) / n) if n else 0.0
        grid.append(
            {
                "threshold": threshold,
                "n": n,
                "precision": round(precision, 6),
                "mean_blocked_pnl": round(sum(pnl) / n, 6) if n else 0.0,
                "passed": n >= min_veto_n
                and precision >= min_precision
                and (sum(pnl) / n if n else 0.0) > 0,
            }
        )
    best = max(grid, key=lambda row: (row["passed"], row["precision"], row["n"]))
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "horizon": horizon,
        "features": [
            "prob_max",
            "prob_margin",
            "surprise_z_norm",
            "pm_bps_norm",
            "phase_pre",
            "dir_up",
        ],
        "weights": [round(float(value), 6) for value in weights],
        "samples": {"train": len(train), "test": len(test)},
        "base_rate_wrong": round(sum(row["wrong"] for row in train) / len(train), 6),
        "grid": grid,
        "best": best,
        "passed": bool(best["passed"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重建融合门禁分数并做时间外回测")
    parser.add_argument("--cases", default=str(DEFAULT_RUNTIME / "event_cases.jsonl"))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--horizon", choices=("1d", "5d", "20d", "60d"), default="20d")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    report = build(cases_path=args.cases, horizon=args.horizon)
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    print(
        json.dumps(
            {
                "ok": True,
                "passed": report["passed"],
                "samples": report["samples"],
                "base_rate_wrong": report.get("base_rate_wrong"),
                "best": report.get("best"),
                "grid": report.get("grid"),
                "out": str(target),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if (report["passed"] or not args.strict) else 1


if __name__ == "__main__":
    sys.exit(main())
