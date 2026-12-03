"""C6 halving_cos 组合层 overlay 回测（不碰模型，仅对基线逐 step 收益/仓位做调制）。

背景：C6 的 halving_cos（减半周期余弦）统计上有效（h5/h20 对前向收益 IC 经 FDR 显著），
但在模型级注入/微调都破坏 Sharpe。本脚本改为**组合层 overlay**：取生产模型在同一批
OOS origins 上的基线逐 step（信号, 收益），再用 cos 调制仓位，量化相对基线的
ΔSharpe / ΔMDD / Δ换手。

复用 `oos_router_ab` 的 `_prepare_context` / `_configure_routing` / `_set_forecast_seed`
/ `_arm_metrics`（指标口径与 A/B 评测台完全一致），仅补一个"返回逐 step 记录"的采集循环。

用法：
  PYTHONPATH=".:.." python3 -m dreambuddy_evolution.scripts.overlay_backtest_c6 \
      --max-origins 60 --horizon 20 --step 12 --n-paths 200

调制（两大类）：
  1) 仓位缩放：pos' = pos * clip(1 + w*cos, 0, 1.5)，w ∈ {0.1,0.2,0.3}
  2) 过滤门  ：cos < τ 时清仓（pos'=0）或降仓（pos'=0.5·pos），τ ∈ {-0.5,0,0.5}

口径：baseline 与 overlay 仅差 cos 调制；MAE 不受影响（信号方向未变时）。
方向说明由数据给出：报告 cos 与实现收益/基线策略收益在 cos 正负区间的差异。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

# 与 oos_router_ab 保持同一 P0 因子绑定口径
os.environ.setdefault("EVO_FACTOR_REBIND_P0", "1")

_DOMAIN = Path(__file__).resolve().parents[2]
_REPO = _DOMAIN.parent
for _p in (str(_REPO), str(_DOMAIN)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dreambuddy_evolution.core.cycle_price_features import halving_phase  # noqa: E402
from dreambuddy_evolution.scripts.oos_router_ab import (  # noqa: E402
    DEFAULT_CKPT,
    _align_factor_dim,
    _arm_metrics,
    _configure_routing,
    _prepare_context,
    _set_forecast_seed,
)
from dreambuddy_evolution.scripts.replay_shadow_backtest import (  # noqa: E402
    SEQ_LEN,
    _build_timestamps,
)


def _collect_records(ckpt: str, routing: str, ctx: dict, args) -> list[dict]:
    """镜像 `_eval_arm` 的前向循环，但返回逐 origin 记录（mae/signal/ret）以便 overlay。

    指标口径完全复用 `_arm_metrics`；本函数只负责产出 records。
    """
    from dreambuddy_evolution.core.btc_regime_detector import BTCRegimeDetector
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        normalize_cross_attention_factors,
    )
    from dreambuddy_evolution.core.neural_sde_model import NeuralSDEModel

    model = NeuralSDEModel(device="cpu")
    if not model.load(ckpt):
        raise RuntimeError(f"ckpt 加载失败: {ckpt}")
    model._activated = True
    factor_dim = int(getattr(model, "exogenous_factor_dim", 0))
    factors = _align_factor_dim(ctx["factors_raw"], factor_dim)
    factors = normalize_cross_attention_factors(factors, fit_rows=ctx.get("fit_rows"))
    if getattr(model, "drift_net", None) is not None:
        _configure_routing(model, routing)

    closes = ctx["closes"]
    regimes = ctx["regimes"]
    horizon = ctx["horizon"]
    use_transition = bool(getattr(model, "use_transition", False))
    detector = BTCRegimeDetector() if use_transition else None

    records: list[dict] = []
    for ts in ctx["origins"]:
        history = closes[ts - SEQ_LEN + 1 : ts + 1]
        cur_regime = int(regimes[ts])
        transition = None
        if use_transition and detector is not None:
            q_prefix = detector.estimate_transition_matrix(regimes[: ts + 1])
            transition = q_prefix[cur_regime]
        try:
            _set_forecast_seed(int(getattr(args, "seed", 20261203)), ts)
            paths = model.forecast(
                history,
                horizon,
                int(args.n_paths),
                regime=cur_regime,
                transition=transition,
                exogenous_factors=factors[ts],
            )
        except Exception as e:  # noqa: BLE001
            print(f"[overlay] forecast fail @{ts}: {e}")
            continue
        if paths is None:
            continue
        actual = closes[ts + 1 : ts + 1 + horizon]
        if len(actual) != horizon or getattr(paths, "shape", (0, 0))[1] < horizon + 1:
            continue
        pred = np.mean(paths[:, 1:], axis=0)
        mae = float(np.mean(np.abs(pred - actual)))
        signal = 1.0 if pred[-1] > closes[ts] else -1.0
        ret = signal * (float(actual[-1]) / float(closes[ts]) - 1.0)
        records.append({"origin": ts, "mae": mae, "signal": signal, "ret": ret})
    return records


def _cos_at_origins(ctx: dict) -> np.ndarray:
    """减半周期余弦在 origin 时点的值（PIT：只用 origin 及之前时间，周相为确定性）。"""
    timestamps = _build_timestamps(ctx["n"])
    cos_all = halving_phase(timestamps)["cos"]
    return np.asarray([float(cos_all[ts]) for ts in ctx["origins"]], dtype=np.float64)


def _realized_return(rec: dict) -> float:
    """从 ret = signal * realized 反解 realized（signal ∈ {±1}）。"""
    return float(rec["ret"]) / float(rec["signal"])


def _apply_scalar(records: list[dict], factors: list[float]) -> list[dict]:
    """按每个 origin 的仓位乘子 f 缩放：pos'=signal*f，ret'=realized*pos'。"""
    out: list[dict] = []
    for rec, f in zip(records, factors, strict=True):
        realized = _realized_return(rec)
        pos = float(rec["signal"]) * float(f)
        out.append({**rec, "signal": pos, "ret": pos * realized})
    return out


