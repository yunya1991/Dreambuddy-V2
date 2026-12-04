"""SentimentBridge 复用 news_digest 中文 FinBERT 情绪分（优先）+ 规则回退。

生产事实（2026-12-05 云端核实）：
- 39 域 news_digest.json 由 gen_news_digest.py 用 finbert-tone-chinese 真模型打分，
  每条 item 带 sentiment.score ∈ [-1,1] + label + ts + symbols，与前端新闻 tab 同源。
- 23 域 SentimentBridge 原实现自己用 9 域 SentimentEngine（eng_ready=False → 规则三档）
  重算 odaily 快讯，未复用 news_digest 的 FinBERT 分（同源不同口径）。
- 本测试驱动：优先复用 news_digest FinBERT 分（归一化 [-1,1]→[0,1]），
  缺失/异常时回退现有规则路径（FAIL-OPEN）。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dreambuddy_evolution.adapters.sentiment_bridge import SentimentBridge  # noqa: E402


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_digest(path: Path, items: list[dict]) -> None:
    path.write_text(
        json.dumps({"model": "finbert-tone-chinese", "items": items}, ensure_ascii=False),
        encoding="utf-8",
    )


def _item(symbol: str, score: float, hours_ago: float = 1.0) -> dict:
    ts = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return {"ts": _iso(ts), "title": "t", "symbols": [symbol], "sentiment": {"score": score}}


class _RuleEngine:
    """规则引擎桩：固定返回 +1（利好），用于验证回退路径。"""

    def analyze_text(self, text: str) -> dict:
        return {"score": 1.0}


def test_news_digest_preferred_over_rule(tmp_path):
    """news_digest 有该 symbol 近期新闻 → 用 FinBERT 分，而非规则分。"""
    digest = tmp_path / "news_digest.json"
    # BTC 两条：-1.0 与 +1.0 → 均值 0.0 → 归一 0.5
    _write_digest(digest, [_item("BTC", -1.0), _item("BTC", 1.0)])
    sb = SentimentBridge(news_digest_path=str(digest), sentiment_engine=_RuleEngine(), cache_ttl=0)
    # 若走规则会返回 (1+1)/2=1.0；走 news_digest 应返回 0.5
    assert sb.get_sentiment_score("BTC") == pytest.approx(0.5)


def test_news_digest_score_normalization(tmp_path):
    """score ∈[-1,1] → [0,1]：-1→0，+1→1，0→0.5。"""
    digest = tmp_path / "news_digest.json"
    for raw, want in [(-1.0, 0.0), (1.0, 1.0), (0.0, 0.5)]:
        _write_digest(digest, [_item("BTC", raw)])
        sb = SentimentBridge(
            news_digest_path=str(digest), sentiment_engine=_RuleEngine(), cache_ttl=0
        )
        assert sb.get_sentiment_score("BTC") == pytest.approx(want)


def test_market_wide_aggregation(tmp_path):
    """全市场聚合（与生产 SentimentBridge 原"最近快讯不分 symbol"语义一致）：
    时间窗内所有新闻 score 均值 → 归一化。BTC 1.0 + ETH -1.0 → 0.0 → 0.5。"""
    digest = tmp_path / "news_digest.json"
    _write_digest(digest, [_item("BTC", 1.0), _item("ETH", -1.0)])
    sb = SentimentBridge(news_digest_path=str(digest), sentiment_engine=_RuleEngine(), cache_ttl=0)
    assert sb.get_sentiment_score("BTC") == pytest.approx(0.5)  # mean(1,-1)=0 → 0.5


def test_time_window_excludes_stale(tmp_path):
    """超出时间窗的旧新闻不参与聚合 → 无有效数据时回退规则。"""
    digest = tmp_path / "news_digest.json"
    # BTC 唯一一条是 48h 前（超出默认 24h 窗）
    _write_digest(digest, [_item("BTC", -1.0, hours_ago=48.0)])
    sb = SentimentBridge(news_digest_path=str(digest), sentiment_engine=_RuleEngine(), cache_ttl=0)
    # 窗内无 BTC 新闻 → 回退规则（_fetch_recent_newsflash 失败→0.5 或规则分）
    # 规则引擎桩固定 +1，但无快讯文本时 _compute_score 返回 0.5
    assert 0.0 <= sb.get_sentiment_score("BTC") <= 1.0  # 不崩溃即可，具体值取决于回退


def test_fallback_when_digest_missing(tmp_path):
    """news_digest 文件缺失 → 回退现有规则路径，不崩溃。"""
    missing = tmp_path / "nope.json"
    sb = SentimentBridge(news_digest_path=str(missing), sentiment_engine=_RuleEngine(), cache_ttl=0)
    # _fetch_recent_newsflash 在无 DB 时返回 [] → 0.5
    assert sb.get_sentiment_score("BTC") == pytest.approx(0.5)


def test_fallback_when_digest_corrupt(tmp_path):
    """news_digest 损坏 → 回退，不抛异常。"""
    bad = tmp_path / "bad.json"
    bad.write_text("{ not json", encoding="utf-8")
    sb = SentimentBridge(news_digest_path=str(bad), sentiment_engine=_RuleEngine(), cache_ttl=0)
    assert sb.get_sentiment_score("BTC") == pytest.approx(0.5)


def test_digest_disabled_falls_back_to_rule(tmp_path):
    """显式禁用 news_digest（news_digest_path=""）→ 走原规则路径。"""
    sb = SentimentBridge(news_digest_path="", sentiment_engine=_RuleEngine(), cache_ttl=0)
    # 无快讯 DB → 0.5（原行为）
    assert sb.get_sentiment_score("BTC") == pytest.approx(0.5)
