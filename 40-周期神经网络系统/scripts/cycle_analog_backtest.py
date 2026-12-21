"""V5 回测：检验 ``grade_analog`` 到底有没有预测力（PLAN-64 V5）。

口径（全部无前视）：
- 训练案例 = in_sample 2000-01 ~ 2014-12 的已结束基钦段；
- 检验时点 = holdout 2016-01 起每 6 个月一个，收益窗口 H=6 月且必须在 holdout 内可见；
- ``sigma`` 只用检验时点之前的 60 个 H 月收益（``rolling_sigma_at``），不得用全样本；
- ``period_months`` 固定为回测期起点可得值（结构参数，非拟合参数），在输出里披露。

判定门槛（跑之前就写死，防止事后调）：
- 方向样本（``grade != 0``）≥ 20；
- 方向命中率 ≥ 55%；
- 且高于「恒做多」基线至少 5pp。
三条全满足才算 ``has_edge``，否则 ``no_edge``。
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # noqa: guard-sys-path

import cycle_predict as cp  # noqa: E402
import cycle_score_core as score  # noqa: E402

HORIZON = 6
HOLDOUT_FROM = "2021-01"
STEP_MONTHS = 6
MIN_DIRECTIONAL = 20
MIN_HIT_RATE = 0.55
MIN_EDGE_OVER_LONG = 0.05


def quarter_points(start: str, end: str, step: int) -> list[str]:
    out = []
    idx = cp.month_index(start)
    stop = cp.month_index(end)
    while idx <= stop:
        out.append(cp.month_str(idx))
        idx += step
    return out


def rolling_sigma_at(series: dict[str, float], month: str, horizon: int, lookback: int = 60):
    """只用 ≤month 的 H 月收益算 σ（禁止全样本，避免前视）。"""
    keys = [k for k in sorted(series) if k <= month]
    if len(keys) < horizon + 12:
        return None
    rets = []
    for i in range(len(keys) - horizon):
        a, b = series[keys[i]], series[keys[i + horizon]]
        if a > 0 and b > 0:
            rets.append(math.log(b / a))
    tail = rets[-lookback:]
    if len(tail) < 12:
        return None
    mean = sum(tail) / len(tail)
    return math.sqrt(sum((r - mean) ** 2 for r in tail) / (len(tail) - 1))


def spearman(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 5:
        return None
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]

    def ranks(v: list[float]) -> list[float]:
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = float(pos)
        return r

    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return None if not den else round(num / den, 4)


def main() -> int:
    dal = cp.DEFAULT_DAL
    realtime = json.loads(cp.DEFAULT_REALTIME.read_text())
    hist = cp.build_dim_history(dal)
    kitchin = realtime["layers"]["kitchin"]
    period = kitchin.get("period_est_months")

    episodes, _ = cp.kitchin_episodes(realtime)
    train = [
        ep
        for ep in episodes
        if "2000-01" <= ep["from_month"] <= "2014-12" and ep["to_month"] <= "2015-06"
    ]

    points = quarter_points(HOLDOUT_FROM, "2026-06", STEP_MONTHS)
    samples: list[dict] = []
    for asset, proxy in cp.CASE_ASSETS.items():
        if proxy is None:
            continue
        series = cp.load_series(dal, proxy[0], proxy[1])
        if not series:
            continue
        for month in points:
            real = cp.forward_return(series, month, HORIZON)
            sigma = rolling_sigma_at(series, month, HORIZON)
            if real is None or sigma is None or sigma <= 0:
                continue
            now_dims = {k: v["score"] for k, v in cp.dims_at(hist, month).items()}
            if all(v is None for v in now_dims.values()):
                continue
            cases = []
            for ep in train:
                start = ep["from_month"]
                ret = cp.forward_return(series, start, HORIZON)
                if ret is None:
                    continue
                case_dims = {k: v["score"] for k, v in cp.dims_at(hist, start).items()}
                detail = score.similarity(
                    now_dims,
                    case_dims,
                    now_age=float(cp.month_index(month) - cp.month_index(start)),
                    case_age=float(cp._seg_len(ep)),
                    period_months=float(period) if period else None,
                    now_dir=now_dims.get("fund"),
                    case_dir=case_dims.get("fund"),
                )
                if detail is None:
                    continue
                cases.append({"sim": detail["sim"], "return": ret})
            pol = score.analog_predict(cases, h=0.5, variant="equal")
            graded = score.strength_grade(pol["pred_selected"], sigma, pol["w_win"], pol["n_eff"])
            samples.append(
                {
                    "asset": asset,
                    "month": month,
                    "pred": pol["pred_selected"],
                    "real": real,
                    "grade": graded["grade"],
                    "label": graded["label"],
                    "n_eff": pol["n_eff"],
                    "sigma": round(sigma, 6),
                }
            )

    directional = [s for s in samples if s["grade"] != 0]
    hits = sum(1 for s in directional if (s["pred"] > 0) == (s["real"] > 0))
    hit_rate = None if not directional else round(hits / len(directional), 4)
    long_rate = (
        None
        if not directional
        else round(sum(1 for s in directional if s["real"] > 0) / len(directional), 4)
    )
    mae_pred = (
        None
        if not samples
        else round(sum(abs(s["pred"] - s["real"]) for s in samples) / len(samples), 6)
    )
    mae_zero = (
        None if not samples else round(sum(abs(s["real"]) for s in samples) / len(samples), 6)
    )
    ic = spearman([(s["pred"], s["real"]) for s in samples if s["pred"] is not None])

    conditions = {
        "enough_directional": len(directional) >= MIN_DIRECTIONAL,
        "hit_rate_ok": (hit_rate or 0) >= MIN_HIT_RATE,
        "beats_always_long": (hit_rate or 0) - (long_rate or 0) >= MIN_EDGE_OVER_LONG,
    }
    verdict = "has_edge" if all(conditions.values()) else "no_edge"

    out = {
        "spec": "SPEC-64 PLAN V5",
        "horizon_months": HORIZON,
        "holdout_from": HOLDOUT_FROM,
        "step_months": STEP_MONTHS,
        "train_episodes": len(train),
        "n_samples": len(samples),
        "n_directional": len(directional),
        "hit_rate": hit_rate,
        "always_long_rate": long_rate,
        "edge_over_always_long": (
            None if hit_rate is None or long_rate is None else round(hit_rate - long_rate, 4)
        ),
        "mae_pred": mae_pred,
        "mae_zero_baseline": mae_zero,
        "spearman_ic": ic,
        "thresholds": {
            "min_directional": MIN_DIRECTIONAL,
            "min_hit_rate": MIN_HIT_RATE,
            "min_edge_over_long": MIN_EDGE_OVER_LONG,
        },
        "conditions": conditions,
        "verdict": verdict,
        "period_months_used": period,
        "no_lookahead": "sigma 逐时点只用过去 60 个 H 月收益；训练案例收益全部早于 holdout",
        "samples": samples,
    }
    cp_write = Path(__file__).resolve().parents[1] / "cycle_analog_backtest.json"
    cp_write.write_text(json.dumps(out, ensure_ascii=False, indent=2))
    print(
        json.dumps({k: v for k, v in out.items() if k != "samples"}, ensure_ascii=False, indent=2)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
