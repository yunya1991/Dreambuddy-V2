"""event_positioning 单元测试（SPEC-29 P1-12 / G-06）。

口径（RESEARCH-可计算代理 §3.4）：
    crowd = 0.40·pct(COT 非商业净持仓) + 0.20·pct(funding)
          + 0.20·pct(ETF 份额 20d 变化) + 0.20·pct(多空账户比)
    * crowd ∈ [0,1]，缺失分量按 0.5 中性代入并在 missing 中标注；
    * crowd 只影响 size/分批，**不得产生方向**（不含 direction 字段）；
    * 19 DAL 不可用 / 异常 → FAIL-OPEN（中性 0.5，degraded，不阻塞）。

本文件为 RED 阶段：模块不存在时全部测试应失败。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

import pytest

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.event_positioning as m

    return m


# ================================================================
# A. 缺失 / 权重 / 中性回退
# ================================================================


def test_all_missing_neutral_fail_open():
    state = _mod().build_positioning()
    assert state["crowd"] == pytest.approx(0.5)
    assert state["available"] is False
    assert state["degraded"] is True
    assert state["zone"] == "neutral"
    assert state["size_mult"] == pytest.approx(1.0)
    assert state["staged"] is False
    assert set(state["missing"]) == {"cot", "funding", "etf_share", "long_short"}
    # 只调 size，不产生方向
    assert "direction" not in state


def test_weighted_formula_with_all_components():
    state = _mod().build_positioning(cot=1.0, funding=0.5, etf_share=0.5, long_short=0.0)
    # 0.4*1.0 + 0.2*0.5 + 0.2*0.5 + 0.2*0.0 = 0.60
    assert state["crowd"] == pytest.approx(0.60)
    assert state["missing"] == []
    assert state["available"] is True
    assert state["degraded"] is False


def test_missing_component_substituted_with_neutral():
    state = _mod().build_positioning(funding=0.9, etf_share=0.7, long_short=0.8)
    # cot 缺失 → 0.4*0.5；其余按值
    assert state["crowd"] == pytest.approx(0.40 * 0.5 + 0.20 * 0.9 + 0.20 * 0.7 + 0.20 * 0.8)
    assert state["missing"] == ["cot"]
    assert state["degraded"] is True
    assert state["available"] is True


def test_monotone_in_funding_percentile():
    low = _mod().build_positioning(cot=0.5, funding=0.1, etf_share=0.5, long_short=0.5)
    high = _mod().build_positioning(cot=0.5, funding=0.9, etf_share=0.5, long_short=0.5)
    assert high["crowd"] > low["crowd"]


# ================================================================
# B. 拥挤分区与 size/分批（只收紧，不放大）
# ================================================================


def test_zone_thresholds():
    assert (
        _mod().build_positioning(cot=0.95, funding=0.95, etf_share=0.95, long_short=0.95)["zone"]
        == "crowded"
    )
    assert (
        _mod().build_positioning(cot=0.05, funding=0.05, etf_share=0.05, long_short=0.05)["zone"]
        == "unwound"
    )
    assert (
        _mod().build_positioning(cot=0.5, funding=0.5, etf_share=0.5, long_short=0.5)["zone"]
        == "neutral"
    )


def test_size_mult_monotone_non_increasing_in_crowd():
    m = _mod()
    sizes = [m.positioning_size_mult(c) for c in (0.1, 0.5, 0.8, 0.85, 0.95, 1.0)]
    assert sizes == sorted(sizes, reverse=True)
    assert sizes[0] == pytest.approx(1.0)  # 低拥挤不放大
    assert sizes[-1] < sizes[0]


def test_crowded_triggers_staged():
    m = _mod()
    normal = m.build_positioning(cot=0.5, funding=0.5, etf_share=0.5, long_short=0.5)
    crowded = m.build_positioning(cot=0.95, funding=0.95, etf_share=0.95, long_short=0.95)
    assert normal["staged"] is False
    assert crowded["staged"] is True
    assert crowded["size_mult"] < normal["size_mult"]
    assert "direction" not in crowded


# ================================================================
# C. loader 注入 / DAL 不可用不阻塞
# ================================================================


def test_load_positioning_uses_loader():
    def loader(bucket, as_of):
        assert bucket == "crypto_l1l2"
        return {"funding": 0.9, "long_short": 0.8, "etf_share": 0.7}

    state = _mod().load_positioning("crypto_l1l2", as_of=NOW, loader=loader)
    assert state["crowd"] == pytest.approx(0.40 * 0.5 + 0.20 * 0.9 + 0.20 * 0.7 + 0.20 * 0.8)
    assert state["missing"] == ["cot"]
    assert state["as_of"].startswith("2026-11-30")


def test_loader_exception_fails_open():
    def boom(bucket, as_of):
        raise RuntimeError("dal down")

    state = _mod().load_positioning("crypto_l1l2", as_of=NOW, loader=boom)
    assert state["crowd"] == pytest.approx(0.5)
    assert state["available"] is False
    assert state["degraded"] is True


def test_loader_none_fails_open():
    state = _mod().load_positioning("us_index", as_of=NOW, loader=lambda b, a: None)
    assert state["crowd"] == pytest.approx(0.5)
    assert state["degraded"] is True


def test_default_loader_non_crypto_bucket_returns_none():
    # 非加密桶当前无 positioning 数据源 → None（不造数）
    assert _mod().default_positioning_loader("us_index", NOW) is None


# ================================================================
# D. 百分位工具
# ================================================================


def test_percentile_rank_helper():
    m = _mod()
    assert m.percentile_rank([1.0, 2.0, 3.0], 3.0) == pytest.approx(1.0)
    assert m.percentile_rank([1.0, 2.0, 3.0], 1.0) == pytest.approx(1 / 3)
    assert m.percentile_rank([], 1.0) is None
    assert m.percentile_rank([1.0, 2.0], None) is None


# ================================================================
# E. 门禁接线（默认行为不变，注入后才生效）
# ================================================================


def _track(bucket="crypto_l1l2", direction="short", strength=0.8):
    from event_driven.news_event_source import NewsTarget, NewsTrack

    target = NewsTarget(
        asset_class=bucket,
        direction=direction,
        strength=strength,
        score=-strength,
        heat=1.0,
        symbols=("BTC",),
        event_ids=("EV-1",),
    )
    return NewsTrack(
        targets={bucket: target},
        symbol_hits={},
        sentiment_score=0.3,
        as_of=NOW.isoformat(),
    )


def _rhythm(track):
    return {
        "close_batch_max": 5,
        "size_mult": 1.0,
        "close_allowed": True,
        "vol_level": "normal",
        "tighten_only": False,
        "cap_round": 0.30,
        "on_eff": 0.75,
        "max_symbols": 5,
        "staged": False,
        "vol_state_id": "vs-1",
        "linkage_id": "lk-1",
        "beta": 1.0,
        "rho": 0.5,
    }


def test_gate_without_provider_has_no_positioning(tmp_path):
    from event_driven.event_gate_runner import EventGateRunner

    runner = EventGateRunner(tmp_path / "s.json", rhythm_provider=_rhythm)
    state = runner.update(_track(), now=NOW)
    assert "positioning" not in state
    assert "positioning" not in state.get("execution_hint", {})


def test_gate_applies_positioning_size_and_keeps_direction(tmp_path):
    from event_driven.event_gate_runner import EventGateRunner

    def provider(bucket):
        return {
            "crowd": 0.92,
            "zone": "crowded",
            "size_mult": 0.6,
            "staged": True,
            "available": True,
            "degraded": False,
        }

    runner = EventGateRunner(
        tmp_path / "s.json", rhythm_provider=_rhythm, positioning_provider=provider
    )
    state = runner.update(_track(), now=NOW)
    assert state["positioning"]["crypto_l1l2"]["crowd"] == pytest.approx(0.92)
    assert state["execution_hint"]["size_mult"] == pytest.approx(0.6)
    assert state["execution_hint"]["staged"] is True
    # 方向仍由新闻轨决定，不被 positioning 改写
    assert state["targets"][0]["direction"] == "short"
    assert "direction" not in state["positioning"]["crypto_l1l2"]


def test_gate_positioning_provider_exception_ignored(tmp_path):
    from event_driven.event_gate_runner import EventGateRunner

    def boom(bucket):
        raise RuntimeError("dal down")

    runner = EventGateRunner(
        tmp_path / "s.json", rhythm_provider=_rhythm, positioning_provider=boom
    )
    state = runner.update(_track(), now=NOW)
    assert state["execution_hint"]["size_mult"] == pytest.approx(1.0)
    assert state["targets"][0]["direction"] == "short"
