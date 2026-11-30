"""vol_linkage 单元测试（SPEC-29 P1-11：vol_state + linkage 驱动门禁节奏）。

口径：
    * 高波动只收紧执行（单轮平仓上限 ↓、size_mult ↓），不改方向；
    * β/ρ 不显著 → 只收紧（close_allowed=False），不盲目平仓；
    * 证据缺失 → FAIL-OPEN（normal / 5 / 1.0 / 允许平仓）。

本文件为 RED 阶段：模块不存在时全部测试应失败。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timezone

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.vol_linkage as m

    return m


# ================================================================
# A. vol_state
# ================================================================


def test_classify_vol_by_scale():
    m = _mod()
    assert m.classify_vol(1.3) == "low"
    assert m.classify_vol(1.0) == "normal"
    assert m.classify_vol(0.6) == "high"
    assert m.classify_vol(0.4) == "extreme"
    assert m.classify_vol(None) == "normal"


def test_vol_state_from_scale():
    state = _mod().build_vol_state(scale=0.6, realized_vol=0.35)
    assert state["level"] == "high"
    assert state["available"] is True
    assert state["degraded"] is False
    assert state["realized_vol"] == 0.35


def test_vol_state_missing_fail_open():
    state = _mod().build_vol_state()
    assert state["level"] == "normal"
    assert state["available"] is False
    assert state["degraded"] is True


# ================================================================
# B. linkage
# ================================================================


def test_linkage_significant_when_rho_above_threshold():
    linkage = _mod().build_linkage(rho=0.5, breadth=0.6)
    assert linkage["significant"] is True
    assert linkage["available"] is True
    assert linkage["rho"] == 0.5


def test_linkage_insignificant_when_rho_below_threshold():
    linkage = _mod().build_linkage(rho=0.05, breadth=0.5)
    assert linkage["significant"] is False


def test_linkage_missing_degrades():
    linkage = _mod().build_linkage()
    assert linkage["available"] is False
    assert linkage["degraded"] is True
    assert linkage["significant"] is False


# ================================================================
# C. rhythm：高波动收紧 + 不显著只收紧
# ================================================================


def test_rhythm_high_vol_reduces_batch_and_size():
    m = _mod()
    rhythm = m.build_rhythm(m.build_vol_state(scale=0.6), m.build_linkage(rho=0.5), base_batch=5)
    assert rhythm["close_batch_max"] == 3
    assert rhythm["size_mult"] == 0.7
    assert rhythm["close_allowed"] is True
    assert rhythm["vol_level"] == "high"


def test_rhythm_extreme_vol_reduces_more():
    m = _mod()
    rhythm = m.build_rhythm(m.build_vol_state(scale=0.4), m.build_linkage(rho=0.5))
    assert rhythm["close_batch_max"] == 2
    assert rhythm["size_mult"] == 0.5


def test_rhythm_insignificant_linkage_tighten_only():
    m = _mod()
    rhythm = m.build_rhythm(m.build_vol_state(scale=1.0), m.build_linkage(rho=0.05))
    assert rhythm["close_allowed"] is False
    assert rhythm["tighten_only"] is True
    assert rhythm["close_batch_max"] == 5


def test_rhythm_missing_inputs_fail_open():
    rhythm = _mod().build_rhythm(None, None)
    assert rhythm["available"] is False
    assert rhythm["degraded"] is True
    assert rhythm["close_batch_max"] == 5
    assert rhythm["size_mult"] == 1.0
    assert rhythm["close_allowed"] is True
    assert rhythm["tighten_only"] is False


def test_rhythm_from_evidence_maps_capabilities():
    items = [
        {"capability_id": "D-G09", "value": 0.6},
        {"capability_id": "D-A11", "value": 0.5},
        {"capability_id": "D-G04", "value": 0.6},
    ]
    rhythm = _mod().rhythm_from_evidence(items)
    assert rhythm["vol_level"] == "high"
    assert rhythm["close_batch_max"] == 3
    assert rhythm["close_allowed"] is True


def test_cap_round_monotone_and_floor():
    """G-05：单轮名义上限 30% → 25.5% → 15%，随波动单调收紧。"""
    m = _mod()
    normal = m.build_rhythm(m.build_vol_state(scale=1.0), m.build_linkage(rho=0.0))
    high = m.build_rhythm(m.build_vol_state(scale=0.6), m.build_linkage(rho=0.0))
    crisis = m.build_rhythm(m.build_vol_state(scale=0.4), m.build_linkage(rho=0.0))
    assert normal["cap_round"] == 0.30
    assert high["cap_round"] == 0.255
    assert crisis["cap_round"] == 0.15
    assert normal["cap_round"] >= high["cap_round"] >= crisis["cap_round"]


def test_on_eff_only_drops_on_crisis_with_delta_rho():
    """G-05：只有 crisis + Δρ≥0.20 才把平仓门槛降到 0.65。"""
    m = _mod()
    calm = m.build_rhythm(m.build_vol_state(scale=0.4), m.build_linkage(rho=0.5, delta_rho=0.1))
    crisis = m.build_rhythm(m.build_vol_state(scale=0.4), m.build_linkage(rho=0.6, delta_rho=0.25))
    assert calm["on_eff"] == 0.75
    assert crisis["on_eff"] == 0.65


def test_rhythm_schema_has_trace_ids_and_beta_rho():
    """G-05：节奏输出带 vol_state_id/linkage_id/beta/rho，供执行留痕。"""
    m = _mod()
    vol = m.build_vol_state(scale=0.6, realized_vol=0.3)
    linkage = m.build_linkage(rho=0.5, beta=1.1, delta_rho=0.3)
    first = m.build_rhythm(vol, linkage)
    second = m.build_rhythm(vol, linkage)
    assert first["vol_state_id"] and first["linkage_id"]
    assert first["vol_state_id"] == second["vol_state_id"]
    assert first["beta"] == 1.1
    assert first["rho"] == 0.5
    for key in ("cap_round", "on_eff", "max_symbols", "staged"):
        assert key in first


def test_rhythm_missing_inputs_cap_round_fail_open():
    rhythm = _mod().build_rhythm(None, None)
    assert rhythm["cap_round"] == 0.30
    assert rhythm["on_eff"] == 0.75


def test_evidence_pack_registers_dg09():
    from event_driven import event_evidence_pack as pack

    assert pack.GROUP_VOL_LINKAGE in pack.GROUPS
    assert "D-G09" in pack.DEFAULT_GROUP_CAPABILITIES[pack.GROUP_VOL_LINKAGE]
    assert pack._VALUE_PATHS["D-G09"][0] == ("scale",)
    assert pack._FALLBACK_MIN_N["D-G09"] == 60


# ================================================================
# D. Runner 接入：写 components/execution_hint，不改 targets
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


def test_runner_records_execution_hint_without_changing_targets(tmp_path):
    from event_driven.event_gate_runner import EventGateRunner
    from event_driven.vol_linkage import build_linkage, build_vol_state

    def provider(_track):
        return {
            "vol_state": build_vol_state(scale=0.6),
            "linkage": build_linkage(rho=0.5),
        }

    runner = EventGateRunner(tmp_path / "state.json", rhythm_provider=provider)
    state = runner.update(_track(), now=NOW)

    assert state["components"]["vol_linkage"]["close_batch_max"] == 3
    assert state["execution_hint"]["close_batch_max"] == 3
    assert state["execution_hint"]["size_mult"] == 0.7
    assert state["targets"][0]["strength"] == 0.8
    assert state["targets"][0]["direction"] == "long"


def test_runner_rhythm_provider_error_fail_open(tmp_path):
    from event_driven.event_gate_runner import EventGateRunner

    def _boom(_track):
        raise RuntimeError("54 down")

    runner = EventGateRunner(tmp_path / "state.json", rhythm_provider=_boom)
    state = runner.update(_track(), now=NOW)
    hint = state["execution_hint"]
    assert hint["close_batch_max"] == 5
    assert hint["close_allowed"] is True
    assert state["targets"][0]["strength"] == 0.8
