#!/usr/bin/env python3
"""增量回填币种日线 OHLC：交易所 → 19-DAL `mm_metrics`（`*_1d`，PIT 幂等）。

为什么需要：2026-11-15 的一次性日线回填（3,377 天）之后没有增量任务，
`BTC/USDT close_1d` 长期停在 2026-11-14，导致八维 C3 价格锚定图滞后约 25 天。
本脚本按库内每个 symbol 的 `MAX(close_1d)` 断点向前拉取，只写尚未入库的日线。

口径：
  - 日线复用 18 域 `data_center.market.price_source`（默认 Binance 现货，与既有
    `source=binance` 行保持一致；`--source okx` 会改变落库 source，需显式指定）；
  - 只写已收盘 bar；OHLC 校验：四腿>0、high>=max(open,close)、low<=min(open,close)；
  - timestamp = UTC 日 00:00 unix 秒，与既有 `*_1d` 口径一致；
  - `INSERT OR REPLACE` + vintage 追加，重复执行幂等；
  - 写库前必须 `.backup` 到 `19-数据访问层/data/backups/`（仅 `--apply` 触发）。

用法（云端，属主 luke）：
  sudo -n -u luke -H /home/luke/venv-trading/bin/python \\
    19-数据访问层/scripts/backfill_daily_ohlc_incremental.py --symbols BTC/USDT --days 120
  # 默认 dry-run；确认后追加 --apply 才备份并写库
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
DAL_ROOT = REPO_ROOT / "19-数据访问层"
DC_ROOT = REPO_ROOT / "18-数据获取中心"
for _p in (str(DAL_ROOT), str(DC_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from data_center.market.price_source import PriceSourceError, fetch_daily  # noqa: E402

from dreambuddy_dal.implementations.sqlite_unified.vintage import append_vintages  # noqa: E402

DEFAULT_DB = DAL_ROOT / "data" / "dreambuddy_core.db"
BACKUP_DIR = DAL_ROOT / "data" / "backups"
DAY_SEC = 86400
METRICS = ("open", "high", "low", "close", "volume")
INSERT_SQL = (
    "INSERT OR REPLACE INTO mm_metrics "
    "(source, sub_category, metric_name, metric_value, timestamp) VALUES (?,?,?,?,?)"
)


def latest_day(conn: sqlite3.Connection, symbol: str) -> int | None:
    """库内该 symbol 已入库的最新日线日（unix 秒）；无历史返回 None。"""
    row = conn.execute(
        "SELECT MAX(timestamp) FROM mm_metrics "
        "WHERE sub_category = ? AND metric_name = 'close_1d'",
        (symbol,),
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def _day_of(bar: dict) -> int:
    return int(bar["ts_ms"]) // 1000 // DAY_SEC * DAY_SEC


def _valid(bar: dict) -> bool:
    try:
        o, h, lo, c = (float(bar[k]) for k in ("open", "high", "low", "close"))
    except (KeyError, TypeError, ValueError):
        return False
    return o > 0 and h > 0 and lo > 0 and c > 0 and h >= max(o, c) and lo <= min(o, c)


def bars_to_rows(
    bars: Iterable[dict],
    symbol: str,
    *,
    last_day: int | None,
    default_source: str,
) -> tuple[list[tuple], int, int | None, int | None]:
    """日线 bar → mm_metrics 行；返回 (rows, dropped, first_day, last_day_out)。

    严格增量：仅保留 ``day > last_day`` 的已收盘 bar；不合法 bar 整天丢弃（不伪造）。
    """
    rows: list[tuple] = []
    dropped = 0
    first_day: int | None = None
    last_out: int | None = None
    for bar in bars:
        if not _valid(bar):
            dropped += 1
            continue
        day = _day_of(bar)
        if last_day is not None and day <= last_day:
            continue
        src = str(bar.get("source") or default_source)
        for name in METRICS:
            rows.append((src, symbol, f"{name}_1d", round(float(bar[name]), 8), day))
        first_day = day if first_day is None else min(first_day, day)
        last_out = day if last_out is None else max(last_out, day)
    return rows, dropped, first_day, last_out


def backup_db(db_path: Path) -> Path:
    """写前整库 `.backup`（sqlite backup API，避免直接拷贝不一致的 17GB 文件）。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dst_path = BACKUP_DIR / f"dreambuddy_core-daily_backfill_{stamp}.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dst_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dst_path


