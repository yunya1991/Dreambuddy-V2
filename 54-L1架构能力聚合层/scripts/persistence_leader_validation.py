#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""档2验证：延续性统计量在龙头上的样本外预测价值检验。

回答核心问题：A1–A7 产出的延续性画像，是否具有样本外（out-of-sample）预测价值？
还是仅 in-sample 拟合？

方法（对齐 RESEARCH-TREND-PERSISTENCE §6 验证协议）：
  1. 取长历史龙头（n≥5000，Hurst 可达 high confidence）
  2. 信号：A6 趋势斜率方向（过去 60 日 OLS 斜率）→ 预测未来 h=20 日方向
  3. 基线：sign(过去 h 日收益) → 预测未来 h 日方向（零参数动量基线）
  4. walk-forward：按年分段，逐段计算命中率，看是否稳定偏离 50%
  5. 负样本：shuffle 收益序列破坏时间结构 → 命中率必须≈50%
  6. 二项检验：命中率 vs 50% 的 p 值（BH-FDR 跨资产校正）

输出：reports/persistence/leader_validation_<ts>.json
注意：这是研究评估层活动，输出统计显著性结论，不做交易方向建议（L1 边界）。
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import random
import sys

_MODULE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE_ROOT not in sys.path:
    sys.path.insert(0, _MODULE_ROOT)

from l1agg import align  # noqa: E402
from l1agg.persistence import metrics as M  # noqa: E402

_DEFAULT_DB = os.path.abspath(
    os.path.join(_MODULE_ROOT, "..", "19-数据访问层", "data", "dreambuddy_core.db")
)
_LONG_HISTORY = ["US100", "VIX", "CL", "DXY", "TLT", "US10Y", "T10Y2Y", "US500"]
_H = 20
_LOOKBACK = 60
_SEG_DAYS = 252  # 约 1 年
_MIN_SEG_N = 100


def _load(db: str, symbol: str, days: int = 8000):
    s = align.load_leader(db, symbol, days)
    # 过滤非正价格（FRED 缺失点可能被填 0），保证 trend_slope/log_return 合法
    items = [(d, float(s[d])) for d in sorted(s) if s[d] is not None and float(s[d]) > 0]
    dates = [d for d, _ in items]
    prices = [p for _, p in items]
    return dates, prices


def _log_returns(prices):
    return [math.log(prices[i] / prices[i - 1]) for i in range(1, len(prices)) if prices[i - 1] > 0]


def _slope_signal(prices, lookback=_LOOKBACK, h=_H):
    """在 t 时刻（t>=lookback），用 [t-lookback, t] 的 OLS 斜率方向作信号。
    返回 list[(t, signal_dir)]，signal_dir ∈ {+1,-1}，预测 [t, t+h] 方向。"""
    out = []
    for t in range(lookback, len(prices) - h):
        seg = prices[t - lookback : t + 1]
        sl = M.trend_slope(seg)
        if sl is None:
            continue
        sig = 1 if sl["t"] > 0 else -1
        out.append((t, sig))
    return out


def _baseline_signal(prices, h=_H):
    """sign(过去 h 日收益) → 预测未来 h 日方向。零参数动量基线。"""
    out = []
    for t in range(h, len(prices) - h):
        past = prices[t] / prices[t - h] - 1
        sig = 1 if past > 0 else -1
        out.append((t, sig))
    return out


def _future_dir(prices, t, h=_H):
    return 1 if prices[t + h] >= prices[t] else -1


def _segment_hits(prices, signals, h=_H, seg_days=_SEG_DAYS):
    """按 seg_days 分段，计算每段命中率。返回 list[(seg_idx, hits, n, hit_rate)]。"""
    if not signals:
        return []
    by_seg = {}
    for t, sig in signals:
        seg = t // seg_days
        actual = _future_dir(prices, t, h)
        by_seg.setdefault(seg, [0, 0])
        by_seg[seg][1] += 1
        if sig == actual:
            by_seg[seg][0] += 1
    segs = []
    for seg in sorted(by_seg):
        hits, n = by_seg[seg]
        if n >= _MIN_SEG_N:
            segs.append({"seg": seg, "hits": hits, "n": n, "hit_rate": hits / n})
    return segs


