"""P0-3 长历史价格构建：把 OHLC 序列（CSV，如 11 域 BTC_1H.csv）规整为
``btc_closes_1h.json`` 兼容的收盘价数组，供训练面板使用。

- **只读输入、输出新文件**：不覆盖现有 ``data/btc_closes_1h.json``（253d），
  默认写 ``data/btc_closes_1h_long.json``，保持旧产物兼容。
- **去重**：同一时间戳重复行只保留最后一条（后写覆盖）。
- **连续性**：报告时间间隔断档/重复数量，便于判断是否可直接训练。
- 输出格式与既有 ``_load_closes`` 一致：JSON 数字数组。
- **增量刷新**（``append_latest_closes`` / ``--append-latest``）：从 Binance 1h
  K 线拉取最后时间戳之后的新收盘价并追加，写入 sidecar
  ``<out>.meta.json`` 记录最后 open 时间；幂等、剔除未收盘 K 线。

用法：
    cd 23-四层闭环自进化交易架构
    python3 -m dreambuddy_evolution.scripts.build_long_history_price \
        --csv ../11-易经推理系统/scripts/data/klines/BTC_1H.csv \
        --out data/btc_closes_1h_long.json --interval-hours 1
    python3 -m dreambuddy_evolution.scripts.build_long_history_price \
        --append-latest --out data/btc_closes_1h_long.json
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from dreambuddy_evolution.scripts.download_binance_klines import (
    INTERVAL_MS,
    PAGE_LIMIT,
    fetch_klines_page,
)


def _parse_ts(value: str) -> datetime:
    text = str(value).strip().replace("Z", "+00:00")
    return datetime.fromisoformat(text)


def dedupe_sorted_ohlc(rows: list[dict]) -> list[dict]:
    """按 ``timestamp`` 去重（后者覆盖）并升序排序。

    rows 每项需含 ``timestamp`` 与 ``close`` 字段。返回新列表，不改入参。
    """
    by_ts: dict[datetime, dict] = {}
    for row in rows:
        ts = row["timestamp"]
        if not isinstance(ts, datetime):
            ts = _parse_ts(ts)
        by_ts[ts] = {**row, "timestamp": ts}
    return [by_ts[ts] for ts in sorted(by_ts)]


def continuity_report(timestamps: list[datetime], interval_hours: float = 1.0) -> dict:
    """统计连续性与重复：返回 ``gaps`` / ``gap_points`` / ``duplicates`` / ``count``。"""
    if not timestamps:
        return {"count": 0, "gaps": 0, "gap_points": [], "duplicates": 0}
    expected = interval_hours * 3600.0
    gaps = 0
    gap_points: list[str] = []
    duplicates = 0
    for prev, cur in zip(timestamps, timestamps[1:], strict=False):
        delta = (cur - prev).total_seconds()
        if delta <= 0:
            duplicates += 1
        elif delta > expected * 1.5:
            gaps += 1
            gap_points.append(cur.isoformat())
    return {
        "count": len(timestamps),
        "gaps": gaps,
        "gap_points": gap_points[:10],
        "duplicates": duplicates,
    }


def build_closes_from_csv(
    csv_path: str,
    out_path: str,
    interval_hours: float = 1.0,
) -> dict:
    """读取 OHLC CSV → 去重排序 → 写收盘价 JSON，返回构建报告。"""
    src = Path(csv_path).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"CSV 不存在: {src}")

    rows: list[dict] = []
    with open(src, newline="") as f:
        reader = csv.DictReader(f)
        for raw in reader:
            if "close" not in raw or "timestamp" not in raw:
                raise ValueError("CSV 需包含 timestamp 与 close 列")
            close = raw.get("close")
            if close in (None, ""):
                continue
            rows.append({"timestamp": _parse_ts(raw["timestamp"]), "close": float(close)})

    ordered = dedupe_sorted_ohlc(rows)
    closes = [row["close"] for row in ordered]
    timestamps = [row["timestamp"] for row in ordered]

    out = Path(out_path).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w") as f:
        json.dump(closes, f)

    report = continuity_report(timestamps, interval_hours=interval_hours)
    report.update(
        {
            "out": str(out),
            "start": timestamps[0].isoformat() if timestamps else None,
            "end": timestamps[-1].isoformat() if timestamps else None,
        }
    )
    return report


def _meta_path(out: Path) -> Path:
    """sidecar 元数据路径（记录最后 open 时间，JSON 本身只有收盘价）."""
    return out.with_name(out.name + ".meta.json")


def append_latest_closes(
    path: str,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    end_ms: int | None = None,
    fetcher=None,
    now_ms: int | None = None,
) -> dict:
    """用 Binance K 线增量刷新收盘价 JSON（幂等、剔除未收盘 K 线）.

    Args:
        path: 收盘价 JSON（数字数组）。
        symbol/interval: Binance 交易对与周期。
        end_ms: 已知最后一根 K 线的 open 时间（毫秒）；None 时读 sidecar meta。
        fetcher: 可注入 ``(symbol, interval, start_ms, limit) -> list[list]``。
        now_ms: 当前时间（毫秒），用于剔除未收盘 K 线；None 用系统时间。

    Returns:
        dict: ``appended`` / ``count`` / ``last_open_ms`` / ``path``。
    """
    out = Path(path).expanduser()
    interval_ms = int(INTERVAL_MS[interval])
    closes: list[float] = []
    if out.exists():
        closes = [float(v) for v in json.loads(out.read_text())]

    meta = _meta_path(out)
    if end_ms is None:
        if not meta.exists():
            raise ValueError(
                f"缺少 {meta.name}（最后 open 时间）；请显式传 end_ms，"
                "或先用 --csv 重建长历史 JSON"
            )
        end_ms = int(json.loads(meta.read_text())["end_ms"])
    end_ms = int(end_ms)
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    fetch = fetcher or (
        lambda sym, itv, start, limit=PAGE_LIMIT: fetch_klines_page(sym, itv, start, limit)
    )

    cursor = end_ms + interval_ms
    last_open = end_ms
    appended = 0
    while True:
        page = fetch(symbol, interval, cursor, PAGE_LIMIT)
        if not page:
            break
        for kline in page:
            open_ms = int(kline[0])
            close = float(kline[4])
            close_ms = int(kline[6])
            if close_ms > now:  # 未收盘 → 丢弃，避免引入未来数据
                continue
            if open_ms <= last_open:  # 去重（重叠页/重复调用）
                continue
            closes.append(close)
            last_open = open_ms
            appended += 1
        next_cursor = int(page[-1][0]) + interval_ms
        if next_cursor <= cursor:  # 防游标不前进导致死循环
            break
        cursor = next_cursor

    if appended:
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_text(json.dumps(closes))
        tmp.replace(out)
    meta.write_text(
        json.dumps(
            {
                "interval": interval,
                "end_ms": last_open,
                "end_utc": datetime.fromtimestamp(last_open / 1000.0, tz=timezone.utc).isoformat(),
                "count": len(closes),
            }
        )
    )
    return {
        "path": str(out),
        "appended": appended,
        "count": len(closes),
        "last_open_ms": last_open,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="OHLC CSV → 收盘价 JSON（去重/连续性报告）")
    p.add_argument("--csv", help="输入 OHLC CSV（--append-latest 时不需要）")
    p.add_argument("--out", required=True)
    p.add_argument("--interval-hours", type=float, default=1.0)
    p.add_argument(
        "--append-latest", action="store_true", help="增量刷新：拉取最后时间戳之后的新 K 线"
    )
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--interval", default="1h")
    p.add_argument("--end-ts", default=None, help="ISO 时间；已知最后一根 K 线 open 时间")
    args = p.parse_args()

    if args.append_latest:
        end_ms = None
        if args.end_ts:
            end_ms = int(
                datetime.fromisoformat(args.end_ts.replace("Z", "+00:00")).timestamp() * 1000
            )
        report = append_latest_closes(
            args.out, symbol=args.symbol, interval=args.interval, end_ms=end_ms
        )
        print(f"[build_long_history_price] append {report}")
        return

    if not args.csv:
        p.error("--csv 必填（除非使用 --append-latest）")
    print(
        f"[build_long_history_price] {build_closes_from_csv(args.csv, args.out, args.interval_hours)}"
    )


if __name__ == "__main__":
    main()
