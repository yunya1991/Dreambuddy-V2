#!/usr/bin/env python3
"""build_cycle_forecasts — M2 当前事件×资产桶的类比预测与周期先验。

只读 19 DAL 与 29 runtime；不为预测目标改写 event_cases。每类 P0 事件仅取
as_of 之后最近一期，特征使用 as_of 当时已闭合数据，目标 phase=pre。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE_DIR.parent
sys.path.insert(0, str(BASE_DIR))

from event_driven import event_case_store as store  # noqa: E402
from event_driven.analog_forecast import analog_sensitivity, cycle_prior  # noqa: E402
from event_driven.case_features import DailySeries, PriceFeatureComputer  # noqa: E402

DEFAULT_DB = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_REGIME = BASE_DIR / "runtime" / "cycle_regime.jsonl"
DEFAULT_SUMMARY = BASE_DIR / "runtime" / "cycle_regime_summary.json"
DEFAULT_OUT = BASE_DIR / "runtime" / "cycle_forecasts.json"


def _case_builder() -> Any:
    path = BASE_DIR / "scripts" / "build_event_cases.py"
    spec = importlib.util.spec_from_file_location("build_event_cases", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _upcoming_events(conn: sqlite3.Connection, as_of: datetime) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT event_id, event_time, event_type, subtype, title, source "
        "FROM mm_events WHERE event_type IN ('cpi','nfp','fomc') AND event_time > ? "
        "ORDER BY event_time",
        (int(as_of.timestamp()),),
    ).fetchall()
    seen = set()
    events = []
    for event_id, event_time, event_type, subtype, title, source in rows:
        if event_type in seen:
            continue
        seen.add(event_type)
        events.append(
            {
                "event_id": str(event_id),
                "event_type": str(event_type),
                "event_subtype": str(subtype or "") or None,
                "release_at": datetime.fromtimestamp(int(event_time), tz=timezone.utc).isoformat(),
                "title": str(title or ""),
                "source": str(source or ""),
            }
        )
    return events


def _current_regime(path: str | Path, as_of: datetime) -> dict[str, Any] | None:
    rows = [
        row
        for row in store.load_cases(path)
        if str(row.get("trade_date") or "") <= as_of.date().isoformat()
    ]
    if not rows:
        return None
    rows.sort(key=lambda row: str(row.get("trade_date") or ""))
    return rows[-1]


def make_targets(
    *,
    db_path: str | Path,
    regime_path: str | Path,
    as_of: datetime,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """生成下一期 P0 事件目标；无源桶跳过并计数，不编造价格特征。"""
    builder = _case_builder()
    current = _current_regime(regime_path, as_of)
    regime = (
        {key: current.get(key) for key in ("growth", "inflation", "quadrant", "prob")}
        if current
        else {"growth": None, "inflation": None, "quadrant": "unknown", "prob": None}
    )
    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        events = _upcoming_events(conn, as_of)
        computers: dict[str, PriceFeatureComputer] = {}
        for bucket, key in builder.BUCKET_SOURCES.items():
            computers[bucket] = PriceFeatureComputer(builder._load_db_rows(conn, *key))
        macro = {
            field: DailySeries(builder._load_db_rows(conn, sub, "value"))
            for field, sub in builder.MACRO_SOURCES.items()
        }
    finally:
        conn.close()
    targets: list[dict[str, Any]] = []
    skipped: Counter[str] = Counter()
    for event in events:
        for bucket, computer in computers.items():
            snap = computer.snapshot(as_of)
            if snap["price_days"] == 0:
                skipped[f"{bucket}:no_data"] += 1
                continue
            stale = builder.price_stale_days(snap.get("features_as_of"), as_of)
            if (
                bucket in builder.STRICT_FRESHNESS_BUCKETS
                and stale is not None
                and stale > builder.MAX_PRICE_STALENESS_DAYS
            ):
                skipped[f"{bucket}:stale_source"] += 1
                continue
            features = dict(snap["features"])
            for field, series in macro.items():
                features[field] = series.value_asof(as_of)
            features.update({"nfci": None, "corr_cluster": None, "valuation_pct": None})
            degraded = list(snap["degraded"]) + ["nfci_missing", "pm_missing"]
            if not current or current.get("quadrant") == "unknown":
                degraded.append("regime_unknown")
            if bucket in builder.PROXY_BUCKETS:
                degraded.append("proxy_us_index")
            targets.append(
                store.new_case(
                    event_type=str(event["event_type"]),
                    event_subtype=event.get("event_subtype"),
                    release_at=str(event["release_at"]),
                    bucket=bucket,
                    phase="pre",
                    features=features,
                    regime=regime,
                    as_of=as_of.isoformat(),
                    revised=bool((current or {}).get("revised", True)),
                    price_days=snap["price_days"],
                    features_as_of=snap["features_as_of"],
                    degraded=degraded,
                )
            )
    targets.sort(key=lambda case: (str(case["event_type"]), str(case["bucket"])))
    return targets, dict(sorted(skipped.items()))


def build(
    *,
    db_path: str | Path = DEFAULT_DB,
    cases_path: str | Path = store.DEFAULT_PATH,
    regime_path: str | Path = DEFAULT_REGIME,
    summary_path: str | Path = DEFAULT_SUMMARY,
    out_path: str | Path = DEFAULT_OUT,
    as_of: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    moment = as_of or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    targets, skipped = make_targets(db_path=db_path, regime_path=regime_path, as_of=moment)
    cases = store.load_cases(cases_path)
    summary = (
        json.loads(Path(summary_path).read_text(encoding="utf-8"))
        if Path(summary_path).is_file()
        else {}
    )
    matrix = (summary.get("transitions") or {}).get("p40_p60") or {}
    forecasts = []
    baseline_counts: Counter[str] = Counter()
    degraded_counts: Counter[str] = Counter(skipped)
    for target in targets:
        sensitivity = analog_sensitivity(target, cases, as_of=moment)
        analog = sensitivity["baseline"]
        cycle = cycle_prior(target, cases, matrix, as_of=moment)
        baseline_counts[str(analog["baseline"])] += 1
        degraded_counts.update((target.get("meta") or {}).get("degraded") or [])
        degraded_counts.update(analog.get("degraded") or [])
        degraded_counts.update(cycle.get("degraded") or [])
        forecasts.append(
            {
                "target": target,
                "current": target.get("prediction"),
                "analog": analog,
                "cycle": cycle,
                "sensitivity": sensitivity,
            }
        )
    violations = store.check_no_future(targets)
    invalid = [case["case_id"] for case in targets if store.validate_case(case)]
    availability = "none" if not forecasts else ("partial" if degraded_counts else "ok")
    payload = {
        "ok": not violations and not invalid,
        "schema_version": "1.0",
        "as_of": moment.isoformat(),
        "availability": availability,
        "primary_baseline": "analog",
        "current_mode": "read_only_reference",
        "degraded": sorted(degraded_counts),
        "degraded_counts": dict(sorted(degraded_counts.items())),
        "baseline_counts": dict(sorted(baseline_counts.items())),
        "future_violations": violations,
        "invalid_targets": invalid,
        "forecasts": forecasts,
    }
    if not dry_run and not violations and not invalid:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    return {
        "as_of": moment.isoformat(),
        "targets": len(targets),
        "forecasts": len(forecasts),
        "availability": availability,
        "baseline_counts": dict(sorted(baseline_counts.items())),
        "degraded_counts": dict(sorted(degraded_counts.items())),
        "future_violations": violations,
        "invalid_targets": invalid,
        "out": str(out_path),
        "dry_run": dry_run,
        "written": not dry_run and not violations and not invalid,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M2 类比预测与周期先验")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--cases", default=str(store.DEFAULT_PATH))
    parser.add_argument("--regime", default=str(DEFAULT_REGIME))
    parser.add_argument("--summary", default=str(DEFAULT_SUMMARY))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--as-of", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    as_of = datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of else None
    stats = build(
        db_path=args.db,
        cases_path=args.cases,
        regime_path=args.regime,
        summary_path=args.summary,
        out_path=args.out,
        as_of=as_of,
        dry_run=args.dry_run,
    )
    ok = not stats["future_violations"] and not stats["invalid_targets"]
    print(json.dumps({"ok": ok, **stats}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
