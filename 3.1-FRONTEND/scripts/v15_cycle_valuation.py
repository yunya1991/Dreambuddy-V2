#!/usr/bin/env python3
"""Tab2「周期估值策略」BFF 数据脚本（SPEC §6.1 的 P2 / P3 / P4）
================================================================

只读三处产物，输出一个 JSON（stdout 最后一行），供
``/api/trading-ranking/cycle-valuation`` 透传：

- ``allocation_plan.json``（40 域）→ P2 资产类别推荐（**仅作 /api/cycle/forecast 的回落**）
- BDSM 快照 ``bdsm_snapshot_*.json``（11 域）→ P3 估值模块排名
- ``data/shadow/select_*.jsonl``（14 域）→ P4 技术指标排名

硬约束
------
- **只读**：不建目录、不写任何文件。
- **不 import 11/40 域代码**（B-001），不新增 ``sys.path.insert``（B-003），纯标准库。
- **不重算决策量**：不产出 ``k_class`` / ``k_coin`` / ``k_global``，不重新计算分位数，
  只做契约里写死的字段提取与 ``V = clamp((50 − percentile)/50)`` 变换。
- **``direction`` 一律不出现**（契约 forbidden），也不输出价格目标/预期收益。
- **FAIL-OPEN**：任一上游缺失 → 该区块 ``status=unavailable`` + 原因码，退出码仍为 0。

可选环境变量：``V15_ALLOC_PLAN_PATH`` / ``V15_VALUATION_SNAPSHOT_DIR`` / ``V15_SHADOW_DIR``。
"""

from __future__ import annotations

import glob
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_ALLOC_PLAN = ROOT / "40-周期神经网络系统" / "allocation_plan.json"
DEFAULT_SNAPSHOT_DIR = ROOT / "11-易经推理系统" / ".workbuddy" / "bdsm"
DEFAULT_SHADOW_DIR = ROOT / "14-V15经典马丁策略" / "data" / "shadow"

SCHEMA = "cycle_valuation_view.v1"
ALLOC_SCHEMA = "allocation_plan.v1"
V2_SCHEMA = "valuation_v2.snapshot.v1"
MCP_SCHEMA = "market_cap_percentile.v1"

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


def build_technical(shadow_dir):
    rec, err = _latest_shadow_line(shadow_dir)
    if rec is None:
        return {
            "status": "unavailable",
            "reason": err,
            "as_of": None,
            "coins": [],
            "total_ranked": 0,
        }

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
    rows.sort(key=lambda r: (-r["tech_conf"], str(r["symbol"])))

    return {
        "status": "ok" if rows else "unavailable",
        "reason": None if rows else "no_tech_signal",
        "as_of": rec.get("ts"),
        "coins": rows[:TOP_N],
        "total_ranked": len(rows),
    }


# ── 组装 ────────────────────────────────────────────────────────────────


def build_payload():
    alloc_path = os.environ.get("V15_ALLOC_PLAN_PATH") or DEFAULT_ALLOC_PLAN
    snapshot_dir = os.environ.get("V15_VALUATION_SNAPSHOT_DIR") or DEFAULT_SNAPSHOT_DIR
    shadow_dir = os.environ.get("V15_SHADOW_DIR") or DEFAULT_SHADOW_DIR

    allocation = build_allocation(alloc_path)

    # 币池：与 14 域 V15_COINS 同源（.env.common），此处只做展示用抽样
    coins_env = os.environ.get("V15_COINS", "BTC,ETH,SOL,UNI,LINK,ZEC,HYPE,AVAX,ADA")
    coins = [c.strip().upper() for c in coins_env.split(",") if c.strip()]

    valuation = build_valuation(snapshot_dir, coins)
    technical = build_technical(shadow_dir)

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
