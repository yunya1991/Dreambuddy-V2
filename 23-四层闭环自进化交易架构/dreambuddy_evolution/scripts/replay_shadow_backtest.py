"""#3/#4 shadow 数据回填回测（walk-forward 回放，只读、不改生产）.

目的：不等线上攒样本，用【生产 ckpt】在历史价格上逐窗口前向，批量产出
shadow 样本，离线对比：
  #3: head-sum（生产聚合）vs factor_level（因子级聚合）的判别力
  #4: last_expert / weighted_avg / router_top1 三策略分化情况

设计要点：
  - 加载生产 ckpt（不重新训练），保证观察的是生产模型真实注意力
  - 全 36 因子（factor_names=None），与训练口径一致
  - real regime 驱动 router → 产生非均匀权重（#4 关键）
  - head_multipliers=None → 共识期（#3 的关键：head-sum 此时卡死先验）

只读：仅读本地 sqlite 快照与 ckpt，不写任何生产表。输出落 --out 目录（默认 /tmp）。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

# P0 口径：评测必须使用真实 C4/C8 因子绑定（生产默认关闭，门禁通过后再开）
os.environ.setdefault("EVO_FACTOR_REBIND_P0", "1")

# 直接 python 运行时的路径兜底（pytest 下 cwd 已含 domain，无需）
_DOMAIN = Path(__file__).resolve().parents[2]  # 23-四层闭环自进化交易架构
_REPO = _DOMAIN.parent
for _p in (str(_REPO), str(_DOMAIN)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SEQ_LEN = 64  # 与训练 seq_len 一致，路径签名窗口


def _std(values: list[float]) -> float:
    n = len(values)
    if n == 0:
        return 0.0
    mean = sum(values) / n
    return math.sqrt(sum((v - mean) ** 2 for v in values) / n)


def _unique_count(values: list) -> int:
    return len({v for v in values if v is not None})


def _block_stats(
    rows: list[dict], adim_key: str, dims=("technical", "fundamental", "macro")
) -> dict:
    """对一组 shadow 子块统计：可用率 / A_dim 唯一数 / 各维跨样本 std."""
    avail = [r for r in rows if r.get("available")]
    n = len(rows)
    per_dim: dict[str, list[float]] = {d: [] for d in dims}
    for r in avail:
        ds = r.get("dim_strengths") or {}
        for d in dims:
            try:
                per_dim[d].append(float(ds.get(d, 0.0)))
            except (TypeError, ValueError):
                per_dim[d].append(0.0)
    strength_std = {d: round(_std(vals), 6) for d, vals in per_dim.items()}
    adims = [r.get(adim_key) for r in avail]
    counts: dict[str, int] = {}
    for a in adims:
        if a is not None:
            counts[a] = counts.get(a, 0) + 1
    return {
        "available_rate": round(len(avail) / n, 6) if n else 0.0,
        "adim_counts": counts,
        "adim_unique": len(counts),
        "strength_std": strength_std,
        "strength_std_max": round(max(strength_std.values()) if strength_std else 0.0, 6),
    }


def _router_utilization(moe_avail: list[dict]) -> dict:
    """从 moe_policy_compare 样本聚合 router 专家利用率（遥测，防塌缩）."""
    from dreambuddy_evolution.core.attention_shadow import aggregate_router_utilization

    rows = [((m.get("router") or {}).get("weights")) for m in moe_avail]
    return aggregate_router_utilization([r for r in rows if r])


def summarize_samples(samples: list[dict]) -> dict:
    """聚合 shadow 样本 -> #3/#4 决策报告.

    Args:
        samples: compute_a_dim_shadow 返回值列表（可含 factor_level / moe_policy_compare）.
    """
    n = len(samples)
    if n == 0:
        return {"n_samples": 0}

    head_rows = [
        {
            "available": s.get("available"),
            "A_dim": s.get("a_dim_attention"),
            "dim_strengths": s.get("dim_strengths") or {},
        }
        for s in samples
    ]
    fl_rows = []
    for s in samples:
        fl = s.get("factor_level") or {}
        fl_rows.append(
            {
                "available": fl.get("available"),
                "A_dim": fl.get("A_dim"),
                "dim_strengths": fl.get("dim_strengths") or {},
            }
        )

    head_sum = _block_stats(head_rows, "A_dim")
    factor_level = _block_stats(fl_rows, "A_dim")
    # P0: 8 维直出（C1..C8/news），检验子维度是否有判别力
    dim8_rows = []
    for s in samples:
        d8 = s.get("dim8") or {}
        dim8_rows.append(
            {
                "available": d8.get("available"),
                "A_dim8": d8.get("A_dim8"),
                "dim_strengths": d8.get("dim_strengths") or {},
            }
        )
    from dreambuddy_evolution.core.dimension_mapping import EIGHT_DIMS

    dim8 = _block_stats(dim8_rows, "A_dim8", dims=EIGHT_DIMS)

    # #3 factor_level vs head_sum
    both = [(s.get("a_dim_attention"), (s.get("factor_level") or {}).get("A_dim")) for s in samples]
    comparable = [(a, b) for a, b in both if a is not None and b is not None]
    diff = sum(1 for a, b in comparable if a != b)
    fl_vs_hs = {
        "comparable": len(comparable),
        "adim_diff_rate": round(diff / len(comparable), 6) if comparable else 0.0,
        "strength_std_gain": round(
            factor_level["strength_std_max"] - head_sum["strength_std_max"], 6
        ),
    }

    # #4 MoE 策略
    moe_rows = [s.get("moe_policy_compare") or {} for s in samples]
    moe_avail = [m for m in moe_rows if m.get("available")]
    near_det = sum(1 for m in moe_avail if (m.get("router") or {}).get("near_deterministic"))
    max_ws = [
        float((m.get("router") or {}).get("max_w"))
        for m in moe_avail
        if (m.get("router") or {}).get("max_w") is not None
    ]

    def _policy_adim(m, name):
        return ((m.get("policies") or {}).get(name) or {}).get("A_dim")

    def _policy_fl_adim(m, name):
        pol = (m.get("policies") or {}).get(name) or {}
        return (pol.get("factor_level") or {}).get("A_dim")

    top1_vs_last = [
        (_policy_adim(m, "router_top1"), _policy_adim(m, "last_expert")) for m in moe_avail
    ]
    top1_vs_last = [(a, b) for a, b in top1_vs_last if a is not None and b is not None]
    avg_vs_top1 = [
        (_policy_adim(m, "weighted_avg"), _policy_adim(m, "router_top1")) for m in moe_avail
    ]
    avg_vs_top1 = [(a, b) for a, b in avg_vs_top1 if a is not None and b is not None]

    # #4 有效口径：factor_level A_dim（head-sum 在共识期退化并列，不能用于区分策略）
    fl_top1_vs_last = [
        (_policy_fl_adim(m, "router_top1"), _policy_fl_adim(m, "last_expert")) for m in moe_avail
    ]
    fl_top1_vs_last = [(a, b) for a, b in fl_top1_vs_last if a is not None and b is not None]
    fl_avg_vs_top1 = [
        (_policy_fl_adim(m, "weighted_avg"), _policy_fl_adim(m, "router_top1")) for m in moe_avail
    ]
    fl_avg_vs_top1 = [(a, b) for a, b in fl_avg_vs_top1 if a is not None and b is not None]

    policy_adim_unique = {
        name: _unique_count([_policy_adim(m, name) for m in moe_avail])
        for name in ("last_expert", "weighted_avg", "router_top1")
    }
    policy_fl_adim_unique = {
        name: _unique_count([_policy_fl_adim(m, name) for m in moe_avail])
        for name in ("last_expert", "weighted_avg", "router_top1")
    }

    moe = {
        "available_rate": round(len(moe_avail) / n, 6) if n else 0.0,
        "router_near_deterministic_rate": (
            round(near_det / len(moe_avail), 6) if moe_avail else 0.0
        ),
        "router_max_w_mean": round(float(np.mean(max_ws)), 6) if max_ws else 0.0,
        # head-sum 口径（注意：共识期 head-sum 三策略同值，diff_rate 属并列抖动，仅供参考）
        "top1_vs_last_adim_diff_rate": (
            round(sum(1 for a, b in top1_vs_last if a != b) / len(top1_vs_last), 6)
            if top1_vs_last
            else 0.0
        ),
        "weighted_avg_vs_top1_adim_diff_rate": (
            round(sum(1 for a, b in avg_vs_top1 if a != b) / len(avg_vs_top1), 6)
            if avg_vs_top1
            else 0.0
        ),
        "policy_adim_unique": policy_adim_unique,
        # factor_level 口径（有效）：三策略注意力内容差异在此体现
        "top1_vs_last_factorlevel_diff_rate": (
            round(sum(1 for a, b in fl_top1_vs_last if a != b) / len(fl_top1_vs_last), 6)
            if fl_top1_vs_last
            else 0.0
        ),
        "weighted_avg_vs_top1_factorlevel_diff_rate": (
            round(sum(1 for a, b in fl_avg_vs_top1 if a != b) / len(fl_avg_vs_top1), 6)
            if fl_avg_vs_top1
            else 0.0
        ),
        "policy_factorlevel_adim_unique": policy_fl_adim_unique,
        # 专家利用率遥测（防塌缩）：per-expert 平均权重 / top1 使用率 / 死专家
        "router_utilization": _router_utilization(moe_avail),
    }

    return {
        "n_samples": n,
        "head_sum": head_sum,
        "factor_level": factor_level,
        "dim8": dim8,
        "factor_level_vs_headsum": fl_vs_hs,
        "moe": moe,
    }


# ----------------------------------------------------------------------------
# 回放驱动
# ----------------------------------------------------------------------------


def _closes_path() -> Path:
    """训练/评测价格入口；环境变量只切换数据文件，不覆盖旧 253d 产物。"""
    return Path(os.environ.get("EVO_BTC_CLOSES_PATH", str(_DOMAIN / "data" / "btc_closes_1h.json")))


def _load_closes(path: Path) -> np.ndarray:
    with open(path) as f:
        return np.asarray(json.load(f), dtype=np.float64).ravel()


def _db_max_timestamp() -> int | None:
    import sqlite3

    db = _REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
    if not db.exists():
        return None
    con = sqlite3.connect(str(db))
    try:
        cur = con.execute("SELECT MAX(timestamp) FROM mm_metrics WHERE timestamp > 0")
        row = cur.fetchone()
        return int(row[0]) if row and row[0] else None
    finally:
        con.close()


def _build_timestamps(n: int) -> list[datetime]:
    end_override = os.environ.get("EVO_BTC_CLOSES_END_TS")
    if end_override:
        end = datetime.fromisoformat(end_override.replace("Z", "+00:00"))
        end = (
            end.replace(tzinfo=timezone.utc) if end.tzinfo is None else end.astimezone(timezone.utc)
        )
    else:
        max_ts = _db_max_timestamp()
        end = (
            datetime.fromtimestamp(max_ts, tz=timezone.utc)
            if max_ts
            else datetime.now(timezone.utc)
        )
    return [end - timedelta(hours=n - 1 - i) for i in range(n)]


def _align_factor_dim(factors: np.ndarray, target_dim: int) -> np.ndarray:
    if factors.ndim != 2:
        return np.zeros((len(factors), target_dim), dtype=np.float64)
    cur = factors.shape[1]
    if cur == target_dim:
        return factors
    if cur > target_dim:
        return factors[:, :target_dim]
    pad = np.zeros((factors.shape[0], target_dim - cur), dtype=np.float64)
    return np.concatenate([factors, pad], axis=1)


def run(args) -> dict:
    from dreambuddy_evolution.core.attention_shadow import compute_a_dim_shadow
    from dreambuddy_evolution.core.btc_regime_detector import BTCRegimeDetector
    from dreambuddy_evolution.core.neural_sde_model import NeuralSDEModel

    closes = _load_closes(_closes_path())
    n = len(closes)
    print(f"[replay] closes={n}")

    ckpt = _DOMAIN / "dreambuddy_evolution" / "data" / "neural_sde_v1.pt"
    model = NeuralSDEModel(device="cpu")
    if not model.load(str(ckpt)):
        raise RuntimeError(f"ckpt 加载失败: {ckpt}")
    model._activated = True  # 生产 ckpt 回放必须可前向
    factor_dim = int(getattr(model, "exogenous_factor_dim", 0))
    print(
        f"[replay] model: cross_attention={model.use_cross_attention} "
        f"factor_dim={factor_dim} heads={model.cross_attn_heads} moe={model.use_moe} "
        f"routing={model.moe_routing}"
    )

    # 外生因子（全 36）
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        build_exogenous_factors_for_cross_attention,
    )

    timestamps = _build_timestamps(n)
    factors, names = build_exogenous_factors_for_cross_attention(
        timestamps=timestamps, factor_names=None
    )
    print(f"[replay] factors shape={getattr(factors, 'shape', None)} built_names={len(names)}")
    factors = _align_factor_dim(np.asarray(factors, dtype=np.float64), factor_dim)
    # z-score（回放观察注意力，用全样本统计量；非预测回测，无前视泄漏顾虑）
    mean = factors.mean(axis=0)
    std = factors.std(axis=0)
    std[std < 1e-8] = 1.0
    factors = (factors - mean) / std
    nonzero = float(np.count_nonzero(factors)) / max(1, factors.size)
    print(f"[replay] factors normalized, nonzero_ratio={nonzero:.3f}")

    detector = BTCRegimeDetector()
    regimes = detector.detect(closes)
    print(
        f"[replay] regime dist: {np.bincount(np.asarray(regimes, dtype=int), minlength=3).tolist()}"
    )
    trans_mode = getattr(args, "transition", "none")
    print(
        f"[replay] model.use_transition={model.use_transition} "
        f"n_transition={model.n_transition} transition_mode={trans_mode}"
    )
    q_full = detector.estimate_transition_matrix(regimes) if trans_mode == "full" else None

    # router 塌缩 Phase B：可在推理层覆盖 routing（keep/hard/soft），不改 ckpt
    routing_mode = getattr(args, "routing", "keep")
    if routing_mode in ("hard", "soft"):
        model.drift_net.routing = routing_mode
        model.moe_routing = routing_mode
        print(f"[replay] routing override -> {routing_mode}")
    print(f"[replay] active routing = {model.drift_net.routing}")

    samples: list[dict] = []
    total = 0
    horizon = int(args.horizon)
    for ts in range(SEQ_LEN - 1, n - horizon, int(args.step)):
        history = closes[ts - SEQ_LEN + 1 : ts + 1]
        cur_regime = int(regimes[ts])
        # transition vector Q[current_regime]：prefix=仅用 ts 及以前（无前视），full=全量
        transition = None
        if trans_mode == "full" and q_full is not None:
            transition = q_full[cur_regime]
        elif trans_mode == "prefix":
            q_prefix = detector.estimate_transition_matrix(regimes[: ts + 1])
            transition = q_prefix[cur_regime]
        try:
            # 注意：Cross-Attention 的 N = 因子数(36)，exogenous_factors 传【当前时点】因子向量 (36,)
            paths = model.forecast(
                history,
                horizon,
                int(args.n_paths),
                regime=cur_regime,
                transition=transition,
                exogenous_factors=factors[ts],
            )
        except Exception as e:  # noqa: BLE001
            print(f"[replay] forecast fail @{ts}: {e}")
            continue
        if paths is None:
            continue
        # forecast MAE vs 实际未来价格（soft vs hard 的“效果”指标）
        mae = None
        actual = closes[ts + 1 : ts + 1 + horizon]
        if len(actual) == horizon and getattr(paths, "shape", (0, 0))[1] >= horizon + 1:
            pred = np.mean(paths[:, 1:], axis=0)
            mae = float(np.mean(np.abs(pred - actual)))
        shadow = compute_a_dim_shadow({"dimension": None})
        shadow["consensus"] = True  # head_multipliers=None
        shadow["i"] = ts
        shadow["mae"] = mae
        samples.append(shadow)
        total += 1
        if args.max_windows and total >= int(args.max_windows):
            break
        if total % 100 == 0:
            print(f"[replay] windows={total} ...")

    report = summarize_samples(samples)
    maes = [s.get("mae") for s in samples if s.get("mae") is not None]
    report["forecast_mae"] = {
        "mean": round(float(np.mean(maes)), 4) if maes else None,
        "median": round(float(np.median(maes)), 4) if maes else None,
        "n": len(maes),
    }
    report["meta"] = {
        "ckpt": str(ckpt),
        "n_closes": n,
        "factor_dim": factor_dim,
        "cross_attention": bool(model.use_cross_attention),
        "moe_routing": getattr(model, "moe_routing", None),
        "use_transition": bool(model.use_transition),
        "n_transition": int(model.n_transition),
        "transition_mode": trans_mode,
        "factor_nonzero_ratio": round(nonzero, 4),
        "step": int(args.step),
        "horizon": horizon,
        "n_paths": int(args.n_paths),
    }

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "samples.jsonl", "w") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    with open(out_dir / "report.json", "w") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"[replay] wrote {len(samples)} samples + report -> {out_dir}")
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="shadow 数据回填回测（只读回放）")
    ap.add_argument("--step", default=12, help="窗口步长（小时）")
    ap.add_argument("--horizon", default=10, help="预测步数")
    ap.add_argument("--n-paths", default=20, dest="n_paths", help="SDE 路径数")
    ap.add_argument("--max-windows", default=0, dest="max_windows", help="最多窗口数(0=全部)")
    ap.add_argument(
        "--transition",
        choices=["none", "prefix", "full"],
        default="none",
        help="transition vector 注入方式：none/prefix(无前视)/full",
    )
    ap.add_argument(
        "--routing",
        choices=["keep", "hard", "soft"],
        default="keep",
        help="推理层覆盖 MoE routing（keep=用ckpt配置；hard/soft 用于 router 塌缩评估）",
    )
    ap.add_argument("--out", default="/tmp/replay_shadow_backtest", help="输出目录")
    args = ap.parse_args(argv)
    report = run(args)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
