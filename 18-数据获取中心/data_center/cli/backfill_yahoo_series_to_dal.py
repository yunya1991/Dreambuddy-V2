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
import gzip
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

# 多源兜底（2026-12-21）：Yahoo 对云端出口 IP 会整段 429，需要可切换的备源。
# sina_us 实测覆盖良好：XLK 5525 行(2005→今)、XLE 6529(2001)、COPX 4193(2010)、NVDA 5831(1999)、CAT 11779(1980)。
SINA_SOURCE = "sina_us"
OKX_SOURCE = "okx_tokenized"
# 复权口径（2026-12-21）：只有 Yahoo 能给复权价（auto_adjust），必须落成独立 metric，
# 不能与原始收盘混在同一列——混写会让 20 年幅度对比系统性低估。
SOURCE_METRIC = {SOURCE: "close_adj", SINA_SOURCE: "close", OKX_SOURCE: "close"}
PRICE_TYPE = {SOURCE: "adjusted", SINA_SOURCE: "unadjusted", OKX_SOURCE: "unadjusted"}
# OKX 代币化美股（21 个标的里仅 4 个有对应现货对），历史自 2025-12 起，只作最后兜底。
OKX_STOCK_MAP = {"AAPL": "XAAPL", "MSFT": "XMSFT", "NVDA": "XNVDA", "TSLA": "XTSLA"}


