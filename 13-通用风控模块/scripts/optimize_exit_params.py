#!/usr/bin/env python3
"""13 域离场参数优化管线（按 regime，SPEC AC-6 / Task 8）
==========================================================

对 trend / chop 两个 regime 分别搜索离场参数，用 13 域 `ExitEngine` 在历史 K 线上
逐 bar 模拟多头持仓（开仓 → 持有到引擎返回 CLOSE 或序列结束），统计每笔净收益，
以 Calmar（总收益 / 最大回撤）为主目标。

设计约束：
  - **只产出建议，不自动上线**：结果 JSON 含 ``applied: false``，绝不 import / 写入
    param_center 生效配置；需影子验证（Task 9）后人工确认再写入。
  - **确定性**：固定 seed 时，第 i 个 trial 的参数由 ``seed×1_000_003 + i`` 派生，
    中断续跑可精确复现未完成的 trial。
  - **checkpoint 增量写盘 + 中断续跑**：每完成一个 trial 立刻原子写 checkpoint；
    重启时按已记录 trial 索引跳过，不丢已完成结果（对齐经验 1512630 长任务纪律）。
  - **fail-open**：无 K 线 / 短序列 / 无交易都不抛错，返回零值或 error 结果。
  - **复用点**：K 线默认 lazy import 11 域
    ``memory_l4.bcrm2.sltp_bayesian_optimizer.load_klines``；测试可注入合成 df。

用法::

    python scripts/optimize_exit_params.py --symbol BTC --regime trend --trials 30
    python scripts/optimize_exit_params.py --symbol BTC --regime trend --detach
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

BASE_DIR = Path(__file__).resolve().parent.parent  # 13-通用风控模块
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from core.context import Direction, ExitAction, PositionState  # noqa: E402
from core.exit_engine import ExitEngine  # noqa: E402
from core.registry import RuleRegistry  # noqa: E402
from rules.exit_rules import register_default_exit_rules  # noqa: E402

_ARTIFACTS_DIR = BASE_DIR / "artifacts" / "exit_optim"

# 回测基线离场配置（与影子 runner 同源；max_hold 放宽到 30 天避免 P0 误判波段仓）
_BASE_EXIT_CONFIG: Dict[str, Any] = {
    "max_loss_stop": {"max_loss_margin_pct": 0.5},
    "max_hold_time": {"max_hold_sec": 30 * 86400},
    "stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.04},
    "take_profit_barrier": {"tp_method": "pct", "take_profit_pct": 0.06, "tp_reduce_frac": 0.5},
    "time_barrier": {"time_barrier_sec": 86400, "time_barrier_min_profit_pct": 0.01},
    "trailing_stop": {"trailing_arm_pct": 0.02, "trailing_pct": 0.025},
}

# 搜索空间：参数名 -> (low, high, kind)。trend 搜 Chandelier，chop 搜百分比跟踪。
_SPACES: Dict[str, Dict[str, tuple]] = {
    "trend": {
        "chandelier_N": (10, 30, "int"),
        "chandelier_k": (1.5, 4.0, "float"),
        "trailing_arm_pct": (0.01, 0.05, "float"),
        # 趋势期放宽硬止损，避免 4% 过早洗出、给 Chandelier 接管空间（2026-12-01 决策 A）
        "stop_loss_pct": (0.04, 0.12, "float"),
    },
    "chop": {
        "trailing_pct": (0.01, 0.03, "float"),
        "trailing_arm_pct": (0.01, 0.04, "float"),
    },
}


# ---------------------------------------------------------------------------
# 搜索空间与采样
# ---------------------------------------------------------------------------
def search_space_for_regime(regime: Optional[str]) -> Dict[str, tuple]:
    """返回某 regime 的搜索空间（深拷贝，调用方可安全修改）。

    未知 / default regime 回退到 chop 空间（震荡口径更保守）。
    """
    return copy.deepcopy(_SPACES.get(regime or "", _SPACES["chop"]))


def sample_params(regime: Optional[str], seed: int, trial_index: int) -> Dict[str, float]:
    """按 regime 搜索空间采样第 ``trial_index`` 个候选参数（固定 seed 确定性可复现）。"""
    space = search_space_for_regime(regime)
    rng = random.Random(int(seed) * 1_000_003 + int(trial_index))
    out: Dict[str, float] = {}
    for name, (lo, hi, kind) in space.items():
        if kind == "int":
            out[name] = rng.randint(int(lo), int(hi))
        else:
            out[name] = round(rng.uniform(float(lo), float(hi)), 6)
    return out


# ---------------------------------------------------------------------------
# 配置构造与评估
# ---------------------------------------------------------------------------
def build_exit_config(regime: Optional[str], params: Dict[str, Any]) -> Dict[str, Any]:
    """把候选参数落到 13 域离场配置（trend 用 Chandelier，chop/default 用百分比跟踪）。"""
    cfg = copy.deepcopy(_BASE_EXIT_CONFIG)
    trailing = dict(cfg["trailing_stop"])
    if regime == "trend":
        trailing.update(
            {
                "trailing_method": "chandelier",
                "chandelier_N": int(params["chandelier_N"]),
                "chandelier_k": float(params["chandelier_k"]),
                "trailing_arm_pct": float(params["trailing_arm_pct"]),
            }
        )
        # 趋势期硬止损随搜索放宽（仅当候选参数提供时覆盖，兼容旧调用）
        if "stop_loss_pct" in params:
            cfg["stop_loss_barrier"] = {
                "stop_method": "pct",
                "stop_loss_pct": float(params["stop_loss_pct"]),
            }
    else:
        trailing.update(
            {
                "trailing_method": "pct",
                "trailing_pct": float(params["trailing_pct"]),
                "trailing_arm_pct": float(params["trailing_arm_pct"]),
            }
        )
    cfg["trailing_stop"] = trailing
    return cfg


def _column(df: Optional[Any], name: str) -> Optional[List[float]]:
    """从 DataFrame / dict 取列并转 float 列表；缺失或不可转 → None。"""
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


def _atr_pct(
    closes: Sequence[float],
    highs: Optional[Sequence[float]],
    lows: Optional[Sequence[float]],
    period: int = 14,
) -> List[float]:
    """ATR% 序列（True Range 滚动均值 / 收盘价），口径对齐 11 域 compute_atr。

    数据不足时逐点回退 0.02（2%），保证下游止损/跟踪距离为正。
    """
    n = len(closes)
    out = [0.02] * n
    if n < period + 1:
        return out
    h = list(highs) if highs else list(closes)
    lo = list(lows) if lows else list(closes)
    trs = [0.0] * n
    for i in range(1, n):
        trs[i] = max(
            h[i] - lo[i],
            abs(h[i] - closes[i - 1]),
            abs(lo[i] - closes[i - 1]),
        )
    for i in range(period, n):
        avg = sum(trs[i - period + 1 : i + 1]) / period
        if closes[i] > 0:
            v = avg / closes[i]
            if v > 0 and math.isfinite(v):
                out[i] = v
    return out


def _metrics(trades: Sequence[float], *, compounding: bool = False) -> Dict[str, float]:
    """由每笔净收益序列计算指标。

    ``compounding=False``（默认，Task 9 口径 B）：**不跨笔复利**，等价权益按
    ``1 + 累加收益`` 演进，回撤按累加权益峰值计算——避免「每 bar 开仓 + 复利」
    把小额亏损放大成失真回撤。``compounding=True`` 保留旧复利口径。
    """
    n = len(trades)
    if n == 0:
        return {"calmar": 0.0, "trend_pnl": 0.0, "n_trades": 0, "max_dd": 0.0}
    equity, peak, max_dd = 1.0, 1.0, 0.0
    for r in trades:
        equity = equity * (1.0 + r) if compounding else equity + r
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak)
    total = equity - 1.0
    calmar = total / max_dd if max_dd > 1e-9 else (total if total > 0 else 0.0)
    return {
        "calmar": float(calmar),
        "trend_pnl": float(sum(trades) / n),
        "n_trades": n,
        "max_dd": float(max_dd),
    }


def _moving_average(values: Sequence[float], window: int) -> List[Optional[float]]:
    """简单移动平均；前 window-1 个为 None。"""
    n = len(values)
    out: List[Optional[float]] = [None] * n
    if window <= 0:
        return out
    s = 0.0
    for i in range(n):
        s += values[i]
        if i >= window:
            s -= values[i - window]
        if i >= window - 1:
            out[i] = s / window
    return out


def _entry_ok(
    closes: Sequence[float],
    ma: Sequence[Optional[float]],
    i: int,
    entry_ma: int,
    ma_slope: int,
) -> bool:
    """入场信号过滤：价格在 N 期均线上方，且均线在 ma_slope 期内上行。"""
    if entry_ma <= 0:
        return True
    cur = ma[i] if i < len(ma) else None
    if cur is None or closes[i] <= cur:
        return False
    if ma_slope > 0:
        j = i - ma_slope
        if j < 0 or ma[j] is None or cur <= ma[j]:
            return False
    return True


def _window_regime(closes_window: Sequence[float]) -> str:
    """入场时按尾窗判定 regime（因果、无未来函数）。

    尾窗内收盘在 MA50 上方占比 ≥50% 且 MA50 近 10 期上行 → ``trend``，否则 ``chop``；
    数据不足 → ``default``。生产可注入 54 域 L1 provider 覆盖。
    """
    w = [float(x) for x in closes_window]
    n = len(w)
    if n < 61:
        return "default"
    ma = _moving_average(w, 50)
    if ma[-1] is None or ma[-11] is None or ma[-11] <= 0:
        return "default"
    valid = [m for m in ma if m is not None]
    above = sum(1 for i in range(n) if ma[i] is not None and w[i] > ma[i])
    ratio = above / len(valid) if valid else 0.0
    slope = (ma[-1] - ma[-11]) / ma[-11]
    return "trend" if (slope > 0 and ratio >= 0.5) else "chop"


def simulate_trades(
    df: Optional[Any],
    regime: Optional[str],
    params: Dict[str, Any],
    *,
    fee: float = 0.001,
    bar_sec: float = 3600.0,
    max_bars: Optional[int] = None,
    entry_ma: int = 0,
    ma_slope: int = 0,
    regime_aware: bool = False,
    chop_params: Optional[Dict[str, Any]] = None,
    regime_window: int = 200,
    regime_provider: Optional[Callable[[Sequence[float]], str]] = None,
    return_regimes: bool = False,
) -> Any:
    """用 13 域 ExitEngine 逐 bar 模拟多头持仓，返回每笔净收益序列。

    ``regime_aware=True`` 时**逐笔开仓前**用尾窗（``regime_window`` 根）判定 regime：
    命中 ``regime`` 用 ``params``，否则用 ``chop_params``（缺省按 chop 空间采样）。
    ``return_regimes=True`` 时返回 ``(trades, per_trade_regimes)``。
    """
    closes = _column(df, "close")
    if not closes or len(closes) < 2:
        return ([], []) if return_regimes else []
    highs = _column(df, "high")
    lows = _column(df, "low")
    atr = _atr_pct(closes, highs, lows)
    ma = _moving_average(closes, entry_ma) if entry_ma > 0 else None

    def _mk(reg: str, p: Dict[str, Any]) -> "ExitEngine":
        reg_obj = RuleRegistry()
        register_default_exit_rules(reg_obj, {})
        return ExitEngine(registry=reg_obj, config=build_exit_config(reg, p))

    base_key = regime or "default"
    engines: Dict[str, Any] = {base_key: _mk(base_key, params)}
    prov = regime_provider or _window_regime
    if regime_aware:
        cp = chop_params if chop_params is not None else sample_params("chop", 42, 0)
        engines["chop"] = _mk("chop", cp)
        engines["default"] = _mk("default", cp)

    n = len(closes)
    trades: List[float] = []
    trade_regimes: List[str] = []
    i = 0
    while i < n - 1:
        if ma is not None and not _entry_ok(closes, ma, i, entry_ma, ma_slope):
            i += 1
            continue
        entry = closes[i]
        if not math.isfinite(entry) or entry <= 0:
            i += 1
            continue
        if regime_aware:
            reg = prov(closes[max(0, i - regime_window + 1) : i + 1])
            eng = engines.get(reg, engines["chop"])
        else:
            reg = base_key
            eng = engines[base_key]
        atr_i = atr[i] if math.isfinite(atr[i]) and atr[i] > 0 else 0.02
        pos = PositionState(
            coin="SIM",
            side=Direction.LONG,
            entry_price=entry,
            current_price=entry,
            atr_pct=atr_i,
            leverage=1.0,
            metadata={},
        )
        end = n - 1 if max_bars is None else min(n - 1, i + int(max_bars))
        exit_i = None
        exit_px = closes[end]
        for j in range(i, end + 1):
            px = closes[j]
            if not math.isfinite(px) or px <= 0:
                continue
            pos.current_price = px
            pos.unrealized_pnl_pct = (px - entry) / entry
            pos.position_age_sec = (j - i) * bar_sec
            try:
                res = eng.check(pos, exit_regime=None)
            except Exception:
                res = None
            if res is not None and res.action == ExitAction.CLOSE:
                exit_i = j
                exit_px = px
                break
        if exit_i is None:
            exit_i = end
            exit_px = closes[end]
        trades.append(exit_px / entry - 1.0 - 2.0 * fee)
        trade_regimes.append(reg)
        i = exit_i + 1

    return (trades, trade_regimes) if return_regimes else trades


def evaluate_exit_params(
    df: Optional[Any],
    regime: Optional[str],
    params: Dict[str, Any],
    *,
    fee: float = 0.001,
    bar_sec: float = 3600.0,
    max_bars: Optional[int] = None,
    entry_ma: int = 0,
    ma_slope: int = 0,
    compounding: bool = False,
) -> Dict[str, float]:
    """评估候选参数，返回 {calmar, trend_pnl, n_trades, max_dd}。

    默认口径（Task 9 B）：不跨笔复利（``compounding=False``）。短序列/无数据不崩。
    """
    trades = simulate_trades(
        df,
        regime,
        params,
        fee=fee,
        bar_sec=bar_sec,
        max_bars=max_bars,
        entry_ma=entry_ma,
        ma_slope=ma_slope,
    )
    return _metrics(trades, compounding=compounding)


# ---------------------------------------------------------------------------
# 持久化
# ---------------------------------------------------------------------------
def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _load_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        path = Path(path)
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return None


def _write_checkpoint(
    path: Path,
    symbol: str,
    regime: str,
    seed: int,
    fee: float,
    trials: Dict[int, Dict[str, Any]],
    *,
    entry_ma: int = 0,
    ma_slope: int = 0,
    compounding: bool = False,
) -> None:
    ordered = [trials[i] for i in sorted(trials)]
    best = max(ordered, key=lambda t: (t["calmar"], t["trend_pnl"])) if ordered else None
    _atomic_write_json(
        path,
        {
            "symbol": symbol,
            "regime": regime,
            "seed": seed,
            "fee": fee,
            "entry_ma": entry_ma,
            "ma_slope": ma_slope,
            "compounding": compounding,
            "updated": _now_iso(),
            "trials": ordered,
            "best": best,
        },
    )


def _default_checkpoint_path(symbol: str, regime: str) -> Path:
    return _ARTIFACTS_DIR / f"{symbol}_{regime}_checkpoint.json"


def _default_result_path(symbol: str, regime: str) -> Path:
    return _ARTIFACTS_DIR / f"{symbol}_{regime}_result.json"


def _default_klines_loader(symbol: str, timeframe: str = "1H"):
    """默认 K 线加载器：lazy import 11 域（复用单一数据源，不在 13 域重建）。"""
    scripts = BASE_DIR.parent / "11-易经推理系统" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from memory_l4.bcrm2.sltp_bayesian_optimizer import load_klines

    return load_klines(symbol, timeframe)


# ---------------------------------------------------------------------------
# 优化主流程
# ---------------------------------------------------------------------------
def _gr_f6_verdict(
    result: Dict[str, Any],
    symbol: str,
    regime: str,
    seed: int,
    eval_root: Optional[str],
) -> Dict[str, Any]:
    """把优化结果送 45 GR-F6 门禁裁决（fail-closed；异常即 allowed=False）。"""
    try:
        from core.gr_f6_adapter import evaluate_gr_f6, journal_from_optimization

        journal = journal_from_optimization(
            result,
            strategy_id=f"13-exit-{symbol}-{regime}",
            run_id=f"EXITOPT-{symbol}-{regime}-{seed}",
        )
        return evaluate_gr_f6(journal, eval_root=eval_root)
    except Exception as exc:  # noqa: BLE001 - 门禁不可用必须 fail-closed
        return {
            "allowed": False,
            "verdict": "error",
            "reason": "gr_f6_error",
            "detail": str(exc)[:500],
        }


def run_optimization(
    symbol: str,
    regime: str,
    n_trials: int = 30,
    seed: int = 42,
    *,
    checkpoint_path: Optional[Path] = None,
    out_path: Optional[Path] = None,
    klines_loader: Optional[Callable[..., Any]] = None,
    df: Optional[Any] = None,
    timeframe: str = "1H",
    fee: float = 0.001,
    entry_ma: int = 50,
    ma_slope: int = 5,
    compounding: bool = False,
    gr_f6: bool = False,
    eval_root: Optional[str] = None,
) -> Dict[str, Any]:
    """按 regime 跑参数搜索，增量写 checkpoint，产出结果 JSON（不自动应用）。

    中断后用相同 symbol/regime/seed 重启即可续跑（跳过已完成 trial）；
    symbol/regime/seed 任一变化视为新一轮，忽略旧 checkpoint。
    """
    checkpoint_path = Path(checkpoint_path or _default_checkpoint_path(symbol, regime))
    out_path = Path(out_path or _default_result_path(symbol, regime))
    started_at = _now_iso()

    if df is None:
        loader = klines_loader or _default_klines_loader
        try:
            try:
                df = loader(symbol, timeframe)
            except TypeError:
                df = loader(symbol)  # 兼容单参 loader
        except Exception:
            df = None

    closes = _column(df, "close")
    if not closes or len(closes) < 2:
        result = {
            "symbol": symbol,
            "regime": regime,
            "n_trials": 0,
            "seed": seed,
            "fee": fee,
            "timeframe": timeframe,
            "entry_ma": entry_ma,
            "ma_slope": ma_slope,
            "compounding": compounding,
            "started_at": started_at,
            "finished_at": _now_iso(),
            "applied": False,
            "error": "no_data",
            "history": [],
        }
        _atomic_write_json(out_path, result)
        return result

    # 续跑：仅当 symbol/regime/seed 一致才复用旧 checkpoint
    done: Dict[int, Dict[str, Any]] = {}
    ck = _load_json(checkpoint_path)
    if (
        ck
        and ck.get("symbol") == symbol
        and ck.get("regime") == regime
        and int(ck.get("seed", -1)) == int(seed)
        and int(ck.get("entry_ma", -1)) == int(entry_ma)
        and int(ck.get("ma_slope", -1)) == int(ma_slope)
        and bool(ck.get("compounding", False)) == bool(compounding)
    ):
        for t in ck.get("trials", []):
            if "i" in t and "params" in t:
                done[int(t["i"])] = t

    for i in range(int(n_trials)):
        if i in done:
            continue
        params = sample_params(regime, seed, i)
        ev = evaluate_exit_params(
            df,
            regime,
            params,
            fee=fee,
            entry_ma=entry_ma,
            ma_slope=ma_slope,
            compounding=compounding,
        )
        done[i] = {
            "i": i,
            "params": params,
            "calmar": ev["calmar"],
            "trend_pnl": ev["trend_pnl"],
            "n_trades": ev["n_trades"],
        }
        _write_checkpoint(
            checkpoint_path,
            symbol,
            regime,
            seed,
            fee,
            done,
            entry_ma=entry_ma,
            ma_slope=ma_slope,
            compounding=compounding,
        )

    trials = [done[i] for i in sorted(done)]
    best = max(trials, key=lambda t: (t["calmar"], t["trend_pnl"])) if trials else None

    result = {
        "symbol": symbol,
        "regime": regime,
        "n_trials": len(trials),
        "seed": seed,
        "fee": fee,
        "timeframe": timeframe,
        "entry_ma": entry_ma,
        "ma_slope": ma_slope,
        "compounding": compounding,
        "started_at": started_at,
        "finished_at": _now_iso(),
        "best_params": best["params"] if best else {},
        "best_calmar": best["calmar"] if best else 0.0,
        "best_trend_pnl": best["trend_pnl"] if best else 0.0,
        "best_n_trades": best["n_trades"] if best else 0,
        "best_trial_index": best["i"] if best else -1,
        "applied": False,  # 绝不自动上线：需 Task 9 影子验证 + 人工确认写入 param_center
        "checkpoint": str(checkpoint_path),
        "history": trials,
    }
    if gr_f6:
        result["gr_f6"] = _gr_f6_verdict(result, symbol, regime, seed, eval_root)
    _atomic_write_json(out_path, result)
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _spawn_detached(
    symbol: str,
    regime: str,
    trials: int,
    seed: int,
    fee: float,
    timeframe: str,
    entry_ma: int,
    ma_slope: int,
    compounding: bool,
    gr_f6: bool,
    eval_root: str,
    checkpoint: Path,
    out: Path,
    log: Path,
) -> int:
    """脱离当前会话后台运行（长任务，经验 1512630）。"""
    log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--symbol",
        symbol,
        "--regime",
        regime,
        "--trials",
        str(trials),
        "--seed",
        str(seed),
        "--fee",
        str(fee),
        "--timeframe",
        timeframe,
        "--entry-ma",
        str(entry_ma),
        "--ma-slope",
        str(ma_slope),
        "--checkpoint",
        str(checkpoint),
        "--out",
        str(out),
    ]
    if compounding:
        cmd.append("--compounding")
    if gr_f6:
        cmd.append("--gr-f6")
    if eval_root:
        cmd.extend(["--eval-root", eval_root])
    with log.open("ab") as fh:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=fh,
            start_new_session=True,
            close_fds=True,
        )
    print(f"[detach] pid={proc.pid} log={log}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="13 域离场参数优化（按 regime）")
    ap.add_argument("--symbol", required=True, help="交易对，如 BTC")
    ap.add_argument("--regime", default="trend", choices=["trend", "chop", "default"])
    ap.add_argument("--trials", type=int, default=30, help="试验次数（默认 30）")
    ap.add_argument("--seed", type=int, default=42, help="随机种子（续跑需一致）")
    ap.add_argument("--fee", type=float, default=0.001, help="单边手续费率（默认 0.001）")
    ap.add_argument("--timeframe", default="1H", help="K 线周期（默认 1H）")
    ap.add_argument(
        "--entry-ma", type=int, default=50, help="入场趋势过滤均线周期（0=不过滤，默认 50）"
    )
    ap.add_argument("--ma-slope", type=int, default=5, help="均线上行确认回看（默认 5）")
    ap.add_argument(
        "--compounding", action="store_true", help="回撤按跨笔复利计算（默认不跨笔复利）"
    )
    ap.add_argument(
        "--gr-f6",
        action="store_true",
        help="产出后送 45 GR-F6 优化防过拟合门禁裁决（默认关，仅记录不阻断）",
    )
    ap.add_argument("--eval-root", default="", help="45 评测系统目录（GR-F6 用，默认自动定位）")
    ap.add_argument("--checkpoint", default="", help="checkpoint 路径（默认 artifacts）")
    ap.add_argument("--out", default="", help="结果 JSON 路径（默认 artifacts）")
    ap.add_argument("--log", default="", help="--detach 时的日志路径")
    ap.add_argument("--detach", action="store_true", help="脱离会话后台运行")
    args = ap.parse_args(argv)

    checkpoint = (
        Path(args.checkpoint)
        if args.checkpoint
        else _default_checkpoint_path(args.symbol, args.regime)
    )
    out = Path(args.out) if args.out else _default_result_path(args.symbol, args.regime)
    log = Path(args.log) if args.log else (_ARTIFACTS_DIR / f"{args.symbol}_{args.regime}.log")

    if args.detach:
        return _spawn_detached(
            args.symbol,
            args.regime,
            args.trials,
            args.seed,
            args.fee,
            args.timeframe,
            args.entry_ma,
            args.ma_slope,
            args.compounding,
            args.gr_f6,
            args.eval_root,
            checkpoint,
            out,
            log,
        )

    t0 = time.time()
    res = run_optimization(
        args.symbol,
        args.regime,
        n_trials=args.trials,
        seed=args.seed,
        checkpoint_path=checkpoint,
        out_path=out,
        timeframe=args.timeframe,
        fee=args.fee,
        entry_ma=args.entry_ma,
        ma_slope=args.ma_slope,
        compounding=args.compounding,
        gr_f6=args.gr_f6,
        eval_root=(args.eval_root or None),
    )
    if res.get("error"):
        print(f"[ERROR] {args.symbol}/{args.regime}: {res['error']} → {out}")
        return 1
    print(
        f"[OK] {args.symbol}/{args.regime} trials={res['n_trials']} "
        f"best_calmar={res['best_calmar']:.4f} best_trend_pnl={res['best_trend_pnl']:.4%} "
        f"elapsed={time.time() - t0:.1f}s → {out} (applied=false)"
    )
    gr = res.get("gr_f6")
    if gr:
        print(
            f"[GR-F6] verdict={gr.get('verdict')} allowed={gr.get('allowed')} "
            f"reasons={gr.get('reasons') or gr.get('reason')}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
