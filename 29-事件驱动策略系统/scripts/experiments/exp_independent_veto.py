#!/usr/bin/env python3
"""独立否决信号实验：规则方向 × 波动/流动性 regime（不依赖 M1 置信度）。

背景（DIAGNOSIS-29-M1 §12）：把「模型置信度」当拦截条件已证明反向——
margin 越大精确率越低；模型×规则交集虽方向对（0.5171）但幅度不够。
因此换思路：**拦截只用规则方向 + 一个与模型无关的市场状态过滤**（波动/流动性 regime），
并用 **walk-forward 选过滤条件**（每个时间块只用之前的数据选条件）来对抗 valid→test 漂移。

用法（云端须用 venv-trading，样本需带 micro_features/features 嵌套）：
    python3 scripts/experiments/exp_independent_veto.py \
        --samples ml_data/event_samples_365d_ev_micro.jsonl \
        --horizon 24h --blocks 5
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    # 29 域根目录含中文，非合法包名；沿用 scripts/ 既有入口模式（B-003 可审计豁免）
    sys.path.insert(0, str(BASE_DIR))  # noqa: guard-sys-path

from event_driven.abc_replay import load_samples  # noqa: E402
from event_driven.abc_sample_builder import attach_excess_labels  # noqa: E402

RULE_ON = 0.75
MIN_N = 30
TARGET_HIT = 0.55
TARGET_FALSE = 0.45

# 波动/流动性候选（嵌套在 micro_features / features 里）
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
    "mv_available_n",
)


def _num(row: dict, key: str) -> float | None:
    """从行/嵌套字典里取数值；缺失返回 None（不臆造 0）。"""
    for holder in (row, row.get("micro_features"), row.get("features")):
        if isinstance(holder, dict) and holder.get(key) is not None:
            try:
                return float(holder[key])
            except (TypeError, ValueError):
                return None
    return None


def _side_items(rows: list[dict], filter_fn) -> list[tuple[float, bool]]:
    """规则拦截侧样本：[(|ret|, 拦对?)]，filter_fn(row) 为附加过滤。"""
    items: list[tuple[float, bool]] = []
    for row in rows:
        matrix = _num(row, "matrix_score") or 0.0
        if matrix == 0.0:
            continue
        strength = (_num(row, "importance") or 0.0) / 100.0
        if strength < RULE_ON:
            continue
        forward = _num(row, "forward_return_24h")
        if forward is None:
            forward = _num(row, "forward_return")
        if forward is None:
            continue
        if filter_fn is not None and not filter_fn(row):
            continue
        side = "short" if matrix > 0 else "long"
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
        "passed": bool(
            n >= MIN_N
            and n
            and (hits / n) >= TARGET_HIT
            and ((n - hits) / n) <= TARGET_FALSE
            and (saved - missed) > 0
        ),
    }


def _filters(rows: list[dict]) -> dict[str, Any]:
    """在给定行集合上按中位数生成 high/low 两档过滤（阈值只来自该集合）。"""
    out: dict[str, Any] = {}
    for key in NUMERIC_KEYS:
        values = [v for v in (_num(row, key) for row in rows) if v is not None]
        if len(values) < MIN_N:
            continue
        median = statistics.median(values)
        out[f"{key}>=med"] = lambda row, k=key, m=median: (_num(row, k) or float("-inf")) >= m
        out[f"{key}<med"] = lambda row, k=key, m=median: (_num(row, k) or float("inf")) < m
    return out


def _select(train: list[dict], candidates: dict[str, Any]) -> tuple[str, dict]:
    """在训练窗口里选：n≥30 且精确率最高；无可行则回落 rule-only。"""
    best_name, best = "rule_only", _summary(_side_items(train, None))
    for name, fn in candidates.items():
        stats = _summary(_side_items(train, fn))
        if stats["n"] < MIN_N:
            continue
        if (stats["hit_rate"] or 0) > (best["hit_rate"] or 0):
            best_name, best = name, stats
    return best_name, best


def _split_blocks(rows: list[dict], blocks: int) -> list[list[dict]]:
    ordered = sorted(rows, key=lambda row: str(row.get("ts") or ""))
    size = max(1, len(ordered) // blocks)
    return [ordered[i * size : (i + 1) * size] for i in range(blocks - 1)] + [
        ordered[(blocks - 1) * size :]
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="独立否决信号实验（规则 × regime）")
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
    attach_excess_labels(rows)

    blocks = _split_blocks(rows, max(2, args.blocks))
    print(f"样本 {len(rows)} 行 → {len(blocks)} 个时间块（各 {len(blocks[0])} 行左右）")
    print(f"规则 on={RULE_ON}；准入线 n>={MIN_N}、hit>={TARGET_HIT}、false<={TARGET_FALSE}")

    rule_all = _summary(_side_items(rows, None))
    print(
        f"\n全样本 rule-only: n={rule_all['n']} hit={rule_all['hit_rate']} "
        f"false={rule_all['false_block_rate']} net={rule_all['net']}"
    )

    # walk-forward：第 k 块用前面所有块选过滤条件，再在第 k 块上评估
    picked: list[str] = []
    wf_items: list[tuple[float, bool]] = []
    per_block: list[dict] = []
    for index in range(1, len(blocks)):
        train = [row for block in blocks[:index] for row in block]
        candidates = _filters(train)
        name, train_stats = _select(train, candidates)
        fn = candidates.get(name)
        test_items = _side_items(blocks[index], fn)
        stats = _summary(test_items)
        wf_items.extend(test_items)
        picked.append(name)
        per_block.append(
            {
                "block": index,
                "chosen": name,
                "train": train_stats,
                "test": stats,
            }
        )
        print(
            f"  block{index}: 选 {name:26s} (train n={train_stats['n']} hit={train_stats['hit_rate']}) "
            f"→ test n={stats['n']} hit={stats['hit_rate']} false={stats['false_block_rate']}"
        )

    wf = _summary(wf_items)
    print(
        f"\nwalk-forward 汇总: n={wf['n']} hit={wf['hit_rate']} "
        f"false={wf['false_block_rate']} net={wf['net']} passed={wf['passed']}"
    )
    from collections import Counter

    print(f"选中的过滤条件分布: {dict(Counter(picked))}")

    # 各候选在**全体数据**上的表现（仅供看机制，不可用于选阈）
    print("\n=== 各候选（全体样本，仅机制参考，不可用于选阈）===")
    global_cands = _filters(rows)
    ranking = sorted(
        ((name, _summary(_side_items(rows, fn))) for name, fn in global_cands.items()),
        key=lambda pair: (-(pair[1]["hit_rate"] or 0), -pair[1]["n"]),
    )
    for name, stats in ranking[:12]:
        print(
            f"  {name:26s} n={stats['n']:>5d} hit={stats['hit_rate']} "
            f"false={stats['false_block_rate']} net={stats['net']}"
        )

    payload = {
        "horizon": args.horizon,
        "n_rows": len(rows),
        "rule_only_all": rule_all,
        "walk_forward": {"aggregate": wf, "per_block": per_block, "picked": picked},
        "global_ranking_top12": [{"filter": name, **stats} for name, stats in ranking[:12]],
    }
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
