#!/usr/bin/env python3
"""验证区 V1 · 龙头资产统计（只读，零写盘）。

供 `/api/cycle/leaders` 调用：按「层 → 代表资产」输出近 1 年读数，供「四周期嵌套理论」
子页的验证区做旁证展示。

数据源（与「数据研究 · 技术图表 › 核心资产走势」同源）：
    19-数据访问层/data/dreambuddy_core.db 的 mm_metrics 日频序列，
    统一经 54/L1 龙头注册表 `l1agg.align.load_leader` 取数（跨资产口径唯一）。

口径：
    - unit=pct（价格类）：近 1y = 首末收盘相对变化（%）；距 52 周高 = 最新/窗口最高 − 1（%）
    - unit=pp（利率类）：近 1y = 收益率点位变化（百分点）；距 52 周高 = 最新 − 窗口最高（百分点）
    - 窗口不足 1y（如新上市/新采集标的）不补齐、不前向填充，标 partial 并给出实际 span_days

红线：只读、不写任何文件或表、不计权、不产方向；单标的失败 fail-open 为 degraded。
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

SCHEMA = "cycle_leader_stats/v1"

REPO = Path(__file__).resolve().parents[2]
DEFAULT_DB = Path(
    os.environ.get("DREAMBUDDY_CORE_DB") or (REPO / "19-数据访问层" / "data" / "dreambuddy_core.db")
)

# (龙头注册表 symbol, 展示名, 对应层, 单位)
ASSETS = (
    ("BTC", "BTC", "基钦 · 流动性", "pct"),
    ("NVDA", "NVDA", "康波 · 技术簇", "pct"),
    ("XAU", "黄金", "康波 · 萧条", "pct"),
    ("XCU", "铜", "朱格拉 · 设备", "pct"),
    ("US10Y", "10Y 美债", "库兹涅茨 · 利率", "pp"),
)
WINDOW_DAYS = 365
MIN_POINTS = 20
PARTIAL_SPAN_DAYS = 330


def _round2(value: float) -> float:
    return round(value, 2)


def _span_days(first: str, last: str) -> int | None:
    try:
        return (date.fromisoformat(last) - date.fromisoformat(first)).days
    except ValueError:
        return None


def build_row(
    db_path: str,
    symbol: str,
    label: str,
    layer: str,
    unit: str,
    window_days: int,
) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "symbol": symbol,
        "label": label,
        "layer": layer,
        "unit": unit,
        "last": None,
        "ret_1y": None,
        "dist_52w": None,
        "as_of": None,
        "since": None,
        "span_days": None,
        "partial": False,
        "points": 0,
        "degraded": None,
    }
    try:
        from l1agg.align import load_leader

        series = load_leader(db_path, symbol, days=window_days)
    except Exception as exc:  # noqa: BLE001 — 单标的失败不阻塞其余标的
        row["degraded"] = f"{type(exc).__name__}: {exc}"[:160]
        return row

    dates = sorted(series)
    values = [float(series[d]) for d in dates]
    if len(values) < MIN_POINTS:
        row.update(
            as_of=dates[-1] if dates else None, points=len(values), degraded="insufficient_points"
        )
        return row

    first_date, last_date = dates[0], dates[-1]
    last = values[-1]
    highest = max(values)
    span = _span_days(first_date, last_date)

    if unit == "pp":
        ret = _round2(last - values[0])
        dist = _round2(last - highest)
    else:
        ret = _round2((last / values[0] - 1) * 100) if values[0] else None
        dist = _round2((last / highest - 1) * 100) if highest else None

    row.update(
        last=_round2(last),
        ret_1y=ret,
        dist_52w=dist,
        as_of=last_date,
        since=first_date,
        span_days=span,
        partial=bool(span is not None and span < PARTIAL_SPAN_DAYS),
        points=len(values),
    )
    return row


def build_payload(db_path: str, window_days: int = WINDOW_DAYS) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = [
        build_row(db_path, symbol, label, layer, unit, window_days)
        for symbol, label, layer, unit in ASSETS
    ]
    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(tz=timezone.utc).isoformat(timespec="seconds"),
        "source": "19-数据访问层 dreambuddy_core.db · l1agg.align.load_leader",
        "window_days": window_days,
        "degraded": any(row["degraded"] for row in rows),
        "rows": rows,
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="验证区 V1 龙头资产统计（只读）")
    parser.add_argument("--days", type=int, default=WINDOW_DAYS)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    args = parser.parse_args(argv)
    print(json.dumps(build_payload(args.db, max(30, args.days)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
