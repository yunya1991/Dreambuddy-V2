#!/usr/bin/env python3
"""Tab2「周期估值策略」BFF 数据脚本（SPEC §6.1 的 P2 / P3 / P4）
================================================================

只读四处产物，输出一个 JSON（stdout 最后一行），供
``/api/trading-ranking/cycle-valuation`` 透传：

- ``allocation_plan.json``（40 域）→ P2 资产类别推荐（**仅作 /api/cycle/forecast 的回落**）
- BDSM 快照 ``bdsm_snapshot_*.json``（11 域）→ P3 估值模块排名
- ``data/shadow/select_*.jsonl``（14 域）→ P4 技术指标排名（首选）
- ``data/v15_coin_pool.json``（14 域）→ P4 币集合（池为 SSoT）
- ``GET http://127.0.0.1:8771/api/v15-ct/decisions``（14 域 v15-api，HTTP 只读）
  → P4 技术指标排名（影子日志缺失时的回落，云端 ``V15_SELECT_MODE=off`` 常态）

硬约束
------
- **只读**：不建目录、不写任何文件。
- **不 import 11/40 域代码**（B-001），不新增 ``sys.path.insert``（B-003），纯标准库。
- **不重算决策量**：不产出 ``k_class`` / ``k_coin`` / ``k_global``，不重新计算分位数，
  只做契约里写死的字段提取与 ``V = clamp((50 − percentile)/50)`` 变换。
- **``direction`` 一律不出现**（契约 forbidden），也不输出价格目标/预期收益。
- **FAIL-OPEN**：任一上游缺失 → 该区块 ``status=unavailable`` + 原因码，退出码仍为 0。

可选环境变量：``V15_ALLOC_PLAN_PATH`` / ``V15_VALUATION_SNAPSHOT_DIR`` / ``V15_SHADOW_DIR`` /
``V15_COIN_POOL_PATH`` / ``V15_API_BASE`` / ``V15_TECH_API_TIMEOUT``。
"""

from __future__ import annotations

import glob
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_ALLOC_PLAN = ROOT / "40-周期神经网络系统" / "allocation_plan.json"
DEFAULT_SNAPSHOT_DIR = ROOT / "11-易经推理系统" / ".workbuddy" / "bdsm"
DEFAULT_SHADOW_DIR = ROOT / "14-V15经典马丁策略" / "data" / "shadow"
DEFAULT_POOL_PATH = ROOT / "14-V15经典马丁策略" / "data" / "v15_coin_pool.json"
DEFAULT_API_BASE = "http://127.0.0.1:8771"
DEFAULT_TECH_TIMEOUT = 45.0

SCHEMA = "cycle_valuation_view.v1"
ALLOC_SCHEMA = "allocation_plan.v1"
V2_SCHEMA = "valuation_v2.snapshot.v1"
MCP_SCHEMA = "market_cap_percentile.v1"
POOL_SCHEMA = "v15_coin_pool.v1"

TIER_PRIORITY = {"L1": 0, "L0.5": 1, "L2": 2, "L3": 3}
MIDPOINT = 50.0
MIN_WINDOW_DAYS = 90
TOP_N = 5
CLASS_KEY = "CRYPTO"


def _now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def _read_json(path):
    p = Path(path)
    if not p.exists():
        return None, "missing"
    try:
        with open(p, "r", encoding="utf-8") as fh:  # 只读
            return json.load(fh), None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, "bad_json"
    except OSError:
        return None, "missing"


# ── P2：资产类别推荐（仅在 /api/cycle/forecast 不可用时作为回落） ──────


