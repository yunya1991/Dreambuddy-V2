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
import os
import sqlite3
import sys
import traceback
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.normpath(os.path.join(_SCRIPT_DIR, "..", ".."))
_L1_DIR = os.path.join(_REPO_ROOT, "54-L1架构能力聚合层")
if _L1_DIR not in sys.path:
    sys.path.insert(0, _L1_DIR)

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


def build_payload(
    db_path: str = DB_PATH,
    registry_path: str = REGISTRY_PATH,
    min_days: int = MIN_DAYS,
) -> dict:
    from l1agg.leader_registry import ASSET_CLASSES, G1_ANCHORS

    registry = _load_registry(registry_path)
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