def _binomial_p_two_sided(hits: int, n: int, p0: float = 0.5) -> float:
    """双侧二项检验精确 p 值（正态近似，n 大时足够）。"""
    if n == 0:
        return 1.0
    mean = n * p0
    std = math.sqrt(n * p0 * (1 - p0))
    if std == 0:
        return 1.0
    z = (hits - mean) / std
    # 双侧
    return 2 * (1 - 0.5 * (1 + math.erf(abs(z) / math.sqrt(2))))


def _bh_fdr(pvals):
    """Benjamini-Hochberg FDR 校正。返回 list[p_adj]。"""
    m = len(pvals)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    prev = 1.0
    for rank in range(m - 1, -1, -1):
        idx = order[rank]
        val = pvals[idx] * m / (rank + 1)
        val = min(val, prev)
        adj[idx] = min(val, 1.0)
        prev = adj[idx]
    return adj


def _shuffle_prices(prices, seed=42):
    """打乱收益序列（破坏时间结构）并去均值消除漂移，重建价格。负样本对照。

    去均值是关键：真实收益有正漂移，shuffle 后漂移保留会让趋势信号在负样本上
    也能命中；去均值后负样本无趋势，信号命中率应收敛到 0.5。
    """
    rets = _log_returns(prices)
    rng = random.Random(seed)
    shuffled = rets[:]
    rng.shuffle(shuffled)
    mean_r = sum(shuffled) / len(shuffled) if shuffled else 0.0
    shuffled = [r - mean_r for r in shuffled]
    p = [prices[0]]
    for r in shuffled:
        p.append(p[-1] * math.exp(r))
    return p


