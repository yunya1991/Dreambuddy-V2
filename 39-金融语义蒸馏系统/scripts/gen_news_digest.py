# -*- coding: utf-8 -*-
"""gen_news_digest.py — 新闻检索库产物生成（SPEC-41-L1-新闻意图检索 §6）

为什么需要它：hot_news.json 是 24h / top50 影响力榜，天然挤出加密类内容且无历史纵深，
不能作为 `event_listing` 的检索源。本脚本产出全量 + 30 天的检索用摘要库。

输入：semantic_events.jsonl 中 source=="events.jsonl" 且 event 非空的行
逻辑：标题归一化去重（保留最早 + dup_count）→ 计算 importance → 多维标签/实体补打
     → 输出 news_digest/v2（兼容 v1 字段并新增 tags/symbols/tag_dist/coverage_tags）
输出：news_digest.json（覆盖写 + 临时文件原子 rename，可重复执行）

用法：
  python3 gen_news_digest.py                     # 默认 30 天 → 39-金融语义蒸馏系统/news_digest.json
  python3 gen_news_digest.py --window-days 7 --out /tmp/digest.json
"""

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SYS_DIR = os.path.dirname(_THIS_DIR)
_REPO = os.path.dirname(_SYS_DIR)

if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from entity_linker import get_default as _get_entity_linker  # noqa: E402
from gen_semantic_events import (  # noqa: E402
    _apply_sentiment_prior,
    _parse_ts,
    _row_event_type,
    _row_title,
    _sentiment_block,
    importance,
    language_of,
    news_metadata_of,
    normalize_title,
)
from news_taxonomy import classify_event, regions_of, resolve_asset_classes  # noqa: E402

SEMANTIC_PATH = os.environ.get("SEMANTIC_EVENTS_PATH") or os.path.join(
    _SYS_DIR, "semantic_events.jsonl"
)
DIGEST_PATH = os.environ.get("NEWS_DIGEST_PATH") or os.path.join(_SYS_DIR, "news_digest.json")

SCHEMA = "news_digest/v2"
DEFAULT_WINDOW_DAYS = 30
MAX_WINDOW_DAYS = 30
MAX_ITEMS = 8000
MAX_TITLE_LEN = 200
MAX_BYTES = 4 * 1024 * 1024


def _load_rows(path):
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    return rows


def _item_id(title, ts_text):
    return hashlib.sha1(f"{title}|{ts_text}".encode("utf-8")).hexdigest()[:16]


