"""B2/B3：crypto 事件排序加成 + 跨源聚类放宽（SPEC §10 P1 提升为本轮）。

B2：importance() 对 crypto topic / 强术语加 boost，并在 top50 设 crypto 保留位，
    解决 macro_other 低档 + 中性情绪把密码学事件压出热榜的问题。
B3：聚类对 crypto 条目放宽为「同主标的 + 归一化标题（含币种别名）Jaccard 达标」，
    让跨源同事件合并 → source_count≥2 → corroboration≥0.815。
"""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "gen_semantic_events.py"
NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)


def load_module():
    spec = importlib.util.spec_from_file_location("gse_crypto_ranking_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def row(
    trace_id,
    title,
    minutes_ago=60,
    etype="macro_other",
    score=0.6,
    origin="jin10",
    symbol=None,
    symbols=None,
    topic=None,
):
    ts = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sentiment = (
        None
        if score is None
        else {"score": score, "confidence": 0.9, "model": "finbert", "half_life_h": 24}
    )
    syms = symbols if symbols is not None else ([symbol] if symbol else [])
    out = {
        "term": title[:80],
        "timestamp": ts,
        "symbol": symbol or "MACRO",
        "symbols": syms,
        "values": [],
        "raw": title,
        "source": "events.jsonl",
        "origin": origin,
        "sentiment": sentiment,
        "event": {"type": etype, "surprise": None, "surprise_unit": None},
        "trace_id": trace_id,
        "topic": topic,
    }
    return out


# ────────────────────────────── B2：importance boost


def test_importance_crypto_boost_applied():
    mod = load_module()
    base, parts_base = mod.importance(
        published_at="2026-12-03T11:00:00Z",
        etype="macro_other",
        sentiment={"score": 0.0, "confidence": 0.9, "half_life_h": 24},
        origin="coindesk",
        now=NOW,
    )
    boosted, parts = mod.importance(
        published_at="2026-12-03T11:00:00Z",
        etype="macro_other",
        sentiment={"score": 0.0, "confidence": 0.9, "half_life_h": 24},
        origin="coindesk",
        now=NOW,
        topic="crypto_reg",
        title="比特币大跌 加密市场恐慌",
    )
    assert boosted > base
    assert parts.get("crypto_boost", 0) > 0
    assert parts_base.get("crypto_boost", 0) == 0


def test_importance_cryptographic_security_boost_preserved():
    mod = load_module()
    crypto_only, _ = mod.importance(
        published_at="2026-12-03T11:00:00Z",
        etype="macro_other",
        sentiment={"score": 0.0, "confidence": 0.9, "half_life_h": 24},
        now=NOW,
        title="比特币常规波动",
    )
    crypto_graphic, parts = mod.importance(
        published_at="2026-12-03T11:00:00Z",
        etype="macro_other",
        sentiment={"score": 0.0, "confidence": 0.9, "half_life_h": 24},
        now=NOW,
        title="八家科技巨头联合声明：加速抗量子密码学迁移",
    )
    assert crypto_graphic > crypto_only
    assert parts["crypto_boost"] > 20


def test_importance_non_crypto_no_boost():
    mod = load_module()
    _, parts = mod.importance(
        published_at="2026-12-03T11:00:00Z",
        etype="macro_other",
        sentiment={"score": 0.3, "confidence": 0.9, "half_life_h": 24},
        now=NOW,
        title="美联储戴利：AI 将带来价格压力",
    )
    assert parts.get("crypto_boost", 0) == 0


def test_crypto_reserved_slot_puts_crypto_into_top():
    mod = load_module()
    rows = []
    # 55 条高分宏观事件：distinct symbol → 互不合并；新鲜 + 强情绪 → importance 高，占满 top50
    for i in range(55):
        rows.append(
            row(
                f"m{i}",
                f"美联储官员{i}号讲话释放政策信号",
                minutes_ago=30,
                etype="rate_decision",
                score=0.9,
                origin="jin10",
                symbol=f"M{i}",
            )
        )
    # 3 条 crypto 事件：不同主标的互不合并；macro_other + 中性 + 偏旧 → 原始分低，靠保留位进榜
    for tid, ttl, syms in [
        ("c0", "比特币现货ETF正式获批上市", ["BTC"]),
        ("c1", "以太坊主网完成升级 Gas费下降", ["ETH"]),
        ("c2", "狗狗币单日大涨 交易量激增", ["DOGE"]),
    ]:
        rows.append(
            row(
                tid,
                ttl,
                minutes_ago=1400,
                etype="macro_other",
                score=0.0,
                origin="coindesk",
                symbols=syms,
                topic="crypto_reg",
            )
        )
    payload = mod.build_hot_news(rows, now=NOW, top_n=50)
    top_topics = [it.get("topic") for it in payload["top"]]
    assert top_topics.count("crypto_reg") == 3


# ────────────────────────────── B3：crypto 跨源聚类


def test_crypto_cross_source_merges_relaxed():
    mod = load_module()
    rows = [
        row(
            "a",
            "Bitcoin drops on post-quantum cryptography fears",
            minutes_ago=120,
            origin="coindesk",
            symbols=["BTC"],
            topic="crypto_reg",
        ),
        row(
            "b",
            "BTC plunges amid quantum crypto panic selloff",
            minutes_ago=60,
            origin="decrypt",
            symbols=["BTC"],
            topic="crypto_reg",
        ),
    ]
    payload = mod.build_hot_news(rows, now=NOW, lang="all")
    assert payload["stats"]["clusters"] == 1
    assert payload["top"][0]["source_count"] == 2


def test_crypto_distinct_events_not_merged():
    mod = load_module()
    rows = [
        row(
            "a",
            "比特币现货ETF获批上市",
            minutes_ago=120,
            origin="coindesk",
            symbols=["BTC"],
            topic="crypto_reg",
        ),
        row(
            "b",
            "比特币暴跌爆仓17亿美元",
            minutes_ago=60,
            origin="decrypt",
            symbols=["BTC"],
            topic="crypto_reg",
        ),
    ]
    payload = mod.build_hot_news(rows, now=NOW)
    assert payload["stats"]["clusters"] == 2
    assert all(it["source_count"] == 1 for it in payload["top"])


def test_crypto_merge_corroboration_above_threshold():
    mod = load_module()
    rows = [
        row(
            "a",
            "Bitcoin drops on post-quantum cryptography fears",
            minutes_ago=120,
            origin="coindesk",
            symbols=["BTC"],
            topic="crypto_reg",
        ),
        row(
            "b",
            "BTC plunges amid quantum crypto panic selloff",
            minutes_ago=60,
            origin="decrypt",
            symbols=["BTC"],
            topic="crypto_reg",
        ),
    ]
    payload = mod.build_hot_news(rows, now=NOW, lang="all")
    item = payload["top"][0]
    corr = mod.corroboration_from_source_count(item["source_count"])
    assert corr >= 0.815
