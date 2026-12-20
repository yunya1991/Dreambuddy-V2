"""T1.3 RED→GREEN：valuation_reader 单测

依据 11 域契约：
- bdsm_snapshot_consumer_contract v1.0.0-draft
- valuation_ranking_view_contract v1.0.0-draft

结构要点：估值字段在 ``coins.{SYM}.valuation_v2``，不在快照顶层。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
COINS = ["BTC", "ETH", "LINK"]


def _v2(status="disabled", pct=50.0, degraded=None, schema="valuation_v2.snapshot.v1"):
    return {
        "schema": schema,
        "status": status,
        "peer_group": "crypto.l1_btc",
        "leader": "BTC",
        "fundamental_valuation_percentile": pct,
        "technical_extension_percentile": 0.0,
        "evidence_confidence": 0.625,
        "normalized_revenue": {},
        "degraded": ["v2_not_enabled"] if degraded is None else degraded,
    }


def _snap(*, date="2026-12-20", per_coin=None, mcp=None, health=None, age_days=1):
    coins = per_coin or {
        c: {"available": True, "score": 0.5, "rank": 1, "phase": "neutral", "valuation_v2": _v2()}
        for c in COINS
    }
    payload = {
        "snapshot_date": date,
        "generated_at": (NOW - timedelta(days=age_days)).isoformat(),
        "version": "1.0",
        "neutral_fallback_reason": None,
        "coins": coins,
        "sector_valuation_summary": {
            "generated_at": None,
            "waterlines": [],
            "top_opportunities": [],
            "overheat_sectors": [],
        },
        "valuation_inputs": {},
        "valuation_health": health
        or {
            "status": "degraded",
            "total_coins": 3,
            "available_coins": 3,
            "neutral_coins": 3,
            "non_neutral_coins": 0,
            "coverage_ratio": 0.0,
            "neutral_all": True,
            "stale": False,
            "age_hours": 24.0,
        },
    }
    if mcp is not None:
        payload["market_cap_percentile"] = mcp
    return payload


def _mcp(items, schema="market_cap_percentile.v1"):
    return {"schema": schema, "generated_at": NOW.isoformat(), "items": items}


def _item(sym, pct, samples=365, window=365):
    return {
        "symbol": sym,
        "percentile": pct,
        "samples": samples,
        "window_days": window,
        "as_of": "2026-12-20",
    }


def _write(tmp_path: Path, payload, name="bdsm_snapshot_20261220.json") -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


# ① 无快照
def test_no_snapshot(tmp_path):
    from lib.valuation_reader import read_valuation

    v = read_valuation(tmp_path, COINS, now=NOW)
    assert all(c.tier is None for c in v.coins.values())
    assert "val_no_snapshot" in v.degraded


# ② 按文件名取最新
def test_reads_latest_by_filename(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(
        tmp_path,
        _snap(date="2026-12-18", mcp=_mcp([_item("BTC", 10.0)])),
        name="bdsm_snapshot_20261218.json",
    )
    _write(
        tmp_path,
        _snap(date="2026-12-20", mcp=_mcp([_item("BTC", 40.0)])),
        name="bdsm_snapshot_20261220.json",
    )

    v = read_valuation(tmp_path, COINS, now=NOW)
    assert v.as_of == "2026-12-20"
    assert v.coins["BTC"].v == pytest.approx(0.2)


# ③ 全 disabled（当期真实态）
def test_all_disabled(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap())
    v = read_valuation(tmp_path, COINS, now=NOW)
    assert all(c.tier is None for c in v.coins.values())
    assert "val_all_disabled" in v.degraded
    assert "key_missing" in v.degraded
    # 50.0 + disabled 必判歧义，不得当 0
    assert v.coins["BTC"].reason == "neutral_ambiguous"


# ④ L1 命中（shadow，便宜）
def test_l1_hit_shadow(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(
        tmp_path,
        _snap(
            per_coin={
                "BTC": {"valuation_v2": _v2(status="shadow", pct=20.0, degraded=[])},
            }
        ),
    )
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].tier == "L1"
    assert v.coins["BTC"].v == pytest.approx(0.6)


# ⑤ L1 命中（active，贵）
def test_l1_hit_active_expensive(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(
        tmp_path,
        _snap(
            per_coin={
                "BTC": {"valuation_v2": _v2(status="active", pct=80.0, degraded=[])},
            }
        ),
    )
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].v == pytest.approx(-0.6)


# ⑥ degraded 含 v2_not_enabled → 不用 L1
def test_l1_skipped_when_v2_not_enabled(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(
        tmp_path,
        _snap(
            per_coin={
                "BTC": {
                    "valuation_v2": _v2(status="shadow", pct=20.0, degraded=["v2_not_enabled"])
                },
            }
        ),
    )
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].tier is None


# ⑦ schema 不匹配 → 不用 L1
def test_l1_skipped_on_schema_mismatch(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(
        tmp_path,
        _snap(
            per_coin={
                "BTC": {
                    "valuation_v2": _v2(
                        status="active", pct=20.0, degraded=[], schema="valuation_v2.snapshot.v0"
                    )
                },
            }
        ),
    )
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].tier is None


# ⑧ status=disabled 不产 L1（即使 pct≠50）
def test_l1_skipped_when_disabled(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(
        tmp_path,
        _snap(
            per_coin={
                "BTC": {
                    "valuation_v2": _v2(status="disabled", pct=20.0, degraded=["v2_not_enabled"])
                },
            }
        ),
    )
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].tier is None


# ⑨ L0.5 正常换算
def test_l05_conversion(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap(mcp=_mcp([_item("BTC", 9.475), _item("ETH", 60.453)])))
    v = read_valuation(tmp_path, COINS, now=NOW)
    assert v.coins["BTC"].tier == "L0.5"
    assert v.coins["BTC"].v == pytest.approx(0.8105, abs=1e-6)
    assert v.coins["ETH"].v == pytest.approx(-0.20906, abs=1e-5)


# ⑩ samples 不足
def test_l05_insufficient_samples(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap(mcp=_mcp([_item("BTC", 12.0, samples=179)])))
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].v is None
    assert v.coins["BTC"].reason == "insufficient_window"


# ⑪ 50.0 覆盖不足 → 歧义
def test_l05_p50_ambiguous(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap(mcp=_mcp([_item("BTC", 50.0, samples=30, window=30)])))
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].reason == "neutral_ambiguous"


# ⑫ 50.0 覆盖充分 → 允许 0.0
def test_l05_p50_with_coverage(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap(mcp=_mcp([_item("BTC", 50.0)])))
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].reason is None
    assert v.coins["BTC"].v == pytest.approx(0.0)


# ⑬ percentile=null → no_series
def test_l05_null_percentile(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap(mcp=_mcp([_item("BTC", None)])))
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].reason == "no_series"


# ⑭ L1 优先于 L0.5
def test_l1_priority_over_l05(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(
        tmp_path,
        _snap(
            per_coin={"BTC": {"valuation_v2": _v2(status="active", pct=20.0, degraded=[])}},
            mcp=_mcp([_item("BTC", 9.475)]),
        ),
    )
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].tier == "L1"
    assert v.coins["BTC"].v == pytest.approx(0.6)


# ⑮ 过期
def test_stale(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap(age_days=4, mcp=_mcp([_item("BTC", 9.475)])))
    v = read_valuation(tmp_path, ["BTC"], now=NOW, max_age_days=3)
    assert "val_stale" in v.degraded
    assert v.coins["BTC"].v is None


# ⑯ 上游健康透传
def test_upstream_health_passthrough(tmp_path):
    from lib.valuation_reader import read_valuation

    health = {"status": "degraded", "coverage_ratio": 0.0, "neutral_all": True}
    _write(tmp_path, _snap(health=health))
    v = read_valuation(tmp_path, COINS, now=NOW)
    assert v.upstream_health["coverage_ratio"] == 0.0


# ⑰ 方案 A 窗口口径：>=90 但 <365 可用，标 short_window
def test_short_window_allowed_and_flagged(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap(mcp=_mcp([_item("SOL", 20.0, samples=3000, window=125)])))
    v = read_valuation(tmp_path, ["SOL"], now=NOW)
    assert v.coins["SOL"].tier == "L0.5"
    assert v.coins["SOL"].v == pytest.approx(0.6)
    assert any(d.startswith("short_window:") and "SOL" in d for d in v.degraded)


# ⑱ 方案 A：不足 90 天（HYPE 48 天）必判 None
def test_window_below_90_rejected(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap(mcp=_mcp([_item("HYPE", 60.0, samples=1152, window=48)])))
    v = read_valuation(tmp_path, ["HYPE"], now=NOW)
    assert v.coins["HYPE"].v is None
    assert v.coins["HYPE"].reason == "insufficient_window"


# ⑲ 满 365 天不标 short_window
def test_full_window_not_flagged(tmp_path):
    from lib.valuation_reader import read_valuation

    _write(tmp_path, _snap(mcp=_mcp([_item("BTC", 10.0, samples=365, window=365)])))
    v = read_valuation(tmp_path, ["BTC"], now=NOW)
    assert v.coins["BTC"].tier == "L0.5"
    assert not any(d.startswith("short_window:") for d in v.degraded)


# ⑳ AC-A18：禁止回落直读 DAL
def test_no_dal_fallback():
    src = Path("lib/valuation_reader.py").read_text(encoding="utf-8")
    for forbidden in ("sqlite3", "mm_metrics", "coin_fundamental_valuation_query"):
        assert forbidden not in src, f"不得引用 {forbidden}（AC-A18）"