def _atomic_write_compact(path, payload):
    """紧凑 JSON（无缩进）原子写：4MB 上限靠此才够装 8000 条。"""
    tmp = f"{path}.tmp"
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def build_news_digest(rows, now=None, window_days=DEFAULT_WINDOW_DAYS):
    """语义事件行 → 检索摘要库（dict）。纯函数，便于测试。"""
    now = now or datetime.now(timezone.utc)
    window_days = max(1, min(int(window_days), MAX_WINDOW_DAYS))
    cutoff = now - timedelta(days=window_days)

    # 1) 取窗口内 events 源、有 event 块的行
    entries = []
    for row in rows:
        if row.get("source") != "events.jsonl":
            continue
        if not isinstance(row.get("event"), dict):
            continue
        dt = _parse_ts(row.get("timestamp"))
        if dt is None or dt < cutoff or dt > now:
            continue
        title = _row_title(row)
        if not title:
            continue
        entries.append({"row": row, "ts": dt, "title": title, "norm": normalize_title(title)})

    # 2) 按归一化标题去重：保留最早一条，统计重复数与多源印证
    groups = {}
    for entry in entries:
        groups.setdefault(entry["norm"], []).append(entry)

    items = []
    topic_dist = Counter()
    models = Counter()
    tag_dist = {
        k: Counter() for k in ("event_class", "event_type", "asset_class", "topics", "region")
    }
    high_impact = 0
    unscored = 0
    linker = _get_entity_linker()
    for members in groups.values():
        rep = min(members, key=lambda e: e["ts"])
        row = rep["row"]
        origins = {str(m["row"].get("origin") or "unknown") for m in members}
        etype = _row_event_type(row)
        sentiment = _apply_sentiment_prior(rep["title"], row.get("sentiment"), etype)
        topic, tags = news_metadata_of(row, rep["title"])
        score, parts = importance(
            published_at=row.get("timestamp"),
            etype=etype,
            sentiment=sentiment,
            origin=row.get("origin"),
            source_count=len(origins),
            now=now,
            topic=topic,
            title=rep["title"],
        )
        block = _sentiment_block(sentiment)
        if block is None:
            unscored += 1
        elif isinstance(sentiment, dict) and sentiment.get("model"):
            models[sentiment["model"]] += 1
        if score >= 70:
            high_impact += 1
        topic_dist[topic] += 1

        # 多维标签：优先复用语义行已打好的 tags；旧行现场补打（零 token）
        entities = row.get("entities")
        if not isinstance(tags, dict) or not tags.get("event_type"):
            tags = classify_event(rep["title"], "", etype)
            tags["region"] = regions_of(rep["title"])
        if not isinstance(entities, list):
            entities = linker.link(rep["title"])
        if not tags.get("asset_class"):
            tags["asset_class"] = resolve_asset_classes(tags, entities)

        symbols = list(row.get("symbols") or [])
        if not symbols and row.get("symbol") not in (None, "", "MACRO"):
            symbols = [row["symbol"]]
        if not symbols:
            symbols = linker.symbols_of(entities)
        scope = row.get("scope") or linker.scope_of(entities)

        for key, value in (
            ("event_class", tags.get("event_class")),
            ("event_type", tags.get("event_type")),
            ("region", (tags.get("region") or [None])[0]),
        ):
            if value:
                tag_dist[key][value] += 1
        for ac in tags.get("asset_class") or []:
            tag_dist["asset_class"][ac] += 1
        for tp in tags.get("topics") or []:
            tag_dist["topics"][tp] += 1

        items.append(
            {
                "id": _item_id(rep["title"], row.get("timestamp")),
                "ts": row.get("timestamp"),
                "title": rep["title"][:MAX_TITLE_LEN],
                "lang": language_of(rep["title"], row.get("lang")),
                "topic": topic,
                "topics": tags.get("topics") or [topic],
                "event_type": tags.get("event_type") or etype,
                "event_class": tags.get("event_class"),
                "legacy_type": tags.get("legacy_type") or etype,
                "tags": tags,
                "symbols": symbols,
                "entities": entities,
                "scope": scope,
                "sentiment": block,
                "importance": score,
                "origin": row.get("origin"),
                "source_url": row.get("source_url"),
                "source_count": len(origins),
                "dup_count": len(members) - 1,
                "_ts": rep["ts"].timestamp(),
            }
        )

    # 3) 排序 + 截断
    items.sort(key=lambda x: (-x["importance"], -x["_ts"]))
    truncated = False
    if len(items) > MAX_ITEMS:
        items = items[:MAX_ITEMS]
        truncated = True
    for item in items:
        item.pop("_ts", None)

    total_in_window = len(entries)
    dedup_saved = total_in_window - len(groups)

    payload = {
        "schema": SCHEMA,
        "tags_version": "news_tags/v1",
        "universe_version": linker.version,
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_days": window_days,
        "max_window_days": MAX_WINDOW_DAYS,
        "model": Counter(models).most_common(1)[0][0] if models else "unavailable",
        "degraded": unscored > 0,
        "coverage": {},
        "topic_dist": dict(topic_dist.most_common()),
        "tag_dist": {k: dict(v.most_common()) for k, v in tag_dist.items()},
        "stats": {
            "total": total_in_window,
            "dedup_saved": dedup_saved,
            "high_impact": high_impact,
            "items": len(items),
            "unscored": unscored,
            "truncated": truncated,
        },
        "items": items,
    }
    payload["coverage"] = _coverage(items, now, window_days)
    payload = _enforce_size(payload)
    # 兼容旧契约：coverage/topic_dist 保持截断前全窗口去重口径，供采集体检与 L1
    # 未分类比例使用；News 展示最终高影响保留样本时读取 retained_* 字段。
    payload["tag_dist"] = _tag_dist(payload["items"])
    payload["coverage_tags"] = _coverage_tags(payload["items"])
    payload["retained_coverage"] = _coverage(payload["items"], now, window_days)
    payload["retained_topic_dist"] = _topic_dist(payload["items"])
    payload["retained_dist_basis"] = "retained_items"
    return payload


