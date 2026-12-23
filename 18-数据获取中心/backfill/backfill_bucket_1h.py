#!/usr/bin/env python3
"""回填「全桶 1H 价格序列」到 29 事件驱动所消费的 klines 共享缓存。

背景：29 的 24h 标签长期由日线 bar 锚定（``shadow_replay.load_price_series`` 对每个桶
取「结束更晚」的源，日线 19-DB 常赢过陈旧的本地小时线），事件后的小时级反应被糊掉。
本脚本只解决「原料分辨率」，不做任何统计判断。

桶 → 标的/数据源（与 ``event_driven/shadow_replay.BUCKET_LEADER`` 对齐）：

    crypto_l1l2  BTC    Binance BTCUSDT   1h（可覆盖 1400d+）
    crypto_l3l4  DOGE   Binance DOGEUSDT  1h（可覆盖 1400d+）
    precious_metal     XAU    Yahoo GC=F    1h（期货代理，现货无免费小时线）
    industrial_metal   XCU    Yahoo HG=F    1h（期货代理）
    energy             CL     Yahoo CL=F    1h（期货代理）
    us_index           US500  Yahoo ^GSPC   1h（仅常规时段）
    us_etf             SPY    Yahoo SPY     1h（含盘前盘后）
    us_stock           NVDA   Yahoo NVDA    1h（含盘前盘后）
    fx                 DXY    Yahoo DX-Y.NYB 1h

Yahoo 限制：chart 1h 最多约 730d；且本机/云端直连 Yahoo 均返回 429，故走 r.jina.ai
只读代理（与 ``backfill_macro_surprise.py`` 同一手法）。代理失败按标的跳过，不造数。

输出：``<out-dir>/<SYMBOL>_1H.csv``，schema 与既有文件一致
（``timestamp,open,high,low,close,volume``，timestamp 为 UTC ISO8601）。

幂等：按小时时间戳合并（新数据覆盖同键旧值），重跑不改历史。
防错拼：目标文件已存在且与新数据重叠 ≥20 根、收盘价中位数相对差 >1% → 判为
「不同口径的同一标的」，默认不写盘只报 conflict（需人工确认后加 --allow-level-shift
才允许整文件替换），避免把两种价格基准缝在一起。

用法（本地，只写 klines 缓存，不碰生产库）：
    python3 18-数据获取中心/backfill/backfill_bucket_1h.py --days 1500
    python3 18-数据获取中心/backfill/backfill_bucket_1h.py --symbols BTC,XAU --dry-run
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = _REPO / "11-易经推理系统" / "scripts" / "data" / "klines"
DEFAULT_META = _REPO / "18-数据获取中心" / "backfill" / "bucket_1h_meta.json"

BINANCE_KLINES = "https://api.binance.com/api/v3/klines"
YAHOO_CHART = "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}"
JINA_PREFIX = "https://r.jina.ai/"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/125.0 Safari/537.36"
HOUR = 3600
PAGE_LIMIT = 1000
LEVEL_SHIFT_TOL = 0.01
MIN_OVERLAP = 20
YAHOO_MAX_DAYS = 730

SYMBOLS: dict[str, dict] = {
    "BTC": {"bucket": "crypto_l1l2", "source": "binance", "symbol": "BTCUSDT"},
    "DOGE": {"bucket": "crypto_l3l4", "source": "binance", "symbol": "DOGEUSDT"},
    "XAU": {"bucket": "precious_metal", "source": "yahoo", "symbol": "GC=F", "proxy": "futures"},
    "XCU": {"bucket": "industrial_metal", "source": "yahoo", "symbol": "HG=F", "proxy": "futures"},
    "CL": {"bucket": "energy", "source": "yahoo", "symbol": "CL=F", "proxy": "futures"},
    "US500": {"bucket": "us_index", "source": "yahoo", "symbol": "^GSPC"},
    "SPY": {"bucket": "us_etf", "source": "yahoo", "symbol": "SPY", "prepost": True},
    "NVDA": {"bucket": "us_stock", "source": "yahoo", "symbol": "NVDA", "prepost": True},
    "DXY": {"bucket": "fx", "source": "yahoo", "symbol": "DX-Y.NYB"},
}


def _fetch(url: str, *, retries: int = 3, timeout: int = 120) -> str:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": UA, "Accept": "text/plain, application/json"}
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last = error
            time.sleep(4 * (attempt + 1))
    raise RuntimeError(f"fetch failed: {url[:120]}: {last}")


def _now_hour() -> int:
    return int(time.time()) // HOUR * HOUR


def fetch_binance(symbol: str, days: int) -> list[tuple[int, float, float, float, float, float]]:
    """Binance 1h 分页（1000 根/请求）；单页失败重试，仍失败则保留已得部分。"""
    start = _now_hour() - int(days) * 24 * HOUR
    end = _now_hour()
    cursor = start
    bars: dict[int, tuple[int, float, float, float, float, float]] = {}
    pages = failures = 0
    while cursor < end:
        url = (
            f"{BINANCE_KLINES}?symbol={symbol}&interval=1h&limit={PAGE_LIMIT}"
            f"&startTime={cursor * 1000}"
        )
        payload = None
        for attempt in range(3):
            try:
                payload = json.loads(_fetch(url, timeout=60))
                break
            except Exception as error:  # noqa: BLE001 — FAIL-OPEN，保留已拉部分
                failures += 1
                print(f"  [{symbol}] page fail ({error})", file=sys.stderr, flush=True)
                time.sleep(2.0 * (attempt + 1))
        if not isinstance(payload, list) or not payload:
            break
        for row in payload:
            ts = int(row[0]) // 1000 // HOUR * HOUR
            if ts < start or ts > end:
                continue
            bars[ts] = (
                ts,
                float(row[1]),
                float(row[2]),
                float(row[3]),
                float(row[4]),
                float(row[5] or 0.0),
            )
        nxt = int(payload[-1][0]) // 1000 // HOUR * HOUR + HOUR
        if nxt <= cursor:
            break
        cursor = nxt
        pages += 1
        time.sleep(0.25)
    print(
        f"  [{symbol}] binance pages={pages} bars={len(bars)} failures={failures}",
        file=sys.stderr,
        flush=True,
    )
    return [bars[key] for key in sorted(bars)]


def fetch_yahoo(spec: dict, days: int) -> list[tuple[int, float, float, float, float, float]]:
    """Yahoo chart 1h，经 r.jina.ai 只读代理（直连 429）。"""
    quoted = urllib.parse.quote(spec["symbol"], safe="")
    # Yahoo chart 1h 硬上限 730d：超出会返回 Unprocessable Entity
    span = min(int(days), YAHOO_MAX_DAYS)
    target = f"{YAHOO_CHART.format(symbol=quoted)}?range={span}d&interval=1h"
    if spec.get("prepost"):
        target += "&includePrePost=true"
    text = _fetch(JINA_PREFIX + target, timeout=180)
    start = text.find('{"chart"')
    if start < 0:
        raise RuntimeError(f"jina payload without chart json: {text[:120]!r}")
    payload = json.loads(text[start:])
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise RuntimeError(f"yahoo error: {chart['error']}")
    result = (chart.get("result") or [None])[0]
    if not result:
        raise RuntimeError("yahoo empty result")
    stamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []
    bars: dict[int, tuple[int, float, float, float, float, float]] = {}
    for index, stamp in enumerate(stamps):
        close = closes[index] if index < len(closes) else None
        if close is None:
            continue
        ts = int(stamp) // HOUR * HOUR
        open_ = opens[index] if index < len(opens) and opens[index] is not None else close
        high = highs[index] if index < len(highs) and highs[index] is not None else close
        low = lows[index] if index < len(lows) and lows[index] is not None else close
        volume = volumes[index] if index < len(volumes) and volumes[index] is not None else 0.0
        bars[ts] = (ts, float(open_), float(high), float(low), float(close), float(volume))
    print(f"  [{spec['symbol']}] yahoo bars={len(bars)}", file=sys.stderr, flush=True)
    return [bars[key] for key in sorted(bars)]


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(sep=" ")


def _read_existing(path: Path) -> dict[int, tuple[int, float, float, float, float, float]]:
    if not path.is_file():
        return {}
    rows: dict[int, tuple[int, float, float, float, float, float]] = {}
    with path.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            raw = (row.get("timestamp") or "").strip()
            if not raw:
                continue
            try:
                moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
                close = float(row["close"])
            except (ValueError, KeyError, TypeError):
                continue
            ts = int(moment.timestamp()) // HOUR * HOUR
            rows[ts] = (
                ts,
                float(row.get("open") or close),
                float(row.get("high") or close),
                float(row.get("low") or close),
                close,
                float(row.get("volume") or 0.0),
            )
    return rows


def _level_shift(existing: dict[int, tuple], fresh: list[tuple]) -> tuple[float, int]:
    """重叠区间的收盘价中位数相对差与重叠根数。"""
    diffs: list[float] = []
    for bar in fresh:
        old = existing.get(bar[0])
        if old is None or old[4] <= 0:
            continue
        diffs.append(abs(bar[4] / old[4] - 1.0))
    if not diffs:
        return 0.0, 0
    return statistics.median(diffs), len(diffs)


def _write(path: Path, bars: dict[int, tuple]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for ts in sorted(bars):
            _, open_, high, low, close, volume = bars[ts]
            writer.writerow([_iso(ts), open_, high, low, close, volume])


def backfill_one(
    name: str,
    spec: dict,
    *,
    days: int,
    out_dir: Path,
    allow_level_shift: bool,
    dry_run: bool,
) -> dict:
    path = out_dir / f"{name}_1H.csv"
    result: dict = {"bucket": spec["bucket"], "source": spec["source"], "file": str(path)}
    if spec.get("proxy"):
        result["proxy"] = spec["proxy"]
    try:
        if spec["source"] == "binance":
            fresh = fetch_binance(spec["symbol"], days)
        else:
            fresh = fetch_yahoo(spec, days)
    except Exception as error:  # noqa: BLE001 — 单源失败不阻塞其它标的
        result.update({"status": "fetch_failed", "error": str(error)[:200]})
        return result
    if not fresh:
        result.update({"status": "empty"})
        return result

    existing = _read_existing(path)
    shift, overlap = _level_shift(existing, fresh)
    result.update(
        {
            "fresh_bars": len(fresh),
            "existing_bars": len(existing),
            "overlap_bars": overlap,
            "overlap_median_rel_diff": round(shift, 6),
        }
    )
    conflict = overlap >= MIN_OVERLAP and shift > LEVEL_SHIFT_TOL
    if conflict and not allow_level_shift:
        result.update(
            {
                "status": "conflict_needs_review",
                "note": "同一标的两种价格口径，未写盘；确认后加 --allow-level-shift 整文件替换",
            }
        )
        return result

    merged = dict(existing) if not conflict else {}
    for bar in fresh:
        merged[bar[0]] = bar
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, merged)
    stamps = sorted(merged)
    span_days = (stamps[-1] - stamps[0]) / 86400.0 if len(stamps) > 1 else 0.0
    result.update(
        {
            "status": "replaced" if conflict else ("written" if not dry_run else "dry_run"),
            "total_bars": len(merged),
            "first": _iso(stamps[0]),
            "last": _iso(stamps[-1]),
            "span_days": round(span_days, 1),
        }
    )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="全桶 1H 价格序列回填（crypto=Binance / 其余=Yahoo）"
    )
    parser.add_argument("--days", type=int, default=1500, help="回看天数（Yahoo 实际上限约 730d）")
    parser.add_argument("--symbols", default=",".join(SYMBOLS), help="逗号分隔的标的名")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--meta", default=str(DEFAULT_META))
    parser.add_argument(
        "--allow-level-shift",
        action="store_true",
        help="价格口径与既有文件不一致时也用新源整文件替换（默认拒写）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只拉取与比对，不写 CSV")
    args = parser.parse_args(argv)

    names = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    unknown = [name for name in names if name not in SYMBOLS]
    if unknown:
        print(f"[ERROR] 未知标的: {unknown}（可选: {list(SYMBOLS)}）", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir)
    results: dict[str, dict] = {}
    for name in names:
        print(f"[{name}] {SYMBOLS[name]['source']} {SYMBOLS[name]['symbol']}", flush=True)
        results[name] = backfill_one(
            name,
            SYMBOLS[name],
            days=args.days,
            out_dir=out_dir,
            allow_level_shift=args.allow_level_shift,
            dry_run=args.dry_run,
        )
        print(json.dumps(results[name], ensure_ascii=False), flush=True)

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "out_dir": str(out_dir),
        "days_requested": args.days,
        "symbols": results,
        "ok": [k for k, v in results.items() if v.get("status") in ("written", "replaced")],
        "conflict": [k for k, v in results.items() if v.get("status") == "conflict_needs_review"],
        "failed": [k for k, v in results.items() if v.get("status") in ("fetch_failed", "empty")],
    }
    meta_path = Path(args.meta)
    if not args.dry_run:
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("ok", "conflict", "failed")}, ensure_ascii=False))
    return 0 if summary["ok"] or summary["conflict"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
