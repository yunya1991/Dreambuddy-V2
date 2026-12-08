#!/usr/bin/env python3
"""build_cycle_regime — M2 日频四象限、转移矩阵与案例 regime 回填。

只读 19 DAL；产物留在 29 runtime。相同输入与 as_of 下重复执行 SHA1 不变。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE_DIR.parent
sys.path.insert(0, str(BASE_DIR))

from event_driven import event_case_store as store  # noqa: E402
from event_driven.cycle_regime import backfill_case_regimes, build_cycle_regime  # noqa: E402

DEFAULT_DB = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_REGIME = BASE_DIR / "runtime" / "cycle_regime.jsonl"
DEFAULT_SUMMARY = BASE_DIR / "runtime" / "cycle_regime_summary.json"


def _case_builder() -> Any:
    path = BASE_DIR / "scripts" / "build_event_cases.py"
    spec = importlib.util.spec_from_file_location("build_event_cases", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(path)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def build(
    *,
    db_path: str | Path = DEFAULT_DB,
    cases_path: str | Path = store.DEFAULT_PATH,
    regime_path: str | Path = DEFAULT_REGIME,
    summary_path: str | Path = DEFAULT_SUMMARY,
    start: str = "2015-01-01",
    as_of: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    moment = as_of or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    start_day = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    end_day = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    dates = [start_day + timedelta(days=i) for i in range((end_day - start_day).days + 1)]
    if not dates:
        raise ValueError("empty_regime_window")

    builder = _case_builder()
    import sqlite3

    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        indpro = builder._load_db_rows(conn, "INDPRO", "value")
        cpi = builder._load_db_rows(conn, "CPIAUCSL", "value")
        icsa = builder._load_db_rows(conn, "ICSA", "value")
    finally:
        conn.close()
    result = build_cycle_regime(indpro=indpro, cpi=cpi, icsa=icsa, dates=dates)
    daily = result["daily"]

    cases = store.load_cases(cases_path)
    backfilled = backfill_case_regimes(cases, daily)
    violations = store.check_no_future(backfilled)
    invalid = [case.get("case_id") for case in backfilled if store.validate_case(case)]
    degraded = Counter(reason for row in daily for reason in row.get("degraded") or [])
    regime_counts = Counter(str(row.get("quadrant") or "unknown") for row in daily)
    summary = {
        "schema_version": "1.0",
        "as_of": moment.isoformat(),
        "start": dates[0].date().isoformat(),
        "end": dates[-1].date().isoformat(),
        "daily_rows": len(daily),
        "regime_counts": dict(sorted(regime_counts.items())),
        "degraded": dict(sorted(degraded.items())),
        "transitions": result["transitions"],
    }
    if not dry_run and not violations and not invalid:
        _write_jsonl(Path(regime_path), daily)
        _write_json(Path(summary_path), summary)
        store.write_cases(cases_path, backfilled)
    return {
        **summary,
        "regime_path": str(regime_path),
        "summary_path": str(summary_path),
        "cases_path": str(cases_path),
        "cases_backfilled": sum(1 for case in backfilled if case.get("regime") is not None),
        "future_violations": violations,
        "invalid_cases": invalid[:5],
        "dry_run": dry_run,
        "written": not dry_run and not violations and not invalid,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M2 四象限 regime 与案例回填")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--cases", default=str(store.DEFAULT_PATH))
    parser.add_argument("--regime-out", default=str(DEFAULT_REGIME))
    parser.add_argument("--summary-out", default=str(DEFAULT_SUMMARY))
    parser.add_argument("--start", default="2015-01-01")
    parser.add_argument("--as-of", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    as_of = datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of else None
    stats = build(
        db_path=args.db,
        cases_path=args.cases,
        regime_path=args.regime_out,
        summary_path=args.summary_out,
        start=args.start,
        as_of=as_of,
        dry_run=args.dry_run,
    )
    ok = not stats["future_violations"] and not stats["invalid_cases"]
    print(json.dumps({"ok": ok, **stats}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
