#!/usr/bin/env python3
"""新闻轨阈值标定：放宽 corroboration/importance 跑回放，统计触发与误触发率。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.1 / §5.7

用法:
    python3 scripts/calibrate_news_threshold.py            # digest + archive
    python3 scripts/calibrate_news_threshold.py --source digest
    python3 scripts/calibrate_news_threshold.py --out runtime/calibration_news.json

口径:
    触发       : 某桶当日 strength ≥ 0.75（acute）
    抖动率     : 同一桶连续两日都触发但方向相反的比例（稳定性代理）
    误触发率   : 触发后 24h，领涨标的收益方向与 target 方向相反的比例
                 （无 K 线的桶跳过，不计入分母）
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent
sys.path.insert(0, str(BASE_DIR))

from event_driven.news_event_source import NewsEventSource  # noqa: E402

KLINE_DIR = PROJECT_ROOT / "11-易经推理系统" / "scripts" / "data" / "klines"
DIGEST_PATH = PROJECT_ROOT / "39-金融语义蒸馏系统" / "news_digest.json"
ARCHIVE_PATH = PROJECT_ROOT / "18-数据获取中心" / "backfill" / "newsflash_history.archive.jsonl.gz"
TRIGGER_ON = 0.75
ARCHIVE_DAYS = 90

ARCHIVE_EVENT_MAP = {
    "monetary_policy": "monetary_policy",
    "us_data": "macro_data",
    "us_policy": "fiscal_policy",
    "geopolitics": "geopolitical_conflict",
    "crypto_regulation": "regulation_enforcement",
    "security_incident": "crypto_specific",
}
ARCHIVE_MACRO_TYPES = frozenset(ARCHIVE_EVENT_MAP)

BUCKET_LEADER = {
    "crypto_l1l2": "BTC",
    "crypto_l3l4": "DOGE",
    "precious_metal": "XAU",
    "industrial_metal": "XCU",
    "energy": "CL",
    "us_index": "US500",
    "us_etf": "SPY",
    "us_stock": "NVDA",
    "apac_index": "JP225",
    "rates_credit": "TLT",
    "fx": None,
}


def load_digest_items() -> list[dict]:
    payload = json.loads(DIGEST_PATH.read_text(encoding="utf-8"))
    return [i for i in payload.get("items") or [] if isinstance(i, dict)]


def load_archive_items() -> list[dict]:
    rows: list[dict] = []
    with gzip.open(ARCHIVE_PATH, "rt", encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("od_event_type") in ARCHIVE_MACRO_TYPES and row.get("published_ms"):
                rows.append(row)
    if not rows:
        return []
    latest = max(row["published_ms"] for row in rows)
    start = latest - ARCHIVE_DAYS * 86400000

    items: list[dict] = []
    for row in rows:
        if row["published_ms"] < start:
            continue
        moment = datetime.fromtimestamp(row["published_ms"] / 1000, timezone.utc)
        items.append(
            {
                "event_id": str(row.get("id") or ""),
                "title": row.get("title") or "",
                "event_type": ARCHIVE_EVENT_MAP[row["od_event_type"]],
                "topic": "geopolitics" if row["od_event_type"] == "geopolitics" else None,
                "scope": "macro",
                "symbols": ["MACRO"],
                "importance": 80.0 if row.get("is_important") else 70.0,
                "parts": {"corroboration": 1.0},
                "published_at": moment.isoformat(),
            }
        )
    return items


def _day(value: str) -> str:
    return value[:10]


def replay(
    items: list[dict], *, min_importance: float, min_corroboration: float
) -> dict[str, dict]:
    """按日回放：返回 {date: {bucket: (direction, strength)}}。"""
    by_day: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        ts = item.get("published_at") or item.get("ts")
        if ts:
            by_day[_day(str(ts))].append(item)

    source = NewsEventSource(
        min_importance=min_importance,
        min_corroboration=min_corroboration,
        window_h=24 * 365,  # 已按日分桶，避免回放时被窗口二次过滤
    )
    result: dict[str, dict] = {}
    for day in sorted(by_day):
        end = datetime.fromisoformat(f"{day}T23:59:59+00:00")
        track = source.aggregate(by_day[day], now=end)
        result[day] = {bucket: (t.direction, t.strength) for bucket, t in track.targets.items()}
    return result


def _load_kline(symbol: str) -> list[tuple[datetime, float]]:
    path = KLINE_DIR / f"{symbol}_1H.csv"
    if not path.exists():
        return []
    rows: list[tuple[datetime, float]] = []
    with path.open(encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            try:
                moment = datetime.fromisoformat(str(row["timestamp"]))
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
                rows.append((moment, float(row["close"])))
            except (ValueError, KeyError):
                continue
    rows.sort(key=lambda x: x[0])
    return rows


def _close_at(series: list[tuple[datetime, float]], moment: datetime) -> float | None:
    """取 moment 之后最近一根收盘价。"""
    lo, hi = 0, len(series) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if series[mid][0] < moment:
            lo = mid + 1
        else:
            hi = mid - 1
    if lo < len(series):
        return series[lo][1]
    return None


def summarize(days: dict[str, dict], klines: dict[str, list]) -> dict:
    trigger_counts = defaultdict(int)
    observed_days = defaultdict(int)
    flips = 0
    transitions = 0

    ordered = sorted(days)
    for idx, day in enumerate(ordered):
        for bucket, (direction, strength) in days[day].items():
            observed_days[bucket] += 1
            if strength < TRIGGER_ON or direction not in {"long", "short"}:
                continue
            trigger_counts[bucket] += 1
            if idx + 1 < len(ordered):
                nxt = days[ordered[idx + 1]].get(bucket)
                if nxt and nxt[1] >= TRIGGER_ON and nxt[0] in {"long", "short"}:
                    transitions += 1
                    if nxt[0] != direction:
                        flips += 1

    hits = misses = 0
    per_bucket_hit: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for day in ordered:
        end = datetime.fromisoformat(f"{day}T23:59:59+00:00")
        forward = end + timedelta(hours=24)
        for bucket, (direction, strength) in days[day].items():
            if strength < TRIGGER_ON or direction not in {"long", "short"}:
                continue
            leader = BUCKET_LEADER.get(bucket)
            series = klines.get(leader or "", [])
            if not series:
                continue
            start_px = _close_at(series, end)
            end_px = _close_at(series, forward)
            if not start_px or not end_px:
                continue
            move = end_px - start_px
            if abs(move) < 1e-12:
                continue
            ok = (move > 0) == (direction == "long")
            if ok:
                hits += 1
                per_bucket_hit[bucket][0] += 1
            else:
                misses += 1
                per_bucket_hit[bucket][1] += 1

    total_eval = hits + misses
    return {
        "days": len(ordered),
        "trigger_counts": dict(trigger_counts),
        "observed_days": dict(observed_days),
        "trigger_total": sum(trigger_counts.values()),
        "flip_rate": round(flips / transitions, 4) if transitions else None,
        "direction_transitions": transitions,
        "eval_samples": total_eval,
        "hit_rate": round(hits / total_eval, 4) if total_eval else None,
        "miss_rate": round(misses / total_eval, 4) if total_eval else None,
        "per_bucket_hit": {
            bucket: {"hit": v[0], "miss": v[1], "miss_rate": round(v[1] / (v[0] + v[1]), 4)}
            for bucket, v in per_bucket_hit.items()
        },
    }


def run(source_name: str, items: list[dict], klines: dict, configs: list[dict]) -> list[dict]:
    results = []
    for cfg in configs:
        days = replay(
            items,
            min_importance=cfg["min_importance"],
            min_corroboration=cfg["min_corroboration"],
        )
        metrics = summarize(days, klines)
        results.append({"source": source_name, **cfg, **metrics})
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="新闻轨阈值标定")
    parser.add_argument("--source", choices=["digest", "archive", "both"], default="both")
    parser.add_argument(
        "--out", default=str(BASE_DIR / "runtime" / "calibration_news_threshold.json")
    )
    args = parser.parse_args()

    configs = [
        {"min_importance": imp, "min_corroboration": corr}
        for imp in (60.0, 70.0, 80.0)
        for corr in (0.0, 0.5, 0.815)
    ]

    klines = {sym: _load_kline(sym) for sym in set(filter(None, BUCKET_LEADER.values()))}

    results: list[dict] = []
    if args.source in {"digest", "both"}:
        results += run("digest_10d", load_digest_items(), klines, configs)
    if args.source in {"archive", "both"}:
        results += run("archive_90d", load_archive_items(), klines, configs)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"{'source':12} {'imp':>4} {'corr':>5} {'days':>4} {'trig':>5} {'flip':>6} {'eval':>5} {'miss':>6}"
    )
    for row in results:
        flip = "-" if row["flip_rate"] is None else f"{row['flip_rate']:.3f}"
        miss = "-" if row["miss_rate"] is None else f"{row['miss_rate']:.3f}"
        print(
            f"{row['source']:12} {row['min_importance']:>4.0f} {row['min_corroboration']:>5.2f} "
            f"{row['days']:>4} {row['trigger_total']:>5} {flip:>6} "
            f"{row['eval_samples']:>5} {miss:>6}"
        )
    print(f"\nwritten: {out_path}")


if __name__ == "__main__":
    main()
