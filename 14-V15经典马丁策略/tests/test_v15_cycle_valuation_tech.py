"""P4 技术指标排名的数据源回落链单测（SPEC §6.1 P4 / N7）。

被测脚本在 ``3.1-FRONTEND/scripts/v15_cycle_valuation.py``（纯标准库）：
影子日志（``data/shadow/select_*.jsonl``）优先；云端正态 ``V15_SELECT_MODE=off``
没有影子日志，回落 14 域 ``v15-api`` 的 ``/api/v15-ct/decisions``（HTTP 只读）。
两条来源都不可用 → ``status=unavailable`` + 原因码，退出码仍为 0（FAIL-OPEN）。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "3.1-FRONTEND" / "scripts" / "v15_cycle_valuation.py"

_spec = importlib.util.spec_from_file_location("v15_cycle_valuation", SCRIPT)
cv = importlib.util.module_from_spec(_spec)
sys.modules["v15_cycle_valuation"] = cv
_spec.loader.exec_module(cv)

POOL = ["BTC", "ETH", "SOL"]


def _write_pool(path: Path, pool=None, schema="v15_coin_pool.v1", watchlist=None) -> Path:
    payload = {
        "schema": schema,
        "as_of_quarter": "2026Q4",
        "pool": list(POOL if pool is None else pool),
    }
    if watchlist is not None:
        payload["watchlist"] = list(watchlist)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _write_shadow(shadow_dir: Path, coins) -> Path:
    shadow_dir.mkdir(parents=True, exist_ok=True)
    path = shadow_dir / "select_20261221.jsonl"
    path.write_text(
        json.dumps({"ts": "2026-12-21T10:00:00+08:00", "coins": coins}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


# ── 池读取 ─────────────────────────────────────────────────────────────
def test_load_pool_coins_ok(tmp_path):
    path = _write_pool(tmp_path / "pool.json")
    coins, watchlist, reason = cv.load_pool_coins(path)
    assert coins == POOL
    assert watchlist == []
    assert reason is None


def test_load_pool_coins_reads_watchlist(tmp_path):
    """A28：观察池与交易池分离，P4 用并集；观察池元素可为 dict。"""
    path = _write_pool(
        tmp_path / "pool.json",
        watchlist=[{"coin": "NVDA", "asset_class": "us_stock"}, "AMD"],
    )
    coins, watchlist, reason = cv.load_pool_coins(path)
    assert coins == POOL
    assert watchlist == ["NVDA", "AMD"]
    assert reason is None


def test_load_pool_coins_schema_mismatch(tmp_path):
    path = _write_pool(tmp_path / "pool.json", schema="v15_coin_pool.v0")
    coins, watchlist, reason = cv.load_pool_coins(path)
    assert coins == []
    assert watchlist == []
    assert reason == "pool_schema_mismatch"


def test_load_pool_coins_missing(tmp_path):
    coins, watchlist, reason = cv.load_pool_coins(tmp_path / "nope.json")
    assert coins == []
    assert watchlist == []
    assert reason == "pool_missing"


# ── P4：影子日志优先 ───────────────────────────────────────────────────
def test_build_technical_prefers_shadow(tmp_path, monkeypatch):
    _write_shadow(
        tmp_path,
        [
            {"c": "BTC", "tech_conf": 70, "tech_tier": "A", "tech_main": "macd_bull"},
            {"c": "ETH", "tech_conf": 82, "tech_tier": "S", "tech_main": "adx_bull"},
        ],
    )

    def _boom(*_a, **_kw):  # 命中影子时不应触碰 v15-api
        raise AssertionError("shadow hit must not call v15-api")

    monkeypatch.setattr(cv, "_fetch_decisions", _boom)

    block = cv.build_technical(tmp_path, coins=POOL)
    assert block["status"] == "ok"
    assert block["source"] == "shadow"
    assert [r["symbol"] for r in block["coins"]] == ["ETH", "BTC"]
    assert block["total_ranked"] == 2


# ── P4：影子缺失回落 v15-api 决策 ──────────────────────────────────────
def test_build_technical_falls_back_to_decisions(tmp_path, monkeypatch):
    monkeypatch.setattr(
        cv,
        "_fetch_decisions",
        lambda *_a, **_kw: (
            [
                {"symbol": "BTC", "confidence": 30, "tier": "B", "trend_signal": "rsi_neutral"},
                {"symbol": "ETH", "confidence": 65, "tier": "A", "trend_signal": "adx_bull"},
                {"symbol": "DOGE", "confidence": 99, "tier": "S", "trend_signal": "macd_bull"},
            ],
            None,
        ),
    )

    block = cv.build_technical(tmp_path, coins=POOL)
    assert block["status"] == "ok"
    assert block["source"] == "decisions"
    # DOGE 不在池内 → 不进入 P4
    assert [r["symbol"] for r in block["coins"]] == ["ETH", "BTC"]
    assert block["coins"][0] == {
        "symbol": "ETH",
        "tech_conf": 65,
        "tech_tier": "A",
        "tech_main": "adx_bull",
    }


def test_rows_from_decisions_passes_asset_class():
    """A28：美股徽标靠 v15-api 透传的 ``asset_class``，前端零重算。"""
    rows = cv._rows_from_decisions(
        [{"symbol": "NVDA", "confidence": 70, "asset_class": "us_stock"}], ["NVDA"]
    )
    assert rows[0]["asset_class"] == "us_stock"


def test_rows_from_decisions_omits_asset_class_when_absent():
    rows = cv._rows_from_decisions([{"symbol": "BTC", "confidence": 70}], ["BTC"])
    assert "asset_class" not in rows[0]


def test_build_technical_decisions_uses_action_when_no_trend(tmp_path, monkeypatch):
    monkeypatch.setattr(
        cv,
        "_fetch_decisions",
        lambda *_a, **_kw: ([{"symbol": "SOL", "confidence": 12, "action": "WAIT"}], None),
    )

    block = cv.build_technical(tmp_path, coins=POOL)
    assert block["coins"][0]["tech_main"] == "WAIT"
    assert block["coins"][0]["tech_tier"] is None


# ── P4：两条来源都不可用（FAIL-OPEN）───────────────────────────────────
def test_build_technical_unavailable_keeps_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "_fetch_decisions", lambda *_a, **_kw: (None, "tech_api_unavailable"))

    block = cv.build_technical(tmp_path, coins=POOL)
    assert block["status"] == "unavailable"
    assert block["reason"] == "tech_api_unavailable"
    assert block["coins"] == []
    assert block["total_ranked"] == 0
