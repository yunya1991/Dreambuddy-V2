#!/usr/bin/env python3
"""新闻明细只读查询（云端本地门禁接口的后端）。

数据源（只读，不写任何文件）:
    39-金融语义蒸馏系统/news_digest.json   全量 + 30 天去重检索库（优先）
    39-金融语义蒸馏系统/hot_news.json      24h top50 影响力榜（降级回退）

用法:
    python3 scripts/news_items.py --window 24h --limit 50 --offset 0
    python3 scripts/news_items.py --window 7d --topic crypto_reg --min-importance 60
    python3 scripts/news_items.py --window 30d --q BTC --sentiment 利空

输出: news_items/v1 JSON；只读，无副作用。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA = "news_items/v1"
REPO = Path(__file__).resolve().parents[2]
NEWS_DIR = REPO / "39-金融语义蒸馏系统"
HOT_PATH = Path(os.environ.get("HOT_NEWS_PATH") or NEWS_DIR / "hot_news.json")
DIGEST_PATH = Path(os.environ.get("NEWS_DIGEST_PATH") or NEWS_DIR / "news_digest.json")
EVENT_29_RUN = REPO / "29-事件驱动策略系统" / "run.py"

WINDOW_HOURS = {"24h": 24, "7d": 168, "30d": 720}
LIMIT_MAX = 500
SENTIMENT_ALIASES = {
    "利好": "利好",
    "positive": "利好",
    "bullish": "利好",
    "利空": "利空",
    "negative": "利空",
    "bearish": "利空",
    "中性": "中性",
    "neutral": "中性",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _parse_ts(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _digest(*parts: Any) -> str:
    raw = "|".join("" if part is None else str(part) for part in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _load_json(path: Path) -> Tuple[Dict[str, Any], str]:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        return {}, "missing:{}".format(path.name)
    except (OSError, json.JSONDecodeError) as exc:
        return {}, "invalid:{}:{}".format(path.name, exc)
    return (payload if isinstance(payload, dict) else {}), ""


def _sentiment(item: Dict[str, Any]) -> Dict[str, Any]:
    value = item.get("sentiment")
    if isinstance(value, dict):
        return {
            "label": value.get("label"),
            "score": value.get("score"),
            "confidence": value.get("confidence"),
        }
    if isinstance(value, str):
        return {"label": value, "score": None, "confidence": None}
    return {"label": None, "score": None, "confidence": None}


def _detect_lang(title: str, explicit: Any = None) -> str:
    normalized = str(explicit or "").strip().lower()
    if normalized in {"zh", "en"}:
        return normalized
    if re.search(r"[\u4e00-\u9fff]", title):
        return "zh"
    if re.search(r"[A-Za-z]", title):
        return "en"
    return "unknown"


def _normalize(item: Dict[str, Any]) -> Dict[str, Any]:
    sentiment = _sentiment(item)
    title = item.get("title") or item.get("title_short") or ""
    published = item.get("published_at") or item.get("ts")
    tags = item.get("tags") if isinstance(item.get("tags"), dict) else {}
    return {
        "event_id": item.get("event_id") or item.get("id") or _digest(published, title),
        "title": title,
        "title_short": item.get("title_short") or title,
        "lang": _detect_lang(title, item.get("lang")),
        "topic": item.get("topic"),
        "topics": item.get("topics") or ([item.get("topic")] if item.get("topic") else []),
        "event_type": item.get("event_type"),
        "event_class": item.get("event_class") or tags.get("event_class"),
        "legacy_type": item.get("legacy_type"),
        "tags": tags,
        "symbols": item.get("symbols") or [],
        "entities": item.get("entities") or [],
        "scope": item.get("scope"),
        "sentiment": sentiment,
        "importance": item.get("importance"),
        "parts": item.get("parts") if isinstance(item.get("parts"), dict) else {},
        "published_at": published,
        "origin": item.get("origin"),
        "source_url": item.get("source_url"),
        "body_ref": item.get("body_ref"),
        "source_count": item.get("source_count"),
        "dup_count": item.get("dup_count"),
        "recomputed": item.get("recomputed"),
        "rank": item.get("rank"),
    }


def _load_source(window: str) -> Dict[str, Any]:
    """优先全量 30 天检索库；缺失时回退 24h 热点榜。"""
    digest, digest_error = _load_json(DIGEST_PATH)
    digest_items = digest.get("items") if isinstance(digest.get("items"), list) else []
    if digest_items:
        return {
            "source": "news_digest",
            "payload": digest,
            "items": digest_items,
            "degraded": False,
            "degraded_reason": "",
        }
    hot, hot_error = _load_json(HOT_PATH)
    hot_items = hot.get("top") if isinstance(hot.get("top"), list) else []
    reason = digest_error or hot_error or "empty"
    return {
        "source": "hot_news",
        "payload": hot,
        "items": hot_items,
        "degraded": True,
        "degraded_reason": "news_digest 不可用，回退 hot_news top50（{}）".format(reason),
    }


def _in_window(item: Dict[str, Any], cutoff: datetime) -> bool:
    stamp = _parse_ts(item.get("published_at") or item.get("ts"))
    return stamp is not None and stamp >= cutoff


def _wanted_sentiment(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    return SENTIMENT_ALIASES.get(value.strip().lower(), SENTIMENT_ALIASES.get(value.strip()))


def _topic_set(value: Optional[str]) -> set:
    if not value:
        return set()
    return {part.strip() for part in value.split(",") if part.strip()}


def _asset_classes(item: Dict[str, Any]) -> set:
    tags = item.get("tags") or {}
    values = list(tags.get("asset_class") or [])
    values.extend(
        entity.get("asset_class")
        for entity in item.get("entities") or []
        if isinstance(entity, dict)
    )
    return {value for value in values if value}


def _regions(item: Dict[str, Any]) -> set:
    tags = item.get("tags") or {}
    return {value for value in tags.get("region") or [] if value}


def retained_distributions(payload: Dict[str, Any]) -> Dict[str, Any]:
    """返回 News 的最终保留样本分布；旧摘要缺少 retained_* 时现场重算。

    注意：不能回退到顶层 coverage/topic_dist，它们是截断前全窗口口径，
    其中 topic_dist 仍供 L1 未分类比例使用。
    """
    stored_coverage = payload.get("retained_coverage")
    stored_topics = payload.get("retained_topic_dist")
    if isinstance(stored_coverage, dict) and isinstance(stored_topics, dict):
        return {
            "coverage": stored_coverage,
            "topic_dist": stored_topics,
            "coverage_basis": payload.get("retained_dist_basis") or "retained_items_stored",
        }
    raw_items = payload.get("items") if isinstance(payload.get("items"), list) else []
    days = int(payload.get("window_days") or 30)
    end = _parse_ts(payload.get("generated_at")) or _now()
    counts: Dict[str, int] = {}
    topics: Counter = Counter()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        stamp = _parse_ts(item.get("ts") or item.get("published_at"))
        if stamp is not None:
            day = stamp.astimezone(timezone.utc).strftime("%Y-%m-%d")
            counts[day] = counts.get(day, 0) + 1
        values = item.get("topics") or ([item.get("topic")] if item.get("topic") else [])
        for topic in values:
            if topic:
                topics[topic] += 1
    coverage = {}
    for offset in range(days - 1, -1, -1):
        day = (end - timedelta(days=offset)).astimezone(timezone.utc).strftime("%Y-%m-%d")
        coverage[day] = counts.get(day, 0)
    return {
        "coverage": coverage,
        "topic_dist": dict(topics.most_common()),
        "coverage_basis": "retained_items_recomputed",
    }


def _facets(items: List[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    fields = {
        "topics": lambda item: item.get("topics") or [],
        "asset_class": _asset_classes,
        "event_class": lambda item: [item.get("event_class")] if item.get("event_class") else [],
        "region": _regions,
        "sentiment": lambda item: (
            [item.get("sentiment", {}).get("label")]
            if item.get("sentiment", {}).get("label")
            else []
        ),
    }
    return {
        name: dict(Counter(value for item in items for value in getter(item)))
        for name, getter in fields.items()
    }


def enrich_items_with_event29(
    items: List[Dict[str, Any]], *, include_track: bool = False
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """调用 29 域只读 CLI 附加逐事件画像；任何失败均降级为 event29=None。"""
    if not items:
        return items, {"available": False, "reason": "no_items"}
    try:
        completed = subprocess.run(
            [sys.executable, str(EVENT_29_RUN), "news-insights"],
            input=json.dumps({"items": items, "include_track": include_track}, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        if completed.returncode != 0:
            reason = (completed.stderr or completed.stdout or "nonzero_exit")[-300:]
            raise RuntimeError(reason)
        payload = json.loads(completed.stdout)
        annotations = payload.get("items") or []
        if len(annotations) != len(items):
            raise ValueError("annotation_count_mismatch")
        for item, annotation in zip(items, annotations, strict=True):
            item["event29"] = annotation
        return items, {
            "available": True,
            "schema": payload.get("schema"),
            "as_of": payload.get("as_of"),
            "track": payload.get("track") if include_track else None,
            "gate": payload.get("gate"),
        }
    except (
        OSError,
        RuntimeError,
        ValueError,
        json.JSONDecodeError,
        subprocess.TimeoutExpired,
    ) as exc:
        for item in items:
            item["event29"] = None
        return items, {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def query(
    window: str = "24h",
    limit: int = 50,
    offset: int = 0,
    topic: Optional[str] = None,
    q: Optional[str] = None,
    min_importance: Optional[float] = None,
    sentiment: Optional[str] = None,
    asset_class: Optional[str] = None,
    event_class: Optional[str] = None,
    symbol: Optional[str] = None,
    region: Optional[str] = None,
    lang: str = "zh",
    enrich_29: bool = False,
) -> Dict[str, Any]:
    source = _load_source(window)
    items = [_normalize(item) for item in source["items"] if isinstance(item, dict)]
    cutoff = _now() - timedelta(hours=WINDOW_HOURS.get(window, 24))
    # hot_news 本身已是 24h 榜；digest 需要按窗口切片
    if source["source"] == "news_digest":
        items = [item for item in items if _in_window(item, cutoff)]
    if lang != "all":
        items = [item for item in items if item.get("lang") == lang]

    topics = _topic_set(topic)
    asset_classes = _topic_set(asset_class)
    event_classes = _topic_set(event_class)
    regions = {value.upper() for value in _topic_set(region)}
    symbols_wanted = {s.strip().upper() for s in _topic_set(symbol)}
    wanted_sentiment = _wanted_sentiment(sentiment)
    keyword = (q or "").strip().lower()

    def matches(item: Dict[str, Any], skip: Optional[str] = None) -> bool:
        if skip != "topic" and topics and not (topics & set(item.get("topics") or [])):
            return False
        if skip != "asset_class" and asset_classes and not (asset_classes & _asset_classes(item)):
            return False
        if skip != "event_class" and event_classes:
            tags = item.get("tags") or {}
            hit = (
                item.get("event_class") in event_classes
                or tags.get("event_class") in event_classes
                or item.get("event_type") in event_classes
            )
            if not hit:
                return False
        if (
            skip != "region"
            and regions
            and not (regions & {value.upper() for value in _regions(item)})
        ):
            return False
        item_symbols = {str(s).upper() for s in item.get("symbols") or []}
        item_symbols.update(
            str(entity.get("symbol") or "").upper()
            for entity in item.get("entities") or []
            if isinstance(entity, dict)
        )
        if symbols_wanted and not (symbols_wanted & item_symbols):
            return False
        if (
            skip != "sentiment"
            and wanted_sentiment
            and item.get("sentiment", {}).get("label") != wanted_sentiment
        ):
            return False
        if min_importance is not None:
            importance = item.get("importance")
            if not isinstance(importance, (int, float)) or importance < min_importance:
                return False
        if keyword:
            tags = item.get("tags") or {}
            searchable = [item.get("title"), item.get("event_type"), tags.get("actor")]
            searchable.extend(item.get("symbols") or [])
            for entity in item.get("entities") or []:
                if isinstance(entity, dict):
                    searchable.extend([entity.get("name"), entity.get("symbol")])
            haystack = " ".join(str(value) for value in searchable if value).lower()
            if keyword not in haystack:
                return False
        return True

    matched = [item for item in items if matches(item)]
    # 每个分面忽略自身筛选，保留其他条件下的可选值与计数，避免选中后下拉只剩一项。
    facets: Dict[str, Dict[str, int]] = {}
    for facet_name, skip in (
        ("topics", "topic"),
        ("asset_class", "asset_class"),
        ("event_class", "event_class"),
        ("region", "region"),
        ("sentiment", "sentiment"),
    ):
        pool = [item for item in items if matches(item, skip=skip)]
        facets[facet_name] = _facets(pool)[facet_name]

    matched.sort(
        key=lambda item: (item.get("importance") or 0, item.get("published_at") or ""),
        reverse=True,
    )
    page_limit = max(1, min(int(limit), LIMIT_MAX))
    page_offset = max(0, int(offset))
    page = matched[page_offset : page_offset + page_limit]
    event29_meta: Dict[str, Any] = {"available": False, "reason": "disabled"}
    if enrich_29:
        try:
            page, event29_meta = enrich_items_with_event29(page)
        except Exception as exc:  # 边界兜底：29 是附加信息，绝不能让新闻查询整体失败
            for item in page:
                item["event29"] = None
            event29_meta = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}

    source_payload = source["payload"]
    distributions = (
        retained_distributions(source_payload)
        if source["source"] == "news_digest"
        else {
            "coverage": source_payload.get("coverage") or {},
            "topic_dist": source_payload.get("topic_dist") or {},
            "coverage_basis": "hot_news_window",
        }
    )
    return {
        "schema": SCHEMA,
        "generated_at": _iso(_now()),
        "source": source["source"],
        "source_generated_at": source_payload.get("generated_at"),
        "window": window,
        "window_h": WINDOW_HOURS.get(window, 24),
        "window_hours": WINDOW_HOURS.get(window, 24),
        "lang": lang,
        "scanned": len(items),
        "total": len(items),
        "matched": len(matched),
        "offset": page_offset,
        "limit": page_limit,
        "returned": len(page),
        "has_more": page_offset + len(page) < len(matched),
        "degraded": source["degraded"],
        "degraded_reason": source["degraded_reason"],
        "coverage_note": source["degraded_reason"] or None,
        "stats": source_payload.get("stats") or {},
        "coverage": distributions["coverage"],
        "coverage_basis": distributions["coverage_basis"],
        "topic_dist": distributions["topic_dist"],
        "coverage_tags": source_payload.get("coverage_tags") or {},
        "tag_dist": source_payload.get("tag_dist") or {},
        "facets": facets,
        "event29": event29_meta,
        "items": page,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="新闻明细只读查询（云端本地门禁后端）")
    parser.add_argument("--window", choices=list(WINDOW_HOURS), default="24h")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--topic", default=None)
    parser.add_argument("--q", default=None)
    parser.add_argument("--min-importance", type=float, default=None)
    parser.add_argument("--sentiment", default=None)
    parser.add_argument(
        "--asset-class",
        default=None,
        help="equity_us,equity_cn,equity_hk,crypto,commodity,fx,rates,index,macro",
    )
    parser.add_argument(
        "--event-class",
        default=None,
        help="macro,corporate,regulatory_legal,geopolitics,crypto,tech,market",
    )
    parser.add_argument("--symbol", default=None, help="逗号分隔标的，如 NVDA,BTC")
    parser.add_argument("--region", default=None, help="逗号分隔地区，如 US,CN,GLOBAL")
    parser.add_argument("--lang", choices=["zh", "en", "all"], default="zh")
    parser.add_argument("--enrich-29", action="store_true", help="附加29域只读事件画像")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    payload = query(
        window=args.window,
        limit=args.limit,
        offset=args.offset,
        topic=args.topic,
        q=args.q,
        min_importance=args.min_importance,
        sentiment=args.sentiment,
        asset_class=args.asset_class,
        event_class=args.event_class,
        symbol=args.symbol,
        region=args.region,
        lang=args.lang,
        enrich_29=args.enrich_29,
    )
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
