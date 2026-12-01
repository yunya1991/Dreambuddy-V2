#!/usr/bin/env python3
"""统计新闻入库时延（date_published → fetched_at），只读、不改数据。

用法：
    python3 18-数据获取中心/backfill/news_latency_report.py \
        --input 18-数据获取中心/data_center/events/bodies.jsonl \
        --out 18-数据获取中心/backfill/news_latency_report.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Iterable


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * ratio))))
    return ordered[index]


def _summarize(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "median_s": round(median(values), 2),
        "p90_s": round(_percentile(values, 0.90), 2),
        "p99_s": round(_percentile(values, 0.99), 2),
        "le_60s_pct": round(100.0 * sum(1 for v in values if v <= 60) / len(values), 2),
        "le_300s_pct": round(100.0 * sum(1 for v in values if v <= 300) / len(values), 2),
    }


def load_rows(path: Path) -> Iterable[dict]:
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                row = json.loads(text)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def build_report(path: Path) -> dict:
    overall: list[float] = []
    by_source: dict[str, list[float]] = defaultdict(list)
    invalid = 0
    negative = 0
    too_old = 0
    for row in load_rows(path):
        published = _parse(row.get("date_published"))
        fetched = _parse(row.get("fetched_at"))
        if published is None or fetched is None:
            invalid += 1
            continue
        latency = (fetched - published).total_seconds()
        if latency < -60:
            negative += 1
            continue
        if latency > 7 * 86400:
            too_old += 1
            continue
        overall.append(latency)
        by_source[str(row.get("source") or "unknown")].append(latency)
    return {
        "input": str(path),
        "rows_total": len(overall) + invalid + negative + too_old,
        "invalid_ts": invalid,
        "negative_skew_gt_60s": negative,
        "gt_7d": too_old,
        "overall": _summarize(overall),
        "by_source": {
            source: _summarize(values)
            for source, values in sorted(by_source.items(), key=lambda item: -len(item[1]))
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="新闻入库时延统计")
    parser.add_argument("--input", default="18-数据获取中心/data_center/events/bodies.jsonl")
    parser.add_argument("--out", default="18-数据获取中心/backfill/news_latency_report.json")
    args = parser.parse_args(argv)
    path = Path(args.input)
    if not path.is_file():
        print(f"[ERROR] 输入不存在：{path}", file=sys.stderr)
        return 2
    report = build_report(path)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["overall"], ensure_ascii=False))
    for source, stats in list(report["by_source"].items())[:8]:
        print(source, stats)
    print("out", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
