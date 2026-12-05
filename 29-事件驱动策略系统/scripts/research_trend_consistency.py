#!/usr/bin/env python3
"""Stage 0 只读测量：29 事件方向 × 趋势源（A0 ESS / A 斜率 / A' mom20 / B 40）。

对应研究文档：29-事件驱动策略系统/docs/RESEARCH-趋势一致性共振背离-v0.3.md §8 Stage 0。

设计约束（硬）：
- 只读：不 import 生产模块、不写生产状态、不改 event_driven_strategy.py。
- 不造数据：任一趋势源缺历史产物时，写入 `blocked` 并说明原因，绝不伪造。
- 与生产口径一致：弹性常数与仓位公式照抄生产；A（斜率）是 close[-1] vs close[-20] 首尾比较。

用法：
    python3 scripts/research_trend_consistency.py \
        --samples ml_data/event_samples_365d.jsonl \
        --horizon 24h \
        --out runtime/stage0_trend_consistency.json

    # 可选：提供 ESS 历史快照 / 40 预测后，A0 / B 才会参与计算
    python3 scripts/research_trend_consistency.py \
        --ess-history runtime/ess_top_direction_history.jsonl \
        --predictions runtime/encoder_trend_predictions.jsonl

    python3 scripts/research_trend_consistency.py --self-check
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

# ---- 生产口径常量（event_driven_strategy.py）----
ELASTICITY_TREND_FOLLOW = 1.0
ELASTICITY_MEAN_REVERT = -0.7
ELASTICITY_NEUTRAL = 0.0
POSITION_SCALE_ELASTICITY = 0.3
SLOPE_LOOKBACK = 20

TREND_LONG = "long"
TREND_SHORT = "short"
TREND_NEUTRAL = "neutral"

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# 纯函数：方向 / 弹性（与生产逻辑等价）
# ---------------------------------------------------------------------------
def event_direction_from_matrix(matrix_score: Any) -> str:
    """matrix_score 符号即事件方向；0 或缺失为 neutral。"""
    try:
        score = float(matrix_score)
    except (TypeError, ValueError):
        return TREND_NEUTRAL
    if score > 0:
        return TREND_LONG
    if score < 0:
        return TREND_SHORT
    return TREND_NEUTRAL


def trend_from_slope(closes: Sequence[float]) -> str:
    """生产兜底 A：取最近 20 根 close，首尾比较（不是回归斜率）。"""
    recent = list(closes)[-SLOPE_LOOKBACK:]
    if len(recent) < SLOPE_LOOKBACK:
        return TREND_NEUTRAL
    if recent[-1] > recent[0]:
        return TREND_LONG
    if recent[-1] < recent[0]:
        return TREND_SHORT
    return TREND_NEUTRAL


def trend_from_momentum(mom20: Any) -> str:
    """A' 代理：样本 features.mom20 的符号。仅近似 A，需在报告中标注。"""
    try:
        value = float(mom20)
    except (TypeError, ValueError):
        return TREND_NEUTRAL
    if value > 0:
        return TREND_LONG
    if value < 0:
        return TREND_SHORT
    return TREND_NEUTRAL


def trend_from_ess(value: Any) -> str:
    """A0：23 域 ess_top_direction（long/short，其它为 neutral）。"""
    text = str(value or "").strip().lower()
    if text in (TREND_LONG, "up"):
        return TREND_LONG
    if text in (TREND_SHORT, "down"):
        return TREND_SHORT
    return TREND_NEUTRAL


def trend_from_encoder(value: Any) -> str:
    """B：40 编码器三分类标签。"""
    text = str(value or "").strip().upper()
    if text == "UP":
        return TREND_LONG
    if text == "DOWN":
        return TREND_SHORT
    return TREND_NEUTRAL


def compute_elasticity(event_direction: str, trend_direction: str) -> float:
    """与生产 _compute_elasticity 等价：同向 +1.0，反向 -0.7，任一 neutral 0。"""
    if event_direction == TREND_NEUTRAL or trend_direction == TREND_NEUTRAL:
        return ELASTICITY_NEUTRAL
    if event_direction == trend_direction:
        return ELASTICITY_TREND_FOLLOW
    return ELASTICITY_MEAN_REVERT


def position_scale(elasticity: float) -> float:
    return 1.0 + elasticity * POSITION_SCALE_ELASTICITY


# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------
def pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return None
    return num / (dx * dy)


