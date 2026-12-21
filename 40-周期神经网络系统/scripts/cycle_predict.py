"""周期预测引擎（cycle_predict.v1）：分布、分段、资产方向、切换节点、配置倾斜。

定义：62-周期理论研究/SPEC-63-周期预测与配置-v0.1.md（v0.3）
铁律：
- 本产物内**不出现任何日历日期**（除 phase_since / as_of_month），日期唯一出口是 cycle_forecast。
- 不外推：KM 在 e 超出支撑区间时不出残差，只报 beyond_support。
- 不发明系数：无转移概率时 tilt 一律 maintain，另出「条件视图」供人理解，不给档位。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # noqa: guard-sys-path — 同域 scripts 内导入，非跨域

import cycle_predict_core as core
import cycle_score_core as score

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REALTIME = ROOT / "cycle_realtime.json"
DEFAULT_ALLOC = ROOT / "allocation_plan.json"
DEFAULT_OUTPUT = ROOT / "cycle_predict.json"
DEFAULT_DAL = ROOT.parent / "19-数据访问层" / "data" / "dreambuddy_core.db"

IN_SAMPLE = ("2000-01", "2014-12")
ASSET_PROXY = {
    "US_EQ": ("fred", "NASDAQCOM"),
    "COMM": ("fred", "DCOILWTICO"),
    "GOLD": ("okx", "XAU"),
    "CRYPTO": None,
    "BOND": None,
    "CN_EQ": None,
    "US_SEC": None,
    "CASH": None,
}
# 板块 ETF 与龙头（2026-12-21 已回填，source=sina_us/close 或 yahoo_long/close_adj）。
# 用途：cross_section 截面排序（谁在本轮更强），不参与 tilt 档位——tilt 只认 allocation_plan 的 8 类。
SECTOR_PROXIES = ["XLK", "XLE", "XLB", "XLI", "XLV", "XLF", "XLU", "XLP", "XLY", "XLC", "COPX"]
LEADER_PROXIES = [
    "NVDA",
    "MSFT",
    "AAPL",
    "GOOGL",
    "AMZN",
    "META",
    "TSLA",
    "AVGO",
    "AMD",
    "MU",
    "ANET",
    "FCX",
    "AA",
    "NEM",
    "VST",
    "CEG",
    "LLY",
    "XOM",
    "CVX",
    "CAT",
]
GROUP_OF_LAYER = {"kitchin": "kitchin", "juglar": "juglar", "merrill": "merrill"}


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def atomic_write_json(path: Path, obj: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)


def month_index(value: str) -> int:
    y, m = value.split("-")
    return int(y) * 12 + int(m) - 1


def month_str(idx: int) -> str:
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def in_range(month: str, span: tuple[str, str]) -> bool:
    return month_index(span[0]) <= month_index(month) <= month_index(span[1])


# ── 标的序列（只读 DAL） ─────────────────────────────────────────


def load_series(dal: Path, source: str, ticker: str) -> dict[str, float]:
    """返回 {YYYY-MM: 月末收盘}。同一月多行取最后一条。"""
    if not dal.exists():
        return {}
    conn = sqlite3.connect(f"file:{dal}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "select timestamp, metric_value from mm_metrics "
            "where source in ('yahoo_long','yfinance','fred','okx','sina_us','okx_tokenized') "
            "and sub_category=? "
            "and metric_name in ('value','close_adj','close','close_usd','price') "
            "and metric_value is not null "
            "order by case metric_name when 'close_adj' then 3 when 'value' then 2 else 1 end, timestamp",
            (ticker,),
        ).fetchall()
    finally:
        conn.close()
    out: dict[str, float] = {}
    for ts, val in rows:
        if ts < 10**11:  # 秒级时间戳
            import datetime as _dt

            day = _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).strftime("%Y-%m")
        else:
            continue
        out[day] = float(val)
    return out


def forward_return(series: dict[str, float], start: str, months: int) -> float | None:
    """月末收盘到 +H 月月末收盘的 log 收益；缺端点返回 None。"""
    s = month_index(start)
    a = series.get(month_str(s))
    b = series.get(month_str(s + months))
    if a is None or b is None or a <= 0 or b <= 0:
        return None
    return math.log(b / a)


def trailing_return(series: dict[str, float], months: int) -> float | None:
    """最近月末相对 N 月前月末的 log 收益（截面排序用，不是预测）。"""
    if not series:
        return None
    last = max(series)
    a = series.get(month_str(month_index(last) - months))
    b = series.get(last)
    if a is None or b is None or a <= 0 or b <= 0:
        return None
    return math.log(b / a)


def build_cross_section(dal: Path, tickers: list[str], pool: str) -> dict:
    """板块/龙头截面排序（PLAN-64 cross_section 模式）。

    只回答「谁相对更强」，**不给方向预测**：这 31 个标的的历史起于 2001–2018，
    同相位样本远不足 5 个，硬给 pred 就是 SPEC-64 明令禁止的刻舟求剑。
    """
    items: list[dict] = []
    for tk in tickers:
        series: dict[str, float] = {}
        used = None
        for src in ("yahoo_long", "sina_us", "okx_tokenized"):
            series = load_series(dal, src, tk)
            if series:
                used = src
                break
        r3 = trailing_return(series, 3)
        r6 = trailing_return(series, 6)
        r12 = trailing_return(series, 12)
        items.append(
            {
                "ticker": tk,
                "source": used,
                "months": len(series),
                "ret_3m": None if r3 is None else round(r3, 4),
                "ret_6m": None if r6 is None else round(r6, 4),
                "ret_12m": None if r12 is None else round(r12, 4),
                "tier": "experimental" if len(series) >= 120 else "insufficient",
            }
        )
    scored = [it for it in items if it["ret_6m"] is not None]
    scored.sort(key=lambda it: it["ret_6m"], reverse=True)
    for rank, it in enumerate(scored, 1):
        it["rank"] = rank
    for it in items:
        it.setdefault("rank", None)
    items.sort(key=lambda it: (it["rank"] is None, it["rank"] or 0))
    return {
        "pool": pool,
        "method": "cross_section",
        "rank_by": "ret_6m",
        "n": len(items),
        "n_scored": len(scored),
        "items": items,
        "note": "截面排序只表示相对强弱，不构成方向预测（同相位样本不足，禁止给 pred）",
    }


# ── 五维评分（PLAN-64 V1）────────────────────────────────────────

# SPEC-64 §3.3 相位动态计权（冻结在代码里，改必须升 params_version）
DIM_WEIGHTS_BY_PHASE = {
    "active_restock": {"cycle": 0.30, "fund": 0.25, "tech": 0.15, "senti": 0.15, "macro": 0.15},
    "passive_restock": {"cycle": 0.30, "fund": 0.15, "tech": 0.20, "senti": 0.20, "macro": 0.15},
    "active_destock": {"cycle": 0.30, "fund": 0.20, "tech": 0.15, "senti": 0.20, "macro": 0.15},
    "passive_destock": {"cycle": 0.25, "fund": 0.15, "tech": 0.15, "senti": 0.20, "macro": 0.25},
}
# 维度 → (源, 标的, 是否反转)。反转=「数值越高越差」（利率、信用利差）。
FACTOR_INPUTS = {
    "fund": [("fred", "BUSINV", False), ("fred", "ISRATIO", False), ("fred", "INDPRO", False)],
    "tech": [("fred", "NASDAQCOM", False), ("fred", "DCOILWTICO", False)],
    "macro": [
        ("fred", "T10Y2Y", False),
        ("fred", "DFII10", True),
        ("fred", "WALCL", False),
        ("fred", "BAMLH0A0HYM2", True),
    ],
}


def _monthly_series(dal: Path, source: str, ticker: str) -> list[tuple[str, float]]:
    series = load_series(dal, source, ticker)
    return sorted(series.items())


def _indicator_z_history(dal: Path, source: str, ticker: str, *, momentum: bool) -> dict:
    rows = _monthly_series(dal, source, ticker)
    if len(rows) < 12:
        return {}
    months = [m for m, _ in rows]
    values = [v for _, v in rows]
    if momentum:  # 技术维度用 12 月动量，而非价格水平
        values = [
            math.log(values[i] / values[i - 12]) if i >= 12 and values[i - 12] > 0 else values[i]
            for i in range(len(values))
        ]
    z = score.rolling_robust_z(values)
    return {m: zv for m, zv in zip(months, z, strict=True) if zv is not None}


def build_dim_history(dal: Path) -> dict:
    """一次性把各维指标的历史稳健 z 算出来，供当期打分与案例检索共用。"""
    hist: dict[str, dict[str, dict[str, float]]] = {}
    for dim, items in FACTOR_INPUTS.items():
        per_ticker = {}
        for source, ticker, invert in items:
            z = _indicator_z_history(dal, source, ticker, momentum=(dim == "tech"))
            if z:
                per_ticker[ticker] = {m: (-v if invert else v) for m, v in z.items()}
        hist[dim] = per_ticker
    return hist


def dims_at(hist: dict, month: str) -> dict:
    """给定月份，合成五维分数（维内加权中位数）；周期位置维由相位角给出。"""
    out: dict[str, dict] = {}
    for dim in ("fund", "tech", "macro"):
        per_ticker = hist.get(dim) or {}
        scores = {tk: score.tanh_score(series.get(month)) for tk, series in per_ticker.items()}
        out[dim] = score.dimension_score(scores, {})
    out["senti"] = {"score": None, "coverage_ratio": 0.0}
    return out


def build_factors_now(dal: Path, realtime: dict, hist: dict | None = None) -> dict:
    """当期五维评分 + 综合分。周期位置维来自相位角（cos 映射，非拟合系数）。"""
    kitchin = realtime["layers"]["kitchin"]
    angle = kitchin.get("phase_angle_deg")
    hist = hist if hist is not None else build_dim_history(dal)
    as_of = kitchin.get("phase_since") or realtime.get("data_cutoff", "")[:7]
    dims = dims_at(hist, as_of)
    if angle is not None:
        dims["cycle"] = {
            "score": round(math.cos(math.radians(angle)), 4),
            "coverage_ratio": 1.0,
            "source": "phase_angle_deg",
        }
    else:
        dims["cycle"] = {"score": None, "coverage_ratio": 0.0}
    weights = DIM_WEIGHTS_BY_PHASE.get(kitchin.get("phase"), DIM_WEIGHTS_BY_PHASE["active_restock"])
    live = {k: v["score"] for k, v in dims.items() if v.get("score") is not None}
    wsum = sum(weights[k] for k in live)
    composite = None if not wsum else round(sum(live[k] * weights[k] for k in live) / wsum, 4)
    return {
        "as_of_month": as_of,
        "dims": dims,
        "weights_used": {k: weights[k] for k in live},
        "weights_renormalized": round(wsum, 4) < 1.0,
        "composite": composite,
        "note": "周期位置维由 phase_angle_deg 的 cos 映射；情绪维当前无 mm_metrics 序列，记 null 不插值",
    }


def calibrate_h_per_asset(cases: list[dict], *, horizon: int = 6) -> dict:
    """逐资产分折标定 h（V4）：每资产自成一组、留一法、**不截断**。

    理由（REVIEW-64 §13.3）：pooled 标定取 sim 最高的 8 个，截断本身压缩离散度 → n_eff 恒高。
    逐资产不截断后 n_eff 才反映「同一资产内案例到底有多像」。
    """
    assets = sorted({c["asset"] for c in cases})
    folds: list[dict] = []
    used_assets: list[str] = []
    for asset in assets:
        rows = [c for c in cases if c["asset"] == asset]
        if len(rows) < 4:
            continue
        used_assets.append(asset)
        for i in range(len(rows)):
            folds.append({"train": [c for j, c in enumerate(rows) if j != i], "test": rows[i]})
    if len(folds) < 6:
        return {
            "h_used": 0.35,
            "h_calibrated": False,
            "reason": "too_few_folds",
            "mode": "per_asset",
            "n_cases": len(cases),
            "folds": len(folds),
            "kernel_admissible": False,
            "variant_selected": "equal",
            "locked_reason": "too_few_folds",
            "candidates_evaluated": [],
        }
    got = score.calibrate_h(folds, top_m=None, compare_equal=True)
    got.update(
        {
            "mode": "per_asset",
            "n_cases": len(cases),
            "folds": len(folds),
            "assets": used_assets,
            "horizon_months": horizon,
            "truncation": "none",
        }
    )
    return got


# 案例库资产（V2）：必须覆盖 in_sample 2000–2014，否则该资产无案例。
# CRYPTO/CASH 在 2014 前无可比序列 → 恒 null，不得用别的东西顶替。
CASE_ASSETS = {
    "US_EQ": ("yahoo_long", "SPY"),
    "US_SEC": ("yahoo_long", "XLF"),
    "COMM": ("fred", "DCOILWTICO"),
    "GOLD": ("yahoo_long", "GLD"),
    "BOND": ("yahoo_long", "IEF"),
    "CN_EQ": ("yahoo_long", "FXI"),
    "CRYPTO": None,
    "CASH": None,
}


def rolling_sigma(series: dict[str, float], horizon: int, months: int = 60) -> float | None:
    """当期 60 期滚动的 H 月 log 收益标准差（禁止全样本，SPEC-64 §5.3）。"""
    keys = sorted(series)
    if len(keys) < horizon + 5:
        return None
    rets = []
    for i in range(len(keys) - horizon):
        a, b = series[keys[i]], series[keys[i + horizon]]
        if a > 0 and b > 0:
            rets.append(math.log(b / a))
    tail = rets[-months:]
    if len(tail) < 12:
        return None
    mean = sum(tail) / len(tail)
    return math.sqrt(sum((r - mean) ** 2 for r in tail) / (len(tail) - 1))


def _phase_sign(phase: str | None) -> int:
    return 1 if (phase or "").endswith("restock") else -1


def _seg_len(seg: dict) -> int:
    try:
        return month_index(seg["to_month"]) - month_index(seg["from_month"])
    except (KeyError, TypeError):
        return 0


def _stats(values: list[float | None]) -> dict:
    xs = [v for v in values if v is not None]
    if len(xs) < 2:
        return {"mean": None, "std": None}
    mean = sum(xs) / len(xs)
    var = sum((v - mean) ** 2 for v in xs) / (len(xs) - 1)
    return {"mean": round(mean, 4), "std": round(math.sqrt(var), 4)}


def build_case_library(
    dal: Path, realtime: dict, hist: dict, *, horizon: int = 6
) -> tuple[list[dict], dict]:
    """多资产案例库（v0.5 相似度）：四项全部有方差 + 方向符号硬排除。"""
    kitchin = realtime["layers"]["kitchin"]
    episodes, _ = kitchin_episodes(realtime)
    factors = build_factors_now(dal, realtime, hist)
    now_dims = {k: v["score"] for k, v in factors["dims"].items()}
    now_age = kitchin.get("elapsed_months")
    now_dir = factors["dims"].get("fund", {}).get("score")
    period = kitchin.get("period_est_months") if kitchin.get("period_valid", True) else None
    now_sign = _phase_sign(kitchin.get("phase"))

    cases: list[dict] = []
    missing: list[str] = []
    excluded_dir = 0
    for asset, proxy in CASE_ASSETS.items():
        if proxy is None:
            missing.append(asset)
            continue
        series = load_series(dal, proxy[0], proxy[1])
        if not series:
            missing.append(asset)
            continue
        sigma = rolling_sigma(series, horizon)
        for ep in episodes:
            start = ep["from_month"]
            if _phase_sign(ep.get("phase")) != now_sign:
                excluded_dir += 1
                continue
            ret = forward_return(series, start, horizon)
            if ret is None:
                continue
            case_dims = {k: v["score"] for k, v in dims_at(hist, start).items()}
            if all(v is None for v in case_dims.values()):
                continue
            detail = score.similarity(
                now_dims,
                case_dims,
                now_age=float(now_age) if now_age is not None else None,
                case_age=float(_seg_len(ep)),
                period_months=float(period) if period else None,
                now_dir=now_dir,
                case_dir=case_dims.get("fund"),
            )
            if detail is None:
                continue
            cases.append(
                {
                    "asset": asset,
                    "year": start[:4],
                    "month": start,
                    "sim": detail["sim"],
                    "sim_detail": detail,
                    "return": ret,
                    "sigma_h": sigma,
                    "proxy": f"{proxy[0]}:{proxy[1]}",
                }
            )
    deduped: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for case in sorted(cases, key=lambda c: c["sim"], reverse=True):
        key = (case["asset"], case["year"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(case)
    breakdown = {
        item: _stats([c["sim_detail"].get(item) for c in deduped])
        for item in ("dims", "phase_ring", "dir_strength", "cycle_gap")
    }
    variance_ok = all((v["std"] is not None and v["std"] > 0.01) for v in breakdown.values())
    return deduped, {
        "n_cases": len(deduped),
        "n_raw": len(cases),
        "assets_without_proxy": missing,
        "excluded_opposite_direction": excluded_dir,
        "horizon_months": horizon,
        "period_months": period,
        "now_age_months": now_age,
        "dedup_rule": "同年同资产只留 sim 最高",
        "sim_breakdown": breakdown,
        "sim_variance_ok": variance_ok,
    }


def build_analog_assets(
    cases: list[dict], h: float, *, horizon: int = 6, variant: str = "equal"
) -> dict:
    """逐资产类比预测 + 强度分档 + strength_adjust（SPEC-64 §5.3）。"""
    out: dict[str, dict] = {}
    for asset, proxy in CASE_ASSETS.items():
        rows = [c for c in cases if c["asset"] == asset]
        if not rows:
            out[asset] = {
                "grade_analog": 0,
                "label": "无方向",
                "reason": "no_proxy" if proxy is None else "insufficient_case",
                "n": 0,
                "n_eff": 0.0,
                "pred_equal": None,
                "pred_kernel": None,
                "pred_selected": None,
                "variant_selected": variant,
                "h_used": h,
                "w_win": None,
                "pool_equal_median": None,
                "strength_adjust": None,
                "band80": None,
                "sigma_h": None,
                "single_source": proxy is None,
            }
            continue
        pol = score.analog_predict(
            [{"sim": c["sim"], "return": c["return"]} for c in rows], h=h, variant=variant
        )
        sigma = next((c["sigma_h"] for c in rows if c.get("sigma_h")), None)
        graded = score.strength_grade(pol["pred_selected"], sigma, pol["w_win"], pol["n_eff"])
        out[asset] = {
            **pol,
            "grade_analog": graded["grade"],
            "label": graded["label"],
            "direction": graded["direction"],
            "reason": graded["reason"],
            "sigma_h": None if sigma is None else round(sigma, 6),
            "horizon_months": horizon,
            "single_source": False,
            "sample_months": sorted({c["month"] for c in rows}),
        }
    return out


# ── 段落与会话 ───────────────────────────────────────────────────


def kitchin_episodes(realtime: dict, min_months: int = 6) -> tuple[list[dict], dict]:
    layer = realtime["layers"]["kitchin"]
    path = layer.get("phase_path") or []
    confirmed = [s for s in path if s["confirmed"] and s["closed"]]
    sample = [
        s
        for s in confirmed
        if in_range(s["from_month"], IN_SAMPLE) and in_range(s["to_month"], IN_SAMPLE)
    ]
    current = next((s for s in path if not s["closed"]), None)
    return sample, {
        "current": current,
        "all_segments": len(path),
        "confirmed_closed": len(confirmed),
    }


def phase_sequence(path: list[dict]) -> list[str]:
    return [s["phase"] for s in path]


# ── 资产视图 ─────────────────────────────────────────────────────


def build_asset_view(dal: Path, episodes: list[dict]) -> dict:
    view: dict = {}
    for asset, proxy in ASSET_PROXY.items():
        if proxy is None:
            view[asset] = {
                "proxy_series": None,
                "coverage_years": 0,
                "direction": None,
                "magnitude": None,
                "reason": "no_total_return_series",
                "tier": "insufficient",
            }
            continue
        source, ticker = proxy
        series = load_series(dal, source, ticker)
        if not series:
            view[asset] = {
                "proxy_series": ticker,
                "coverage_years": 0,
                "direction": None,
                "magnitude": None,
                "reason": "series_unavailable",
                "tier": "insufficient",
            }
            continue
        years = round((month_index(max(series)) - month_index(min(series))) / 12, 1)
        magnitude: dict = {}
        direction: dict = {}
        for h in (3, 6, 12):
            rets = [
                r
                for r in (forward_return(series, e["from_month"], h) for e in episodes)
                if r is not None
            ]
            if not rets:
                continue
            magnitude[f"h{h}"] = {
                "p25": round(core.weighted_quantile(rets, [1.0] * len(rets), (0.25,))[0], 4),
                "p50": round(core.weighted_quantile(rets, [1.0] * len(rets), (0.50,))[0], 4),
                "p75": round(core.weighted_quantile(rets, [1.0] * len(rets), (0.75,))[0], 4),
                "n": len(rets),
            }
            up = sum(1 for r in rets if r > 0)
            direction[f"h{h}"] = core.beta_posterior(up, len(rets))
        tier = "insufficient"
        if direction:
            n = direction[f"h{6}"]["n"] if "h6" in direction else 0
            if n >= 6 and years >= 25:
                tier = "experimental"  # validated 需 holdout 过门槛
        view[asset] = {
            "proxy_series": ticker,
            "coverage_years": years,
            "sample_phase": "active_restock",
            "similarity": "phase_pool_only",
            "pred_equal": {h: magnitude[h]["p50"] for h in magnitude},
            "pred_kernel": None,
            "variant_selected": "equal",
            "direction": direction or None,
            "magnitude": magnitude or None,
            "tier": tier,
        }
    return view


# ── 切换节点与倾斜 ───────────────────────────────────────────────


def build_switch_nodes(path: list[dict], asset_view: dict) -> tuple[list[dict], dict]:
    tm = core.transition_matrix([phase_sequence(path)])
    current = next((s for s in path if not s["closed"]), None)
    nodes: list[dict] = []
    if current:
        row = tm["matrix"][tm["states"].index(current["phase"])]
        best = max(range(len(row)), key=lambda i: row[i])
        nodes.append(
            {
                "cycle": "kitchin",
                "from_phase": current["phase"],
                "to_phase": tm["states"][best],
                "p_transition": row[best],
                "n_transitions": tm["n_transitions"],
                "off_sequence_rate": tm["off_sequence_rate"],
                "residual_months": None,
                "tier": "experimental",
                "historically_favored": [
                    a
                    for a, v in asset_view.items()
                    if v.get("magnitude") and v["magnitude"]["h6"]["p50"] > 0
                ],
                "historically_hurt": [
                    a
                    for a, v in asset_view.items()
                    if v.get("magnitude") and v["magnitude"]["h6"]["p50"] <= 0
                ],
            }
        )
    return nodes, tm


def grade_from_pp(tilt_pp: float | None) -> int:
    """SPEC-63 §3.6 档位：|tilt|<1pp→0；1–2pp→±1；>2pp→±2。"""
    if tilt_pp is None:
        return 0
    mag = abs(tilt_pp)
    grade = 0 if mag < 1.0 else (1 if mag <= 2.0 else 2)
    return grade if tilt_pp > 0 else -grade


def pp_range_from_grade(grade: int) -> list[float]:
    """档位 → 百分点区间：±1 档 = [1,2]pp，±2 档 = [2,3]pp（上限 3pp，SPEC-63 §3.6）。

    不能写成 ``[g, g]``：那会把「区间」退化成点，丢失 SPEC 明确要求的 1–2pp / >2pp 语义。
    """
    if grade == 0:
        return [0.0, 0.0]
    lo, hi = (1.0, 2.0) if abs(grade) == 1 else (2.0, 3.0)
    sign = 1.0 if grade > 0 else -1.0
    a, b = sign * lo, sign * hi
    return [round(min(a, b), 2), round(max(a, b), 2)]  # 区间必须升序，负档也一样


def compose_grade(grade_phase: int, grade_analog: int) -> dict:
    """SPEC-64 §6.3 合成：同向取小，反向或缺一归零。"""
    if grade_phase == 0 or grade_analog == 0:
        reason = "signal_conflict" if (grade_phase * grade_analog < 0) else "single_signal_missing"
        if grade_phase == 0 and grade_analog != 0:
            reason = "phase_weight_unavailable"
        return {"grade_final": 0, "reason": reason, "sign_agree": False}
    if (grade_phase > 0) != (grade_analog > 0):
        return {"grade_final": 0, "reason": "signal_conflict", "sign_agree": False}
    sign = 1 if grade_phase > 0 else -1
    return {
        "grade_final": min(abs(grade_phase), abs(grade_analog)) * sign,
        "reason": "dual_confirmed",
        "sign_agree": True,
    }


def build_tilt(
    alloc: dict,
    next_phase: str | None,
    assets: list[str],
    analog_assets: dict | None = None,
) -> dict:
    analog_assets = analog_assets or {}
    rows = [r for r in alloc["matrix"]["rows"] if r["counts_weight"]]
    excluded = [r["key"] for r in alloc["matrix"]["rows"] if not r["counts_weight"]]
    cur_rows = [
        r
        for r in rows
        if r["group"] == "kitchin"
        and r["phase"]
        == next((p["phase"] for p in alloc.get("phases", []) if p.get("cycle") == "kitchin"), None)
    ]
    cur = cur_rows[0]["delta"] if cur_rows else None
    tgt_rows = [r for r in rows if r["group"] == "kitchin" and r["phase"] == next_phase]
    tgt = tgt_rows[0]["delta"] if tgt_rows else None
    conditional = None
    if cur and tgt:
        conditional = {a: round(tgt.get(a, 0) - cur.get(a, 0), 2) for a in assets}
    w_eff = None
    tilt_out: list[dict] = []
    conflicts = 0
    for a in assets:
        cond_pp = None if conditional is None else conditional.get(a)
        tilt_pp = None if (w_eff is None or cond_pp is None) else round(w_eff * cond_pp, 3)
        grade_phase = grade_from_pp(tilt_pp)
        grade_analog = int((analog_assets.get(a) or {}).get("grade_analog") or 0)
        composed = compose_grade(grade_phase, grade_analog)
        gf = composed["grade_final"]
        if composed["reason"] == "signal_conflict":
            conflicts += 1
        action = "maintain" if gf == 0 else ("overweight" if gf > 0 else "underweight")
        tilt_out.append(
            {
                "asset": a,
                "action": action,
                "grade": gf,
                "pp_range": pp_range_from_grade(gf),
                "tilt_pp": tilt_pp,
                "grade_phase": grade_phase,
                "grade_analog": grade_analog,
                "compose_reason": composed["reason"],
                "driver": [
                    {
                        "group": "kitchin",
                        "from_phase": cur_rows[0]["phase"] if cur_rows else None,
                        "to_phase": next_phase,
                        "weight": w_eff,
                        "conditional_pp": cond_pp,
                    },
                    {
                        "group": "analog",
                        "horizon_months": (analog_assets.get(a) or {}).get("horizon_months"),
                        "pred": (analog_assets.get(a) or {}).get("pred_selected"),
                        "n_eff": (analog_assets.get(a) or {}).get("n_eff"),
                    },
                ],
                "tier": "insufficient" if w_eff is None else "experimental",
            }
        )
    return {
        "base_ref": "allocation_plan.json#target",
        "base_as_of": alloc.get("as_of_quarter"),
        "excluded_rows": excluded,
        "w_eff": w_eff,
        "w_eff_reason": "km_beyond_support",
        "tilt": tilt_out,
        "conditional_view": conditional,
        "constraints": {
            "max_single_tilt_pp": 3.0,
            "max_total_turnover_pp": 10.0,
            "cash_floor_pp": alloc["constraints"]["cash_floor"],
            "budget_neutral": alloc["constraints"]["budget_neutral"],
        },
        "signal_conflict_rate": round(conflicts / len(assets), 4) if assets else 0.0,
        "compose_rule": "min(|grade_phase|,|grade_analog|)·sign；反向或缺失归零",
        "applied": False,
    }


# ── 主流程 ───────────────────────────────────────────────────────


def build_predict(realtime: dict, alloc: dict, dal: Path) -> dict:
    as_of = realtime["as_of_month"]
    layer = realtime["layers"]["kitchin"]
    episodes, meta = kitchin_episodes(realtime)
    durations = [e["months"] for e in episodes]
    km = core.km_fit(durations)
    elapsed = int(layer.get("elapsed_months") or 0)
    residual = core.km_conditional(km, elapsed)
    warnings: list[str] = []
    if residual is None:
        warnings.append("km_beyond_support")
    quarters = core.p_turn_by_quarter(km, elapsed) if residual else []
    p12 = core.p_turn_in_12m(km, elapsed) if residual else None

    asset_view = build_asset_view(dal, episodes)
    nodes, tm = build_switch_nodes(layer.get("phase_path") or [], asset_view)
    next_phase = nodes[0]["to_phase"] if nodes else None
    assets = list(alloc["target"].keys())

    status = "ok" if residual else "degraded"
    hist = build_dim_history(dal)
    factors_now = build_factors_now(dal, realtime, hist)
    cases, case_meta = build_case_library(dal, realtime, hist)
    h_calibration = calibrate_h_per_asset(cases)
    analog_assets = build_analog_assets(
        cases, h_calibration["h_used"], variant=h_calibration.get("variant_selected", "equal")
    )
    tilt = build_tilt(alloc, next_phase, assets, analog_assets)
    if layer.get("state") in ("provisional",):
        warnings.append("phase_state_provisional")

    return {
        "schema": "cycle_predict.v1",
        "engine_version": "cycle_predict.v1.0",
        "params_version": "cycle_predict_params.v1",
        "generated_at": realtime.get("generated_at"),
        "as_of_month": as_of,
        "data_cutoff": realtime.get("data_cutoff"),
        "mode": "live",
        "status": status,
        "input_fingerprint": "sha256:"
        + hashlib.sha256(json.dumps(durations, sort_keys=True).encode()).hexdigest()[:16],
        "capability": {
            "point_turn_distribution": "available" if residual else "insufficient",
            "turn_probability": "available" if residual else "insufficient",
            "direction_probability": "partial",
            "asset_switch": "available",
            "allocation_tilt": "available",
            "target_price": "forbidden",
            "trade_instruction": "forbidden",
            "kondratieff_selfcomputed": "forbidden",
        },
        "validation": {
            "holdout_start_year": 2015,
            "holdout_end_year": 2026,
            "evaluated_at": None,
            "metrics": {
                "kitchin": {
                    "coverage_50": None,
                    "coverage_90": None,
                    "brier_skill": None,
                    "mae_months": None,
                    "n_episodes": len(episodes),
                    "censored_count": 0,
                }
            },
            "tier_by_layer": {
                "kitchin": "experimental",
                "juglar": "insufficient",
                "kuznets": "insufficient",
                "kondratieff": "insufficient",
            },
        },
        "predictions": {
            "kitchin": {
                "phase_now": layer.get("phase"),
                "phase_since": layer.get("phase_since"),
                "elapsed_months": elapsed,
                "episode_pool": {
                    "in_sample_start_year": int(IN_SAMPLE[0][:4]),
                    "in_sample_end_year": int(IN_SAMPLE[1][:4]),
                    "n": len(episodes),
                    "durations_months": durations,
                    "max_observed_months": max(durations) if durations else None,
                    "segments_total": meta["all_segments"],
                    "segments_confirmed": meta["confirmed_closed"],
                },
                "turn": (
                    {
                        "next_phase": next_phase,
                        "residual_months": residual,
                        "method": "km_conditional",
                        "n_episodes": len(episodes),
                        "tier": "experimental",
                        "warnings": warnings,
                    }
                    if residual
                    else {
                        "next_phase": next_phase,
                        "residual_months": None,
                        "method": "km_conditional",
                        "n_episodes": len(episodes),
                        "tier": "insufficient",
                        "warnings": warnings,
                        "beyond_support": {
                            "elapsed_months": elapsed,
                            "support_max_months": max(durations) if durations else None,
                            "statement": "当前段已超过 in_sample 内所有已确认段的最长值，KM 无法给出剩余时间（不外推）",
                        },
                    }
                ),
                "probability": {
                    "quarter_offset": quarters,
                    "p_turn_in_12m": p12,
                    "wording_guard": "share" if len(episodes) < 15 else "probability",
                },
            }
        },
        "asset_view": asset_view,
        "sector_cross_section": build_cross_section(dal, SECTOR_PROXIES, "sector"),
        "leader_cross_section": build_cross_section(dal, LEADER_PROXIES, "leader"),
        "factors_now": factors_now,
        "h_calibration": h_calibration,
        "case_library": case_meta,
        "analog_assets": analog_assets,
        "switch_nodes": nodes,
        "transition_matrix": tm,
        "allocation_tilt": tilt,
        "quality": {
            "episodes_by_layer": {"kitchin": len(episodes)},
            "warnings": warnings,
            "similarity_mode": "phase_pool_only",
            "note": "五维相似度与核加权（PLAN-64 V1/V2）尚未实现，本版只做同相位等权池，故 pred_kernel=null、variant_selected=equal",
        },
        "data_gaps": [
            "产能利用率（CAPUTL/TCU）与订单（NEWORDER）在 mm_metrics 中不存在，朱格拉层强度暂只能用 GPDI+INDPRO+油价",
            "yfinance 行业 ETF 与龙头尚未采集（PLAN-64 V0）",
        ],
        "disclaimer": "预测为概率陈述，非交易指令；tier=experimental 表示未通过 holdout 门槛，仅供参考；案例占比基于 n<15 个不重叠 episode，非频率派概率；不构成投资建议",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--realtime", default=str(DEFAULT_REALTIME))
    ap.add_argument("--alloc", default=str(DEFAULT_ALLOC))
    ap.add_argument("--dal", default=str(DEFAULT_DAL))
    ap.add_argument("--output", default=str(DEFAULT_OUTPUT))
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    payload = build_predict(
        load_json(Path(args.realtime)), load_json(Path(args.alloc)), Path(args.dal)
    )
    summary = {
        "status": payload["status"],
        "phase": payload["predictions"]["kitchin"]["phase_now"],
        "elapsed": payload["predictions"]["kitchin"]["elapsed_months"],
        "n_episodes": payload["predictions"]["kitchin"]["episode_pool"]["n"],
        "max_observed": payload["predictions"]["kitchin"]["episode_pool"]["max_observed_months"],
        "residual": payload["predictions"]["kitchin"]["turn"]["residual_months"],
        "next_phase": payload["predictions"]["kitchin"]["turn"]["next_phase"],
        "warnings": payload["quality"]["warnings"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.write and not args.dry_run:
        atomic_write_json(Path(args.output), payload)
        print(f"已写入 {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
