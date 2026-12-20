#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""代币池历史回填（G2-0）：config/token_registry.json → mm_metrics。

只补齐「已在交易池但 DAL 无价格序列」的标的，不覆盖已达标历史（默认 skip ≥250 天）。
数据源（与 backfill_cross_asset_leaders 同一套抓取器，免 Key）：
  - crypto / metal：OKX 现货 `{SYM}-USDT`（3 年日线）
  - stock：Nasdaq 公开 historical（3 年日线 + 成交量/成交额）
          例外 SPCX / SKHYNIX：OKX 代币化永续 `{SYM}-USDT-SWAP`（短历史，如实降级）
存储契约（与 leader_registry 一致）：sub_category=<SYM>, metric_name=close_usd。

幂等：INSERT OR REPLACE；可重复执行。生产写入只在云端执行（本地仅 --dry-run）。

用法：
  python3 scripts/backfill_token_pool.py --dry-run
  python3 scripts/backfill_token_pool.py --only BNB,UNI,MU --json
  python3 scripts/backfill_token_pool.py --force --years 3   # 全量重刷
  python3 scripts/backfill_token_pool.py --recent-days 10    # 每日增量（定时任务用）
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sqlite3
import sys
import time

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from backfill_cross_asset_leaders import (  # noqa: E402
    _DEFAULT_DB,
    fetch_nasdaq,
    fetch_okx,
)

_REPO_ROOT = os.path.dirname(os.path.dirname(_SCRIPT_DIR))
_REGISTRY_PATH = os.path.join(_REPO_ROOT, "config", "token_registry.json")
_OKX_ONLY_STOCKS = {"SPCX", "SKHYNIX"}
_MIN_DAYS = 250


def _load_tokens(path: str) -> list:
    try:
        data = json.loads(open(path, "r", encoding="utf-8").read())
    except (OSError, ValueError):
        return []
    out = []
    for token in data.get("tokens") or []:
        if not isinstance(token, dict) or not token.get("enabled", True):
            continue
        symbol = str(token.get("symbol") or "").strip().upper()
        if symbol:
            out.append({"symbol": symbol, "category": str(token.get("category") or "").lower()})
    return out


