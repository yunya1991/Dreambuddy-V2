"""P0-3 长历史价格构建：把 OHLC 序列（CSV，如 11 域 BTC_1H.csv）规整为
``btc_closes_1h.json`` 兼容的收盘价数组，供训练面板使用。

- **只读输入、输出新文件**：不覆盖现有 ``data/btc_closes_1h.json``（253d），
  默认写 ``data/btc_closes_1h_long.json``，保持旧产物兼容。
- **去重**：同一时间戳重复行只保留最后一条（后写覆盖）。
- **连续性**：报告时间间隔断档/重复数量，便于判断是否可直接训练。
- 输出格式与既有 ``_load_closes`` 一致：JSON 数字数组。

用法：
    cd 23-四层闭环自进化交易架构
    python3 -m dreambuddy_evolution.scripts.build_long_history_price \
        --csv ../11-易经推理系统/scripts/data/klines/BTC_1H.csv \
        --out data/btc_closes_1h_long.json --interval-hours 1
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path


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


def main() -> None:
    p = argparse.ArgumentParser(description="OHLC CSV → 收盘价 JSON（去重/连续性报告）")
    p.add_argument("--csv", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--interval-hours", type=float, default=1.0)
    args = p.parse_args()
    print(
        f"[build_long_history_price] {build_closes_from_csv(args.csv, args.out, args.interval_hours)}"
    )


if __name__ == "__main__":
    main()
