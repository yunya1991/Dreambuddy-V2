"""23 域完整 d_star pipeline 只读回放 harness.

口径：
- 真源：`EvolutionPipeline.run_symbol(persist=False)`（与生产同一决策链）
- 价格：历史 1H OHLCV，按 origin 截断，非重叠 H 步
- 只读：persist=False，不写 ShadowRL / Bellman / 市场因子缓存
- 对照：按修复前口径把 deep_reasoning 路径分数置 0，重算 argmax/action，
        量化 HJB 归一化修复对最终决策的影响

用法：
  python3 dreambuddy_evolution/scripts/replay_dstar_pipeline.py \
      --closes "../../11-易经推理系统/scripts/data/klines/BTC_1H.csv" \
      --days 180 --step 20 --horizon 20 --symbol BTC \
      --out /tmp/dstar_replay
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

_REPO = Path(__file__).resolve().parents[3]
_DOMAIN = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_DOMAIN)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

HISTORY = 600
POSITION = {"long": 1.0, "short": -1.0, "light_long": 0.5, "light_short": -0.5, "WAIT": 0.0}


def load_klines(path: Path) -> dict:
    ts, op, hi, lo, cl, vol = [], [], [], [], [], []
    with open(path) as f:
        r = csv.reader(f)
        header = next(r)
        idx = {name: i for i, name in enumerate(header)}
        for row in r:
            ts.append(datetime.fromisoformat(row[idx.get("timestamp", 0)].replace("Z", "+00:00")))
            op.append(float(row[idx.get("open", 1)]))
            hi.append(float(row[idx.get("high", 2)]))
            lo.append(float(row[idx.get("low", 3)]))
            cl.append(float(row[idx.get("close", 4)]))
            vol.append(float(row[idx.get("volume", 5)]))
    return {
        "ts": ts,
        "open": np.asarray(op),
        "high": np.asarray(hi),
        "low": np.asarray(lo),
        "close": np.asarray(cl),
        "volume": np.asarray(vol),
    }


def build_market_data(k: dict, end: int) -> dict:
    sl = slice(max(0, end - HISTORY + 1), end + 1)
    close = k["close"][sl]
    high = k["high"][sl]
    low = k["low"][sl]
    op = k["open"][sl]
    vol = k["volume"][sl]
    n = len(close)
    md = {
        "close": close,
        "closes": close.tolist(),
        "open": op,
        "high": high,
        "low": low,
        "volume": vol,
        "kline_data": {
            "open": op,
            "high": high,
            "low": low,
            "close": close,
            "volume": vol,
        },
        "okx_positions": {"long": 0.5, "short": 0.5},
        "liquidation_buy": np.zeros(n),
        "liquidation_sell": np.zeros(n),
        "bid_ask_spread_bps": 2.0,
        "news_sentiment_score": 0.5,
    }
    if n >= 200:
        md["ma_200"] = float(np.mean(close[-200:]))
    if n >= 50:
        hi = float(np.max(close[-50:]))
        lo = float(np.min(close[-50:]))
        md["fib_retrace_0786"] = hi - 0.786 * (hi - lo)
        md["fib_retrace_0618"] = hi - 0.618 * (hi - lo)
        md["fib_retrace_0500"] = hi - 0.500 * (hi - lo)
    return md


def decide_action(d_star: str, optimal_direction: str | None, low_conviction: bool) -> str:
    """复刻 run_symbol 的 decision 段（用于对照口径重算）."""
    if optimal_direction is None:
        return "WAIT"
    aligned = d_star in ("long", "short") and optimal_direction == d_star
    if aligned:
        action = d_star
    elif d_star in ("long", "short"):
        action = f"light_{d_star}"
    else:
        action = "WAIT"
    if low_conviction and action in ("long", "short"):
        action = f"light_{d_star}"
    return action


def arm_metrics(actions: list[str], actual: np.ndarray, cost_bps: float) -> dict:
    pos = np.asarray([POSITION.get(a, 0.0) for a in actions], dtype=float)
    act = np.asarray(actual, dtype=float)
    cost = cost_bps / 1e4
    rets = pos * act - np.where(pos != 0, cost, 0.0)
    traded = pos != 0
    n = len(rets)
    mu = float(rets.mean()) if n else 0.0
    sd = float(rets.std()) if n else 0.0
    eq = np.cumprod(1.0 + rets)
    peak = np.maximum.accumulate(eq)
    dpos = np.abs(np.diff(pos)) if n > 1 else np.array([0.0])
    return {
        "n": n,
        "trades": int(traded.sum()),
        "neutral_rate": round(float(1.0 - traded.mean()), 4) if n else 0.0,
        "sharpe_per_trade": round(mu / sd * math.sqrt(n), 4) if sd > 1e-12 else 0.0,
        "cum_return": round(float(eq[-1] - 1.0), 6) if n else 0.0,
        "max_drawdown": round(float(((eq - peak) / peak).min()), 6) if n else 0.0,
        "hit_rate": round(float((rets[traded] > 0).mean()), 6) if traded.any() else 0.0,
        "turnover": round(float(dpos.mean()), 6) if n else 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="23 域完整 d_star 只读回放")
    ap.add_argument(
        "--closes", default=str(_REPO / "11-易经推理系统/scripts/data/klines/BTC_1H.csv")
    )
    ap.add_argument("--symbol", default="BTC")
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--step", type=int, default=20)
    ap.add_argument("--horizon", type=int, default=20)
    ap.add_argument("--max-origins", type=int, default=0, help="0=不限")
    ap.add_argument(
        "--wait-mode",
        choices=("legacy", "calibrated", "auto"),
        default=None,
        help="覆盖 EVOLUTION_DSTAR_WAIT_MODE；默认沿用环境变量（未设置则 legacy）",
    )
    ap.add_argument(
        "--wait-margin", type=float, default=None, help="覆盖 EVOLUTION_DSTAR_WAIT_MARGIN"
    )
    ap.add_argument(
        "--smooth-threshold", type=float, default=None, help="覆盖 EVOLUTION_DSTAR_SMOOTH_THRESHOLD"
    )
    ap.add_argument(
        "--refl-norm", choices=("0", "1"), default=None, help="覆盖 EVOLUTION_DSTAR_REFL_NORM"
    )
    ap.add_argument(
        "--wait-scale", type=float, default=None, help="覆盖 EVOLUTION_DSTAR_WAIT_SCALE"
    )
    ap.add_argument(
        "--path-return-mode",
        choices=("legacy", "horizon"),
        default=None,
        help="覆盖 EVOLUTION_PATH_RETURN_MODE（P1-c 路径收益尺度）",
    )
    ap.add_argument("--out", default="/tmp/dstar_replay")
    args = ap.parse_args(argv)

    # d_star 口径必须在实例化 pipeline 前生效（compute_d_star 每次调用读取环境变量）
    if args.wait_mode is not None:
        os.environ["EVOLUTION_DSTAR_WAIT_MODE"] = args.wait_mode
    if args.wait_margin is not None:
        os.environ["EVOLUTION_DSTAR_WAIT_MARGIN"] = str(args.wait_margin)
    if args.smooth_threshold is not None:
        os.environ["EVOLUTION_DSTAR_SMOOTH_THRESHOLD"] = str(args.smooth_threshold)
    if args.refl_norm is not None:
        os.environ["EVOLUTION_DSTAR_REFL_NORM"] = args.refl_norm
    if args.wait_scale is not None:
        os.environ["EVOLUTION_DSTAR_WAIT_SCALE"] = str(args.wait_scale)
    if args.path_return_mode is not None:
        os.environ["EVOLUTION_PATH_RETURN_MODE"] = args.path_return_mode

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    k = load_klines(Path(args.closes))
    n = len(k["close"])
    start = max(HISTORY, n - 1 - int(args.days * 24) - args.horizon)
    origins = list(range(start, n - args.horizon, args.step))
    if args.max_origins > 0:
        origins = origins[-args.max_origins :]

    from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

    pipe = EvolutionPipeline(state_root=out / "state")
    t0 = time.time()
    records = []
    for i, ts in enumerate(origins):
        md = build_market_data(k, ts)
        try:
            res = pipe.run_symbol(args.symbol, md, persist=False)
        except Exception as e:  # noqa: BLE001
            records.append({"ts": k["ts"][ts].isoformat(), "error": f"{type(e).__name__}: {e}"})
            continue

        pd = res.get("path_discovery", {}) or {}
        optimal = pd.get("optimal_path") or {}
        scores = pd.get("path_scores", []) or []
        all_paths = pd.get("all_paths", []) or []
        stat = pd.get("statistical_validation", {}) or {}
        dr = next((p for p in all_paths if p.get("source") == "deep_reasoning"), None)
        dr_score = float(dr.get("score", 0.0)) if dr else None
        l2_neutral = next(
            (
                p
                for p in all_paths
                if p.get("source") == "l2_gene" and p.get("direction") == "neutral"
            ),
            None,
        )

        # 修复前口径：deep_reasoning 路径 score=0
        old_scores = [
            {
                **s,
                "score": 0.0 if s.get("source") == "deep_reasoning" else float(s.get("score", 0.0)),
            }
            for s in scores
        ]
        old_best = max(old_scores, key=lambda x: x["score"]) if old_scores else None
        old_validated = bool(old_best and old_best["score"] > 0.05)
        old_dir = old_best["direction"] if old_validated else None
        old_action = decide_action(
            res.get("level0_d_star", "WAIT"),
            old_dir,
            bool(stat.get("low_conviction", False)),
        )

        rv = res.get("l1_r_vector") or {}
        costs = res.get("level0_costs") or {}
        wait_cost = float(costs["wait"]) if costs.get("wait") is not None else None
        dir_best_cost = (
            min(float(costs.get("long", 1.0)), float(costs.get("short", 1.0))) if costs else None
        )

        cur_close = float(k["close"][ts])
        records.append(
            {
                "ts": k["ts"][ts].isoformat(),
                "close": cur_close,
                "actual_ret": float(k["close"][ts + args.horizon] / cur_close - 1.0),
                "d_star": res.get("level0_d_star"),
                "d_star_confidence": res.get("level0_confidence"),
                "action": res.get("action"),
                "aligned": res.get("aligned"),
                "validated": bool(stat.get("validated", False)),
                "low_conviction": bool(stat.get("low_conviction", False)),
                "optimal_source": optimal.get("source"),
                "optimal_direction": optimal.get("direction"),
                "optimal_score": optimal.get("score"),
                "path_scores": scores,
                "paths_detail": [
                    {
                        "path_id": p.get("path_id"),
                        "source": p.get("source"),
                        "direction": p.get("direction"),
                        "expected_return": p.get("expected_return"),
                        "confidence": p.get("confidence"),
                        "resistance": p.get("resistance"),
                        "score": p.get("score"),
                        "ess": (p.get("metadata") or {}).get("ess"),
                    }
                    for p in all_paths
                ],
                "d_star_costs": res.get("level0_costs"),
                "r_smooth": rv.get("R_smooth"),
                "r_reflexivity": rv.get("R_reflexivity"),
                "wait_cost": wait_cost,
                "dir_best_cost": dir_best_cost,
                "l2_gene_neutral_score": (
                    float(l2_neutral.get("score", 0.0)) if l2_neutral else None
                ),
                "l2_gene_neutral_optimal": optimal.get("source") == "l2_gene"
                and optimal.get("direction") == "neutral",
                "dr_present": dr is not None,
                "dr_is_optimal": optimal.get("source") == "deep_reasoning",
                "dr_score": dr_score,
                "dr_score_old": 0.0 if dr is not None else None,
                "dr_min_resistance": dr.get("resistance") if dr else None,
                "dr_confidence": dr.get("confidence") if dr else None,
                "old_optimal_source": old_best["source"] if old_validated else None,
                "old_action": old_action,
                "action_changed_by_fix": old_action != res.get("action"),
            }
        )
        if (i + 1) % 20 == 0:
            print(f"[replay] {i+1}/{len(origins)} elapsed={time.time()-t0:.1f}s", flush=True)

    ok = [r for r in records if "error" not in r]
    actual = np.asarray([r["actual_ret"] for r in ok], dtype=float)
    new_actions = [r["action"] for r in ok]
    old_actions = [r["old_action"] for r in ok]

    from collections import Counter

    summary = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "repo_head": os.popen(f"git -C {_REPO} rev-parse HEAD").read().strip(),
            "closes": str(args.closes),
            "symbol": args.symbol,
            "origins": len(ok),
            "errors": len(records) - len(ok),
            "first": ok[0]["ts"] if ok else None,
            "last": ok[-1]["ts"] if ok else None,
            "step": args.step,
            "horizon": args.horizon,
            "persist": False,
            "state_root": str(out / "state"),
            "wait_mode": os.getenv("EVOLUTION_DSTAR_WAIT_MODE", "legacy"),
            "wait_margin": os.getenv("EVOLUTION_DSTAR_WAIT_MARGIN"),
            "smooth_threshold": os.getenv("EVOLUTION_DSTAR_SMOOTH_THRESHOLD"),
            "refl_norm": os.getenv("EVOLUTION_DSTAR_REFL_NORM", "0"),
            "wait_scale": os.getenv("EVOLUTION_DSTAR_WAIT_SCALE"),
            "path_return_mode": os.getenv("EVOLUTION_PATH_RETURN_MODE", "legacy"),
            "elapsed_sec": round(time.time() - t0, 1),
        },
        "diagnostics": {
            "action_counts": dict(Counter(new_actions)),
            "old_action_counts": dict(Counter(old_actions)),
            "d_star_counts": dict(Counter(r["d_star"] for r in ok)),
            "optimal_source_counts": dict(Counter(r["optimal_source"] for r in ok)),
            "dr_present_rate": (
                round(float(np.mean([r["dr_present"] for r in ok])), 4) if ok else 0.0
            ),
            "dr_is_optimal_rate": (
                round(float(np.mean([r["dr_is_optimal"] for r in ok])), 4) if ok else 0.0
            ),
            "dr_score_mean": (
                round(float(np.mean([r["dr_score"] or 0.0 for r in ok])), 6) if ok else 0.0
            ),
            "action_changed_by_fix": int(sum(r["action_changed_by_fix"] for r in ok)),
            "neutral_optimal_rate": (
                round(float(np.mean([r["optimal_direction"] == "neutral" for r in ok])), 4)
                if ok
                else 0.0
            ),
            "l2_gene_neutral_optimal_rate": (
                round(float(np.mean([r["l2_gene_neutral_optimal"] for r in ok])), 4) if ok else 0.0
            ),
            "l2_gene_neutral_score_mean": (
                round(float(np.mean([r["l2_gene_neutral_score"] or 0.0 for r in ok])), 6)
                if ok
                else 0.0
            ),
            "dr_expected_return_mean": (
                round(
                    float(
                        np.mean(
                            [
                                next(
                                    (
                                        p["expected_return"]
                                        for p in r["paths_detail"]
                                        if p["source"] == "deep_reasoning"
                                    ),
                                    0.0,
                                )
                                or 0.0
                                for r in ok
                            ]
                        )
                    ),
                    8,
                )
                if ok
                else 0.0
            ),
            "dr_confidence_mean": (
                round(
                    float(
                        np.mean(
                            [
                                next(
                                    (
                                        p["confidence"]
                                        for p in r["paths_detail"]
                                        if p["source"] == "deep_reasoning"
                                    ),
                                    0.0,
                                )
                                or 0.0
                                for r in ok
                            ]
                        )
                    ),
                    6,
                )
                if ok
                else 0.0
            ),
            "dr_resistance_mean": (
                round(
                    float(
                        np.mean(
                            [
                                next(
                                    (
                                        p["resistance"]
                                        for p in r["paths_detail"]
                                        if p["source"] == "deep_reasoning"
                                    ),
                                    1.0,
                                )
                                or 0.0
                                for r in ok
                            ]
                        )
                    ),
                    6,
                )
                if ok
                else 0.0
            ),
            "low_conviction_rate": (
                round(float(np.mean([r["low_conviction"] for r in ok])), 4) if ok else 0.0
            ),
            "validated_rate": round(float(np.mean([r["validated"] for r in ok])), 4) if ok else 0.0,
            "r_smooth_mean": (
                round(float(np.mean([r["r_smooth"] or 0.0 for r in ok])), 4) if ok else 0.0
            ),
            "wait_over_dir_best_mean": (
                round(
                    float(
                        np.mean(
                            [
                                r["wait_cost"] / r["dir_best_cost"]
                                for r in ok
                                if r.get("wait_cost") and r.get("dir_best_cost")
                            ]
                        )
                    ),
                    4,
                )
                if ok
                else 0.0
            ),
        },
        "arms": {
            "new_pipeline": {
                f"cost{c}bp": arm_metrics(new_actions, actual, c) for c in (0, 10, 20, 30)
            },
            "old_dr_zero": {
                f"cost{c}bp": arm_metrics(old_actions, actual, c) for c in (0, 10, 20, 30)
            },
            "buy_hold": {
                f"cost{c}bp": arm_metrics(["long"] * len(ok), actual, c) for c in (0, 10, 20, 30)
            },
        },
    }

    (out / "records.json").write_text(json.dumps(records, ensure_ascii=False, indent=1))
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
