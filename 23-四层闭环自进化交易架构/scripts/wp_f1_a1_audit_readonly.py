#!/usr/bin/env python3
"""WP-F1 A1 只读审计：逐维度运动学特征的可算性 / 聚合性 / 平稳性 / 冗余度。

对应 RESEARCH-20261208-维度特征工程-v0.1 §7（Stage 0 A1）、§10（WP-F1）。

只读边界：只读 factor_panel_v1.db(mode=ro)，不写生产库、不训练、不改生产逻辑。

口径（v0.1.1 修正，避免短跨度撑高覆盖的假阳性）：
  - 评估窗 = 以全局最大时间戳为锚、最近 min(730, 维度跨度) 天；覆盖分母 = 窗长（非维度跨度）。
  - 日末(EOD)对齐：观测日结束即对当日决策可见，符合 available_at=timestamp 保守口径。
  - 历史跨度要求 ≥ MIN_SPAN_DAYS，防止 C6/C7 这类"29 天历史"被算作可用。
  - 聚合性要求 中位贡献因子 ≥ MIN_CONTRIB，防止"单因子改名当维度轨迹"。
  - 严格 A1 = 同时满足 覆盖率/跨度/聚合性/非退化；宽松 computable 只看覆盖率+非退化。

产出：
  reports/20261208_dim_feature_a1/audit.json / audit.md
"""

from __future__ import annotations

import calendar
import json
import sqlite3
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore", category=RuntimeWarning)

ROOT = Path(__file__).resolve().parents[1]  # 23-四层闭环自进化交易架构/
sys.path.insert(0, str(ROOT))

from dreambuddy_evolution.core.dimension_mapping import EIGHT_DIMS  # noqa: E402
from dreambuddy_evolution.feature_layer import operators as OP  # noqa: E402
from dreambuddy_evolution.feature_layer import panel_source as PS  # noqa: E402
from dreambuddy_evolution.feature_layer import registry as R  # noqa: E402
from statsmodels.tsa.stattools import adfuller  # noqa: E402

DAY = 86400
RZ_WINDOW = 60
RZ_MIN = 20
HALFLIFE_DAYS = 14.0
MAX_AGE_DAYS = 60.0
MIN_ADF_N = 60
MIN_CORR_N = 30
RECENT_DAYS = 730
MIN_SPAN_DAYS = 365  # 历史跨度下限（约 1 年）
MIN_CONTRIB = 2  # 中位贡献因子下限（真聚合）
MIN_OBS_COVERAGE = 0.50  # 窗内直接观测覆盖下限（防"as-of 携带主导"的伪日频运动学）
MIN_DIM_COVERAGE = 0.80
MIN_PASS_DIMS = 5
# C4 的 fred CPI/PPI/FEDFUNDS 是原生月频；日频网格会把月频数据前向携带成伪日频运动学
# （cov_obs 仅 0.10）。这些维度按原生月频评估：月末网格 + 月频覆盖分母。
MONTHLY_DIMS = {"C4"}
MONTHLY_MAX_AGE_DAYS = 45.0  # 月频 as-of 最大陈旧（覆盖一个月观测间隔）

# 临时极性：A1 只测可算/平稳/冗余，符号不改变 |corr| 与 ADF；真极性在 WP-F0 冻结。
DEFAULT_POLARITY = 1.0

OUT_DIR = ROOT / "reports" / "20261208_dim_feature_a1"


def _global_end(panel_db: Path) -> int:
    """全局最大时间戳（过滤未来脏数据）。"""
    now = int(datetime.now(tz=timezone.utc).timestamp())
    con = sqlite3.connect(f"file:{panel_db}?mode=ro", uri=True)
    try:
        row = con.execute(
            "SELECT MAX(timestamp) FROM mm_metrics WHERE timestamp > 0 AND timestamp <= ?",
            (now + DAY,),
        ).fetchone()
    finally:
        con.close()
    return int(row[0]) if row and row[0] is not None else now


