#!/usr/bin/env python3
"""visual_pool.py — 代币池 / 资产类别覆盖快照（G2-0，只读）。

分类口径唯一来源：40 域 `asset_classes.py`（ASSET_CLASSES / G1_ANCHORS）。
交易池唯一来源：`config/token_registry.json`（enabled + category + name）。
数据覆盖唯一来源：DAL `mm_metrics`（不重算任何统计量）。

输出契约（`visual_pool.v1`）：
  {
    ok, as_of, generated_at, min_days,
    classes: [{id, label, leader, g1_anchor, session, members: [member...]}],
    pool: [member...],
    summary: {pool_total, pool_available, pool_partial, pool_missing, ...}
  }

member 字段：symbol/label/role/class/session/in_pool/pool_name/pool_category/
pool_enabled/risk_flag/status/sample_n/span/source/proxy/tokenized/degraded_reason。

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
from datetime import datetime, timezone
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

# 分析层口径（SPEC-20261210-代币池G2聚类与相关分析）
ANALYSIS_LOOKBACK_DAYS = 260
ANALYSIS_WINDOW = 120
ANALYSIS_MIN_SAMPLES = 60
ANALYSIS_CLUSTER_K = 4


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


def _resolve_symbol(
    conn: Optional[sqlite3.Connection],
    symbol: str,
    session: str,
    min_days: int,
    cache: Dict[str, dict],
) -> dict:
    """逐标的解析覆盖状态（memoized）；绑定优先，其次按 price 契约回退。"""
    if symbol in cache:
        return cache[symbol]
    from l1agg.leader_registry import resolve

    binding = resolve(symbol)
    if binding is not None:
        sub, metric = binding.sub_category, binding.metric_name
        proxy, tokenized, label = binding.proxy, binding.tokenized, binding.label
    else:
        sub, metric = symbol, "close_usd"
        proxy, tokenized, label = False, False, symbol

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


def _load_close_series(
    conn: Optional[sqlite3.Connection],
    symbols: List[str],
    lookback_days: int = ANALYSIS_LOOKBACK_DAYS,
) -> Dict[str, Dict[str, float]]:
    """读取最近 lookback_days 的日线收盘（sub_category=symbol, metric=close_usd）。"""
    out: Dict[str, Dict[str, float]] = {}
    for symbol in symbols:
        series: Dict[str, float] = {}
        if conn is not None:
            try:
                rows = conn.execute(
                    "SELECT date(timestamp,'unixepoch') AS d, metric_value FROM mm_metrics "
                    "WHERE sub_category = ? AND metric_name = 'close_usd' AND metric_value > 0 "
                    "ORDER BY timestamp DESC LIMIT ?",
                    (symbol, lookback_days * 2),
                ).fetchall()
            except sqlite3.Error:
                rows = []
            for day, value in reversed(rows):
                if day and value is not None:
                    series[str(day)] = float(value)
        out[symbol] = series
    return out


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


def _metrics(
    base_ret: List[float],
    ret: List[float],
    closes: List[float],
    min_samples: int = ANALYSIS_MIN_SAMPLES,
) -> dict:
    n = len(ret)
    empty = {
        "status": "insufficient",
        "corr_btc": None,
        "beta_btc": None,
        "down_corr_btc": None,
        "vol_annual": None,
        "momentum_60d": None,
        "sample_n": n,
    }
    if n < min_samples:
        return empty
    corr = _pearson(base_ret, ret)
    beta = _beta(base_ret, ret)
    down_corr = None
    if _np is not None:
        x = _np.asarray(base_ret, dtype=float)
        y = _np.asarray(ret, dtype=float)
        mask = (x < 0) & (y < 0)
        if int(mask.sum()) >= 10:
            down_corr = _pearson(x[mask].tolist(), y[mask].tolist())
        vol = float(_np.std(y, ddof=1) * math.sqrt(252)) if n > 1 else None
    else:
        vols = ret
        mean = sum(vols) / len(vols)
        var = sum((v - mean) ** 2 for v in vols) / (len(vols) - 1)
        vol = math.sqrt(var) * math.sqrt(252)
    momentum = closes[-1] / closes[-61] - 1 if len(closes) > 61 else None
    return {
        "status": "ok",
        "corr_btc": _round(corr),
        "beta_btc": _round(beta),
        "down_corr_btc": _round(down_corr),
        "vol_annual": _round(vol),
        "momentum_60d": _round(momentum),
        "sample_n": n,
    }


def _log_returns(closes: List[float]) -> List[float]:
    return [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]


def _compute_analysis(
    conn: sqlite3.Connection,
    pool: List[dict],
    asset_classes: Dict[str, dict],
    *,
    window: int = ANALYSIS_WINDOW,
    min_samples: int = ANALYSIS_MIN_SAMPLES,
    k: int = ANALYSIS_CLUSTER_K,
) -> dict:
    """池内相关性/Beta/下跌相关 + KMeans 风格聚类 + 相关性矩阵（只读）。"""
    symbols = [row["symbol"] for row in pool]
    leaders = {
        str((asset_classes.get(row.get("class") or "") or {}).get("leader") or "BTC")
        for row in pool
    }
    fetch_symbols = list(dict.fromkeys(symbols + ["BTC"] + sorted(leaders)))
    series = _load_close_series(conn, fetch_symbols)

    anchor_name = "BTC"
    anchor_series = series.get(anchor_name) or {}
    anchor_dates = sorted(anchor_series)[-window:] if anchor_series else []
    empty = {
        "schema": "pool_analysis.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "anchor": anchor_name,
        "method": "pearson_log_return",
        "window": {
            "days": window,
            "min_samples": min_samples,
            "start": anchor_dates[0] if anchor_dates else None,
            "end": anchor_dates[-1] if anchor_dates else None,
        },
        "k": 0,
        "eligible": 0,
        "rows": {},
        "clusters": [],
        "corr_matrix": {"symbols": [], "matrix": []},
    }
    if not anchor_dates:
        return empty

    rows: Dict[str, dict] = {}
    for row in pool:
        symbol = row["symbol"]
        symbol_series = series.get(symbol) or {}
        common = [day for day in anchor_dates if day in symbol_series]
        base_closes = [anchor_series[day] for day in common]
        closes = [symbol_series[day] for day in common]
        base_ret = _log_returns(base_closes) if len(common) > 1 else []
        ret = _log_returns(closes) if len(common) > 1 else []
        metrics = _metrics(base_ret, ret, closes, min_samples)

        class_id = row.get("class") or ""
        leader = str((asset_classes.get(class_id) or {}).get("leader") or "")
        leader_metrics = {
            "corr_leader": None,
            "beta_leader": None,
            "down_corr_leader": None,
            "leader": leader or None,
        }
        if leader and leader != symbol:
            leader_series = series.get(leader) or {}
            l_common = [
                day for day in anchor_dates if day in leader_series and day in symbol_series
            ]
            if len(l_common) > 1:
                l_closes = [leader_series[day] for day in l_common]
                s_closes = [symbol_series[day] for day in l_common]
                l_ret = _log_returns(l_closes)
                s_ret = _log_returns(s_closes)
                if len(l_ret) >= min_samples:
                    leader_metrics["corr_leader"] = _round(_pearson(l_ret, s_ret))
                    leader_metrics["beta_leader"] = _round(_beta(l_ret, s_ret))
                    if _np is not None:
                        lx = _np.asarray(l_ret, dtype=float)
                        sy = _np.asarray(s_ret, dtype=float)
                        mask = (lx < 0) & (sy < 0)
                        if int(mask.sum()) >= 10:
                            leader_metrics["down_corr_leader"] = _round(
                                _pearson(lx[mask].tolist(), sy[mask].tolist())
                            )

        rows[symbol] = {
            **metrics,
            **leader_metrics,
            "cluster": None,
        }

    # 聚类：仅 5 维特征全非空的 ok 行参与
    features = ("corr_btc", "beta_btc", "down_corr_btc", "vol_annual", "momentum_60d")
    eligible = [
        symbol
        for symbol, row in rows.items()
        if row.get("status") == "ok" and all(row.get(key) is not None for key in features)
    ]
    clusters: List[dict] = []
    k_eff = 0
    if _np is not None and eligible:
        matrix = _np.asarray(
            [[rows[symbol][key] for key in features] for symbol in eligible], dtype=float
        )
        means = matrix.mean(axis=0)
        stds = matrix.std(axis=0)
        stds = _np.where(stds == 0, 1.0, stds)
        scaled = (matrix - means) / stds
        k_eff = 1 if len(eligible) < 3 else min(k, len(eligible) - 1)
        labels: List[int]
        if k_eff <= 1:
            labels = [0] * len(eligible)
        else:
            try:
                from classic_pipeline.c1_universe.universe import _universe_kmeans_assign

                labels = [int(v) for v in _universe_kmeans_assign(scaled, k=k_eff, iters=30)]
            except Exception:
                labels = [0] * len(eligible)
                k_eff = 1
        for symbol, label in zip(eligible, labels, strict=True):
            rows[symbol]["cluster"] = f"C{label + 1}"
        for label in sorted(set(labels)):
            members = [
                symbol for symbol, value in zip(eligible, labels, strict=True) if value == label
            ]
            centroid = {}
            for idx, key in enumerate(features):
                centroid[key] = round(
                    float(_np.mean([matrix[eligible.index(s), idx] for s in members])), 4
                )
            clusters.append(
                {
                    "id": f"C{label + 1}",
                    "size": len(members),
                    "members": members,
                    "centroid": centroid,
                }
            )

    # 相关性矩阵：仅 ok 行两两计算，缺失对为 null
    matrix_symbols = [symbol for symbol in symbols if rows.get(symbol, {}).get("status") == "ok"]
    corr_matrix: List[List[Optional[float]]] = []
    for i, left in enumerate(matrix_symbols):
        row: List[Optional[float]] = []
        for j, right in enumerate(matrix_symbols):
            if i == j:
                row.append(1.0)
            elif j < i:
                row.append(corr_matrix[j][i])
            else:
                l_series = series.get(left) or {}
                r_series = series.get(right) or {}
                common = [day for day in anchor_dates if day in l_series and day in r_series]
                if len(common) > min_samples:
                    l_ret = _log_returns([l_series[day] for day in common])
                    r_ret = _log_returns([r_series[day] for day in common])
                    row.append(_round(_pearson(l_ret, r_ret)))
                else:
                    row.append(None)
        corr_matrix.append(row)

    return {
        **empty,
        "k": k_eff,
        "eligible": len(eligible),
        "rows": rows,
        "clusters": clusters,
        "corr_matrix": {"symbols": matrix_symbols, "matrix": corr_matrix},
    }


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
            members = list(cfg.get("members") or [])
            leader = str(cfg.get("leader") or "")
            if leader and leader not in members:
                members.insert(0, leader)
            rows = []
            for symbol in members:
                role = "leader" if symbol == leader else "member"
                rows.append(
                    _member(symbol, role, class_id, session, registry, conn, min_days, cache)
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
        if conn is not None and pool:
            try:
                analysis = _compute_analysis(conn, pool, ASSET_CLASSES)
            except Exception:  # FAIL-OPEN：分析失败不影响基础代币池
                analysis = None
    finally:
        if conn is not None:
            conn.close()

    pool_status = [row["status"] for row in pool]
    spans = [row["span"].split("~")[-1] for row in cache.values() if row.get("span")]
    return {
        "schema": "visual_pool.v1",
        "ok": True,
        "as_of": max(spans) if spans else None,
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
