# -*- coding: utf-8 -*-
"""39-金融语义蒸馏系统 · P1 语义事件流生成（SPEC §7.2，零 token）

将交易日志中的术语出现记录升级为语义事件：
  语义事件 = {术语, 时间戳, 标的, 取值, 市场上下文, 后续结果}

产出: semantic_events.jsonl（持续追加流，供 P3 复杂语义衍生与 34 训练消费）

运行模式:
  --backfill  回填模式：扫描历史 trader.log，生成历史事件（一次性）
  --live      增量模式：只处理上次运行后的新增日志行（配合定时任务持续追加）

事件源模式（SPEC-EMERGENCE-FINANCIAL-ENV §3.4 / P0-A，2026-11-11）:
  --source events  读取 canonical EventRecord（18/data_center/events/events.jsonl），
                   调用 9 域 SentimentEngine 打分后追加 sentiment/event/trace_id 三个块；
                   sentiment=null 是合法状态（模型不可用），禁止填 0 冒充已打分。
                   旧行不重写，按 trace_id 幂等跳过。

用法:
  python3 gen_semantic_events.py --backfill
  python3 gen_semantic_events.py --live
  python3 gen_semantic_events.py --source events
"""

import argparse
import difflib
import importlib.util
import json
import math
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SYS_DIR = os.path.dirname(_THIS_DIR)
_REPO = os.path.dirname(_SYS_DIR)

# 同目录模块（news_taxonomy / entity_linker）在按文件路径加载时也需可导入
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from entity_linker import get_default as _get_entity_linker  # noqa: E402
from news_taxonomy import (  # noqa: E402
    TOPIC_LABELS,
    classify_event,
    regions_of,
    resolve_asset_classes,
    topic_of,
)

TRADER_LOG = "/home/luke/logs/yijing/trader.log"
OUT_PATH = os.path.join(_SYS_DIR, "semantic_events.jsonl")
# 热点新闻影响力榜产物（SPEC-20261113 §5.1）；env HOT_NEWS_PATH 可覆盖
HOT_NEWS_PATH = os.path.join(_SYS_DIR, "hot_news.json")
STATE_PATH = os.path.join(_SYS_DIR, ".semantic_events_state.json")
EVENTS_PATH = os.path.join(_REPO, "18-数据获取中心", "data_center", "events", "events.jsonl")
# emit 边打边写盘：每 N 条 flush 一次。进程被杀/超时退出时已打分行已持久化，
# 下一轮 seen 加载它们，补打量逐步收敛。修复 2026-12-06 hot_news 冻结 10.5h 事故
# （旧实现攒内存最后一次性写，跑不完→写不进→永久阻塞）。
EMIT_FLUSH_EVERY = 50
# P1-A：中文财经正文外置存储（事件 body_ref → bodies.jsonl#<id>）
BODIES_PATH = os.path.join(_REPO, "18-数据获取中心", "data_center", "events", "bodies.jsonl")
SENTIMENT_ENGINE_PATH = os.path.join(_REPO, "9-基本面分析", "engines", "sentiment_engine.py")

# 事件类型 → 半衰期（小时），与 SPEC §3.3 表格一致；未列出的走 24h
HALF_LIFE_H = {
    "earnings": 24,
    "guidance": 24,
    "fomc": 24,
    "rate_decision": 24,
    "cpi": 24,
    "nfp": 24,
    "macro_other": 24,
    "mna": 48,
    "buyback": 48,
    "dividend": 48,
    "regulatory": 48,
    "product": 48,
    "legal": 48,
}

# ─────────────────────────────────────────────────────────────────────────────
# 热点新闻影响力榜（SPEC-20261113 §3–§5）
# 权重集中定义，改权重不需要动公式；全链路零 token。
# ─────────────────────────────────────────────────────────────────────────────
TYPE_WEIGHT = {
    "rate_decision": 1.00,
    "fomc": 0.95,
    "cpi": 0.95,
    "nfp": 0.95,
    "earnings": 0.85,
    "guidance": 0.85,
    "regulatory": 0.80,
    "legal": 0.75,
    "mna": 0.75,
    "buyback": 0.60,
    "dividend": 0.60,
    "product": 0.50,
    "macro_other": 0.40,
}
SOURCE_WEIGHT = {
    "sec_edgar": 1.00,
    "fed_calendar": 1.00,
    "macro_calendar": 0.90,
    "jin10": 0.80,
    "wallstreetcn": 0.80,
    "cls": 0.75,
    "sina_finance": 0.70,
}
DEFAULT_TYPE_WEIGHT = 0.40
DEFAULT_SOURCE_WEIGHT = 0.60
SENTIMENT_THRESHOLD = 0.15
IMPORTANCE_WEIGHTS = {
    "type": 0.30,
    "sentiment": 0.25,
    "recency": 0.20,
    "source": 0.15,
    "corroboration": 0.10,
}
DEDUP_JACCARD = 0.78
DEDUP_RATIO = 0.90
# 短中文标题单字改写（正处于/正处在，13 字）4-gram Jaccard 实测≈0.43，故 ratio 门限取 0.40；
# 仍由 ratio≥0.90 + 同 type + symbols 交集双重守卫，避免跨主题误合并
DEDUP_RATIO_MIN_JACCARD = 0.40
HOT_NEWS_WINDOW_H = 24
HOT_NEWS_CLUSTER_WINDOW_H = 48
HOT_NEWS_TOP_N = 50

