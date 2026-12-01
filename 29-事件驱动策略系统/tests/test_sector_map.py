"""test_sector_map.py — 赛道层识别与聚合（SPEC-29 赛道层 §4 / §8）。

覆盖：11-30 原文、仅 peer 主体、无主体、credibility 低、极性矛盾、过期、注册表裁剪、阈值加载。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from event_driven import sector_map

NOW = datetime(2026, 11, 30, 10, 32, tzinfo=timezone.utc)


def _item(**overrides):
    base = {
        "event_id": "d74ef63edbafdc7f",
        "title": "美股部分半导体股盘前走高，SK海力士(SKHY.O)涨超6%",
        "importance": 66.3,
        "source_count": 1,
        "sentiment": {"score": 0.998, "label": "利好"},
        "entities": [{"symbol": "SKHY", "name": "SK海力士", "role": "subject", "confidence": 0.95}],
        "published_at": "2026-11-30T09:05:12Z",
        "symbols": ["SKHY"],
        "scope": "multi",
    }
    base.update(overrides)
    return base


def _registry(monkeypatch, symbols):
    monkeypatch.setattr(sector_map, "_registry_symbols", lambda: set(symbols))
    sector_map._SECTOR_BY_CORE.clear()


def test_1130_original_generates_ai_memory_signal(monkeypatch):
    _registry(monkeypatch, {"MU", "TSM", "ASML", "ARM"})
    payload = sector_map.aggregate_sector_signals([_item()], now=NOW)
    target = next(
        t for t in payload["sector_targets"] if t["sector_id"] == "semiconductor.ai_memory"
    )
    assert target["direction"] == "long"
    assert target["symbols"] == ["MU"]
    assert target["strength"] >= 0.65
    assert "SKHY" in target["peer_evidence"]
    assert target["evidence"]["dimensions"] >= 2
    # 主体只指向存储链，不得因"半导体"板块词外溢到其它赛道
    assert {t["sector_id"] for t in payload["sector_targets"]} == {"semiconductor.ai_memory"}


def test_peer_only_news_can_block_core_symbol(monkeypatch):
    """A2：只提 SK 海力士、不提 MU，仍应通过赛道映射覆盖 MU。"""
    _registry(monkeypatch, {"MU", "TSM", "ASML", "ARM"})
    assert "MU" not in _item()["title"]
    payload = sector_map.aggregate_sector_signals([_item()], now=NOW)
    target = next(
        t for t in payload["sector_targets"] if t["sector_id"] == "semiconductor.ai_memory"
    )
    assert "MU" in target["symbols"]


def test_board_only_without_subject_is_ignored(monkeypatch):
    _registry(monkeypatch, {"MU"})
    item = _item(title="半导体板块普涨，芯片股集体走强", entities=[], symbols=[])
    assert sector_map.classify(item) == []
    assert sector_map.aggregate_sector_signals([item], now=NOW)["sector_targets"] == []


def test_low_credibility_is_blocked(monkeypatch):
    _registry(monkeypatch, {"MU"})
    item = _item(tags={"credibility": 0.3})
    assert sector_map.classify(item) == []


def test_mixed_polarity_is_blocked(monkeypatch):
    _registry(monkeypatch, {"MU"})
    item = _item(
        title="美光(MU)盘前涨超6%，但机构看空存储",
        sentiment={"score": 0.2, "label": "利空"},
        entities=[{"symbol": "MU", "name": "美光", "role": "subject", "confidence": 0.9}],
    )
    assert sector_map.classify(item) == []


def test_expired_news_is_dropped(monkeypatch):
    _registry(monkeypatch, {"MU"})
    old = _item(published_at=(NOW - timedelta(hours=30)).isoformat())
    payload = sector_map.aggregate_sector_signals([old], now=NOW)
    assert payload["sector_targets"] == []


def test_core_symbol_must_be_registered(monkeypatch):
    _registry(monkeypatch, {"MU"})
    item = _item(
        title="台积电(TSM)盘前涨超5%",
        entities=[{"symbol": "TSM", "name": "台积电", "role": "subject", "confidence": 0.9}],
    )
    payload = sector_map.aggregate_sector_signals([item], now=NOW)
    assert all(t["sector_id"] != "semiconductor.foundry" for t in payload["sector_targets"])


def test_direct_symbol_target(monkeypatch):
    _registry(monkeypatch, {"MU"})
    item = _item(
        title="美光(MU)盘前涨超6%，存储芯片需求强劲",
        entities=[{"symbol": "MU", "name": "美光", "role": "subject", "confidence": 0.95}],
        symbols=["MU"],
    )
    payload = sector_map.aggregate_sector_signals([item], now=NOW)
    assert any(t["symbol"] == "MU" and t["direction"] == "long" for t in payload["symbol_targets"])


def test_base_symbol_normalization():
    assert sector_map.base_symbol("MU-USDT-SWAP") == "MU"
    assert sector_map.base_symbol("mu") == "MU"
    assert sector_map.base_symbol("SPY-USDT") == "SPY"


def test_load_thresholds_fallback(tmp_path):
    on, off, degraded = sector_map.load_thresholds(tmp_path / "missing.json")
    assert (on, off) == (sector_map.DEFAULT_SECTOR_ON, sector_map.DEFAULT_SECTOR_OFF)
    assert degraded is True

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"on": 0.4, "off": 0.6}), encoding="utf-8")
    on, off, degraded = sector_map.load_thresholds(bad)
    assert (on, off) == (sector_map.DEFAULT_SECTOR_ON, sector_map.DEFAULT_SECTOR_OFF)
    assert degraded is True

    good = tmp_path / "good.json"
    good.write_text(json.dumps({"on": 0.7, "off": 0.45}), encoding="utf-8")
    assert sector_map.load_thresholds(good) == (0.7, 0.45, False)
