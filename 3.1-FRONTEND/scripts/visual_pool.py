#!/usr/bin/env python3
"""visual_pool.py — 代币池 / 资产类别覆盖快照（G2-0，只读）。

分类口径唯一来源：40 域 `asset_classes.py`（ASSET_CLASSES / G1_ANCHORS）。
交易池唯一来源：`config/token_registry.json`（enabled + category + name）。
数据覆盖唯一来源：DAL `mm_metrics`（覆盖字段只读；相关/聚类由本脚本只读计算）。

输出契约（`visual_pool.v2`）：
  {
    ok, as_of, generated_at, min_days,
    classes: [{id, label, leader, g1_anchor, session, members: [member...]}],
    pool: [member...],
    analysis: {schema: "pool_analysis.v2", intra_class: [...], cross_leader: {...}},
    summary: {pool_total, pool_available, pool_partial, pool_missing, ...}
  }

分析层（SPEC-20261210 v0.2）两层：
  - 类内：成员 vs 本类龙头（相关/Beta/下跌相关/最佳滞后/层次聚类）；
  - 跨类：六个 G1 龙头（BTC/XAU/CL/US500/JP225/TLT）相关/Beta/滞后矩阵 + 扩展区 SPY/NVDA。
窗口 60/120/250（默认 120）；样本 <60 一律 null + insufficient，禁止 0/1.0 伪造。

member 字段：symbol/label/role/class/session/in_pool/pool_name/pool_category/
pool_enabled/risk_flag/status/sample_n/span/source/proxy/tokenized/degraded_reason/
last_date/age_days/stale（新鲜度，阈值 STALE_DAYS）。

状态机（与 leader_registry.coverage 一致）：
  cash_market（A股）→ no_source；0 行 → missing；0<n<250 → partial（history_lt_250）；
  n≥min_days → available。缺失不补 0、不插值、不跨类代填。

用法：
  python3 scripts/visual_pool.py [--days 1200] [--json]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
import traceback
from datetime import date, datetime, timezone
from typing import Dict, List, Optional, Tuple

try:  # 分析层可选依赖：缺失时 analysis=null，不影响基础代币池
    import numpy as _np
except Exception:  # pragma: no cover - 环境相关
    _np = None

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.normpath(os.path.join(_SCRIPT_DIR, "..", ".."))
_L1_DIR = os.path.join(_REPO_ROOT, "54-L1架构能力聚合层")
_TEN_DIR = os.path.join(_REPO_ROOT, "10-经典指标系统")
if _L1_DIR not in sys.path:
    sys.path.insert(0, _L1_DIR)
if _TEN_DIR not in sys.path:
    sys.path.insert(0, _TEN_DIR)

DB_PATH = os.environ.get("DREAMBUDDY_CORE_DB") or os.path.join(
    _REPO_ROOT, "19-数据访问层", "data", "dreambuddy_core.db"
)
REGISTRY_PATH = os.environ.get("TOKEN_REGISTRY_PATH") or os.path.join(
    _REPO_ROOT, "config", "token_registry.json"
)
MIN_DAYS = 250

CLASS_LABELS: Dict[str, str] = {
    "crypto": "加密",
    "precious_metal": "贵金属",
    "industrial_metal": "工业金属",
    "energy": "能源",
    "us_index": "美股指数",
    "us_etf": "美股 ETF",
    "apac_index": "亚太指数",
    "us_stock": "美股个股",
    "cn_equity": "A股",
    "fx": "外汇",
    "rates_credit": "利率/信用",
}
CATEGORY_CLASS: Dict[str, str] = {
    "crypto": "crypto",
    "metal": "precious_metal",
    "stock": "us_stock",
}

# 分析层口径（SPEC-20261210 代币池 G2 两层聚类与相关分析 v0.2）
ANALYSIS_LOOKBACK_DAYS = 420
ANALYSIS_WINDOWS = (60, 120, 250)
ANALYSIS_WINDOW = 120
ANALYSIS_MIN_SAMPLES = 60
ANALYSIS_MAX_LAG = 5
ANALYSIS_CLUSTER_K = 5
MARKET_ANCHOR_BY_CLASS = {"us_stock": "SPY", "us_etf": "SPY", "us_index": "SPY"}
CROSS_EXTENSIONS = ("SPY", "NVDA")


def _load_registry(path: str) -> Dict[str, dict]:
    """token_registry.json → {SYMBOL: {name, category, enabled, risk_flag}}（保持文件顺序）。"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    out: Dict[str, dict] = {}
    for token in data.get("tokens") or []:
        if not isinstance(token, dict):
            continue
        symbol = str(token.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        out[symbol] = {
            "name": str(token.get("name") or symbol),
            "category": str(token.get("category") or "").strip().lower(),
            "enabled": bool(token.get("enabled", True)),
            "risk_flag": str(token.get("risk_flag") or ""),
        }
    return out


def _query_coverage(
    conn: sqlite3.Connection, sub_category: str, metric: str
) -> Tuple[int, str, str]:
    """返回 (distinct_days, span, source)；按历史最长来源取值（不跨源择优拼接）。"""
    try:
        row = conn.execute(
            "SELECT source, COUNT(DISTINCT date(timestamp,'unixepoch')) AS n, "
            "MIN(date(timestamp,'unixepoch')) AS lo, MAX(date(timestamp,'unixepoch')) AS hi "
            "FROM mm_metrics WHERE sub_category = ? AND metric_name = ? "
            "GROUP BY source ORDER BY n DESC LIMIT 1",
            (sub_category, metric),
        ).fetchone()
    except sqlite3.Error:
        return 0, "", ""
    if not row:
        return 0, "", ""
    source, n, lo, hi = row
    return int(n or 0), (f"{lo}~{hi}" if lo else ""), str(source or "")


def _status(n: int, session: str, min_days: int = MIN_DAYS) -> Tuple[str, str]:
    if session == "cash_market":
        return "no_source", "no_source"
    if n == 0:
        return "missing", "not_collected"
    if n < min_days:
        return "partial", ("history_lt_250" if n < 250 else "history_lt_min")
    return "available", ""


# 代币池分析口径覆盖（SPEC v0.2 §4.1）：G1 利率锚 TLT 使用 ETF 真实价格，
# 不沿用 54 域 DGS10 收益率代理（收益率由独立宏观序列 US10Y 承载）。
ANALYSIS_SERIES_OVERRIDE: Dict[str, Tuple[str, str, str, bool]] = {
    "TLT": ("TLT", "close_usd", "美债ETF", False),
}
STALE_DAYS = 5  # 日历日；覆盖周末与单日休市
ROLLING_CORR_WINDOW = 60
ROLLING_CORR_STEP = 5


def _resolve_series(conn: Optional[sqlite3.Connection], symbol: str) -> Tuple[str, str, str, bool]:
    """分析/覆盖共用序列口径：优先覆盖表，覆盖序列无数据时回退 54 域绑定。"""
    override = ANALYSIS_SERIES_OVERRIDE.get(symbol)
    if override is not None:
        sub, metric, label, proxy = override
        if conn is None:
            return sub, metric, label, proxy
        try:
            row = conn.execute(
                "SELECT 1 FROM mm_metrics WHERE sub_category = ? AND metric_name = ? LIMIT 1",
                (sub, metric),
            ).fetchone()
        except sqlite3.Error:
            row = None
        if row is not None:
            return sub, metric, label, proxy
    return _series_ref(symbol)


def _resolve_symbol(
    conn: Optional[sqlite3.Connection],
    symbol: str,
    session: str,
    min_days: int,
    cache: Dict[str, dict],
) -> dict:
    """逐标的解析覆盖状态（memoized）；口径优先覆盖表，其次 54 域绑定。"""
    if symbol in cache:
        return cache[symbol]
    from l1agg.leader_registry import resolve

    binding = resolve(symbol)
    sub, metric, label, proxy = _resolve_series(conn, symbol)
    tokenized = bool(binding.tokenized) if binding is not None else False

    n, span, source = (0, "", "")
    if conn is not None:
        n, span, source = _query_coverage(conn, sub, metric)
    status, reason = _status(n, session, min_days)
    out = {
        "series_id": f"{sub}::{metric}",
        "status": status,
        "sample_n": n,
        "span": span,
        "source": source,
        "proxy": proxy,
        "tokenized": tokenized,
        "label": label,
        "degraded_reason": reason,
    }
    cache[symbol] = out
    return out


def _member(
    symbol: str,
    role: str,
    class_id: str,
    session: str,
    registry: Dict[str, dict],
    conn: Optional[sqlite3.Connection],
    min_days: int,
    cache: Dict[str, dict],
) -> dict:
    coverage = _resolve_symbol(conn, symbol, session, min_days, cache)
    token = registry.get(symbol) or {}
    return {
        "symbol": symbol,
        "label": token.get("name") or coverage["label"],
        "role": role,
        "class": class_id,
        "session": session,
        **coverage,
        "in_pool": symbol in registry,
        "pool_name": token.get("name") or "",
        "pool_category": token.get("category") or "",
        "pool_enabled": bool(token.get("enabled", False)) if token else False,
        "risk_flag": token.get("risk_flag") or "",
    }


def _series_ref(symbol: str) -> Tuple[str, str, str, bool]:
    """symbol → (sub_category, metric, label, proxy)；序列绑定 SSoT = 54 leader_registry。"""
    try:
        from l1agg.leader_registry import resolve

        binding = resolve(symbol)
    except Exception:
        binding = None
    if binding is not None:
        return binding.sub_category, binding.metric_name, binding.label, bool(binding.proxy)
    return symbol, "close_usd", symbol, False


def _load_series(
    conn: Optional[sqlite3.Connection],
    symbols: List[str],
    lookback_days: int = ANALYSIS_LOOKBACK_DAYS,
) -> Tuple[Dict[str, Dict[str, float]], Dict[str, dict]]:
    """按绑定读取日线（价格 close_usd 或 FRED value）；返回 (日期→值, 元信息)。"""
    out: Dict[str, Dict[str, float]] = {}
    meta: Dict[str, dict] = {}
    for symbol in symbols:
        sub, metric, label, proxy = _resolve_series(conn, symbol)
        meta[symbol] = {"series_id": f"{sub}::{metric}", "label": label, "proxy": proxy}
        series: Dict[str, float] = {}
        if conn is not None:
            try:
                rows = conn.execute(
                    "SELECT date(timestamp,'unixepoch') AS d, metric_value FROM mm_metrics "
                    "WHERE sub_category = ? AND metric_name = ? AND metric_value > 0 "
                    "ORDER BY timestamp DESC LIMIT ?",
                    (sub, metric, lookback_days * 2),
                ).fetchall()
            except sqlite3.Error:
                rows = []
            for day, value in reversed(rows):
                if day and value is not None:
                    series[str(day)] = float(value)
        out[symbol] = series
    return out, meta


def _common_dates(left: Dict[str, float], right: Dict[str, float], window: int) -> List[str]:
    """两个日期→值序列的共同交易日（取最近 window 个，禁止前向填充）。"""
    if not left or not right:
        return []
    return sorted(set(left) & set(right))[-window:]


def _round(value, digits: int = 4):
    return round(float(value), digits) if value is not None else None


def _pearson(a: List[float], b: List[float]) -> Optional[float]:
    if _np is None or len(a) < 10 or len(a) != len(b):
        return None
    x = _np.asarray(a, dtype=float)
    y = _np.asarray(b, dtype=float)
    if float(_np.std(x)) == 0.0 or float(_np.std(y)) == 0.0:
        return None
    value = float(_np.corrcoef(x, y)[0, 1])
    return value if math.isfinite(value) else None


def _beta(base: List[float], ret: List[float]) -> Optional[float]:
    if _np is None or len(base) < 10 or len(base) != len(ret):
        return None
    x = _np.asarray(base, dtype=float)
    y = _np.asarray(ret, dtype=float)
    var = float(_np.var(x, ddof=1))
    if var <= 0.0:
        return None
    value = float(_np.cov(x, y, ddof=1)[0, 1] / var)
    return value if math.isfinite(value) else None


def _annual_vol(returns: List[float]) -> Optional[float]:
    if len(returns) < 2:
        return None
    if _np is not None:
        vol = float(_np.std(_np.asarray(returns, dtype=float), ddof=1) * math.sqrt(252))
    else:
        mean = sum(returns) / len(returns)
        var = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
        vol = math.sqrt(var) * math.sqrt(252)
    return _round(vol)


def _momentum(closes: List[float], days: int = 60) -> Optional[float]:
    if len(closes) <= days:
        return None
    return _round(closes[-1] / closes[-1 - days] - 1)


def _lag_profile(
    base_ret: List[float],
    ret: List[float],
    max_lag: int = ANALYSIS_MAX_LAG,
) -> Tuple[Optional[int], Optional[float], Optional[int]]:
    """交叉相关扫描 lag ∈ [-5,5]；正 lag = 标的滞后于锚（锚领先）。

    返回 (best_lag, corr_at_best, t_arrive)；t_arrive 为 |lag| 由小到大首次
    达到 max|corr| 的 80% 的 lag。
    """
    if _np is None or len(ret) < 30:
        return None, None, None
    profile: Dict[int, float] = {}
    for lag in range(-max_lag, max_lag + 1):
        if lag > 0:
            x, y = base_ret[: len(base_ret) - lag], ret[lag:]
        elif lag < 0:
            x, y = base_ret[-lag:], ret[: len(ret) + lag]
        else:
            x, y = base_ret, ret
        if len(x) < 20:
            continue
        value = _pearson(x, y)
        if value is not None:
            profile[lag] = value
    if not profile:
        return None, None, None
    best_lag = max(profile, key=lambda key: abs(profile[key]))
    best_corr = profile[best_lag]
    threshold = abs(best_corr) * 0.8
    t_arrive = best_lag
    for lag in sorted(profile, key=lambda key: (abs(key), key)):
        if abs(profile[lag]) >= threshold:
            t_arrive = lag
            break
    return int(best_lag), best_corr, int(t_arrive)


def _empty_stats(sample_n: int = 0) -> dict:
    return {
        "status": "insufficient",
        "corr": None,
        "beta": None,
        "down_corr": None,
        "best_lag": None,
        "corr_at_best": None,
        "t_arrive": None,
        "vol_annual": None,
        "momentum_60d": None,
        "sample_n": sample_n,
    }


def _pair_stats(
    base_series: Dict[str, float],
    symbol_series: Dict[str, float],
    window: int = ANALYSIS_WINDOW,
    min_samples: int = ANALYSIS_MIN_SAMPLES,
) -> dict:
    """标的 vs 锚（本类龙头/市场锚）：相关/Beta/下跌相关/滞后/波动/动量。"""
    common = _common_dates(base_series, symbol_series, window)
    sample_n = max(0, len(common) - 1)
    if len(common) < min_samples + 1:
        return _empty_stats(sample_n)
    base_ret = _log_returns([base_series[day] for day in common])
    ret = _log_returns([symbol_series[day] for day in common])
    closes = [symbol_series[day] for day in common]
    down_corr = None
    if _np is not None and len(ret) >= 10:
        x = _np.asarray(base_ret, dtype=float)
        y = _np.asarray(ret, dtype=float)
        mask = (x < 0) & (y < 0)
        if int(mask.sum()) >= 10:
            down_corr = _pearson(x[mask].tolist(), y[mask].tolist())
    best_lag, corr_at_best, t_arrive = _lag_profile(base_ret, ret)
    return {
        "status": "ok",
        "corr": _round(_pearson(base_ret, ret)),
        "beta": _round(_beta(base_ret, ret)),
        "down_corr": _round(down_corr),
        "best_lag": best_lag,
        "corr_at_best": _round(corr_at_best),
        "t_arrive": t_arrive,
        "vol_annual": _annual_vol(ret),
        "momentum_60d": _momentum(closes),
        "sample_n": sample_n,
    }


def _self_stats(series: Dict[str, float], window: int = ANALYSIS_WINDOW) -> dict:
    """龙头自身行：相关/Beta 恒等 1，波动与动量照常计算（可解释，不是伪造）。"""
    dates = sorted(series)[-window:]
    sample_n = max(0, len(dates) - 1)
    if sample_n < ANALYSIS_MIN_SAMPLES:
        return _empty_stats(sample_n)
    closes = [series[day] for day in dates]
    return {
        "status": "ok",
        "corr": 1.0,
        "beta": 1.0,
        "down_corr": 1.0,
        "best_lag": 0,
        "corr_at_best": 1.0,
        "t_arrive": 0,
        "vol_annual": _annual_vol(_log_returns(closes)),
        "momentum_60d": _momentum(closes),
        "sample_n": sample_n,
    }


def _log_returns(closes: List[float]) -> List[float]:
    return [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]


def _corr_matrix(
    symbols: List[str],
    series: Dict[str, Dict[str, float]],
    window: int,
    min_samples: int = ANALYSIS_MIN_SAMPLES,
) -> dict:
    """成员两两相关矩阵（共同交易日；缺失对 null，对角线 1.0）。"""
    matrix: List[List[Optional[float]]] = []
    for i, left in enumerate(symbols):
        row: List[Optional[float]] = []
        for j, right in enumerate(symbols):
            if i == j:
                row.append(1.0)
            elif j < i:
                row.append(matrix[j][i])
            else:
                common = _common_dates(series.get(left) or {}, series.get(right) or {}, window)
                value = None
                if len(common) >= min_samples + 1:
                    value = _round(
                        _pearson(
                            _log_returns([series[left][day] for day in common]),
                            _log_returns([series[right][day] for day in common]),
                        )
                    )
                row.append(value)
        matrix.append(row)
    return {"symbols": symbols, "matrix": matrix}


def _pc1_explained(corr: dict) -> Optional[float]:
    """相关矩阵第一主成分解释方差占比（P3）；仅用无缺失完整子集，不足 3 个返回 null。"""
    if _np is None:
        return None
    symbols = corr.get("symbols") or []
    matrix = corr.get("matrix") or []
    # 完整案例子集：逐次剔除缺失相关最多的标的，直到剩余两两完整
    keep = list(range(len(symbols)))
    while len(keep) >= 3:
        deficit = {i: sum(1 for j in keep if j != i and matrix[i][j] is None) for i in keep}
        worst = max(deficit, key=lambda index: deficit[index])
        if deficit[worst] == 0:
            break
        keep.remove(worst)
    if len(keep) < 3:
        return None
    sub = _np.asarray([[matrix[i][j] for j in keep] for i in keep], dtype=float)
    values = _np.linalg.eigvalsh(sub)
    total = float(values.sum())
    if total <= 0.0:
        return None
    return _round(float(values.max()) / total)


def _adjusted_rand(labels_a: List[int], labels_b: List[int]) -> Optional[float]:
    """调整兰德指数（P3）：衡量不同窗口聚类的一致性，-1~1，1 为完全一致。"""
    pairs = [(a, b) for a, b in zip(labels_a, labels_b, strict=True) if a >= 0 and b >= 0]
    n = len(pairs)
    if n < 3:
        return None
    if len({a for a, _ in pairs}) < 2 or len({b for _, b in pairs}) < 2:
        return None
    index: Dict[Tuple[int, int], int] = {}
    for pair in pairs:
        index[pair] = index.get(pair, 0) + 1
    rows: Dict[int, int] = {}
    cols: Dict[int, int] = {}
    for (a, b), count in index.items():
        rows[a] = rows.get(a, 0) + count
        cols[b] = cols.get(b, 0) + count

    def comb2(value: int) -> float:
        return value * (value - 1) / 2.0

    sum_cells = sum(comb2(count) for count in index.values())
    sum_rows = sum(comb2(count) for count in rows.values())
    sum_cols = sum(comb2(count) for count in cols.values())
    total = comb2(n)
    expected = sum_rows * sum_cols / total if total else 0.0
    max_index = (sum_rows + sum_cols) / 2.0
    if max_index - expected == 0:
        return None
    return _round((sum_cells - expected) / (max_index - expected))


def _window_labels(
    available: List[str], eligible: List[str], corr_window: dict, max_k: int
) -> List[int]:
    """按指定窗口相关矩阵重新聚类，得到与主口径一致的标签（P3 ARI 用）。"""
    index = {symbol: pos for pos, symbol in enumerate(available)}
    matrix = corr_window.get("matrix") or []
    dist = [[0.0] * len(eligible) for _ in eligible]
    for i, left in enumerate(eligible):
        for j, right in enumerate(eligible):
            if i == j:
                continue
            value = matrix[index[left]][index[right]]
            dist[i][j] = 1.0 if value is None else max(0.0, min(2.0, 1.0 - value))
    records, _ = _cluster_from_distance(dist, max_k=max_k, exploratory=len(eligible) < 5)
    labels = [-1] * len(eligible)
    for record in records:
        for pos in record["members"]:
            labels[pos] = int(str(record["id"]).lstrip("C"))
    return labels


def _rolling_corr_stats(
    base_series: Dict[str, float],
    symbol_series: Dict[str, float],
    window: int = ROLLING_CORR_WINDOW,
    step: int = ROLLING_CORR_STEP,
) -> dict:
    """滚动窗口相关摘要（P3）：返回最新/均值/极值与窗口点数，不做外推。"""
    common = _common_dates(base_series, symbol_series, window * 3)
    if len(common) < window + 2:
        return {"status": "insufficient", "points": 0}
    base_ret = _log_returns([base_series[day] for day in common])
    ret = _log_returns([symbol_series[day] for day in common])
    values: List[float] = []
    for end in range(len(ret), window - 1, -step):
        value = _pearson(base_ret[end - window : end], ret[end - window : end])
        if value is not None:
            values.append(value)
    if not values:
        return {"status": "insufficient", "points": 0}
    return {
        "status": "ok",
        "points": len(values),
        "latest": _round(values[0]),
        "mean": _round(sum(values) / len(values)),
        "min": _round(min(values)),
        "max": _round(max(values)),
    }


def _granger_stats(
    base_series: Dict[str, float],
    symbol_series: Dict[str, float],
    max_lag: int = 2,
) -> dict:
    """Granger 因果检验（P3）：统计库缺失时显式 unavailable，不伪造 p 值。"""
    try:  # 可选依赖，避免因统计库缺失阻塞整页
        from statsmodels.tsa.stattools import grangercausalitytests
    except Exception:
        return {"status": "unavailable", "reason": "statsmodels_missing"}
    common = _common_dates(base_series, symbol_series, ANALYSIS_WINDOW)
    if len(common) < ANALYSIS_MIN_SAMPLES + 1:
        return {"status": "insufficient", "sample_n": max(0, len(common) - 1)}
    data = [
        [base, ret]
        for base, ret in zip(
            _log_returns([base_series[day] for day in common]),
            _log_returns([symbol_series[day] for day in common]),
            strict=True,
        )
    ]
    try:
        import contextlib
        import io

        # 不同 statsmodels 版本对 verbose 参数支持不一致，统一静默 stdout 后调用
        with contextlib.redirect_stdout(io.StringIO()):
            result = grangercausalitytests(data, maxlag=max_lag)
    except Exception:
        return {"status": "error", "reason": "granger_failed"}
    pvalues = {str(lag): _round(result[lag][0]["ssr_ftest"][1], 6) for lag in range(1, max_lag + 1)}
    valid = {lag: p for lag, p in pvalues.items() if p is not None}
    if not valid:
        return {"status": "error", "reason": "no_pvalue"}
    best_lag = min(valid, key=lambda lag: valid[lag])
    return {"status": "ok", "pvalues": pvalues, "min_p": valid[best_lag], "min_lag": int(best_lag)}


def _hier_dendrogram(dist: List[List[float]]) -> List[Tuple[float, int, int]]:
    """average linkage 层次聚类合并序列（O(n³)，n = 类成员数，规模有界）。"""
    n = len(dist)
    matrix = [row[:] for row in dist]
    sizes = dict.fromkeys(range(n), 1)
    active = list(range(n))
    merges: List[Tuple[float, int, int]] = []
    while len(active) > 1:
        best: Optional[Tuple[float, int, int]] = None
        for pos, left in enumerate(active):
            for right in active[pos + 1 :]:
                candidate = (matrix[left][right], left, right)
                if best is None or candidate[0] < best[0]:
                    best = candidate
        if best is None:
            break
        value, left, right = best
        merges.append((value, left, right))
        left_size, right_size = sizes[left], sizes[right]
        for other in active:
            if other in (left, right):
                continue
            merged = (matrix[left][other] * left_size + matrix[right][other] * right_size) / (
                left_size + right_size
            )
            matrix[left][other] = matrix[other][left] = merged
        sizes[left] = left_size + right_size
        active.remove(right)
    return merges


def _labels_from_groups(groups: List[List[int]], n: int) -> List[int]:
    labels = [0] * n
    for cluster_id, group in enumerate(sorted(groups, key=min)):
        for index in group:
            labels[index] = cluster_id
    return labels


def _cut_at_k(merges: List[Tuple[float, int, int]], n: int, k: int) -> List[int]:
    parent = list(range(n))

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for _, left, right in merges[: max(0, n - k)]:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left
    groups: Dict[int, List[int]] = {}
    for index in range(n):
        groups.setdefault(find(index), []).append(index)
    return _labels_from_groups(list(groups.values()), n)


def _cut_at_distance(merges: List[Tuple[float, int, int]], n: int, threshold: float) -> List[int]:
    parent = list(range(n))

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for value, left, right in merges:
        if value > threshold:
            break
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left
    groups: Dict[int, List[int]] = {}
    for index in range(n):
        groups.setdefault(find(index), []).append(index)
    return _labels_from_groups(list(groups.values()), n)


def _silhouette(dist: List[List[float]], labels: List[int]) -> Optional[float]:
    n = len(labels)
    unique = sorted(set(labels))
    if len(unique) < 2 or len(unique) >= n:
        return None
    scores: List[float] = []
    for i in range(n):
        same = [j for j in range(n) if j != i and labels[j] == labels[i]]
        if not same:
            scores.append(0.0)
            continue
        a = sum(dist[i][j] for j in same) / len(same)
        b = min(
            sum(dist[i][j] for j in range(n) if labels[j] == other)
            / max(1, sum(1 for j in range(n) if labels[j] == other))
            for other in unique
            if other != labels[i]
        )
        scores.append((b - a) / max(a, b) if max(a, b) > 0 else 0.0)
    return sum(scores) / n


def _cluster_from_distance(
    dist: List[List[float]],
    *,
    max_k: int,
    exploratory: bool = False,
    min_score: float = 0.15,
    threshold: float = 0.35,
) -> Tuple[List[dict], dict]:
    """层次聚类 → 簇 + 稳定性；silhouette 选 k，全低时按距离阈值切。"""
    n = len(dist)
    if n < 3:
        return [], {"method": "none", "score": None, "k": 0, "reason": "lt3"}
    merges = _hier_dendrogram(dist)
    best_labels: Optional[List[int]] = None
    best_score: Optional[float] = None
    best_k = 0
    method = "silhouette"
    for k in range(2, min(max_k, n - 1) + 1):
        labels = _cut_at_k(merges, n, k)
        score = _silhouette(dist, labels)
        if score is None:
            continue
        if best_score is None or score > best_score:
            best_score, best_labels, best_k = score, labels, k
    if best_labels is None or (best_score is not None and best_score < min_score):
        labels = _cut_at_distance(merges, n, threshold)
        count = len(set(labels))
        if 2 <= count <= min(max_k, n - 1):
            best_labels, best_k, method = labels, count, "threshold"
        elif best_labels is None:
            return [], {
                "method": "none",
                "score": _round(best_score),
                "k": 0,
                "reason": "no_separation",
            }
    if best_labels is None or best_k < 2:
        return [], {
            "method": method,
            "score": _round(best_score),
            "k": 0,
            "reason": "no_separation",
        }
    clusters = []
    for cluster_id in range(best_k):
        members = [index for index, label in enumerate(best_labels) if label == cluster_id]
        clusters.append(
            {
                "id": f"C{cluster_id + 1}",
                "size": len(members),
                "members": members,
                "exploratory": exploratory,
            }
        )
    return clusters, {"method": method, "score": _round(best_score), "k": best_k}


def _compute_cross_leader(
    anchors: List[str],
    series: Dict[str, Dict[str, float]],
    meta: Dict[str, dict],
) -> dict:
    """G1 六锚相关/Beta/下跌相关/滞后矩阵 + 龙头聚类 + 扩展区（SPY/NVDA）。"""
    rows: Dict[str, dict] = {}
    btc_series = series.get("BTC") or {}
    for symbol in anchors:
        common = _common_dates(series.get(symbol) or {}, btc_series, ANALYSIS_WINDOW)
        sample_n = max(0, len(common) - 1)
        info = meta.get(symbol) or {}
        rows[symbol] = {
            "status": "ok" if sample_n >= ANALYSIS_MIN_SAMPLES else "insufficient",
            "sample_n": sample_n,
            "cluster": None,
            "series_id": info.get("series_id"),
            "label": info.get("label"),
            "proxy": bool(info.get("proxy")),
        }

    corr_by_window = {
        str(window): _corr_matrix(anchors, series, window) for window in ANALYSIS_WINDOWS
    }

    pair_stats: Dict[Tuple[str, str], dict] = {}
    for base in anchors:
        for symbol in anchors:
            if base == symbol:
                continue
            pair_stats[(base, symbol)] = _pair_stats(
                series.get(base) or {}, series.get(symbol) or {}
            )

    def directional(key: str) -> dict:
        matrix: List[List[Optional[float]]] = []
        for i, response in enumerate(anchors):
            row: List[Optional[float]] = []
            for j, anchor in enumerate(anchors):
                if i == j:
                    row.append(1.0)
                    continue
                stats = pair_stats.get((anchor, response)) or {}
                row.append(stats.get(key) if stats.get("status") == "ok" else None)
            matrix.append(row)
        # 与 corr_matrix 一致按窗口分桶，前端统一按 window 读取
        return {str(ANALYSIS_WINDOW): {"symbols": anchors, "matrix": matrix}}

    size = len(anchors)
    best_lag: List[List[Optional[int]]] = [[None] * size for _ in range(size)]
    corr_at_best: List[List[Optional[float]]] = [[None] * size for _ in range(size)]
    t_arrive: List[List[Optional[int]]] = [[None] * size for _ in range(size)]
    for i, response in enumerate(anchors):
        for j, anchor in enumerate(anchors):
            if i == j:
                best_lag[i][j], corr_at_best[i][j], t_arrive[i][j] = 0, 1.0, 0
                continue
            stats = pair_stats.get((anchor, response)) or {}
            if stats.get("status") == "ok":
                best_lag[i][j] = stats.get("best_lag")
                corr_at_best[i][j] = stats.get("corr_at_best")
                t_arrive[i][j] = stats.get("t_arrive")

    ok_anchors = [symbol for symbol in anchors if rows[symbol]["status"] == "ok"]
    clusters: List[dict] = []
    stability = {"method": "none", "score": None, "k": 0, "reason": "lt3"}
    if len(ok_anchors) >= 3:
        base_matrix = corr_by_window[str(ANALYSIS_WINDOW)]
        index = {symbol: pos for pos, symbol in enumerate(base_matrix["symbols"])}
        profiles: List[List[float]] = []
        for symbol in ok_anchors:
            profile = []
            for other in ok_anchors:
                if other == symbol:
                    continue
                value = (
                    base_matrix["matrix"][index[symbol]][index[other]]
                    if symbol in index and other in index
                    else None
                )
                profile.append(0.0 if value is None else value)
            profiles.append(profile)
        dist = [[0.0] * len(profiles) for _ in profiles]
        for i in range(len(profiles)):
            for j in range(i + 1, len(profiles)):
                distance = math.sqrt(
                    sum((a - b) ** 2 for a, b in zip(profiles[i], profiles[j], strict=True))
                    / max(1, len(profiles[i]))
                )
                dist[i][j] = dist[j][i] = distance
        records, stability = _cluster_from_distance(
            dist,
            max_k=4,
            exploratory=len(ok_anchors) < len(anchors),
            threshold=0.5,
        )
        for record in records:
            record["members"] = [ok_anchors[pos] for pos in record["members"]]
            record["centroid"] = {}
            for symbol in record["members"]:
                rows[symbol]["cluster"] = record["id"]
        clusters = records

    extensions = []
    for symbol in CROSS_EXTENSIONS:
        info = meta.get(symbol) or {}
        common = _common_dates(series.get(symbol) or {}, btc_series, ANALYSIS_WINDOW)
        sample_n = max(0, len(common) - 1)
        corr: Dict[str, Optional[float]] = {}
        beta: Dict[str, Optional[float]] = {}
        for anchor in anchors:
            stats = _pair_stats(series.get(anchor) or {}, series.get(symbol) or {})
            corr[anchor] = stats.get("corr") if stats.get("status") == "ok" else None
            beta[anchor] = stats.get("beta") if stats.get("status") == "ok" else None
        extensions.append(
            {
                "symbol": symbol,
                "label": info.get("label") or symbol,
                "status": "ok" if sample_n >= ANALYSIS_MIN_SAMPLES else "insufficient",
                "sample_n": sample_n,
                "corr": corr,
                "beta": beta,
            }
        )

    rolling: Dict[str, dict] = {}
    granger: Dict[str, dict] = {}
    for base in ok_anchors:
        for symbol in ok_anchors:
            if base == symbol:
                continue
            key = f"{base}|{symbol}"
            rolling[key] = _rolling_corr_stats(series.get(base) or {}, series.get(symbol) or {})
            granger[key] = _granger_stats(series.get(base) or {}, series.get(symbol) or {})

    return {
        "anchors": anchors,
        "rows": rows,
        "corr_matrix": corr_by_window,
        "beta_matrix": directional("beta"),
        "down_corr_matrix": directional("down_corr"),
        "rolling_corr": {
            "window": ROLLING_CORR_WINDOW,
            "step": ROLLING_CORR_STEP,
            "pairs": rolling,
        },
        "granger": {"max_lag": 2, "pairs": granger},
        "lag_matrix": {
            str(ANALYSIS_WINDOW): {
                "symbols": anchors,
                "best_lag": best_lag,
                "corr_at_best": corr_at_best,
                "t_arrive": t_arrive,
            }
        },
        "clusters": clusters,
        "stability": stability,
        "extensions": extensions,
    }


def _compute_analysis(
    conn: sqlite3.Connection,
    asset_classes: Dict[str, dict],
    registry: Optional[Dict[str, dict]] = None,
) -> dict:
    """G2 两层分析：类内（成员 vs 本类龙头）+ 跨类（六龙头矩阵）。只读。"""
    from l1agg.leader_registry import G1_ANCHORS

    anchors = [str(symbol) for symbol in (G1_ANCHORS or {})]
    class_symbols: List[str] = []
    for cfg in (asset_classes or {}).values():
        leader = str(cfg.get("leader") or "")
        if leader:
            class_symbols.append(leader)
        class_symbols.extend(str(item) for item in (cfg.get("members") or []) if item)
    # 交易池 enabled 成员也进入序列加载，保证 pool_only 标的有分析行
    class_symbols.extend(str(symbol) for symbol in (registry or {}))
    symbols = list(dict.fromkeys(class_symbols + anchors + list(CROSS_EXTENSIONS)))
    series, meta = _load_series(conn, symbols)
    as_of = max((max(values) for values in series.values() if values), default=None)

    intra: List[dict] = []
    for class_id, cfg in (asset_classes or {}).items():
        leader = str(cfg.get("leader") or "")
        members = [str(item) for item in (cfg.get("members") or []) if item]
        if leader and leader not in members:
            members.insert(0, leader)
        # 交易池 enabled 成员即使不在 40 域名单，也纳入本类分析（与覆盖表 pool_only 口径一致）
        for symbol, token in (registry or {}).items():
            if CATEGORY_CLASS.get(token.get("category")) == class_id and symbol not in members:
                members.append(symbol)
        available = [symbol for symbol in members if series.get(symbol)]
        # 分析用龙头：SSoT 龙头缺数据时（如 cn_equity 的 CSI300 无 DAL 序列），
        # 退化到类内样本最长的可用成员，避免整类分析空白；仅影响分析层展示。
        analysis_leader = leader
        if not series.get(analysis_leader) and available:
            analysis_leader = max(available, key=lambda symbol: len(series[symbol]))
        market_anchor = MARKET_ANCHOR_BY_CLASS.get(class_id)
        rows: Dict[str, dict] = {}
        for symbol in available:
            if symbol == analysis_leader:
                stats = _self_stats(series[symbol])
            else:
                stats = _pair_stats(series.get(analysis_leader) or {}, series[symbol])
            stats["corr_market"] = None
            stats["beta_market"] = None
            stats["cluster"] = None
            if market_anchor and symbol != market_anchor:
                market = _pair_stats(series.get(market_anchor) or {}, series[symbol])
                if market["status"] == "ok":
                    stats["corr_market"] = market["corr"]
                    stats["beta_market"] = market["beta"]
            rows[symbol] = stats

        eligible = [symbol for symbol in available if rows[symbol]["status"] == "ok"]
        corr_by_window = {
            str(window): _corr_matrix(available, series, window) for window in ANALYSIS_WINDOWS
        }
        clusters: List[dict] = []
        stability = {"method": "none", "score": None, "k": 0, "reason": "no_data"}
        if eligible:
            index = {symbol: pos for pos, symbol in enumerate(available)}
            base_matrix = corr_by_window[str(ANALYSIS_WINDOW)]
            dist = [[0.0] * len(eligible) for _ in eligible]
            for i, left in enumerate(eligible):
                for j, right in enumerate(eligible):
                    if i == j:
                        continue
                    value = base_matrix["matrix"][index[left]][index[right]]
                    dist[i][j] = 1.0 if value is None else max(0.0, min(2.0, 1.0 - value))
            records, stability = _cluster_from_distance(
                dist,
                max_k=ANALYSIS_CLUSTER_K,
                exploratory=len(eligible) < 5,
            )
            for record in records:
                record["members"] = [eligible[pos] for pos in record["members"]]
                record["centroid"] = {}
                for symbol in record["members"]:
                    rows[symbol]["cluster"] = record["id"]
            clusters = records

        stability_windows: Dict[str, Optional[float]] = {}
        if len(eligible) >= 3:
            base_labels = _window_labels(
                available, eligible, corr_by_window[str(ANALYSIS_WINDOW)], ANALYSIS_CLUSTER_K
            )
            for window in ANALYSIS_WINDOWS:
                if window == ANALYSIS_WINDOW or str(window) not in corr_by_window:
                    continue
                stability_windows[f"{window}_vs_{ANALYSIS_WINDOW}"] = _adjusted_rand(
                    base_labels,
                    _window_labels(
                        available, eligible, corr_by_window[str(window)], ANALYSIS_CLUSTER_K
                    ),
                )
        pc1_explained = _pc1_explained(corr_by_window[str(ANALYSIS_WINDOW)])

        above_ma200 = 0
        positive = 0
        breadth_total = 0
        for symbol in eligible:
            breadth_total += 1
            closes = [series[symbol][day] for day in sorted(series[symbol])[-200:]]
            if len(closes) >= 200 and closes[-1] > sum(closes) / len(closes):
                above_ma200 += 1
            momentum = rows[symbol].get("momentum_60d")
            if momentum is not None and momentum > 0:
                positive += 1

        intra.append(
            {
                "class_id": class_id,
                "label": CLASS_LABELS.get(class_id, class_id),
                "leader": analysis_leader,
                "market_anchor": market_anchor if analysis_leader != market_anchor else None,
                "session": str(cfg.get("session") or ""),
                "members": available,
                "eligible": len(eligible),
                "rows": rows,
                "corr_matrix": corr_by_window,
                "clusters": clusters,
                "stability": stability,
                "stability_windows": stability_windows,
                "pc1_explained": pc1_explained,
                "breadth": {
                    "above_ma200": above_ma200,
                    "positive_momentum": positive,
                    "total": breadth_total,
                },
            }
        )

    return {
        "schema": "pool_analysis.v2",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": as_of,
        "method": "pearson_log_return_average_linkage",
        "windows": list(ANALYSIS_WINDOWS),
        "default_window": ANALYSIS_WINDOW,
        "min_samples": ANALYSIS_MIN_SAMPLES,
        "intra_class": intra,
        "cross_leader": _compute_cross_leader(anchors, series, meta),
    }


def _annotate_freshness(member: dict, as_of_date: Optional[date]) -> None:
    """逐序列新鲜度：以全池最新日为基准计算滞后天数，超阈值标记 stale（不篡改 status）。"""
    last = (member.get("span") or "").split("~")[-1]
    age: Optional[int] = None
    if as_of_date is not None and last:
        try:
            age = (as_of_date - date.fromisoformat(last)).days
        except ValueError:
            age = None
    member["last_date"] = last or None
    member["age_days"] = age
    member["stale"] = bool(age is not None and age > STALE_DAYS)


def build_payload(
    db_path: str = DB_PATH,
    registry_path: str = REGISTRY_PATH,
    min_days: int = MIN_DAYS,
) -> dict:
    from l1agg.leader_registry import ASSET_CLASSES, G1_ANCHORS

    registry_all = _load_registry(registry_path)
    # 契约：交易池成员 = enabled=true（disabled 不进入池，也不参与分析）
    registry = {s: t for s, t in registry_all.items() if t.get("enabled", True)}
    conn: Optional[sqlite3.Connection] = None
    if os.path.isfile(db_path):
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    cache: Dict[str, dict] = {}
    try:
        classes = []
        pool_only: Dict[str, list] = {}
        for class_id, cfg in (ASSET_CLASSES or {}).items():
            session = str(cfg.get("session") or "")
            member_sessions = cfg.get("member_sessions") or {}
            members = list(cfg.get("members") or [])
            leader = str(cfg.get("leader") or "")
            if leader and leader not in members:
                members.insert(0, leader)
            rows = []
            for symbol in members:
                role = "leader" if symbol == leader else "member"
                member_session = str(member_sessions.get(symbol) or session)
                rows.append(
                    _member(symbol, role, class_id, member_session, registry, conn, min_days, cache)
                )
            # 交易池里不属于 40 域该类成员名单的标的，归入其 category 对应大类（诚实标注 pool_only）
            for symbol, token in registry.items():
                target = CATEGORY_CLASS.get(token["category"])
                if target != class_id or symbol in members:
                    continue
                pool_only.setdefault(class_id, []).append(
                    _member(symbol, "member", class_id, session, registry, conn, min_days, cache)
                )
            classes.append(
                {
                    "id": class_id,
                    "label": CLASS_LABELS.get(class_id, class_id),
                    "leader": leader,
                    "g1_anchor": bool(G1_ANCHORS.get(leader)),
                    "session": session,
                    "members": rows + pool_only.get(class_id, []),
                }
            )

        pool = []
        for symbol, token in registry.items():
            class_id = CATEGORY_CLASS.get(token["category"]) or ""
            session = str((ASSET_CLASSES.get(class_id) or {}).get("session") or "")
            leader = str((ASSET_CLASSES.get(class_id) or {}).get("leader") or "")
            pool.append(
                _member(
                    symbol,
                    "leader" if symbol == leader else "member",
                    class_id,
                    session,
                    registry,
                    conn,
                    min_days,
                    cache,
                )
            )

        analysis = None
        if conn is not None:
            try:
                analysis = _compute_analysis(conn, ASSET_CLASSES, registry)
            except Exception:  # FAIL-OPEN：分析失败不影响基础代币池
                analysis = None
    finally:
        if conn is not None:
            conn.close()

    pool_status = [row["status"] for row in pool]
    spans = [row["span"].split("~")[-1] for row in cache.values() if row.get("span")]
    as_of = max(spans) if spans else None
    as_of_date = None
    if as_of:
        try:
            as_of_date = date.fromisoformat(as_of)
        except ValueError:
            as_of_date = None
    stale_symbols = set()
    for row in pool:
        _annotate_freshness(row, as_of_date)
        if row.get("stale"):
            stale_symbols.add(row["symbol"])
    for cls in classes:
        for row in cls["members"]:
            _annotate_freshness(row, as_of_date)
            if row.get("stale"):
                stale_symbols.add(row["symbol"])
    return {
        "schema": "visual_pool.v2",
        "ok": True,
        "as_of": as_of,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "min_days": min_days,
        "classification_source": "40-周期神经网络系统/asset_classes.py",
        "registry_source": registry_path,
        "classes": classes,
        "pool": pool,
        "analysis": analysis,
        "summary": {
            "class_total": len(classes),
            "pool_total": len(pool),
            "pool_available": pool_status.count("available"),
            "pool_partial": pool_status.count("partial"),
            "pool_missing": pool_status.count("missing"),
            "pool_no_source": pool_status.count("no_source"),
            "stale_total": len(stale_symbols),
            "stale_days": STALE_DAYS,
        },
    }


def _parse_args(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--days", type=int, default=0, help="保留参数位（当前只读全历史覆盖）")
    parser.add_argument("--json", action="store_true")
    args, _ = parser.parse_known_args(argv)
    return args


def main(argv=None) -> int:
    _parse_args(argv if argv is not None else sys.argv[1:])
    payload = build_payload()
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # FAIL-OPEN：前端显式降级
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                    "trace": traceback.format_exc(limit=3),
                    "classes": [],
                    "pool": [],
                    "summary": {},
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        sys.exit(0)