def _ranks(values: Sequence[float]) -> list[float]:
    """平均秩（处理并列）。"""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    return pearson(_ranks(xs), _ranks(ys))


def _signed_return(raw: Any, event_direction: str) -> float | None:
    if event_direction == TREND_NEUTRAL:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if event_direction == TREND_LONG else -value


def _bootstrap_diff_ci(
    group_a: Sequence[float], group_b: Sequence[float], n_boot: int = 2000, seed: int = 7
) -> tuple[float, float] | None:
    if len(group_a) < 5 or len(group_b) < 5:
        return None
    rng = random.Random(seed)
    diffs: list[float] = []
    for _ in range(n_boot):
        sample_a = [group_a[rng.randrange(len(group_a))] for _ in range(len(group_a))]
        sample_b = [group_b[rng.randrange(len(group_b))] for _ in range(len(group_b))]
        diffs.append(statistics.fmean(sample_a) - statistics.fmean(sample_b))
    diffs.sort()
    lo = diffs[int(0.025 * n_boot)]
    hi = diffs[int(0.975 * n_boot) - 1]
    return lo, hi


def evaluate_path(rows: Sequence[dict[str, Any]], trend_key: str) -> dict[str, Any]:
    """按某趋势源计算弹性 → 与前瞻收益的 IC / 分组统计。"""
    elasticities: list[float] = []
    returns: list[float] = []
    by_bucket: dict[float, list[float]] = defaultdict(list)
    consistency: Counter[tuple[str, str]] = Counter()
    neutral_events = 0
    neutral_trends = 0

    for row in rows:
        event_dir = row["event_direction"]
        trend_dir = row.get(trend_key) or TREND_NEUTRAL
        if event_dir == TREND_NEUTRAL:
            neutral_events += 1
            continue
        consistency[(event_dir, trend_dir)] += 1
        if trend_dir == TREND_NEUTRAL:
            neutral_trends += 1
        signed = _signed_return(row.get("forward_return"), event_dir)
        if signed is None:
            continue
        elasticity = compute_elasticity(event_dir, trend_dir)
        elasticities.append(elasticity)
        returns.append(signed)
        by_bucket[elasticity].append(signed)

    groups = {}
    for elasticity, values in sorted(by_bucket.items()):
        groups[f"{elasticity:+.1f}"] = {
            "n": len(values),
            "mean": statistics.fmean(values),
            "median": statistics.median(values),
            "win_rate": sum(1 for v in values if v > 0) / len(values),
            "position_scale": round(position_scale(elasticity), 3),
        }

    follow = by_bucket.get(ELASTICITY_TREND_FOLLOW, [])
    revert = by_bucket.get(ELASTICITY_MEAN_REVERT, [])
    ci = _bootstrap_diff_ci(follow, revert)

    consistency_rows = [
        {
            "event_direction": event_dir,
            "trend_direction": trend_dir,
            "n": count,
            "share": round(count / max(1, sum(consistency.values())), 4),
        }
        for (event_dir, trend_dir), count in sorted(consistency.items())
    ]

    return {
        "n_used": len(returns),
        "n_neutral_event_excluded": neutral_events,
        "n_neutral_trend": neutral_trends,
        "ic_pearson": None if len(returns) < 3 else pearson(elasticities, returns),
        "ic_spearman": None if len(returns) < 3 else spearman(elasticities, returns),
        "groups": groups,
        "follow_minus_revert_mean": (
            statistics.fmean(follow) - statistics.fmean(revert) if follow and revert else None
        ),
        "follow_minus_revert_ci95": ci,
        "consistency_matrix": consistency_rows,
    }


# ---------------------------------------------------------------------------
# 数据装载
# ---------------------------------------------------------------------------
def _iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no} JSON 解析失败: {exc}") from exc
            if isinstance(obj, dict):
                yield obj


def _resolve(path_text: str) -> Path:
    """相对路径优先按当前工作目录解析，不存在再按仓库根解析。"""
    path = Path(path_text)
    if path.is_absolute():
        return path
    if path.exists():
        return path.resolve()
    return (REPO_ROOT / path).resolve()


