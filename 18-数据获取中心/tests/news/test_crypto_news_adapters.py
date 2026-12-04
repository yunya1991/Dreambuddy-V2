"""B1：crypto 新闻源接入 events.jsonl 的契约测试。

覆盖：
  · cointelegraph_cn_adapter / crypto_rss_adapter 产出的事件通过 §3.1 契约校验；
  · 标的归因（中/英文 crypto 关键词）、days 窗口过滤、单源 fail-open；
  · crypto_rss 按 feed origin 区分 source（为 B3 跨源互证铺垫）、伪 RSS 跳过、env 覆盖；
  · collect_events --source crypto 端到端 dry-run 不崩；
  · append_events 幂等（重跑不重复）。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from data_center.collectors.tradefin import (
    cointelegraph_cn_adapter,
    crypto_rss_adapter,
    odaily_newsflash_adapter,
)
from data_center.collectors.tradefin._result import CollectResult
from data_center.core.contract import DataRecord
from data_center.events import store
from data_center.events.store import append_events

NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _valid_event(**overrides) -> dict:
    base = {
        "type": "macro_other",
        "symbols": ["BTC"],
        "event_time": _iso(NOW),
        "available_at": _iso(NOW),
        "source": "odaily_newsflash",
        "title": "比特币测试",
        "quality": "B",
    }
    base.update(overrides)
    return base


# ────────────────────────────── cointelegraph_cn_adapter


def _ct_record(title: str, link: str, ts: datetime) -> DataRecord:
    return DataRecord(
        source="cointelegraph_cn",
        category="news",
        sub_category="news",
        timestamp=_iso(ts),
        metrics={"title": title, "link": link, "summary": "摘要"},
        events=[],
        timeseries=[],
        raw={"title": title, "link": link, "summary": "摘要"},
    )


def test_cointelegraph_adapter_maps_to_valid_event_record(monkeypatch):
    rec = _ct_record("比特币大跌 加密市场恐慌", "https://cn.cointelegraph.com/a", NOW)
    monkeypatch.setattr(cointelegraph_cn_adapter._collector, "fetch", lambda params: [rec])

    result = cointelegraph_cn_adapter.fetch(days=1, now=NOW)

    assert len(result.events) == 1
    ev = result.events[0]
    # 契约校验：不抛 EventContractError
    norm = store.normalize_event(ev)
    assert norm["source"] == "cointelegraph_cn"
    assert norm["sector"] == "crypto"
    assert "BTC" in norm["symbols"]
    assert norm["subtype"] == "news"
    assert result.bodies and result.bodies[0]["content_text"]


def test_cointelegraph_adapter_window_filter(monkeypatch):
    old = _ct_record("旧闻", "https://x/1", NOW - __import__("datetime").timedelta(days=10))
    fresh = _ct_record("新闻", "https://x/2", NOW)
    monkeypatch.setattr(cointelegraph_cn_adapter._collector, "fetch", lambda params: [old, fresh])
    result = cointelegraph_cn_adapter.fetch(days=1, now=NOW)
    titles = [e["title"] for e in result.events]
    assert "新闻" in titles and "旧闻" not in titles


def test_cointelegraph_adapter_fail_open(monkeypatch):
    def boom(params):
        raise RuntimeError("network down")

    monkeypatch.setattr(cointelegraph_cn_adapter._collector, "fetch", boom)
    result = cointelegraph_cn_adapter.fetch(days=1, now=NOW)
    assert result.events == [] and result.bodies == []


def test_cointelegraph_adapter_empty_title_skipped(monkeypatch):
    rec = _ct_record("", "https://x/1", NOW)
    monkeypatch.setattr(cointelegraph_cn_adapter._collector, "fetch", lambda params: [rec])
    result = cointelegraph_cn_adapter.fetch(days=1, now=NOW)
    assert result.events == []


# ────────────────────────────── crypto_rss_adapter


def _rss_entry(title: str, link: str, origin: str, published: tuple) -> dict:
    return {
        "title": title,
        "link": link,
        "summary": f"{title} body",
        "published_parsed": published,
        "_origin": origin,  # 仅测试标记，不在 adapter 读取
    }


def test_crypto_rss_adapter_maps_entries_and_preserves_origin(monkeypatch):
    entries = {
        "coindesk": [
            _rss_entry(
                "Bitcoin drops on post-quantum cryptography fears",
                "https://coindesk.com/1",
                "coindesk",
                (2026, 12, 3, 10, 0, 0, 0, 0, 0),
            )
        ],
        "theblock": [
            _rss_entry(
                "Ethereum fees spike amid market selloff",
                "https://theblock.co/2",
                "theblock",
                (2026, 12, 3, 11, 0, 0, 0, 0, 0),
            )
        ],
    }
    monkeypatch.setattr(
        crypto_rss_adapter,
        "_load_feeds",
        lambda: [
            {"origin": "coindesk", "url": "https://coindesk/rss"},
            {"origin": "theblock", "url": "https://theblock/rss"},
        ],
    )
    monkeypatch.setattr(
        crypto_rss_adapter,
        "_fetch_entries",
        lambda url: entries["coindesk"] if "coindesk" in url else entries["theblock"],
    )

    result = crypto_rss_adapter.fetch(days=1, now=NOW)

    assert len(result.events) == 2
    sources = sorted(e["source"] for e in result.events)
    assert sources == ["coindesk", "theblock"]  # distinct origins
    for ev in result.events:
        normalized = store.normalize_event(ev)  # 契约通过
        assert ev["lang"] == "en"
        assert normalized["lang"] == "en"
    btc_ev = next(e for e in result.events if "Bitcoin" in e["title"])
    assert "BTC" in btc_ev["symbols"]


def test_crypto_rss_skips_pseudo_feed(monkeypatch):
    monkeypatch.setattr(
        crypto_rss_adapter,
        "_load_feeds",
        lambda: [
            {"origin": "dead", "url": "https://dead/rss"},
            {"origin": "good", "url": "https://good/rss"},
        ],
    )
    monkeypatch.setattr(
        crypto_rss_adapter,
        "_fetch_entries",
        lambda url: (
            []
            if "dead" in url
            else [_rss_entry("BTC up", "https://good/1", "good", (2026, 12, 3, 9, 0, 0, 0, 0, 0))]
        ),
    )
    result = crypto_rss_adapter.fetch(days=1, now=NOW)
    assert len(result.events) == 1
    assert result.events[0]["source"] == "good"


def test_crypto_rss_env_override(monkeypatch):
    monkeypatch.setenv(
        "DC_CRYPTO_RSS_FEEDS", json.dumps([{"origin": "custom", "url": "https://custom/rss"}])
    )
    feeds = crypto_rss_adapter._load_feeds()
    assert feeds == [{"origin": "custom", "url": "https://custom/rss"}]


def test_crypto_rss_env_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("DC_CRYPTO_RSS_FEEDS", "not-json")
    feeds = crypto_rss_adapter._load_feeds()
    assert len(feeds) == len(crypto_rss_adapter.DEFAULT_FEEDS)


# ────────────────────────────── collect_events CLI --source crypto


def test_collect_events_crypto_dry_run(monkeypatch, capsys):
    fake = CollectResult(events=[_valid_event()], bodies=[])
    monkeypatch.setattr(odaily_newsflash_adapter, "fetch", lambda **kw: fake)
    monkeypatch.setattr(cointelegraph_cn_adapter, "fetch", lambda **kw: fake)
    monkeypatch.setattr(crypto_rss_adapter, "fetch", lambda **kw: fake)

    from data_center.cli import collect_events

    rc = collect_events.main(["--source", "crypto", "--dry-run", "--days", "1"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "crypto" in out.lower() or "odaily_newsflash" in out


def test_collect_events_sources_rejects_unknown():
    from data_center.cli import collect_events

    with pytest.raises(SystemExit):
        collect_events.main(["--source", "crypto", "--sources", "not_a_source", "--dry-run"])


# ────────────────────────────── 幂等


def test_append_events_idempotent_for_crypto_sources(tmp_path):
    ev1 = _valid_event(source="cointelegraph_cn", title="A")
    ev2 = _valid_event(source="coindesk", title="B")
    path = tmp_path / "events.jsonl"
    added1, skipped1 = append_events([ev1, ev2], path=path)
    added2, skipped2 = append_events([ev1, ev2], path=path)
    assert added1 == 2 and skipped1 == 0
    assert added2 == 0 and skipped2 == 2
