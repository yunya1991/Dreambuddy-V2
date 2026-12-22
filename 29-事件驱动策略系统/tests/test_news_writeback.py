"""test_news_writeback.py — 新闻情绪回写 kline_data

依赖: event_driven/news_event_source.py（已实现）

被测模块（尚未实现）: event_driven/news_writeback.py

契约:
    NewsSentimentWriter(hot_news_path=None, *, ttl_s=300, min_strength=0.0,
                        source=None)
    .apply(kline_data) -> dict      # 有目标时写 news_sentiment_score/sentiment
    .score_for(symbol) -> float | None
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.news_writeback as m

    return m


class _FakeSource:
    def __init__(self, items, counter=None):
        self.items = items
        self.calls = 0
        self.counter = counter

    def load(self, *, now=None):
        from event_driven.news_event_source import NewsEventSource

        self.calls += 1
        return NewsEventSource().aggregate(self.items, now=now or NOW)


def _news(**overrides):
    item = {
        "event_id": "EV-1",
        "title": "美联储宣布降息25个基点",
        "event_type": "macro.monetary.rate_decision",
        "topic": "rates_policy",
        "scope": "macro",
        "symbols": ["US500"],
        "importance": 90.0,
        "parts": {"corroboration": 1.0},
        "published_at": "2026-11-30T04:00:00Z",
    }
    item.update(overrides)
    return item


def _writer(items, **kwargs):
    return _mod().NewsSentimentWriter(source=_FakeSource(items), **kwargs)


def test_easing_writes_bullish_score_for_crypto():
    kline = {"symbol": "BTC", "close": 60000.0}
    out = _writer([_news()]).apply(kline)
    assert out["news_sentiment_score"] > 0.5
    assert out["news_sentiment_source"] == "29-news-shock"
    assert out["sentiment"] == out["news_sentiment_score"]
    assert out["close"] == 60000.0  # 不改其他字段


def test_war_writes_bearish_score_for_crypto():
    # 2026-12-22：geopolitical_conflict 已改为只收紧不产方向，改用贸易政策升级
    # （同样对 crypto 看空）验证写回链路。
    kline = {"symbol": "BTC"}
    out = _writer(
        [
            _news(
                title="美国宣布对华加征关税，贸易战升级",
                event_type="trade.policy.tariff",
                topic="trade_policy",
            )
        ]
    ).apply(kline)
    assert 0.0 <= out["news_sentiment_score"] < 0.5


def test_no_target_keeps_existing_sentiment():
    kline = {"symbol": "BTC", "news_sentiment_score": 0.62, "sentiment": 0.62}
    out = _writer([]).apply(kline)
    assert out["news_sentiment_score"] == 0.62
    assert out["sentiment"] == 0.62


def test_unknown_symbol_keeps_existing_sentiment():
    kline = {"symbol": "UNKNOWN_SYMBOL", "news_sentiment_score": 0.5}
    out = _writer([_news()]).apply(kline)
    assert out["news_sentiment_score"] == 0.5


def test_load_is_cached_across_calls():
    source = _FakeSource([_news()])
    writer = _mod().NewsSentimentWriter(source=source, ttl_s=300)
    writer.apply({"symbol": "BTC"})
    writer.apply({"symbol": "BTC"})
    assert source.calls == 1


def test_score_for_returns_none_without_target():
    writer = _writer([])
    assert writer.score_for("BTC") is None
    assert writer.score_for("UNKNOWN_SYMBOL") is None


def test_broken_source_fails_open():
    class _Broken:
        def load(self, *, now=None):
            raise RuntimeError("boom")

    kline = {"symbol": "BTC", "news_sentiment_score": 0.5}
    out = _mod().NewsSentimentWriter(source=_Broken()).apply(kline)
    assert out["news_sentiment_score"] == 0.5
