"""news_writeback — 把 29 新闻轨情绪回写进 kline_data。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.1 / §5.2
依赖: event_driven.news_event_source

用途：
    把 ``sentiment_for_symbol`` 的结果写入消费方（23 DataPipeline / 29 入口）
    的 ``kline_data["news_sentiment_score"]``，补齐宏观轨长期空转的 news 维。

边界：
    - 仅当该标的所属桶存在新闻 target 时才覆盖；
    - 无 target / 数据源异常 → 保留调用方原值（FAIL-OPEN），不写 0.5 覆盖；
    - 结果始终 clamp 到 [0,1]，并标注来源 ``29-news-shock``。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .event_asset_matrix import bucket_of
from .news_event_source import NewsEventSource, NewsTrack

__all__ = ["NewsSentimentWriter", "get_news_sentiment_writer"]

DEFAULT_TTL_S = 300.0


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


class NewsSentimentWriter:
    """新闻情绪 → kline_data 回写器（带 TTL 缓存）。"""

    def __init__(
        self,
        hot_news_path: str | Path | None = None,
        *,
        ttl_s: float = DEFAULT_TTL_S,
        min_strength: float = 0.0,
        source: Any | None = None,
    ) -> None:
        self._source = source if source is not None else NewsEventSource(hot_news_path)
        self.ttl_s = float(ttl_s)
        self.min_strength = float(min_strength)
        self._track: NewsTrack | None = None
        self._loaded_at: float = 0.0

    def _current_track(self) -> NewsTrack | None:
        now = time.monotonic()
        if self._track is None or (now - self._loaded_at) >= self.ttl_s:
            try:
                self._track = self._source.load()
            except Exception:  # noqa: BLE001 — 回写不得影响主链路
                return None
            self._loaded_at = now
        return self._track

    def score_for(self, symbol: str) -> float | None:
        """标的所属桶有 target 时返回 [0,1] 情绪分，否则 None。"""
        track = self._current_track()
        if track is None:
            return None
        bucket = bucket_of(symbol)
        if bucket is None:
            return None
        target = track.targets.get(bucket)
        if target is None or target.strength < self.min_strength:
            return None
        return _clamp((target.score + 1.0) / 2.0)

    def apply(self, kline_data: dict) -> dict:
        """就地写入并返回 kline_data；无目标时保持原字段不变。"""
        symbol = kline_data.get("symbol")
        if not symbol:
            return kline_data
        score = self.score_for(str(symbol))
        if score is None:
            return kline_data
        rounded = round(score, 4)
        kline_data["news_sentiment_score"] = rounded
        kline_data["sentiment"] = rounded
        kline_data["news_sentiment_source"] = "29-news-shock"
        return kline_data


_WRITER: NewsSentimentWriter | None = None


def get_news_sentiment_writer() -> NewsSentimentWriter:
    """进程内单例（供 23 DataPipeline / 29 入口复用）。"""
    global _WRITER
    if _WRITER is None:
        _WRITER = NewsSentimentWriter()
    return _WRITER