# ── B2/B3：crypto 识别 / 排序加成 / 跨源聚类（SPEC §10 P1 提升为本轮）──
# 顶层 crypto topic（news_taxonomy）
CRYPTO_TOPICS = {"crypto_reg"}
CRYPTO_SYMBOLS = {"BTC", "ETH", "SOL", "XRP", "ADA", "DOGE", "CRYPTO"}
# 密码学术语仅供 29 安全风险链路排序/聚类使用，新闻主题标签由 taxonomy 独立判定。
CRYPTO_STRONG_TERMS = (
    "密码学",
    "格密码",
    "后量子",
    "抗量子",
    "pqc",
    "ml-kem",
    "ml-dsa",
    "加密算法",
    "密码技术",
    "加密技术",
    "cryptographic",
    "cryptography",
    "量子密码",
)
# 泛 crypto 术语（识别 crypto 条目 / 聚类归并）
CRYPTO_GENERIC_TERMS = (
    "比特币",
    "以太坊",
    "加密货币",
    "加密资产",
    "数字资产",
    "稳定币",
    "币安",
    "coinbase",
    "交易所",
    "链上",
    "crypto",
    "bitcoin",
    "ethereum",
    "solana",
    "ripple",
    "xrp",
    "btc",
    "eth",
    "usdt",
    "usdc",
)
# 币种别名归一化（聚类时扩展，提升跨源 / 跨语言标题重叠）
_COIN_ALIASES = {
    "比特币": "btc",
    "bitcoin": "btc",
    "btc": "btc",
    "xbt": "btc",
    "以太坊": "eth",
    "ethereum": "eth",
    "eth": "eth",
    "ether": "eth",
    "solana": "sol",
    "sol": "sol",
    "ripple": "xrp",
    "xrp": "xrp",
    "cardano": "ada",
    "ada": "ada",
    "dogecoin": "doge",
    "doge": "doge",
}
# B2 加成与 B3 聚类阈值 / 保留位（env 可覆盖，便于云端回放标定）
CRYPTO_IMPORTANCE_BOOST = float(os.environ.get("EVENT_NEWS_CRYPTO_BOOST", "28"))
CRYPTOGRAPHIC_IMPORTANCE_BOOST = float(os.environ.get("EVENT_NEWS_CRYPTOGRAPHIC_BOOST", "12"))
CRYPTO_MERGE_JACCARD = float(os.environ.get("EVENT_NEWS_CRYPTO_MERGE_JACCARD", "0.15"))
CRYPTO_MERGE_TOKEN_JACCARD = float(os.environ.get("EVENT_NEWS_CRYPTO_MERGE_TOKEN_JACCARD", "0.20"))
CRYPTO_TOP_RESERVED = int(os.environ.get("EVENT_NEWS_CRYPTO_RESERVED", "5"))


def _title_hits(text, terms):
    hay = str(text or "").lower()
    return any(t.lower() in hay for t in terms)


def _is_cryptographic_title(title):
    return _title_hits(title, CRYPTO_STRONG_TERMS)


def _is_crypto_title(title):
    return _title_hits(title, CRYPTO_STRONG_TERMS + CRYPTO_GENERIC_TERMS)


def _crypto_primary(title, symbols):
    """crypto 主标的 canonical（BTC/ETH/…/CRYPTO）；非 crypto 返回 None。"""
    for s in symbols or []:
        up = str(s).strip().upper()
        if up in CRYPTO_SYMBOLS and up != "CRYPTO":
            return up
    hay = str(title or "").lower()
    for alias, canon in _COIN_ALIASES.items():
        if alias in hay:
            return canon.upper()
    return "CRYPTO" if _is_crypto_title(title) else None


def _entry_is_crypto(title, topic, symbols):
    if topic in CRYPTO_TOPICS:
        return True
    syms = {str(s).strip().upper() for s in (symbols or [])}
    if syms & CRYPTO_SYMBOLS:
        return True
    return _is_crypto_title(title)


def _expand_coin_aliases(norm_text):
    """归一化标题中的币种别名 → canonical token，提升跨源重叠。"""
    s = str(norm_text or "")
    for alias, canon in _COIN_ALIASES.items():
        s = s.replace(alias, canon)
    return s


# B3：跨概念 / 跨语言 token 归一化（英文用 token-set Jaccard，char-gram 对英文措辞不敏感）
_CRYPTO_TERM_ALIASES = {"cryptography": "crypto", "密码学": "加密", "量子": "quantum"}
_CRYPTO_STOPWORDS = {
    "the",
    "on",
    "and",
    "of",
    "in",
    "for",
    "to",
    "a",
    "is",
    "at",
    "with",
    "amid",
    "amidst",
    "by",
    "from",
    "as",
    "its",
    "it",
    "be",
    "are",
    "was",
    "were",
    "an",
    "this",
    "that",
    "will",
    "has",
    "have",
    "had",
    "not",
    "no",
    "but",
    "or",
    "after",
    "before",
    "over",
    "into",
    "than",
    "的",
    "了",
    "在",
    "与",
    "及",
    "或",
    "后",
    "前",
    "中",
    "上",
    "下",
    "为",
    "是",
    "被",
    "将",
    "已",
    "曾",
    "可",
    "能",
    "会",
    "要",
    "把",
    "对",
    "从",
    "到",
    "向",
    "按",
    "于",
    "等",
    "则",
}


def _crypto_token_set(title):
    """标题 → 去停用词 + 别名归一后的 token 集合（用于英文跨措辞同事件判重）。"""
    text = _expand_coin_aliases(str(title or "").lower())
    for k, v in _CRYPTO_TERM_ALIASES.items():
        text = text.replace(k, v)
    toks = re.split(r"[\s\W_]+", text)
    return {t for t in toks if len(t) >= 2 and t not in _CRYPTO_STOPWORDS}


