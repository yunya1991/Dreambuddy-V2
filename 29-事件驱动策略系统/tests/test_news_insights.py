"""news_insights 只读画像契约测试：不写状态、不伪装预测、嵌套标签兼容。"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import event_driven.news_insights as insights
from event_driven.news_event_source import NewsEventSource

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def _fed(**overrides):
    item = {
        "event_id": "ev-fed",
        "title": "美联储宣布降息25个基点",
        "event_type": "macro.monetary.rate_decision",
        "topic": "rates_policy",
        "scope": "macro",
        "symbols": ["US500"],
        "importance": 90,
        "published_at": "2026-12-14T11:00:00Z",
        "parts": {"corroboration": 1.0},
        "tags": {"actor": "美联储", "surprise": -0.4, "capacity": 0.8},
    }
    item.update(overrides)
    return item


def test_annotate_item_exposes_targets_quality_and_missing_semantics():
    result = insights.annotate_item(_fed(), now=NOW)
    assert result["event_type_29"] == "monetary_policy"
    assert result["actor"] == "美联储"
    assert result["surprise"] == -0.4
    assert result["capacity"] == 0.8
    assert result["credibility"] > 0.5
    assert result["passes_news_filter"] is True
    assert result["filter_reason"] == "eligible"
    assert {target["target"] for target in result["targets"]} >= {"us_stock", "crypto_l1l2"}
    assert all(target["direction"] in {"long", "short", "neutral"} for target in result["targets"])
    assert result["semantics"] == "event_type_prior_not_price_forecast"
    assert result["mapping_source"] == "raw_type"
    assert result["needs_review"] is False
    assert result["targets_visible"] is True


def test_aggregate_reads_nested_tags_without_borrowing_tag_confidence():
    item = _fed(tags={"actor": "美联储", "surprise": 0.3, "capacity": 0.7, "confidence": 0.99})
    track = NewsEventSource().aggregate([item], now=NOW)
    target = next(iter(track.targets.values()))
    assert target.actor == "美联储"
    assert target.surprise == 0.3
    assert target.capacity == 0.7
    # 39 标签置信度不是 29 主体可信度；缺省时由 actor 先验计算。
    assert target.credibility < 0.9


def test_low_corroboration_has_explicit_reason_and_no_fake_direction():
    result = insights.annotate_item(_fed(parts={"corroboration": 0.2}), now=NOW)
    assert result["passes_news_filter"] is False
    assert result["filter_reason"] == "low_corroboration"
    # 矩阵仍可展示“事件类型先验”，但必须与新闻准入状态分开。
    assert result["targets"]
    assert result["direction_scope"] == "broadcast"


def test_title_keyword_inference_is_marked_review_and_hides_targets():
    item = {
        # 2026-12-22：原「某地区发生军事冲突」属 geopolitical_conflict，该族已改为
        # 只收紧不产方向（targets 为空），改用仍产方向的贸易政策标题验证抑制逻辑。
        "title": "美国宣布对华加征关税，贸易战升级",
        "event_type": "corporate.disclosure.filing",
        "topic": "other",
        "scope": "macro",
        "importance": 90,
        "published_at": "2026-12-14T11:00:00Z",
        "parts": {"corroboration": 1.0},
        "tags": {},
    }
    result = insights.annotate_item(item, now=NOW)
    assert result["event_type_29"] == "trade_policy"
    assert result["mapping_source"] == "title_keyword"
    assert result["needs_review"] is True
    assert result["targets_visible"] is False
    assert result["targets"] == []
    assert result["suppressed_target_count"] > 0
    assert "inferred_from_title_keyword" in result["review_reasons"]


def test_commodity_price_news_with_conflicting_regulatory_label_hides_targets():
    item = {
        "title": "上海黄金交易所黄金T+D晚盘上涨",
        "event_type": "regulatory.policy.new_rule",
        "event_class": "regulatory_legal",
        "topic": "commodities",
        "scope": "multi",
        "importance": 99,
        "published_at": "2026-12-14T11:00:00Z",
        "parts": {"corroboration": 1.0},
        "tags": {"region": ["GLOBAL"]},
    }
    result = insights.annotate_item(item, now=NOW)
    assert result["event_type_29"] == "regulation_enforcement"
    assert "commodity_topic_vs_regulatory_type" in result["review_reasons"]
    assert result["needs_review"] is True
    assert result["targets"] == []


def test_direction_aggregate_excludes_tighten_only_even_when_news_filter_passes(
    tmp_path, monkeypatch
):
    # 缺主体时新闻时效/重要度/印证仍可通过，但 29 只允许收紧，不应进入方向聚合。
    item = _fed(tags={"surprise": -0.4, "capacity": 0.8})
    monkeypatch.setattr(insights, "RUNTIME_DIR", tmp_path)
    result = insights.build_insights([item], include_track=True, now=NOW)
    annotation = result["items"][0]
    assert annotation["passes_news_filter"] is True
    assert annotation["filter_reason"] == "quality_tighten_only"
    assert annotation["targets"]  # 单条事实区仍可展示矩阵先验
    assert result["track"]["direction_eligible_event_count"] == 0
    assert result["track"]["direction_targets"] == []
    assert result["track"]["direction_semantics"] == "raw_type_without_conflicts_or_tighten_only"


def test_gate_state_is_read_only_and_stale(tmp_path, monkeypatch):
    path = tmp_path / "event_veto_state.json"
    path.write_text(
        json.dumps({"updated_at": "2026-12-14T10:00:00Z", "state": "active", "mode": "veto_only"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(insights, "RUNTIME_DIR", tmp_path)
    gate = insights.read_gate_state(now=NOW)
    assert gate["available"] is True
    assert gate["stale"] is True
    assert gate["age_s"] == 7200
    assert gate["state"] == "active"


def test_build_insights_does_not_mutate_input_or_write_gate(tmp_path, monkeypatch):
    item = _fed()
    original = json.loads(json.dumps(item))
    monkeypatch.setattr(insights, "RUNTIME_DIR", tmp_path)
    result = insights.build_insights([item], include_track=True, now=NOW)
    assert item == original
    assert result["schema"] == insights.SCHEMA
    assert result["items"][0]["event_type_29"] == "monetary_policy"
    assert result["track"]["ingest_stats"]["passed"] == 1
    assert not (tmp_path / "event_veto_state.json").exists()
