# -*- coding: utf-8 -*-
"""跨资产相关性扫描（P1）：以目标标的为轴，现场计算「和谁最相关」。

与 `relations.top_correlated` 的分工：
  - top_correlated 回答「与目标价格联动的**指标**是谁」（因子视角）；
  - 本模块回答「与目标联动的**资产**是谁」（配置/风险传染视角）。

纪律（与 align 一致）：
  - 纯函数、无 I/O：序列由调用方注入 `{symbol: {YYYY-MM-DD: value}}`；
  - 只用**共同交易日**的日收益（不做 ffill，避免低频序列被重复值稀释出伪相关）；
  - 样本不足的标的进 `skipped`，禁止静默输出相关系数；
  - 输出必须带 `sample_n / span / align_method / timezone`，并给出 30 日滚动窗口
    的均值与同号占比，区分「稳定联动」和「只在某段行情里偶发同向」。
"""

from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Sequence

from .hooks import label_of, short_of
from .methods.stats_core import bh_fdr, corr_p
from .persistence._stats import pearson

TIMEZONE = "UTC"
ALIGN_METHOD = "utc_daily+common_days"
DEFAULT_WINDOW = 30
DEFAULT_MIN_N = 60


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