# 主题簇常量与 topic_of / topics_of 已迁至 news_taxonomy（本模块 re-export 保持旧接口）


def sentiment_label(score):
    if not isinstance(score, (int, float)):
        return "未知"
    if score > SENTIMENT_THRESHOLD:
        return "利好"
    if score < -SENTIMENT_THRESHOLD:
        return "利空"
    return "中性"


def corroboration_from_source_count(n):
    """多源印证：单源 0.5 / 双源 0.815 / 三源 1.0。"""
    if n <= 1:
        return 0.5
    return round(min(1.0, 0.5 + 0.5 * math.log2(n) / math.log2(3)), 3)


def _parse_ts(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def importance_parts(
    published_at=None, etype="macro_other", sentiment=None, origin=None, source_count=1, now=None
):
    """评分分解（各 0–1）；sentiment 缺失时 S=0，但禁止用 0 冒充已打分。"""
    now = now or datetime.now(timezone.utc)
    t = TYPE_WEIGHT.get(etype, DEFAULT_TYPE_WEIGHT)
    if isinstance(sentiment, dict) and isinstance(sentiment.get("score"), (int, float)):
        score = float(sentiment["score"])
        conf = sentiment.get("confidence")
        conf = float(conf) if isinstance(conf, (int, float)) else 1.0
        s = min(1.0, abs(score) * conf)
        half_life = sentiment.get("half_life_h") or HALF_LIFE_H.get(etype, 24)
    else:
        s = 0.0
        half_life = HALF_LIFE_H.get(etype, 24)
    dt = _parse_ts(published_at)
    if dt is None:
        r = 0.0
    else:
        age_h = max(0.0, (now - dt).total_seconds() / 3600.0)
        hl = half_life if isinstance(half_life, (int, float)) and half_life > 0 else 24
        r = 0.5 ** (age_h / hl)
    return {
        "type": round(t, 3),
        "sentiment": round(s, 3),
        "recency": round(r, 3),
        "source": round(SOURCE_WEIGHT.get(str(origin or ""), DEFAULT_SOURCE_WEIGHT), 3),
        "corroboration": corroboration_from_source_count(source_count),
    }


def importance(
    published_at=None,
    etype="macro_other",
    sentiment=None,
    origin=None,
    source_count=1,
    now=None,
    topic=None,
    title=None,
):
    """importance = 100 × Σ(权重 × 分项)；密码学加成仅供 29 安全风险链路。"""
    parts = importance_parts(published_at, etype, sentiment, origin, source_count, now)
    total = sum(IMPORTANCE_WEIGHTS[k] * parts[k] for k in IMPORTANCE_WEIGHTS)
    score = 100.0 * total
    boost = 0.0
    if topic in CRYPTO_TOPICS or _is_crypto_title(title):
        boost += CRYPTO_IMPORTANCE_BOOST
    if _is_cryptographic_title(title):
        boost += CRYPTOGRAPHIC_IMPORTANCE_BOOST
    if boost:
        parts["crypto_boost"] = round(boost, 1)
        score = min(99.0, score + boost)
    return round(score, 1), parts


# ── 去重：boilerplate 归一化 + 4-gram Jaccard / difflib ratio ──
_SOURCE_PREFIX_RE = re.compile(
    r"^(财联社.{0,6}电[，、,]?|金十数据整理[：:]|市场消息[：:]|快讯[：:]|据[^，。：:]{2,14}[：:])"
)
_BRACKET_RE = re.compile(r"【[^】]*】")
_CODE_SUFFIX_RE = re.compile(r"\([A-Za-z0-9.]{2,12}\)")
_NON_WORD_RE = re.compile(r"[\W_]+", re.UNICODE)


def normalize_title(text):
    """NFKC → 去【】→ 去源前缀 → 去证券代码后缀 → 小写 → 去空白标点（保留数字）。"""
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = _BRACKET_RE.sub("", s)
    s = _SOURCE_PREFIX_RE.sub("", s.strip())
    s = _CODE_SUFFIX_RE.sub("", s)
    return _NON_WORD_RE.sub("", s.lower())


def _ngrams(s, n=4):
    if not s:
        return set()
    if len(s) <= n:
        return {s}
    return {s[i : i + n] for i in range(len(s) - n + 1)}


def _jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _similar(grams_a, text_a, grams_b, text_b):
    j = _jaccard(grams_a, grams_b)
    if j >= DEDUP_JACCARD:
        return True
    if j < DEDUP_RATIO_MIN_JACCARD:
        return False
    return difflib.SequenceMatcher(None, text_a, text_b).ratio() >= DEDUP_RATIO


_CUT_MARKS = "。，；："


def title_short(text, limit=40):
    """≤40 字；优先在句读处截断，硬截断不切数字/英文单词。"""
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    head = s[:limit]
    cut = max(head.rfind(m) for m in _CUT_MARKS)
    if cut >= 10:
        return s[:cut]
    i = limit - 1
    while (
        i > 0
        and s[i].isascii()
        and s[i].isalnum()
        and s[i - 1].isascii()
        and (s[i - 1].isalnum() or s[i - 1] in ".-")
    ):
        i -= 1
    return s[: max(i, 1)] + "…"


def _sentiment_block(sentiment):
    if not isinstance(sentiment, dict):
        return None
    score = sentiment.get("score")
    if not isinstance(score, (int, float)):
        return None
    return {
        "score": round(float(score), 4),
        "confidence": sentiment.get("confidence"),
        "label": sentiment_label(float(score)),
    }


def language_of(title, explicit=None):
    """优先使用上游语言；旧数据按标题检测，含中文即视为中文，避免英文专名误伤。"""
    normalized = str(explicit or "").strip().lower()
    if normalized in {"zh", "en"}:
        return normalized
    text = str(title or "")
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh"
    if re.search(r"[A-Za-z]", text):
        return "en"
    return "unknown"


def _row_title(row):
    return str(row.get("raw") or row.get("term") or "").strip()


def _row_event_type(row):
    return (row.get("event") or {}).get("type") or "macro_other"


def news_metadata_of(row, title):
    """旧产物重建时仅纠正已不再满足规则的 crypto 标签，其他分类保持稳定。"""
    tags = row.get("tags") if isinstance(row.get("tags"), dict) else None
    topic = row.get("topic")
    topics = row.get("topics") or (tags or {}).get("topics") or []
    event_class = row.get("event_class") or (tags or {}).get("event_class")
    if topic != "crypto_reg" and "crypto_reg" not in topics and event_class != "crypto":
        return topic or topic_of(title), tags

    fresh = classify_event(title, "", _row_event_type(row))
    if "crypto_reg" in fresh["topics"] or fresh["event_class"] == "crypto":
        return topic or fresh["topics"][0], tags
    fresh["region"] = regions_of(title)
    old_asset_classes = (tags or {}).get("asset_class")
    if old_asset_classes and "crypto" not in old_asset_classes:
        fresh["asset_class"] = old_asset_classes
    return fresh["topics"][0], fresh


def _collect_rows(rows, now, hours):
    """只取 events 源、有 event 块、且在窗口内的行（排除 trader.log 历史行）。"""
    cutoff = now - timedelta(hours=hours)
    out = []
    for row in rows:
        if row.get("source") != "events.jsonl":
            continue
        if not isinstance(row.get("event"), dict):
            continue
        dt = _parse_ts(row.get("timestamp"))
        if dt is None or dt < cutoff:
            continue
        out.append((row, dt))
    return out


def build_hot_news(
    rows,
    now=None,
    window_h=HOT_NEWS_WINDOW_H,
    cluster_window_h=HOT_NEWS_CLUSTER_WINDOW_H,
    top_n=HOT_NEWS_TOP_N,
    lang="zh",
):
    """语义事件行 → 热点新闻影响力榜产物；默认中文，原始语义行保持不删。"""
    now = now or datetime.now(timezone.utc)
    entries = []
    for row, dt in _collect_rows(rows, now, cluster_window_h):
        title = _row_title(row) or _row_event_type(row)
        item_lang = language_of(title, row.get("lang"))
        if lang != "all" and item_lang != lang:
            continue
        display_topic, display_tags = news_metadata_of(row, title)
        norm = normalize_title(title)
        entry_syms_list = [str(s) for s in (row.get("symbols") or []) if s] or [
            str(row.get("symbol") or "MACRO")
        ]
        entries.append(
            {
                "row": row,
                "ts": dt,
                "type": _row_event_type(row),
                "title": title,
                "display_topic": display_topic,
                "display_tags": display_tags,
                "norm": norm,
                "grams": _ngrams(norm),
                # B3：币种别名扩展后的 grams（跨源 / 跨语言同事件提升重叠）
                "grams_expanded": _ngrams(_expand_coin_aliases(norm)),
                "symbols": set(entry_syms_list),
                # B2/B3：crypto 识别与主标的分桶
                "is_crypto": _entry_is_crypto(title, display_topic, entry_syms_list),
                "crypto_primary": _crypto_primary(title, entry_syms_list),
                "crypto_tokens": _crypto_token_set(title),
            }
        )
    entries.sort(key=lambda e: e["ts"])

    # 贪心聚类：
    #   · 非 crypto：同 type + symbols 交集 + 文本相似（原逻辑，不变）
    #   · crypto（B3）：同主标的 + （char-gram 扩展 Jaccard ≥ 阈值 或 token-set Jaccard ≥ 阈值），
    #     放宽跨源 / 跨措辞同事件合并，使 source_count ≥ 2 → corroboration ≥ 0.815
    clusters = []
    for entry in entries:
        target = None
        for cluster in clusters:
            if entry["is_crypto"] and cluster["is_crypto"]:
                if cluster["crypto_primary"] != entry["crypto_primary"]:
                    continue
                char_ok = (
                    _jaccard(cluster["grams_expanded"], entry["grams_expanded"])
                    >= CRYPTO_MERGE_JACCARD
                )
                token_ok = (
                    _jaccard(cluster["crypto_tokens"], entry["crypto_tokens"])
                    >= CRYPTO_MERGE_TOKEN_JACCARD
                )
                if char_ok or token_ok:
                    target = cluster
                    break
            else:
                if cluster["type"] != entry["type"]:
                    continue
                if not (cluster["symbols"] & entry["symbols"]):
                    continue
                if _similar(cluster["grams"], cluster["norm"], entry["grams"], entry["norm"]):
                    target = cluster
                    break
        if target is None:
            clusters.append(
                {
                    "type": entry["type"],
                    "symbols": set(entry["symbols"]),
                    "norm": entry["norm"],
                    "grams": entry["grams"],
                    "is_crypto": entry["is_crypto"],
                    "crypto_primary": entry["crypto_primary"],
                    "grams_expanded": entry["grams_expanded"],
                    "crypto_tokens": entry["crypto_tokens"],
                    "members": [entry],
                }
            )
        else:
            target["members"].append(entry)
            target["symbols"] |= entry["symbols"]

    window_cutoff = now - timedelta(hours=window_h)
    items = []
    total = scored = unscored = cluster_24h = 0
    type_dist, topic_dist = {}, {}
    topic_scores = {}
    models = {}

    for cluster in clusters:
        origins = {str(m["row"].get("origin") or "unknown") for m in cluster["members"]}
        source_count = len(origins)
        in_window = []
        for member in cluster["members"]:
            row = member["row"]
            sentiment = _apply_sentiment_prior(
                member["title"], row.get("sentiment"), member["type"]
            )
            member["importance"], member["parts"] = importance(
                published_at=row.get("timestamp"),
                etype=member["type"],
                sentiment=sentiment,
                origin=row.get("origin"),
                source_count=source_count,
                now=now,
                topic=member["display_topic"],
                title=member["title"],
            )
            if member["ts"] >= window_cutoff:
                in_window.append(member)
                total += 1
                type_dist[member["type"]] = type_dist.get(member["type"], 0) + 1
                topic = member["display_topic"]
                topic_dist[topic] = topic_dist.get(topic, 0) + 1
                if _sentiment_block(sentiment) is not None:
                    scored += 1
                    topic_scores.setdefault(topic, []).append(member["importance"])
                    if isinstance(sentiment, dict) and sentiment.get("model"):
                        models[sentiment["model"]] = models.get(sentiment["model"], 0) + 1
                else:
                    unscored += 1
        if not in_window:
            continue
        cluster_24h += 1
        # 簇代表：24h 内已打分成员中 importance 最高者（未打分不进榜）
        ranked = [m for m in in_window if _sentiment_block(m["row"].get("sentiment")) is not None]
        if not ranked:
            continue
        rep = max(ranked, key=lambda m: (m["importance"], m["ts"].timestamp()))
        row = rep["row"]
        topic = rep["display_topic"]
        sentiment = _apply_sentiment_prior(rep["title"], row.get("sentiment"), rep["type"])

        # 旧语义行（改造前生成）没有 tags/entities：榜单侧现场补打，避免出现「榜单无标签」
        linker = _get_entity_linker()
        row_tags = rep["display_tags"]
        if not isinstance(row_tags, dict) or not row_tags.get("event_type"):
            row_tags = classify_event(rep["title"], "", rep["type"])
            row_tags["region"] = regions_of(rep["title"])
        row_entities = row.get("entities")
        if not isinstance(row_entities, list):
            row_entities = linker.link(rep["title"])
        if not row_tags.get("asset_class"):
            row_tags["asset_class"] = resolve_asset_classes(row_tags, row_entities)
        row_symbols = [str(s) for s in (row.get("symbols") or []) if s]
        if not row_symbols and row.get("symbol") not in (None, "", "MACRO"):
            row_symbols = [str(row["symbol"])]
        if not row_symbols:
            row_symbols = linker.symbols_of(row_entities)

        items.append(
            {
                "event_id": row.get("trace_id"),
                "title": rep["title"],
                "title_short": title_short(rep["title"]),
                "lang": language_of(rep["title"], row.get("lang")),
                "topic": topic,
                "topics": row_tags.get("topics") or row.get("topics") or [topic],
                "event_type": row_tags.get("event_type") or rep["type"],
                "event_class": row_tags.get("event_class") or "",
                "tags": row_tags,
                "entities": row_entities,
                "symbols": sorted(row_symbols),
                "scope": row.get("scope") or linker.scope_of(row_entities),
                "sentiment": _sentiment_block(sentiment),
                "importance": rep["importance"],
                "parts": rep["parts"],
                "published_at": row.get("timestamp"),
                "origin": row.get("origin"),
                "source_url": row.get("source_url"),
                "body_ref": row.get("body_ref"),
                "source_count": source_count,
                "dup_count": len(cluster["members"]) - 1,
                "recomputed": not all(
                    row.get(key) is not None for key in ("topic", "importance", "origin")
                ),
                "_ts": rep["ts"].timestamp(),
            }
        )

    # B2：标记 crypto 条目并应用 top 保留位，避免高分宏观把 crypto 事件挤出热榜
    for idx, it in enumerate(items):
        it["_idx"] = idx
        it["_is_crypto"] = _entry_is_crypto(it["title"], it.get("topic"), it.get("symbols"))
    items.sort(key=lambda x: (-x["importance"], -x["_ts"]))
    crypto_items = [it for it in items if it["_is_crypto"]]
    want_reserved = min(CRYPTO_TOP_RESERVED, len(crypto_items))
    top = list(items[:top_n])
    if want_reserved:
        in_top_count = sum(1 for it in top if it["_is_crypto"])
        need = want_reserved - in_top_count
        if need > 0:
            in_top_idx = {it["_idx"] for it in top}
            candidates = [it for it in crypto_items if it["_idx"] not in in_top_idx][:need]
            non_crypto = sorted(
                [it for it in top if not it["_is_crypto"]], key=lambda x: x["importance"]
            )
            for c in candidates:
                if non_crypto:
                    top.remove(non_crypto.pop(0))
                    top.append(c)
            top.sort(key=lambda x: (-x["importance"], -x["_ts"]))
    for rank, item in enumerate(top, start=1):
        item.pop("_ts", None)
        item.pop("_idx", None)
        item.pop("_is_crypto", None)
        item["rank"] = rank

    clusters_out = [
        {
            "topic": topic,
            "label": TOPIC_LABELS.get(topic, topic),
            "count": count,
            "avg_importance": (
                round(sum(topic_scores[topic]) / len(topic_scores[topic]), 1)
                if topic_scores.get(topic)
                else 0.0
            ),
        }
        for topic, count in sorted(topic_dist.items(), key=lambda kv: -kv[1])
    ]
    avg_importance = round(sum(i["importance"] for i in items) / len(items), 1) if items else 0.0
    model_name = max(models, key=models.get) if models else "unavailable"

    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_h": window_h,
        "lang": lang,
        "model": {"name": model_name, "normalized": True},
        "stats": {
            "total": total,
            "scored": scored,
            "unscored": unscored,
            "clusters": cluster_24h,
            "dedup_saved": total - cluster_24h,
            "high_impact": sum(1 for i in items if i["importance"] >= 70),
            "avg_importance": avg_importance,
            "type_dist": dict(sorted(type_dist.items(), key=lambda kv: -kv[1])),
            "topic_dist": dict(sorted(topic_dist.items(), key=lambda kv: -kv[1])),
        },
        "top": top,
        "clusters": clusters_out,
        "degraded": unscored > 0,
    }


