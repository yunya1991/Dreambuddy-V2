#!/usr/bin/env python3
"""政策事件 × 美股 事件窗回测（P0-8a 美股优先）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §0 D13 / §9 P0-8
RESEARCH: docs/RESEARCH-事件驱动理论-可计算代理-v0.1.md §4 / §5

口径：
    事件源   : 18 newsflash_history.archive.jsonl.gz（2022-12 ~ 2025-11）
    事件归一 : event_asset_matrix.canonical_event_type / infer_sub_type
    聚类     : 同 (日期, event_type, sub_type) 只保留 importance 最高一条
    价格源   : 19 dreambuddy_core.db mm_metrics
               - SP500 · value（小时级 → 按日取最后值）
               - SPY/QQQ/NVDA/AAPL/AMZN/META/MSFT/GOOGL/TSLA · close_usd（日线）
    事件窗   : 1 / 3 / 5 / 20 个交易日（t0 = 事件日或之后首个交易日收盘）
    收益模型 : 均值调整异常收益 AR = raw − 该标的同窗口无条件均值收益
               （对齐 54 D-G23 的均值调整 CAR，剥离 2023–2025 单边上涨趋势）
    成本     : 往返 10bp（可 --cost-bps 覆盖）；净收益 = 方向 × AR − 成本
    样本门槛 : n ≥ 30 才给出统计判读，否则标 low_power

数据不足时只输出缺口报告（policy_support / policy_tightening 样本预计极少），
不伪造结论。

用法:
    python3 scripts/backtest_policy_events.py
    python3 scripts/backtest_policy_events.py --cost-bps 15 --min-sample 20
"""

from __future__ import annotations

import argparse
import bisect
import gzip
import json
import sqlite3
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent
sys.path.insert(0, str(BASE_DIR))

from event_driven.event_asset_matrix import (  # noqa: E402
    canonical_event_type,
    class_directions,
    infer_sub_type,
    is_tighten_only,
)

DB_PATH = PROJECT_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
ARCHIVE_PATH = PROJECT_ROOT / "18-数据获取中心" / "backfill" / "newsflash_history.archive.jsonl.gz"
OUT_PATH = BASE_DIR / "runtime" / "backtest_policy_events.json"

WINDOWS = (1, 3, 5, 20)
DEFAULT_COST_BPS = 10.0
DEFAULT_MIN_SAMPLE = 30
ARCHIVE_TYPES = frozenset({"us_policy", "monetary_policy", "us_data", "geopolitics"})
NOISE_MARKERS = ("早讯", "早报", "午报", "晚报", "日报", "周报", "汇总", "快讯汇总")

# (symbol, bucket)：US500 用 SP500 value；其余用 close_usd
TARGETS = (
    ("US500", "us_index"),
    ("SPY", "us_etf"),
    ("QQQ", "us_etf"),
    ("NVDA", "us_stock"),
    ("AAPL", "us_stock"),
    ("AMZN", "us_stock"),
    ("META", "us_stock"),
    ("MSFT", "us_stock"),
    ("GOOGL", "us_stock"),
    ("TSLA", "us_stock"),
)


