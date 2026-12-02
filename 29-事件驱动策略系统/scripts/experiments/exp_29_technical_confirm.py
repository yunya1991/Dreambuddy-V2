#!/usr/bin/env python3
"""技术确认过滤器消融（预注册 2026-12-02，4H）。

规则（先验固定，不调参）：
    * 事件方向 = ``sign(matrix_score)``；
    * 确认 = 事件后首根 1H bar 收盘站上/跌破 MA20，且成交量 ≥1.5× 前20根均量；
    * 仅确认成立时执行 veto（拦反向仓）；未确认不拦；
    * 收益 = 入场（首根 bar 收盘）→ t0+4h 最后一根 bar；规则基线 = 全部事件都拦。

门禁（全部满足才通过）：
    G1 命中率：确认组 > 全部组，且 ≥3/4 窗（每窗确认样本 ≥30）；
    G2 经济：确认组总净收益 ≥ 全部组（规则）；
    G3 覆盖：确认组行数 / 可用行数 ≥ 20%。

用法：
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_29_technical_confirm.py
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.technical_confirm import (  # noqa: E402
    CONFIRM_BUCKETS,
    HORIZON_H,
    confirm_event,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "exp_29_technical_confirm.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
MIN_CONFIRM_ROWS = 30
MIN_COVERAGE = 0.20


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _direction(value: Any) -> int:
    try:
        score = float(value)
    except (TypeError, ValueError):
        return 0
    if score > 0:
        return 1
    if score < 0:
        return -1
    return 0


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def build_records(rows: Sequence[Mapping[str, Any]], horizon_h: float = HORIZON_H) -> list[dict]:
    records: list[dict] = []
    for row in rows:
        bucket = str(row.get("asset_class") or "")
        if bucket not in CONFIRM_BUCKETS:
            continue
        moment = _parse_ts(row.get("ts"))
        direction = _direction(row.get("matrix_score"))
        if moment is None or direction == 0:
            continue
        result = confirm_event(bucket, moment, direction, horizon_h=horizon_h)
        if not result.get("available") or result.get("forward_return") is None:
            continue
        forward = float(result["forward_return"])
        records.append(
            {
                "ts": moment,
                "bucket": bucket,
                "direction": direction,
                "forward_return": forward,
                "correct": (forward > 0) == (direction > 0),
                "confirmed": bool(result.get("confirmed")),
                "impact_confirmed": bool(result.get("impact_confirmed")),
                "direction_confirmed": bool(result.get("direction_confirmed")),
                "timing_ok": bool(result.get("timing_ok")),
                "quality_weight": float(result.get("quality_weight") or 0.0),
                "vol_ratio": result.get("vol_ratio"),
                "above_ma": result.get("above_ma"),
            }
        )
    return records


def summarize(records: Sequence[Mapping[str, Any]]) -> dict:
    n = len(records)
    if n == 0:
        return {"n": 0, "hit_rate": None, "net": 0.0, "avg_saved": None, "avg_missed": None}
    hits = sum(1 for row in records if row["correct"])
    saved = [abs(float(row["forward_return"])) for row in records if row["correct"]]
    missed = [abs(float(row["forward_return"])) for row in records if not row["correct"]]
    weights = [float(row.get("quality_weight") or 0.0) for row in records]
    signed = [int(row.get("direction") or 1) * float(row["forward_return"]) for row in records]
    weight_sum = sum(weights)
    return {
        "n": n,
        "hit_rate": round(hits / n, 4),
        "net": round(sum(saved) - sum(missed), 4),
        "avg_saved": round(statistics.fmean(saved), 6) if saved else 0.0,
        "avg_missed": round(statistics.fmean(missed), 6) if missed else 0.0,
        "quality_weight_mean": round(weight_sum / n, 4),
        "baseline_pnl_mean": round(statistics.fmean(signed), 6),
        "weighted_pnl_mean": round(sum(w * s for w, s in zip(weights, signed, strict=True)) / n, 6),
        "weighted_pnl_unit": (
            round(sum(w * s for w, s in zip(weights, signed, strict=True)) / weight_sum, 6)
            if weight_sum
            else 0.0
        ),
    }


def weight_bucket_summary(records: Sequence[Mapping[str, Any]]) -> dict[str, dict]:
    """按质量权重分桶，检验软权重是否有单调区分度。"""
    bounds = ((0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 1.01))
    output: dict[str, dict] = {}
    for low, high in bounds:
        part = [row for row in records if low <= float(row.get("quality_weight") or 0.0) < high]
        output[f"{low:.1f}-{min(high, 1.0):.1f}"] = summarize(part)
    return output


def _cutoffs(
    records: Sequence[Mapping[str, Any]], fractions: Sequence[float]
) -> list[tuple[float, datetime]]:
    times = sorted(row["ts"] for row in records)
    out: list[tuple[float, datetime]] = []
    for fraction in fractions:
        index = min(len(times), max(1, int(round(len(times) * fraction))))
        out.append((float(fraction), times[index - 1]))
    return out


def run(records: Sequence[Mapping[str, Any]], fractions: Sequence[float]) -> dict:
    windows: list[dict] = []
    for fraction, cutoff in _cutoffs(records, fractions):
        part = [row for row in records if row["ts"] <= cutoff]
        all_stats = summarize(part)
        conf = [row for row in part if row["confirmed"]]
        conf_stats = summarize(conf)
        windows.append(
            {
                "fraction": fraction,
                "cutoff_ts": cutoff.isoformat(),
                "all": all_stats,
                "confirmed": conf_stats,
                "hit_improved": bool(
                    conf_stats["n"] >= MIN_CONFIRM_ROWS
                    and conf_stats["hit_rate"] is not None
                    and all_stats["hit_rate"] is not None
                    and conf_stats["hit_rate"] > all_stats["hit_rate"]
                ),
                "net_improved": conf_stats["net"] >= all_stats["net"],
            }
        )
    overall_all = summarize(records)
    overall_conf = summarize([row for row in records if row["confirmed"]])
    coverage = overall_conf["n"] / max(1, overall_all["n"])
    hit_windows = sum(1 for window in windows if window["hit_improved"])
    net_windows = sum(1 for window in windows if window["net_improved"])
    gate = {
        "hit_better_windows": hit_windows,
        "hit_better_required": 3,
        "hit_gate_passed": hit_windows >= 3,
        "net_ge_rule": overall_conf["net"] >= overall_all["net"],
        "coverage": round(coverage, 4),
        "coverage_required": MIN_COVERAGE,
        "coverage_gate_passed": coverage >= MIN_COVERAGE,
    }
    gate["passed"] = bool(
        gate["hit_gate_passed"] and gate["net_ge_rule"] and gate["coverage_gate_passed"]
    )
    if gate["passed"]:
        verdict = "通过预注册门禁，可进入 veto 经济验收的下一轮"
    elif not gate["hit_gate_passed"]:
        verdict = "不通过：命中率提升不足 3/4 窗"
    elif not gate["net_ge_rule"]:
        verdict = "不通过：确认过滤后总净收益低于规则（覆盖率收缩的代价）"
    else:
        verdict = "不通过：确认覆盖率不足 20%"
    return {
        "overall": {"all": overall_all, "confirmed": overall_conf},
        "by_weight": weight_bucket_summary(records),
        "windows": windows,
        "gate": gate,
        "verdict": verdict,
        "net_better_windows": net_windows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="技术确认过滤器消融（4H）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--horizon-h", type=float, default=HORIZON_H)
    parser.add_argument(
        "--fractions",
        default=",".join(str(value) for value in DEFAULT_FRACTIONS),
    )
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2

    records = build_records(rows, horizon_h=args.horizon_h)
    if not records:
        print("[ERROR] 无可用小时线样本（仅 XAU/BTC/NVDA）", file=sys.stderr)
        return 1
    fractions = tuple(float(part) for part in args.fractions.split(",") if part.strip())
    report = {
        "samples": str(path),
        "horizon_h": args.horizon_h,
        "buckets": sorted(CONFIRM_BUCKETS),
        "rule": "direction=sign(matrix_score); confirm=MA20+volume>=1.5x; block only when confirmed",
        **run(records, fractions),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"rows={len(records)} buckets={report['buckets']}")
    print("overall", report["overall"])
    for window in report["windows"]:
        print(
            f"  W{window['fraction']}: all={window['all']} confirmed={window['confirmed']} "
            f"hit_better={window['hit_improved']} net_better={window['net_improved']}"
        )
    print("gate", report["gate"])
    print("verdict", report["verdict"], "out", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
