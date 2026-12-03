"""Cointelegraph 中文 → canonical EventRecord 适配器（B1：crypto 新闻源接入 events.jsonl）。

断链与 odaily_newsflash 同源：`CointelegraphCnCollector`（BaseCollector）只写 PG/SQLite
`records`，未进入 `events.jsonl` 规范事件链路，39 语义系统零条 Cointelegraph 内容。
本适配器把 DataRecord 映射为 EventRecord，由 `collect_events.py` 统一落盘。

设计（对齐 odaily_newsflash_adapter）：
  · 复用 `_classify.classify` 映射到 §3.1 的 13 种 type；
  · Cointelegraph 采集器不暴露发布时间，`event_time`/`available_at` 取 `record.timestamp`
    （采集时刻），保证 available_at 必填契约与可回测性；
  · 标的：classify 抓到的 BTC/ETH 等 + 英文 crypto 关键词兜底，默认 ["CRYPTO"]；
  · 正文（summary）写入 bodies.jsonl，事件只存 body_ref。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from data_center.collectors.news.cointelegraph_cn import CointelegraphCnCollector
from data_center.collectors.tradefin._classify import classify
from data_center.collectors.tradefin._result import CollectResult
from data_center.collectors.tradefin._util import now_utc, to_iso
from data_center.events.body_store import body_ref, make_body_id

logger = logging.getLogger(__name__)

SOURCE = "cointelegraph_cn"
DEFAULT_SYMBOL = "CRYPTO"

# 英文 crypto 关键词 → 标的（classify 只覆盖中文，这里补英文快讯的标的归因）
_EN_CRYPTO: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("bitcoin", "btc", "xbt"), ("BTC",)),
    (("ethereum", "eth", "ether"), ("ETH",)),
    (("solana", "sol"), ("SOL",)),
    (("ripple", "xrp"), ("XRP",)),
    (("cardano", "ada"), ("ADA",)),
    (("dogecoin", "doge"), ("DOGE",)),
)

_collector = CointelegraphCnCollector()


def _en_crypto_symbols(text: str) -> list[str]:
    hay = (text or "").lower()
    out: list[str] = []
    for keywords, codes in _EN_CRYPTO:
        if any(kw in hay for kw in keywords):
            for c in codes:
                if c not in out:
                    out.append(c)
    return out


def _parse_ts(ts: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(ts or "").replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _symbols(title: str, text: str) -> list[str]:
    _, cls_syms = classify(title, text)
    out = list(cls_syms)
    for s in _en_crypto_symbols(f"{title} {text}"):
        if s not in out:
            out.append(s)
    # classify 默认兜底 ["MACRO"]；crypto 新闻若无明确标的，用 CRYPTO 而非 MACRO，
    # 避免与宏观快讯混淆（39/29 按 symbols 也能识别 crypto 桶）。
    if out == ["MACRO"]:
        return [DEFAULT_SYMBOL]
    return out or [DEFAULT_SYMBOL]


def fetch(days: int = 30, now: datetime | None = None) -> CollectResult:
    """拉取 Cointelegraph 中文首页新闻，过滤 days 窗口，输出 EventRecord + 正文。"""
    now = now or now_utc()
    start = now - timedelta(days=days)
    fetched_at = to_iso(now)
    result = CollectResult()

    try:
        records = _collector.fetch({})
    except Exception as e:  # noqa: BLE001 — FAIL-OPEN：单源失败不影响其他源
        logger.warning("[cointelegraph_cn] 采集失败：%s", e)
        return result

    for rec in records:
        metrics = rec.metrics or {}
        raw = rec.raw or {}
        title = str(metrics.get("title") or raw.get("title") or "").strip()
        summary = str(metrics.get("summary") or raw.get("summary") or "").strip()
        url = str(metrics.get("link") or raw.get("link") or "").strip()
        text = summary or title
        if not title:
            continue
        if url and not url.startswith("http"):
            url = "https://cn.cointelegraph.com" + url

        ts = _parse_ts(str(rec.timestamp or ""))
        if ts is None:
            continue
        published = to_iso(ts)
        if not (start <= ts <= now):
            continue

        type_, _ = classify(title, text)
        symbols = _symbols(title, text)
        # url 可能为空，用采集时间兜底构造，满足 body_store url 必填契约
        safe_url = url or f"https://cn.cointelegraph.com/#{ts.strftime('%Y%m%d%H%M%S')}"
        body_id = make_body_id(SOURCE, safe_url, published)

        result.events.append(
            {
                "type": type_,
                "subtype": "news",
                "symbols": symbols,
                "sector": "crypto",
                "event_time": published,
                "available_at": published,
                "source": SOURCE,
                "source_url": url or None,
                "title": title,
                "body_ref": body_ref(body_id),
                "confidence": 0.5,
                "quality": "B",
            }
        )
        result.bodies.append(
            {
                "id": body_id,
                "source": SOURCE,
                "url": safe_url,
                "title": title,
                "content_text": text,
                "date_published": published,
                "fetched_at": fetched_at,
                "fetch_ok": True,
                "lang": "zh",
            }
        )
    return result


def guard_stats() -> dict:
    """collect_events.py 会调用各源的 guard_stats；cointelegraph 未接入 SourceGuard，返回空。"""
    return {}