def _date(value: int | float) -> str | None:
    raw = float(value)
    if raw > 1e11:  # 毫秒时间戳
        raw /= 1000.0
    try:
        return datetime.fromtimestamp(raw, timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def load_closes(db_path: Path) -> dict[str, dict[str, float]]:
    """返回 {symbol: {date: close}}；SP500 小时值按日取最后一条。"""
    series: dict[str, dict[str, float]] = {}
    with sqlite3.connect(db_path) as conn:
        for category, metric in (("SP500", "value"),) + tuple(
            (symbol, "close_usd") for symbol, _ in TARGETS if symbol != "US500"
        ):
            rows = conn.execute(
                "select timestamp, metric_value from mm_metrics "
                "where sub_category=? and metric_name=? and metric_value is not null "
                "order by timestamp",
                (category, metric),
            ).fetchall()
            name = "US500" if category == "SP500" else category
            per_day: dict[str, float] = {}
            for ts, value in rows:
                day = _date(ts)
                if day:
                    per_day[day] = float(value)  # 升序覆盖 → 当日最后值
            series[name] = per_day
    return series


def load_events(archive_path: Path) -> list[dict]:
    events: list[dict] = []
    with gzip.open(archive_path, "rt", encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            od_type = row.get("od_event_type")
            ms = row.get("published_ms")
            if od_type not in ARCHIVE_TYPES or not ms:
                continue
            title = str(row.get("title") or "")
            if any(marker in title for marker in NOISE_MARKERS) or not title:
                continue
            day = _date(ms)
            if not day:
                continue
            event_type = canonical_event_type(od_type, title=title)
            sub_type = infer_sub_type(event_type, title)
            if is_tighten_only(event_type, sub_type):
                continue
            directions = class_directions(event_type, sub_type)
            if not any(directions.get(bucket, 0) for _, bucket in TARGETS):
                continue
            events.append(
                {
                    "date": day,
                    "event_type": event_type,
                    "sub_type": sub_type,
                    "importance": 80.0 if row.get("is_important") else 65.0,
                    "title": title,
                }
            )
    return events


def cluster_events(events: list[dict]) -> list[dict]:
    """同 (日期, event_type, sub_type) 保留 importance 最高的一条。"""
    best: dict[tuple[str, str, str], dict] = {}
    for event in events:
        key = (event["date"], event["event_type"], str(event["sub_type"]))
        if key not in best or event["importance"] > best[key]["importance"]:
            best[key] = event
    return sorted(best.values(), key=lambda e: e["date"])


def _forward_index(dates: list[str], start: str, step: int) -> int | None:
    idx = bisect.bisect_left(dates, start)
    target = idx + step
    if idx < 0 or target >= len(dates):
        return None
    return target


def _baselines(closes: dict[str, dict[str, float]]) -> dict[str, dict[int, float]]:
    """各标的同窗口无条件均值收益（均值调整 CAR 的基准）。"""
    baselines: dict[str, dict[int, float]] = {}
    for symbol, per_day in closes.items():
        closes_sorted = [per_day[d] for d in sorted(per_day)]
        values: dict[int, float] = {}
        for window in WINDOWS:
            rets = [
                closes_sorted[i + window] / closes_sorted[i] - 1.0
                for i in range(len(closes_sorted) - window)
                if closes_sorted[i]
            ]
            values[window] = statistics.fmean(rets) if rets else 0.0
        baselines[symbol] = values
    return baselines


def evaluate(
    events: list[dict],
    closes: dict[str, dict[str, float]],
    *,
    cost_bps: float,
    min_sample: int,
) -> dict:
    dates = {symbol: sorted(per_day) for symbol, per_day in closes.items()}
    baselines = _baselines(closes)
    cost = cost_bps / 10000.0

    buckets: dict[tuple[str, str, str, int], list[float]] = defaultdict(list)
    hits: dict[tuple[str, str, str, int], int] = defaultdict(int)

    for event in events:
        directions = class_directions(event["event_type"], event["sub_type"])
        for symbol, bucket in TARGETS:
            if symbol not in closes:
                continue
            direction = directions.get(bucket, 0)
            if direction == 0:
                continue
            symbol_dates = dates[symbol]
            for window in WINDOWS:
                end_idx = _forward_index(symbol_dates, event["date"], window)
                if end_idx is None:
                    continue
                start_idx = bisect.bisect_left(symbol_dates, event["date"])
                if start_idx >= len(symbol_dates):
                    continue
                start_px = closes[symbol][symbol_dates[start_idx]]
                end_px = closes[symbol][symbol_dates[end_idx]]
                if not start_px or not end_px:
                    continue
                raw = end_px / start_px - 1.0
                abnormal = raw - baselines[symbol][window]
                key = (event["event_type"], str(event["sub_type"]), bucket, window)
                buckets[key].append(direction * abnormal - cost)
                if direction * abnormal > 0:
                    hits[key] += 1

    results = []
    for key, returns in sorted(buckets.items()):
        event_type, sub_type, bucket, window = key
        n = len(returns)
        mean = statistics.fmean(returns)
        results.append(
            {
                "event_type": event_type,
                "sub_type": sub_type,
                "bucket": bucket,
                "window_days": window,
                "n": n,
                "hit_rate": round(hits[key] / n, 4),
                "mean_net_bps": round(mean * 10000, 2),
                "median_net_bps": round(statistics.median(returns) * 10000, 2),
                "sample_ok": n >= min_sample,
            }
        )
    return {
        "cost_bps": cost_bps,
        "min_sample": min_sample,
        "return_model": "mean_adjusted_ar",
        "results": results,
    }


def coverage(closes: dict[str, dict[str, float]], events: list[dict]) -> dict:
    symbols = {}
    for symbol, per_day in closes.items():
        days = sorted(per_day)
        symbols[symbol] = {
            "days": len(days),
            "first": days[0] if days else None,
            "last": days[-1] if days else None,
        }
    event_counts: dict[tuple[str, str], int] = defaultdict(int)
    for event in events:
        event_counts[(event["event_type"], str(event["sub_type"]))] += 1
    return {
        "symbols": symbols,
        "clustered_events": len(events),
        "event_counts": [
            {"event_type": et, "sub_type": st, "n": n}
            for (et, st), n in sorted(event_counts.items(), key=lambda kv: -kv[1])
        ],
    }


def policy_gap(clustered: list[dict], evaluated: dict) -> dict:
    policy = [e for e in clustered if e["event_type"].startswith("policy_")]
    stats = [row for row in evaluated["results"] if row["event_type"].startswith("policy_")]
    return {
        "policy_events_found": len(policy),
        "policy_samples": stats,
        "verdict": (
            "insufficient_sample"
            if not stats or max((row["n"] for row in stats), default=0) < DEFAULT_MIN_SAMPLE
            else "ok"
        ),
        "note": (
            "archive 标题以美国财政/货币/政治为主，policy_support/policy_tightening "
            "关键词命中极少；P0-8a 政策行需 39 结构化打标或 A 股政策事件源补充后再回测。"
        ),
    }


def print_table(rows: list[dict], title: str) -> None:
    print(f"\n{title}")
    print(
        f"{'event_type':<22} {'sub_type':<16} {'bucket':<14} "
        f"{'win':>3} {'n':>5} {'hit':>6} {'net_bps':>8} {'ok':>3}"
    )
    for row in rows:
        print(
            f"{row['event_type']:<22} {row['sub_type']:<16} {row['bucket']:<14} "
            f"{row['window_days']:>3} {row['n']:>5} {row['hit_rate']:>6.3f} "
            f"{row['mean_net_bps']:>8.1f} {'Y' if row['sample_ok'] else 'n':>3}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="政策事件 × 美股事件窗回测")
    parser.add_argument("--db", default=str(DB_PATH))
    parser.add_argument("--archive", default=str(ARCHIVE_PATH))
    parser.add_argument("--out", default=str(OUT_PATH))
    parser.add_argument("--cost-bps", type=float, default=DEFAULT_COST_BPS)
    parser.add_argument("--min-sample", type=int, default=DEFAULT_MIN_SAMPLE)
    args = parser.parse_args()

    closes = load_closes(Path(args.db))
    events = cluster_events(load_events(Path(args.archive)))
    evaluated = evaluate(events, closes, cost_bps=args.cost_bps, min_sample=args.min_sample)
    report = {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "coverage": coverage(closes, events),
        "policy_gap": policy_gap(events, evaluated),
        "evaluation": evaluated,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("symbols:", {k: v["days"] for k, v in report["coverage"]["symbols"].items()})
    print("clustered events:", report["coverage"]["clustered_events"])
    policy_rows = [r for r in evaluated["results"] if r["event_type"].startswith("policy_")]
    print_table(policy_rows, "P0-8a 政策事件（美股桶）")
    print(
        f"\npolicy_gap: {report['policy_gap']['verdict']} "
        f"(found={report['policy_gap']['policy_events_found']})"
    )
    print_table(
        [
            r
            for r in evaluated["results"]
            if not r["event_type"].startswith("policy_") and r["window_days"] in (1, 5)
        ],
        "矩阵方向验证（非政策事件，1d/5d）",
    )
    print(f"\nwritten: {out_path}")


if __name__ == "__main__":
    main()