def run(
    db_path: Path,
    symbols: list[str],
    *,
    days: int = 120,
    source: str = "binance",
    apply: bool = False,
    backup_file: Path | None = None,
) -> dict:
    """拉取并（可选）写入增量日线；FAIL-OPEN，单 symbol 失败不阻塞其他。"""
    if not db_path.exists():
        raise FileNotFoundError(f"目标库不存在: {db_path}")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        plans = []
        for symbol in symbols:
            last = latest_day(conn, symbol)
            item = {"symbol": symbol, "last_before": last, "error": ""}
            try:
                result = fetch_daily(symbol, days=days, source=source)
                rows, dropped, first, last_out = bars_to_rows(
                    result.get("bars") or [],
                    symbol,
                    last_day=last,
                    default_source=result.get("source") or source,
                )
                item.update(
                    {
                        "fetched_bars": result.get("n_bars", 0),
                        "rows": len(rows),
                        "dropped_invalid": dropped,
                        "first_day": first,
                        "last_day": last_out,
                        "source": result.get("source"),
                    }
                )
                plans.append((item, rows))
            except (PriceSourceError, OSError, ValueError) as exc:
                item["error"] = f"{type(exc).__name__}: {exc}"
                plans.append((item, []))
    finally:
        conn.close()

    total_rows = sum(len(rows) for _, rows in plans)
    stats = {
        "db": str(db_path),
        "days": days,
        "source": source,
        "dry_run": not apply,
        "total_rows": total_rows,
        "symbols": [],
    }

    if not apply or total_rows == 0:
        stats["symbols"] = [item for item, _ in plans]
        return stats

    if backup_file is not None:
        if not backup_file.exists() or backup_file.stat().st_size == 0:
            raise FileNotFoundError(f"复用备份不存在或为空: {backup_file}")
        backup_path = backup_file
    else:
        backup_path = backup_db(db_path)
    stats["backup"] = str(backup_path)
    _write_with_retry(db_path, plans, stats["symbols"])
    stats["lock_retries"] = _LAST_RETRIES
    return stats


_LAST_RETRIES = 0


def _write_with_retry(
    db_path: Path,
    plans: list[tuple[dict, list[tuple]]],
    symbol_stats: list[dict],
    *,
    attempts: int = 5,
    base_sleep: float = 3.0,
) -> None:
    """写入增量行；云端常驻采集会持有写锁，用 busy_timeout + 指数退避重试。"""
    global _LAST_RETRIES
    _LAST_RETRIES = 0
    for attempt in range(attempts):
        conn = sqlite3.connect(str(db_path), timeout=30.0)
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            with conn:
                for _, rows in plans:
                    if rows:
                        conn.executemany(INSERT_SQL, rows)
                        append_vintages(conn, rows)
            symbol_stats.extend(item for item, _ in plans)
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt == attempts - 1:
                raise
            _LAST_RETRIES = attempt + 1
            time.sleep(base_sleep * (attempt + 1))
        finally:
            conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="增量回填币种日线 OHLC（幂等，写前备份）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--symbols", default="BTC/USDT", help="逗号分隔，如 BTC/USDT,ETH/USDT")
    parser.add_argument("--days", type=int, default=120, help="单次拉取回溯天数（覆盖断点即可）")
    parser.add_argument("--source", default="binance", choices=("binance", "okx"))
    parser.add_argument("--apply", action="store_true", help="备份并实际写库（默认 dry-run）")
    parser.add_argument(
        "--backup-file",
        default="",
        help="复用已存在的整库备份（本次写入前库未变更时可用，避免重复 19G 备份）",
    )
    args = parser.parse_args(argv)

    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    report = run(
        Path(args.db),
        symbols,
        days=args.days,
        source=args.source,
        apply=args.apply,
        backup_file=Path(args.backup_file) if args.backup_file else None,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
