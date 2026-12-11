"""条件定向规则离线验证（只读）：LSR / funding / OI 的区间条件方向是否「说得通」。

验证内容（全部 PIT，不写库）：
  1. 信号覆盖率：有多少天给出非零方向；
  2. IC：信号（t 日）与未来 h 日对数收益的 Spearman 相关；
  3. 命中率：sign(signal) 与 sign(未来收益) 一致比例；
  4. 安慰剂：将信号按日随机重排 200 次，看真实 |IC| 的 p 值；
  5. 分段：极端反转规则分别看「常态段」与「尾段」的 IC 方向是否相反。

用法：
    python3 -m dreambuddy_evolution.scripts.validate_conditional_rules \
        --db data/factor_panel_v1.db --horizon 1
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from dreambuddy_evolution.feature_layer import dimension_relations as DR
from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import price_relation as PR
from dreambuddy_evolution.feature_layer import registry as R

DEFAULT_FACTORS = {
    "long_short_ratio": "C1_long_short_ratio_raw_ema20",
    "open_interest": "C1_open_interest_raw_ema20",
    "funding_rate": "C1_funding_rate_raw_ema20",
}


def _spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    if a.size < 5:
        return None
    ra = np.argsort(np.argsort(a)).astype(float)
    rb = np.argsort(np.argsort(b)).astype(float)
    ra -= ra.mean()
    rb -= rb.mean()
    denom = float(np.sqrt((ra**2).sum() * (rb**2).sum()))
    if denom == 0.0:
        return None
    return float((ra * rb).sum() / denom)


def _forward_returns(close: dict[int, float], horizon: int) -> dict[int, float]:
    out: dict[int, float] = {}
    for day, price in close.items():
        future = close.get(day + horizon)
        if future and price > 0 and future > 0:
            out[day] = float(np.log(future / price))
    return out


def _tail_flag(values: np.ndarray, center: float, quantile: float) -> dict[int, bool]:
    """与信号实现同口径的扩张分位尾段标记（仅用于分段统计）。"""
    v = np.asarray(values, dtype=float)
    rank = DR._expanding_rank(v)
    return {
        i: bool(np.isfinite(rank[i]) and (rank[i] >= quantile or rank[i] <= 1 - quantile))
        for i in range(v.shape[0])
    }


def _stats(
    days: list[int],
    signal: np.ndarray,
    fwd: np.ndarray,
    *,
    seed: int = 0,
    placebo_n: int = 200,
) -> dict:
    nonzero = signal != 0.0
    ic_all = _spearman(signal, fwd)
    ic_sig = _spearman(signal[nonzero], fwd[nonzero]) if nonzero.sum() >= 5 else None
    hit = (
        float(np.mean(np.sign(signal[nonzero]) == np.sign(fwd[nonzero])))
        if nonzero.sum() >= 5
        else None
    )
    p_value = None
    if ic_sig is not None:
        rng = np.random.default_rng(seed)
        placebo = []
        for _ in range(placebo_n):
            shuffled = signal.copy()
            rng.shuffle(shuffled)
            value = _spearman(shuffled[nonzero], fwd[nonzero])
            if value is not None:
                placebo.append(abs(value))
        if placebo:
            p_value = float(np.mean(np.array(placebo) >= abs(ic_sig)))
    return {
        "n_days": len(days),
        "n_signal": int(nonzero.sum()),
        "coverage": float(nonzero.mean()) if len(days) else 0.0,
        "ic_all": ic_all,
        "ic_signal": ic_sig,
        "hit_rate": hit,
        "placebo_p": p_value,
    }


def _fmt(value, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def run(db_path: Path, horizon: int = 1, factors: dict[str, str] | None = None) -> int:
    factors = factors or DEFAULT_FACTORS
    leader_close = PR.load_leader_close(db_path)
    fwd_by_day = _forward_returns(leader_close, horizon)
    print(f"[INFO] db={db_path} horizon={horizon}d leader_days={len(leader_close)}")
    for name, fd_id in factors.items():
        fd = R.get(fd_id)
        result = M.materialize_with_metadata(db_path, fd)
        pts = result.points
        if not pts:
            print(f"[SKIP] {name}: no points")
            continue
        ts = np.array([p.t for p in pts], dtype=np.int64)
        vals = np.array([p.raw_value for p in pts], dtype=float)
        sig = DR.factor_signal_by_day(vals, ts, fd_semantics(fd), leader_close)
        if not sig:
            print(f"[SKIP] {name}: no conditional signal")
            continue
        days = sorted(d for d in sig if d in fwd_by_day)
        signal = np.array([sig[d] for d in days], dtype=float)
        fwd = np.array([fwd_by_day[d] for d in days], dtype=float)
        stats = _stats(days, signal, fwd)
        print(f"\n== {name} ({fd_id}) rule={fd_semantics(fd).conditional_rule}")
        print(
            "   days={n_days} signal={n_signal} coverage={coverage} "
            "IC(all)={ic_all} IC(signal)={ic_signal} hit={hit_rate} placebo_p={placebo_p}".format(
                n_days=stats["n_days"],
                n_signal=stats["n_signal"],
                coverage=_fmt(stats["coverage"], 2),
                ic_all=_fmt(stats["ic_all"]),
                ic_signal=_fmt(stats["ic_signal"]),
                hit_rate=_fmt(stats["hit_rate"]),
                placebo_p=_fmt(stats["placebo_p"]),
            )
        )
        if fd_semantics(fd).conditional_rule == "extreme_reversal":
            flags = _tail_flag(
                vals, fd_semantics(fd).conditional_center, fd_semantics(fd).conditional_quantile
            )
            by_day = {p.t // PR.PC.DAY_SECONDS: flags.get(i, False) for i, p in enumerate(pts)}
            normal = np.array([not by_day.get(d, False) for d in days])
            tail = ~normal
            for label, mask in (("normal", normal), ("tail", tail)):
                if mask.sum() >= 5:
                    print(
                        f"   {label}: n={int(mask.sum())} IC={_fmt(_spearman(signal[mask], fwd[mask]))} "
                        f"hit={_fmt(float(np.mean(np.sign(signal[mask]) == np.sign(fwd[mask]))))}"
                    )
    return 0


def fd_semantics(fd):
    from dreambuddy_evolution.feature_layer import factor_semantics as S

    return S.FACTOR_SEMANTICS[fd.input_schema.get("factor_name", fd.metric_name)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="条件定向规则离线验证（只读）")
    parser.add_argument(
        "--db",
        default=str(Path(__file__).resolve().parents[2] / "data" / "factor_panel_v1.db"),
    )
    parser.add_argument("--horizon", type=int, default=1)
    args = parser.parse_args(argv)
    db = Path(args.db).expanduser().resolve()
    if not db.exists():
        print(f"[ERR] db not found: {db}")
        return 2
    return run(db, horizon=args.horizon)


if __name__ == "__main__":
    raise SystemExit(main())