def _atomic_write_json(path, payload):
    tmp = f"{path}.tmp"
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _load_event_body_refs(path=None):
    """事件 id → body_ref 映射；用于回填历史语义行（缺失返回空 dict，FAIL-OPEN）。"""
    path = path or os.environ.get("EMERGENCE_EVENTS_PATH") or EVENTS_PATH
    out = {}
    if not os.path.isfile(path):
        return out
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                eid = ev.get("event_id")
                ref = ev.get("body_ref")
                if eid and ref:
                    out[str(eid)] = str(ref)
    except OSError:
        return {}
    return out


def write_hot_news(semantic_path=None, out_path=None, now=None):
    """每轮无条件重写 hot_news.json（recency 才会衰减、generated_at 才会滚动）。"""
    semantic_path = semantic_path or OUT_PATH
    out_path = out_path or os.environ.get("HOT_NEWS_PATH") or HOT_NEWS_PATH
    rows = []
    if os.path.isfile(semantic_path):
        with open(semantic_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    # 幂等回填：历史语义行没有 body_ref，从 events.jsonl 关联补上
    refs = _load_event_body_refs()
    if refs:
        for row in rows:
            if not row.get("body_ref"):
                ref = refs.get(str(row.get("trace_id") or ""))
                if ref:
                    row["body_ref"] = ref
    payload = build_hot_news(rows, now=now)
    _atomic_write_json(out_path, payload)
    return payload


_sentiment_engine = None

# 术语事件模式（术语 → 正则，含分组提取取值）
# 结构约定: 时间戳后固定 [INFO]，再取 [标的]，避免非贪婪误匹配 [INFO]
EVENT_PATTERNS = {
    "BCRM连续性": re.compile(r"\[([\d:\- ]+)\] \[INFO\] \[(\w+)\].*?BCRM连续=(\w+)\(([\d.]+)\)"),
    "三层弹性放行": re.compile(
        r"\[([\d:\- ]+)\] \[INFO\] \[(\w+)\].*?方案C 三层弹性放行 \| P1=(\w+) Elder=(\w+) BCRM连续=(\w+) Score_B=([\d.]+)"
    ),
    "弹性门控试错仓": re.compile(
        r"\[([\d:\- ]+)\] \[INFO\] \[(\w+)\].*?ElasticGate3L 将给 ?([\d.]+) ?试错仓"
    ),
    "BDSM仓位兜底": re.compile(
        r"\[([\d:\- ]+)\] \[INFO\] \[(\w+)\].*?BDSM 最低仓位兜底 \| ([\d.]+)U→([\d.]+)U"
    ),
    "P1趋势过滤": re.compile(
        r"\[([\d:\- ]+)\] \[INFO\] \[(\w+)\].*?P1长多趋势过滤 \| 共振(成功|失败)"
    ),
    "反向信号软权重": re.compile(
        r"\[([\d:\- ]+)\] \[INFO\] \[[\w\-]+\] (\w+).*?反向信号软权重.*?仓位 ×([\d.]+)"
    ),
    "开仓事件": re.compile(
        r"\[([\d:\- ]+)\] \[INFO\] \[(\w+)\] 开仓成功 \| ordId=([\w]+) \| 入场价≈([\d.]+)"
    ),
    "置信度信号": re.compile(r"\[([\d:\- ]+)\] \[INFO\] \[(\w+)\].*?置信度=([\d.]+) 方向=(\w+)"),
}


def _load_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"processed_lines": 0}


