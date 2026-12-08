#!/usr/bin/env python3
"""build_challenger_walk_forward — C1 挑战者严格 as-of walk-forward 预测。

逐目标事件滚动：用目标之前且过 embargo 的全部历史（跨组池化）训练方向头 + 区间头，
预测该目标，写入 runtime/challenger_walk_forward.jsonl。同一 release_at 的目标共享
已拟合模型（训练历史相同）。训练失败/样本不足标 degraded 不中断。
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven import event_case_store as store  # noqa: E402
from event_driven.challenger_direction import PooledElasticNetDirection  # noqa: E402
from event_driven.challenger_features import build_feature_matrix, prediction_frame  # noqa: E402
from event_driven.challenger_quantile import QuantileIntervalHead  # noqa: E402
from event_driven.forecast_calibration import (  # noqa: E402
    EVAL_PLAN,
    LABELS,
    embargoed_history,
    matrix_baseline_direction_prob,
)

DEFAULT_OUTPUT = BASE_DIR / "runtime" / "challenger_walk_forward.jsonl"


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )


def _event_id(case: Mapping[str, Any]) -> str:
    eid = case.get("event_id")
    if eid:
        return str(eid)
    return f"{case.get('event_type')}:{case.get('release_at')}"


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(path)  # 原子覆盖：幂等


def build(
    *,
    cases_path: str | Path = store.DEFAULT_PATH,
    output_path: str | Path = DEFAULT_OUTPUT,
    eval_plan: Mapping[str, Any] = EVAL_PLAN,
    min_pooled_n: int = 20,
    dry_run: bool = False,
) -> dict[str, Any]:
    cases = store.load_cases(cases_path)
    start = _parse_dt(eval_plan["window"]["start"])
    end = _parse_dt(eval_plan["window"]["end"])
    ordered = sorted(cases, key=lambda c: str(c.get("release_at") or ""))
    model_cache: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    for target in ordered:
        outcome = target.get("outcome") or {}
        if outcome.get("label") not in LABELS or outcome.get("car_20d") is None:
            continue
        release = _parse_dt(target.get("release_at"))
        if release is None or start is None or end is None:
            continue
        if not (start <= release < end):
            continue
        release_key = release.date().isoformat()
        cached = model_cache.get(release_key)
        degraded: list[str] = []
        direction_prob: dict[str, float] | None = None
        predicted_label: str | None = None
        quantiles: dict[str, dict[str, float]] | None = None
        n_training = 0
        if cached is None:
            try:
                mat = build_feature_matrix(cases, release, eval_plan=eval_plan)
                n_training = len(mat["X"])
                if n_training < min_pooled_n:
                    degraded.append(f"low_pooled_n:{n_training}")
                    model_cache[release_key] = {"skipped": True, "n_training": n_training}
                else:
                    direction = PooledElasticNetDirection(random_state=42).select_and_fit(
                        mat["X"], mat["y_dir"]
                    )
                    interval = QuantileIntervalHead(random_state=42).fit(mat["X"], mat["y_returns"])
                    cached = {
                        "mat": mat,
                        "direction": direction,
                        "interval": interval,
                        "n_training": n_training,
                    }
                    model_cache[release_key] = cached
            except Exception as exc:  # noqa: BLE001 — fail-open：单事件失败不中断全量 run
                degraded.append(f"model_error:{type(exc).__name__}:{exc}")
                model_cache[release_key] = {"skipped": True, "n_training": 0}
                cached = model_cache[release_key]
        else:
            n_training = cached.get("n_training", 0)
            if cached.get("skipped"):
                degraded.append(f"low_pooled_n:{n_training}")
        cached = model_cache[release_key]  # 统一从缓存取，避免 low_pooled_n 分支局部变量未回写
        if not cached.get("skipped") and cached.get("direction") is not None:
            try:
                mat = cached["mat"]
                X_pred = prediction_frame(target, mat["vocab"], mat["columns"], mat["medians"])
                direction_prob = cached["direction"].predict_proba_dict(X_pred)
                predicted_label = (
                    max(direction_prob, key=direction_prob.get) if direction_prob else None
                )
                quantiles = cached["interval"].predict(X_pred)
            except Exception as exc:  # noqa: BLE001
                degraded.append(f"predict_error:{type(exc).__name__}:{exc}")
                direction_prob, predicted_label, quantiles = None, None, None
        # matrix baseline（同组历史频率），供三方比较
        same_group = [
            c
            for c in ordered
            if c.get("event_type") == target.get("event_type")
            and c.get("bucket") == target.get("bucket")
        ]
        matrix_history = embargoed_history(same_group, release)
        matrix_prob = matrix_baseline_direction_prob(target, matrix_history)
        rows.append(
            {
                "case_id": target.get("case_id"),
                "event_id": _event_id(target),
                "event_type": target.get("event_type"),
                "bucket": target.get("bucket"),
                "release_at": target.get("release_at"),
                "as_of": release.isoformat(),
                "actual_label": outcome.get("label"),
                "predicted_label": predicted_label,
                "direction_prob": direction_prob,
                "quantiles": quantiles,
                "matrix_direction_prob": matrix_prob,
                "actuals": {f"{h}d": outcome.get(f"car_{h}d") for h in (1, 5, 20, 60)},
                "features": copy.deepcopy(target.get("features") or {}),
                "n_training": n_training,
                "degraded": degraded,
            }
        )
    if not dry_run:
        _write_jsonl(Path(output_path), rows)
    return {
        "predictions": len(rows),
        "with_direction": sum(1 for r in rows if r["direction_prob"] is not None),
        "degraded_rows": sum(1 for r in rows if r["degraded"]),
        "output": str(output_path),
        "dry_run": dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="C1 挑战者 walk-forward 预测")
    parser.add_argument("--cases", default=str(store.DEFAULT_PATH))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--min-pooled-n", type=int, default=20)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    stats = build(
        cases_path=args.cases,
        output_path=args.output,
        min_pooled_n=args.min_pooled_n,
        dry_run=args.dry_run,
    )
    print(json.dumps({"ok": True, **stats}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
