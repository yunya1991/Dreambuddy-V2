#!/usr/bin/env python3
"""重算事件样本的超额收益标签，剥离样本期单边行情漂移。

实现直接复用 ``abc_sample_builder.attach_excess_labels``，保证「训练用标签」与
「分析用标签」口径完全一致（同期 leave-one-out：same_hour → same_day → all_period）。

输出字段：``forward_return_excess_{4h,24h}`` + ``excess_base_kind_{4h,24h}``。
只读输入、另写派生文件，不改原样本。

用法：
    python3 scripts/recompute_excess_labels.py \
        --samples ml_data/event_samples_365d_ev_micro_structured_v2.jsonl \
        --out /tmp/excess.jsonl --event-type geopolitical_conflict
"""

from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    # 29 域根目录含中文，非合法包名；沿用 scripts/ 既有入口模式（B-003 可审计豁免）
    sys.path.insert(0, str(BASE_DIR))  # noqa: guard-sys-path

from event_driven.abc_replay import load_samples  # noqa: E402
from event_driven.abc_sample_builder import attach_excess_labels  # noqa: E402

EXCESS_FIELD = "forward_return_excess_24h"


def _hit(rows: list[dict], field: str) -> tuple[int, float, float]:
    sel = [r for r in rows if float(r.get("matrix_score") or 0) != 0 and r.get(field) is not None]
    if not sel:
        return 0, 0.0, 0.0
    hit = sum(1 for r in sel if (float(r["matrix_score"]) > 0) == (float(r.get(field) or 0) > 0))
    mean = statistics.mean(float(r.get(field) or 0) for r in sel)
    return len(sel), 100.0 * hit / len(sel), mean


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重算超额收益标签并对比命中率")
    parser.add_argument("--samples", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--event-type", default="", help="只看某事件族（空=全部）")
    args = parser.parse_args(argv)

    src = Path(args.samples)
    if not src.exists():
        print(f"[ERROR] 样本不存在：{src}", file=sys.stderr)
        return 2

    rows = load_samples(src)
    counts = attach_excess_labels(rows)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        for item in rows:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    kinds = collections.Counter(
        str(r.get("excess_base_kind_24h")) for r in rows if r.get("excess_base_kind_24h")
    )
    print(f"写出 {len(rows)} 行 → {out}")
    print(f"24h 基准口径分布：{dict(kinds)}（写入计数 {counts}）")
    print()

    target = args.event_type
    scope = [r for r in rows if not target or str(r.get("event_type")) == target]
    print(f"事件族：{target or 'ALL'}（{len(scope)} 行）")
    print(
        f"{'bucket':16s} {'n':>4s} {'绝对hit':>8s} {'超额hit':>8s} {'绝对mean':>10s} {'超额mean':>10s}"
    )
    for asset in sorted({str(r.get("asset_class")) for r in scope}):
        items = [r for r in scope if str(r.get("asset_class")) == asset]
        n1, h1, m1 = _hit(items, "forward_return")
        n2, h2, m2 = _hit(items, EXCESS_FIELD)
        if not n1:
            continue
        print(f"{asset:16s} {n1:4d} {h1:7.1f}% {h2:7.1f}% {m1:+10.5f} {m2:+10.5f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
