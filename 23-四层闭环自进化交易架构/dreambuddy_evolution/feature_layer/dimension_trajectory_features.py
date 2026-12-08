"""WP-F2 维度轨迹特征管线（只读、PIT 因果、缺失显式 NaN）。

对单个维度 k 计算冻结 Catalog（docs/dimension_feature_catalog.v0.1.json）
定义的 8 族特征：lvl / vel / acc / curv / agree / disp / ta / trj。

红线（不可违反）：
- 只用过去：全部算子因果（trailing/expanding），无 shift(-k)、无居中滤波；
- 缺失 → NaN，不填 0、不插值、不跨类 donor；
- acc/curv 只算一次（属 R.instability 语义），本模块只暴露值、不二次计权；
- 只读：不训练、不写生产表；trj_bayes 为有监督 challenger，本轮不实现。
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np

from ..core.dimension_mapping import EIGHT_DIMS
from . import operators as OP
from . import panel_source as PS
from . import registry as R

DAY = 86400.0
RZ_WINDOW = 60
RZ_MIN = 20
MAX_AGE_DAYS = 60.0
HALFLIFE_DAYS = 14.0
MONTHLY_DIMS = frozenset({"C4"})
MONTHLY_MAX_AGE_DAYS = 45.0

# 展开后的特征名（每维同构一套）。trj_bayes 为有监督 challenger，本轮不实现。
FEATURE_NAMES: tuple[str, ...] = (
    "lvl_rz",
    "lvl_pct",
    "vel_1d",
    "vel_7d",
    "vel_14d",
    "vel_slope_7",
    "vel_slope_14",
    "acc_1d",
    "acc_7d",
    "curv",
    "agree",
    "disp",
    "ta_ema_slope_12",
    "ta_ema_slope_26",
    "ta_rsi_14",
    "ta_macd",
    "ta_macd_signal",
    "ta_macd_hist",
    "ta_bb_width_20",
    "trj_equal",
    "trj_pca1",
    "trj_entropy",
)
DEFERRED_FEATURES: frozenset[str] = frozenset({"trj_bayes"})


@dataclass
class DimensionFeatures:
    """单个维度的轨迹特征块（时间轴 + 各特征序列）。"""

    dimension: str
    frequency: str
    timestamps: np.ndarray
    features: dict[str, np.ndarray] = field(default_factory=dict)
    n_factors: int = 0

    def nonnull_counts(self) -> dict[str, int]:
        return {k: int(np.sum(~np.isnan(v))) for k, v in self.features.items()}


# --------------------------------------------------------------------------- #
# 因果基础算子
# --------------------------------------------------------------------------- #
def _day_end_grid(ts_all: np.ndarray) -> np.ndarray:
    lo = int(np.min(ts_all))
    hi = int(np.max(ts_all))
    start = (lo // int(DAY)) * int(DAY) + int(DAY) - 1
    end = (hi // int(DAY)) * int(DAY) + int(DAY) - 1
    return np.arange(start, end + int(DAY), int(DAY), dtype=np.int64)


def _month_end_ts(year: int, month: int) -> int:
    last_day = calendar.monthrange(year, month)[1]
    return int(datetime(year, month, last_day, 23, 59, 59, tzinfo=timezone.utc).timestamp())


def _month_end_grid(ts_all: np.ndarray) -> np.ndarray:
    d_lo = datetime.fromtimestamp(int(np.min(ts_all)), tz=timezone.utc)
    d_hi = datetime.fromtimestamp(int(np.max(ts_all)), tz=timezone.utc)
    pts: list[int] = []
    y, m = d_lo.year, d_lo.month
    while (y, m) <= (d_hi.year, d_hi.month):
        pts.append(_month_end_ts(y, m))
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return np.array(pts, dtype=np.int64)


def _asof_align(grid, ts, z, polarity, max_age_days):
    out = np.full(grid.shape, np.nan)
    if ts.size == 0:
        return out
    order = np.argsort(ts)
    ts_s, z_s = ts[order], z[order]
    valid = ~np.isnan(z_s)
    ts_v, z_v = ts_s[valid], z_s[valid]
    if ts_v.size == 0:
        return out
    idx = np.searchsorted(ts_v, grid, side="right") - 1
    ok = idx >= 0
    if not np.any(ok):
        return out
    idx_c = np.clip(idx, 0, None)
    vals = np.full(grid.shape, np.nan)
    vals[ok] = z_v[idx_c[ok]]
    age = np.full(grid.shape, np.nan)
    age[ok] = (grid[ok] - ts_v[idx_c[ok]]) / DAY
    fresh = 0.5 ** (age / HALFLIFE_DAYS)
    return np.where(age <= max_age_days, vals * fresh * polarity, np.nan)


def _shift(x: np.ndarray, k: int) -> np.ndarray:
    out = np.full(x.shape, np.nan)
    if k == 0:
        return x.copy()
    if x.size > k:
        out[k:] = x[:-k]
    return out


def _diff(x: np.ndarray, k: int = 1) -> np.ndarray:
    return x - _shift(x, k)


def _trailing_ols_slope(x: np.ndarray, window: int, min_samples: int) -> np.ndarray:
    out = np.full(x.shape, np.nan)
    for t in range(x.size):
        lo = max(0, t - window + 1)
        seg = x[lo : t + 1]
        valid = np.isfinite(seg)
        if int(valid.sum()) < min_samples:
            continue
        yv = seg[valid]
        xv = np.arange(lo, t + 1, dtype=float)[valid]
        xm, ym = xv.mean(), yv.mean()
        denom = float(np.sum((xv - xm) ** 2))
        if denom > 0:
            out[t] = float(np.sum((xv - xm) * (yv - ym)) / denom)
    return out


def _rsi_wilder(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(x.shape, np.nan)
    d = _diff(x, 1)
    gain = np.where(d > 0, d, 0.0)
    loss = np.where(d < 0, -d, 0.0)
    avg_g = avg_l = 0.0
    count = 0
    for t in range(x.size):
        if (
            not np.isfinite(d[t])
            or not np.isfinite(x[t])
            or not np.isfinite(x[t - 1] if t else np.nan)
        ):
            count = 0
            continue
        count += 1
        if count <= n:
            avg_g = (avg_g * (count - 1) + gain[t]) / count
            avg_l = (avg_l * (count - 1) + loss[t]) / count
        else:
            avg_g = (avg_g * (n - 1) + gain[t]) / n
            avg_l = (avg_l * (n - 1) + loss[t]) / n
        if count >= n:
            if avg_l == 0.0:
                out[t] = 100.0
            else:
                rs = avg_g / avg_l
                out[t] = 100.0 - 100.0 / (1.0 + rs)
    return out


def _bb_width(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(x.shape, np.nan)
    for t in range(x.size):
        lo = max(0, t - n + 1)
        seg = x[lo : t + 1]
        seg = seg[np.isfinite(seg)]
        if seg.size < n:
            continue
        mu = float(np.mean(seg))
        sd = float(np.std(seg))
        if mu != 0:
            out[t] = sd / abs(mu)
    return out


def _rolling_pca1(mat: np.ndarray, d: np.ndarray, window: int, min_samples: int) -> np.ndarray:
    out = np.full(d.shape, np.nan)
    ncol = mat.shape[1]
    if ncol < 2:
        return out
    for t in range(d.shape[0]):
        lo = max(0, t - window + 1)
        seg = mat[lo : t + 1]
        full = seg[np.all(np.isfinite(seg), axis=1)]
        if full.shape[0] < min_samples:
            continue
        row = mat[t]
        if not np.all(np.isfinite(row)):
            continue
        sd = full.std(axis=0)
        sd[sd == 0] = 1.0
        z = (full - full.mean(axis=0)) / sd
        cov = np.cov(z, rowvar=False)
        vals, vecs = np.linalg.eigh(cov)
        comp = vecs[:, int(np.argmax(vals))]
        if float(np.sum(comp)) < 0:
            comp = -comp
        out[t] = float(np.dot((row - full.mean(axis=0)) / sd, comp))
    return out


def _entropy_weighted(mat: np.ndarray, window: int, min_samples: int) -> np.ndarray:
    """CRITIC 客观赋权（无监督、因果）：w_j = std_j * Σ_k(1-corr_jk)。"""
    out = np.full(mat.shape[0], np.nan)
    ncol = mat.shape[1]
    if ncol < 2:
        return out
    for t in range(mat.shape[0]):
        lo = max(0, t - window + 1)
        seg = mat[lo : t + 1]
        full = seg[np.all(np.isfinite(seg), axis=1)]
        if full.shape[0] < min_samples:
            continue
        sd = full.std(axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            corr = np.corrcoef(full, rowvar=False)
        corr = np.nan_to_num(corr, nan=0.0)
        conflict = np.sum(1.0 - corr, axis=0)
        w = sd * conflict
        w = np.clip(w, 0.0, None)
        s = w.sum()
        if s <= 0:
            continue
        w = w / s
        row = mat[t]
        avail = np.isfinite(row)
        if not np.any(avail):
            continue
        ww = w[avail]
        if ww.sum() <= 0:
            continue
        out[t] = float(np.dot(row[avail], ww / ww.sum()))
    return out


# --------------------------------------------------------------------------- #
# 维度特征构建
# --------------------------------------------------------------------------- #
def _factor_map(dimension: str) -> dict[tuple[str, str], str]:
    factors: dict[tuple[str, str], str] = {}
    for fd in R.list_definitions(dimension=dimension):
        sub = fd.input_schema.get("panel_sub_category")
        metric = fd.input_schema.get("panel_metric_name")
        if not sub or not metric:
            continue
        factors.setdefault((sub, metric), fd.input_schema.get("factor_name", fd.metric_name))
    return factors


def build_dimension_features(
    panel_db,
    dimension: str,
    *,
    as_of: Optional[int] = None,
    polarity: float = 1.0,
    max_age_days: Optional[float] = None,
) -> DimensionFeatures:
    """读取面板库，计算某维度的全部轨迹特征（只读、PIT 因果）。"""
    monthly = dimension in MONTHLY_DIMS
    freq = "1m_eom" if monthly else "1d_eod"
    factors = _factor_map(dimension)
    if not factors:
        return DimensionFeatures(dimension, freq, np.empty(0, dtype=np.int64), {}, 0)

    aligned: list[tuple[np.ndarray, np.ndarray]] = []
    all_ts: list[np.ndarray] = []
    for (sub, metric), _fname in factors.items():
        try:
            raw = PS.load_metric_series(panel_db, sub, metric)
        except Exception:  # noqa: BLE001
            continue
        ts, vals = raw.timestamps, raw.values
        if ts.size >= RZ_MIN:
            z = OP.robust_z_causal(vals, RZ_WINDOW, RZ_MIN)[0]
        else:
            z = np.full(vals.shape, np.nan)
        aligned.append((ts, z))
        all_ts.append(ts)
    if not all_ts:
        return DimensionFeatures(dimension, freq, np.empty(0, dtype=np.int64), {}, len(factors))

    ts_concat = np.concatenate(all_ts)
    grid = _month_end_grid(ts_concat) if monthly else _day_end_grid(ts_concat)
    if as_of is not None:
        grid = grid[grid <= int(as_of)]
    if grid.size == 0:
        return DimensionFeatures(dimension, freq, np.empty(0, dtype=np.int64), {}, len(factors))

    max_age = MONTHLY_MAX_AGE_DAYS if monthly else (max_age_days or MAX_AGE_DAYS)
    mat = np.column_stack([_asof_align(grid, ts, z, polarity, max_age) for ts, z in aligned])

    with np.errstate(invalid="ignore"):
        d = np.nanmean(mat, axis=1) if mat.size else np.full(grid.size, np.nan)
        n_contrib = np.sum(np.isfinite(mat), axis=1)
        disp = np.where(n_contrib >= 2, np.nanstd(mat, axis=1), np.nan)
    sum_abs = np.nansum(np.abs(mat), axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        agree = np.where(sum_abs > 0, np.abs(np.nansum(mat, axis=1)) / sum_abs, np.nan)

    vel1 = _diff(d, 1)
    vel7 = _diff(d, 7)
    vel14 = _diff(d, 14)
    acc1 = _diff(vel1, 1)
    acc7 = _diff(vel1, 7)
    with np.errstate(invalid="ignore", divide="ignore"):
        curv = np.abs(acc1) / np.power(1.0 + vel1 * vel1, 1.5)

    ema12 = OP.ema_causal(d, 12, 12)
    ema26 = OP.ema_causal(d, 26, 26)
    macd = ema12 - ema26
    macd_sig = OP.ema_causal(macd, 9, 9)

    features: dict[str, np.ndarray] = {
        "lvl_rz": OP.robust_z_causal(d, RZ_WINDOW, RZ_MIN)[0],
        "lvl_pct": OP.percentile_causal(d, RZ_WINDOW, RZ_MIN),
        "vel_1d": vel1,
        "vel_7d": vel7,
        "vel_14d": vel14,
        "vel_slope_7": _trailing_ols_slope(d, 7, 3),
        "vel_slope_14": _trailing_ols_slope(d, 14, 7),
        "acc_1d": acc1,
        "acc_7d": acc7,
        "curv": curv,
        "agree": agree,
        "disp": disp,
        "ta_ema_slope_12": _diff(ema12, 1),
        "ta_ema_slope_26": _diff(ema26, 1),
        "ta_rsi_14": _rsi_wilder(d, 14),
        "ta_macd": macd,
        "ta_macd_signal": macd_sig,
        "ta_macd_hist": macd - macd_sig,
        "ta_bb_width_20": _bb_width(d, 20),
        "trj_equal": d,
        "trj_pca1": _rolling_pca1(mat, d, 60, RZ_MIN),
        "trj_entropy": _entropy_weighted(mat, 60, RZ_MIN),
    }
    return DimensionFeatures(dimension, freq, grid, features, len(factors))


def build_all(panel_db, *, as_of: Optional[int] = None) -> dict[str, DimensionFeatures]:
    """对八维逐维构建特征块。"""
    return {dim: build_dimension_features(panel_db, dim, as_of=as_of) for dim in EIGHT_DIMS}


def _main() -> int:  # pragma: no cover - 手工只读运行
    import argparse
    import json

    ap = argparse.ArgumentParser(description="WP-F2 维度轨迹特征（只读）")
    ap.add_argument("--db", default=None, help="面板库路径，默认 data/factor_panel_v1.db")
    ap.add_argument("--as-of", type=int, default=None, help="截止 unix 秒（PIT）")
    ap.add_argument("--dim", default=None, help="仅某维度，如 C8")
    args = ap.parse_args()

    db = Path(args.db) if args.db else PS.panel_db_path()
    dims = [args.dim] if args.dim else list(EIGHT_DIMS)
    out = {}
    for dim in dims:
        df = build_dimension_features(db, dim, as_of=args.as_of)
        out[dim] = {
            "frequency": df.frequency,
            "n_points": int(df.timestamps.size),
            "n_factors": df.n_factors,
            "nonnull": df.nonnull_counts(),
        }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main())
