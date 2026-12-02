#!/usr/bin/env python3
"""离线评估：29 ``event_signal`` 的方向增强是否带来增量（P3）。

评估口径（不训练模型、不联网）：
    * baseline 方向 = ``sign(matrix_score)``（现行 29 事件方向）；
    * adjusted 方向 = ``sign(event_signal.direction_bias)``（42/50 增强输入）；
    * 标签 = ``forward_return_24h`` / ``forward_return_4h``；
    * 关键指标：方向命中率、增量收益、误翻转率（必须为 0）、
      矛盾解决率（opposed 样本中不翻转的比例）、覆盖率。

用法：
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_29_direction_bias_gain.py
输出：
    ``ml_data/experiments/exp_29_direction_bias_gain.json``
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根与 scripts 加入 sys.path
import argparse
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

BASE_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = BASE_DIR / "scripts"
for path in (str(BASE_DIR), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

from eval_cross_asset_features import load_rows  # noqa: E402
from event_driven.event_signal import build_event_signal  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_xasset.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "exp_29_direction_bias_gain.json"
RETURN_FIELDS = {"24h": "forward_return_24h", "4h": "forward_return_4h"}


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _sign(value: float | None) -> int:
    if value is None:
        return 0
    if value > 0:
        return 1
    if value < 0:
        return -1
    return 0


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _row_result(row: dict, return_field: str) -> dict | None:
    ret = _to_float(row.get(return_field))
    if ret is None:
        return None
    # 回测按事件时点计算衰减（decay=1），避免历史样本被“今天”衰减成 0。
    moment = _parse_ts(row.get("entry_ts") or row.get("ts"))
    signal = build_event_signal(row, now=moment) if moment else build_event_signal(row)
    if signal is None:
        return None
    payload = signal["payload"]
    baseline = _sign(_to_float(row.get("matrix_score")))
    bias_direction = _sign(payload.get("direction_bias"))
    # 29 无有效 bias（如情绪档）时，50 不改变原方向 → 回退 baseline，而不是按中性计为 miss。
    adjusted = bias_direction if bias_direction != 0 else baseline
    if baseline == 0 and adjusted == 0:
        return {"usable": False}
    return {
        "usable": True,
        "tier": payload.get("tier"),
        "event_type": payload.get("event_type"),
        "consistency": payload.get("type_polarity_consistency"),
        "baseline": baseline,
        "adjusted": adjusted,
        "return": ret,
        "baseline_hit": baseline * ret > 0,
        "adjusted_hit": adjusted * ret > 0,
        "baseline_pnl": baseline * ret,
        "adjusted_pnl": adjusted * ret,
        "flipped": baseline != 0 and adjusted != 0 and baseline != adjusted,
        "bias": payload.get("direction_bias"),
    }


def _summary(items: list[dict]) -> dict:
    usable = [item for item in items if item.get("usable") and item["baseline"] != 0]
    if not usable:
        return {"n": 0}
    flipped = sum(1 for item in usable if item["flipped"])
    opposed = [item for item in usable if item["consistency"] == "opposed"]
    opposed_kept = sum(1 for item in opposed if not item["flipped"])
    weight_sum = sum(abs(item["bias"] or 0.0) for item in usable)
    weighted_pnl_sum = sum((item["bias"] or 0.0) * item["return"] for item in usable)
    return {
        "n": len(usable),
        "baseline_hit": round(statistics.fmean(item["baseline_hit"] for item in usable), 6),
        "adjusted_hit": round(statistics.fmean(item["adjusted_hit"] for item in usable), 6),
        "delta_hit": round(
            statistics.fmean(
                int(item["adjusted_hit"]) - int(item["baseline_hit"]) for item in usable
            ),
            6,
        ),
        "baseline_pnl_mean": round(statistics.fmean(item["baseline_pnl"] for item in usable), 6),
        "adjusted_pnl_mean": round(statistics.fmean(item["adjusted_pnl"] for item in usable), 6),
        "delta_pnl_mean": round(
            statistics.fmean(item["adjusted_pnl"] - item["baseline_pnl"] for item in usable), 6
        ),
        # 极性作为仓位权重：均值与“单位敞口”收益（消除平均仓位大小差异）。
        "weighted_pnl_mean": round(weighted_pnl_sum / len(usable), 6),
        "weighted_pnl_unit": round(weighted_pnl_sum / weight_sum, 6) if weight_sum else 0.0,
        "mean_abs_bias": round(weight_sum / len(usable), 6),
        "flip_rate": round(flipped / len(usable), 6),
        "opposed_n": len(opposed),
        "conflict_resolution_rate": round(opposed_kept / len(opposed), 6) if opposed else 1.0,
    }


def _group(items: Iterable[dict], key: str) -> dict[str, dict]:
    buckets: dict[str, list[dict]] = {}
    for item in items:
        if not item.get("usable"):
            continue
        buckets.setdefault(str(item.get(key)), []).append(item)
    return {name: _summary(group) for name, group in sorted(buckets.items())}


def run(rows: list[dict], horizon: str) -> dict:
    return_field = RETURN_FIELDS.get(horizon, RETURN_FIELDS["24h"])
    items = [result for row in rows if (result := _row_result(row, return_field)) is not None]
    usable = [item for item in items if item.get("usable")]
    return {
        "horizon": horizon,
        "rows": len(rows),
        "signals": len(usable),
        "coverage": round(len(usable) / len(rows), 6) if rows else 0.0,
        "overall": _summary(items),
        "by_tier": _group(usable, "tier"),
        "by_consistency": _group(usable, "consistency"),
        "by_event_type": _group(usable, "event_type"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 event_signal 方向增强评估")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--horizon", default="24h", choices=sorted(RETURN_FIELDS))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[exp] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[exp] 样本为空：{path}", file=sys.stderr)
        return 2

    report = run(rows, args.horizon)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    overall = report["overall"]
    print(f"[exp] rows={report['rows']} signals={report['signals']} → {out}")
    if overall.get("n"):
        print(
            f"  hit {overall['baseline_hit']:.4f}→{overall['adjusted_hit']:.4f} "
            f"Δhit={overall['delta_hit']:+.4f} Δpnl={overall['delta_pnl_mean']:+.6f} "
            f"flip={overall['flip_rate']:.4f} "
            f"conflict_resolved={overall['conflict_resolution_rate']:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
