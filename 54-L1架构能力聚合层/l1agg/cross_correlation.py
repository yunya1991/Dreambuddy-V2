# -*- coding: utf-8 -*-
"""跨资产关系扫描：相关排名（P1）+ 全宇宙领先滞后与事件窗口相关突变（P2）。

与 `relations.top_correlated` 的分工：
  - top_correlated 回答「与目标价格联动的**指标**是谁」（因子视角）；
  - 本模块回答「与目标联动的**资产**是谁」（配置/风险传染视角），并提供
    全池领先滞后（谁领先谁）与事件前后相关是否切换（突变）。

纪律（与 align 一致）：
  - 纯函数、无 I/O：序列由调用方注入 `{symbol: {YYYY-MM-DD: value}}`；
  - 只用**共同交易日**的日收益（不做 ffill，避免低频序列被重复值稀释出伪相关）；
  - 样本不足的标的进 `skipped`，禁止静默输出相关系数；
  - 输出必须带 `sample_n / span / align_method / timezone`，并给出 30 日滚动窗口
    的均值与同号占比，区分「稳定联动」和「只在某段行情里偶发同向」。
"""

from __future__ import annotations

import math
from typing import Dict, List, Mapping, Optional, Sequence

from .hooks import label_of, short_of
from .methods.correlation import m12_best_lag
from .methods.stats_core import bh_fdr, corr_p
from .persistence._stats import pearson

TIMEZONE = "UTC"
ALIGN_METHOD = "utc_daily+common_days"
DEFAULT_WINDOW = 30
DEFAULT_MIN_N = 60
DEFAULT_MAX_LAG = 10
LEAD_LAG_MIN_N = 120
EVENT_WINDOW = 20
EVENT_BASELINE_DAYS = 120


class CrossCorrelationError(ValueError):
    """跨资产相关性不可用（目标缺失或可用样本不足）。"""


def _returns(values: Sequence[float]) -> List[float]:
    out: List[float] = []
    for prev, cur in zip(values, values[1:], strict=False):
        out.append(0.0 if not prev else cur / prev - 1.0)
    return out


