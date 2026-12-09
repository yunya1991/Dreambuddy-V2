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


def run(
    db_path: str,
    *,
    years: int = 3,
    recent_days: int = 0,
    only=None,
    force: bool = False,
    dry_run=False,
) -> dict:
    wanted = {s.strip().upper() for s in (only or []) if s.strip()}
    if recent_days > 0:
        start = datetime.date.today() - datetime.timedelta(days=recent_days)
    else:
        start = datetime.date.today() - datetime.timedelta(days=365 * years)
    results = []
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
        try:
            if target["venue"] == "okx":
                rows = fetch_okx(target["inst"], start)
            else:
                rows = fetch_nasdaq(
                    target["inst"], target["assetclass"], start, datetime.date.today()
                )
        except Exception as exc:  # noqa: BLE001 - 单标的失败不阻塞其余
            rec["status"] = f"error:{type(exc).__name__}: {exc}"
            results.append(rec)
            continue
        rec["fetched"] = len(rows)
        if not dry_run and rows:
            from dreambuddy_dal.implementations.sqlite_unified.market_macro_impl import (
                SqliteMarketMacroRepository,
            )

            repo = SqliteMarketMacroRepository(os.path.abspath(db_path))
            source = "okx" if target["venue"] == "okx" else "nasdaq"
            for row in rows:
                ts = datetime.datetime.combine(row["date"], datetime.time(), datetime.UTC)
                repo.upsert_metric(source, symbol, "close_usd", row["close"], ts)
                if target["venue"] == "nasdaq" and float(row.get("volume") or 0) > 0:
                    repo.upsert_metric(source, symbol, "volume", row["volume"], ts)
                    repo.upsert_metric(source, symbol, "amount_usd", row["amount"], ts)
                rec["written"] += 1
        rec["status"] = "ok" if rows else "empty"
        results.append(rec)
    return {
        "ok": all(not str(r["status"]).startswith("error") for r in results),
        "dry_run": dry_run,
        "years": years,
        "start": start.isoformat(),
        "targets": results,
        "total_written": sum(r["written"] for r in results),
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
    args = parser.parse_args(argv)

    result = run(
        os.path.abspath(args.db),
        years=args.years,
        recent_days=args.recent_days,
        only=[s for s in args.only.split(",") if s.strip()],
        force=args.force,
        dry_run=args.dry_run,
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
        print(f"  total_written={result['total_written']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
