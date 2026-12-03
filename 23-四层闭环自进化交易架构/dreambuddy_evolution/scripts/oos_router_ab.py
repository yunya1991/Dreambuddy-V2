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
    _closes_path,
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


def _candidate_dimensions(path: str) -> dict[str, list[int]] | None:
    """从候选 ckpt 读取维度因子映射（仅读元数据，避免额外模型构造）."""
    try:
        import torch

        ckpt = torch.load(path, map_location="cpu", weights_only=False)
        mapping = ckpt.get("dimension_factor_indices") or None
        return mapping if isinstance(mapping, dict) else None
    except Exception:  # noqa: BLE001 — 非 P1 ckpt 直接跳过
        return None


def _prepare_context(args) -> dict:
    from dreambuddy_evolution.core.btc_regime_detector import BTCRegimeDetector
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        build_exogenous_factors_for_cross_attention,
        cross_attention_dimension_availability,
    )

    closes = _load_closes(_closes_path())
    print(f"[ab] closes_path={_closes_path()}")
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

    ctx = {
        "closes": closes,
        "n": n,
        "horizon": horizon,
        "factors_raw": factors,
        "regimes": regimes,
        "origins": origins,
        "fit_rows": None,
        "dimension_availability": None,
        "coverage": None,
    }
    # P1.1: 候选为维度 MoE 时，只用训练段拟合归一化，并把 OOS 原点限制在
    # 至少一个维度真实有数据的区间，避免"无因子输入"被当成模型失败。
    mapping = _candidate_dimensions(args.gate_candidate) if args.gate_candidate else None
    if mapping:
        fit_rows = np.arange(0, test_start)
        availability = cross_attention_dimension_availability(factors, mapping, fit_rows)
        covered = availability.any(axis=1)
        ctx["fit_rows"] = fit_rows
        ctx["dimension_availability"] = availability
        covered_origins = [o for o in origins if covered[o]]
        ctx["coverage"] = {
            "dimensions": list(mapping),
            "origins_before": len(origins),
            "origins_covered": len(covered_origins),
            "per_dim_rate": {
                dim: round(float(availability[origins, k].mean()), 4)
                for k, dim in enumerate(mapping)
            },
        }
        if getattr(args, "require_coverage", True):
            ctx["origins"] = covered_origins
        print(f"[ab] coverage={ctx['coverage']}")
    return ctx


def _configure_routing(model, routing: str) -> None:
    """配置旧 MoE 或 P1 残差 MoE；P1 shared 对赌基线固定为 soft."""
    drift_net = model.drift_net
    if hasattr(drift_net, "shared_net"):
        drift_net.shared_net.routing = "hard" if routing == "hard" else "soft"
        drift_net.routing = "shared-only" if routing in ("hard", "soft") else routing
    else:
        drift_net.routing = "soft" if routing.startswith("shared") else routing
    model.moe_routing = routing


def _set_forecast_seed(base_seed: int, origin: int) -> None:
    """同一 origin 跨 arm 使用共同随机数，消除 Monte Carlo 噪声造成的假差异."""
    import torch

    seed = (int(base_seed) + int(origin)) % (2**32)
    np.random.seed(seed)
    torch.manual_seed(seed)


def _ablation_improved(
    base_sharpe: float, ablated_sharpe: float, base_mae: float, ablated_mae: float
) -> bool:
    """P1.1: 禁用某维后 Sharpe 下降，或 MAE 变差，均视为该维有贡献."""
    return (base_sharpe > ablated_sharpe) or (ablated_mae - base_mae > 0)


