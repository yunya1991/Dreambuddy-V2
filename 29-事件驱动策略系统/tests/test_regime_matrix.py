"""regime_matrix 单元测试（SPEC-29 P1-8：矩阵加 regime 维度）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.0 / §9 P1-8

契约:
    REGIME_STATES = ("risk_on", "neutral", "risk_off", "crisis")
    policy_axis(sub_type) -> "easing" | "tightening" | None
    regime_class_directions(event_type, sub_type, regime_context=None) -> dict[bucket, int]
    regime_sign(event_type, sub_type, bucket, regime_context=None) -> int
    regime_resolution(event_type, sub_type, regime_context=None) -> {
        "available": bool, "label": str | None,
        "overrides": list[str], "matrix": dict[bucket, int],
    }

口径:
    * 同一事件在不同 regime 下方向可相反（如降息在 risk_off 下权益转跌）；
    * regime 缺失 / available=False / degraded=True / label 未知 → 完全回退静态矩阵；
    * 覆盖为「整桶替换 sign」，多规则按定义顺序后写覆盖先写。

本文件为 RED 阶段：模块不存在时全部测试应失败。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.regime_matrix as m

    return m


def _static():
    import event_driven.event_asset_matrix as m

    return m


def _ctx(label: str, *, available: bool = True, degraded: bool = False) -> dict:
    return {"available": available, "degraded": degraded, "label": label}


# ================================================================
# A. 常量与政策轴
# ================================================================


def test_regime_states_complete():
    m = _mod()
    assert tuple(m.REGIME_STATES) == ("risk_on", "neutral", "risk_off", "crisis")


def test_policy_axis_mapping():
    m = _mod()
    assert m.policy_axis("easing") == "easing"
    assert m.policy_axis("tightening") == "tightening"
    assert m.policy_axis("hike_growth") == "tightening"
    assert m.policy_axis("escalation") is None
    assert m.policy_axis(None) is None


# ================================================================
# B. 同一事件跨 regime 方向相反
# ================================================================


def test_easing_flips_equity_under_risk_off():
    m = _mod()
    neutral = m.regime_class_directions("monetary_policy", "easing", _ctx("neutral"))
    risk_off = m.regime_class_directions("monetary_policy", "easing", _ctx("risk_off"))

    # 静态：降息利好权益；risk_off：衰退式降息反成利空
    assert neutral["us_index"] == 2
    assert neutral["us_stock"] == 2
    assert neutral["us_etf"] == 2
    assert risk_off["us_index"] == -1
    assert risk_off["us_stock"] == -1
    assert risk_off["us_etf"] == -1
    # 衰退式降息：贵金属/利率债维持避险方向
    assert risk_off["precious_metal"] == 2
    assert risk_off["rates_credit"] == 2


def test_crisis_flips_gold_but_not_energy():
    m = _mod()
    neutral = m.regime_class_directions("geopolitical_conflict", "escalation", _ctx("neutral"))
    crisis = m.regime_class_directions("geopolitical_conflict", "escalation", _ctx("crisis"))

    assert neutral["precious_metal"] == 2
    assert crisis["precious_metal"] == -1  # 流动性危机中连黄金也被抛售
    assert neutral["energy"] == 2
    assert crisis["energy"] == 2


def test_risk_on_keeps_static_directions():
    m = _mod()
    static = _static().class_directions("monetary_policy", "easing")
    risk_on = m.regime_class_directions("monetary_policy", "easing", _ctx("risk_on"))
    assert risk_on == static


# ================================================================
# C. 缺失 / 降级 → 回退静态矩阵
# ================================================================


def test_missing_context_falls_back_to_static():
    m = _mod()
    static = _static().class_directions("monetary_policy", "easing")
    for context in (
        None,
        {},
        _ctx("neutral", available=False),
        _ctx("risk_off", degraded=True),
        {"available": True, "label": "unknown_regime"},
        {"available": True, "label": None},
    ):
        assert m.regime_class_directions("monetary_policy", "easing", context) == static


def test_unknown_label_does_not_apply_override():
    m = _mod()
    resolution = m.regime_resolution("monetary_policy", "easing", {"label": "banana"})
    assert resolution["available"] is False
    assert resolution["label"] is None
    assert resolution["overrides"] == []


# ================================================================
# D. 覆盖顺序与追溯
# ================================================================


def test_later_override_wins(monkeypatch):
    m = _mod()
    first = m.RegimeOverride(
        regime="risk_off",
        event_type="monetary_policy",
        sub_type="easing",
        policy_axis=None,
        buckets={"us_index": 1, "us_stock": 2},
        reason="first",
    )
    second = m.RegimeOverride(
        regime="risk_off",
        event_type="monetary_policy",
        sub_type="easing",
        policy_axis=None,
        buckets={"us_index": -2},
        reason="second",
    )
    monkeypatch.setattr(m, "REGIME_OVERRIDES", (first, second))
    directions = m.regime_class_directions("monetary_policy", "easing", _ctx("risk_off"))
    assert directions["us_index"] == -2  # 后写覆盖先写
    assert directions["us_stock"] == 2  # 未被后者触及的桶保留前者


def test_resolution_traces_overrides_and_full_matrix():
    m = _mod()
    resolution = m.regime_resolution("monetary_policy", "easing", _ctx("risk_off"))
    assert resolution["available"] is True
    assert resolution["label"] == "risk_off"
    assert resolution["overrides"]  # 至少命中一条规则并给出理由
    assert set(resolution["matrix"]) == set(_static().EXPOSURE_BUCKETS)


def test_regime_sign_reads_resolved_bucket():
    m = _mod()
    assert m.regime_sign("monetary_policy", "easing", "us_index", _ctx("neutral")) == 2
    assert m.regime_sign("monetary_policy", "easing", "us_index", _ctx("risk_off")) == -1
    assert m.regime_sign("monetary_policy", "easing", "us_index", None) == 2


# ================================================================
# E. 与 event_asset_matrix / news_event_source 集成
# ================================================================


def test_class_directions_accepts_regime_context():
    m = _static()
    assert m.class_directions("monetary_policy", "easing") == m.class_directions(
        "monetary_policy", "easing", regime_context=None
    )
    flipped = m.class_directions("monetary_policy", "easing", regime_context=_ctx("risk_off"))
    assert flipped["us_index"] == -1


def test_resolve_targets_accepts_regime_context():
    m = _static()
    quiet = m.resolve_targets("monetary_policy", "easing", ["MACRO"], scope="macro")
    stressed = m.resolve_targets(
        "monetary_policy",
        "easing",
        ["MACRO"],
        scope="macro",
        regime_context=_ctx("risk_off"),
    )
    assert quiet["us_index"] == 2
    assert stressed["us_index"] == -1


def _news(symbols: list[str], scope: str) -> dict:
    return {
        "event_id": "EV-REGIME-1",
        "title": "美联储宣布降息25个基点",
        "event_type": "macro.monetary.rate_decision",
        "topic": "rates_policy",
        "scope": scope,
        "symbols": symbols,
        "importance": 90.0,
        "parts": {"source": 0.8, "corroboration": 1.0},
        "published_at": "2026-11-30T04:00:00Z",
    }


def test_news_source_regime_provider_flips_aggregate():
    import event_driven.news_event_source as nes

    item = _news(["US500"], "macro")
    baseline = nes.NewsEventSource().aggregate([item], now=NOW)
    stressed_source = nes.NewsEventSource(regime_provider=lambda _moment: _ctx("risk_off"))
    stressed = stressed_source.aggregate([item], now=NOW)

    assert baseline.targets["us_index"].direction == "long"
    assert stressed.targets["us_index"].direction == "short"


def test_news_source_provider_error_falls_back():
    import event_driven.news_event_source as nes

    item = _news(["US500"], "macro")
    baseline = nes.NewsEventSource().aggregate([item], now=NOW)

    def _boom(_moment):
        raise RuntimeError("regime down")

    source = nes.NewsEventSource(regime_provider=_boom)
    degraded = source.aggregate([item], now=NOW)
    assert degraded.targets["us_index"].direction == baseline.targets["us_index"].direction


def test_news_source_single_scope_uses_regime_sign():
    import event_driven.news_event_source as nes

    item = _news(["NVDA"], "single")
    baseline = nes.NewsEventSource().aggregate([item], now=NOW)
    stressed = nes.NewsEventSource(regime_provider=lambda _moment: _ctx("risk_off")).aggregate(
        [item], now=NOW
    )

    assert baseline.symbol_hits["NVDA"] == 2
    assert stressed.symbol_hits["NVDA"] == -1
