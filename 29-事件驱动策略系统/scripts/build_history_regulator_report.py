#!/usr/bin/env python3
"""build_history_regulator_report — §5.8 历史经验调节器复盘报告。

读 ``runtime/history_regulator_log.jsonl``（gate 每 tick 逐桶留痕）+ ``event_cases.jsonl``，
输出机器可读 JSON 与人类可读 Markdown，供复盘与系统反思进化。

设计约束：本脚本永不因业务异常返回非零，避免阻断已完成的 nightly 产物（FAIL-OPEN）。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_RUNTIME = BASE_DIR / "runtime"
SCHEMA_VERSION = "history_regulator_report.v1"
REVIEW_ROWS = 200


def _load_jsonl(path: Path, *, limit: int | None = None) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows[-limit:] if limit and len(rows) > limit else rows


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _summarize_group(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    mults = [_num(r.get("multiplier"), 1.0) for r in rows]
    degraded = sum(1 for r in rows if bool(r.get("degraded")))
    return {
        "n": len(rows),
        "avg_multiplier": round(sum(mults) / len(mults), 6) if mults else 1.0,
        "boosted": sum(1 for m in mults if m > 1.0 + 1e-9),
        "reduced": sum(1 for m in mults if m < 1.0 - 1e-9),
        "neutral": sum(1 for m in mults if abs(m - 1.0) <= 1e-9),
        "degraded": degraded,
        "degraded_ratio": round(degraded / len(rows), 4) if rows else 0.0,
    }


def build(
    *,
    runtime_dir: str | Path = DEFAULT_RUNTIME,
    as_of: datetime | None = None,
    out_path: str | Path | None = None,
    md_path: str | Path | None = None,
) -> dict[str, Any]:
    runtime = Path(runtime_dir)
    moment = as_of or datetime.now(timezone.utc)
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

    log_rows = _load_jsonl(runtime / "history_regulator_log.jsonl", limit=5000)
    cases = _load_jsonl(runtime / "event_cases.jsonl")
    matured = [
        case
        for case in cases
        if (case.get("outcome") or {}).get("label") in ("up", "down", "neutral")
    ]

    by_pair: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    by_bucket: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    reason_counter: Counter[str] = Counter()
    for row in log_rows:
        event_type = str(row.get("event_type") or "")
        bucket = str(row.get("bucket") or "")
        by_pair[(event_type, bucket)].append(row)
        by_bucket[bucket].append(row)
        reason_counter[str(row.get("reason") or "")] += 1

    pair_summary = {
        f"{etype or 'unknown'}::{bucket or 'unknown'}": _summarize_group(rows)
        for (etype, bucket), rows in sorted(by_pair.items())
    }
    bucket_summary = {bucket: _summarize_group(rows) for bucket, rows in sorted(by_bucket.items())}

    review_rows = []
    for row in log_rows[-REVIEW_ROWS:][::-1]:
        review_rows.append(
            {
                "ts": row.get("ts"),
                "event_type": row.get("event_type"),
                "bucket": row.get("bucket"),
                "direction": row.get("direction"),
                "base_strength": row.get("base_strength"),
                "multiplier": row.get("multiplier"),
                "adjusted_strength": row.get("adjusted_strength"),
                "degraded": bool(row.get("degraded")),
                "reason": row.get("reason"),
            }
        )

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "as_of": moment.astimezone(timezone.utc).isoformat(),
        "ok": True,
        "counts": {
            "applications": len(log_rows),
            "buckets": len(by_bucket),
            "pairs": len(by_pair),
            "matured_cases": len(matured),
        },
        "reason_counts": dict(sorted(reason_counter.items())),
        "bucket_summary": bucket_summary,
        "pair_summary": pair_summary,
        "reflection_loop": {
            "input_source": "cycle_forecasts.json (nightly analog hit_rate/n_eff/distance)",
            "feedback_source": "event_cases.jsonl matured outcomes",
            "matured_cases": len(matured),
            "note": "analog hit_rate 由成熟案例 nightly 重算 → 调节器输入随之更新，构成自进化闭环",
        },
        "review_rows": review_rows,
    }
    if not log_rows:
        report["note"] = "no_data: 调节器未启用或无留痕"

    target = Path(out_path) if out_path else runtime / "history_regulator_report.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    report["path"] = str(target)

    md_target = Path(md_path) if md_path else runtime / "history_regulator_report.md"
    md_target.write_text(_render_markdown(report), encoding="utf-8")
    report["md_path"] = str(md_target)
    return report


def _render_markdown(report: Mapping[str, Any]) -> str:
    counts = report.get("counts") or {}
    lines = [
        "# 历史经验调节器复盘报告",
        "",
        f"- as_of: {report.get('as_of')}",
        f"- 应用条数: {counts.get('applications', 0)} / 桶: {counts.get('buckets', 0)}"
        f" / (事件,桶): {counts.get('pairs', 0)} / 成熟案例: {counts.get('matured_cases', 0)}",
        "",
        "## 各桶汇总",
        "",
        "| bucket | n | avg_mult | boosted | reduced | degraded_ratio |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for bucket, row in (report.get("bucket_summary") or {}).items():
        lines.append(
            f"| {bucket} | {row['n']} | {row['avg_multiplier']} | {row['boosted']} | "
            f"{row['reduced']} | {row['degraded_ratio']} |"
        )
    lines += [
        "",
        "## 最近应用（复盘）",
        "",
        "| ts | event | bucket | dir | base→adjusted | mult | degraded | reason |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in (report.get("review_rows") or [])[:50]:
        lines.append(
            f"| {row.get('ts')} | {row.get('event_type')} | {row.get('bucket')} | "
            f"{row.get('direction')} | {row.get('base_strength')}→{row.get('adjusted_strength')} | "
            f"{row.get('multiplier')} | {row.get('degraded')} | {row.get('reason')} |"
        )
    loop = report.get("reflection_loop") or {}
    lines += [
        "",
        "## 反思进化闭环",
        "",
        f"- 输入: {loop.get('input_source')}",
        f"- 反馈: {loop.get('feedback_source')}",
        f"- {loop.get('note')}",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="§5.8 历史经验调节器复盘报告")
    parser.add_argument("--runtime", default=str(DEFAULT_RUNTIME))
    parser.add_argument("--as-of", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--md", default="")
    args = parser.parse_args(argv)
    try:
        as_of = datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of else None
        report = build(
            runtime_dir=args.runtime,
            as_of=as_of,
            out_path=args.out or None,
            md_path=args.md or None,
        )
        print(
            json.dumps(
                {
                    "ok": True,
                    "applications": report["counts"]["applications"],
                    "pairs": report["counts"]["pairs"],
                    "path": report.get("path"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    except Exception as exc:  # noqa: BLE001 — 复盘报告失败不得阻断 nightly
        print(
            json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
