"""news 历史回填：默认 dry-run，显式 ``--write`` 时幂等写入小时聚合并验。

数据源：18 域 odaily newsflash 历史翻页归档
``18-数据获取中心/backfill/newsflash_history.jsonl``（每行一条原始快讯，
含 ``id`` / ``published_ms``）。默认只读并输出可回填范围与模拟特征覆盖；
写入模式仅生成 ``social_volume/news_count_24h``，不回填原文或其他指标。

背景（RESEARCH-20261203）：23 域 news 维度只消费
``social_volume.news_count_24h`` / ``total_news_records``，云端 mm_metrics
中该源 2026-10-06 才有数据，训练窗（截止约 2026-09-18）0 覆盖；而 odaily
归档可回溯到 2022-12-31，理论上可重建训练窗的 24h 新闻条数序列。

用法（云端只读示例）：
    ssh dreambuddy-remote \\
      'python3 - --archive /home/luke/dreambuddy/18-数据获取中心/backfill/newsflash_history.jsonl \\
         --db file:/home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db?mode=ro' \\
      < 23-四层闭环自进化交易架构/dreambuddy_evolution/scripts/news_backfill_dryrun.py

PIT 口径：所有时间用 ``published_ms``（发布时刻），不用采集/入库时刻；
``--db`` 只读核对已有 ``odaily_newsflash`` 覆盖与 id 重叠，避免重复回填。
"""

from __future__ import annotations

import argparse
import gzip
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_WINDOW_END = "2026-09-18"  # 训练窗截止（对齐 finetune_gating --train-frac 0.7）
DEFAULT_WINDOW_DAYS = 90
HOUR_S = 3600
DAY_S = 86400
UTC = timezone.utc


def _open_text(path: Path) -> Iterator[str]:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            yield from f
    else:
        with path.open(encoding="utf-8") as f:
            yield from f


def _load_archive(path: Path) -> tuple[dict[int, int], int, int]:
    """→ ({id: published_ms}, 总行数, 非法/缺字段行数)。同 id 保留最早发布时间。"""
    by_id: dict[int, int] = {}
    total = 0
    bad = 0
    for line in _open_text(path):
        line = line.strip()
        if not line:
            continue
        total += 1
        try:
            rec = json.loads(line)
            rid = int(rec.get("id") or 0)
            pub = int(rec.get("published_ms") or 0)
        except (ValueError, TypeError):
            bad += 1
            continue
        if rid <= 0 or pub <= 0:
            bad += 1
            continue
        prev = by_id.get(rid)
        by_id[rid] = pub if prev is None else min(prev, pub)
    return by_id, total, bad


def _load_db_existing(db_uri: str) -> dict[str, Any] | None:
    """只读核对 DAL 已有 odaily/news 覆盖；失败返回 None。"""
    try:
        con = sqlite3.connect(db_uri, uri=True)
    except sqlite3.Error:
        return None
    try:
        row = con.execute(
            "SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM mm_metrics "
            "WHERE source='odaily_newsflash'"
        ).fetchone()
        rows = con.execute(
            "SELECT sub_category FROM mm_metrics WHERE source='odaily_newsflash' "
            "AND metric_name='od_source_id'"
        ).fetchall()
        sv = con.execute(
            "SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM mm_metrics "
            "WHERE source='social_volume' AND metric_name='news_count_24h'"
        ).fetchone()
    finally:
        con.close()
    ids: set[int] = set()
    for (sub,) in rows:
        try:
            ids.add(int(str(sub).removeprefix("newsflash_")))
        except ValueError:
            continue
    return {
        "odaily_rows": row[0],
        "odaily_first_utc": _fmt(row[1]),
        "odaily_last_utc": _fmt(row[2]),
        "odaily_ids": len(ids),
        "odaily_id_set": ids,
        "social_volume_points": sv[0],
        "social_volume_first_utc": _fmt(sv[1]),
        "social_volume_last_utc": _fmt(sv[2]),
    }


