"""Crypto 英文 RSS → canonical EventRecord 适配器（B1：免 key 跨源互证）。

为什么独立写而不复用 FeedparserCollector：
  · FeedparserCollector 把所有 feed 的 source 统一写成 "feedparser"，且不保留 entry 发布
    时间（用抓取时刻）——B3 corroboration 需要 distinct origin 与真实发布时间，因此本适配器
    按 feed 域名设 source（coindesk / theblock / …），并取 entry.published_parsed。
  · 经验 1972001：RSS 308 重定向需跟随、非 XML 伪 RSS 源需跳过。feedparser 内部 urllib
    默认跟随重定向；本适配器对 bozo 且零 entry 的响应直接跳过该 feed，避免伪源拖垮链路。

环境变量：
  DC_CRYPTO_RSS_FEEDS  可选，JSON 列表 [{"origin":"coindesk","url":"..."}, ...]，
                       解析失败或缺省时回退 DEFAULT_FEEDS（FAIL-OPEN）。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone

from data_center.collectors.tradefin._classify import classify
from data_center.collectors.tradefin._result import CollectResult
from data_center.collectors.tradefin._util import now_utc, to_iso
from data_center.events.body_store import body_ref, make_body_id

logger = logging.getLogger(__name__)

DEFAULT_FEEDS: tuple[dict, ...] = (
    {"origin": "coindesk", "url": "https://www.coindesk.com/arc/outboundfeeds/rss/"},
    {"origin": "theblock", "url": "https://www.theblock.co/rss.xml"},
    {"origin": "bitcoinmag", "url": "https://bitcoinmagazine.com/feed"},
    {"origin": "decrypt", "url": "https://decrypt.co/feed"},
    {"origin": "cryptoslate", "url": "https://cryptoslate.com/feed/"},
)

# 英文 crypto 关键词 → 标的（与 cointelegraph_cn_adapter 保持一致）
_EN_CRYPTO: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("bitcoin", "btc", "xbt"), ("BTC",)),
    (("ethereum", "eth", "ether"), ("ETH",)),
    (("solana", "sol"), ("SOL",)),
    (("ripple", "xrp"), ("XRP",)),
    (("cardano", "ada"), ("ADA",)),
    (("dogecoin", "doge"), ("DOGE",)),
)


def _load_feeds() -> list[dict]:
    raw = os.environ.get("DC_CRYPTO_RSS_FEEDS", "").strip()
    if not raw:
        return [dict(f) for f in DEFAULT_FEEDS]
    try:
        feeds = json.loads(raw)
        out = [
            {"origin": str(f["origin"]), "url": str(f["url"])}
            for f in feeds
            if isinstance(f, dict) and f.get("origin") and f.get("url")
        ]
        return out or [dict(f) for f in DEFAULT_FEEDS]
    except (json.JSONDecodeError, TypeError, KeyError):
        logger.warning("[crypto_rss] DC_CRYPTO_RSS_FEEDS 解析失败，回退默认源")
        return [dict(f) for f in DEFAULT_FEEDS]


def _fetch_entries(url: str) -> list[dict]:
    """抓取并解析单个 feed，返回 entry dict 列表；伪 RSS / 异常返回 []。"""
    try:
        import feedparser  # 延迟导入：未安装时本适配器整体 fail-open
    except Exception:  # noqa: BLE001
        return []
    try:
        parsed = feedparser.parse(url)
    except Exception:  # noqa: BLE001 — 单 feed 失败不影响其他 feed
        return []
    entries = parsed.get("entries", []) if isinstance(parsed, dict) else []
    # 伪 RSS（返回 HTML）：bozo 且无 entry → 跳过
    if not entries:
        return []
    return [e for e in entries if isinstance(e, dict)]


def _entry_published(entry: dict, now: datetime) -> str:
    for key in ("published_parsed", "updated_parsed"):
        st = entry.get(key)
        if st and len(st) >= 6:
            try:
                return to_iso(datetime(*st[:6], tzinfo=timezone.utc))
            except (ValueError, TypeError):
                continue
    return to_iso(now)


def _en_crypto_symbols(text: str) -> list[str]:
    hay = (text or "").lower()
    out: list[str] = []
    for keywords, codes in _EN_CRYPTO:
        if any(kw in hay for kw in keywords):
            for c in codes:
                if c not in out:
                    out.append(c)
    return out


def _symbols(title: str, text: str) -> list[str]:
    _, cls_syms = classify(title, text)
    out = list(cls_syms)
    for s in _en_crypto_symbols(f"{title} {text}"):
        if s not in out:
            out.append(s)
    if out == ["MACRO"]:
        return ["CRYPTO"]
    return out or ["CRYPTO"]


def fetch(days: int = 30, now: datetime | None = None) -> CollectResult:
    """拉取所有 crypto RSS feed，过滤 days 窗口，输出 EventRecord + 正文。"""
    now = now or now_utc()
    start = now - timedelta(days=days)
    fetched_at = to_iso(now)
    result = CollectResult()

    for feed in _load_feeds():
        origin = feed["origin"]
        url = feed["url"]
        entries = _fetch_entries(url)
        if not entries:
            logger.info("[crypto_rss] %s 无 entry（跳过）", origin)
            continue
        for entry in entries:
            title = str(entry.get("title") or "").strip()
            link = str(entry.get("link") or "").strip()
            summary = str(entry.get("summary") or entry.get("description") or "").strip()
            text = summary or title
            if not title:
                continue
            published = _entry_published(entry, now)
            try:
                ts = datetime.fromisoformat(published.replace("Z", "+00:00"))
            except (ValueError, TypeError):
                continue
            if not (start <= ts <= now):
                continue

            type_, _ = classify(title, text)
            symbols = _symbols(title, text)
            safe_url = link or f"https://{origin}/#entry"
            body_id = make_body_id(origin, safe_url, published)

            result.events.append(
                {
                    "type": type_,
                    "subtype": "news",
                    "symbols": symbols,
                    "sector": "crypto",
                    "event_time": published,
                    "available_at": published,
                    "source": origin,
                    "source_url": link or None,
                    "title": title[:200],
                    "lang": "en",
                    "body_ref": body_ref(body_id),
                    "confidence": 0.5,
                    "quality": "B",
                }
            )
            result.bodies.append(
                {
                    "id": body_id,
                    "source": origin,
                    "url": safe_url,
                    "title": title[:200],
                    "content_text": text,
                    "date_published": published,
                    "fetched_at": fetched_at,
                    "fetch_ok": True,
                    "lang": "en",
                }
            )
    return result


def guard_stats() -> dict:
    return {}
