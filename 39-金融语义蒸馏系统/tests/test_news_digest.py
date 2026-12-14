# -*- coding: utf-8 -*-
"""gen_news_digest 契约测试（SPEC-41-L1-新闻意图检索 §6.3）。

守住 P3 执行器依赖的三条硬约束：schema 版本、coverage 逐日覆盖、去重语义。
"""

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "gen_news_digest.py"

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)


def _load_module():
    spec = importlib.util.spec_from_file_location("gen_news_digest", MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _row(title, ts, origin="jin10", score=-0.8, etype="macro_other", topic=None):
    row = {
        "source": "events.jsonl",
        "raw": title,
        "timestamp": ts,
        "origin": origin,
        "symbol": "MACRO",
        "sentiment": {"score": score, "confidence": 0.9, "model": "ProsusAI/finbert"},
        "event": {"type": etype},
    }
    if topic:
        row["topic"] = topic
    return row


def test_schema_and_coverage_cover_every_day():
    mod = _load_module()
    rows = [_row("美联储维持利率不变", "2026-11-15T02:00:00Z")]
    payload = mod.build_news_digest(rows, now=NOW, window_days=7)
    assert payload["schema"] == "news_digest/v2"
    assert payload["tags_version"] == "news_tags/v1"
    assert payload["window_days"] == 7
    assert len(payload["coverage"]) == 7
    assert payload["coverage"]["2026-11-15"] == 1
    assert payload["coverage"]["2026-11-10"] == 0  # 缺失日补 0
    assert payload["stats"]["total"] == 1


def test_truncated_payload_keeps_legacy_topic_dist_and_adds_retained_distributions(monkeypatch):
    mod = _load_module()
    monkeypatch.setattr(mod, "MAX_ITEMS", 1)
    rows = [
        _row("美联储维持利率不变", "2026-11-15T02:00:00Z", topic="rates_policy"),
        _row("比特币ETF单日流入创新高", "2026-11-15T03:00:00Z", topic="crypto_reg"),
    ]
    payload = mod.build_news_digest(rows, now=NOW, window_days=7)
    assert payload["stats"]["truncated"] is True
    assert len(payload["items"]) == 1
    assert sum(payload["coverage"].values()) == 1
    retained_topics = {
        topic
        for item in payload["items"]
        for topic in (item.get("topics") or [item.get("topic")])
        if topic
    }
    # topic_dist 是 L1 未分类比例的全窗口输入，不能随展示截断改变语义。
    assert set(payload["topic_dist"]) == {"rates_policy", "crypto_reg"}
    assert set(payload["retained_topic_dist"]) == retained_topics
    assert sum(payload["retained_coverage"].values()) == 1
    assert payload["retained_dist_basis"] == "retained_items"


def test_byte_budget_truncation_does_not_overwrite_legacy_coverage():
    mod = _load_module()

    def keep_first_item(payload):
        payload["items"] = payload["items"][:1]
        payload["stats"]["items"] = 1
        payload["stats"]["truncated"] = True
        return payload

    rows = [
        _row("美联储维持利率不变", "2026-11-15T02:00:00Z", topic="rates_policy"),
        _row("比特币ETF单日流入创新高", "2026-11-15T03:00:00Z", topic="crypto_reg"),
    ]
    original_enforce = mod._enforce_size
    mod._enforce_size = keep_first_item
    try:
        payload = mod.build_news_digest(rows, now=NOW, window_days=7)
    finally:
        mod._enforce_size = original_enforce
    assert len(payload["items"]) == 1
    assert sum(payload["coverage"].values()) == 2
    assert sum(payload["retained_coverage"].values()) == 1


def test_dedup_keeps_earliest_and_counts_dup_and_sources():
    mod = _load_module()
    rows = [
        _row("美联储维持利率不变", "2026-11-15T02:00:00Z", origin="jin10"),
        _row("美联储维持利率不变", "2026-11-15T03:00:00Z", origin="cls"),
        _row("美联储维持利率不变！", "2026-11-15T04:00:00Z", origin="jin10"),
    ]
    payload = mod.build_news_digest(rows, now=NOW, window_days=7)
    assert payload["stats"]["total"] == 3
    assert payload["stats"]["dedup_saved"] == 2
    assert payload["stats"]["items"] == 1
    item = payload["items"][0]
    assert item["ts"] == "2026-11-15T02:00:00Z"  # 保留最早
    assert item["dup_count"] == 2
    assert item["source_count"] == 2  # jin10 + cls


def test_window_and_scope_filters():
    mod = _load_module()
    rows = [
        _row("窗口内事件", "2026-11-14T00:00:00Z"),
        _row("窗口外事件", (NOW - timedelta(days=40)).isoformat().replace("+00:00", "Z")),
        {**_row("非 events 源", "2026-11-14T00:00:00Z"), "source": "trader.log"},
        {**_row("无 event 块", "2026-11-14T00:00:00Z"), "event": None},
    ]
    payload = mod.build_news_digest(rows, now=NOW, window_days=30)
    titles = [i["title"] for i in payload["items"]]
    assert titles == ["窗口内事件"]


def test_write_is_idempotent_atomic(tmp_path):
    mod = _load_module()
    src = tmp_path / "semantic.jsonl"
    src.write_text(
        json.dumps(_row("以太坊跌破1800美元", "2026-11-14T20:54:46Z"), ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "news_digest.json"
    first = mod.write_news_digest(str(src), str(out), now=NOW, window_days=30)
    second = mod.write_news_digest(str(src), str(out), now=NOW, window_days=30)
    assert first["items"] == second["items"]
    assert not (tmp_path / "news_digest.json.tmp").exists()
    assert json.loads(out.read_text(encoding="utf-8"))["stats"]["items"] == 1


def test_items_carry_tags_and_entities():
    """SPEC-20261130：digest item 必须带多维标签与实体（旧行现场补打）。"""
    mod = _load_module()
    rows = [
        _row("美联储宣布降息25个基点", "2026-11-15T02:00:00Z"),
        _row("英伟达发布新一代AI芯片", "2026-11-15T03:00:00Z"),
    ]
    payload = mod.build_news_digest(rows, now=NOW, window_days=7)
    by_title = {i["title"]: i for i in payload["items"]}

    rate = by_title["美联储宣布降息25个基点"]
    assert rate["event_type"] == "macro.monetary.rate_decision"
    assert rate["event_class"] == "macro"
    assert rate["scope"] == "macro"
    assert rate["symbols"] == []

    nvda = by_title["英伟达发布新一代AI芯片"]
    assert "NVDA" in nvda["symbols"]
    assert nvda["scope"] == "single"
    assert nvda["entities"][0]["asset_class"] == "equity_us"

    assert payload["tag_dist"]["event_class"]
    assert payload["coverage_tags"]["entities_coverage"] == 0.5
    assert payload["coverage_tags"]["other_ratio"] == 0.0


def test_legacy_type_survives_when_no_keyword_hit():
    mod = _load_module()
    rows = [_row("某公司例行会议", "2026-11-15T02:00:00Z", etype="product")]
    payload = mod.build_news_digest(rows, now=NOW, window_days=7)
    item = payload["items"][0]
    assert item["legacy_type"] == "product"
    assert item["event_type"] == "corporate.operations.product"


def test_rebuild_corrects_stale_crypto_topic_without_touching_asset_class():
    mod = _load_module()
    stale = _row("ETF午评：酒ETF领涨，化工ETF领跌", "2026-11-15T02:00:00Z", topic="crypto_reg")
    stale["topics"] = ["crypto_reg"]
    stale["tags"] = {
        "event_class": "market",
        "event_type": "market.movers.index",
        "topics": ["crypto_reg"],
        "asset_class": ["index"],
    }
    payload = mod.build_news_digest([stale], now=NOW, window_days=7)
    item = payload["items"][0]
    assert item["topic"] != "crypto_reg"
    assert "crypto_reg" not in item["topics"]
    assert "crypto_reg" not in item["tags"]["topics"]
    assert item["tags"]["asset_class"] == ["index"]


def test_digest_retains_english_and_marks_language_for_old_and_new_rows():
    mod = _load_module()
    explicit = {**_row("Bitcoin spot ETF approved", "2026-11-15T02:00:00Z"), "lang": "en"}
    detected = _row("Ethereum fees spike amid market selloff", "2026-11-15T03:00:00Z")
    chinese = _row("美联储维持利率不变", "2026-11-15T04:00:00Z")
    payload = mod.build_news_digest([explicit, detected, chinese], now=NOW, window_days=7)
    by_title = {item["title"]: item for item in payload["items"]}
    assert len(by_title) == 3
    assert by_title["Bitcoin spot ETF approved"]["lang"] == "en"
    assert by_title["Ethereum fees spike amid market selloff"]["lang"] == "en"
    assert by_title["美联储维持利率不变"]["lang"] == "zh"