def _topic_dist(items):
    dist = Counter()
    for item in items:
        topics = item.get("topics") or ([item.get("topic")] if item.get("topic") else [])
        for topic in topics:
            if topic:
                dist[topic] += 1
    return dict(dist.most_common())


def _tag_dist(items):
    dist = {k: Counter() for k in ("event_class", "event_type", "asset_class", "topics", "region")}
    for it in items:
        tags = it.get("tags") or {}
        if tags.get("event_class"):
            dist["event_class"][tags["event_class"]] += 1
        if tags.get("event_type"):
            dist["event_type"][tags["event_type"]] += 1
        for ac in tags.get("asset_class") or []:
            dist["asset_class"][ac] += 1
        for tp in tags.get("topics") or []:
            dist["topics"][tp] += 1
        region = (tags.get("region") or [None])[0]
        if region:
            dist["region"][region] += 1
    return {k: dict(v.most_common()) for k, v in dist.items()}


def _coverage_tags(items):
    """标签质量指标（SPEC §5 验收口径）：实体覆盖 / other 占比 / 多标的率。"""
    total = len(items) or 1
    with_entities = sum(1 for it in items if it.get("symbols"))
    other = sum(1 for it in items if it.get("event_class") == "other")
    multi = sum(1 for it in items if len(it.get("symbols") or []) >= 2)
    return {
        "entities_coverage": round(with_entities / total, 4),
        "other_ratio": round(other / total, 4),
        "multi_entity_ratio": round(multi / total, 4),
    }


def _coverage(items, now, window_days):
    """窗口内逐日计数，缺失日补 0（§6.3 硬约束）。"""
    counts = Counter()
    for item in items:
        dt = _parse_ts(item.get("ts"))
        if dt is not None:
            counts[dt.strftime("%Y-%m-%d")] += 1
    days = []
    today = now.date()
    for i in range(window_days - 1, -1, -1):
        days.append((today - timedelta(days=i)).strftime("%Y-%m-%d"))
    return {d: counts.get(d, 0) for d in days}


def _enforce_size(payload):
    """文件 ≤4MB：超出按 importance 截断（已按 importance 降序，直接砍尾部）。"""
    while payload["items"]:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(raw) <= MAX_BYTES:
            return payload
        keep = max(1, int(len(payload["items"]) * 0.9))
        payload["items"] = payload["items"][:keep]
        payload["stats"]["items"] = len(payload["items"])
        payload["stats"]["truncated"] = True
    return payload


def write_news_digest(semantic_path=None, out_path=None, now=None, window_days=DEFAULT_WINDOW_DAYS):
    """读取语义事件流 → 覆盖写 news_digest.json（幂等）。"""
    semantic_path = semantic_path or SEMANTIC_PATH
    out_path = out_path or DIGEST_PATH
    payload = build_news_digest(_load_rows(semantic_path), now=now, window_days=window_days)
    _atomic_write_compact(out_path, payload)
    return payload


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--in", dest="src", default=None, help="语义事件流路径")
    parser.add_argument("--out", default=None, help="输出路径（默认 39/news_digest.json）")
    parser.add_argument(
        "--window-days", type=int, default=DEFAULT_WINDOW_DAYS, help="窗口天数（上限 30）"
    )
    args = parser.parse_args()
    payload = write_news_digest(args.src, args.out, window_days=args.window_days)
    out = args.out or DIGEST_PATH
    size = os.path.getsize(out) if os.path.isfile(out) else 0
    print(
        f"[OK] news_digest {payload['schema']} 窗口 {payload['window_days']}d "
        f"条目 {payload['stats']['items']} / 扫描 {payload['stats']['total']} "
        f"去重省 {payload['stats']['dedup_saved']} 高影响 {payload['stats']['high_impact']} "
        f"实体覆盖 {payload['coverage_tags']['entities_coverage']:.0%} "
        f"other {payload['coverage_tags']['other_ratio']:.0%} 实体 {size} B → {out}"
    )


if __name__ == "__main__":
    main()
