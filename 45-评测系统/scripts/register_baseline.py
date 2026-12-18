#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从真实成交索引登记 GR-F3 baseline floor（首次登记，A-2）。

职责与边界：
- 只读真实成交索引（默认 23 域 `.workbuddy/trade_index/all_trades_index.jsonl`），
  不写业务库、不改交易数据；
- 只做「读真实样本 → 算指标+bootstrap CI → 首次登记 floor」，
  晋级（register）仍走 `evalctl value-gate --register --approved-by`；
- 已存在 floor 时拒绝执行（防静默覆盖 ratchet，需人工归档旧文件）。

用法（在 45-评测系统 目录下，避免 sys.path 拼接）：
    python3 -m scripts.register_baseline --dry-run
    python3 -m scripts.register_baseline --approved-by "user:<你的主体>"
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from core.baseline_registration import SPACES, detect_placeholder, pick_space
from core.baseline_stats import CI_SEED, RESAMPLES, summarize_pnl, summarize_returns
from core.incremental_value import BaselineFloorRegistry

BASE = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE.parent
DEFAULT_TRADES = (
    REPO_ROOT
    / "23-四层闭环自进化交易架构"
    / ".workbuddy"
    / "trade_index"
    / "all_trades_index.jsonl"
)
DEFAULT_OUT = BASE / "config" / "baseline_floors" / "22-ledger-live.yaml"


def load_returns(
    path: Path, *, record_source: str, require_pnl_valid: bool, exclude_test: bool
) -> tuple[list[float], list[float], list[dict]]:
    """按过滤条件取真实成交，返回 (收益率序列, 绝对盈亏序列, 选中记录)。"""
    selected: list[dict] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("is_backtest"):
                continue
            if require_pnl_valid and not row.get("pnl_valid"):
                continue
            if exclude_test and row.get("record_source") == "test":
                continue
            if record_source and row.get("record_source") != record_source:
                continue
            selected.append(row)
    returns = [float(row.get("pnl_pct") or 0.0) / 100.0 for row in selected]
    pnls = [float(row.get("pnl") or 0.0) for row in selected]
    return returns, pnls, selected


def build_registry(
    values: list[float],
    selected: list[dict],
    *,
    space: str,
    strategy_id: str,
    approved_by: str,
    out_path: Path,
    min_n: int,
    resamples: int,
    seed: int,
) -> BaselineFloorRegistry:
    stats = (
        summarize_returns(values, resamples=resamples, seed=seed)
        if space == "pnl_pct"
        else summarize_pnl(values, resamples=resamples, seed=seed)
    )
    directions = SPACES[space]["directions"]
    metrics = {
        name: {**stats[name], "n": stats["n"], "direction": directions[name]} for name in directions
    }
    windows = sorted(row.get("exit_time", "") for row in selected if row.get("exit_time"))
    digest = hashlib.sha256(
        "\n".join(sorted(str(row.get("trade_id", "")) for row in selected)).encode("utf-8")
    ).hexdigest()
    return BaselineFloorRegistry.create(
        out_path,
        strategy_id=strategy_id,
        run_id=f"TRADE-INDEX-{digest[:8]}",
        approved_by=approved_by,
        metrics=metrics,
        min_n=min_n,
        directions=directions,
        audit_note={
            "source": str(DEFAULT_TRADES.name),
            "window": f"{windows[0]}..{windows[-1]}" if windows else "unknown",
            "trades": stats["n"],
            "value_field": space,
            "unit": SPACES[space]["unit"],
            "filters": {
                "record_source": "11-yijing",
                "require_pnl_valid": True,
                "exclude_test": True,
                "exclude_backtest": True,
            },
            "stats": {"resamples": resamples, "seed": seed, "ci": "percentile 2.5/97.5"},
        },
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从真实成交登记 GR-F3 基线（首次登记）")
    parser.add_argument("--trades", default=str(DEFAULT_TRADES), help="成交索引 JSONL")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="floor YAML 输出路径")
    parser.add_argument("--strategy-id", default="22-ledger-live", help="策略标识")
    parser.add_argument("--approved-by", default="", help="登记确认人/授权主体（必填，D2）")
    parser.add_argument("--record-source", default="11-yijing", help="成交记录来源过滤")
    parser.add_argument(
        "--value-field", default="auto", choices=["auto", "pnl_pct", "pnl"], help="指标口径"
    )
    parser.add_argument("--min-n", type=int, default=100, help="最小样本量")
    parser.add_argument("--resamples", type=int, default=RESAMPLES, help="bootstrap 次数")
    parser.add_argument("--seed", type=int, default=CI_SEED, help="bootstrap 随机种子")
    parser.add_argument("--dry-run", action="store_true", help="只打印指标，不写 floor")
    args = parser.parse_args(argv)

    trades_path = Path(args.trades)
    if not trades_path.is_file():
        print(json.dumps({"error": f"成交索引不存在: {trades_path}"}, ensure_ascii=False))
        return 2
    returns, pnls, selected = load_returns(
        trades_path, record_source=args.record_source, require_pnl_valid=True, exclude_test=True
    )
    if len(selected) < args.min_n:
        print(
            json.dumps(
                {"error": f"样本不足：{len(selected)} < min_n={args.min_n}"}, ensure_ascii=False
            )
        )
        return 2
    try:
        detect_placeholder(selected)
        space = pick_space(args.value_field, returns, pnls)
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    values = returns if space == "pnl_pct" else pnls
    stats = (
        summarize_returns(values, resamples=args.resamples, seed=args.seed)
        if space == "pnl_pct"
        else summarize_pnl(values, resamples=args.resamples, seed=args.seed)
    )
    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "trades": len(values),
                    "value_field": space,
                    "unit": SPACES[space]["unit"],
                    "metrics": stats,
                },
                ensure_ascii=False,
            )
        )
        return 0
    if not args.approved_by.strip():
        print(
            json.dumps({"error": "首次登记必须提供 --approved-by（D2 人确认）"}, ensure_ascii=False)
        )
        return 2

    registry = build_registry(
        values,
        selected,
        space=space,
        strategy_id=args.strategy_id,
        approved_by=args.approved_by,
        out_path=Path(args.out),
        min_n=args.min_n,
        resamples=args.resamples,
        seed=args.seed,
    )
    print(
        json.dumps(
            {
                "registered": True,
                "path": str(Path(args.out)),
                "strategy_id": registry.strategy_id,
                "run_id": registry.run_id,
                "trades": len(values),
                "value_field": space,
                "unit": SPACES[space]["unit"],
                "metrics": registry.metrics,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
