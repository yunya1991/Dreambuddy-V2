# -*- coding: utf-8 -*-
"""P2-5 影子样本每日快照（幂等，按日一个文件）。

输入：
- 43 逐币信号 `runtime/strategic_extension_signals.jsonl`
- 可选 42 总线历史 `42/runtime/bus_history.jsonl`（取最近一批含 11-* 的信号）

输出：
- `runtime/shadow_samples/YYYY-MM-DD.json`（同日重跑覆盖，保留当日最新）
- 只保留评估所需字段（symbol/direction/confidence/five_scores/default_ratio），
  11 基线缺失时 `baseline_11_available=false`，不伪造方向。

本脚本不计算指标、不放行权重，只负责积累真实时间序列。
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

BASE = Path(__file__).resolve().parents[1]
DEFAULT_SIGNALS = BASE / "runtime" / "strategic_extension_signals.jsonl"
DEFAULT_BUS_HISTORY = BASE.parent / "42-神经网络交易协调层" / "runtime" / "bus_history.jsonl"
DEFAULT_OUT_DIR = BASE / "runtime" / "shadow_samples"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def _compact_43(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        symbol = str(row.get("symbol") or "").split("/")[0].upper()
        if symbol:
            latest[symbol] = row
    compact: list[dict[str, Any]] = []
    for symbol in sorted(latest):
        row = latest[symbol]
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        compact.append(
            {
                "symbol": symbol,
                "direction": payload.get("direction"),
                "confidence": payload.get("confidence"),
                "asset_class": payload.get("asset_class"),
                "five_scores": payload.get("five_scores"),
                "default_ratio": payload.get("default_ratio"),
                "total": payload.get("total"),
            }
        )
    return compact


def _latest_11_baseline(bus_history: Path) -> list[dict[str, Any]]:
    """取最近一批含 11-* 的总线信号；没有则返回空（不伪造）。"""
    for batch in reversed(_read_jsonl(bus_history)):
        signals = batch.get("signals")
        if not isinstance(signals, list):
            continue
        selected = [
            {
                "symbol": str(s.get("symbol") or "").split("/")[0].upper(),
                "source": s.get("source"),
                "direction": s.get("direction"),
                "confidence": s.get("confidence"),
                "dimension": s.get("dimension"),
                "horizon": s.get("horizon"),
            }
            for s in signals
            if isinstance(s, dict) and str(s.get("source") or "").startswith("11-")
        ]
        if selected:
            return selected
    return []


def collect(
    signals_path: Path | None = None,
    bus_history_path: Path | None = None,
    out_dir: Path | None = None,
    date: str | None = None,
    now: datetime | None = None,
) -> Path | None:
    moment = now or datetime.now(timezone.utc)
    day = date or moment.date().isoformat()
    signals = _compact_43(_read_jsonl(Path(signals_path or DEFAULT_SIGNALS)))
    if not signals:
        return None

    baseline = _latest_11_baseline(Path(bus_history_path or DEFAULT_BUS_HISTORY))
    target_dir = Path(out_dir or DEFAULT_OUT_DIR)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{day}.json"
    doc = {
        "schema": "shadow_sample.v1",
        "date": day,
        "generated_at": moment.isoformat(),
        "signal_count": len(signals),
        "baseline_11_available": bool(baseline),
        "baseline_11_count": len(baseline),
        "signals": signals,
        "baseline_11": baseline,
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="43 影子样本每日快照")
    parser.add_argument("--signals", default=str(DEFAULT_SIGNALS))
    parser.add_argument("--bus-history", default=str(DEFAULT_BUS_HISTORY))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--date", default=None)
    args = parser.parse_args(argv)
    path = collect(
        signals_path=Path(args.signals),
        bus_history_path=Path(args.bus_history),
        out_dir=Path(args.out_dir),
        date=args.date,
    )
    if path is None:
        print("no signals; snapshot skipped")
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
