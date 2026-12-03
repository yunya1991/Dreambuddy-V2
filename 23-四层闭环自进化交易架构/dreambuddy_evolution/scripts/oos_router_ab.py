"""OOS walk-forward A/B 评测台：hard / soft等权 /（未来）重训门控 对赌.

目的：用 **夏普 + 最大回撤 + 换手**（而非仅 MAE）判断"学习式 router"是否值得
替代当前 soft（本质是等权 1/N 集成，OOS 很难被打败）。

用法：
  python3 -m dreambuddy_evolution.scripts.oos_router_ab --arms hard,soft
  python3 -m dreambuddy_evolution.scripts.oos_router_ab --arms soft --ckpt <path>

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
import sys
from pathlib import Path

import numpy as np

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


def run(args) -> dict:
    from dreambuddy_evolution.core.btc_regime_detector import BTCRegimeDetector
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        build_exogenous_factors_for_cross_attention,
    )
    from dreambuddy_evolution.core.neural_sde_model import NeuralSDEModel

    closes = _load_closes(_DOMAIN / "data" / "btc_closes_1h.json")
    n = len(closes)
    horizon = int(args.horizon)
    ckpt = args.ckpt or str(_DOMAIN / "dreambuddy_evolution" / "data" / "neural_sde_v1.pt")

    model = NeuralSDEModel(device="cpu")
    if not model.load(ckpt):
        raise RuntimeError(f"ckpt 加载失败: {ckpt}")
    model._activated = True
    factor_dim = int(getattr(model, "exogenous_factor_dim", 0))

    timestamps = _build_timestamps(n)
    factors, _ = build_exogenous_factors_for_cross_attention(
        timestamps=timestamps, factor_names=None
    )
    factors = _align_factor_dim(np.asarray(factors, dtype=np.float64), factor_dim)
    mean = factors.mean(axis=0)
    std = factors.std(axis=0)
    std[std < 1e-8] = 1.0
    factors = (factors - mean) / std

    detector = BTCRegimeDetector()
    regimes = detector.detect(closes)

    # 测试段 origin（最后 test_frac）
    test_start = max(SEQ_LEN - 1, int(n * (1.0 - float(args.test_frac))))
    origins = list(range(test_start, n - horizon, int(args.step)))
    if args.max_origins:
        origins = origins[: int(args.max_origins)]
    print(f"[ab] closes={n} test_origins={len(origins)} arms={args.arms} ckpt={ckpt}")

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    results: dict[str, dict] = {}
    for arm in arms:
        if arm in ("hard", "soft"):
            model.drift_net.routing = arm
            model.moe_routing = arm
        records: list[dict] = []
        for ts in origins:
            history = closes[ts - SEQ_LEN + 1 : ts + 1]
            cur_regime = int(regimes[ts])
            try:
                paths = model.forecast(
                    history,
                    horizon,
                    int(args.n_paths),
                    regime=cur_regime,
                    transition=None,
                    exogenous_factors=factors[ts],
                )
            except Exception as e:  # noqa: BLE001
                print(f"[ab] {arm} forecast fail @{ts}: {e}")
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
        results[arm] = _arm_metrics(records)
        print(f"[ab] {arm}: {results[arm]}")

    # 对比：以 hard 为基准（若存在），给出 soft/其它 arm 的增量
    comparison = {}
    base = results.get("hard")
    if base and base.get("n"):
        for arm, m in results.items():
            if arm == "hard" or not m.get("n"):
                continue
            comparison[f"{arm}_vs_hard"] = {
                "mae_delta": (
                    round(m["mae_mean"] - base["mae_mean"], 4)
                    if m.get("mae_mean") is not None and base.get("mae_mean") is not None
                    else None
                ),
                "sharpe_delta": round(m["sharpe_per_step"] - base["sharpe_per_step"], 4),
                "maxdd_delta": round(m["max_drawdown"] - base["max_drawdown"], 6),
                "cum_return_delta": round(m["cum_return"] - base["cum_return"], 6),
            }

    report = {
        "arms": results,
        "comparison": comparison,
        "meta": {
            "ckpt": ckpt,
            "n_closes": n,
            "test_frac": float(args.test_frac),
            "step": int(args.step),
            "horizon": horizon,
            "n_paths": int(args.n_paths),
            "n_origins": len(origins),
            "note": "arm 间相对比较；因子/regime 参数全样本估计，对各 arm 一致",
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[ab] report -> {out}")
    return report


def main():
    p = argparse.ArgumentParser(description="OOS walk-forward router A/B 评测台")
    p.add_argument("--arms", default="hard,soft", help="逗号分隔 arm：hard/soft（可扩展）")
    p.add_argument("--ckpt", default=None, help="模型 ckpt 路径（默认生产 neural_sde_v1.pt）")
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
