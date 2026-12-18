# -*- coding: utf-8 -*-
"""GR-F4 实盘一致性门禁：回测好但实盘信号链不一致则降级/回滚。

三态裁决 ``pass`` / ``reject`` / ``insufficient-evidence``。比对同一策略在一段时间内
的**回测**与**实盘/影子**逐笔行为，检查：

1. 对齐样本数与信号一致率（同一 signal_id 的方向是否一致）；
2. 成交笔数偏离度；
3. 平均收益偏离度；
4. 实际滑点（bps）。

任一超阈值 → ``reject``（触发降级/回滚），证据不足 → ``insufficient-evidence``。
``pass`` 才允许继续放量。台账 SSoT：61-工程护栏工程/GUARDRAIL_REGISTRY.md。
"""

from __future__ import annotations

import math
from typing import Any

VERSION = "gr-f4-consistency-gate.v1"
DEFAULT_THRESHOLDS = {
    "min_aligned_trades": 30,
    "signal_consistency_min": 0.90,
    "trade_count_deviation_max": 0.20,
    "return_deviation_max": 0.01,
    "slippage_bps_max": 50.0,
}


class ConsistencyGateError(ValueError):
    """记录结构非法（执行错误，非三态语义拒绝）。"""


def judge(record: Any) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise ConsistencyGateError("记录必须是 JSON 对象")
    strategy_id = record.get("strategy_id")
    if not isinstance(strategy_id, str) or not strategy_id.strip():
        raise ConsistencyGateError("strategy_id 必须为非空字符串")
    thresholds = _resolve_thresholds(record.get("thresholds"))
    bt = _side_trades(record.get("backtest"), "backtest")
    live = _side_trades(record.get("live"), "live")

    checks: dict[str, str] = {}
    reasons: list[str] = []
    metrics: dict[str, float] = {}

    bt_map = {trade["signal_id"]: trade for trade in bt["trades"]}
    live_map = {trade["signal_id"]: trade for trade in live["trades"]}
    aligned = [sid for sid in bt_map if sid in live_map]
    metrics["aligned_trades"] = float(len(aligned))

    if len(aligned) < thresholds["min_aligned_trades"]:
        checks["aligned_sample"] = "insufficient-evidence"
        reasons.append(f"f4_insufficient_aligned:{len(aligned)}<{thresholds['min_aligned_trades']}")
    else:
        checks["aligned_sample"] = "pass"

    if aligned:
        same = sum(1 for sid in aligned if bt_map[sid]["side"] == live_map[sid]["side"])
        consistency = same / len(aligned)
        metrics["signal_consistency"] = consistency
        if consistency < thresholds["signal_consistency_min"]:
            checks["signal_consistency"] = "reject"
            reasons.append(f"f4_signal_inconsistent:{consistency:.3f}")
        else:
            checks["signal_consistency"] = "pass"
    else:
        checks["signal_consistency"] = "insufficient-evidence"

    count_dev = abs(len(live["trades"]) - len(bt["trades"])) / max(len(bt["trades"]), 1)
    metrics["trade_count_deviation"] = count_dev
    if count_dev > thresholds["trade_count_deviation_max"]:
        checks["trade_count"] = "reject"
        reasons.append(f"f4_trade_count_deviation:{count_dev:.3f}")
    else:
        checks["trade_count"] = "pass"

    if aligned:
        bt_mean = sum(bt_map[sid]["pnl_pct"] for sid in aligned) / len(aligned)
        live_mean = sum(live_map[sid]["pnl_pct"] for sid in aligned) / len(aligned)
        ret_dev = abs(live_mean - bt_mean)
        metrics["return_deviation"] = ret_dev
        if ret_dev > thresholds["return_deviation_max"]:
            checks["return_deviation"] = "reject"
            reasons.append(f"f4_return_deviation:{ret_dev:.4f}")
        else:
            checks["return_deviation"] = "pass"

    slippage = _read_slippage(record.get("live"))
    if slippage is None:
        checks["slippage"] = "insufficient-evidence"
        reasons.append("f4_slippage_missing")
    else:
        metrics["slippage_bps"] = slippage
        if slippage > thresholds["slippage_bps_max"]:
            checks["slippage"] = "reject"
            reasons.append(f"f4_slippage_exceeded:{slippage:g}>{thresholds['slippage_bps_max']:g}")
        else:
            checks["slippage"] = "pass"

    values = set(checks.values())
    if "reject" in values:
        verdict = "reject"
    elif "insufficient-evidence" in values:
        verdict = "insufficient-evidence"
    else:
        verdict = "pass"

    return {
        "version": VERSION,
        "strategy_id": strategy_id.strip(),
        "verdict": verdict,
        "allowed": verdict == "pass",
        "action": {"pass": "promote", "reject": "downgrade-or-rollback"}.get(verdict, "hold"),
        "reasons": reasons,
        "checks": checks,
        "metrics": metrics,
        "thresholds": thresholds,
        "input": record,
    }


def _side_trades(value: Any, field: str) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(value, dict):
        raise ConsistencyGateError(f"{field} 必须是对象（含 trades）")
    trades = value.get("trades")
    if not isinstance(trades, list):
        raise ConsistencyGateError(f"{field}.trades 必须是列表")
    parsed: list[dict[str, Any]] = []
    for trade in trades:
        if not isinstance(trade, dict):
            raise ConsistencyGateError(f"{field}.trades 元素必须是对象")
        signal_id = trade.get("signal_id")
        if not isinstance(signal_id, str) or not signal_id.strip():
            raise ConsistencyGateError(f"{field}.trades.signal_id 必须为非空字符串")
        side = trade.get("side")
        if side not in ("long", "short"):
            raise ConsistencyGateError(f"{field}.trades.side 必须为 long/short")
        pnl = trade.get("pnl_pct")
        if isinstance(pnl, bool) or not isinstance(pnl, (int, float)) or not math.isfinite(pnl):
            raise ConsistencyGateError(f"{field}.trades.pnl_pct 必须是有限数值")
        parsed.append({"signal_id": signal_id.strip(), "side": side, "pnl_pct": float(pnl)})
    return {"trades": parsed}


def _read_slippage(live: Any) -> float | None:
    if not isinstance(live, dict):
        return None
    value = live.get("slippage_bps")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _resolve_thresholds(overrides: Any) -> dict[str, float]:
    thresholds = dict(DEFAULT_THRESHOLDS)
    if overrides is None:
        return thresholds
    if not isinstance(overrides, dict):
        raise ConsistencyGateError("thresholds 必须是对象")
    for key, raw in overrides.items():
        if key not in DEFAULT_THRESHOLDS:
            raise ConsistencyGateError(f"thresholds 含未知键：{key}")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            raise ConsistencyGateError(f"thresholds.{key} 必须是数值")
        thresholds[key] = float(raw)
    return thresholds