def _specialist_correlations(records: list[dict], dimensions: list[str]) -> dict:
    vectors = [r["specialist_drifts"] for r in records if r.get("specialist_drifts") is not None]
    base = {"dimensions": list(dimensions), "n_samples": len(vectors), "pass": False}
    if len(vectors) < 3:
        return {**base, "available": False, "reason": "insufficient_samples"}
    values = np.asarray(vectors, dtype=np.float64)
    if values.ndim != 2 or values.shape[1] != len(dimensions):
        return {**base, "available": False, "reason": "shape_mismatch"}
    if np.any(values.std(axis=0) < 1e-12):
        return {**base, "available": False, "reason": "constant_expert_output"}
    corr = np.corrcoef(values, rowvar=False)
    offdiag = [
        abs(float(corr[i, j]))
        for i in range(len(dimensions))
        for j in range(i + 1, len(dimensions))
    ]
    max_offdiag = max(offdiag, default=0.0)
    return {
        **base,
        "available": True,
        "matrix": np.round(corr, 6).tolist(),
        "max_abs_offdiag": round(max_offdiag, 6),
        "pass": max_offdiag < 0.9,
    }


def _eval_arm(
    ckpt: str,
    routing: str,
    ctx: dict,
    args,
    disabled_dimension: str | None = None,
) -> dict:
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
        if hasattr(model.drift_net, "disabled_dimensions"):
            model.drift_net.disabled_dimensions = (
                {disabled_dimension} if disabled_dimension else set()
            )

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
            _set_forecast_seed(int(getattr(args, "seed", 20261203)), ts)
            availability = None
            if ctx.get("dimension_availability") is not None:
                availability = ctx["dimension_availability"][ts]
            paths = model.forecast(
                history,
                horizon,
                int(args.n_paths),
                regime=cur_regime,
                transition=transition,
                exogenous_factors=factors[ts],
                dimension_availability=availability,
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
        record = {"mae": mae, "signal": signal, "ret": ret}
        specialist_drifts = getattr(model.drift_net, "_last_specialist_drifts", None)
        if specialist_drifts is not None:
            record["specialist_drifts"] = (
                specialist_drifts.detach().mean(dim=0).cpu().numpy().tolist()
            )
        dimension_weights = getattr(model.drift_net, "_last_dimension_weights", None)
        if dimension_weights is not None:
            record["dimension_weights"] = (
                dimension_weights.detach().mean(dim=0).cpu().numpy().tolist()
            )
        if availability is not None:
            record["dimension_availability"] = np.asarray(availability).ravel().tolist()
        records.append(record)
    metrics = _arm_metrics(records)
    dimensions = list(getattr(model.drift_net, "dimensions", ()))
    if dimensions:
        diagnostics = _specialist_correlations(records, dimensions)
        weights = [r["dimension_weights"] for r in records if r.get("dimension_weights")]
        diagnostics["mean_weights"] = (
            np.asarray(weights, dtype=np.float64).mean(axis=0).round(6).tolist()
            if weights
            else None
        )
        avails = [
            r["dimension_availability"]
            for r in records
            if r.get("dimension_availability") is not None
        ]
        if avails:
            availability_matrix = np.asarray(avails, dtype=np.float64)
            diagnostics["availability_rate"] = np.round(
                availability_matrix.mean(axis=0), 4
            ).tolist()
            diagnostics["covered_origins"] = int((availability_matrix.sum(axis=1) > 0).sum())
        metrics["dimension_diagnostics"] = diagnostics
    return metrics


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
            jobs.extend(
                [
                    ("candidate_shared_only", args.gate_candidate, "shared-only"),
                    ("candidate_shared_equal", args.gate_candidate, "shared+equal"),
                    ("candidate", args.gate_candidate, "shared+learned"),
                ]
            )
    else:
        jobs = [
            (a.strip(), args.ckpt or DEFAULT_CKPT, a.strip())
            for a in args.arms.split(",")
            if a.strip()
        ]

    for name, ckpt, routing in jobs:
        results[name] = _eval_arm(ckpt, routing, ctx, args)
        print(f"[ab] {name}({routing}): {results[name]}")

    ablation: dict[str, dict] = {}
    candidate_metrics = results.get("candidate", {})
    dimensions = candidate_metrics.get("dimension_diagnostics", {}).get("dimensions", [])
    if gate_mode and args.gate_candidate and getattr(args, "ablate", False):
        base_sharpe = float(candidate_metrics.get("sharpe_per_step", 0.0))
        base_mae = float(candidate_metrics.get("mae_mean") or 0.0)
        for dim in dimensions:
            name = f"candidate_without_{dim}"
            results[name] = _eval_arm(
                args.gate_candidate,
                "shared+learned",
                ctx,
                args,
                disabled_dimension=dim,
            )
            ablated_sharpe = float(results[name].get("sharpe_per_step", 0.0))
            ablated_mae = float(results[name].get("mae_mean") or 0.0)
            # P1.1: 信号按方向量化时，小残差常只改变 MAE 不翻转符号；ΔSharpe
            # 与 ΔMAE 任一证明"禁用该维后变差"即视为该维有贡献。
            delta_mae = round(ablated_mae - base_mae, 4)
            ablation[dim] = {
                "delta_sharpe": round(base_sharpe - ablated_sharpe, 6),
                "delta_mae": delta_mae,
                "pass": _ablation_improved(base_sharpe, ablated_sharpe, base_mae, ablated_mae),
                "arm": name,
            }
            print(f"[ab] ablation {dim}: {ablation[dim]}")

    report: dict = {
        "arms": results,
        "ablation": ablation,
        "coverage": ctx.get("coverage"),
        "meta": {
            "test_frac": float(args.test_frac),
            "step": int(args.step),
            "horizon": ctx["horizon"],
            "n_paths": int(args.n_paths),
            "n_origins": len(ctx["origins"]),
            "seed": int(getattr(args, "seed", 20261203)),
            "note": "arm 间相对比较；因子/regime 参数全样本估计，对各 arm 一致；origin 内共同随机数",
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
        if candidate and "dimension_diagnostics" in candidate and "promotion" in report:
            promotion = report["promotion"]
            p1_checks: dict[str, dict] = {}
            for arm_name in ("candidate_shared_only", "candidate_shared_equal"):
                other = results.get(arm_name, {})
                p1_checks[arm_name] = assess_candidate(candidate, other, other)
            diagnostics = candidate["dimension_diagnostics"]
            p1_checks["expert_correlation"] = {
                "pass": bool(diagnostics.get("pass")),
                "max_abs_offdiag": diagnostics.get("max_abs_offdiag"),
                "reason": diagnostics.get("reason"),
            }
            p1_checks["ablation"] = {
                "pass": bool(ablation) and all(v["pass"] for v in ablation.values()),
                "dimensions": ablation,
            }
            coverage = ctx.get("coverage") or {}
            min_covered = int(getattr(args, "min_covered_origins", 20))
            effective = len(ctx["origins"])
            p1_checks["coverage"] = {
                "pass": effective >= min_covered,
                "covered_origins": effective,
                "required": min_covered,
                "detail": coverage,
            }
            promotion["p1_checks"] = p1_checks
            for name, check in p1_checks.items():
                passed = check.get("promote", check.get("pass", False))
                if not passed:
                    promotion["promote"] = False
                    promotion["reasons"].append(f"P1.{name} 未通过")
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
    p.add_argument(
        "--arms",
        default="hard,soft",
        help="逗号分隔 arm：hard/soft/shared-only/shared+equal/shared+learned",
    )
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
    p.add_argument("--seed", type=int, default=20261203, help="origin 内跨 arm 共同随机数种子")
    p.add_argument("--ablate", action="store_true", help="P1 候选逐维度消融并纳入上线门禁")
    p.add_argument(
        "--no-require-coverage",
        dest="require_coverage",
        action="store_false",
        help="P1 不按维度数据覆盖率过滤 OOS 原点（默认过滤）",
    )
    p.add_argument(
        "--min-covered-origins",
        type=int,
        default=20,
        help="P1 门禁要求的最少有效覆盖原点数（默认 20）",
    )
    p.add_argument("--out", default="/tmp/oos_router_ab/report.json")
    args = p.parse_args()
    run(args)


if __name__ == "__main__":
    main()