def build_allocation(path):
    raw, err = _read_json(path)
    if raw is None:
        return {"status": "unavailable", "reason": f"alloc_{err}", "classes": []}
    if not isinstance(raw, dict) or raw.get("schema") != ALLOC_SCHEMA:
        return {"status": "unavailable", "reason": "alloc_schema_mismatch", "classes": []}

    rel = raw.get("rel_delta") if isinstance(raw.get("rel_delta"), dict) else {}
    saa = raw.get("saa") if isinstance(raw.get("saa"), dict) else {}
    target = raw.get("target") if isinstance(raw.get("target"), dict) else {}
    band = raw.get("band") if isinstance(raw.get("band"), dict) else {}

    rows = []
    for asset, delta in rel.items():
        if not isinstance(delta, (int, float)):
            continue
        rows.append(
            {
                "asset": asset,
                "rel_delta": round(float(delta), 6),
                "target_pct": round(float(target.get(asset) or 0.0), 4),
                "saa_pct": round(float(saa.get(asset) or 0.0), 4),
            }
        )
    # 展示切片：按 rel_delta 降序取前 5（SPEC §6.1 P2「按 rel_delta 降序 Top5」）
    rows.sort(key=lambda r: (-r["rel_delta"], r["asset"]))

    return {
        "status": "ok",
        "reason": None,
        "as_of_quarter": raw.get("as_of_quarter"),
        "generated_at": raw.get("generated_at"),
        "saa_version": raw.get("saa_version"),
        "prior_level": raw.get("prior_level"),
        "band": {"status": band.get("status"), "hit": list(band.get("hit") or [])},
        "classes": rows[:TOP_N],
        "total_classes": len(rows),
    }


# ── P3：估值模块排名（分级分组 → 取前 5，None 组不参与） ───────────────


def _v_from_percentile(pct):
    return _clamp((MIDPOINT - float(pct)) / MIDPOINT, -1.0, 1.0)


def _resolve_l1(node):
    v2 = node.get("valuation_v2") if isinstance(node, dict) else None
    if not isinstance(v2, dict) or v2.get("schema") != V2_SCHEMA:
        return None
    if v2.get("status") not in ("shadow", "active"):
        return None
    degraded = v2.get("degraded")
    if isinstance(degraded, list) and "v2_not_enabled" in degraded:
        return None
    pct = v2.get("fundamental_valuation_percentile")
    if not isinstance(pct, (int, float)):
        return None
    return float(pct)


def _resolve_l05(item):
    if not isinstance(item, dict):
        return None
    pct = item.get("percentile")
    window = item.get("window_days")
    samples = item.get("samples")
    if not isinstance(pct, (int, float)):
        return None
    enough = (
        isinstance(window, int)
        and window >= MIN_WINDOW_DAYS
        and isinstance(samples, int)
        and samples >= window
    )
    if not enough:
        return None
    if float(pct) == MIDPOINT:
        return None  # 无覆盖时 50.0 不可区分，判中性歧义，不排行
    return float(pct)


def _null_reason(node):
    """tier 为空时给前端一个可读原因码。"""
    v2 = node.get("valuation_v2") if isinstance(node, dict) else None
    if isinstance(v2, dict) and v2.get("status") == "disabled":
        return (
            "neutral_ambiguous"
            if v2.get("fundamental_valuation_percentile") == MIDPOINT
            else "no_series"
        )
    return "no_series"


def _latest_snapshot(snapshot_dir):
    files = sorted(glob.glob(str(Path(snapshot_dir) / "bdsm_snapshot_*.json")))
    return Path(files[-1]) if files else None