def _fetch_sina(symbol: str, timeout: int = 20) -> list[tuple[int, float]]:
    """新浪美股日 K 兜底源：免费、无 key、按标的一次一请求（不易触发 Yahoo 式整段限频）。"""
    import urllib.request

    url = (
        "https://stock.finance.sina.com.cn/usstock/api/jsonp_v2.php/x/"
        f"US_MinKService.getDailyK?symbol={symbol.lower()}&___qn=3"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end <= start:
        return []
    payload = json.loads(raw[start : end + 1])
    by_day: dict[int, float] = {}
    for item in payload:
        try:
            value = float(item["c"])
            day = datetime.strptime(item["d"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except (KeyError, TypeError, ValueError):
            continue
        if value != value or value <= 0:
            continue
        by_day[int(day.timestamp())] = value
    return sorted(by_day.items())


def _fetch_okx(symbol: str, timeout: int = 20) -> list[tuple[int, float]]:
    """OKX 代币化美股兜底源（仅 AAPL/MSFT/NVDA/TSLA，历史很短）。"""
    inst = OKX_STOCK_MAP.get(symbol.upper())
    if not inst:
        return []
    import urllib.request

    by_day: dict[int, float] = {}
    before = ""
    for _ in range(30):  # 最多翻 30 页 ×100 根
        url = (
            "https://www.okx.com/api/v5/market/history-candles"
            f"?instId={inst}-USDT&bar=1D&limit=100"
        )
        if before:
            url += f"&after={before}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        data = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())["data"]
        if not data:
            break
        for row in data:
            ts, close = int(row[0]) // 1000, float(row[4])
            day = ts - ts % 86400
            by_day[day] = close
        before = data[-1][0]
    return sorted(by_day.items())


def _fetch_chain(
    symbol: str, range_: str, sources: list[str]
) -> tuple[list[tuple[int, float]], str | None]:
    """按 sources 顺序尝试，返回 (rows, 生效源)。全失败返回 ([], None)。"""
    errors: list[str] = []
    for name in sources:
        try:
            if name == "yahoo":
                rows = _fetch(symbol, range_)
            elif name == "sina":
                rows = _fetch_sina(symbol)
            elif name == "okx":
                rows = _fetch_okx(symbol)
            else:
                raise ValueError(f"未知源 {name}")
            if rows:
                return rows, {"yahoo": SOURCE, "sina": SINA_SOURCE, "okx": OKX_SOURCE}[name]
            errors.append(f"{name}:0")
        except Exception as exc:  # noqa: BLE001 - 单源失败继续降级
            errors.append(f"{name}:{type(exc).__name__}")
    if errors:
        print(f"[backfill] {symbol} 全源失败 {errors}", file=sys.stderr, flush=True)
    return [], None


def _fetch(symbol: str, range_: str = "max", timeout: int = 20) -> list[tuple[int, float]]:
    """拉取日频**复权**收盘价 → ``[(epoch_ts_midnight_utc, close_adj), ...]``。

    ``auto_adjust=True`` 是关键：sina/okx 都只能给原始收盘，长周期个股（AAPL 跨 1984→今）
    不复权会把 40 年收益低估数倍。复权价落 ``metric_name='close_adj'``，与原始 ``close`` 分开存。
    """
    import yfinance as yf

    df = yf.download(symbol, period=range_, interval="1d", progress=False, auto_adjust=True)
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
    source_by_symbol: dict[str, str] | None = None,
) -> dict:
    source_by_symbol = source_by_symbol or {}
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
            src = source_by_symbol.get(symbol, SOURCE)
            metric = SOURCE_METRIC.get(src, METRIC)
            before = conn.execute(
                "SELECT COUNT(*) FROM mm_metrics WHERE source=? AND sub_category=?",
                (src, symbol),
            ).fetchone()[0]
            conn.executemany(
                "INSERT OR REPLACE INTO mm_metrics "
                "(source, sub_category, metric_name, metric_value, timestamp) "
                "VALUES (?,?,?,?,?)",
                [(src, symbol, metric, val, ts) for ts, val in rows_by_symbol.get(symbol, [])],
            )
            conn.commit()
            after = conn.execute(
                "SELECT COUNT(*) FROM mm_metrics WHERE source=? AND sub_category=?",
                (src, symbol),
            ).fetchone()[0]
            span = conn.execute(
                "SELECT MIN(timestamp), MAX(timestamp) FROM mm_metrics "
                "WHERE source=? AND sub_category=?",
                (src, symbol),
            ).fetchone()
            stats[symbol] = {
                "source": src,
                "metric": metric,
                "price_type": PRICE_TYPE.get(src, "unadjusted"),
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
    parser.add_argument(
        "--sources",
        default="yahoo,sina,okx",
        help="源顺序，逗号分隔：yahoo → sina → okx（实测 Yahoo 会对云端 IP 整段 429）",
    )
    parser.add_argument("--dump-json", default=None, help="抓取结果落成 gz JSON 制品（不写库）")
    parser.add_argument(
        "--import-json", default=None, help="从制品导入（不抓取）：云端到 sina 不通时用"
    )
    args = parser.parse_args(argv)

    dst = Path(args.dst)
    sources = [s.strip().lower() for s in args.sources.split(",") if s.strip()]
    rows_by_symbol: dict[str, list[tuple[int, float]]] = {}
    source_by_symbol: dict[str, str] = {}
    failed: list[str] = []

    if args.import_json:
        with gzip.open(args.import_json, "rt", encoding="utf-8") as fh:
            artifact = json.load(fh)
        for symbol, rows in (artifact.get("series") or {}).items():
            rows_by_symbol[symbol] = [(int(ts), float(v)) for ts, v in rows]
            source_by_symbol[symbol] = (artifact.get("sources") or {}).get(symbol) or SOURCE
        failed = list(artifact.get("failed") or [])
        print(
            f"[backfill] import {args.import_json}: "
            f"{len(rows_by_symbol)} symbols / {sum(len(v) for v in rows_by_symbol.values())} rows",
            flush=True,
        )
        args.symbols = list(rows_by_symbol)

    for symbol in args.symbols if not args.import_json else []:
        rows, used = _fetch_chain(symbol, args.range, sources)
        rows_by_symbol[symbol] = rows
        if used:
            source_by_symbol[symbol] = used
            print(
                f"[backfill] {symbol}: {len(rows)} rows via {used}",
                flush=True,
            )
        else:
            failed.append(symbol)
        if args.sleep:
            time.sleep(args.sleep)

    if args.dump_json:
        Path(args.dump_json).parent.mkdir(parents=True, exist_ok=True)
        artifact = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "sources": source_by_symbol,
            "metrics": {s: SOURCE_METRIC.get(v, METRIC) for s, v in source_by_symbol.items()},
            "price_types": {
                s: PRICE_TYPE.get(v, "unadjusted") for s, v in source_by_symbol.items()
            },
            "failed": failed,
            "series": {
                s: [[ts, v] for ts, v in rows] for s, rows in rows_by_symbol.items() if rows
            },
        }
        with gzip.open(args.dump_json, "wt", encoding="utf-8") as fh:
            json.dump(artifact, fh, ensure_ascii=False)
        size_mb = Path(args.dump_json).stat().st_size / 1024 / 1024
        print(f"[backfill] dump -> {args.dump_json} ({size_mb:.2f} MB)", flush=True)
        if not args.apply:
            return 0

    total = sum(len(v) for v in rows_by_symbol.values())
    print(
        f"[backfill] total={total} failed={len(failed)} apply={args.apply} dst={dst}",
        flush=True,
    )
    if total == 0:
        print("  无可用记录（全部源未返回数据）")
        return 1
    if not args.apply:
        for symbol, rows in rows_by_symbol.items():
            if rows:
                first = datetime.fromtimestamp(rows[0][0], tz=timezone.utc).date()
                last = datetime.fromtimestamp(rows[-1][0], tz=timezone.utc).date()
                print(
                    f"  dry-run {symbol}: {len(rows)} rows, {first} .. {last} via {source_by_symbol.get(symbol)}"
                )
        return 0

    stats = apply_rows(
        dst,
        args.symbols,
        rows_by_symbol,
        backup=not args.no_backup,
        source_by_symbol=source_by_symbol,
    )
    print(f"  写入完成：{json.dumps(stats, ensure_ascii=False)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
