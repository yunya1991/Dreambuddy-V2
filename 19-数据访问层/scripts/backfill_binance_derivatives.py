#!/usr/bin/env python3
"""Binance 衍生品历史回填（延长 C1 至 ≥300 天，幂等，只写目标表）.

原因：OKX rubik 的 OI/多空比/taker 只返回最近窗口，无法覆盖 300 天。
Binance futures/data 提供 startTime/endTime 分页，可补齐历史。

写入（与 OKX 回填同构，含 PIT 三列）：
    mm_funding_rate / mm_open_interest / mm_long_short_ratio / mm_taker_volume

口径：
    - funding 8h，published=available=ts
    - OI / 多空比 / taker 为日线桶，available=ts+86400（收盘后可用）
    - OI 同时保留 coin 量(open_interest) 与 USDT 名义(oi_sum_value)
    - 强平不在本脚本（OKX 仅最近窗口，历史来源另行立项）

用法：
    python scripts/backfill_binance_derivatives.py --dst data/dreambuddy_core.db --days 400
    python scripts/backfill_binance_derivatives.py --symbols BTC --days 30 --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DST = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
ASSET_REGISTRY = REPO_ROOT / "40-周期神经网络系统" / "asset_classes.py"
BASE = "https://fapi.binance.com"
TIMEOUT = 20


def _get(path: str, params: dict, retries: int = 3):
    last = None
    for i in range(retries):
        try:
            r = requests.get(BASE + path, params=params, timeout=TIMEOUT)
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code} {r.text[:120]}"
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
        time.sleep(1.0 * (i + 1))
    print(f"    [warn] {path} {params.get('symbol')} -> {last}")
    return []


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rev(symbol: str, ts: int, payload) -> str:
    return hashlib.sha256(f"binance|{symbol}|{ts}|{payload}".encode()).hexdigest()[:16]


def load_members() -> list[str]:
    import importlib.util

    spec = importlib.util.spec_from_file_location("asset_classes", ASSET_REGISTRY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return list(mod.ASSET_CLASSES["crypto"]["members"])


def fetch_funding(symbol: str, start_ms: int, end_ms: int) -> list[dict]:
    out, cursor = [], start_ms
    for _ in range(12):
        data = _get(
            "/fapi/v1/fundingRate",
            {"symbol": f"{symbol}USDT", "startTime": cursor, "endTime": end_ms, "limit": 1000},
        )
        if not isinstance(data, list) or not data:
            break
        out.extend(data)
        cursor = int(data[-1]["fundingTime"]) + 1
        if len(data) < 1000:
            break
        time.sleep(0.15)
    return out


def fetch_daily(path: str, symbol: str, start_ms: int, end_ms: int) -> list[dict]:
    data = _get(
        path,
        {
            "symbol": f"{symbol}USDT",
            "period": "1d",
            "startTime": start_ms,
            "endTime": end_ms,
            "limit": 500,
        },
    )
    return data if isinstance(data, list) else []


def rows_for(symbol: str, days: int) -> dict[str, list[tuple]]:
    now = _now_iso()
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - days * 86400 * 1000
    out: dict[str, list[tuple]] = {k: [] for k in ("funding", "oi", "ls", "taker")}

    for p in fetch_funding(symbol, start_ms, end_ms):
        try:
            ts = int(p["fundingTime"]) // 1000
            rate = float(p["fundingRate"])
        except (KeyError, ValueError):
            continue
        out["funding"].append(
            (symbol, ts, rate, 8.0, json.dumps(p)[:2000], now, ts, ts, _rev(symbol, ts, p))
        )

    for p in []:  # Binance OI 仅 30 天且禁用 startTime，避免覆盖 OKX 长序列
        try:
            ts = int(p["timestamp"]) // 1000
            oi = float(p["sumOpenInterest"])
            oi_usd = float(p.get("sumOpenInterestValue") or 0)
        except (KeyError, ValueError):
            continue
        out["oi"].append(
            (
                symbol,
                ts,
                oi,
                None,
                json.dumps(p)[:2000],
                now,
                oi_usd,
                ts,
                ts + 86400,
                _rev(symbol, ts, p),
            )
        )

    for p in []:  # Binance 多空比仅 30 天，保留 OKX 180 天序列
        try:
            ts = int(p["timestamp"]) // 1000
            ratio = float(p["longShortRatio"])
            la = float(p.get("longAccount") or 0)
            sa = float(p.get("shortAccount") or 0)
        except (KeyError, ValueError):
            continue
        out["ls"].append(
            (
                symbol,
                ts,
                ratio,
                la,
                sa,
                json.dumps(p)[:2000],
                now,
                ts,
                ts + 86400,
                _rev(symbol, ts, p),
            )
        )

    for p in []:  # Binance taker 仅 30 天，保留 OKX 72 天序列
        try:
            ts = int(p["timestamp"]) // 1000
            buy, sell = float(p["buyVol"]), float(p["sellVol"])
            ratio = float(p.get("buySellRatio") or (buy / sell if sell else 0))
        except (KeyError, ValueError):
            continue
        out["taker"].append(
            (
                symbol,
                ts,
                buy,
                sell,
                ratio,
                json.dumps(p)[:2000],
                now,
                buy - sell,
                ts,
                ts + 86400,
                _rev(symbol, ts, p),
            )
        )
    return out


INSERTS = {
    "funding": (
        "mm_funding_rate",
        "INSERT OR REPLACE INTO mm_funding_rate (symbol,timestamp,funding_rate,funding_interval_hours,"
        "raw_payload,ingested_at,published_at,available_at,revision_id) VALUES (?,?,?,?,?,?,?,?,?)",
    ),
    "oi": (
        "mm_open_interest",
        "INSERT OR REPLACE INTO mm_open_interest (symbol,timestamp,open_interest,oi_change_pct_24h,"
        "raw_payload,ingested_at,oi_sum_value,published_at,available_at,revision_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
    ),
    "ls": (
        "mm_long_short_ratio",
        "INSERT OR REPLACE INTO mm_long_short_ratio (symbol,timestamp,long_short_ratio,long_accounts,"
        "short_accounts,raw_payload,ingested_at,published_at,available_at,revision_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
    ),
    "taker": (
        "mm_taker_volume",
        "INSERT OR REPLACE INTO mm_taker_volume (symbol,timestamp,taker_buy_vol,taker_sell_vol,"
        "taker_buy_sell_ratio,raw_payload,ingested_at,taker_vol_diff,published_at,available_at,revision_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
    ),
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dst", default=str(DEFAULT_DST))
    ap.add_argument("--symbols", default="")
    ap.add_argument("--days", type=int, default=400)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    symbols = args.symbols.split(",") if args.symbols else load_members()
    totals = dict.fromkeys(INSERTS, 0)
    con = None if args.dry_run else sqlite3.connect(args.dst)
    try:
        for sym in symbols:
            rows = rows_for(sym, args.days)
            counts = {k: len(v) for k, v in rows.items()}
            print(f"  {sym:6s} " + " ".join(f"{k}={v}" for k, v in counts.items()), flush=True)
            if con is not None:
                for key, (_table, sql) in INSERTS.items():
                    if rows[key]:
                        con.executemany(sql, rows[key])
                        totals[key] += len(rows[key])
                con.commit()
            else:
                for k, v in counts.items():
                    totals[k] += v
            time.sleep(0.2)
    finally:
        if con is not None:
            con.close()
    print(
        json.dumps(
            {
                "symbols": len(symbols),
                "days": args.days,
                "written": totals,
                "dry_run": args.dry_run,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