def _save_state(state):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f)


def _emit(events, term, ts, symbol, values, raw):
    events.append(
        {
            "term": term,
            "timestamp": ts.strip(),
            "symbol": symbol,
            "values": values,
            "raw": raw[:200],
            "source": "trader.log",
        }
    )


def scan(start_line=0, max_lines=500000):
    """从指定行号扫描日志，生成语义事件列表。"""
    events = []
    processed = 0
    try:
        with open(TRADER_LOG, "r", encoding="utf-8", errors="ignore") as f:
            for i, line in enumerate(f):
                if i < start_line:
                    continue
                if i - start_line >= max_lines:
                    break
                processed += 1
                for term, pat in EVENT_PATTERNS.items():
                    m = pat.search(line)
                    if m:
                        g = m.groups()
                        # 通用结构: (时间, 标的, *取值)
                        ts, symbol = g[0], g[1]
                        values = list(g[2:])
                        _emit(events, term, ts, symbol, values, line.strip())
                        # 同一行可含多个术语事件（如 P1过滤+弹性门控），各自独立记录
    except FileNotFoundError:
        pass
    return events, processed


def _load_scorer():
    """懒加载 9 域情绪引擎（模型生命周期留在 9，39 只调用稳定函数，不 import torch）。"""
    global _sentiment_engine
    if _sentiment_engine is None:
        spec = importlib.util.spec_from_file_location(
            "dreambuddy_sentiment_engine", SENTIMENT_ENGINE_PATH
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _sentiment_engine = module.SentimentEngine()
    return _sentiment_engine


# 中文模型标记：必须整词/带分隔符匹配，不能用裸 "zh" 子串
# （否则本地路径 /Users/zhangjiangtao/... 会把英文模型误判成中文模型）
_ZH_MODEL_RE = re.compile(r"(chinese|finbert[-_]?zh|(^|[/_\-])zh($|[/_\-]))")


def _normalize_model(raw):
    """§7.7：落库 model 归一化为四值，避免同一模型多种写法。"""
    if not raw:
        return "unavailable"
    low = str(raw).lower()
    if "cryptograph" in low:
        return "cryptography_rule"
    if "rule" in low:
        return "rule_fallback"
    if _ZH_MODEL_RE.search(low):
        return "finbert-tone-chinese"
    if "finbert" in low:
        return "ProsusAI/finbert"
    return "unavailable"


def _score_text(text, half_life_h=24):
    """调用 9 域 FinBERT 打分服务；异常 → None（sentiment=null 合法，禁止填 0 冒充）。"""
    try:
        res = _load_scorer().analyze_text(text, with_meta=True)
    except Exception:
        return None
    if not isinstance(res, dict):
        return None
    return {
        "score": round(float(res.get("score", 0.0)), 4),
        "confidence": res.get("confidence"),
        "model": _normalize_model(res.get("model")),
        "half_life_h": half_life_h,
    }


CRYPTO_RULE_CONFIDENCE = 0.80


def _apply_sentiment_prior(title, sentiment, etype=None):
    """读取期方向修正：密码学/量子安全事件按标题先验覆盖旧行模型打分。

    修复 2026-12-20 以太坊后量子升级被旧 FinBERT 判成 -0.98 利空的问题：
    存量 semantic_events 行不重写（保留模型原始输出审计），榜单/摘要读取时
    用同一确定性先验得到当前口径；新行在打分阶段已应用同一先验，故幂等。
    """
    if not isinstance(sentiment, dict):
        return sentiment
    try:
        prior = _load_scorer().cryptography_event_polarity(str(title or ""))
    except Exception:
        return sentiment
    if prior is None:
        return sentiment
    return {
        "score": round(float(prior), 4),
        "confidence": CRYPTO_RULE_CONFIDENCE,
        "model": "cryptography_rule",
        "half_life_h": sentiment.get("half_life_h") or HALF_LIFE_H.get(etype or "", 24),
    }


def _load_bodies(path=None):
    """读取正文快照（body_id → content_text）；缺失返回空 dict（FAIL-OPEN）。"""
    path = path or os.environ.get("EMERGENCE_BODIES_PATH") or BODIES_PATH
    out = {}
    if not os.path.isfile(path):
        return out
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get("id"):
                    out[str(row["id"])] = str(row.get("content_text") or "")
    except OSError:
        return {}
    return out


def _resolve_body(ev, bodies):
    """事件正文：兼容内联 body（旧行）与 body_ref（P1-A 正文外置）。"""
    inline = str(ev.get("body") or "").strip()
    if inline:
        return inline
    ref = ev.get("body_ref")
    if not ref or not bodies:
        return ""
    return str(bodies.get(str(ref).split("#")[-1].strip()) or "").strip()


def _event_to_line(ev, scorer=_score_text, bodies=None):
    """canonical EventRecord → 39 语义事件行（新增 sentiment/event/trace_id + 多维标签/实体）。"""
    etype = ev.get("type") or "macro_other"
    title = str(ev.get("title") or "").strip()
    body = _resolve_body(ev, bodies or {})
    text = f"{title}。{body}".strip("。 ") if title else ""
    sentiment = scorer(text, HALF_LIFE_H.get(etype, 24)) if text else None

    # 实体链接：先做文本标注，再用上游 symbols 兜底（MACRO 不是标的，禁止写入）
    linker = _get_entity_linker()
    entities = linker.link(title, body)
    seen = {e["symbol"] for e in entities}
    for raw in ev.get("symbols") or []:
        sym = str(raw or "").strip()
        if not sym or sym.upper() == "MACRO" or sym in seen:
            continue
        entities.append(linker.entity_of(sym))
        seen.add(sym)
    symbols = linker.symbols_of(entities)

    tags = classify_event(title, body, etype)
    tags["region"] = regions_of(f"{title}。{body}")
    tags["asset_class"] = resolve_asset_classes(tags, entities)

    ts = ev.get("available_at") or ev.get("event_time") or ""
    origin = ev.get("source")
    imp, parts = importance(
        published_at=ts,
        etype=etype,
        sentiment=sentiment,
        origin=origin,
        source_count=1,
        topic=(tags.get("topics") or [None])[0],
        title=title,
    )
    return {
        "term": title[:80] or etype,
        "timestamp": ts,
        "symbol": symbols[0] if symbols else "MACRO",
        "symbols": symbols,
        "entities": entities,
        "scope": linker.scope_of(entities),
        "values": [f"{sentiment['score']:.4f}"] if sentiment else [],
        "raw": title[:200],
        "source": "events.jsonl",
        "lang": language_of(title, ev.get("lang")),
        "sentiment": sentiment,
        "event": {
            "type": etype,
            "surprise": ev.get("surprise"),
            "surprise_unit": ev.get("surprise_unit"),
        },
        "trace_id": ev.get("event_id"),
        # 榜单字段（SPEC §4.4）：origin 修复 P-H5 来源丢失；sentiment_missing 禁止 0 冒充
        "origin": origin,
        "source_url": ev.get("source_url"),
        "body_ref": ev.get("body_ref"),
        "topic": tags["topics"][0],
        "topics": tags["topics"],
        "tags": tags,
        "importance": imp,
        "importance_parts": parts,
        "cluster_id": ev.get("event_id"),
        "sentiment_missing": sentiment is None,
    }


def emit_from_events(events_path=None, out_path=None, scorer=None, bodies_path=None):
    """把 canonical EventRecord 转成 39 语义事件行；按 trace_id 幂等，旧行不重写。"""
    events_path = events_path or os.environ.get("EMERGENCE_EVENTS_PATH") or EVENTS_PATH
    out_path = out_path or OUT_PATH
    scorer = scorer or _score_text
    bodies = _load_bodies(bodies_path)
    if not os.path.isfile(events_path):
        print(f"[WARN] 事件文件不存在，跳过：{events_path}")
        return [], 0

    seen = set()
    if os.path.isfile(out_path):
        with open(out_path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get("source") == "events.jsonl" and row.get("trace_id"):
                    seen.add(row["trace_id"])

    emitted, skipped = [], 0
    # 边打边写盘（append）：每 EMIT_FLUSH_EVERY 条 flush，进程被杀/超时时已打分行
    # 已持久化，下一轮 seen 会加载它们，补打量逐步收敛（不再攒内存最后一次性写）。
    out_f = open(out_path, "a", encoding="utf-8")
    pending = 0
    try:
        with open(events_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if ev.get("event_id") in seen:
                    skipped += 1
                    continue
                # 单条异常隔离：一条事件打分/构造失败只跳过该条，不阻塞整轮补打
                try:
                    e = _event_to_line(ev, scorer, bodies)
                except Exception as exc:  # noqa: BLE001
                    skipped += 1
                    print(
                        f"[WARN] emit 跳过 event_id={ev.get('event_id')}: "
                        f"{type(exc).__name__}: {exc}"
                    )
                    continue
                emitted.append(e)
                seen.add(ev.get("event_id"))
                out_f.write(json.dumps(e, ensure_ascii=False) + "\n")
                pending += 1
                if pending >= EMIT_FLUSH_EVERY:
                    out_f.flush()
                    pending = 0
        out_f.flush()
    finally:
        out_f.close()
    return emitted, skipped


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill", action="store_true", help="回填模式：全量扫描历史日志")
    parser.add_argument("--live", action="store_true", help="增量模式：只处理新增行")
    parser.add_argument(
        "--source", choices=["trader", "events"], default="trader", help="事件源（P0-A）"
    )
    parser.add_argument("--events-path", default=None, help="canonical events.jsonl 路径")
    args = parser.parse_args()

    if args.source == "events":
        emitted, skipped = emit_from_events(args.events_path)
        print(f"[OK] 事件源：新增 {len(emitted)} 条，跳过已处理 {skipped} 条 → {OUT_PATH}")
        # 每轮无条件重写榜单（SPEC §7 第 8 项）：recency 衰减 / generated_at 滚动
        payload = write_hot_news()
        stats = payload["stats"]
        print(
            f"[OK] 热点榜：Top {len(payload['top'])} 条 / {stats['total']} 事件 / "
            f"去重节省 {stats['dedup_saved']} / 高影响 {stats['high_impact']} → {HOT_NEWS_PATH}"
        )
        # 新闻检索库（SPEC-41-L1-新闻意图检索 §6.2）：按日更链路在榜单之后追加一次。
        # FAIL-OPEN：摘要库失败不得阻断事件产出与榜单。
        try:
            from gen_news_digest import write_news_digest

            digest = write_news_digest()
            print(
                f"[OK] 新闻摘要库：{digest['stats']['items']} 条 / "
                f"{digest['window_days']} 天 / 高影响 {digest['stats']['high_impact']}"
            )
        except Exception as e:  # noqa: BLE001
            print(f"[WARN] 新闻摘要库生成失败（不阻断主链路）：{e}")
        return

    if args.backfill:
        start = 0
    elif args.live:
        start = _load_state().get("processed_lines", 0)
        # ── 轮转检测（2026-10-29）：日志轮转后行数小于已处理行数 → 自动重置从头扫描 ──
        # 防止轮转导致状态错位、增量模式静默停更（10-25 轮转事故复盘）
        try:
            with open(TRADER_LOG, "r", encoding="utf-8", errors="ignore") as f:
                total_lines = sum(1 for _ in f)
            if start > total_lines:
                print(
                    f"[WARN] 检测到日志轮转：已处理 {start} 行 > 当前 {total_lines} 行，重置状态从头扫描"
                )
                start = 0
        except FileNotFoundError:
            pass
    else:
        parser.error("需指定 --backfill 或 --live")

    events, processed = scan(start)
    if events:
        with open(OUT_PATH, "a", encoding="utf-8") as f:
            for e in events:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
    _save_state({"processed_lines": start + processed})

    print(
        f"[OK] 模式={'backfill' if args.backfill else 'live'} "
        f"扫描 {processed} 行, 产出 {len(events)} 条语义事件 → {OUT_PATH}"
    )
    if events:
        by_term = {}
        for e in events:
            by_term[e["term"]] = by_term.get(e["term"], 0) + 1
        for t, n in sorted(by_term.items(), key=lambda kv: -kv[1]):
            print(f"     {t}: {n} 条")


if __name__ == "__main__":
    main()
