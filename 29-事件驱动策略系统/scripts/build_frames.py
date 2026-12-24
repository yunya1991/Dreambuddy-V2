#!/usr/bin/env python3
"""批量构建 `AssetFrame v1` 横切面（SPEC-20261224 §3.1 / PLAN §3.3）。

只读：所有取值经 19 域门面 `dataset_query`，落盘仅在 29 域 `runtime/frames/`。

用法：
    cd 29-事件驱动策略系统 && python3 -m scripts.build_frames --symbols BTC,ETH --as-of 2026-12-01
    cd 29-事件驱动策略系统 && python3 -m scripts.build_frames \\
        --symbols BTC --as-of 2026-11-01,2026-12-01 --force
"""

from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from typing import Any

from event_driven.asset_frame import build_asset_frame, default_cache_dir


def _split(text: str) -> list[str]:
    return [item.strip() for item in str(text or "").split(",") if item.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="批量构建 AssetFrame v1（只读）")
    parser.add_argument("--symbols", required=True, help="逗号分隔标的，如 BTC,ETH,XAU")
    parser.add_argument("--as-of", required=True, help="逗号分隔日期，如 2026-12-01")
    parser.add_argument("--bucket", default=None, help="仅单标的时可用于覆盖 40 域归类")
    parser.add_argument("--cache-dir", default=None, help=f"默认 {default_cache_dir()}")
    parser.add_argument("--fresh-days", type=int, default=30, help="因子新鲜度窗口（天）")
    parser.add_argument("--force", action="store_true", help="忽略已有缓存文件重建")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO)
    symbols = _split(args.symbols)
    dates = _split(args.as_of)
    if args.bucket and len(symbols) > 1:
        parser.error("--bucket 只能配合单个 --symbols 使用")

    built: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    degraded = Counter()
    truncated = 0

    for symbol in symbols:
        for as_of in dates:
            try:
                frame = build_asset_frame(
                    symbol,
                    as_of,
                    bucket=args.bucket,
                    cache_dir=args.cache_dir,
                    force=args.force,
                    fresh_days=args.fresh_days,
                )
            except Exception as exc:  # noqa: BLE001 — CLI 汇总报告，单条失败不中断批次
                failures.append(
                    {"symbol": symbol, "as_of": as_of, "error": f"{type(exc).__name__}: {exc}"}
                )
                continue
            degraded.update(frame.get("degraded") or [])
            truncated += int((frame.get("lineage") or {}).get("truncated_future_rows") or 0)
            built.append(
                {
                    "frame_id": frame["frame_id"],
                    "bucket": frame["bucket"],
                    "layer": frame["layer"],
                    "dim_mask": dict(frame["mask"]),
                    "cache_hit": bool((frame.get("lineage") or {}).get("cache_hit")),
                    "degraded": frame.get("degraded") or [],
                }
            )

    report = {
        "schema": "asset_frame.build_report.v1",
        "built": built,
        "n_built": len(built),
        "n_failed": len(failures),
        "failures": failures,
        "degraded_counts": dict(sorted(degraded.items())),
        "truncated_future_rows": truncated,
        "cache_dir": str(args.cache_dir or default_cache_dir()),
    }
    print(json.dumps(report, ensure_ascii=False))
    return 0 if not failures else 3


if __name__ == "__main__":
    raise SystemExit(main())
