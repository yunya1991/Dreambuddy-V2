#!/usr/bin/env python3
"""evaluate_fusion_veto_edge — 离线验证「否决边际」口径。

口径：``edge = max(0, 1 - 2 × 分组命中率)``；命中率越低，信号方向越不可靠，
反向开仓的历史占优越大。按时间切分做 walk-forward：前 70% 训练分组边际，
后 30% 评估拦截效果。

通过条件（--strict 时作为退出码）：
    n_veto >= min_veto_n 且 precision >= min_precision 且 mean_blocked_pnl > 0
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven.case_outcomes import NEUTRAL_BAND  # noqa: E402
from event_driven.forecast_calibration import walk_forward_predictions  # noqa: E402

DEFAULT_RUNTIME = BASE_DIR / "runtime"
DEFAULT_OUT = DEFAULT_RUNTIME / "event_fusion_veto_edge_eval.json"
SCHEMA_VERSION = "event_fusion_veto_edge_eval.v1"
LABELS = ("up", "down", "neutral")
CALIBRATION_PLAN = {
    "window": {"start": "2000-01-01T00:00:00Z", "end": "2100-01-01T00:00:00Z"},
    "embargo_trading_days": 60,
    "outcome_horizon_trading_days": 60,
}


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
    scored = []
    for name in LABELS:
        try:
            scored.append((name, float(probabilities.get(name) or 0.0)))
        except (TypeError, ValueError):
            scored.append((name, 0.0))
    label, confidence = max(scored, key=lambda item: item[1])
    return None if confidence <= 0 else label


def _actual(case: Mapping[str, Any], horizon: str) -> tuple[str, float] | None:
    outcome = case.get("outcome") if isinstance(case.get("outcome"), Mapping) else {}
    try:
        car = float(outcome.get(f"car_{horizon}"))
    except (TypeError, ValueError):
        return None
    if abs(car) < NEUTRAL_BAND:
        return "neutral", car
    return ("up" if car > 0 else "down"), car


def _samples(cases: list[dict[str, Any]], horizon: str) -> list[dict[str, Any]]:
    """与校准脚本同口径：case 自带预测优先，缺失时 walk-forward 重建。"""
    prepared: list[tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]]] = []
    missing: list[dict[str, Any]] = []
    for case in cases:
        prediction = case.get("prediction") if isinstance(case.get("prediction"), Mapping) else {}
        if isinstance(prediction.get("direction_prob"), Mapping):
            outcome = case.get("outcome") if isinstance(case.get("outcome"), Mapping) else {}
            prepared.append((case, prediction, outcome))
        else:
            missing.append(case)
    for record in walk_forward_predictions(missing, eval_plan=CALIBRATION_PLAN):
        prepared.append(
            (
                record,
                {"direction_prob": record.get("direction_prob")},
                {"car_20d": (record.get("actuals") or {}).get("20d")},
            )
        )

    rows = []
    for source, prediction, outcome in prepared:
        actual = _actual({"outcome": outcome}, horizon)
        predicted = _label(prediction.get("direction_prob"))
        if predicted is None or actual is None:
            continue
        rows.append(
            {
                "phase": str(source.get("phase") or "pre"),
                "event_type": str(source.get("event_type") or ""),
                "bucket": str(source.get("bucket") or ""),
                "release_at": str(source.get("release_at") or ""),
                "predicted": predicted,
                "actual": actual[0],
                "car": actual[1],
            }
        )
    return rows


def build(
    *,
    cases_path: str | Path,
    horizon: str = "20d",
    min_group_n: int = 30,
    edge_threshold: float = 0.05,
    train_ratio: float = 0.7,
    min_veto_n: int = 30,
    min_precision: float = 0.55,
) -> dict[str, Any]:
    samples = _samples(_load_jsonl(Path(cases_path)), horizon)
    samples = [row for row in samples if row["event_type"] and row["bucket"]]
    samples.sort(key=lambda row: row["release_at"])
    cut = int(len(samples) * train_ratio)
    train, test = samples[:cut], samples[cut:]

    stats: dict[tuple[str, str, str], dict[str, int]] = {}
    for row in train:
        key = (row["phase"], row["event_type"], row["bucket"])
        entry = stats.setdefault(key, {"n": 0, "hits": 0})
        entry["n"] += 1
        entry["hits"] += 1 if row["predicted"] == row["actual"] else 0

    edges: dict[tuple[str, str, str], float] = {}
    for key, entry in stats.items():
        if entry["n"] < min_group_n:
            continue
        hit_rate = (entry["hits"] + 1) / (entry["n"] + 2)
        edges[key] = max(0.0, 1.0 - 2.0 * hit_rate)

    vetoed = []
    for row in test:
        key = (row["phase"], row["event_type"], row["bucket"])
        edge = edges.get(key)
        if edge is None or edge < edge_threshold:
            continue
        if row["predicted"] not in ("up", "down"):
            continue
        sign = 1.0 if row["predicted"] == "up" else -1.0
        vetoed.append(
            {
                "key": key,
                "edge": edge,
                "blocked_pnl": -sign * row["car"],
                "correct": (-sign * row["car"]) > 0,
            }
        )

    n_veto = len(vetoed)
    precision = (sum(1 for row in vetoed if row["correct"]) / n_veto) if n_veto else 0.0
    mean_pnl = (sum(row["blocked_pnl"] for row in vetoed) / n_veto) if n_veto else 0.0
    passed = n_veto >= min_veto_n and precision >= min_precision and mean_pnl > 0

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "horizon": horizon,
        "min_group_n": min_group_n,
        "edge_threshold": edge_threshold,
        "samples": {"train": len(train), "test": len(test)},
        "groups_scored": len(edges),
        "edges": [
            {"phase": key[0], "event_type": key[1], "bucket": key[2], "edge": round(edge, 6)}
            for key, edge in sorted(edges.items())
        ],
        "veto": {
            "n": n_veto,
            "precision": round(precision, 6),
            "mean_blocked_pnl": round(mean_pnl, 6),
        },
        "criteria": {"min_veto_n": min_veto_n, "min_precision": min_precision},
        "passed": passed,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线验证融合否决边际")
    parser.add_argument("--cases", default=str(DEFAULT_RUNTIME / "event_cases.jsonl"))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--horizon", choices=("1d", "5d", "20d", "60d"), default="20d")
    parser.add_argument("--min-group-n", type=int, default=30)
    parser.add_argument("--edge-threshold", type=float, default=0.05)
    parser.add_argument("--min-veto-n", type=int, default=30)
    parser.add_argument("--min-precision", type=float, default=0.55)
    parser.add_argument("--strict", action="store_true", help="未通过时返回 1")
    args = parser.parse_args(argv)

    report = build(
        cases_path=args.cases,
        horizon=args.horizon,
        min_group_n=args.min_group_n,
        edge_threshold=args.edge_threshold,
        min_veto_n=args.min_veto_n,
        min_precision=args.min_precision,
    )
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
                "groups_scored": report["groups_scored"],
                "veto": report["veto"],
                "out": str(target),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if (report["passed"] or not args.strict) else 1


if __name__ == "__main__":
    sys.exit(main())
