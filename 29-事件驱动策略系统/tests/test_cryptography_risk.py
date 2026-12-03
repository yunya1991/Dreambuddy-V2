"""test_cryptography_risk.py — 29 密码学安全事件分类与摄取健康（v0.1）。

SPEC: docs/SPEC-29密码学安全事件与摄取健康-v0.1.md
覆盖：分类识别、升级规则、矩阵方向、crypto 热力、摄取降级、健康指标。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

NOW = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)


def _matrix():
    import event_driven.event_asset_matrix as m

    return m


def _news():
    import event_driven.news_event_source as m

    return m


def _item(
    *,
    event_id: str = "EV-CRYPTO-1",
    title: str = "Anthropic：今天发布一组关于格密码学的理论论文",
    event_type: str = "corporate.operations.product",
    topic: str = "tech_ai",
    importance: float = 88.0,
    corroboration: float = 1.0,
    scope: str = "macro",
    symbols: list[str] | None = None,
    actor: str | None = None,
    dup_count: int = 0,
) -> dict:
    return {
        "event_id": event_id,
        "title": title,
        "event_type": event_type,
        "topic": topic,
        "scope": scope,
        "symbols": symbols if symbols is not None else [],
        "importance": importance,
        "parts": {"source": 0.8, "corroboration": corroboration},
        "dup_count": dup_count,
        "published_at": "2026-12-03T04:00:00Z",
        "sentiment": {"score": -0.9, "label": "利空"},
        "tags": {"actor": actor} if actor else {},
    }


# ================================================================
# A. 分类识别
# ================================================================


def test_canonical_override_for_cryptography_headline():
    m = _matrix()
    title = "德国联邦信息安全局（BSI）：无法可靠排除现有密码技术面临风险的可能性"
    assert m.canonical_event_type("other.other", topic="other", title=title) == "crypto_specific"


def test_quantum_concept_stock_not_misclassified():
    """「量子计算概念股大涨」没有密码/加密/安全语境，不得归 crypto_specific。"""
    m = _matrix()
    title = "美股量子计算概念股盘前大涨，IonQ涨超9%"
    assert (
        m.canonical_event_type("market.movers.stock", topic="tech_ai", title=title)
        != "crypto_specific"
    )


def test_infer_sub_type_narrative_vs_systemic():
    m = _matrix()
    assert (
        m.infer_sub_type("crypto_specific", "Anthropic 发布一组关于格密码学的理论论文")
        == "cryptographic_risk"
    )
    assert (
        m.infer_sub_type(
            "crypto_specific",
            "八家科技巨头联合美国政府发布紧急声明，警惕密码学安全风险",
        )
        == "cryptographic_risk_systemic"
    )


def test_cryptography_matrix_directions():
    m = _matrix()
    assert m.sign("crypto_specific", "cryptographic_risk", "crypto_l1l2") == -1
    assert m.sign("crypto_specific", "cryptographic_risk", "crypto_l3l4") == -2
    assert m.sign("crypto_specific", "cryptographic_risk_systemic", "crypto_l1l2") == -2
    assert m.sign("crypto_specific", "cryptographic_risk_systemic", "crypto_l3l4") == -2
    assert m.sign("crypto_specific", "cryptographic_risk_systemic", "precious_metal") == 1
    assert m.is_tighten_only("crypto_specific", "cryptographic_risk") is False
    assert m.is_tighten_only("crypto_specific", "cryptographic_risk_systemic") is False


# ================================================================
# B. 升级规则（单源只收紧，官方+多源才产方向）
# ================================================================


def test_single_paper_is_tighten_only():
    src = _news().NewsEventSource()
    track = src.aggregate([_item(importance=90.0, corroboration=1.0)], now=NOW)
    assert "EV-CRYPTO-1" in track.tighten_event_ids
    assert "crypto_l1l2" not in track.targets


def test_official_joint_statement_produces_crypto_short():
    src = _news().NewsEventSource()
    item = _item(
        title="八家科技巨头联合美国政府发布紧急声明，警惕密码学安全风险",
        event_type="other.other",
        topic="other",
        importance=90.0,
        corroboration=0.5,
    )
    track = src.aggregate([item], now=NOW)
    assert track.targets["crypto_l1l2"].direction == "short"
    assert track.targets["crypto_l3l4"].direction == "short"


def test_official_actor_escalates_with_multi_source():
    src = _news().NewsEventSource()
    item = _item(
        title="某机构就密码学安全发布技术说明",
        event_type="other.other",
        topic="other",
        importance=70.0,
        corroboration=0.815,
        actor="BSI",
    )
    track = src.aggregate([item], now=NOW)
    assert track.targets["crypto_l1l2"].direction == "short"


# ================================================================
# C. crypto 热力标定
# ================================================================


def test_single_systemic_event_reaches_block_tier_but_not_close_tier():
    src = _news().NewsEventSource()
    item = _item(
        title="八家科技巨头联合美国政府发布紧急声明，警惕密码学安全风险",
        importance=95.0,
        corroboration=1.0,
    )
    track = src.aggregate([item], now=NOW)
    strength = track.targets["crypto_l1l2"].strength
    assert 0.75 <= strength < 0.85, f"期望进入拦截档但不到平仓档，实际 {strength}"


# ================================================================
# D. 摄取降级与健康
# ================================================================


def test_all_filtered_marks_degraded():
    src = _news().NewsEventSource()
    track = src.aggregate(
        [_item(title="普通行业新闻", event_type="other.other", topic="other", corroboration=0.5)],
        now=NOW,
    )
    assert track.degraded is True
    assert track.degraded_reason.startswith("news_all_filtered")


def test_empty_items_still_not_degraded():
    src = _news().NewsEventSource()
    track = src.aggregate([], now=NOW)
    assert track.degraded is False
    assert track.targets == {}


def test_min_corroboration_env_override(monkeypatch):
    monkeypatch.setenv("EVENT_NEWS_MIN_CORROBORATION", "0.5")
    src = _news().NewsEventSource()
    assert src.min_corroboration == 0.5


def test_news_ingest_health_metrics():
    payload = {
        "generated_at": "2026-12-03T10:28:34Z",
        "top": [
            _item(
                title="普通利率新闻",
                event_type="macro.monetary.rate_decision",
                topic="rates_policy",
            ),
            _item(
                event_id="EV-2",
                title="比特币跌至两年低点",
                event_type="market.movers.stock",
                topic="crypto_reg",
            ),
        ],
    }
    health = _news().news_ingest_health(payload, now=NOW)
    assert health["top_n"] == 2
    assert health["crypto_top_n"] == 1
    assert 0.0 <= health["crypto_top_ratio"] <= 1.0
    assert set(health) >= {
        "top_n",
        "importance_mean",
        "corroboration_mean",
        "filtered_ratio",
        "crypto_top_n",
        "crypto_top_ratio",
    }