def build_valuation(snapshot_dir, coins):
    latest = _latest_snapshot(snapshot_dir)
    if latest is None:
        return {
            "status": "unavailable",
            "reason": "val_no_snapshot",
            "as_of": None,
            "coins": [],
            "total_ranked": 0,
        }

    raw, err = _read_json(latest)
    if raw is None:
        return {
            "status": "unavailable",
            "reason": f"val_{err}",
            "as_of": None,
            "coins": [],
            "total_ranked": 0,
        }
    if not isinstance(raw, dict):
        return {
            "status": "unavailable",
            "reason": "val_bad_json",
            "as_of": None,
            "coins": [],
            "total_ranked": 0,
        }

    mcp = raw.get("market_cap_percentile")
    l05 = {}
    if isinstance(mcp, dict) and mcp.get("schema") == MCP_SCHEMA:
        for item in mcp.get("items") or []:
            if isinstance(item, dict) and isinstance(item.get("symbol"), str):
                l05[item["symbol"]] = item

    nodes = raw.get("coins") if isinstance(raw.get("coins"), dict) else {}
    rows = []
    for symbol in coins:
        node = nodes.get(symbol) if isinstance(nodes.get(symbol), dict) else {}

        pct = _resolve_l1(node)
        if pct is not None:
            rows.append(
                {
                    "symbol": symbol,
                    "tier": "L1",
                    "v": round(_v_from_percentile(pct), 6),
                    "percentile": round(pct, 4),
                    "reason": None,
                }
            )
            continue

        pct = _resolve_l05(l05.get(symbol))
        if pct is not None:
            rows.append(
                {
                    "symbol": symbol,
                    "tier": "L0.5",
                    "v": round(_v_from_percentile(pct), 6),
                    "percentile": round(pct, 4),
                    "reason": None,
                }
            )
            continue

        rows.append(
            {
                "symbol": symbol,
                "tier": None,
                "v": None,
                "percentile": None,
                "reason": _null_reason(node),
            }
        )

    valued = [r for r in rows if r["tier"] is not None]
    valued.sort(key=lambda r: (TIER_PRIORITY.get(r["tier"], 9), -(r["v"] or 0.0)))
    top = valued[:TOP_N]

    return {
        "status": "ok" if valued else "unavailable",
        "reason": None if valued else "val_all_disabled",
        "as_of": raw.get("snapshot_date"),
        "coins": top,
        "total_ranked": len(valued),
    }


# ── P4：技术指标排名（只展示，不回流决策） ─────────────────────────────


def load_pool_coins(pool_path=None):
    """读 14 域动态币池：``pool``（交易池）+ ``watchlist``（美股观察池）。

    返回 ``(coins, watchlist, reason)``；池文件缺失/损坏 → ``([], [], reason)``。
    ``watchlist`` 只用于 P4 展示，**不进入** ``pool``（下单侧不读它）。
    """
    path = Path(pool_path or os.environ.get("V15_COIN_POOL_PATH") or DEFAULT_POOL_PATH)
    raw, err = _read_json(path)
    if raw is None:
        return [], [], f"pool_{err}"
    if not isinstance(raw, dict) or raw.get("schema") != POOL_SCHEMA:
        return [], [], "pool_schema_mismatch"
    pool = raw.get("pool")
    if not isinstance(pool, list) or not pool:
        return [], [], "pool_malformed"
    coins = [c.strip().upper() for c in pool if isinstance(c, str) and c.strip()]
    watchlist = _coin_names(raw.get("watchlist"))
    return coins, [c for c in watchlist if c not in set(coins)], None


def _coin_names(raw):
    """``watchlist`` 宽松解析：元素可为字符串或 ``{"coin": ...}`` 字典。"""
    if not isinstance(raw, list):
        return []
    items = [it.get("coin") if isinstance(it, dict) else it for it in raw]
    return list(
        dict.fromkeys(str(c).strip().upper() for c in items if isinstance(c, str) and c.strip())
    )


def _latest_shadow_line(shadow_dir):
    files = sorted(glob.glob(str(Path(shadow_dir) / "select_*.jsonl")))
    if not files:
        return None, "shadow_missing"
    try:
        with open(files[-1], "r", encoding="utf-8") as fh:  # 只读
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
    except OSError:
        return None, "shadow_missing"
    if not lines:
        return None, "shadow_empty"
    try:
        return json.loads(lines[-1]), None
    except json.JSONDecodeError:
        return None, "shadow_bad_json"


def _rows_from_shadow(rec):
    rows = []
    for coin in rec.get("coins") or []:
        if not isinstance(coin, dict):
            continue
        conf = coin.get("tech_conf")
        if not isinstance(conf, (int, float)):
            continue
        rows.append(
            {
                "symbol": coin.get("c"),
                "tech_conf": int(conf),
                "tech_tier": coin.get("tech_tier"),
                "tech_main": coin.get("tech_main"),
            }
        )
    return rows