def _evaluate(db, symbol, days):
    try:
        dates, prices = _load(db, symbol, days)
    except Exception as exc:
        return {"symbol": symbol, "error": str(exc)}
    n = len(prices)
    if n < 2000:
        return {"symbol": symbol, "error": f"insufficient n={n}", "n": n}

    sig = _slope_signal(prices)
    base = _baseline_signal(prices)
    seg_sig = _segment_hits(prices, sig)
    seg_base = _segment_hits(prices, base)

    # 全样本聚合
    sig_hits = sum(s["hits"] for s in seg_sig)
    sig_n = sum(s["n"] for s in seg_sig)
    base_hits = sum(s["hits"] for s in seg_base)
    base_n = sum(s["n"] for s in seg_base)

    # 负样本：20 次去均值 shuffle 取平均（消除单次偶然性，命中率应收敛到 0.5）
    n_shuffle = 20
    shuf_hits = 0
    shuf_n = 0
    shuf_hit_rates = []
    for k in range(n_shuffle):
        shuf = _shuffle_prices(prices, seed=(hash(symbol) + k) % 100000)
        sig_shuf = _slope_signal(shuf)
        seg_shuf = _segment_hits(shuf, sig_shuf)
        h = sum(s["hits"] for s in seg_shuf)
        nn = sum(s["n"] for s in seg_shuf)
        shuf_hits += h
        shuf_n += nn
        if nn:
            shuf_hit_rates.append(h / nn)

    result = {
        "symbol": symbol,
        "n": n,
        "span": f"{dates[0]}~{dates[-1]}",
        "signal": {
            "name": "A6_trend_slope_direction_lb60_h20",
            "segments": seg_sig,
            "total_hits": sig_hits,
            "total_n": sig_n,
            "hit_rate": sig_hits / sig_n if sig_n else None,
            "p_vs_50": _binomial_p_two_sided(sig_hits, sig_n) if sig_n else None,
            "stable_segs": sum(1 for s in seg_sig if s["hit_rate"] != 0.5),
        },
        "baseline": {
            "name": "sign_past_20d_return_h20",
            "total_hits": base_hits,
            "total_n": base_n,
            "hit_rate": base_hits / base_n if base_n else None,
            "p_vs_50": _binomial_p_two_sided(base_hits, base_n) if base_n else None,
        },
        "negative_control": {
            "name": "shuffled_returns",
            "total_hits": shuf_hits,
            "total_n": shuf_n,
            "hit_rate": shuf_hits / shuf_n if shuf_n else None,
            "p_vs_50": _binomial_p_two_sided(shuf_hits, shuf_n) if shuf_n else None,
            "note": "should be ~0.50 and p>0.05 (no predictive value on shuffled)",
        },
    }
    # 增量：信号 vs 基线命中率差
    if result["signal"]["hit_rate"] is not None and result["baseline"]["hit_rate"] is not None:
        result["incremental_vs_baseline"] = (
            result["signal"]["hit_rate"] - result["baseline"]["hit_rate"]
        )
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="档2：龙头延续性样本外验证")
    ap.add_argument("--db", default=_DEFAULT_DB)
    ap.add_argument("--days", type=int, default=8000)
    ap.add_argument("--symbols", nargs="*", default=_LONG_HISTORY)
    ap.add_argument("--out", default=os.path.join(_MODULE_ROOT, "reports", "persistence"))
    args = ap.parse_args(argv)

    if not os.path.isfile(args.db):
        print(f"[error] db not found: {args.db}", file=sys.stderr)
        return 2

    print(f"[tier2] evaluating {len(args.symbols)} long-history leaders: {args.symbols}\n")
    results = []
    for sym in args.symbols:
        r = _evaluate(args.db, sym, args.days)
        results.append(r)
        if "error" in r:
            print(f"  {sym:8s} ERROR: {r['error']}")
            continue
        sig = r["signal"]
        base = r["baseline"]
        neg = r["negative_control"]
        inc = r.get("incremental_vs_baseline")
        print(
            f"  {sym:8s} n={r['n']:5d}  "
            f"signal_hit={sig['hit_rate']:.3f}(p={sig['p_vs_50']:.4f})  "
            f"baseline_hit={base['hit_rate']:.3f}(p={base['p_vs_50']:.4f})  "
            f"shuffle_hit={neg['hit_rate']:.3f}(p={neg['p_vs_50']:.4f})  "
            f"incremental={inc:+.3f}"
        )

    # BH-FDR 跨资产校正（信号的 p_vs_50）
    pvals = [r["signal"]["p_vs_50"] for r in results if r["signal"].get("p_vs_50") is not None]
    padj = _bh_fdr(pvals)
    for r, pa in zip(
        [r for r in results if r["signal"].get("p_vs_50") is not None], padj, strict=True
    ):
        r["signal"]["p_adj_bh"] = pa

    # 摘要
    valid = [r for r in results if "error" not in r]
    sig_passed = [
        r
        for r in valid
        if r["signal"].get("p_adj_bh", 1) < 0.05 and r["signal"].get("hit_rate", 0.5) != 0.5
    ]
    neg_ok = [
        r
        for r in valid
        if r["negative_control"].get("p_vs_50", 0) > 0.05
        and abs((r["negative_control"].get("hit_rate") or 0.5) - 0.5) < 0.03
    ]
    beats_baseline = [r for r in valid if (r.get("incremental_vs_baseline") or 0) > 0]
    print("\n=== 摘要（档2 样本外验证）===")
    print(f"评估龙头数: {len(valid)}")
    print(
        f"信号命中率经 BH-FDR 显著(p_adj<0.05): {len(sig_passed)} 个 — {[r['symbol'] for r in sig_passed]}"
    )
    print(f"负样本(shuffle)命中率≈50%且不显著: {len(neg_ok)}/{len(valid)} 个（排除过拟合）")
    print(
        f"信号命中率 > 零参数基线: {len(beats_baseline)} 个 — {[r['symbol'] for r in beats_baseline]}"
    )
    if sig_passed and neg_ok:
        print("结论: 存在样本外预测价值信号，且非过拟合（负样本通过）。")
    elif sig_passed:
        print("结论: 有显著信号，但需确认负样本是否排除过拟合。")
    else:
        print("结论: 未发现样本外显著预测价值（in-sample 延续性不等于可预测）。")

    os.makedirs(args.out, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "kind": "persistence_leader_validation_tier2",
        "generated_at": now.isoformat(),
        "db": args.db,
        "h": _H,
        "lookback": _LOOKBACK,
        "summary": {
            "evaluated": len(valid),
            "signal_significant_bh": len(sig_passed),
            "signal_significant_symbols": [r["symbol"] for r in sig_passed],
            "negative_control_passed": len(neg_ok),
            "beats_baseline": len(beats_baseline),
        },
        "results": results,
    }
    path = os.path.join(args.out, f"leader_validation_{now.strftime('%Y%m%d-%H%M')}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    print(f"\n[saved] {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