def _day_end_grid(ts_all: np.ndarray) -> np.ndarray:
    """按 UTC 日末对齐的日频网格（含当日盘中观测，符合 EOD 可用口径）。"""
    lo = int(np.min(ts_all))
    hi = int(np.max(ts_all))
    start = (lo // DAY) * DAY + DAY - 1
    end = (hi // DAY) * DAY + DAY - 1
    return np.arange(start, end + DAY, DAY, dtype=np.int64)


def _month_end_ts(year: int, month: int) -> int:
    """该月 UTC 月末（最后一天 23:59:59）的 unix 秒。"""
    last_day = calendar.monthrange(year, month)[1]
    return int(datetime(year, month, last_day, 23, 59, 59, tzinfo=timezone.utc).timestamp())


def _month_end_grid(ts_all: np.ndarray) -> np.ndarray:
    """按月末对齐的月频网格（覆盖 ts 跨度内所有月份）。"""
    d_lo = datetime.fromtimestamp(int(np.min(ts_all)), tz=timezone.utc)
    d_hi = datetime.fromtimestamp(int(np.max(ts_all)), tz=timezone.utc)
    pts: list[int] = []
    y, m = d_lo.year, d_lo.month
    while (y, m) <= (d_hi.year, d_hi.month):
        pts.append(_month_end_ts(y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return np.array(pts, dtype=np.int64)


def _asof_align(
    grid: np.ndarray,
    ts: np.ndarray,
    z: np.ndarray,
    polarity: float,
    max_age_days: float = MAX_AGE_DAYS,
) -> np.ndarray:
    """因子因果 z 按 as-of(≤t 最近观测) 对齐到网格，带时效衰减与最大陈旧限制。"""
    out = np.full(grid.shape, np.nan)
    if ts.size == 0:
        return out
    order = np.argsort(ts)
    ts_s = ts[order]
    z_s = z[order]
    valid = ~np.isnan(z_s)
    ts_v = ts_s[valid]
    z_v = z_s[valid]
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
    age[ok] = (grid[ok] - ts_v[idx_c[ok]]) / float(DAY)
    fresh = 0.5 ** (age / HALFLIFE_DAYS)
    return np.where(age <= max_age_days, vals * fresh * polarity, np.nan)


def _diff1(a: np.ndarray) -> np.ndarray:
    o = np.full(a.shape, np.nan)
    o[1:] = a[1:] - a[:-1]
    return o


def _adf(series: np.ndarray) -> dict | None:
    s = series[~np.isnan(series)]
    if s.size < MIN_ADF_N or not np.isfinite(s).all() or np.std(s) == 0:
        return None
    try:
        stat, pval = adfuller(s, autolag="AIC", regression="c", result_object=False)[:2]
    except Exception:
        return None
    return {
        "stat": round(float(stat), 4),
        "pvalue": round(float(pval), 6),
        "n": int(s.size),
        "stationary_at_5pct": bool(pval < 0.05),
    }


def _corr(a: np.ndarray, b: np.ndarray) -> float | None:
    m = (~np.isnan(a)) & (~np.isnan(b))
    if int(np.sum(m)) < MIN_CORR_N:
        return None
    x, y = a[m], b[m]
    if np.std(x) == 0 or np.std(y) == 0:
        return None
    return round(float(np.corrcoef(x, y)[0, 1]), 4)


def _fmt_date(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")


def audit_dimension(dim: str, panel_db: Path, global_end: int) -> dict:
    defs = R.list_definitions(dimension=dim)
    factors: dict[tuple[str, str], str] = {}
    for fd in defs:
        sub = fd.input_schema.get("panel_sub_category")
        metric = fd.input_schema.get("panel_metric_name")
        if not sub or not metric:
            continue
        factors.setdefault((sub, metric), fd.input_schema.get("factor_name", fd.metric_name))

    factor_rows: list[dict] = []
    aligned: list[tuple[np.ndarray, np.ndarray]] = []
    all_ts: list[np.ndarray] = []
    obs_days: set[int] = set()

    for (sub, metric), fname in factors.items():
        try:
            raw = PS.load_metric_series(panel_db, sub, metric)
        except Exception as exc:  # noqa: BLE001
            factor_rows.append(
                {
                    "factor": fname,
                    "sub_category": sub,
                    "metric": metric,
                    "raw_n": 0,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        ts, vals = raw.timestamps, raw.values
        z = (
            OP.robust_z_causal(vals, RZ_WINDOW, RZ_MIN)[0]
            if ts.size >= RZ_MIN
            else np.full(vals.shape, np.nan)
        )
        factor_rows.append(
            {
                "factor": fname,
                "sub_category": sub,
                "metric": metric,
                "raw_n": int(ts.size),
                "first": _fmt_date(ts[0]) if ts.size else None,
                "last": _fmt_date(ts[-1]) if ts.size else None,
                "z_nonnull": int(np.sum(~np.isnan(z))),
            }
        )
        if ts.size:
            all_ts.append(ts)
            obs_days.update((ts // DAY).tolist())
        aligned.append((ts, z))

    if not all_ts:
        return {
            "dimension": dim,
            "status": "unavailable",
            "reason": "no_data",
            "n_factors": len(factors),
            "factors": factor_rows,
        }

    monthly = dim in MONTHLY_DIMS
    ts_concat = np.concatenate(all_ts)
    grid = _month_end_grid(ts_concat) if monthly else _day_end_grid(ts_concat)
    max_age = MONTHLY_MAX_AGE_DAYS if monthly else MAX_AGE_DAYS
    mat = (
        np.column_stack([_asof_align(grid, ts, z, DEFAULT_POLARITY, max_age) for ts, z in aligned])
        if aligned
        else np.empty((grid.size, 0))
    )

    n_contrib = (~np.isnan(mat)).sum(axis=1).astype(int) if mat.size else np.zeros(grid.size, int)
    with np.errstate(invalid="ignore"):
        D = np.nanmean(mat, axis=1) if mat.size else np.full(grid.size, np.nan)
    sum_abs = np.nansum(np.abs(mat), axis=1) if mat.size else np.zeros(grid.size)
    with np.errstate(invalid="ignore", divide="ignore"):
        agree = np.where(sum_abs > 0, np.abs(np.nansum(mat, axis=1)) / sum_abs, np.nan)

    vel = _diff1(D)
    acc = _diff1(vel)
    with np.errstate(invalid="ignore", divide="ignore"):
        curv = np.abs(acc) / np.power(1.0 + vel * vel, 1.5)

    # ---- 评估窗：锚定 global_end，长度 min(730, 维度跨度) ----
    first_obs = int(np.min(ts_concat))
    global_day_end = (global_end // DAY) * DAY + DAY - 1
    span_days = int((global_day_end - (first_obs // DAY) * DAY) // DAY) + 1
    window_days = int(min(RECENT_DAYS, span_days))
    window_start = global_day_end - (window_days - 1) * DAY
    mask = grid >= window_start
    if int(mask.sum()) == 0:
        mask = np.ones(grid.shape, dtype=bool)

    def win(a: np.ndarray) -> np.ndarray:
        return a[mask]

    # 覆盖分母：月频维度用窗内网格点数（月数），日频维度用窗长（天数）。
    # 若月频仍除以 window_days(730)，会把 ~24 个月点误算成 cov≈0.03。
    cov_denom = int(mask.sum()) if monthly else window_days

    Dw = win(D)
    cov_asof = float(np.sum(~np.isnan(Dw)) / max(cov_denom, 1))
    Dw_valid = Dw[~np.isnan(Dw)]
    std_w = float(np.std(Dw_valid)) if Dw_valid.size >= 2 else 0.0
    med_contrib = float(np.median(win(n_contrib))) if n_contrib.size else 0.0
    # 直接观测覆盖：月频维度按月统计（窗内有观测的月份数 / 窗内月数），
    # 日频维度按日统计（窗内有观测的天数 / 窗长）。
    if monthly:
        obs_months = {
            (
                datetime.fromtimestamp(int(t), tz=timezone.utc).year,
                datetime.fromtimestamp(int(t), tz=timezone.utc).month,
            )
            for t in ts_concat
        }
        n_months_window = int(mask.sum())
        obs_in_window = sum(
            1 for (y, mo) in obs_months if window_start <= _month_end_ts(y, mo) <= global_day_end
        )
        cov_obs = obs_in_window / max(n_months_window, 1)
    else:
        obs_in_window = sum(
            1 for d in obs_days if window_start // DAY <= d <= global_day_end // DAY
        )
        cov_obs = obs_in_window / max(window_days, 1)

    features = {"lvl": D, "vel": vel, "acc": acc, "curv": curv, "agree": agree}
    feat_stats = {
        name: {
            "coverage_asof_window": round(
                float(np.sum(~np.isnan(win(arr))) / max(cov_denom, 1)), 4
            ),
            "coverage_obs_window": round(cov_obs if name == "lvl" else float("nan"), 4),
            "std_window": round(
                (
                    float(np.std(win(arr)[~np.isnan(win(arr))]))
                    if np.sum(~np.isnan(win(arr))) >= 2
                    else 0.0
                ),
                6,
            ),
            "adf": _adf(win(arr)),
            "corr_with_lvl": None if name == "lvl" else _corr(win(arr), Dw),
        }
        for name, arr in features.items()
    }

    computable = bool(cov_asof >= MIN_DIM_COVERAGE and std_w > 0)
    aggregated = bool(
        computable
        and window_days >= MIN_SPAN_DAYS
        and med_contrib >= MIN_CONTRIB
        and cov_obs >= MIN_OBS_COVERAGE
    )

    notes = []
    if window_days < MIN_SPAN_DAYS:
        notes.append(f"历史跨度仅 {window_days} 天 < {MIN_SPAN_DAYS}，不足")
    if med_contrib < MIN_CONTRIB:
        notes.append(f"中位贡献因子 {med_contrib:.1f} < {MIN_CONTRIB}，实为单因子")
    if cov_obs < MIN_OBS_COVERAGE:
        notes.append(
            f"直接观测覆盖仅 {cov_obs:.2f} < {MIN_OBS_COVERAGE}，日频运动学主要由 as-of 携带，"
            f"需按原生频率（如月频）重算，不宜当连续日频轨迹"
        )

    return {
        "dimension": dim,
        "status": "available",
        "frequency": "1m_eom" if monthly else "1d_eod",
        "span_days": span_days,
        "window_days": window_days,
        "window": {"start": _fmt_date(window_start), "end": _fmt_date(global_day_end)},
        "n_factors": len(factors),
        "median_contrib_window": med_contrib,
        "coverage_asof_window": round(cov_asof, 4),
        "coverage_obs_window": round(cov_obs, 4),
        "std_window": round(std_w, 6),
        "computable": computable,
        "aggregated": aggregated,
        "notes": notes,
        "features": feat_stats,
        "factors": factor_rows,
    }


def main() -> int:
    panel_db = PS.panel_db_path()
    if not panel_db.exists():
        print(f"[FATAL] panel db not found: {panel_db}", file=sys.stderr)
        return 2

    global_end = _global_end(panel_db)
    results = [audit_dimension(dim, panel_db, global_end) for dim in EIGHT_DIMS]

    for r in results:
        if r.get("status") == "unavailable":
            print(f"[{r['dimension']}] unavailable ({r.get('reason')})")
            continue
        print(
            f"[{r['dimension']}] span={r['span_days']:>5}d win={r['window_days']:>3}d "
            f"cov_asof={r['coverage_asof_window']:.2f} cov_obs={r['coverage_obs_window']:.2f} "
            f"contrib={r['median_contrib_window']:.1f} std={r['std_window']:.3f} "
            f"computable={r['computable']} aggregated={r['aggregated']}"
        )

    computable = [r["dimension"] for r in results if r.get("computable")]
    aggregated = [r["dimension"] for r in results if r.get("aggregated")]
    a1_pass = len(aggregated) >= MIN_PASS_DIMS

    payload = {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "panel_db": str(panel_db),
        "global_end": _fmt_date(global_end),
        "params": {
            "frequency": "1d_eod",
            "rz_window": RZ_WINDOW,
            "rz_min": RZ_MIN,
            "halflife_days": HALFLIFE_DAYS,
            "max_age_days": MAX_AGE_DAYS,
            "recent_days": RECENT_DAYS,
            "min_span_days": MIN_SPAN_DAYS,
            "min_contrib": MIN_CONTRIB,
            "min_obs_coverage": MIN_OBS_COVERAGE,
            "min_dim_coverage": MIN_DIM_COVERAGE,
            "min_pass_dims": MIN_PASS_DIMS,
            "polarity": "provisional_all_plus_1",
        },
        "a1_verdict": {
            "pass_strict": a1_pass,
            "aggregated_dims": aggregated,
            "n_aggregated": len(aggregated),
            "computable_dims": computable,
            "n_computable": len(computable),
            "required": MIN_PASS_DIMS,
        },
        "dimensions": results,
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "audit.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "audit.md").write_text(_render_md(payload), encoding="utf-8")

    print(
        f"\nA1 strict verdict: {'PASS' if a1_pass else 'FAIL'} — "
        f"aggregated {len(aggregated)}/{MIN_PASS_DIMS} {aggregated} | computable {len(computable)} {computable}"
    )
    print(f"written: {OUT_DIR / 'audit.json'}")
    print(f"written: {OUT_DIR / 'audit.md'}")
    return 0


def _render_md(payload: dict) -> str:
    v = payload["a1_verdict"]
    lines = [
        "# A1 维度运动学可算性审计（WP-F1 / Stage 0）",
        "",
        f"> 生成：{payload['generated_at']} · 面板库：`{payload['panel_db']}` · 全局截至：{payload['global_end']}",
        f"> 口径：日末对齐 · 因果 robust-z(窗{payload['params']['rz_window']}/最小{payload['params']['rz_min']}) · "
        f"as-of 最大陈旧 {payload['params']['max_age_days']}d(半衰期 {payload['params']['halflife_days']}d) · "
        f"评估窗 ≤{payload['params']['recent_days']}d",
        f"> 严格 A1 门槛：历史跨度≥{payload['params']['min_span_days']}d · 覆盖≥{payload['params']['min_dim_coverage']} · "
        f"中位贡献因子≥{payload['params']['min_contrib']} · 直接观测覆盖≥{payload['params']['min_obs_coverage']} · std>0",
        f"> 极性：{payload['params']['polarity']}（A1 只测可算/聚合/平稳/冗余，符号不影响 |corr|/ADF）",
        "",
        "## 结论",
        "",
        f"**严格 A1 {'PASS' if v['pass_strict'] else 'FAIL'}** — 聚合达标 {v['n_aggregated']}/{v['required']}："
        f"{', '.join(v['aggregated_dims']) or '无'}；可算（宽松）{v['n_computable']} 维：{', '.join(v['computable_dims']) or '无'}",
        "",
        "## 逐维概览",
        "",
        "| 维度 | 状态 | 因子 | 跨度d | 窗d | 覆盖(asof) | 覆盖(obs) | 中位贡献 | std | ADF p(lvl) | 可算 | 聚合 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in payload["dimensions"]:
        if r.get("status") == "unavailable":
            lines.append(
                f"| {r['dimension']} | unavailable | {r.get('n_factors','-')} | - | - | - | - | - | - | - | ✗ | ✗ |"
            )
            continue
        adf = r["features"]["lvl"]["adf"]
        lines.append(
            f"| {r['dimension']} | available | {r['n_factors']} | {r['span_days']} | {r['window_days']} | "
            f"{r['coverage_asof_window']:.2f} | {r['coverage_obs_window']:.2f} | {r['median_contrib_window']:.1f} | "
            f"{r['std_window']:.3f} | {adf['pvalue'] if adf else 'NA'} | "
            f"{'✓' if r['computable'] else '✗'} | {'✓' if r['aggregated'] else '✗'} |"
        )
    lines += [
        "",
        "## 运动学与水平冗余度（窗内 |corr|，越低越有增量空间）",
        "",
        "| 维度 | corr(vel,lvl) | corr(acc,lvl) | corr(curv,lvl) | corr(agree,lvl) |",
        "|---|---|---|---|---|",
    ]
    for r in payload["dimensions"]:
        if r.get("status") == "unavailable":
            continue
        fs = r["features"]

        def g(k, fs=fs):
            x = fs[k]["corr_with_lvl"]
            return f"{x:.3f}" if isinstance(x, (int, float)) else "NA"

        lines.append(f"| {r['dimension']} | {g('vel')} | {g('acc')} | {g('curv')} | {g('agree')} |")

    lines += ["", "## 阻断项与数据债（来自 notes）", ""]
    for r in payload["dimensions"]:
        if r.get("status") == "unavailable":
            lines.append(f"- **{r['dimension']}**：unavailable")
        elif r.get("notes"):
            lines.append(f"- **{r['dimension']}**：{'；'.join(r['notes'])}")

    lines += ["", "## 因子明细", ""]
    for r in payload["dimensions"]:
        if r.get("status") == "unavailable":
            continue
        lines.append(
            f"### {r['dimension']} · {r['n_factors']} 因子 · 窗 {r['window']['start']}→{r['window']['end']}"
        )
        lines.append("")
        lines.append("| 因子 | sub_category | metric | raw_n | first | last | z非空 |")
        lines.append("|---|---|---|---|---|---|---|")
        for f in r["factors"]:
            lines.append(
                f"| {f['factor']} | {f['sub_category']} | {f['metric']} | "
                f"{f['raw_n']} | {f.get('first','-')} | {f.get('last','-')} | {f.get('z_nonnull','-')} |"
            )
        lines.append("")
    lines.append(
        "> 注：C6/C7/news 历史跨度过短、C1/C2 长历史仅单因子、C4 fed 概率零值语义——均为数据债，不补造。"
    )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
