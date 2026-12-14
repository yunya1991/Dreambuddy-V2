#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-06 只读数据审计/回测入口。

默认只做审计，不执行假设检验；即使提供 --dataset，也必须显式
``--approve-protocol``（表示用户已批准 Spec §9.1 的样本与阈值）才评估。
报告写到 --output 指定位置；本 CLI 不写数据库、不发单。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from .backtest import run_p1_backtests
from .backtest_data import audit_backtest_inputs, build_h2_dataset


def _read_json(path: Optional[str]) -> Dict[str, Any]:
    if not path:
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="BDSM valuation v2 P1-06 audit/backtest")
    parser.add_argument("--snapshot-dir", default="11-易经推理系统/.workbuddy/bdsm")
    parser.add_argument("--db", default="19-数据访问层/data/dreambuddy_core.db")
    parser.add_argument("--dataset", help="预先对齐的 H1/H2/H3/H7 JSON 数据集")
    parser.add_argument("--output", required=True, help="报告 JSON 输出路径")
    parser.add_argument(
        "--approve-protocol",
        action="store_true",
        help="用户已明确批准 §9.1 预注册样本/阈值；不要仅为运行而设置",
    )
    parser.add_argument("--alpha", type=float, default=0.10)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    audit = audit_backtest_inputs(args.snapshot_dir, args.db)
    dataset: Dict[str, Any] = {}
    dataset_error: Optional[str] = None
    if args.dataset:
        try:
            dataset = _read_json(args.dataset)
        except (OSError, ValueError) as exc:
            dataset_error = f"{type(exc).__name__}: {exc}"

    try:
        h2_dataset = build_h2_dataset(args.snapshot_dir, args.db)
    except Exception as exc:
        h2_dataset = {"h2_build_error": f"{type(exc).__name__}: {exc}"}
    merged_dataset = {**h2_dataset, **dataset}
    report = run_p1_backtests(
        merged_dataset,
        protocol_approved=bool(args.approve_protocol),
        alpha=args.alpha,
    )
    report["data_audit"] = audit
    report["report_only"] = True
    report["dataset_error"] = dataset_error
    report["generated_by"] = "force_vector.valuation.backtest_cli"

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    if not args.approve_protocol and args.dataset:
        return 2
    if dataset_error:
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