def _scale_factors(cos_at: np.ndarray, w: float) -> list[float]:
    return [float(min(max(1.0 + w * c, 0.0), 1.5)) for c in cos_at]


def _gate_factors(cos_at: np.ndarray, tau: float, keep: float) -> list[float]:
    return [float(keep if c < tau else 1.0) for c in cos_at]


def _pick(metrics: dict) -> dict:
    return {
        "sharpe": metrics.get("sharpe_per_step"),
        "mdd": metrics.get("max_drawdown"),
        "turnover": metrics.get("turnover"),
        "cum_return": metrics.get("cum_return"),
        "hit_rate": metrics.get("hit_rate"),
        "mae_mean": metrics.get("mae_mean"),
    }


def _direction_stats(records: list[dict], cos_at: np.ndarray) -> dict:
    """数据方向：cos 与实现收益/基线策略收益的关系，解释 cos<0 是否更该持有。"""
    realized = np.asarray([_realized_return(r) for r in records], dtype=np.float64)
    strat = np.asarray([r["ret"] for r in records], dtype=np.float64)
    low = cos_at < 0.0
    base = {"n": int(cos_at.size), "n_low": int(low.sum()), "n_high": int((~low).sum())}
    base["realized_mean_low_cos"] = round(float(realized[low].mean()), 8) if low.any() else None
    base["realized_mean_high_cos"] = (
        round(float(realized[~low].mean()), 8) if (~low).any() else None
    )
    base["strat_mean_low_cos"] = round(float(strat[low].mean()), 8) if low.any() else None
    base["strat_mean_high_cos"] = round(float(strat[~low].mean()), 8) if (~low).any() else None
    # Pearson 相关（cos vs 实现收益 / 策略收益）
    if cos_at.std() > 1e-12:
        base["corr_cos_realized"] = round(float(np.corrcoef(cos_at, realized)[0, 1]), 6)
        base["corr_cos_strat"] = round(float(np.corrcoef(cos_at, strat)[0, 1]), 6)
    else:
        base["corr_cos_realized"] = None
        base["corr_cos_strat"] = None
    return base


def _fmt_row(name: str, m: dict, base: dict) -> str:
    ds = m["sharpe"] - base["sharpe"]
    dm = (m["mdd"] - base["mdd"]) * 100.0  # 百分点
    dt = m["turnover"] - base["turnover"]
    dc = (m["cum_return"] - base["cum_return"]) * 100.0
    return (
        f"{name:<22} Sharpe={m['sharpe']:>7.4f} (Δ{ds:+.4f})  "
        f"MDD={m['mdd'] * 100:>7.3f}% (Δ{dm:+.3f}pp)  "
        f"Turn={m['turnover']:>7.4f} (Δ{dt:+.4f})  "
        f"Cum={m['cum_return'] * 100:>7.3f}% (Δ{dc:+.3f}pp)"
    )


