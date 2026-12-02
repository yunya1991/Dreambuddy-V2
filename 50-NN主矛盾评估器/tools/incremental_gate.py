#!/usr/bin/env python3
"""P2-5：43 权重 >0 前的增量信息门禁（阈值来自 PREREG，禁止放宽）。

输入报告字段：
- ic：43 相对 11 基线的样本外增量 IC（必须 > 0）
- corr_with_11：43 与 11-bcrm-tactical 逐币方向相关性（|ρ| < 0.5）
- sharpe_delta：组合 Sharpe 变化（下降不超过 0.10）
- mdd_delta_pct：最大回撤劣化比例（不超过 5%）
- turnover_increase：换手增幅（不超过 20%）

任何字段缺失或任一阈值不达标 → passed=false（fail-closed）。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

THRESHOLDS = {
    "min_ic": 0.0,
    "max_abs_corr": 0.5,
    "min_sharpe_delta": -0.10,
    "max_mdd_delta_pct": 0.05,
    "max_turnover_increase": 0.20,
}

REQUIRED_FIELDS = ("ic", "corr_with_11", "sharpe_delta", "mdd_delta_pct", "turnover_increase")


def evaluate(report: dict[str, Any] | None) -> dict[str, Any]:
    data = report if isinstance(report, dict) else {}
    missing = [key for key in REQUIRED_FIELDS if not isinstance(data.get(key), (int, float))]
    failed: list[str] = []
    if missing:
        failed.append("missing_fields")

    if isinstance(data.get("ic"), (int, float)) and float(data["ic"]) <= THRESHOLDS["min_ic"]:
        failed.append("ic")
    if (
        isinstance(data.get("corr_with_11"), (int, float))
        and abs(float(data["corr_with_11"])) >= THRESHOLDS["max_abs_corr"]
    ):
        failed.append("corr_with_11")
    if (
        isinstance(data.get("sharpe_delta"), (int, float))
        and float(data["sharpe_delta"]) < THRESHOLDS["min_sharpe_delta"]
    ):
        failed.append("sharpe_delta")
    if (
        isinstance(data.get("mdd_delta_pct"), (int, float))
        and float(data["mdd_delta_pct"]) > THRESHOLDS["max_mdd_delta_pct"]
    ):
        failed.append("mdd_delta_pct")
    if (
        isinstance(data.get("turnover_increase"), (int, float))
        and float(data["turnover_increase"]) > THRESHOLDS["max_turnover_increase"]
    ):
        failed.append("turnover_increase")

    return {
        "passed": not failed,
        "failed": failed,
        "missing_fields": missing,
        "thresholds": THRESHOLDS,
        "action": "enable_43_weight" if not failed else "keep_43_weight_zero",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="43 增量信息门禁（P2-5）")
    parser.add_argument("report", help="增量评估报告 JSON 路径")
    args = parser.parse_args(argv)
    path = Path(args.report)
    report = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    result = evaluate(report)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
