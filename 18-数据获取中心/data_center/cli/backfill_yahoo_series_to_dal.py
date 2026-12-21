"""backfill_yahoo_series_to_dal — Yahoo 长窗口日频价格幂等回填 19 DAL ``mm_metrics``。

用途（M2 回测数据补齐）：为 8 类资产配额提供长历史价格序列，
供后续 walk-forward 回测按月末聚合消费（本脚本只落日频原值，不做任何重采样）。

执行纪律（硬约束，同 ``backfill_fred_series_to_dal.py``）：
    * 回填一律在**云端**执行（43.160.201.117，DB 属主 luke）：
      ``sudo -n -u luke -H python3 -m data_center.cli.backfill_yahoo_series_to_dal --symbols SPY GLD --apply``
    * 写前自动 ``.backup`` 目标库到 19 ``data/backups/``（可用 ``--no-backup`` 关闭，仅限 dry-run/测试）。
    * **禁止**在本地对生产库执行；本地只用于 ``--dry-run`` 或临时库测试。
    * 幂等：``INSERT OR REPLACE`` 主键 ``(source, sub_category, metric_name, timestamp)``，
      可重复跑 / 挂定时任务。
    * 口径：``source="yahoo_long"``、``metric_name="close"``、``timestamp`` = 交易日 UTC 午夜；
      与 ``source="yfinance"``（5d 快照）互不覆盖。

用法：
    python -m data_center.cli.backfill_yahoo_series_to_dal                      # dry-run（默认清单）
    python -m data_center.cli.backfill_yahoo_series_to_dal --symbols SPY GLD     # 指定标的 dry-run
    python -m data_center.cli.backfill_yahoo_series_to_dal --apply               # 实际写入（先备份）
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DST = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
BACKUP_DIR = REPO_ROOT / "19-数据访问层" / "data" / "backups"

SOURCE = "yahoo_long"
METRIC = "close"
# 8 类资产代理 + 周期引擎（SPEC-64 §2.2）所需的板块 ETF 与龙头。
# 板块 ETF / 龙头均有 20 年以上历史（XLK 1998-12 起），足以覆盖多个基钦周期。
ASSET_PROXIES = ["SPY", "QQQ", "GLD", "CPER", "FXI", "MCHI", "IEF", "TLT"]
US_SECTORS = ["XLK", "XLE", "XLB", "XLI", "XLV", "XLF", "XLU", "XLP", "XLY", "XLC", "COPX"]
US_LEADERS = [
    "NVDA",
    "MSFT",
    "AAPL",
    "GOOGL",
    "AMZN",
    "META",
    "TSLA",
    "AVGO",
    "AMD",
    "MU",
    "ANET",
    "FCX",
    "AA",
    "NEM",
    "VST",
    "CEG",
    "LLY",
    "XOM",
    "CVX",
    "CAT",
]
DEFAULT_SYMBOLS = ASSET_PROXIES + US_SECTORS + US_LEADERS


def _fetch(symbol: str, range_: str = "max", timeout: int = 20) -> list[tuple[int, float]]:
    """拉取日频收盘价 → ``[(epoch_ts_midnight_utc, close), ...]``（按时间升序、同日去重）。

    数据源用 ``yfinance`` 库（18 域既有依赖，内部处理 cookie/crumb，避免裸 HTTP 429）。
    """
    import yfinance as yf

    df = yf.download(symbol, period=range_, interval="1d", progress=False, auto_adjust=False)
    if df is None or len(df) == 0:
        return []
    closes = df["Close"]
    if getattr(closes, "ndim", 1) > 1:  # 新版本 yfinance 返回多级列
        closes = closes.iloc[:, 0]
    by_day: dict[int, float] = {}
    for idx, raw in closes.items():
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value != value:  # NaN
            continue
        day = datetime(idx.year, idx.month, idx.day, tzinfo=timezone.utc)
        by_day[int(day.timestamp())] = value
    return sorted(by_day.items())


def apply_rows(
    dst: Path,
    symbols: list[str],
    rows_by_symbol: dict[str, list[tuple[int, float]]],
    *,
    backup: bool,
) -> dict:
    if backup:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        tag = "_".join(symbols)[:40]
        backup_path = BACKUP_DIR / f"dreambuddy_core-yahoo_long_backfill_{tag}.{stamp}.db"
        src_conn = sqlite3.connect(f"file:{dst.as_posix()}?mode=ro", uri=True)
        dst_conn = sqlite3.connect(backup_path)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        print(f"  backup -> {backup_path.name}", flush=True)
    conn = sqlite3.connect(dst)
    try:
        stats: dict = {}
        for symbol in symbols:
            before = conn.execute(
                "SELECT COUNT(*) FROM mm_metrics WHERE source=? AND sub_category=?",
                (SOURCE, symbol),
            ).fetchone()[0]
            conn.executemany(
                "INSERT OR REPLACE INTO mm_metrics "
                "(source, sub_category, metric_name, metric_value, timestamp) "
                "VALUES (?,?,?,?,?)",
                [(SOURCE, symbol, METRIC, val, ts) for ts, val in rows_by_symbol.get(symbol, [])],
            )
            conn.commit()
            after = conn.execute(
                "SELECT COUNT(*) FROM mm_metrics WHERE source=? AND sub_category=?",
                (SOURCE, symbol),
            ).fetchone()[0]
            span = conn.execute(
                "SELECT MIN(timestamp), MAX(timestamp) FROM mm_metrics "
                "WHERE source=? AND sub_category=?",
                (SOURCE, symbol),
            ).fetchone()
            stats[symbol] = {
                "before": before,
                "after": after,
                "min_ts": span[0],
                "max_ts": span[1],
            }
    finally:
        conn.close()
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Yahoo 长窗口日频价格幂等回填 → 19 mm_metrics")
    parser.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS, help="Yahoo tickers")
    parser.add_argument("--range", default="max", help="yfinance period，如 max / 10y")
    parser.add_argument("--dst", default=str(DEFAULT_DST))
    parser.add_argument("--apply", action="store_true", help="实际写入（默认 dry-run）")
    parser.add_argument(
        "--no-backup", action="store_true", help="跳过 .backup（仅建议 dry-run/测试）"
    )
    parser.add_argument("--sleep", type=float, default=1.0, help="每个标的间隔秒数（防限流）")
    args = parser.parse_args(argv)

    dst = Path(args.dst)
    rows_by_symbol: dict[str, list[tuple[int, float]]] = {}
    failed: list[str] = []
    for symbol in args.symbols:
        try:
            rows_by_symbol[symbol] = _fetch(symbol, args.range)
            print(
                f"[yahoo_backfill] {symbol}: fetched {len(rows_by_symbol[symbol])} rows",
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001 - 单标的失败不阻断其余标的
            rows_by_symbol[symbol] = []
            failed.append(symbol)
            print(f"[yahoo_backfill] {symbol}: FAILED — {exc}", file=sys.stderr, flush=True)
        if args.sleep:
            time.sleep(args.sleep)

    total = sum(len(v) for v in rows_by_symbol.values())
    print(
        f"[yahoo_backfill] total={total} failed={len(failed)} apply={args.apply} dst={dst}",
        flush=True,
    )
    if total == 0:
        print("  无可用记录（Yahoo 端点未返回数据或全部失败）")
        return 1
    if not args.apply:
        for symbol, rows in rows_by_symbol.items():
            if rows:
                first = datetime.fromtimestamp(rows[0][0], tz=timezone.utc).date()
                last = datetime.fromtimestamp(rows[-1][0], tz=timezone.utc).date()
                print(f"  dry-run {symbol}: {len(rows)} rows, {first} .. {last}")
        return 0

    stats = apply_rows(dst, args.symbols, rows_by_symbol, backup=not args.no_backup)
    print(f"  写入完成：{json.dumps(stats, ensure_ascii=False)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