def run(args) -> dict:
    ctx = _prepare_context(args)
    print(
        f"[overlay] closes={ctx['n']} origins={len(ctx['origins'])} "
        f"H={ctx['horizon']} routing={args.routing} ckpt={args.ckpt}"
    )

    records = _collect_records(args.ckpt, args.routing, ctx, args)
    cos_at = _cos_at_origins(ctx)
    if len(cos_at) != len(records):
        # origins 与成功记录一一对应（失败会被 continue 跳过），按 origin 对齐
        index = {r["origin"]: r for r in records}
        paired = [
            (index[ts], float(c))
            for ts, c in zip(ctx["origins"], cos_at, strict=False)
            if ts in index
        ]
        records = [p[0] for p in paired]
        cos_at = np.asarray([p[1] for p in paired], dtype=np.float64)

    base_metrics = _arm_metrics(records)
    base_pick = _pick(base_metrics)
    print("[overlay] " + _fmt_row("baseline(soft)", base_pick, base_pick))

    schemes: list[tuple[str, list[float]]] = []
    for w in (0.1, 0.2, 0.3):
        schemes.append((f"scale_w{w}", _scale_factors(cos_at, w)))
    for tau in (-0.5, 0.0, 0.5):
        schemes.append((f"gate_flat_tau{tau}", _gate_factors(cos_at, tau, 0.0)))
    for tau in (-0.5, 0.0, 0.5):
        schemes.append((f"gate_halve_tau{tau}", _gate_factors(cos_at, tau, 0.5)))

    results: dict[str, dict] = {}
    table: list[str] = []
    for name, factors in schemes:
        mod_records = _apply_scalar(records, factors)
        metrics = _arm_metrics(mod_records)
        pick = _pick(metrics)
        pick["delta_sharpe"] = round(pick["sharpe"] - base_pick["sharpe"], 6)
        pick["delta_mdd"] = round(pick["mdd"] - base_pick["mdd"], 6)
        pick["delta_turnover"] = round(pick["turnover"] - base_pick["turnover"], 6)
        pick["delta_cum_return"] = round(pick["cum_return"] - base_pick["cum_return"], 6)
        pick["mean_factor"] = round(float(np.mean(factors)), 6)
        pick["n_flat"] = int(sum(1 for f in factors if f == 0.0))
        results[name] = pick
        table.append(_fmt_row(name, pick, base_pick))

    direction = _direction_stats(records, cos_at)

    print("\n=== overlay 结果（相对 baseline）===")
    print(_fmt_row("baseline(soft)", base_pick, base_pick))
    for line in table:
        print(line)

    print("\n=== 方向说明（数据实际）===")
    print(f"n={direction['n']} cos<0:{direction['n_low']} cos>=0:{direction['n_high']}")
    print(
        "realized_mean  low_cos="
        f"{direction['realized_mean_low_cos']}  high_cos={direction['realized_mean_high_cos']}"
    )
    print(
        "strat_mean     low_cos="
        f"{direction['strat_mean_low_cos']}  high_cos={direction['strat_mean_high_cos']}"
    )
    print(
        f"corr(cos,realized)={direction['corr_cos_realized']}  "
        f"corr(cos,strat)={direction['corr_cos_strat']}"
    )
    print(f"cos 取值: min={cos_at.min():.4f} max={cos_at.max():.4f} mean={cos_at.mean():.4f}")

    baseline_ok = abs(base_pick["turnover"] - 0.305085) < 5e-4
    print(
        f"\n[overlay] baseline 复现检查（turnover≈0.305085）: {'OK' if baseline_ok else 'MISMATCH'}"
    )

    report = {
        "baseline": base_pick,
        "baseline_full": base_metrics,
        "baseline_reproduces_reference_turnover": bool(baseline_ok),
        "overlays": results,
        "direction": direction,
        "meta": {
            "ckpt": args.ckpt,
            "routing": args.routing,
            "n_origins": len(records),
            "horizon": ctx["horizon"],
            "step": int(args.step),
            "test_frac": float(args.test_frac),
            "n_paths": int(args.n_paths),
            "seed": int(getattr(args, "seed", 20261203)),
            "cos_source": "dreambuddy_evolution.core.cycle_price_features.halving_phase",
            "note": "baseline 与 overlay 仅差 cos 调制；MAE 不受影响",
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[overlay] report -> {out}")
    return report


def main():
    p = argparse.ArgumentParser(description="C6 halving_cos 组合层 overlay 回测")
    p.add_argument("--ckpt", default=DEFAULT_CKPT, help="生产模型 ckpt（只读，不修改）")
    p.add_argument("--routing", default="soft", help="routing（默认 soft=生产等权）")
    p.add_argument("--step", type=int, default=12)
    p.add_argument("--horizon", type=int, default=20)
    p.add_argument("--n-paths", type=int, default=200)
    p.add_argument("--test-frac", type=float, default=0.3)
    p.add_argument("--max-origins", type=int, default=60)
    p.add_argument("--seed", type=int, default=20261203, help="origin 内共同随机数种子")
    p.add_argument("--gate-candidate", default=None, help="（透传 _prepare_context，默认无）")
    p.add_argument("--out", default="/tmp/overlay_backtest_c6/report.json")
    args = p.parse_args()
    run(args)


if __name__ == "__main__":
    main()