def _fmt(ts: int | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), tz=UTC).strftime("%Y-%m-%d %H:%M:%S")


def _rolling_24h(pub_s: list[int], start_s: int, end_s: int) -> list[float]:
    """按小时网格模拟 ``news_count_24h``（发布时刻回看 24h 的条数）。"""
    out: list[float] = []
    lo = 0
    hi = 0
    for t in range(start_s, end_s + 1, HOUR_S):
        while hi < len(pub_s) and pub_s[hi] <= t:
            hi += 1
        while lo < hi and pub_s[lo] <= t - DAY_S:
            lo += 1
        out.append(float(hi - lo))
    return out


def build_news_count_rows(
    by_id: dict[int, int], write_before_s: int
) -> list[tuple[str, str, str, float, int]]:
    """构建小时级 24h 新闻计数；所有行严格早于 ``write_before_s``。"""
    pub_s = sorted(t // 1000 for t in by_id.values() if t > 0)
    if not pub_s:
        return []
    start_s = pub_s[0] // HOUR_S * HOUR_S
    last_s = (write_before_s - 1) // HOUR_S * HOUR_S
    if last_s < start_s:
        return []
    counts = _rolling_24h(pub_s, start_s, last_s)
    return [
        ("social_volume", "social_volume", "news_count_24h", value, ts)
        for ts, value in zip(range(start_s, last_s + 1, HOUR_S), counts, strict=True)
    ]


def write_news_count_rows(
    db_uri: str,
    rows: list[tuple[str, str, str, float, int]],
    write_before_s: int,
    batch_size: int = 5000,
) -> dict[str, Any]:
    """幂等写入并做完整性与抽样校验；拒绝只读 URI 和越界时间戳。"""
    if any(row[4] >= write_before_s for row in rows):
        raise ValueError("存在 timestamp >= write_before_s 的回填行")
    if "mode=ro" in db_uri:
        raise ValueError("--write 不接受 mode=ro 数据库 URI")
    if not db_uri.startswith("file:") and not Path(db_uri).exists():
        raise FileNotFoundError(f"数据库不存在: {db_uri}")
    if not rows:
        return {"rows": 0, "batches": 0, "integrity_check": "ok", "verified_samples": 0}

    con = sqlite3.connect(db_uri, uri=db_uri.startswith("file:"), timeout=60)
    try:
        integrity = con.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"写前 integrity_check 失败: {integrity}")
        sql = (
            "INSERT OR REPLACE INTO mm_metrics "
            "(source, sub_category, metric_name, metric_value, timestamp) "
            "VALUES (?, ?, ?, ?, ?)"
        )
        batches = 0
        for offset in range(0, len(rows), batch_size):
            with con:
                con.executemany(sql, rows[offset : offset + batch_size])
            batches += 1
        integrity = con.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"写后 integrity_check 失败: {integrity}")

        if len(rows) <= 20:
            samples = rows
        else:
            indices = sorted({int(i * (len(rows) - 1) / 19) for i in range(20)})
            samples = [rows[i] for i in indices]
        for source, sub_category, metric_name, expected, timestamp in samples:
            stored = con.execute(
                "SELECT metric_value FROM mm_metrics WHERE source=? AND sub_category=? "
                "AND metric_name=? AND timestamp=?",
                (source, sub_category, metric_name, timestamp),
            ).fetchone()
            if stored is None or float(stored[0]) != float(expected):
                raise RuntimeError(f"写后抽样校验失败: timestamp={timestamp}")
        return {
            "rows": len(rows),
            "batches": batches,
            "integrity_check": "ok",
            "verified_samples": len(samples),
        }
    finally:
        con.close()


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def _parse_day(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp())