def load_samples(path: Path, horizon: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in _iter_jsonl(path):
        forward = raw.get("forward_return")
        if horizon == "4h":
            forward = raw.get("forward_return_4h")
        elif horizon == "24h":
            forward = raw.get("forward_return_24h", raw.get("forward_return"))
        features = raw.get("features") if isinstance(raw.get("features"), dict) else {}
        rows.append(
            {
                "event_id": raw.get("event_id"),
                "ts": raw.get("ts") or raw.get("entry_ts"),
                "asset_class": raw.get("asset_class"),
                "event_type": raw.get("event_type"),
                "event_direction": event_direction_from_matrix(raw.get("matrix_score")),
                "forward_return": forward,
                "trend_a_prime": trend_from_momentum(features.get("mom20")),
                "has_mom20": features.get("mom20") is not None,
                "stat_direction": (
                    (raw.get("stat") or {}).get("direction")
                    if isinstance(raw.get("stat"), dict)
                    else None
                ),
            }
        )
    return rows


def load_trend_history(path: Path) -> list[dict[str, Any]]:
    """读取趋势历史快照；支持 .jsonl 与 .csv。键：ts/asset_class/symbol/direction。"""
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    return list(_iter_jsonl(path))


def _join_key(row: dict[str, Any]) -> tuple[str, str]:
    ts = str(row.get("ts") or row.get("entry_ts") or "")
    asset = str(row.get("asset_class") or row.get("symbol") or "")
    return ts, asset


def attach_history(
    rows: Sequence[dict[str, Any]], history: Sequence[dict[str, Any]], field: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lookup: dict[tuple[str, str], str] = {}
    for item in history:
        key = _join_key(item)
        lookup[key] = item.get("direction") or item.get("trend") or ""
    matched = 0
    directional = 0
    for row in rows:
        value = lookup.get(_join_key(row), "")
        row[field] = trend_from_ess(value) if field == "trend_a0" else trend_from_encoder(value)
        if value:
            matched += 1
            if row[field] != TREND_NEUTRAL:
                directional += 1
    coverage = {
        "n_history_rows": len(history),
        "n_samples_matched": matched,
        "coverage_ratio": round(matched / max(1, len(rows)), 4),
        "directional_ratio_among_matched": round(directional / max(1, matched), 4),
    }
    return list(rows), coverage


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------
def self_check() -> None:
    assert compute_elasticity(TREND_LONG, TREND_LONG) == 1.0
    assert compute_elasticity(TREND_SHORT, TREND_SHORT) == 1.0
    assert compute_elasticity(TREND_LONG, TREND_SHORT) == -0.7
    assert compute_elasticity(TREND_SHORT, TREND_LONG) == -0.7
    assert compute_elasticity(TREND_NEUTRAL, TREND_LONG) == 0.0
    assert compute_elasticity(TREND_LONG, TREND_NEUTRAL) == 0.0

    assert event_direction_from_matrix(0.5) == TREND_LONG
    assert event_direction_from_matrix(-1.0) == TREND_SHORT
    assert event_direction_from_matrix(0) == TREND_NEUTRAL
    assert event_direction_from_matrix(None) == TREND_NEUTRAL

    assert trend_from_slope([1.0] * 19) == TREND_NEUTRAL
    assert trend_from_slope(list(range(20))) == TREND_LONG
    assert trend_from_slope(list(range(20, 0, -1))) == TREND_SHORT
    assert trend_from_slope([5.0] * 20) == TREND_NEUTRAL

    assert round(position_scale(1.0), 3) == 1.3
    assert round(position_scale(-0.7), 3) == 0.79
    assert abs(pearson([1, 2, 3], [1, 2, 3]) - 1.0) < 1e-9
    assert abs(spearman([1, 2, 3], [3, 2, 1]) + 1.0) < 1e-9
    print("self-check OK")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def run(args: argparse.Namespace) -> dict[str, Any]:
    samples_path = _resolve(args.samples)
    if not samples_path.exists():
        raise FileNotFoundError(f"样本文件不存在: {samples_path}")
    rows = load_samples(samples_path, args.horizon)

    report: dict[str, Any] = {
        "stage": "stage0",
        "generated_by": "research_trend_consistency.py",
        "samples_path": str(samples_path),
        "horizon": args.horizon,
        "n_samples": len(rows),
        "event_direction_distribution": dict(Counter(row["event_direction"] for row in rows)),
        "stat_direction_distribution": dict(Counter(str(row["stat_direction"]) for row in rows)),
        "blocked": [],
        "notes": [],
        "paths": {},
    }

    # Step -1：A0（ESS）可得性
    if args.ess_history:
        history = load_trend_history(_resolve(args.ess_history))
        rows, coverage = attach_history(rows, history, "trend_a0")
        report["paths"]["A0"] = {"coverage": coverage, **evaluate_path(rows, "trend_a0")}
        if coverage["coverage_ratio"] < 0.6:
            report["notes"].append(
                f"A0 覆盖率 {coverage['coverage_ratio']:.1%} < 60%：生产可能大量依赖斜率兜底"
            )
    else:
        report["blocked"].append(
            {
                "path": "A0",
                "reason": "no_ess_history",
                "detail": "23 域 ESS 方向由当前基因库实时计算（top_combinations_by_ess），不存历史逐时刻方向；"
                "需新增每日快照采集后才能回溯评估。",
            }
        )

    # A'（mom20 代理）
    available = [row for row in rows if row["has_mom20"]]
    report["paths"]["A_prime_mom20"] = {
        "available_ratio": round(len(available) / max(1, len(rows)), 4),
        **evaluate_path(available, "trend_a_prime"),
    }
    report["notes"].append(
        "A' 用 features.mom20 符号代理生产 A（close[-1] vs close[-20]），仅作趋势源质量近似，不等价。"
    )
    report["blocked"].append(
        {
            "path": "A_exact",
            "reason": "no_close_series_in_samples",
            "detail": "现有事件样本不含 symbol/close 序列，无法复刻生产首尾比较；需按 symbol 回连同刻 kline。",
        }
    )

    # B（40 编码器）
    if args.predictions:
        preds = load_trend_history(_resolve(args.predictions))
        rows, coverage = attach_history(rows, preds, "trend_b")
        report["paths"]["B"] = {"coverage": coverage, **evaluate_path(rows, "trend_b")}
    else:
        report["blocked"].append(
            {
                "path": "B",
                "reason": "no_40_predictions",
                "detail": "E3 shadow ready=false（n=9、0 周）；12 ensemble 未注册编码器候选；"
                "且事件样本无 symbol，无法与 token_sequence 对齐。",
            }
        )

    # C（43）
    report["blocked"].append(
        {
            "path": "C",
            "reason": "strategic_extension_empty",
            "detail": "43 load_encoder_outputs() 恒返回 {}，接入需 P6 E3 跑通。",
        }
    )

    report["verdict"] = _verdict(report)
    return report


def _verdict(report: dict[str, Any]) -> dict[str, Any]:
    a_prime = report["paths"].get("A_prime_mom20", {})
    ic = a_prime.get("ic_pearson")
    return {
        "stage0_complete": True,
        "main_analysis_ready": False,
        "reason": "A0（ESS 历史）与 B（40 预测）均缺失，无法回答 B vs A0 主分析。",
        "a_prime_ic": ic,
        "next": [
            "落 ESS 每日方向快照（ts, asset_class, direction），积累 ≥30 天后可回溯 A0",
            "为事件样本回连 symbol + 同刻 close 序列，复刻 A 首尾比较",
            "待 40 E3 shadow 通过且 12 注册候选后，生成 B 预测文件再跑本脚本",
        ],
    }


def _print_summary(report: dict[str, Any]) -> None:
    print(f"samples      : {report['n_samples']} ({report['samples_path']})")
    print(f"horizon      : {report['horizon']}")
    print(f"event dirs   : {report['event_direction_distribution']}")
    for name, data in report["paths"].items():
        ic = data.get("ic_pearson")
        n = data.get("n_used")
        print(f"{name:<13}: n={n} IC={ic if ic is None else round(ic, 4)}")
    if report["blocked"]:
        print("blocked      :")
        for item in report["blocked"]:
            print(f"  - {item['path']}: {item['reason']}")
    print(f"verdict      : main_analysis_ready={report['verdict']['main_analysis_ready']}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="29 域趋势一致性 Stage 0 只读测量")
    parser.add_argument(
        "--samples",
        default="29-事件驱动策略系统/ml_data/event_samples_365d.jsonl",
        help="事件样本 JSONL",
    )
    parser.add_argument("--horizon", choices=["4h", "24h"], default="24h")
    parser.add_argument("--ess-history", help="ESS 方向历史快照（jsonl/csv）")
    parser.add_argument("--predictions", help="40 编码器预测（jsonl/csv）")
    parser.add_argument(
        "--out",
        default="29-事件驱动策略系统/runtime/stage0_trend_consistency.json",
    )
    parser.add_argument("--self-check", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.self_check:
        self_check()
        return 0
    report = run(args)
    out_path = _resolve(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_summary(report)
    print(f"report       : {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
