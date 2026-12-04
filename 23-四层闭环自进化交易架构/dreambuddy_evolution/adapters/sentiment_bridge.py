"""
SentimentBridge — 桥接 SentimentEngine 输出为 R_reflexivity 所需的 news_sentiment_score
SPEC §2.3

FAIL-OPEN 三级（对齐硬约束 VM-1788443193342）:
  L0: USE_FINBERT=0 → 规则引擎 → quality 扣 0.15
  L1: SentimentEngine 加载失败 → score=0.5 (中性)
  L2: 单条文本异常 → 该条 score=0.0
  L3: 数据源查询失败 → score=0.5

缓存模式：6h 更新一次，避免每轮调用 FinBERT
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CACHE_TTL = 6 * 3600  # 6 小时
_NEWS_DIGEST_WINDOW_HOURS = 24.0  # news_digest 聚合时间窗（近期全市场新闻情绪）


def _default_news_digest_path() -> str:
    """repo_root/39-金融语义蒸馏系统/news_digest.json（adapters 上三级到 repo 根）。"""
    root = Path(__file__).resolve().parents[3]
    return str(root / "39-金融语义蒸馏系统" / "news_digest.json")


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


class SentimentBridge:
    """SentimentEngine 桥接器"""

    def __init__(
        self,
        data_center_db: str | None = None,
        sentiment_engine: Any = None,
        cache_ttl: int = _CACHE_TTL,
        pg_dsn: str | None = None,
        news_digest_path: str | None = None,
        news_digest_window_hours: float = _NEWS_DIGEST_WINDOW_HOURS,
    ) -> None:
        from .data_center import DataCenterAdapter

        self._db_path = data_center_db
        self._data_center = DataCenterAdapter(data_center_db, pg_dsn=pg_dsn)
        self._engine = sentiment_engine
        self._cache_ttl = cache_ttl
        self._cached_score: float = 0.5
        self._cache_ts: float = 0.0
        # 复用 39 域 news_digest 的中文 FinBERT 情绪分（与前端新闻 tab 同源）。
        # 默认禁用（不改变既有默认行为）；由 NEWS_DIGEST_PATH env 或显式 news_digest_path 开启。
        # news_digest_path: None=读 env(未设则禁用)；""=显式禁用；其余=指定路径。
        # 文件缺失/异常自动回退规则路径（FAIL-OPEN）。
        if news_digest_path is not None:
            self._news_digest_path = news_digest_path
        else:
            self._news_digest_path = os.environ.get("NEWS_DIGEST_PATH", "")
        self._news_digest_window_hours = float(news_digest_window_hours)

    def get_sentiment_score(self, symbol: str | None = None) -> float:
        """
        获取 news_sentiment_score ∈ [0, 1]。

        缓存模式下每 cache_ttl 秒更新一次。
        """
        now = time.time()
        if now - self._cache_ts < self._cache_ttl:
            return self._cached_score

        score = self._compute_score(symbol)
        self._cached_score = score
        self._cache_ts = now
        return score

    def _score_from_news_digest(self, symbol: str | None = None) -> float | None:
        """优先复用 39 域 news_digest 的中文 FinBERT 情绪分（score∈[-1,1]）。

        口径：取近 window_hours 内**全市场**新闻 score 均值（与原"最近快讯不分 symbol"
        的全市场情绪语义一致），归一化 [-1,1]→[0,1]。无有效数据/异常返回 None 回退。
        """
        try:
            if not self._news_digest_path:  # 显式禁用（""）→ 直接回退
                return None
            path = Path(self._news_digest_path)
            if not path.exists():
                return None
            payload = json.loads(path.read_text(encoding="utf-8"))
            items = payload.get("items")
            if not isinstance(items, list) or not items:
                return None
            cutoff = datetime.now(timezone.utc) - timedelta(hours=self._news_digest_window_hours)
            scores: list[float] = []
            for it in items:
                ts = _parse_iso(it.get("ts") or it.get("published_at"))
                if ts is None or ts < cutoff:
                    continue
                sent = it.get("sentiment")
                raw = sent.get("score") if isinstance(sent, dict) else None
                if isinstance(raw, (int, float)):
                    scores.append(float(raw))
            if not scores:
                return None
            avg = sum(scores) / len(scores)
            return max(0.0, min(1.0, (avg + 1.0) / 2.0))
        except Exception as e:
            logger.debug("[FO] news_digest score fail → fallback rule: %s", e)
            return None

    def _compute_score(self, symbol: str | None = None) -> float:
        """情绪分数：优先 news_digest 中文 FinBERT 分，回退 odaily 快讯规则引擎。"""
        digest_score = self._score_from_news_digest(symbol)
        if digest_score is not None:
            return digest_score
        texts = self._fetch_recent_newsflash()
        if not texts:
            return 0.5  # L3: 数据源失败

        engine = self._get_engine()
        if engine is None:
            return 0.5  # L1: 引擎加载失败

        scores = []
        for text in texts:
            try:
                result = engine.analyze_text(text)
                raw = float(result.get("score", 0.0))
                scores.append(raw)
            except Exception as e:
                logger.debug("[FO] single text sentiment fail: %s", e)
                scores.append(0.0)  # L2: 单条异常

        if not scores:
            return 0.5

        # 时间加权聚合 (简单平均；后续可加 time_decay)
        avg = sum(scores) / len(scores)
        # 归一化 [-1, +1] → [0, 1]
        return max(0.0, min(1.0, (avg + 1.0) / 2.0))

    def _get_engine(self) -> Any:
        """获取 SentimentEngine 实例（延迟加载，单例）"""
        if self._engine is not None:
            return self._engine

        try:
            import sys as _sys

            # 尝试导入 SentimentEngine
            _engine_path = None
            for p in _sys.path:
                if "9-基本面分析" in p:
                    _engine_path = p
                    break

            if _engine_path is None:
                # 尝试从项目根目录导入
                from pathlib import Path

                _root = Path(__file__).resolve().parent.parent.parent.parent
                _bp = str(_root / "9-基本面分析" / "engines")
                if _bp not in _sys.path:
                    _sys.path.insert(0, _bp)

            from sentiment_engine import SentimentEngine  # type: ignore

            self._engine = SentimentEngine()
            return self._engine

        except Exception as e:
            logger.warning("[FO] SentimentEngine load fail (L1): %s", e)
            return None

    def _fetch_recent_newsflash(self, count: int = 5) -> list[str]:
        """查询最近 N 条 odaily 快讯文本（PG records / sqlite 兼容，已去 HTML）。"""
        try:
            return [
                r["text"] for r in self._data_center.query_recent_newsflash(limit=max(count, 5))
            ]
        except Exception as e:
            logger.debug("[FO] newsflash fetch fail: %s", e)
            return []

    def invalidate_cache(self) -> None:
        """手动失效缓存（测试用）"""
        self._cache_ts = 0.0
