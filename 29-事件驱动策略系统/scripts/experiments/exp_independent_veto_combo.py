#!/usr/bin/env python3
"""独立否决信号·条件组合提覆盖：OR/AND 组合 regime 条件，目标 hit≥0.55 且 n 显著提升。

背景（DIAGNOSIS-29-M1 §13）：单条件 `mv_oi_change<中位数` walk-forward 得
hit=0.5371 但只覆盖 6.5%（n=444）。本脚本在**只用训练块**选条件的前提下，
把多个高精度 regime 条件做 OR/AND 组合，比较覆盖率与精确率的权衡。

用法（云端须 venv-trading）：
    python3 scripts/experiments/exp_independent_veto_combo.py \
        --samples ml_data/event_samples_365d_ev_micro.jsonl --horizon 24h --blocks 5
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    # 29 域根目录含中文，非合法包名；沿用 scripts/ 既有入口模式（B-003 可审计豁免）
    sys.path.insert(0, str(BASE_DIR))  # noqa: guard-sys-path

from event_driven.abc_replay import load_samples  # noqa: E402

RULE_ON = 0.75
MIN_N = 30
TARGET_HIT = 0.55
TARGET_FALSE = 0.45
COND_MIN_N = 20
COND_MIN_HIT = 0.53

NUMERIC_KEYS = (
    "vol20",
    "mom20",
    "dd60",
    "ma_dist",
    "xs_dispersion",
    "mv_atr_compress",
    "mv_funding_z",
    "mv_volume_ratio",
    "mv_vol_regime",
    "mv_trend_regime",
    "mv_oi_change",
    "mv_long_short",
    "mv_rsi14",
)


def _num(row: dict, key: str) -> float | None:
    for holder in (row, row.get("micro_features"), row.get("features")):
        if isinstance(holder, dict) and holder.get(key) is not None:
            try:
                return float(holder[key])
            except (TypeError, ValueError):
                return None
    return None


def _rule_side(row: dict) -> tuple[str, float] | None:
    matrix = _num(row, "matrix_score") or 0.0
    if matrix == 0.0:
        return None
    strength = (_num(row, "importance") or 0.0) / 100.0
    if strength < RULE_ON:
        return None
    forward = _num(row, "forward_return_24h")
    if forward is None:
        forward = _num(row, "forward_return")
    if forward is None:
        return None
    side = "short" if matrix > 0 else "long"
    return side, forward


def _items(rows: list[dict], fn: Callable[[dict], bool] | None) -> list[tuple[float, bool]]:
    items: list[tuple[float, bool]] = []
    for row in rows:
        parsed = _rule_side(row)
        if parsed is None:
            continue
        side, forward = parsed
        if fn is not None and not fn(row):
            continue
        correct = forward < 0.0 if side == "long" else forward > 0.0
        items.append((abs(forward), correct))
    return items


def _summary(items: list[tuple[float, bool]]) -> dict:
    n = len(items)
    hits = sum(1 for _, ok in items if ok)
    saved = sum(mag for mag, ok in items if ok)
    missed = sum(mag for mag, ok in items if not ok)
    return {
        "n": n,
        "hit_rate": round(hits / n, 6) if n else None,
        "false_block_rate": round((n - hits) / n, 6) if n else None,
        "net": round(saved - missed, 6),
    }


def _conditions(rows: list[dict]) -> dict[str, Callable[[dict], bool]]:
    out: dict[str, Callable[[dict], bool]] = {}
    for key in NUMERIC_KEYS:
        values = [v for v in (_num(row, key) for row in rows) if v is not None]
        if len(values) < COND_MIN_N:
            continue
        median = statistics.median(values)
        out[f"{key}>=med"] = lambda row, k=key, m=median: (_num(row, k) or float("-inf")) >= m
        out[f"{key}<med"] = lambda row, k=key, m=median: (_num(row, k) or float("inf")) < m
    return out


def _or(fns: list[Callable[[dict], bool]]) -> Callable[[dict], bool]:
    return lambda row: any(fn(row) for fn in fns)


def _and(fns: list[Callable[[dict], bool]]) -> Callable[[dict], bool]:
    return lambda row: all(fn(row) for fn in fns)


def _pick_precise(
    train: list[dict], conditions: dict[str, Callable[[dict], bool]]
) -> list[tuple[str, Callable[[dict], bool], dict]]:
    scored = []
    for name, fn in conditions.items():
        stats = _summary(_items(train, fn))
        if stats["n"] >= COND_MIN_N and (stats["hit_rate"] or 0) >= COND_MIN_HIT:
            scored.append((name, fn, stats))
    scored.sort(key=lambda item: (-item[2]["hit_rate"], -item[2]["n"]))
    return scored[:3]


def _strategies(
    train: list[dict], conditions: dict[str, Callable[[dict], bool]]
) -> tuple[dict[str, Any], list[str]]:
    """在训练块上构造四种组合策略；条件不足时对应策略为 None（回落 rule-only）。"""
    precise = _pick_precise(train, conditions)
    fns = [item[1] for item in precise]
    return {
        "rule_only": None,
        "or1": _or(fns[:1]) if fns else None,
        "or2": _or(fns[:2]) if len(fns) >= 2 else None,
        "or3": _or(fns[:3]) if len(fns) >= 3 else None,
        "and2": _and(fns[:2]) if len(fns) >= 2 else None,
    }, [item[0] for item in precise]


def _blocks(rows: list[dict], count: int) -> list[list[dict]]:
    ordered = sorted(rows, key=lambda row: str(row.get("ts") or ""))
    size = max(1, len(ordered) // count)
    return [ordered[i * size : (i + 1) * size] for i in range(count - 1)] + [
        ordered[(count - 1) * size :]
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="独立否决信号·条件组合提覆盖")
    parser.add_argument("--samples", required=True)
    parser.add_argument("--horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--blocks", type=int, default=5)
    parser.add_argument("--json-out", default="")
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_samples(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2

    blocks = _blocks(rows, max(2, args.blocks))
    rule_all = _summary(_items(rows, None))
    print(f"样本 {len(rows)} 行 → {len(blocks)} 块；rule-only 全样本 n={rule_all['n']}")
    print(f"准入线 n>={MIN_N}、hit>={TARGET_HIT}、false<={TARGET_FALSE}")

    names = ["rule_only", "or1", "or2", "or3", "and2"]
    widths = {"or1": 1, "or2": 2, "or3": 3, "and2": 2}
    collected: dict[str, list[tuple[float, bool]]] = {name: [] for name in names}
    picks: dict[str, list[str]] = {name: [] for name in names}

    for index in range(1, len(blocks)):
        train = [row for block in blocks[:index] for row in block]
        conditions = _conditions(train)
        chosen, precise_names = _strategies(train, conditions)
        for name in names:
            fn = chosen[name]
            collected[name].extend(_items(blocks[index], fn))
            if name != "rule_only":
                picks[name].append("+".join(precise_names[: widths[name]]) or "—")
        print(f"  block{index} 训练块精确条件 top3: {precise_names}")

    print("\n=== walk-forward 汇总（各策略）===")
    # 覆盖率分母必须是**同期**规则拦截笔数（walk-forward 的 4 个测试块），
    # 不能用全样本 rule_only 数，否则会把测试块覆盖率系统性地算小。
    rule_wf = len(collected["rule_only"])
    table = []
    for name in names:
        stats = _summary(collected[name])
        coverage = round(stats["n"] / rule_wf, 4) if rule_wf else None
        passed = bool(
            stats["n"] >= MIN_N
            and (stats["hit_rate"] or 0) >= TARGET_HIT
            and (stats["false_block_rate"] or 1) <= TARGET_FALSE
            and stats["net"] > 0
        )
        table.append({"strategy": name, "coverage": coverage, "passed": passed, **stats})
        print(
            f"  {name:10s} n={stats['n']:>5d} cov={coverage} hit={stats['hit_rate']} "
            f"false={stats['false_block_rate']} net={stats['net']} passed={passed}"
        )
    print(
        f"\n各策略选中的条件组合: {json.dumps({k: dict(Counter(v)) for k, v in picks.items() if v}, ensure_ascii=False)}"
    )

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "horizon": args.horizon,
                    "n_rows": len(rows),
                    "rule_only_all": rule_all,
                    "walk_forward": table,
                    "picked": dict(picks),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"结果已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
