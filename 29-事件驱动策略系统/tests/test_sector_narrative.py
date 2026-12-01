"""test_sector_narrative.py — 赛道叙事通道（SPEC-29 赛道层 §3.2 / §4.2 D11）。

覆盖：无主体叙事生成、赛道锚点缺失、板块普涨仍不生成、单源门槛、
方向冲突、低可信度、出口管制反向、叙事方向优先于新闻语气、主体通道回归。
"""

from __future__ import annotations

from datetime import datetime, timezone

from event_driven import sector_map

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


def _registry(monkeypatch, symbols):
    monkeypatch.setattr(sector_map, "_registry_symbols", lambda: set(symbols))
    sector_map._SECTOR_BY_CORE.clear()


def _item(**overrides):
    base = {
        "event_id": "nar-0001",
        "title": "AI服务器需求爆发，数据中心资本开支上修，DRAM与HBM供不应求",
        "importance": 82.0,
        "source_count": 2,
        "sentiment": {"score": 0.88, "confidence": 0.88, "label": "利好"},
        "entities": [],
        "symbols": [],
        "scope": "macro",
        "published_at": "2026-12-01T08:30:00Z",
        "tags": {"topics": ["tech_ai"]},
    }
    base.update(overrides)
    return base


def _target(payload, sector_id):
    return next((t for t in payload["sector_targets"] if t["sector_id"] == sector_id), None)


def test_narrative_capex_generates_ai_memory_without_subject(monkeypatch):
    _registry(monkeypatch, {"MU", "TSM", "ASML", "ARM"})
    payload = sector_map.aggregate_sector_signals([_item()], now=NOW)
    target = _target(payload, "semiconductor.ai_memory")
    assert target is not None
    assert target["direction"] == "long"
    assert target["symbols"] == ["MU"]
    assert target["evidence"]["kind"] == ["narrative"]
    assert target["evidence"]["narrative_ids"]
    assert payload["symbol_targets"] == []


def test_narrative_requires_sector_anchor(monkeypatch):
    _registry(monkeypatch, {"MU"})
    item = _item(title="AI资本开支上修，数据中心建设加速，云计算需求强劲")
    assert sector_map.classify(item) == []
    assert sector_map.aggregate_sector_signals([item], now=NOW)["sector_targets"] == []


def test_board_only_news_is_still_ignored(monkeypatch):
    _registry(monkeypatch, {"MU"})
    item = _item(title="半导体板块普涨，芯片股集体走强", entities=[], symbols=[])
    assert sector_map.classify(item) == []


def test_narrative_single_source_needs_three_dimensions(monkeypatch):
    _registry(monkeypatch, {"MU"})
    two_dims = _item(title="DRAM供不应求", source_count=1)
    assert sector_map.classify(two_dims) == []

    three_dims = _item(title="半导体DRAM供不应求", source_count=1)
    assert any(s.sector_id == "semiconductor.ai_memory" for s in sector_map.classify(three_dims))


def test_narrative_conflicting_directions_are_mixed(monkeypatch):
    _registry(monkeypatch, {"MU"})
    item = _item(title="DRAM供不应求，但机构预计合约价走跌")
    assert sector_map.classify(item) == []


def test_narrative_low_credibility_is_blocked(monkeypatch):
    _registry(monkeypatch, {"MU"})
    item = _item(tags={"credibility": 0.45, "topics": ["tech_ai"]})
    assert sector_map.classify(item) == []


def test_narrative_export_control_maps_short_to_equipment(monkeypatch):
    _registry(monkeypatch, {"MU", "ASML"})
    item = _item(
        title="美国收紧对华光刻机出口管制",
        sentiment={"score": 0.2, "confidence": 0.8, "label": "利空"},
    )
    payload = sector_map.aggregate_sector_signals([item], now=NOW)
    target = _target(payload, "semiconductor.equipment")
    assert target is not None
    assert target["direction"] == "short"


def test_narrative_direction_uses_rule_not_sentiment(monkeypatch):
    """内存涨价对下游是利空语气，但对存储赛道是利好方向。"""
    _registry(monkeypatch, {"MU"})
    item = _item(
        title="内存涨价推高下游整机成本",
        sentiment={"score": 0.2, "confidence": 0.8, "label": "利空"},
    )
    signals = [s for s in sector_map.classify(item) if s.sector_id == "semiconductor.ai_memory"]
    assert signals and signals[0].direction == "long"
    assert signals[0].kind == "narrative"


def test_subject_path_is_unchanged_and_marked(monkeypatch):
    _registry(monkeypatch, {"MU", "TSM", "ASML", "ARM"})
    item = _item(
        title="美股部分半导体股盘前走高，SK海力士(SKHY.O)涨超6%",
        entities=[{"symbol": "SKHY", "name": "SK海力士", "role": "subject", "confidence": 0.95}],
        symbols=["SKHY"],
        scope="multi",
        tags={"topics": ["tech_ai"]},
    )
    signals = sector_map.classify(item)
    assert signals and signals[0].kind == "subject"
    assert signals[0].narrative_ids == ()


def test_subject_signal_is_not_cancelled_by_opposite_narrative(monkeypatch):
    """主体信号优先：叙事反向只丢弃叙事，不得把整个赛道判成冲突而丢弃主体。"""
    _registry(monkeypatch, {"MU", "ASML"})
    subject = _item(
        event_id="sub-1",
        title="阿斯麦(ASML)涨超6%，半导体设备需求强劲",
        entities=[{"symbol": "ASML", "name": "阿斯麦", "role": "subject", "confidence": 0.9}],
        symbols=["ASML"],
        source_count=2,
        tags={},
    )
    narrative = _item(
        event_id="nar-2",
        title="美国收紧对华光刻机出口管制",
        sentiment={"score": 0.2, "confidence": 0.8, "label": "利空"},
        tags={},
    )
    payload = sector_map.aggregate_sector_signals([subject, narrative], now=NOW)
    target = _target(payload, "semiconductor.equipment")
    assert target is not None
    assert target["direction"] == "long"
    assert "subject" in target["evidence"]["kind"]
