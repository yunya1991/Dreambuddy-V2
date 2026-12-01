#!/usr/bin/env python3
"""13 域离场门禁回测（walk-forward，SPEC AC-7 / Task 9）
=========================================================

用历史 K 线做 walk-forward 分折，对同一段行情分别评估：
  - 13 域离场（复用 Task 8 的最优参数 + ExitEngine 逐 bar 模拟）
  - OCO 基线（固定百分比止损/止盈，近似 22 域 OCO 硬单）
输出 AC-7 门禁清单与趋势期稳健性评分，供 Task 10 灰度上线前判定。

门禁项（全部满足才 pass）：
  1. ``trend_avg_pnl_nonneg``：13 域趋势期每笔净收益均值 ≥ 0
  2. ``drawdown_ok``：各折最大回撤的最大值 ≤ 阈值（默认 0.35）
  3. ``not_worse_than_oco``：13 域均值 ≥ OCO 均值 − 容差（默认 0.2%）
  4. ``fold_stability_ok``：各折均值稳定性评分 ≥ 3（TR-8.4）

**只读评估，不下单、不写生效配置。** 用法::

    python scripts/exit_gate_backtest.py --symbol BTC --regime trend \
        --params-json artifacts/exit_optim/BTC_trend_result.json --folds 4
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

BASE_DIR = Path(__file__).resolve().parent.parent  # 13-通用风控模块
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
_SCRIPTS = BASE_DIR / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import optimize_exit_params as oep  # noqa: E402  复用评估/ATR/加载器（单一实现）

_ARTIFACTS_DIR = BASE_DIR / "artifacts" / "exit_gate"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _col(df: Optional[Any], name: str) -> Optional[List[float]]:
    """取列并转 float 列表；缺失/不可转 → None。"""
    if df is None:
        return None
    try:
        col = df[name]
    except Exception:
        return None
    vals = getattr(col, "values", col)
    try:
        return [float(x) for x in vals]
    except Exception:
        return None


def _slice_df(df: Any, start: int, end: int) -> Dict[str, List[float]]:
    """按 [start, end) 切片，保留 close/high/low 列。"""
    out: Dict[str, List[float]] = {}
    for name in ("close", "high", "low"):
        col = _col(df, name)
        if col is not None:
            out[name] = col[start:end]
    return out


def walk_forward_folds(n: int, folds: int) -> List[tuple]:
    """把 n 个 bar 切成 folds 段连续区间 [start, end)，互不重叠、尽量等长。"""
    folds = max(1, int(folds))
    if n <= 0:
        return []
    bounds = [round(i * n / folds) for i in range(folds + 1)]
    out = []
    for i in range(folds):
        a, b = int(bounds[i]), int(bounds[i + 1])
        if b > a:
            out.append((a, b))
    return out


def _perf(trades: Sequence[float]) -> Dict[str, float]:
    """由每笔净收益序列计算 {avg_pnl, max_dd, n_trades}（不跨笔复利，口径 B）。"""
    m = oep._metrics(list(trades), compounding=False)
    return {"avg_pnl": m["trend_pnl"], "max_dd": m["max_dd"], "n_trades": m["n_trades"]}


# ---------------------------------------------------------------------------
# OCO 基线与 13 域评估
# ---------------------------------------------------------------------------
def simulate_oco(
    df: Optional[Any],
    *,
    sl_pct: float = 0.015,
    tp_pct: float = 0.03,
    fee: float = 0.001,
    entry_ma: int = 50,
    ma_slope: int = 5,
) -> Dict[str, float]:
    """OCO 基线：多头每笔开仓后，收盘价触及 SL/TP 即平，否则序列结束平。

    近似 22 域 OCO 硬单（固定 1.5% SL / 3% TP）；与 13 域使用**同一入场过滤**
    （价格在 N 期均线上方且均线上行），保证对比公平。仅用收盘价触发。
    """
    closes = _col(df, "close")
    if not closes or len(closes) < 2:
        return {"avg_pnl": 0.0, "max_dd": 0.0, "n_trades": 0}
    ma = oep._moving_average(closes, entry_ma) if entry_ma > 0 else None
    n = len(closes)
    trades: List[float] = []
    i = 0
    while i < n - 1:
        if ma is not None and not oep._entry_ok(closes, ma, i, entry_ma, ma_slope):
            i += 1
            continue
        entry = closes[i]
        if not math.isfinite(entry) or entry <= 0:
            i += 1
            continue
        sl_price = entry * (1.0 - sl_pct)
        tp_price = entry * (1.0 + tp_pct)
        exit_i, exit_px = n - 1, closes[n - 1]
        for j in range(i, n):
            px = closes[j]
            if not math.isfinite(px):
                continue
            if px <= sl_price or px >= tp_price:
                exit_i, exit_px = j, px
                break
        trades.append(exit_px / entry - 1.0 - 2.0 * fee)
        i = exit_i + 1
    return _perf(trades)


def _aggregate(per_fold: List[Dict[str, float]]) -> Dict[str, Any]:
    """汇总各折指标：均值、最差回撤、总交易数、各折均值列表。"""
    if not per_fold:
        return {"avg_pnl": 0.0, "worst_dd": 0.0, "n_trades": 0, "fold_avg_pnls": []}
    fold_avg = [float(f["avg_pnl"]) for f in per_fold]
    return {
        "avg_pnl": float(sum(fold_avg) / len(fold_avg)),
        "worst_dd": float(max(float(f["max_dd"]) for f in per_fold)),
        "n_trades": int(sum(int(f["n_trades"]) for f in per_fold)),
        "fold_avg_pnls": fold_avg,
    }


def fold_stability_score(avg_pnls: Sequence[float]) -> int:
    """各折均值稳定性评分 1-5（TR-8.4）：变异系数 cv = std / |mean|。

    cv ≤0.25→5，≤0.5→4，≤1.0→3，≤2.0→2，其余→1；均值 ≤0 一律 ≤2。
    """
    vals = [float(x) for x in avg_pnls]
    if len(vals) < 2:
        return 1
    mean = sum(vals) / len(vals)
    var = sum((x - mean) ** 2 for x in vals) / len(vals)
    std = math.sqrt(var)
    if mean <= 0:
        return 2 if std <= 1.0 else 1
    cv = std / abs(mean)
    if cv <= 0.25:
        return 5
    if cv <= 0.5:
        return 4
    if cv <= 1.0:
        return 3
    if cv <= 2.0:
        return 2
    return 1


def run_gate(
    symbol: str,
    regime: str,
    df: Optional[Any],
    params: Dict[str, Any],
    *,
    folds: int = 4,
    fee: float = 0.001,
    max_dd: float = 0.35,
    oco_sl: float = 0.015,
    oco_tp: float = 0.03,
    oco_tolerance: float = 0.002,
    entry_ma: int = 50,
    ma_slope: int = 5,
    regime_aware: bool = True,
    regime_provider: Optional[Any] = None,
    chop_params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """对单 symbol/regime 跑 walk-forward 门禁评估，返回含 pass 的报告。

    ``regime_aware=True``（默认）时**逐笔开仓前**按尾窗判定 regime：命中 ``regime``
    （如 trend）用 ``params``，否则用 ``chop_params``；regime 无关时全部用 ``params``。
    趋势期门禁只在逐笔 regime==``regime`` 的交易上判定（对齐 AC-3/AC-7）。
    """
    closes = _col(df, "close")
    if not closes or len(closes) < 4:
        return {
            "symbol": symbol,
            "regime": regime,
            "folds": 0,
            "params": params,
            "domain13": _aggregate([]),
            "oco": _aggregate([]),
            "fold_regimes": [],
            "trend_folds": 0,
            "gate": {
                "trend_avg_pnl_nonneg": False,
                "drawdown_ok": False,
                "not_worse_than_oco": False,
                "fold_stability_score": 1,
                "fold_stability_ok": False,
                "passed": False,
            },
            "pass": False,
            "error": "no_data",
            "ts": datetime.now(timezone.utc).isoformat(),
        }

    fallback_params = chop_params if chop_params is not None else oep.sample_params("chop", 42, 0)

    ranges = walk_forward_folds(len(closes), folds)
    d13_folds: List[Dict[str, float]] = []
    oco_folds: List[Dict[str, float]] = []
    for a, b in ranges:
        sub = _slice_df(df, a, b)
        d13_folds.append(
            _domain13_fold(
                df,
                a,
                b,
                regime,
                params,
                fee,
                entry_ma,
                ma_slope,
                regime_aware=regime_aware,
                chop_params=fallback_params,
                regime_provider=regime_provider,
            )
        )
        oco_folds.append(
            simulate_oco(
                sub, sl_pct=oco_sl, tp_pct=oco_tp, fee=fee, entry_ma=entry_ma, ma_slope=ma_slope
            )
        )

    d13 = _aggregate(d13_folds)
    oco = _aggregate(oco_folds)
    trend_total_n = int(sum(int(f.get("trend_n", 0)) for f in d13_folds))
    trend_avg = (
        (
            sum(float(f.get("trend_avg_pnl", 0.0)) * int(f.get("trend_n", 0)) for f in d13_folds)
            / trend_total_n
        )
        if trend_total_n
        else 0.0
    )
    trend_fold_avgs = [float(f["trend_avg_pnl"]) for f in d13_folds if int(f.get("trend_n", 0)) > 0]
    trend_folds = len(trend_fold_avgs)
    fold_regimes = [f.get("regime_mode", "default") for f in d13_folds]
    score = fold_stability_score(trend_fold_avgs) if trend_folds >= 2 else 1

    gate = {
        # 趋势期 avg PnL 只在 trend 折上判定（regime 感知，对齐 AC-3/AC-7）
        "trend_avg_pnl_nonneg": bool(trend_folds > 0 and trend_avg >= 0.0),
        "drawdown_ok": bool(d13["worst_dd"] <= float(max_dd)),
        "not_worse_than_oco": bool(d13["avg_pnl"] >= oco["avg_pnl"] - float(oco_tolerance)),
        "fold_stability_score": int(score),
        "fold_stability_ok": bool(score >= 3),
    }
    gate["passed"] = all(
        gate[k]
        for k in ("trend_avg_pnl_nonneg", "drawdown_ok", "not_worse_than_oco", "fold_stability_ok")
    )
    return {
        "symbol": symbol,
        "regime": regime,
        "folds": len(ranges),
        "params": params,
        "chop_params": fallback_params,
        "fold_regimes": fold_regimes,
        "trend_folds": trend_folds,
        "trend_avg_pnl": trend_avg,
        "domain13": d13,
        "oco": oco,
        "thresholds": {
            "max_dd": max_dd,
            "oco_sl": oco_sl,
            "oco_tp": oco_tp,
            "oco_tolerance": oco_tolerance,
            "entry_ma": entry_ma,
            "ma_slope": ma_slope,
            "compounding": False,
            "regime_aware": regime_aware,
        },
        "gate": gate,
        "pass": gate["passed"],
        "ts": datetime.now(timezone.utc).isoformat(),
    }


def _domain13_fold(
    df: Any,
    a: int,
    b: int,
    regime: str,
    params: Dict[str, Any],
    fee: float,
    entry_ma: int = 50,
    ma_slope: int = 5,
    *,
    regime_aware: bool = True,
    chop_params: Optional[Dict[str, Any]] = None,
    regime_provider: Optional[Any] = None,
) -> Dict[str, float]:
    """13 域单折：返回 {avg_pnl, max_dd, n_trades, trend_avg_pnl, trend_n, regime_mode}。

    逐笔 regime 感知：仅 ``regime`` 交易计入趋势期门禁指标；``regime_mode`` 为该折
    逐笔 regime 的众数（仅用于报告展示）。
    """
    sub = _slice_df(df, a, b)
    trades, regs = oep.simulate_trades(
        sub,
        regime,
        params,
        fee=fee,
        entry_ma=entry_ma,
        ma_slope=ma_slope,
        regime_aware=regime_aware,
        chop_params=chop_params,
        regime_provider=regime_provider,
        return_regimes=True,
    )
    perf = _perf(trades)
    trend_trades = [t for t, r in zip(trades, regs, strict=False) if r == regime]
    perf["trend_avg_pnl"] = float(sum(trend_trades) / len(trend_trades)) if trend_trades else 0.0
    perf["trend_n"] = len(trend_trades)
    perf["regime_mode"] = max(set(regs), key=regs.count) if regs else "default"
    return perf


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _load_params(args) -> Dict[str, Any]:
    if args.params:
        return json.loads(args.params)
    if args.params_json:
        data = json.loads(Path(args.params_json).read_text(encoding="utf-8"))
        return data.get("best_params", data)
    return oep.sample_params(args.regime, args.seed, 0)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="13 域离场门禁回测（walk-forward vs OCO）")
    ap.add_argument("--symbol", required=True, help="交易对，如 BTC")
    ap.add_argument("--regime", default="trend", choices=["trend", "chop", "default"])
    ap.add_argument("--params-json", default="", help="Task 8 结果 JSON（取其 best_params）")
    ap.add_argument("--params", default="", help="直接指定参数 JSON 字符串")
    ap.add_argument("--seed", type=int, default=42, help="无参数时的采样种子")
    ap.add_argument("--folds", type=int, default=4, help="walk-forward 折数（默认 4）")
    ap.add_argument("--fee", type=float, default=0.001)
    ap.add_argument("--max-dd", type=float, default=0.35, help="最大回撤阈值")
    ap.add_argument("--oco-sl", type=float, default=0.015, help="OCO 止损比例")
    ap.add_argument("--oco-tp", type=float, default=0.03, help="OCO 止盈比例")
    ap.add_argument(
        "--entry-ma", type=int, default=50, help="入场趋势过滤均线周期（0=不过滤，默认 50）"
    )
    ap.add_argument("--ma-slope", type=int, default=5, help="均线上行确认回看（默认 5）")
    ap.add_argument(
        "--chop-params-json", default="", help="chop regime 参数 JSON（缺省按 chop 空间采样）"
    )
    ap.add_argument(
        "--no-regime-aware",
        action="store_true",
        help="关闭逐折 regime 感知（所有折都用 trend 参数，旧口径）",
    )
    ap.add_argument("--timeframe", default="1H")
    ap.add_argument("--out", default="", help="报告输出路径（默认 artifacts/exit_gate）")
    args = ap.parse_args(argv)

    params = _load_params(args)
    chop_params = None
    if args.chop_params_json:
        chop_params = (
            json.loads(Path(args.chop_params_json).read_text(encoding="utf-8")).get(
                "best_params", None
            )
            or None
        )
    try:
        df = oep._default_klines_loader(args.symbol, args.timeframe)
    except Exception as exc:
        print(f"[WARN] 加载 K 线失败: {exc}", file=sys.stderr)
        df = None

    report = run_gate(
        args.symbol,
        args.regime,
        df,
        params,
        folds=args.folds,
        fee=args.fee,
        max_dd=args.max_dd,
        oco_sl=args.oco_sl,
        oco_tp=args.oco_tp,
        entry_ma=args.entry_ma,
        ma_slope=args.ma_slope,
        regime_aware=not args.no_regime_aware,
        chop_params=chop_params,
    )
    out = (
        Path(args.out) if args.out else (_ARTIFACTS_DIR / f"{args.symbol}_{args.regime}_gate.json")
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out)

    d13, oco, gate = report["domain13"], report["oco"], report["gate"]
    print(
        f"[{'PASS' if report['pass'] else 'FAIL'}] {args.symbol}/{args.regime} "
        f"13域 avg={d13['avg_pnl']:.4%} dd={d13['worst_dd']:.2%} n={d13['n_trades']} | "
        f"OCO avg={oco['avg_pnl']:.4%} | stability={gate['fold_stability_score']}/5 → {out}"
    )
    if report.get("error"):
        print(f"[ERROR] {report['error']}", file=sys.stderr)
        return 1
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
