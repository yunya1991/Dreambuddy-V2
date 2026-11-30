"""timing_vol_gate 单元测试（SPEC-29 P1-9：技术指标只做 timing/vol gate）。

口径：
    * 技术指标（ATR 分位/动量/距均线/回撤）只输出节奏建议，不产生方向票；
    * 高波动只收紧执行（size_mult），不改 sign / 不新增 target；
    * 数据缺失 / 异常 → FAIL-OPEN（normal / allow / 1.0）。

本文件为 RED 阶段：模块不存在时全部测试应失败。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.timing_vol_gate as m

    return m


# ================================================================
# A. 缺失与分级
# ================================================================


def test_missing_state_fail_open():
    out = _mod().build_timing_vol_gate(None)
    assert out["available"] is False
    assert out["degraded"] is True
    assert out["per_class"] == {}
    assert out["reason"]


def test_vol_regime_thresholds():
    m = _mod()
    assert m.classify_vol(0.2) == "low"
    assert m.classify_vol(0.5) == "normal"
    assert m.classify_vol(0.75) == "high"
    assert m.classify_vol(0.95) == "extreme"
    assert m.classify_vol(None) == "normal"


def test_extreme_vol_throttles_size():
    out = _mod().build_timing_vol_gate({"us_index": {"atr_percentile": 0.95}}, {})
    item = out["per_class"]["us_index"]
    assert item["vol_regime"] == "extreme"
    assert item["size_mult"] == 0.5
    assert out["available"] is True
    assert out["degraded"] is False


def test_high_vol_size_mult():
    out = _mod().build_timing_vol_gate({"us_index": {"atr_percentile": 0.8}}, {})
    assert out["per_class"]["us_index"]["size_mult"] == 0.7


def test_partial_state_degraded_but_fail_open():
    out = _mod().build_timing_vol_gate({"fx": {"atr_pct": 0.01}}, {})
    item = out["per_class"]["fx"]
    assert item["vol_regime"] == "normal"
    assert item["size_mult"] == 1.0
    assert out["degraded"] is True


# ================================================================
# B. 追高抑制（仍不改方向）
# ================================================================


def test_chase_delay_on_overextended_long():
    out = _mod().build_timing_vol_gate(
        {"us_index": {"atr_percentile": 0.5, "momentum_z": 2.5}},
        {"us_index": "long"},
    )
    assert out["per_class"]["us_index"]["chase"] == "delay"


def test_chase_allow_when_direction_opposes_momentum():
    out = _mod().build_timing_vol_gate(
        {"us_index": {"atr_percentile": 0.5, "momentum_z": 2.5}},
        {"us_index": "short"},
    )
    assert out["per_class"]["us_index"]["chase"] == "allow"


def test_chase_delay_by_distance_to_ma():
    out = _mod().build_timing_vol_gate(
        {"us_index": {"dist_to_ma": 0.05}},
        {"us_index": "long"},
    )
    assert out["per_class"]["us_index"]["chase"] == "delay"


def test_no_direction_never_delays():
    out = _mod().build_timing_vol_gate({"us_index": {"momentum_z": 3.0}}, {})
    assert out["per_class"]["us_index"]["chase"] == "allow"


# ================================================================
# C. 本地 K 线与证据映射
# ================================================================


def _rising_klines(n: int = 60) -> list[dict]:
    rows = []
    price = 100.0
    for index in range(n):
        price = 100.0 + index * 1.0
        rows.append({"h": price + 1.0, "l": price - 1.0, "c": price})
    return rows


def test_tech_state_from_klines_computes_proxies():
    state = _mod().tech_state_from_klines(_rising_klines())
    assert state is not None
    assert state["atr_pct"] > 0
    assert 0.0 <= state["atr_percentile"] <= 1.0
    assert state["momentum_z"] > 0
    assert state["dist_to_ma"] > 0
    assert state["drawdown_20d"] <= 0.0


def test_tech_state_from_klines_insufficient_returns_none():
    assert _mod().tech_state_from_klines(_rising_klines(5)) is None


def test_tech_state_from_evidence_maps_capabilities():
    items = [
        {"capability_id": "zscore", "value": 1.8},
        {"capability_id": "drawdown", "value": -0.12},
        {"capability_id": "percentile_rank", "value": 82},
    ]
    state = _mod().tech_state_from_evidence(items)
    assert state["momentum_z"] == 1.8
    assert state["drawdown_20d"] == -0.12
    assert state["atr_percentile"] == 0.82


# ================================================================
# D. 接入 EventGateRunner：只审计，不改 targets
# ================================================================


def _track():
    from event_driven.news_event_source import NewsTarget, NewsTrack

    target = NewsTarget(
        asset_class="us_index",
        direction="long",
        strength=0.8,
        score=0.8,
        heat=1.0,
        symbols=("US500",),
        event_ids=("EV-1",),
    )
    return NewsTrack(targets={"us_index": target}, as_of=NOW.isoformat())


def test_runner_records_timing_vol_without_changing_targets(tmp_path):
    from event_driven.event_gate_runner import EventGateRunner

    runner = EventGateRunner(
        tmp_path / "state.json",
        tech_provider=lambda _track: {"us_index": {"atr_percentile": 0.95}},
    )
    state = runner.update(_track(), now=NOW)
    timing = state["components"]["timing_vol"]
    assert timing["per_class"]["us_index"]["size_mult"] == 0.5
    assert state["targets"][0]["strength"] == 0.8
    assert state["targets"][0]["direction"] == "long"


def test_runner_provider_error_degrades_only(tmp_path):
    from event_driven.event_gate_runner import EventGateRunner

    def _boom(_track):
        raise RuntimeError("tech down")

    runner = EventGateRunner(tmp_path / "state.json", tech_provider=_boom)
    state = runner.update(_track(), now=NOW)
    timing = state["components"]["timing_vol"]
    assert timing["available"] is False
    assert timing["degraded"] is True
    assert state["targets"][0]["strength"] == 0.8