def _existing_days(db_path: str, symbol: str) -> int:
    if not os.path.isfile(db_path):
        return 0
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
        try:
            row = conn.execute(
                "SELECT COUNT(DISTINCT date(timestamp,'unixepoch')) FROM mm_metrics "
                "WHERE sub_category = ? AND metric_name = 'close_usd'",
                (symbol,),
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return 0
    return int((row or [0])[0] or 0)


def _resolve(token: dict) -> dict:
    symbol = token["symbol"]
    category = token["category"]
    if category in {"crypto", "metal"}:
        return {"venue": "okx", "inst": f"{symbol}-USDT", "assetclass": ""}
    if symbol in _OKX_ONLY_STOCKS:
        return {"venue": "okx", "inst": f"{symbol}-USDT-SWAP", "assetclass": ""}
    return {"venue": "nasdaq", "inst": symbol, "assetclass": "stocks"}


def _bulk_write(
    db_path: str, source: str, symbol: str, rows: list, with_volume: bool = False
) -> None:
    """单事务批量写 mm_metrics（+ 可选 vintage），避免逐行建连在并发写下 BUSY。

    生产库由多个常驻服务并发写；逐行 `upsert_metric` 每次新建连接 + 5s busy_timeout
    很容易被长事务打断。这里用 `BEGIN IMMEDIATE` + 120s busy_timeout 一次拿写锁，
    幂等写入（INSERT OR REPLACE / OR IGNORE），失败整体回滚。
    """
    conn = sqlite3.connect(os.path.abspath(db_path), timeout=120, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=120000")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS mm_metrics ("
            "source TEXT NOT NULL, sub_category TEXT NOT NULL, metric_name TEXT NOT NULL, "
            "metric_value REAL, timestamp INTEGER NOT NULL, "
            "PRIMARY KEY (source, sub_category, metric_name, timestamp)) WITHOUT ROWID"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_mm_metrics_query "
            "ON mm_metrics (sub_category, metric_name, timestamp)"
        )
        has_vintage = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mm_metric_vintages'"
            ).fetchone()
        )
        observed_at = int(datetime.datetime.now(datetime.UTC).timestamp())
        conn.execute("BEGIN IMMEDIATE")
        for row in rows:
            period_ts = int(
                datetime.datetime.combine(row["date"], datetime.time(), datetime.UTC).timestamp()
            )
            payload = [(symbol, "close_usd", row["close"], period_ts)]
            if with_volume and float(row.get("volume") or 0) > 0:
                payload.append((symbol, "volume", row["volume"], period_ts))
                payload.append((symbol, "amount_usd", row["amount"], period_ts))
            for sub, metric, value, ts in payload:
                conn.execute(
                    "INSERT OR REPLACE INTO mm_metrics "
                    "(source, sub_category, metric_name, metric_value, timestamp) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (source, sub, metric, float(value), ts),
                )
                if has_vintage:
                    conn.execute(
                        "INSERT OR IGNORE INTO mm_metric_vintages "
                        "(source, sub_category, metric_name, period_ts, observed_at, metric_value) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (source, sub, metric, ts, observed_at, float(value)),
                    )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def run(
    db_path: str,
    *,
    years: int = 3,
    recent_days: int = 0,
    only=None,
    force: bool = False,
    dry_run=False,
    budget_seconds: float = 0,
    venue_fail_limit: int = 3,
) -> dict:
    """按 token_registry 回填。

    budget_seconds>0：总采集预算，超时后剩余标的标记 skip_budget（已写数据保留）。
    venue_fail_limit>0：同一 venue 连续失败达上限即跳过剩余该 venue 标的（熔断），
    避免不可达数据源把日更窗口耗尽；0 表示关闭熔断。
    """
    wanted = {s.strip().upper() for s in (only or []) if s.strip()}
    if recent_days > 0:
        start = datetime.date.today() - datetime.timedelta(days=recent_days)
    else:
        start = datetime.date.today() - datetime.timedelta(days=365 * years)
    results = []
    deadline = time.monotonic() + budget_seconds if budget_seconds > 0 else None
    fail_streak: dict[str, int] = {}
    budget_exhausted = False
    for token in _load_tokens(_REGISTRY_PATH):
        symbol = token["symbol"]
        if wanted and symbol not in wanted:
            continue
        rec = {
            "symbol": symbol,
            "category": token["category"],
            "status": "",
            "fetched": 0,
            "written": 0,
        }
        days = _existing_days(db_path, symbol)
        # 历史回填模式：已达标默认跳过；增量模式（--recent-days）总是只抓近期窗口
        if days >= _MIN_DAYS and not force and recent_days <= 0:
            rec["status"] = f"skip_covered(n={days})"
            results.append(rec)
            continue
        target = _resolve(token)
        rec.update({"venue": target["venue"], "inst": target["inst"]})
        venue = target["venue"]
        if deadline is not None and time.monotonic() >= deadline:
            budget_exhausted = True
            rec["status"] = "skip_budget"
            results.append(rec)
            continue
        if venue_fail_limit > 0 and fail_streak.get(venue, 0) >= venue_fail_limit:
            rec["status"] = f"skip_circuit(consecutive_fail={fail_streak[venue]})"
            results.append(rec)
            continue
        try:
            if venue == "okx":
                rows = fetch_okx(target["inst"], start)
            else:
                rows = fetch_nasdaq(
                    target["inst"], target["assetclass"], start, datetime.date.today()
                )
        except Exception as exc:  # noqa: BLE001 - 单标的失败不阻塞其余
            fail_streak[venue] = fail_streak.get(venue, 0) + 1
            rec["status"] = f"error:{type(exc).__name__}: {exc}"
            results.append(rec)
            continue
        fail_streak[venue] = 0
        rec["fetched"] = len(rows)
        if not dry_run and rows:
            source = "okx" if target["venue"] == "okx" else "nasdaq"
            _bulk_write(db_path, source, symbol, rows, with_volume=target["venue"] == "nasdaq")
        rec["written"] = len(rows) if not dry_run else 0
        rec["status"] = "ok" if rows else "empty"
        results.append(rec)
    return {
        "ok": all(not str(r["status"]).startswith("error") for r in results),
        "dry_run": dry_run,
        "years": years,
        "start": start.isoformat(),
        "targets": results,
        "total_written": sum(r["written"] for r in results),
        "budget_exhausted": budget_exhausted,
        "circuit_open_venues": sorted(
            v for v, n in fail_streak.items() if venue_fail_limit > 0 and n >= venue_fail_limit
        ),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="代币池历史回填")
    parser.add_argument("--db", default=_DEFAULT_DB)
    parser.add_argument("--years", type=int, default=3)
    parser.add_argument("--recent-days", type=int, default=0, help="增量模式：只抓最近 N 天")
    parser.add_argument("--only", default="")
    parser.add_argument("--force", action="store_true", help="已有 ≥250 天也重刷")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--budget-seconds",
        type=float,
        default=0,
        help="总采集预算（秒），超时停止并保留已写数据；0=不限",
    )
    parser.add_argument(
        "--venue-fail-limit",
        type=int,
        default=3,
        help="同一 venue 连续失败次数上限，达到后跳过剩余该类标的；0=关闭熔断",
    )
    args = parser.parse_args(argv)

    result = run(
        os.path.abspath(args.db),
        years=args.years,
        recent_days=args.recent_days,
        only=[s for s in args.only.split(",") if s.strip()],
        force=args.force,
        dry_run=args.dry_run,
        budget_seconds=args.budget_seconds,
        venue_fail_limit=args.venue_fail_limit,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(
            f"[代币池回填] db={os.path.abspath(args.db)} dry_run={args.dry_run} since={result['start']}"
        )
        for rec in result["targets"]:
            print(
                f"  {rec['symbol']:9s} {rec.get('venue') or '-':7s} {rec['status']:28s} "
                f"n={rec['fetched']:5d} written={rec['written']:5d}"
            )
        if result["circuit_open_venues"]:
            print(
                f"  [熔断] venue={','.join(result['circuit_open_venues'])} "
                f"连续失败达 {args.venue_fail_limit} 次，已跳过剩余该类标的"
            )
        if result["budget_exhausted"]:
            print(f"  [预算] 已达 {args.budget_seconds:g}s 预算，剩余标的未执行")
        print(f"  total_written={result['total_written']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