def main() -> None:
    ap = argparse.ArgumentParser(description="news 历史回填（默认 dry-run）")
    ap.add_argument(
        "--archive",
        default="/home/luke/dreambuddy/18-数据获取中心/backfill/newsflash_history.jsonl",
        help="odaily 历史归档 jsonl/jsonl.gz（只读）",
    )
    ap.add_argument("--db", default=None, help="DAL URI/路径；dry-run 只读，--write 时写入")
    ap.add_argument("--window-end", default=DEFAULT_WINDOW_END, help="训练窗截止 YYYY-MM-DD")
    ap.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS)
    ap.add_argument(
        "--write", action="store_true", help="幂等写入 news_count_24h（写前须外部备份）"
    )
    ap.add_argument(
        "--write-before",
        default="2026-10-01",
        help="仅写此 UTC 日期之前的行，默认 2026-10-01",
    )
    args = ap.parse_args()
    if args.write and not args.db:
        raise SystemExit("--write 必须同时提供 --db")

    path = Path(args.archive).expanduser()
    if not path.exists():
        raise SystemExit(f"归档不存在: {path}")
    by_id, total, bad = _load_archive(path)
    if not by_id:
        raise SystemExit("归档中无有效记录")

    end_s = _parse_day(args.window_end)
    start_s = end_s - args.window_days * DAY_S
    pub_all = sorted(by_id.values())
    pub_win = [t // 1000 for t in pub_all if start_s * 1000 <= t < end_s * 1000]

    per_month = Counter(
        datetime.fromtimestamp(t // 1000, tz=UTC).strftime("%Y-%m") for t in pub_all
    )
    per_day = Counter(datetime.fromtimestamp(t, tz=UTC).strftime("%Y-%m-%d") for t in pub_win)
    covered_days = sum(1 for n in per_day.values() if n > 0)
    day_counts = list(per_day.values())

    series = _rolling_24h(pub_win, start_s, end_s)
    zero_hours = sum(1 for v in series if v <= 0)
    summary: dict[str, Any] = {
        "archive": str(path),
        "archive_lines": total,
        "archive_unique_ids": len(by_id),
        "archive_bad_rows": bad,
        "archive_earliest_utc": _fmt(pub_all[0] // 1000),
        "archive_latest_utc": _fmt(pub_all[-1] // 1000),
        "archive_span_days": round((pub_all[-1] - pub_all[0]) / 1000 / DAY_S, 1),
        "month_counts": {k: per_month[k] for k in sorted(per_month) if k >= "2025-01"},
        "window": {"start": args.window_end, "days": args.window_days},
        "window_articles": len(pub_win),
        "window_days_with_news": covered_days,
        "window_days_total": args.window_days,
        "window_day_count_min": min(day_counts) if day_counts else 0,
        "window_day_count_p50": _pct(day_counts, 0.5),
        "window_day_count_max": max(day_counts) if day_counts else 0,
        "sim_news_count_24h": {
            "hours": len(series),
            "zero_hours": zero_hours,
            "p10": _pct(series, 0.10),
            "p50": _pct(series, 0.50),
            "p90": _pct(series, 0.90),
            "max": max(series) if series else 0.0,
        },
    }

    if args.db:
        existing = _load_db_existing(args.db)
        if existing is not None:
            overlap = len(set(by_id) & existing.pop("odaily_id_set"))
            existing["archive_ids_already_in_db"] = overlap
            existing["backfillable_unique_ids"] = len(by_id) - overlap
            summary["dal_existing"] = existing

    if args.write:
        write_before_s = _parse_day(args.write_before)
        rows = build_news_count_rows(by_id, write_before_s)
        summary["write_before_utc"] = _fmt(write_before_s)
        summary["write"] = write_news_count_rows(args.db, rows, write_before_s)

    coverage_ok = covered_days >= args.window_days * 0.95 and summary["window_articles"] > 0
    summary["verdict"] = (
        f"FEASIBLE: {covered_days}/{args.window_days} 天有新闻，" f"{len(pub_win)} 条可回填"
        if coverage_ok
        else f"NOT_ENOUGH: 仅 {covered_days}/{args.window_days} 天有新闻"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