def _corr(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    if len(xs) < 3:
        return None
    try:
        return float(pearson(xs, ys))
    except Exception:  # 常数序列等退化情况
        return None


def _rolling(xs: Sequence[float], ys: Sequence[float], window: int) -> List[float]:
    out: List[float] = []
    for i in range(window, len(xs) + 1):
        r = _corr(xs[i - window : i], ys[i - window : i])
        if r is not None:
            out.append(r)
    return out


def _row(symbol: str, xs: List[float], ys: List[float], common: List[str], window: int) -> Dict:
    r = _corr(xs, ys)
    if r is None:
        return {}
    n = len(xs)
    rolling = _rolling(xs, ys, window)
    return {
        "symbol": symbol,
        "label": label_of(symbol),
        "short": short_of(symbol),
        "r": round(r, 6),
        "p_value": corr_p(r, n),
        "sample_n": n,
        "span": f"{common[0]}~{common[-1]}",
        "window": window,
        "window_mean": round(sum(rolling) / len(rolling), 6) if rolling else None,
        "sign_stability": (
            round(sum(1 for x in rolling if (x >= 0) == (r >= 0)) / len(rolling), 4)
            if rolling
            else None
        ),
    }


def scan(
    target: str,
    series: Mapping[str, Mapping[str, float]],
    *,
    top_k: int = 3,
    min_n: int = DEFAULT_MIN_N,
    window: int = DEFAULT_WINDOW,
) -> Dict[str, object]:
    """目标资产 × 其余资产：日收益相关排序 + 滚动稳定性 + BH-FDR。

    Args:
        target: 目标标的符号（大小写不敏感）。
        series: `{symbol: {YYYY-MM-DD: value}}`，须包含 target 自身。
        top_k: 正/负/最不相关各返回多少条。
        min_n: 共同交易日收益的最小样本（不足进 skipped）。
        window: 滚动窗口（交易日），用于稳定性。

    Raises:
        CrossCorrelationError: target 缺失或没有任何标的达到样本门禁。
    """
    sym = str(target or "").strip().upper()
    if not sym or sym not in series:
        raise CrossCorrelationError(f"target {sym or '-'} 无可用序列")
    target_series = series[sym]
    if len(target_series) < min_n + 1:
        raise CrossCorrelationError(f"{sym} 日频样本 {len(target_series)} < {min_n + 1}，样本不足")

    rows: List[Dict] = []
    skipped: List[Dict] = []
    for other in sorted(series):
        if other == sym:
            continue
        peer = series[other]
        common = sorted(set(target_series) & set(peer))
        if len(common) < min_n + 1:
            skipped.append({"symbol": other, "reason": f"common_days={len(common)}<{min_n + 1}"})
            continue
        xs = _returns([target_series[d] for d in common])
        ys = _returns([peer[d] for d in common])
        row = _row(other, xs, ys, common, window)
        if not row:
            skipped.append({"symbol": other, "reason": "degenerate_series"})
            continue
        rows.append(row)

    if not rows:
        raise CrossCorrelationError(f"{sym} 与其余标的无足够共同交易日，无法扫描")

    fdr = bh_fdr([1.0 if row["p_value"] is None else float(row["p_value"]) for row in rows])
    for row, q, reject in zip(rows, fdr["q"], fdr["reject"], strict=False):
        row["q_value"] = q
        row["significant"] = bool(reject)

    ranked = sorted(rows, key=lambda x: float(x["r"]), reverse=True)
    weakest = sorted(rows, key=lambda x: abs(float(x["r"])))
    result = {
        "capability": "cross_asset_correlation",
        "target": sym,
        "target_label": label_of(sym),
        "scanned": len(rows),
        "skipped": skipped,
        "top_positive": ranked[:top_k],
        "top_negative": [row for row in reversed(ranked) if row["r"] < 0][:top_k],
        "least_related": weakest[:top_k],
        "align_method": ALIGN_METHOD,
        "timezone": TIMEZONE,
        "window": window,
        "min_n": min_n,
    }
    result["text"] = format_text(result)
    return result


def _fmt_row(row: Mapping[str, object]) -> str:
    q = row.get("q_value")
    qs = "q=N/A" if q is None else ("q<1e-4" if float(q) < 1e-4 else f"q={float(q):.3g}")
    extra = ""
    if row.get("window_mean") is not None:
        extra = f"，{row['window']} 日窗口均值 {float(row['window_mean']):+.2f}"
        if row.get("sign_stability") is not None:
            extra += f"、同号窗口 {float(row['sign_stability']) * 100:.0f}%"
    return f"{row['label']} r={float(row['r']):+.3f}（n={row['sample_n']}，{qs}{extra}）"


def format_text(result: Mapping[str, object]) -> str:
    """扫描结果 → 确定性文案（相关性主位，不给因果/领先结论）。"""
    target = str(result["target"])
    target_label = str(result["target_label"])
    head_name = target_label if target in target_label else f"{target_label}（{target}）"
    span = ""
    if result.get("top_positive"):
        span = str(result["top_positive"][0].get("span") or "")
    if not span and result.get("least_related"):
        span = str(result["least_related"][0].get("span") or "")
    parts = [
        f"{head_name}日收益相关扫描：{result['scanned']} 个标的可用"
        + (f"，{span}" if span else "")
        + f"，滚动窗口 {result['window']} 日。"
    ]
    pos = result.get("top_positive") or []
    neg = result.get("top_negative") or []
    weak = result.get("least_related") or []
    if pos:
        parts.append("正相关最强：" + "；".join(_fmt_row(row) for row in pos) + "。")
    if neg:
        parts.append("负相关最强：" + "；".join(_fmt_row(row) for row in neg) + "。")
    if weak:
        parts.append("联动最弱：" + "；".join(_fmt_row(row) for row in weak) + "。")
    skipped = result.get("skipped") or []
    if skipped:
        names = "、".join(str(item["symbol"]) for item in skipped[:5])
        parts.append(f"未纳入（样本不足/无数据）：{names}。")
    parts.append("相关性只描述同期联动强弱，不代表领先、因果或未来延续；历史统计，不代表未来。")
    return "".join(parts)


# ============================================================
# P2-A：全宇宙领先滞后扫描（谁领先谁）
# ============================================================


def _direction_text(target: str, other: str, lag: int) -> str:
    if lag > 0:
        return f"{label_of(other)} 领先 {label_of(target)} {lag} 日"
    if lag < 0:
        return f"{label_of(target)} 领先 {label_of(other)} {-lag} 日"
    return "同步（lag=0）"


def lead_lag_scan(
    target: str,
    series: Mapping[str, Mapping[str, float]],
    *,
    max_lag: int = DEFAULT_MAX_LAG,
    top_k: int = 5,
    min_n: int = LEAD_LAG_MIN_N,
) -> Dict[str, object]:
    """目标资产 × 其余资产：逐对 CCF 取 |峰值| 作为最优领先/滞后（M12）。

    口径：`ccf(k)=corr(peer[t], target[t+k])`，k>0 表示 peer 领先 target。
    跨标的用 BH-FDR 校正（避免「扫很多标的必然扫出显著」）；本函数不做因果推断。
    """
    sym = str(target or "").strip().upper()
    if not sym or sym not in series:
        raise CrossCorrelationError(f"target {sym or '-'} 无可用序列")
    target_series = series[sym]
    if len(target_series) < min_n + max_lag:
        raise CrossCorrelationError(
            f"{sym} 日频样本 {len(target_series)} < {min_n + max_lag}，样本不足"
        )

    rows: List[Dict] = []
    skipped: List[Dict] = []
    for other in sorted(series):
        if other == sym:
            continue
        peer = series[other]
        common = sorted(set(target_series) & set(peer))
        if len(common) < min_n + max_lag:
            skipped.append({"symbol": other, "reason": f"common_days={len(common)}"})
            continue
        xs = _returns([peer[d] for d in common])
        ys = _returns([target_series[d] for d in common])
        try:
            best = m12_best_lag({"x": xs, "y": ys}, max_lag=max_lag)
        except Exception:  # 常数序列等退化情况
            skipped.append({"symbol": other, "reason": "degenerate_series"})
            continue
        if best.get("lag") is None or best.get("r") is None:
            skipped.append({"symbol": other, "reason": "no_ccf_peak"})
            continue
        lag = int(best["lag"])
        rows.append(
            {
                "symbol": other,
                "label": label_of(other),
                "lag": lag,
                "ccf": round(float(best["r"]), 6),
                "p_value": best.get("p"),
                "sample_n": int(best.get("n") or len(xs)),
                "span": f"{common[0]}~{common[-1]}",
                "direction": _direction_text(sym, other, lag),
            }
        )

    if not rows:
        raise CrossCorrelationError(f"{sym} 与其余标的无足够共同交易日，无法做领先滞后扫描")

    fdr = bh_fdr([1.0 if row["p_value"] is None else float(row["p_value"]) for row in rows])
    for row, q, reject in zip(rows, fdr["q"], fdr["reject"], strict=False):
        row["q_value"] = q
        row["significant"] = bool(reject)

    ranked = sorted(rows, key=lambda x: abs(float(x["ccf"])), reverse=True)
    significant_lead = [row for row in ranked if row["significant"] and row["lag"] != 0]
    result = {
        "capability": "lead_lag_scan",
        "target": sym,
        "target_label": label_of(sym),
        "max_lag": max_lag,
        "scanned": len(rows),
        "skipped": skipped,
        "top": ranked[:top_k],
        "significant_lead": significant_lead[:top_k],
        "align_method": ALIGN_METHOD,
        "timezone": TIMEZONE,
        "min_n": min_n,
    }
    result["text"] = _format_lead_lag(result)
    return result


def _fmt_lead_row(row: Mapping[str, object]) -> str:
    q = row.get("q_value")
    qs = "q=N/A" if q is None else ("q<1e-4" if float(q) < 1e-4 else f"q={float(q):.3g}")
    flag = "，显著" if row.get("significant") else "，不显著"
    lag = int(row["lag"])
    lag_s = f"{lag:+d}" if lag else "0"
    return f"{row['label']} lag={lag_s}（CCF={float(row['ccf']):+.3f}，n={row['sample_n']}，{qs}{flag}）"


def _format_lead_lag(result: Mapping[str, object]) -> str:
    target = str(result["target"])
    target_label = str(result["target_label"])
    head = target_label if target in target_label else f"{target_label}（{target}）"
    parts = [
        f"{head}领先滞后扫描（±{result['max_lag']} 日，{result['scanned']} 个标的，"
        f"n≥{result['min_n']}）："
        + "；".join(_fmt_lead_row(row) for row in result.get("top") or [])
        + "。"
    ]
    leads = result.get("significant_lead") or []
    if leads:
        parts.append(
            "显著非同步关系："
            + "；".join(f"{row['direction']}（CCF={float(row['ccf']):+.3f}）" for row in leads)
            + "。"
        )
    else:
        parts.append("没有显著的非同步领先关系，主导仍为同期同步。")
    skipped = result.get("skipped") or []
    if skipped:
        names = "、".join(str(item["symbol"]) for item in skipped[:5])
        parts.append(f"未纳入（样本不足/无峰值）：{names}。")
    parts.append(
        "CCF 峰值只是时移相关，lag 选择存在多重比较风险（已做 BH-FDR 校正但未做因果检验）；"
        "历史统计，不代表未来。"
    )
    return "".join(parts)


# ============================================================
# P2-B：事件窗口相关性突变（事件前后联动是否切换）
# ============================================================


def _fisher_p(r1: float, n1: int, r2: float, n2: int) -> Optional[float]:
    """两相关系数差异的 Fisher z 检验（双尾 p）；样本过小返回 None。"""
    if n1 < 6 or n2 < 6:
        return None
    z1 = math.atanh(max(-0.999, min(0.999, r1)))
    z2 = math.atanh(max(-0.999, min(0.999, r2)))
    se = math.sqrt(1.0 / (n1 - 3) + 1.0 / (n2 - 3))
    if se <= 0:
        return None
    return math.erfc(abs(z1 - z2) / se / math.sqrt(2.0))


def _event_day(event: Mapping[str, object]) -> str:
    from datetime import datetime, timezone

    ts = event.get("ts")
    if ts is None:
        return ""
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")


def event_window_correlation(
    target_series: Mapping[str, float],
    peer_series: Mapping[str, float],
    events: Sequence[Mapping[str, object]],
    *,
    window: int = EVENT_WINDOW,
    baseline_days: int = EVENT_BASELINE_DAYS,
    max_events: int = 3,
) -> Dict[str, object]:
    """事件前后各 `window` 个共同交易日的相关对比（含基线相关与 Fisher 检验）。

    events 需含 `ts`（epoch 秒）与可选 `label`/`title`；取最近 `max_events` 个。
    事件日按 UTC 日期映射到最近的共同交易日（取不晚于事件日的最后一天）。
    """
    common = sorted(set(target_series) & set(peer_series))
    if len(common) < window * 2 + 6:
        raise CrossCorrelationError(
            f"共同交易日 {len(common)} < {window * 2 + 6}，事件窗口样本不足"
        )
    days = common[1:]
    xs = _returns([peer_series[d] for d in common])
    ys = _returns([target_series[d] for d in common])

    picked = sorted([e for e in events if e.get("ts") is not None], key=lambda e: int(e["ts"]))

    rows: List[Dict] = []
    # 从最近的事件往前取，窗口超出数据范围的跳过、继续找更早的，凑满 max_events 条为止
    for event in reversed(picked):
        if len(rows) >= max_events:
            break
        day = _event_day(event)
        if not day:
            continue
        anchors = [i for i, d in enumerate(days) if d <= day]
        if not anchors:
            continue
        anchor = anchors[-1]
        if anchor - window < 0 or anchor + window > len(days):
            continue
        r_pre = _corr(xs[anchor - window : anchor], ys[anchor - window : anchor])
        r_post = _corr(xs[anchor : anchor + window], ys[anchor : anchor + window])
        start = max(0, anchor - int(baseline_days))
        r_base = _corr(xs[start:anchor], ys[start:anchor])
        if r_pre is None or r_post is None:
            continue
        n_pre = min(window, anchor)
        n_post = min(window, len(days) - anchor)
        rows.append(
            {
                "event_day": day,
                "anchor_day": days[anchor],
                "label": str(event.get("label") or event.get("title") or "事件"),
                "r_pre": round(r_pre, 6),
                "r_post": round(r_post, 6),
                "delta": round(r_post - r_pre, 6),
                "p_value": _fisher_p(r_pre, n_pre, r_post, n_post),
                "r_baseline": None if r_base is None else round(r_base, 6),
                "n_pre": n_pre,
                "n_post": n_post,
            }
        )
    if not rows:
        raise CrossCorrelationError("最近事件均无足够的窗口内共同交易日，无法对比")
    rows.sort(key=lambda row: str(row["event_day"]))

    result = {
        "capability": "correlation_regime",
        "window": window,
        "baseline_days": baseline_days,
        "align_method": ALIGN_METHOD,
        "timezone": TIMEZONE,
        "events": rows,
    }
    result["text"] = _format_regime(result)
    return result


def _fmt_regime_row(row: Mapping[str, object]) -> str:
    p = row.get("p_value")
    ps = "p=N/A" if p is None else ("p<1e-4" if float(p) < 1e-4 else f"p={float(p):.3g}")
    base = row.get("r_baseline")
    base_s = "" if base is None else f"，基线 r={float(base):+.2f}"
    return (
        f"{row['label']}（{row['event_day']}）：前 {row['n_pre']} 日 r={float(row['r_pre']):+.2f}"
        f" → 后 {row['n_post']} 日 r={float(row['r_post']):+.2f}"
        f"（Δ={float(row['delta']):+.2f}，{ps}{base_s}）"
    )


def _format_regime(result: Mapping[str, object]) -> str:
    rows = result.get("events") or []
    parts = [
        f"事件窗口相关对比（前后各 {result['window']} 个共同交易日，"
        f"基线 {result['baseline_days']} 日）："
        + "；".join(_fmt_regime_row(row) for row in rows)
        + "。"
    ]
    shifted = [
        row
        for row in rows
        if row.get("p_value") is not None
        and float(row["p_value"]) < 0.05
        and row.get("delta") is not None
        and abs(float(row["delta"])) >= 0.2
    ]
    if shifted:
        parts.append(
            "其中 " + "、".join(str(row["event_day"]) for row in shifted) + " 前后相关变化显著。"
        )
    else:
        parts.append("没有事件前后相关显著切换的证据，联动结构基本稳定。")
    parts.append("事件窗口存在重叠与日期对齐误差，相关变化不构成因果；历史统计，不代表未来。")
    return "".join(parts)
