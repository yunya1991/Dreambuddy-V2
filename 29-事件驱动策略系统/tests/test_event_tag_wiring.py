"""test_event_tag_wiring.py — G-01 RED：event_tag 四维接线到新闻轨与门禁。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §9 P0-8
RESEARCH: docs/RESEARCH-事件驱动理论-可计算代理-v0.1.md §3.1–3.3
TODO: docs/TODO-理论落地清单.md G-01

契约：
    * ``NewsTarget`` 携带四维：actor / surprise / credibility / capacity + quality、
      tighten_only、tag_notes；
    * 缺 actor → credibility=0.4、``tighten_only=True``（只收紧、不平仓）；
    * credibility<0.4（如自媒体）→ ``tighten_only=True``；
    * 缺 capacity → capacity=0.4、只降 quality，不强制 tighten_only；
    * 四维只调强度，不改方向；
    * ``EventGateRunner`` 把四维写进 VetoState.target；``close_intent`` 跳过
      tighten_only 的 target（缺失证据不放行平仓）。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

import pytest

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _news(
    *,
    event_id: str = "EV-1",
    title: str = "美联储宣布降息25个基点",
    event_type: str = "macro.monetary.rate_decision",
    topic: str = "rates_policy",
    importance: float = 90.0,
    corroboration: float = 1.0,
    scope: str = "macro",
    symbols: list[str] | None = None,
    published_at: str = "2026-11-30T04:00:00Z",
    actor: str | None = None,
    surprise: float | None = None,
    capacity: float | None = None,
) -> dict:
    item = {
        "event_id": event_id,
        "title": title,
        "event_type": event_type,
        "topic": topic,
        "scope": scope,
        "symbols": symbols if symbols is not None else ["US500"],
        "importance": importance,
        "parts": {"source": 0.8, "corroboration": corroboration},
        "published_at": published_at,
        "sentiment": {"score": -0.8, "label": "利空"},
    }
    if actor is not None:
        item["actor"] = actor
    if surprise is not None:
        item["surprise"] = surprise
    if capacity is not None:
        item["capacity"] = capacity
    return item


def _aggregate(items):
    import event_driven.news_event_source as m

    return m.NewsEventSource().aggregate(items, now=NOW)


def _tariff(event_id: str, **kwargs) -> dict:
    """有方向的贸易政策事件。

    原场景用 geo 战争（crypto -2），2026-12-22 起 geopolitical_conflict 整族改为
    只收紧不产方向，故换用同为 crypto -2 的 trade_policy.escalation 保持测试意图。
    """
    return _news(
        event_id=event_id,
        title="美国宣布对华加征关税，贸易战升级",
        event_type="trade.policy.tariff",
        topic="trade_policy",
        importance=90.0,
        **kwargs,
    )


# ================================================================
# A. NewsTarget 四维
# ================================================================


def test_target_carries_four_dimension_tags():
    track = _aggregate([_news(actor="美联储", surprise=0.8, capacity=0.8)])
    target = track.targets["crypto_l1l2"]
    assert target.actor == "美联储"
    assert 0.0 < target.credibility < 1.0
    assert target.capacity == pytest.approx(0.8)
    assert target.surprise == pytest.approx(0.8)
    assert target.quality == pytest.approx(1.0)
    assert target.tighten_only is False
    assert target.tag_notes == ()


def test_missing_actor_degrades_to_tighten_only():
    track = _aggregate([_news()])
    target = track.targets["crypto_l1l2"]
    assert target.actor is None
    assert target.credibility < 0.4  # A 缺失 → 权威度 0.4，再乘重复/制度化/落实折价
    assert target.tighten_only is True
    assert "actor_missing" in target.tag_notes


def test_low_credibility_actor_marks_tighten_only():
    track = _aggregate([_news(actor="某自媒体", capacity=0.8)])
    target = track.targets["crypto_l1l2"]
    assert target.credibility < 0.4
    assert target.tighten_only is True
    assert "credibility_low" in target.tag_notes


def test_missing_capacity_lowers_quality_without_forcing_tighten():
    track = _aggregate([_news(actor="美联储", surprise=0.5)])
    target = track.targets["crypto_l1l2"]
    assert target.capacity == pytest.approx(0.4)
    assert target.quality == pytest.approx(0.65)
    assert target.tighten_only is False
    assert "capacity_missing" in target.tag_notes


def test_actor_read_from_tags_dict():
    """G-02：39 把 actor 写在 tags 里，29 只读兼容，不要求顶层字段。"""
    item = _news(actor=None)
    item.pop("actor", None)
    item["tags"] = {"actor": "美联储"}
    target = _aggregate([item]).targets["crypto_l1l2"]
    assert target.actor == "美联储"
    assert target.tighten_only is False


def test_four_dimension_adjusts_strength_not_direction(tmp_path):
    def _gate_target(tag: dict, prefix: str) -> dict:
        track = _aggregate([_tariff(f"{prefix}{i}", **tag) for i in range(3)])
        state = _gate(tmp_path, mode="shadow").update(track, now=NOW)
        return next(t for t in state["targets"] if t["asset_class"] == "crypto_l1l2")

    reliable = _gate_target({"actor": "白宫", "capacity": 0.8}, "R")
    unreliable = _gate_target({"actor": "某自媒体", "capacity": 0.8}, "U")
    assert reliable["direction"] == unreliable["direction"] == "short"
    assert reliable["strength"] > unreliable["strength"]


# ================================================================
# B. 门禁与平仓意图接线
# ================================================================


def _gate(tmp_path, mode="live"):
    import event_driven.event_gate_runner as m

    return m.EventGateRunner(tmp_path / "event_veto_state.json", mode=mode)


def _close_intents(state_path):
    from event_driven.close_intent import enumerate_close_intents
    from event_driven.veto_reader import load_veto_state

    view = load_veto_state(state_path, now=NOW)
    positions = [
        {"inst_id": "BTC", "pos_side": "long", "qty": 1.0, "avg_entry": 100.0, "domain": "50"}
    ]
    return view, enumerate_close_intents(view, positions, now=NOW)


def test_gate_writes_event_tag_and_tighten_only_blocks_close(tmp_path):
    track = _aggregate([_tariff("EV-W1"), _tariff("EV-W2"), _tariff("EV-W3")])
    assert track.targets["crypto_l1l2"].tighten_only is True

    state = _gate(tmp_path).update(track, now=NOW)
    target = next(t for t in state["targets"] if t["asset_class"] == "crypto_l1l2")
    assert target["tighten_only"] is True
    assert target["event_tag"]["tighten_only"] is True
    assert target["event_tag"]["credibility"] < 0.4

    view, intents = _close_intents(tmp_path / "event_veto_state.json")
    assert view["enforce"] is True
    assert intents == []


def test_reliable_actor_allows_close(tmp_path):
    track = _aggregate(
        [
            _tariff("EV-W1", actor="白宫", capacity=0.8),
            _tariff("EV-W2", actor="白宫", capacity=0.8),
            _tariff("EV-W3", actor="白宫", capacity=0.8),
        ]
    )
    target = track.targets["crypto_l1l2"]
    assert target.tighten_only is False
    assert target.direction == "short"

    state = _gate(tmp_path).update(track, now=NOW)
    payload = next(t for t in state["targets"] if t["asset_class"] == "crypto_l1l2")
    assert payload["tighten_only"] is False
    assert payload["event_tag"]["actor"] == "白宫"

    view, intents = _close_intents(tmp_path / "event_veto_state.json")
    assert view["enforce"] is True
    assert len(intents) == 1
    assert intents[0]["symbol"] == "BTC"
