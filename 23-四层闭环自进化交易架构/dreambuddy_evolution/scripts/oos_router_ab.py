"""OOS walk-forward A/B 评测台：hard / soft等权 /（重训）候选 对赌 + 上线门禁.

目的：用 **夏普 + 最大回撤 + 换手**（而非仅 MAE）判断"学习式 router"是否值得
替代当前 soft（本质是等权 1/N 集成，OOS 很难被打败）。

用法：
  # 简单对比（同一 ckpt，不同 routing）
  python3 -m dreambuddy_evolution.scripts.oos_router_ab --arms hard,soft

  # 上线门禁：候选 ckpt 必须同时优于【基准 soft】与【在线 ckpt】
  python3 -m dreambuddy_evolution.scripts.oos_router_ab \
      --gate-online <online.pt> --gate-candidate <candidate.pt>

  # 月度退化检测：只给在线 ckpt，与基准 soft 对比，退化则提示重训
  python3 -m dreambuddy_evolution.scripts.oos_router_ab --gate-online <online.pt>

口径与严格性：
  - 数据管线与 replay_shadow_backtest 完全一致（同 closes/因子/regime/forecast）。
  - 仅在【测试段】（默认最后 30%）内 walk-forward 取 origin，评估真实未来收益。
  - 因子 z-score 与 HMM regime 参数在全样本估计（与 replay 一致）。arm 间共享同一
    数据与参数，前视对所有 arm 一致，故用于 arm 间相对比较；若需绝对 OOS 业绩，
    应再做滚动重估（后续增强）。
  - 方向策略：signal = sign(pred_end - close_t) ∈ {+1,-1}；ret = signal * 实际区间收益。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

# P0 口径：OOS 对赌必须使用真实 C4/C8 因子绑定（生产默认关闭）
os.environ.setdefault("EVO_FACTOR_REBIND_P0", "1")

_DOMAIN = Path(__file__).resolve().parents[2]
_REPO = _DOMAIN.parent
for _p in (str(_REPO), str(_DOMAIN)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dreambuddy_evolution.scripts.replay_shadow_backtest import (  # noqa: E402
    SEQ_LEN,
    _align_factor_dim,
    _build_timestamps,
    _load_closes,
)

DEFAULT_CKPT = str(_DOMAIN / "dreambuddy_evolution" / "data" / "neural_sde_v1.pt")
# 冻结的独立基准 ckpt（月度退化检测用；不随 promote 变化）
BENCHMARK_CKPT = str(_DOMAIN / "dreambuddy_evolution" / "data" / "neural_sde_v1_benchmark.pt")


def _max_drawdown(equity: np.ndarray) -> float:
    if equity.size == 0:
        return 0.0
    peak = np.maximum.accumulate(equity)
    dd = (equity - peak) / peak
    return float(dd.min())


def _arm_metrics(records: list[dict]) -> dict:
    maes = [r["mae"] for r in records if r["mae"] is not None]
    rets = np.asarray([r["ret"] for r in records], dtype=np.float64)
    signals = np.asarray([r["signal"] for r in records], dtype=np.float64)
    n = len(records)
    if n == 0:
        return {"n": 0}
    mu = float(rets.mean())
    sd = float(rets.std())
    sharpe = (mu / sd * math.sqrt(n)) if sd > 1e-12 else 0.0
    equity = np.cumprod(1.0 + rets)
    turnover = float(np.abs(np.diff(signals)).mean()) if n > 1 else 0.0
    return {
        "n": n,
        "mae_mean": round(float(np.mean(maes)), 4) if maes else None,
        "mae_median": round(float(np.median(maes)), 4) if maes else None,
        "sharpe_per_step": round(sharpe, 4),
        "cum_return": round(float(equity[-1] - 1.0), 6),
        "max_drawdown": round(_max_drawdown(equity), 6),
        "turnover": round(turnover, 6),
        "hit_rate": round(float((rets > 0).mean()), 6),
        "ret_mean": round(mu, 8),
        "ret_std": round(sd, 8),
    }


def _prepare_context(args) -> dict:
    from dreambuddy_evolution.core.btc_regime_detector import BTCRegimeDetector
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        build_exogenous_factors_for_cross_attention,
    )

    closes = _load_closes(_DOMAIN / "data" / "btc_closes_1h.json")
    n = len(closes)
    horizon = int(args.horizon)
    timestamps = _build_timestamps(n)
    factors, _ = build_exogenous_factors_for_cross_attention(
        timestamps=timestamps, factor_names=None
    )
    factors = np.asarray(factors, dtype=np.float64)
    regimes = BTCRegimeDetector().detect(closes)

    test_start = max(SEQ_LEN - 1, int(n * (1.0 - float(args.test_frac))))
    origins = list(range(test_start, n - horizon, int(args.step)))
    if args.max_origins:
        origins = origins[: int(args.max_origins)]
    return {
        "closes": closes,
        "n": n,
        "horizon": horizon,
        "factors_raw": factors,
        "regimes": regimes,
        "origins": origins,
    }


def _eval_arm(ckpt: str, routing: str, ctx: dict, args) -> dict:
    from dreambuddy_evolution.core.btc_regime_detector import BTCRegimeDetector
    from dreambuddy_evolution.core.neural_sde_model import NeuralSDEModel

    model = NeuralSDEModel(device="cpu")
    if not model.load(ckpt):
        raise RuntimeError(f"ckpt 加载失败: {ckpt}")
    model._activated = True
    factor_dim = int(getattr(model, "exogenous_factor_dim", 0))
    factors = _align_factor_dim(ctx["factors_raw"], factor_dim)
    mean = factors.mean(axis=0)
    std = factors.std(axis=0)
    std[std < 1e-8] = 1.0
    factors = (factors - mean) / std

    if routing in ("hard", "soft") and getattr(model, "drift_net", None) is not None:
        model.drift_net.routing = routing
        model.moe_routing = routing

    closes = ctx["closes"]
    regimes = ctx["regimes"]
    horizon = ctx["horizon"]
    # 路线③：use_transition=True 的模型必须传 transition=Q[regime]（prefix 防前视），
    # 否则训练/推理分布不一致会误判候选。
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
            paths = model.forecast(
                history,
                horizon,
                int(args.n_paths),
                regime=cur_regime,
                transition=transition,
                exogenous_factors=factors[ts],
            )
        except Exception as e:  # noqa: BLE001
            print(f"[ab] {routing} forecast fail @{ts}: {e}")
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
        records.append({"mae": mae, "signal": signal, "ret": ret})
    return _arm_metrics(records)


def run(args) -> dict:
    ctx = _prepare_context(args)
    gate_mode = bool(args.gate_online or args.gate_candidate)
    print(f"[ab] closes={ctx['n']} test_origins={len(ctx['origins'])} gate={gate_mode}")

    results: dict[str, dict] = {}
    if gate_mode:
        # 基准 = 冻结基准 ckpt（存在则用之，否则回退生产）soft 等权；online = 在线；candidate = 候选
        bench_ckpt = getattr(args, "gate_benchmark", None) or (
            BENCHMARK_CKPT if Path(BENCHMARK_CKPT).exists() else DEFAULT_CKPT
        )
        jobs = [("benchmark", bench_ckpt, "soft")]
        if args.gate_online:
            jobs.append(("online", args.gate_online, "soft"))
        if args.gate_candidate:
            jobs.append(("candidate", args.gate_candidate, "soft"))
    else:
        jobs = [
            (a.strip(), args.ckpt or DEFAULT_CKPT, a.strip())
            for a in args.arms.split(",")
            if a.strip()
        ]

    for name, ckpt, routing in jobs:
        results[name] = _eval_arm(ckpt, routing, ctx, args)
        print(f"[ab] {name}({routing}): {results[name]}")

    report: dict = {
        "arms": results,
        "meta": {
            "test_frac": float(args.test_frac),
            "step": int(args.step),
            "horizon": ctx["horizon"],
            "n_paths": int(args.n_paths),
            "n_origins": len(ctx["origins"]),
            "note": "arm 间相对比较；因子/regime 参数全样本估计，对各 arm 一致",
        },
    }

    if gate_mode:
        from dreambuddy_evolution.core.promotion_gate import assess_candidate, detect_regression

        benchmark = results.get("benchmark", {})
        online = results.get("online")
        candidate = results.get("candidate")
        if online:
            report["regression"] = detect_regression(online, benchmark)
        if candidate and online:
            report["promotion"] = assess_candidate(candidate, online, benchmark)
        elif candidate:
            # 无在线 ckpt 时退化为只对比基准
            report["promotion"] = assess_candidate(candidate, benchmark, benchmark)
        if "promotion" in report:
            print(
                f"[gate] promote={report['promotion']['promote']} :: {report['promotion']['reasons']}"
            )
        if "regression" in report:
            print(
                f"[gate] regressed={report['regression']['regressed']} :: {report['regression']['reasons']}"
            )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[ab] report -> {out}")
    return report


def main():
    p = argparse.ArgumentParser(description="OOS walk-forward router A/B 评测台 + 上线门禁")
    p.add_argument("--arms", default="hard,soft", help="逗号分隔 arm：hard/soft（可扩展）")
    p.add_argument("--ckpt", default=None, help="模型 ckpt 路径（默认生产 neural_sde_v1.pt）")
    p.add_argument("--gate-online", default=None, help="在线模型 ckpt（门禁/月度对比）")
    p.add_argument("--gate-candidate", default=None, help="候选模型 ckpt（上线门禁）")
    p.add_argument(
        "--gate-benchmark", default=None, help="冻结基准 ckpt（默认 neural_sde_v1_benchmark.pt）"
    )
    p.add_argument("--step", type=int, default=12)
    p.add_argument("--horizon", type=int, default=20)
    p.add_argument("--n-paths", type=int, default=200)
    p.add_argument("--test-frac", type=float, default=0.3)
    p.add_argument("--max-origins", type=int, default=150)
    p.add_argument("--out", default="/tmp/oos_router_ab/report.json")
    args = p.parse_args()
    run(args)


if __name__ == "__main__":
    main()
