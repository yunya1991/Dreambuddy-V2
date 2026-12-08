#!/usr/bin/env python3
"""build_coverage_report — M0 覆盖门（G0）报告生成器。

输入：
    * ``29-事件驱动策略系统/runtime/event_results_backfill.jsonl``（actual 回填产物）
    * 19 DAL ``mm_events``（只读；仅统计已发布事件 ``event_time <= as_of``）

输出：``29-事件驱动策略系统/runtime/event_coverage_report.json``

G0 判据（2026-12-07 用户确认口径）：
    * CPI/NFP/FOMC 的 **actual** 完整率均 >= 90%（consensus 缺失按 ``consensus_missing`` 处理，
      不计入方向命中；FOMC 的 PM 覆盖率单独报告）；
    * 资产桶 >= 4 个且历史 >= 8 年（沿用 M0 spike 实测，资产回填属 WBS 1.2.3）。

本脚本只读 DAL，不写 18/19。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

BASE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE_DIR.parent
DEFAULT_DB = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_RESULTS = BASE_DIR / "runtime" / "event_results_backfill.jsonl"
DEFAULT_REPORT = BASE_DIR / "runtime" / "event_coverage_report.json"
THRESHOLD = 0.90
MIN_BUCKETS_WITH_8Y = 4


def _load_backfill_module() -> Any:
    path = Path(__file__).resolve().parent / "backfill_event_results.py"
    spec = importlib.util.spec_from_file_location("backfill_event_results", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    file_path = Path(path)
    if not file_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in file_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def compute_event_coverage(
    events: Iterable[dict[str, Any]],
    records: Iterable[dict[str, Any]],
    *,
    threshold: float = THRESHOLD,
) -> dict[str, dict[str, Any]]:
    """按事件类型统计 actual 完整率、来源分布、逐年完整率与缺失样本。"""
    by_id = {str(record["event_id"]): record for record in records if record.get("event_id")}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        grouped.setdefault(str(event["event_type"]), []).append(event)

    report: dict[str, dict[str, Any]] = {}
    for event_type, items in sorted(grouped.items()):
        total = len(items)
        ok = 0
        pm_ok = 0
        revised_true = 0
        sources: Counter[str] = Counter()
        by_year: dict[str, dict[str, int]] = {}
        missing: list[str] = []
        for event in items:
            record = by_id.get(str(event["event_id"])) or {}
            year = str(event["release_at"].year)
            bucket = by_year.setdefault(year, {"n": 0, "ok": 0})
            bucket["n"] += 1
            if record.get("status") == "ok" and record.get("actual") is not None:
                ok += 1
                bucket["ok"] += 1
                sources[str(record.get("source") or "unknown")] += 1
                if record.get("revised"):
                    revised_true += 1
            else:
                missing.append(str(event["event_id"]))
            if record.get("pm_implied_bps") is not None:
                pm_ok += 1
        coverage = round(ok / total, 4) if total else 0.0
        report[event_type] = {
            "n_past": total,
            "actual_nonnull": ok,
            "completeness": coverage,
            "meets_threshold": bool(total and coverage >= threshold),
            "revised_true": revised_true,
            "pm_implied_nonnull": pm_ok,
            "pm_coverage": round(pm_ok / total, 4) if total else 0.0,
            "sources": dict(sources),
            "by_year": dict(sorted(by_year.items())),
            "missing_sample": missing[:5],
        }
    return report


def build_report(
    *,
    db_path: str | Path,
    results_path: str | Path,
    as_of: datetime | None = None,
    previous_report_path: str | Path | None = None,
) -> dict[str, Any]:
    module = _load_backfill_module()
    moment = as_of or datetime.now(timezone.utc)
    past_events = module.load_dal_events(db_path, as_of=moment)
    all_events = module.load_dal_events(db_path, as_of=datetime(2100, 1, 1, tzinfo=timezone.utc))
    records = _read_jsonl(results_path)

    events_report = compute_event_coverage(past_events, records)
    past_ids = {str(event["event_id"]) for event in past_events}
    future_excluded = Counter(
        str(event["event_type"]) for event in all_events if str(event["event_id"]) not in past_ids
    )

    missing_types = [
        event_type
        for event_type in module.P0_TYPES
        if not events_report.get(event_type, {}).get("meets_threshold")
    ]
    verdict = "PASS" if not missing_types else "FAIL"

    previous: dict[str, Any] = {}
    previous_path = Path(previous_report_path or DEFAULT_REPORT)
    if previous_path.is_file():
        try:
            previous = json.loads(previous_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            previous = {}
    assets = previous.get("assets") or {}
    buckets = previous.get("buckets_with_8y") or []
    external_sources = previous.get("external_sources") or {}

    gaps: list[str] = []
    for event_type in module.P0_TYPES:
        entry = events_report.get(event_type) or {}
        if entry.get("meets_threshold"):
            continue
        if not entry.get("n_past"):
            gaps.append(f"{event_type}_event_calendar_missing")
        else:
            gaps.append(f"{event_type}_actual_completeness_{entry.get('completeness', 0):.2%}")
    if assets and len(buckets) < MIN_BUCKETS_WITH_8Y:
        gaps.append("asset_buckets_with_8y_below_min")
    gaps.extend(
        item
        for item in (previous.get("gaps") or [])
        if item not in gaps
        and item
        not in {
            "event_actual_expected_missing",
            "event_actual_missing",
            "ppi_pmi_event_calendar_missing",
        }
    )

    reason = (
        "all P0 actual completeness >= 90%"
        if verdict == "PASS"
        else "actual completeness below 90%: " + ",".join(missing_types)
    )
    return {
        "as_of": moment.astimezone(timezone.utc).isoformat(),
        "gate": "G0",
        "verdict": verdict,
        "reason": reason,
        "threshold": {"actual_completeness": THRESHOLD},
        "consensus_policy": "actual_only_plus_fomc_pm",
        "events": {
            "window": f"2015-01-01..{moment.date().isoformat()}",
            **events_report,
        },
        "future_excluded": dict(sorted(future_excluded.items())),
        "assets": assets,
        "buckets_with_8y": buckets,
        "external_sources": external_sources,
        "gaps": gaps,
        "next_decisions": [
            "DECIDED 2026-12-07: actual-only + FOMC PM rebuild (CPI/NFP consensus_missing)",
            "DECIDED 2026-12-07: P0 scope = cpi/nfp/fomc; ppi/pmi deferred to P1",
            "DECIDED 2026-12-07: gold priority (retry FRED LBMA/Yahoo); us_etf/us_stock use us_index proxy",
        ],
    }


def write_report(path: str | Path, report: dict[str, Any]) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = file_path.with_suffix(file_path.suffix + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(file_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 29 事件历史覆盖报告（G0）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--results", default=str(DEFAULT_RESULTS))
    parser.add_argument("--out", default=str(DEFAULT_REPORT))
    parser.add_argument("--as-of", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    moment = (
        datetime.fromisoformat(args.as_of.replace("Z", "+00:00"))
        if args.as_of
        else datetime.now(timezone.utc)
    )
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        report = build_report(db_path=args.db, results_path=args.results, as_of=moment)
        if not args.dry_run:
            write_report(args.out, report)
    except Exception as exc:  # noqa: BLE001 - CLI 友好失败
        print(
            json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
        )
        return 1
    print(
        json.dumps(
            {
                "ok": True,
                "out": args.out,
                "dry_run": bool(args.dry_run),
                "verdict": report["verdict"],
                "events": {
                    key: {
                        "n_past": value["n_past"],
                        "actual": value["actual_nonnull"],
                        "completeness": value["completeness"],
                    }
                    for key, value in report["events"].items()
                    if key != "window"
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
