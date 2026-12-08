#!/usr/bin/env python3
"""backfill_case_outcomes — M1 2.3.1：为 event_cases.jsonl 回写结果（CAR/MFE/MAE/label）。

只读 19 DAL 价格序列；T0 与特征侧完全一致（avail = ts+1d <= release_at）。
幂等：同一价格数据下重复执行产物一致；不改写 features/prediction。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
from bisect import bisect_right
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven import event_case_store as store  # noqa: E402
from event_driven.case_features import PriceFeatureComputer  # noqa: E402
from event_driven.case_outcomes import compute_outcome  # noqa: E402


def _build_module() -> Any:
    path = BASE_DIR / "scripts" / "build_event_cases.py"
    spec = importlib.util.spec_from_file_location("build_event_cases", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def backfill(
    *, db_path: str | Path, cases_path: str | Path, dry_run: bool = False
) -> dict[str, Any]:
    builder = _build_module()
    cases = store.load_cases(cases_path)

    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        cache: dict[tuple[str, str], PriceFeatureComputer] = {}
        computers: dict[str, PriceFeatureComputer] = {}
        for bucket, key in builder.BUCKET_SOURCES.items():
            if key not in cache:
                cache[key] = PriceFeatureComputer(builder._load_db_rows(conn, *key))
            computers[bucket] = cache[key]
    finally:
        conn.close()

    labels: Counter[str] = Counter()
    degraded_stats: Counter[str] = Counter()
    filled = 0
    t0_mismatch = 0
    for case in cases:
        computer = computers.get(str(case["bucket"]))
        if computer is None:
            continue
        release = datetime.fromisoformat(str(case["release_at"]).replace("Z", "+00:00"))
        t0 = bisect_right(computer.avail, release) - 1
        if t0 < 0:
            continue
        if computer.times[t0].date().isoformat() != (case.get("meta") or {}).get("features_as_of"):
            t0_mismatch += 1
            continue
        outcome, degraded = compute_outcome(computer.closes, t0)
        if outcome is None:
            continue
        case["outcome"] = outcome
        filled += 1
        labels[str(outcome.get("label"))] += 1
        degraded_stats.update(degraded)
        meta = case.setdefault("meta", {})
        pending = set(meta.get("degraded") or [])
        pending.discard("outcome_pending")
        pending.update(degraded)
        meta["degraded"] = sorted(pending)

    violations = store.check_no_future(cases)
    if not dry_run and not violations:
        store.write_cases(cases_path, cases)
    return {
        "cases": len(cases),
        "outcomes_filled": filled,
        "labels": dict(labels),
        "t0_mismatch": t0_mismatch,
        "degraded": dict(degraded_stats),
        "future_violations": violations,
        "dry_run": dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    builder = _build_module()
    parser = argparse.ArgumentParser(description="M1 结果回写（CAR/MFE/MAE/label）")
    parser.add_argument("--db", default=str(builder.DEFAULT_DB))
    parser.add_argument("--cases", default=str(store.DEFAULT_PATH))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    stats = backfill(db_path=args.db, cases_path=args.cases, dry_run=args.dry_run)
    print(
        json.dumps(
            {"ok": not stats["future_violations"] and stats["t0_mismatch"] == 0, **stats},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if not stats["future_violations"] else 1


if __name__ == "__main__":
    sys.exit(main())
