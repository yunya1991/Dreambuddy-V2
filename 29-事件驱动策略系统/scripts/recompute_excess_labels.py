#!/usr/bin/env python3
"""重算事件样本的超额收益标签，剥离样本期单边行情漂移。

背景：`forward_return` 是绝对收益，若某桶在样本期单边上涨/下跌，任何「看空该桶」
的事件都会被记为错误，即便事件本身没有方向信息。本脚本用同期横截面基准扣掉漂移，
得到 `forward_return_excess`，用于检验矩阵符号是否真的错。

基准口径（逐级回退，记录在 `excess_base_kind`）：

    same_hour  同 ts 小时 + 同 asset_class，n>=2 的组均值（最严格，抵消时段行情）
    same_day   同 ts 日期 + 同 asset_class，n>=2 的组均值
    all_period 该 asset_class 全期均值（兜底，仍保留横截面差异）

只读输入、另写派生文件，不改原样本。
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


def _key(ts: str, kind: str) -> str:
    text = str(ts or "")
    if kind == "same_hour":
        return text[:13]
    return text[:10]


def recompute(rows: list[dict]) -> list[dict]:
    by_all: dict[str, list[float]] = collections.defaultdict(list)
    by_day: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
    by_hour: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
    for row in rows:
        asset = str(row.get("asset_class") or "")
        value = float(row.get("forward_return") or 0.0)
        ts = str(row.get("ts") or "")
        by_all[asset].append(value)
        by_day[(_key(ts, "same_day"), asset)].append(value)
        by_hour[(_key(ts, "same_hour"), asset)].append(value)

    mean_all = {k: statistics.mean(v) for k, v in by_all.items() if v}
    out: list[dict] = []
    for row in rows:
        item = dict(row)
        asset = str(row.get("asset_class") or "")
        value = float(row.get("forward_return") or 0.0)
        ts = str(row.get("ts") or "")
        hour_group = by_hour.get((_key(ts, "same_hour"), asset)) or []
        day_group = by_day.get((_key(ts, "same_day"), asset)) or []
        # leave-one-out：基准必须排除样本自身，否则组内 n=2 时会退化成两两相减的噪声
        if len(hour_group) >= 3:
            base, kind = (sum(hour_group) - value) / (len(hour_group) - 1), "same_hour"
        elif len(day_group) >= 4:
            base, kind = (sum(day_group) - value) / (len(day_group) - 1), "same_day"
        else:
            base, kind = mean_all.get(asset, 0.0), "all_period"
        item["forward_return_excess"] = round(value - base, 8)
        item["excess_base_kind"] = kind
        out.append(item)
    return out


def _hit(rows: list[dict], field: str) -> tuple[int, float, float]:
    sel = [r for r in rows if float(r.get("matrix_score") or 0) != 0]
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
    enriched = recompute(rows)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        for item in enriched:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    kinds = collections.Counter(r["excess_base_kind"] for r in enriched)
    print(f"写出 {len(enriched)} 行 → {out}")
    print(f"基准口径分布：{dict(kinds)}")
    print()

    target = args.event_type
    scope = [r for r in enriched if not target or str(r.get("event_type")) == target]
    print(f"事件族：{target or 'ALL'}（{len(scope)} 行）")
    print(
        f"{'bucket':16s} {'n':>4s} {'绝对hit':>8s} {'超额hit':>8s} {'绝对mean':>10s} {'超额mean':>10s}"
    )
    for asset in sorted({str(r.get("asset_class")) for r in scope}):
        items = [r for r in scope if str(r.get("asset_class")) == asset]
        n1, h1, m1 = _hit(items, "forward_return")
        n2, h2, m2 = _hit(items, "forward_return_excess")
        if not n1:
            continue
        print(f"{asset:16s} {n1:4d} {h1:7.1f}% {h2:7.1f}% {m1:+10.5f} {m2:+10.5f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
