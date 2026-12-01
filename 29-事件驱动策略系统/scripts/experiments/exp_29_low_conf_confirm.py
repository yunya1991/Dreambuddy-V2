#!/usr/bin/env python3
"""低置信度场景的技术确认辅助（4H，预注册探索）。

假设：
    * 模型概率靠近 0.5（|p_up-0.5| ≤ margin）时，方向信息弱；
    * 此时若事件后首根 1H bar 满足 MA20 + 量能 1.5× 确认，则执行 veto；
      未确认则放弃拦截（abstain）。

对照（同一 test 集、同一低置信度子集）：
    * block_all_low：低置信度全部拦（规则代理）；
    * block_confirmed_low：低置信度且技术确认才拦；
    * abstain_low：低置信度全不拦。

门禁（主 margin=0.05，探索网格 0.03–0.15）：
    * 确认组 n ≥ 30；
    * 确认组净收益 ≥ 全部低置信度组；
    * 确认组命中率 ≥ 全部低置信度组。

注意：技术确认仅覆盖 XAU/BTC/NVDA；其余桶视为未确认（FAIL-OPEN）。

用法：
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_29_low_conf_confirm.py \
        --samples ml_data/event_samples_365d_ev_micro_1h_next.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.m1_model import (  # noqa: E402
    EMBARGO_DAYS,
    event_level_split,
    predict_proba,
    train_m1,
)
from event_driven.technical_confirm import CONFIRM_BUCKETS, confirm_event  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_1h_next.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "exp_29_low_conf_confirm.json"
DEFAULT_MARGIN = 0.05
MARGINS = (0.03, 0.05, 0.08, 0.10, 0.15)
MIN_CONFIRMED = 30


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def load_samples(path: Path) -> list[dict]:
    rows: list[dict] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def summarize(rows: Sequence[Mapping[str, Any]]) -> dict:
    n = len(rows)
    if n == 0:
        return {"n": 0, "hit_rate": None, "net": 0.0}
    hits = sum(1 for row in rows if row["correct"])
    net = sum(
        abs(row["forward_return"]) if row["correct"] else -abs(row["forward_return"])
        for row in rows
    )
    return {"n": n, "hit_rate": round(hits / n, 4), "net": round(net, 4)}


def build_records(test_rows: Sequence[Mapping[str, Any]], probs: Sequence[float]) -> list[dict]:
    records: list[dict] = []
    for row, probability in zip(test_rows, probs, strict=False):
        forward = row.get("forward_return_4h")
        if forward is None:
            continue
        matrix = _to_float(row.get("matrix_score"))
        if matrix == 0:
            continue
        moment = _parse_ts(row.get("ts"))
        if moment is None:
            continue
        direction = 1 if matrix > 0 else -1
        bucket = str(row.get("asset_class") or "")
        result = confirm_event(bucket, moment, direction)
        confirmed = bool(result.get("available") and result.get("confirmed"))
        ret = float(forward)
        records.append(
            {
                "ts": moment,
                "bucket": bucket,
                "direction": direction,
                "p_up": float(probability),
                "forward_return": ret,
                "correct": (ret > 0) == (direction > 0),
                "confirmed": confirmed,
                "confirm_available": bool(result.get("available")),
            }
        )
    return records


def evaluate(records: Sequence[Mapping[str, Any]], margin: float) -> dict:
    low = [row for row in records if abs(row["p_up"] - 0.5) <= margin]
    confirmed = [row for row in low if row["confirmed"]]
    high = [row for row in records if abs(row["p_up"] - 0.5) > margin]
    low_all = summarize(low)
    low_conf = summarize(confirmed)
    high_all = summarize(high)
    gate = {
        "n_confirmed": low_conf["n"],
        "min_confirmed": MIN_CONFIRMED,
        "n_gate": low_conf["n"] >= MIN_CONFIRMED,
        "hit_ge_low": (
            low_conf["hit_rate"] is not None
            and low_all["hit_rate"] is not None
            and low_conf["hit_rate"] >= low_all["hit_rate"]
        ),
        "net_ge_low": low_conf["net"] >= low_all["net"],
    }
    gate["passed"] = bool(gate["n_gate"] and gate["hit_ge_low"] and gate["net_ge_low"])
    return {
        "margin": margin,
        "low_all": low_all,
        "low_confirmed": low_conf,
        "high_all": high_all,
        "gate": gate,
    }


def run(rows: Sequence[Mapping[str, Any]], margins: Sequence[float]) -> dict:
    split = event_level_split(rows, embargo_days=EMBARGO_DAYS)
    result = train_m1(rows, model_dir=None, embargo_days=EMBARGO_DAYS, label_horizon="4h")
    if not result.get("trained"):
        return {"trained": False, "reason": result.get("reason"), "samples": len(rows)}
    probs = predict_proba(result, split["test"])
    records = build_records(split["test"], probs)
    reports = [evaluate(records, margin) for margin in margins]
    primary = next(
        (item for item in reports if abs(item["margin"] - DEFAULT_MARGIN) < 1e-9), reports[0]
    )
    return {
        "trained": True,
        "n_samples": len(rows),
        "n_test": len(split["test"]),
        "n_records": len(records),
        "n_confirm_available": sum(1 for row in records if row["confirm_available"]),
        "metrics": (result.get("manifest") or {}).get("metrics") or {},
        "reports": reports,
        "primary": primary,
        "any_passed": any(item["gate"]["passed"] for item in reports),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="低置信度场景的技术确认辅助")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--margins", default=",".join(str(value) for value in MARGINS))
    args = parser.parse_args(argv)
    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_samples(path)
    margins = tuple(float(part) for part in args.margins.split(",") if part.strip())
    report = {"samples": str(path), "buckets": sorted(CONFIRM_BUCKETS), **run(rows, margins)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not report.get("trained"):
        print("[ERROR] 训练失败：", report.get("reason"), file=sys.stderr)
        return 1
    print(
        "n_test",
        report["n_test"],
        "records",
        report["n_records"],
        "confirm_available",
        report["n_confirm_available"],
    )
    for item in report["reports"]:
        print(
            item["margin"],
            "low",
            item["low_all"],
            "conf",
            item["low_confirmed"],
            "gate",
            item["gate"],
        )
    print("any_passed", report["any_passed"], "out", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
