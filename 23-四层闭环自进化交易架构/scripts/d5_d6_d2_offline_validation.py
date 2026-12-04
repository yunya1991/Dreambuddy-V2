#!/usr/bin/env python3
"""D5 / D6 / D2 离线验证（只读实验，不改生产开关）.

对 4 个真实行情数据集做滚动窗口实验，输出可复核 JSON：

  D5  矛盾裁决：raw（年化量纲）vs z-score（scale-free）的方向命中率/翻转率
  D6  confidence：raw(1-res) vs exp(-res) vs logistic 的 Brier/LogLoss/AUC
  D2  wait 代价：old(R_smooth×R_refl) vs new((1-R_smooth)×R_refl) 与真实
      机会成本 |fwd|/vol 的 Spearman 相关

说明：离线环境没有 N5 全量矛盾路径，D5 用三维收益/偏离/波动代理 side score；
D6 的 resistance 由生产 R_smooth 与趋势信噪比构造；D2 直接用生产
ResistanceVector 的 R_smooth / R_reflexivity。所有口径与生产对齐部分已在
docstring 标注，结论仅用于“是否值得切生产”。

用法：
  python3 scripts/d5_d6_d2_offline_validation.py
  python3 scripts/d5_d6_d2_offline_validation.py --window 500 --step 24 --folds 3
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dreambuddy_evolution.core.resistance_vector import ResistanceVector  # noqa: E402

DIMS = ("technical", "fundamental", "macro")
DATA_DIR = ROOT.parent / "11-易经推理系统/scripts/data/klines"
DEFAULT_CSVS = ("BTC_1H.csv", "ETH_1H.csv", "SOL_1H.csv", "BTC_1D.csv")


# ---------------------------------------------------------------------------
# 基础指标
# ---------------------------------------------------------------------------
def load_closes(csv_path: Path) -> np.ndarray:
    rows = csv_path.read_text(encoding="utf-8").splitlines()
    idx = rows[0].split(",").index("close")
    return np.asarray([float(r.split(",")[idx]) for r in rows[1:] if r.strip()], dtype=float)


def _sign(x: float) -> int:
    return 1 if x > 0 else (-1 if x < 0 else 0)


def hit_rate(pred: list[int], y: list[float]) -> float:
    pairs = [(p, _sign(v)) for p, v in zip(pred, y, strict=False) if _sign(v) != 0]
    return round(float(np.mean([p == t for p, t in pairs])), 4) if pairs else 0.0


def flip_rate(a: list[int], b: list[int]) -> float:
    return round(float(np.mean([x != y for x, y in zip(a, b, strict=False)])), 4) if a else 0.0


def auc_score(y: list[int], score: list[float]) -> float | None:
    y_arr = np.asarray(y)
    s = np.asarray(score, dtype=float)
    pos, neg = s[y_arr == 1], s[y_arr == 0]
    if len(pos) == 0 or len(neg) == 0:
        return None
    gt = (pos[:, None] > neg[None, :]).mean()
    eq = (pos[:, None] == neg[None, :]).mean()
    return round(float(gt + 0.5 * eq), 4)


def brier(y: list[int], p: list[float]) -> float:
    return round(float(np.mean((np.asarray(p) - np.asarray(y)) ** 2)), 4)


def logloss(y: list[int], p: list[float]) -> float:
    p_arr = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    y_arr = np.asarray(y)
    return round(float(-np.mean(y_arr * np.log(p_arr) + (1 - y_arr) * np.log(1 - p_arr))), 4)


def _rank(x: np.ndarray) -> np.ndarray:
    order = np.argsort(np.argsort(x))
    return order.astype(float)


def spearman(x: list[float], y: list[float]) -> float | None:
    if len(x) < 5:
        return None
    rx, ry = _rank(np.asarray(x)), _rank(np.asarray(y))
    if np.std(rx) < 1e-12 or np.std(ry) < 1e-12:
        return None
    return round(float(np.corrcoef(rx, ry)[0, 1]), 4)


def sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def fit_logistic(x: np.ndarray, y: np.ndarray, l2: float = 1e-2) -> np.ndarray:
    """牛顿法拟合 [1, x] 的 logistic；l2 防线性可分爆参."""
    design = np.column_stack([np.ones(len(x)), x])
    w = np.zeros(design.shape[1])
    for _ in range(50):
        p = sigmoid(design @ w)
        grad = design.T @ (p - y) + l2 * w
        hess = (design * (p * (1 - p))[:, None]).T @ design + l2 * np.eye(design.shape[1])
        try:
            step = np.linalg.solve(hess, grad)
        except np.linalg.LinAlgError:
            break
        w -= step
        if np.max(np.abs(step)) < 1e-8:
            break
    return w


# ---------------------------------------------------------------------------
# 因子/代理
# ---------------------------------------------------------------------------
def dim_signals(seg: np.ndarray) -> dict[str, float]:
    """三维 expected_return 代理（故意保留生产量纲差异）."""
    ret = np.diff(seg) / np.maximum(np.abs(seg[:-1]), 1e-12)
    ma20 = np.convolve(seg, np.ones(20) / 20, mode="same")
    dev = float((seg[-1] - ma20[-1]) / max(abs(ma20[-1]), 1e-12))
    vol = float(np.std(ret[-20:])) if len(ret) >= 20 else 0.02
    horizon = float(np.mean(ret[-20:])) if len(ret) >= 20 else 0.0
    return {
        # 生产 bug：technical 用年化量纲，fundamental 用价格偏离量纲
        "technical": horizon * 365 * 24,
        "fundamental": dev,
        "macro": vol * 100.0,
    }


def signal_confidence(seg: np.ndarray) -> dict[str, float]:
    ret = np.diff(seg) / np.maximum(np.abs(seg[:-1]), 1e-12)
    ma20 = np.convolve(seg, np.ones(20) / 20, mode="same")
    dev = (seg - ma20)[-60:]
    n = min(len(ret), len(dev))
    out = {}
    for dim, f in (
        ("technical", ret[-n:]),
        ("fundamental", dev[-n:]),
        ("macro", np.abs(ret[-n:])),
    ):
        c = abs(np.corrcoef(f, ret[-n:])[0, 1]) if np.std(f) > 1e-12 else 0.0
        out[dim] = 0.0 if np.isnan(c) else float(min(1.0, c))
    return out


def resistance_proxy(seg: np.ndarray) -> tuple[float, float]:
    """返回 (resistance, R_smooth)：resistance 用趋势信噪比模拟 min_res."""
    ret = np.diff(seg) / np.maximum(np.abs(seg[:-1]), 1e-12)
    vol = float(np.std(ret[-60:])) if len(ret) >= 60 else 0.02
    drift = float(np.mean(ret[-60:])) if len(ret) >= 60 else 0.0
    snr = abs(drift) / max(vol, 1e-9)
    res = float(np.clip(1.0 - snr, 0.01, 1.0))
    rv = ResistanceVector()
    smooth = float(rv._calc_smooth({"close": seg}, {}))
    return res, smooth


# ---------------------------------------------------------------------------
# 单数据集 × 单 fold
# ---------------------------------------------------------------------------
def run_fold(prices: np.ndarray, window: int, step: int) -> dict:
    rows = []
    for end in range(window, len(prices) - step, step):
        seg = prices[end - window : end]
        fwd = float(prices[end + step - 1] / prices[end] - 1.0)
        er = dim_signals(seg)
        conf = signal_confidence(seg)
        raw_power = {d: er[d] * conf[d] for d in DIMS}

        pos = sum(v for v in raw_power.values() if v > 0)
        neg = sum(-v for v in raw_power.values() if v < 0)
        raw_dir = 1 if pos >= neg else -1

        res, smooth = resistance_proxy(seg)
        try:
            refl = float(ResistanceVector()._calc_reflexivity_inner("BTC", {"close": seg}, {}))
        except Exception:
            refl = 0.65
        rows.append(
            {
                "er": er,
                "conf": conf,
                "raw_dir": raw_dir,
                "fwd": fwd,
                "res": res,
                "smooth": smooth,
                "refl": refl,
                "vol": float(np.std(np.diff(seg) / np.maximum(np.abs(seg[:-1]), 1e-12))),
                "pred_dir": 1 if float(np.mean(np.diff(seg)[-60:])) > 0 else -1,
            }
        )

    # ---- D5: 滚动 z-score ----
    z_dirs = []
    for i, row in enumerate(rows):
        lo = max(0, i - 120)
        if i - lo < 30:
            z_dirs.append(1)
            continue
        pos = neg = 0.0
        for d in DIMS:
            hist = np.asarray([r["er"][d] for r in rows[lo:i]], dtype=float)
            mu, sd = float(np.mean(hist)), float(np.std(hist))
            z = 0.0 if sd < 1e-12 else (row["er"][d] - mu) / sd
            v = z * row["conf"][d]
            pos += max(0.0, v)
            neg += max(0.0, -v)
        z_dirs.append(1 if pos >= neg else -1)

    fwds = [r["fwd"] for r in rows]
    labels = [1 if f > 0 else 0 for f in fwds]
    preds = [r["pred_dir"] for r in rows]
    hits = [int(p == (1 if f > 0 else -1)) for p, f in zip(preds, fwds, strict=False)]

    raw_res = [r["res"] for r in rows]
    raw_conf = [1.0 - r for r in raw_res]
    exp_conf = [float(np.exp(-r)) for r in raw_res]

    split = min(60, max(20, len(rows) // 2))
    train_res = np.asarray(raw_res[:split], dtype=float)
    train_y = np.asarray(hits[:split], dtype=float)
    mu, sd = float(np.mean(train_res)), float(np.std(train_res))
    sd = sd if sd > 1e-9 else 1.0
    w = fit_logistic((train_res - mu) / sd, train_y)
    if not np.isfinite(w).all() or len(set(train_y.tolist())) < 2 or len(rows) - split < 5:
        log_conf = [float("nan")] * (len(rows) - split)
        log_ok = False
    else:
        log_conf = [float(sigmoid(np.array([1.0, (r - mu) / sd]) @ w)) for r in raw_res[split:]]
        log_ok = True
    eval_slice = slice(split, None)

    # ---- D2 ----
    target = [abs(r["fwd"]) / max(r["vol"], 1e-9) for r in rows]
    old_wait = [r["smooth"] * r["refl"] for r in rows]
    new_wait = [(1.0 - r["smooth"]) * r["refl"] for r in rows]
    smooth_arr = np.asarray([r["smooth"] for r in rows])
    tert = np.quantile(smooth_arr, [1 / 3, 2 / 3])

    def _bucket(lo: float, hi: float) -> dict:
        idx = [i for i, s in enumerate(smooth_arr) if lo <= s < hi]
        return {
            "n": len(idx),
            "target_abs_fwd_over_vol": (
                round(float(np.mean([target[i] for i in idx])), 4) if idx else 0.0
            ),
            "old_wait": round(float(np.mean([old_wait[i] for i in idx])), 4) if idx else 0.0,
            "new_wait": round(float(np.mean([new_wait[i] for i in idx])), 4) if idx else 0.0,
        }

    return {
        "n": len(rows),
        "d5": {
            "raw_hit": hit_rate([r["raw_dir"] for r in rows], fwds),
            "zscore_hit": hit_rate(z_dirs, fwds),
            "flip_rate": flip_rate([r["raw_dir"] for r in rows], z_dirs),
            "raw_long_share": round(float(np.mean([r["raw_dir"] == 1 for r in rows])), 4),
            "zscore_long_share": round(float(np.mean([z == 1 for z in z_dirs])), 4),
        },
        "d6": {
            "raw": {
                "brier": brier(labels, raw_conf),
                "logloss": logloss(labels, raw_conf),
                "auc": auc_score(labels, raw_conf),
                "std": round(float(np.std(raw_conf)), 4),
            },
            "exp": {
                "brier": brier(labels, exp_conf),
                "logloss": logloss(labels, exp_conf),
                "auc": auc_score(labels, exp_conf),
                "std": round(float(np.std(exp_conf)), 4),
            },
            "logistic": {
                "brier": brier(labels[eval_slice], log_conf) if log_ok else None,
                "logloss": logloss(labels[eval_slice], log_conf) if log_ok else None,
                "auc": auc_score(labels[eval_slice], log_conf) if log_ok else None,
                "std": round(float(np.std(log_conf)), 4) if log_ok else None,
                "train_n": split,
            },
        },
        "d2": {
            "spearman_old_vs_target": spearman(old_wait, target),
            "spearman_new_vs_target": spearman(new_wait, target),
            "smooth_tertiles": {
                "low": _bucket(0.0, tert[0]),
                "mid": _bucket(tert[0], tert[1]),
                "high": _bucket(tert[1], 1.01),
            },
        },
    }


def aggregate(folds: list[dict]) -> dict:
    def _mean(path: list[str]) -> float:
        vals = []
        for f in folds:
            cur = f
            for key in path:
                cur = cur[key]
            if cur is not None:
                vals.append(float(cur))
        return round(float(np.mean(vals)), 4) if vals else 0.0

    return {
        "n_folds": len(folds),
        "d5": {
            "raw_hit": _mean(["d5", "raw_hit"]),
            "zscore_hit": _mean(["d5", "zscore_hit"]),
            "flip_rate": _mean(["d5", "flip_rate"]),
            "raw_long_share": _mean(["d5", "raw_long_share"]),
            "zscore_long_share": _mean(["d5", "zscore_long_share"]),
        },
        "d6": {
            m: {
                k: _mean(["d6", m, k])
                for k in ("brier", "logloss", "auc", "std")
                if k in folds[0]["d6"][m]
            }
            for m in ("raw", "exp", "logistic")
        },
        "d2": {
            "spearman_old_vs_target": _mean(["d2", "spearman_old_vs_target"]),
            "spearman_new_vs_target": _mean(["d2", "spearman_new_vs_target"]),
            "smooth_low_target": _mean(["d2", "smooth_tertiles", "low", "target_abs_fwd_over_vol"]),
            "smooth_high_target": _mean(
                ["d2", "smooth_tertiles", "high", "target_abs_fwd_over_vol"]
            ),
            "smooth_low_old_wait": _mean(["d2", "smooth_tertiles", "low", "old_wait"]),
            "smooth_high_old_wait": _mean(["d2", "smooth_tertiles", "high", "old_wait"]),
            "smooth_low_new_wait": _mean(["d2", "smooth_tertiles", "low", "new_wait"]),
            "smooth_high_new_wait": _mean(["d2", "smooth_tertiles", "high", "new_wait"]),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--window", type=int, default=500)
    parser.add_argument("--step", type=int, default=24)
    parser.add_argument("--folds", type=int, default=3)
    parser.add_argument("--out", default=str(ROOT / "data/d5_d6_d2_offline_validation.json"))
    args = parser.parse_args()

    detail: dict[str, dict] = {}
    folds: list[dict] = []
    for name in DEFAULT_CSVS:
        path = DATA_DIR / name
        if not path.exists():
            continue
        prices = load_closes(path)
        detail[name] = {}
        for fold in range(args.folds):
            lo = fold * len(prices) // args.folds
            hi = (fold + 1) * len(prices) // args.folds
            seg = prices[lo:hi]
            if len(seg) < args.window + args.step * 5:
                continue
            res = run_fold(seg, args.window, args.step)
            detail[name][f"fold{fold + 1}"] = res
            folds.append(res)

    report = {
        "config": {"window": args.window, "step": args.step, "folds": args.folds},
        "datasets": list(detail),
        "aggregate": aggregate(folds) if folds else {},
        "detail": detail,
        "notes": [
            "D5 的 side score 用技术/基本面/宏观三维代理，保留生产年化量纲；z-score 为时序列内标准化。",
            "D6 的 resistance 由 (1 - |drift|/vol) 构造，用于复现 min_res 饱和区间；logistic 前 60 个 origin 训练。",
            "D2 的 R_smooth/R_reflexivity 直接调用生产 ResistanceVector。",
        ],
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    agg = report["aggregate"]
    print(json.dumps(agg, ensure_ascii=False, indent=2))
    print(f"\n[saved] {out}")


if __name__ == "__main__":
    main()