def _fetch_decisions(api_base=None, timeout=None):
    """读 14 域 v15-api 的实时决策（HTTP 只读）。失败返回 ``(None, reason)``。"""
    base = (api_base or os.environ.get("V15_API_BASE") or DEFAULT_API_BASE).rstrip("/")
    try:
        timeout = float(timeout or os.environ.get("V15_TECH_API_TIMEOUT") or DEFAULT_TECH_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_TECH_TIMEOUT
    try:
        with urllib.request.urlopen(f"{base}/api/v15-ct/decisions", timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None, "tech_api_unavailable"
    decisions = body.get("decisions") if isinstance(body, dict) else None
    if not isinstance(decisions, list):
        return None, "tech_api_bad_json"
    return decisions, None


def _rows_from_decisions(decisions, coins):
    """把 v15-api 决策映射到 P4 契约字段（``tech_tier`` / ``tech_main`` 透传，零重算）。"""
    allowed = {c.upper() for c in coins} if coins else None
    rows = []
    for item in decisions or []:
        if not isinstance(item, dict):
            continue
        symbol = item.get("symbol")
        if not isinstance(symbol, str) or not symbol.strip():
            continue
        symbol = symbol.strip().upper()
        if allowed is not None and symbol not in allowed:
            continue
        conf = item.get("confidence")
        if not isinstance(conf, (int, float)):
            continue
        row = {
            "symbol": symbol,
            "tech_conf": int(conf),
            "tech_tier": item.get("tier"),
            "tech_main": item.get("trend_signal") or item.get("action"),
        }
        if isinstance(item.get("asset_class"), str):
            row["asset_class"] = item["asset_class"]
        rows.append(row)
    return rows


def build_technical(shadow_dir, coins=None, api_base=None):
    """P4：影子日志优先；缺失时回落 14 域 v15-api 实时决策（云端 ``mode=off`` 常态）。

    两条来源都不可用 → ``status=unavailable`` + 原因码，退出码仍为 0（FAIL-OPEN）。
    """
    rec, shadow_err = _latest_shadow_line(shadow_dir)
    rows = _rows_from_shadow(rec) if isinstance(rec, dict) else []
    source = "shadow"
    as_of = rec.get("ts") if isinstance(rec, dict) else None
    reason = None

    if not rows:
        decisions, api_err = _fetch_decisions(api_base)
        rows = _rows_from_decisions(decisions, coins)
        source = "decisions"
        as_of = _now_iso() if rows else None
        reason = None if rows else (api_err or shadow_err)

    rows.sort(key=lambda r: (-r["tech_conf"], str(r["symbol"])))

    return {
        "status": "ok" if rows else "unavailable",
        "reason": reason,
        "source": source,
        "as_of": as_of,
        "coins": rows[:TOP_N],
        "total_ranked": len(rows),
    }


# ── 组装 ────────────────────────────────────────────────────────────────


def build_payload():
    alloc_path = os.environ.get("V15_ALLOC_PLAN_PATH") or DEFAULT_ALLOC_PLAN
    snapshot_dir = os.environ.get("V15_VALUATION_SNAPSHOT_DIR") or DEFAULT_SNAPSHOT_DIR
    shadow_dir = os.environ.get("V15_SHADOW_DIR") or DEFAULT_SHADOW_DIR

    allocation = build_allocation(alloc_path)

    # 币集合：14 域动态币池为 SSoT；池不可用时回落 V15_COINS env（本地无池常态）
    coins, watchlist, _pool_err = load_pool_coins()
    if not coins:
        coins_env = os.environ.get("V15_COINS", "BTC,ETH,SOL,UNI,LINK,ZEC,HYPE,AVAX,ADA")
        coins = [c.strip().upper() for c in coins_env.split(",") if c.strip()]
        watchlist = []

    valuation = build_valuation(snapshot_dir, coins)
    # P4 技术排名：交易池 + 美股观察池（观察池仅展示，不影响下单）
    technical = build_technical(shadow_dir, coins=list(coins) + list(watchlist))

    reasons = []
    for _block, code in (
        ("allocation", allocation.get("reason")),
        ("valuation", valuation.get("reason")),
        ("technical", technical.get("reason")),
    ):
        if code:
            reasons.append(code)

    return {
        "success": True,
        "schema": SCHEMA,
        "generated_at": _now_iso(),
        "degraded": bool(reasons),
        "degraded_reasons": reasons,
        "allocation": allocation,
        "valuation": valuation,
        "technical": technical,
    }


def main():
    payload = build_payload()
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
