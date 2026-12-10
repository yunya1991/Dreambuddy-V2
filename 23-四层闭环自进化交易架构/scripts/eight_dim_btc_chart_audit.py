#!/usr/bin/env python3
"""八维图表审计 + 与 BTC 的相关性/前瞻性实证（只读，不写库、不改前端）。

三问：
  1) 图表化是否正确（与线上同源：直接调用 build_eight_dim_payload 取 raw/dev/pct）；
  2) 数据处理方法是否科学（频率、窗口、因果性、口径一致性，静态审计 + 频率诊断）；
  3) 各维度因子对 BTC 是否具有相关性/预测前瞻性（传统金融方法实证）。

实证口径（预注册，本脚本内冻结）：
  - 决策日历：统一到 23:59:59 UTC EOD；BTC 价格点按 UTC 日映射到同日 EOD 标签。
  - 前瞻收益：从**下一价格点**（次日 EOD 标签对应的收盘）起算，禁止同日未来收益重叠。
  - 变换：raw 水平值 / dev（稳健 z 偏离）/ pct（滚动 60 观测分位）/ d_raw（日差分）。
  - 前瞻 IC：Spearman(x_t, r_{t→t+h})，h ∈ {1,3,7,14}；block bootstrap(20d,1000) 单侧 p；
    BH-FDR 家族 = 全部因子 × dev/d_raw × 4 horizons。
  - 反向因果：lead-lag k ∈ [-3,+3]，IC_k = Spearman(dev_{t-k}, r_{t+1})，k>0 为因子领先。
  - 经济意义：dev 五分位组合未来 1d 收益 Q5-Q1 spread 与单调性。
  - 稳健性：前后半样本 IC 符号一致性；ADF 平稳性（raw/dev）。
  - 完整时序：审计显式读取完整因子序列（limit=None），不受前端 730 点分页影响。
  - PIT：pit_unsafe 因子只做展示性统计，不进入前瞻实证（IC/lead-lag/五分位全部跳过）。

用法：python scripts/eight_dim_btc_chart_audit.py [--db DAL_DB] [--panel-db PANEL_DB]
      [--baseline BASELINE_DIR] [--out OUT_DIR]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import sqlite3
import sys
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
PANEL_DB = ROOT / "data" / "factor_panel_v1.db"
BASELINE_DIR = ROOT / "reports" / "20261209_eight_dim_btc_audit"
OUT = ROOT / "reports" / "20261210_eight_dim_btc_audit_post_r4"
WP26_PATH = ROOT / "scripts" / "wp26_conditional_baseline_readonly.py"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dreambuddy_evolution.feature_layer.projection import build_eight_dim_payload  # noqa: E402

spec = importlib.util.spec_from_file_location("wp26_conditional_baseline_readonly", WP26_PATH)
wp26 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wp26)

HORIZONS = (1, 3, 7, 14)
LAGS = (-3, -2, -1, 0, 1, 2, 3)
BOOT, BLOCK, SEED = 1000, 20, 42
MIN_N = 120


# ---------------------------------------------------------------- 数据对齐
EOD_OFFSET = 86399  # 23:59:59 UTC


def btc_calendar(con) -> tuple[list[int], dict[int, float]]:
    """决策日历统一到 23:59:59 UTC；BTC 价格点按 UTC 日映射到同日 EOD 标签。

    同一天多个价格点时取最后一条（通常是 16:00 UTC）；标签只作对齐，不宣称 23:59 实时可见。
    """
    px = wp26.load_price(con, "BTC")
    day_close: dict[int, float] = {}
    for t in sorted(px):
        day_close[int(t) // 86400] = float(px[t])
    cal = [day * 86400 + EOD_OFFSET for day in sorted(day_close)]
    return cal, day_close


def forward_returns(day_close: dict[int, float], cal: list[int], h: int) -> np.ndarray:
    """前瞻收益从**下一价格点**起算：base=次日收盘，target=再往后 h 个交易日。"""
    out = np.full(len(cal), np.nan)
    for i, t in enumerate(cal):
        day = int(t) // 86400 + 1  # 下一价格点，避免与 EOD 决策点同日重叠
        c0 = day_close.get(day)
        c1 = day_close.get(day + h)
        if c0 and c1 and c0 > 0 and c1 > 0:
            out[i] = math.log(c1 / c0)
    return out


def align_asof(series: list[dict], key: str, cal: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """as-of 对齐到决策日历；返回 (值, 数据年龄/天)。缺失 NaN，不用未来点。"""
    ts = np.array([p["t"] for p in series], dtype=np.int64)
    vals = np.array([p[key] if p[key] is not None else np.nan for p in series], dtype=float)
    out = np.full(len(cal), np.nan)
    age = np.full(len(cal), np.nan)
    if ts.size == 0:
        return out, age
    for i, t in enumerate(cal):
        j = int(np.searchsorted(ts, t, side="right")) - 1
        if j < 0:
            continue
        assert int(ts[j]) <= t, "as-of alignment must never use a future feature point"
        out[i] = vals[j]
        age[i] = (t - int(ts[j])) / 86400.0
    return out, age


# ---------------------------------------------------------------- 统计
def _ic(x: np.ndarray, y: np.ndarray) -> tuple[float | None, int]:
    mask = np.isfinite(x) & np.isfinite(y)
    n = int(mask.sum())
    if n < 30:
        return None, n
    if np.nanstd(x[mask]) == 0 or np.nanstd(y[mask]) == 0:
        return None, n
    rho = spearmanr(x[mask], y[mask]).statistic
    return (round(float(rho), 4) if np.isfinite(rho) else None), n


def ic_bootstrap_p(x: np.ndarray, y: np.ndarray, seed: int = SEED) -> float | None:
    """单侧 p = P(bootstrap IC <= 0)，H0: IC <= 0（无正向前瞻相关）。"""
    mask = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[mask], y[mask]
    n = len(xs)
    if n < MIN_N:
        return None
    rng = random.Random(seed)
    cnt = 0
    for _ in range(BOOT):
        idx: list[int] = []
        while len(idx) < n:
            start = rng.randrange(n)
            idx.extend(((start + k) % n) for k in range(BLOCK))
        idx = idx[:n]
        rho = spearmanr(xs[idx], ys[idx]).statistic
        if np.isfinite(rho) and rho <= 0:
            cnt += 1
    return round(cnt / BOOT, 4)


def bh_fdr(pvals: list[float | None]) -> list[float | None]:
    idx = [i for i, p in enumerate(pvals) if p is not None]
    q: list[float | None] = [None] * len(pvals)
    if not idx:
        return q
    order = sorted(idx, key=lambda i: pvals[i])
    m = len(order)
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, pvals[i] * m / rank)
        q[i] = round(min(1.0, running), 4)
    return q


def adf_p(x: np.ndarray) -> float | None:
    mask = np.isfinite(x)
    xs = x[mask]
    if len(xs) < 100 or np.nanstd(xs) == 0:
        return None
    try:
        from statsmodels.tsa.stattools import adfuller

        return round(float(adfuller(xs, autolag="AIC")[1]), 4)
    except Exception:
        return None


def quintile_spread(x: np.ndarray, y: np.ndarray) -> dict:
    mask = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[mask], y[mask]
    if len(xs) < MIN_N:
        return {}
    qs = np.quantile(xs, [0.2, 0.4, 0.6, 0.8])
    bucket = np.digitize(xs, qs)
    means = [float(np.mean(ys[bucket == b])) if np.any(bucket == b) else np.nan for b in range(5)]
    mono = sum(
        1
        for a, b in zip(means, means[1:], strict=False)
        if np.isfinite(a) and np.isfinite(b) and b > a
    )
    return {
        "q_means_bp": [round(m * 1e4, 2) if np.isfinite(m) else None for m in means],
        "q5_q1_bp": (
            round((means[4] - means[0]) * 1e4, 2)
            if np.isfinite(means[4]) and np.isfinite(means[0])
            else None
        ),
        "monotonic_steps": mono,
    }


def split_half_sign(x: np.ndarray, y: np.ndarray) -> str:
    mask = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[mask], y[mask]
    if len(xs) < MIN_N:
        return "NA"
    mid = len(xs) // 2
    a = spearmanr(xs[:mid], ys[:mid]).statistic
    b = spearmanr(xs[mid:], ys[mid:]).statistic
    if not (np.isfinite(a) and np.isfinite(b)):
        return "NA"
    if a > 0 and b > 0:
        return "++"
    if a < 0 and b < 0:
        return "--"
    return "+-" if a >= 0 else "-+"


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    ap.add_argument("--panel-db", default=str(PANEL_DB))
    ap.add_argument("--baseline", default=str(BASELINE_DIR))
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    # 审计读取完整序列（limit=None），不受前端 730 点分页影响。
    payload = build_eight_dim_payload(Path(args.panel_db), limit=None)
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    cal, day_close = btc_calendar(con)
    fwd = {h: forward_returns(day_close, cal, h) for h in HORIZONS}

    factors = []
    p_family: list[float | None] = []
    p_index: list[tuple[int, str, int]] = []
    for dim in payload["dimensions"]:
        for f in dim["factors"]:
            if f["status"] != "available" or not f["series"]:
                factors.append(
                    {
                        "dimension": dim["dimension"],
                        "factor": f["factor_name"],
                        "status": f["status"],
                        "reason": f.get("unavailable_reason"),
                    }
                )
                continue
            series = f["series"]
            ts = np.array([p["t"] for p in series], dtype=np.int64)
            dt_h = float(np.median(np.diff(ts)) / 3600.0) if len(ts) > 1 else None
            raw, age = align_asof(series, "raw", cal)
            dev, _ = align_asof(series, "dev", cal)
            pct, _ = align_asof(series, "pct", cal)
            d_raw = np.concatenate([[np.nan], np.diff(raw)])

            entry = {
                "dimension": dim["dimension"],
                "factor": f["factor_name"],
                "status": "available",
                "n_points": len(series),
                "n_decision_obs": int(np.isfinite(raw).sum()),
                "median_dt_hours": round(dt_h, 3) if dt_h else None,
                "median_age_days_at_decision": (
                    round(float(np.nanmedian(age)), 3) if np.isfinite(age).any() else None
                ),
                "pit_unsafe": bool(f.get("pit_unsafe")),
                "value_validation_status": f.get("value_validation_status"),
                "adf_p_raw": adf_p(raw),
                "adf_p_dev": adf_p(dev),
                "ic": {},
                "lead_lag": {},
                "quintile_dev_h1": {},
            }
            if entry["pit_unsafe"]:
                # PIT 不安全因子只展示，不进入前瞻实证。
                entry["forward_empirical"] = "skipped_pit_unsafe"
                factors.append(entry)
                continue
            entry["quintile_dev_h1"] = quintile_spread(dev, fwd[1])
            for name, x in (("raw", raw), ("dev", dev), ("pct", pct), ("d_raw", d_raw)):
                entry["ic"][name] = {}
                for h in HORIZONS:
                    if name in ("raw", "pct") and h != 1:
                        continue
                    rho, n = _ic(x, fwd[h])
                    rec = {"ic": rho, "n": n}
                    if name in ("dev", "d_raw"):
                        p = ic_bootstrap_p(x, fwd[h])
                        rec["p"] = p
                        rec["split_half"] = split_half_sign(x, fwd[h])
                        p_family.append(p)
                        p_index.append((len(factors), name, h))
                    entry["ic"][name][str(h)] = rec
            for k in LAGS:
                shifted = (
                    np.concatenate([np.full(k, np.nan), dev[:-k]])
                    if k > 0
                    else (np.concatenate([dev[-k:], np.full(-k, np.nan)]) if k < 0 else dev)
                )
                rho, _ = _ic(shifted, fwd[1])
                entry["lead_lag"][str(k)] = rho
            best_k = max(
                (k for k in LAGS if entry["lead_lag"][str(k)] is not None),
                key=lambda k: abs(entry["lead_lag"][str(k)]),
                default=None,
            )
            entry["lead_lag_best_k"] = best_k
            factors.append(entry)

    q_family = bh_fdr(p_family)
    for (fi, name, h), q in zip(p_index, q_family, strict=True):
        factors[fi]["ic"][name][str(h)]["bh_q"] = q

    result = {
        "as_of": payload["as_of"],
        "asset": "BTC",
        "n_decision_days": len(cal),
        "protocol": {
            "calendar": "23:59:59 UTC EOD",
            "forward_return_origin": "next_price_point",
            "series_read": "full (limit=None)",
            "pit_unsafe_policy": "display_only_skip_forward_empirical",
            "horizons": list(HORIZONS),
            "bootstrap": {"n": BOOT, "block": BLOCK, "seed": SEED},
            "fdr_family": "all factors × dev/d_raw × 4 horizons",
            "lags": list(LAGS),
        },
        "factors": factors,
    }
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    comparison = write_comparison(result, Path(args.baseline), out_dir)
    write_markdown(result, comparison, out_dir)
    print(f"AUDIT_DONE factors={len(factors)} days={len(cal)} out={out_dir}")
    return 0


def _get(rec: dict, *path, default=None):
    cur = rec
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur


def write_comparison(result: dict, baseline_dir: Path, out_dir: Path) -> dict:
    """修复前后对照：只输出差异，IC 变化仅作研究记录。"""
    baseline_path = baseline_dir / "results.json"
    comparison = {
        "baseline_dir": str(baseline_dir),
        "baseline_found": baseline_path.exists(),
        "note": "IC 变化仅作研究记录，不作为口径正确性、上线或新假设依据。",
        "rows": [],
    }
    if not baseline_path.exists():
        (out_dir / "compare.json").write_text(
            json.dumps(comparison, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        return comparison
    base = json.loads(baseline_path.read_text(encoding="utf-8"))
    bmap = {(f["dimension"], f["factor"]): f for f in base.get("factors", [])}
    rows = []
    for f in result["factors"]:
        key = (f["dimension"], f["factor"])
        b = bmap.get(key)
        if b is None or f.get("status") != "available" or b.get("status") != "available":
            continue
        rows.append(
            {
                "dimension": f["dimension"],
                "factor": f["factor"],
                "pit_unsafe": f.get("pit_unsafe", False),
                "n_before": _get(b, "n_points"),
                "n_after": _get(f, "n_points"),
                "ic_dev_1d_before": _get(b, "ic", "dev", "1", "ic"),
                "ic_dev_1d_after": _get(f, "ic", "dev", "1", "ic"),
                "q_dev_1d_before": _get(b, "ic", "dev", "1", "bh_q"),
                "q_dev_1d_after": _get(f, "ic", "dev", "1", "bh_q"),
            }
        )
    comparison.update(
        {
            "baseline_as_of": base.get("as_of"),
            "post_as_of": result.get("as_of"),
            "rows": rows,
        }
    )
    (out_dir / "compare.json").write_text(
        json.dumps(comparison, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return comparison


def _fmt(v, digits: int = 4) -> str:
    return "—" if v is None else f"{v:.{digits}f}"


def _le(value, threshold: float) -> bool:
    return value is not None and value <= threshold


def write_markdown(result: dict, comparison: dict, out_dir: Path) -> None:
    """G0-G3 验收包：数据口径 / 统计有效 / 图表诚实 / 实证复核 + 截图人工确认说明。"""
    factors = result["factors"]
    available = [f for f in factors if f.get("status") == "available"]
    pit_unsafe = [f for f in available if f.get("pit_unsafe")]
    tested = [f for f in available if f.get("forward_empirical") != "skipped_pit_unsafe"]
    significant = [
        f
        for f in tested
        if _le(_get(f, "ic", "dev", "1", "bh_q"), 0.10)
        and (_get(f, "ic", "dev", "1", "ic") or 0) > 0
    ]
    reverse_sign = [f for f in tested if (_get(f, "ic", "dev", "1", "ic") or 0) < 0]
    lines = [
        "# 八维图表 post-R4 确定性链路复核（BTC）",
        "",
        f"- 生成时间口径：as_of={result['as_of']}；决策日历 23:59:59 UTC EOD；"
        f"前瞻收益从下一价格点起算；序列完整读取（limit=None）",
        f"- 样本：BTC 日频决策点 {result['n_decision_days']} 天；因子 {len(factors)} 个"
        f"（available {len(available)} / pit_unsafe 展示 {len(pit_unsafe)}）",
        "- 复现：`python scripts/eight_dim_btc_chart_audit.py`；明细 `results.json` / `compare.json`",
        "",
        "## G0 数据口径",
        "",
        "- 决策日历统一 23:59:59 UTC；价格点按 UTC 日映射到同日 EOD 标签，不伪造成 23:59 实时可见。",
        "- 审计显式读取完整因子序列，不受前端 730 点分页影响。",
        f"- pit_unsafe 因子仅展示、不进入前瞻实证：{', '.join(f['factor'] for f in pit_unsafe) or '无'}。",
        "",
        "## G1 统计有效",
        "",
        f"- 进入前瞻实证的因子 {len(tested)} 个；有效观测分母为真实决策日（n_decision_obs），不补值。",
        f"- BH-FDR 家族与 block bootstrap 参数沿用冻结协议：BOOT={BOOT} / BLOCK={BLOCK} / SEED={SEED}。",
        "- 同期/反向结果一并公开，不筛选显著项。",
        "",
        "## G2 图表诚实",
        "",
        "- R2 全量负结果未复活：前端主图仅在 `state_validated/forward_validated_historical` 时使用技术化序列，",
        "  其余默认 raw 并灰显说明；单位不同阻断跨因子同轴叠加；stale/退化/未验证徽标常驻。",
        "- 无真实 OHLC，全部使用 Line，不伪造蜡烛图。组件测试与 tsc/eslint/build 已通过。",
        "- 截图验收：八维页需登录态，未能自动截图；需人工在浏览器确认主副图联动、灰显与分页按钮（见下方待办）。",
        "",
        "## G3 实证复核",
        "",
        f"- dev@1d 正向且 q<=0.10 的因子：{len(significant)} 个"
        f"{'（' + ', '.join(f['factor'] for f in significant) + '）' if significant else '（无）'}。",
        f"- dev@1d 与价格同向为负（反向）的因子：{len(reverse_sign)} 个，按原样公开。",
        "- IC 变化仅作研究记录，不作为口径正确性、上线或新假设依据。",
        "",
        "### 与修复前对照（dev@1d）",
        "",
        "| 维度 | 因子 | n 前→后 | IC 前→后 | BH q 前→后 |",
        "|---|---|---|---|---|",
    ]
    for row in comparison.get("rows", [])[:40]:
        lines.append(
            f"| {row['dimension']} | {row['factor']} | {row.get('n_before')}→{row.get('n_after')} "
            f"| {_fmt(row.get('ic_dev_1d_before'))}→{_fmt(row.get('ic_dev_1d_after'))} "
            f"| {_fmt(row.get('q_dev_1d_before'))}→{_fmt(row.get('q_dev_1d_after'))} |"
        )
    if not comparison.get("rows"):
        lines.append("| — | 基线缺失或无同口径可用因子 | — | — | — |")
    lines.extend(
        [
            "",
            "## 截图验收待办（人工）",
            "",
            "1. 打开八维状态页，确认主图/偏离副图/分位副图共享十字光标与缩放（Brush）。",
            "2. 确认未验证因子灰显并显示「样本不足/待验证」徽标与原因。",
            "3. 确认单位不同的因子被阻断，切换单位后可单独查看。",
            "4. 确认「加载更早序列」可用且不改变 latest/矩阵代表值。",
        ]
    )
    (out_dir / "audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
