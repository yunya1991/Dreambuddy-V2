"""r3 分层门禁：PM 质量、语义校验、强度合成与判定。"""

from __future__ import annotations


def test_pm_quality_healthy_is_ok():
    from event_driven.pm_quality import score_pm

    result = score_pm(spread=0.01, depth_usd=50_000, volume_24h=200_000, market_agreement=0.9)

    assert result["grade"] == "ok"
    assert result["score"] >= 0.6
    assert result["factors"]["missing"] == []


def test_pm_quality_thin_market_is_degraded():
    from event_driven.pm_quality import score_pm

    result = score_pm(spread=0.2, depth_usd=100, volume_24h=100, market_agreement=0.4)

    assert result["grade"] == "degraded"
    assert "spread" in result["factors"]["hard_fail"]


def test_pm_quality_missing_inputs_are_degraded():
    from event_driven.pm_quality import score_pm

    result = score_pm(None, None, None, None)

    assert result["grade"] == "degraded"
    assert result["score"] == 0.0
    assert set(result["factors"]["missing"]) == {
        "spread",
        "depth_usd",
        "volume_24h",
        "market_agreement",
    }


def test_semantic_hawkish_blocks_long_growth():
    from event_driven.semantic_rules import check_direction

    assert check_direction("fomc", "us_equity_growth", "short", stance="hawkish") == "pass"
    assert check_direction("fomc", "us_equity_growth", "long", stance="hawkish") == "fail"


def test_semantic_unknown_or_missing_stance_is_skipped():
    from event_driven.semantic_rules import check_direction

    assert (
        check_direction("unknown_event", "us_equity_growth", "long", stance="hawkish") == "skipped"
    )
    assert check_direction("fomc", "us_equity_growth", "long", stance=None) == "skipped"


def test_pre_strength_uses_pm_cycle_baseline_weights():
    from event_driven.gate_strength import compose_strength

    result = compose_strength("pre", {"pm": 1.0, "cycle": 0.2, "baseline": 0.1})

    assert result["value"] == 0.6 * 1.0 + 0.25 * 0.2 + 0.15 * 0.1
    assert result["degraded"] == []


def test_missing_component_is_renormalized_and_flagged():
    from event_driven.gate_strength import compose_strength

    result = compose_strength("pre", {"cycle": 0.4, "baseline": 0.4})

    assert result["value"] == 0.4
    assert result["degraded"] == ["pm"]


def test_post_strength_uses_surprise_cycle_baseline_weights():
    from event_driven.gate_strength import compose_strength

    result = compose_strength("post", {"surprise": 1.0, "cycle": 0.5, "baseline": 0.5})

    assert result["value"] == 0.4 * 1.0 + 0.35 * 0.5 + 0.25 * 0.5


def test_announce_phase_never_vetoes():
    from event_driven.gate_strength import compose_strength, decide

    assert compose_strength("announce", {"pm": 1.0})["value"] == 0.0
    verdict = decide("announce", direction="long", strength=1.0)
    assert verdict["decision"] == "observe"


def test_pre_vetoes_only_when_quality_semantic_and_strength_pass():
    from event_driven.gate_strength import decide

    ok = decide("pre", direction="short", quality_grade="ok", semantic="pass", strength=0.8)
    assert ok["decision"] == "veto"

    degraded = decide(
        "pre", direction="short", quality_grade="degraded", semantic="pass", strength=0.9
    )
    assert degraded == {"decision": "pass", "reason": "pm_quality_degraded"}

    rejected = decide("pre", direction="short", quality_grade="ok", semantic="fail", strength=0.9)
    assert rejected == {"decision": "pass", "reason": "semantic_reject"}

    weak = decide("pre", direction="short", quality_grade="ok", semantic="pass", strength=0.5)
    assert weak == {"decision": "pass", "reason": "strength_below_threshold"}


def test_post_does_not_require_pm_quality():
    from event_driven.gate_strength import decide

    verdict = decide("post", direction="short", quality_grade="degraded", strength=0.8)

    assert verdict["decision"] == "veto"


def test_unknown_phase_or_neutral_direction_passes():
    from event_driven.gate_strength import decide

    assert decide("unknown", direction="long", strength=1.0) == {
        "decision": "pass",
        "reason": "phase_unknown",
    }
    assert decide("pre", direction="neutral", strength=1.0) == {
        "decision": "pass",
        "reason": "direction_neutral",
    }
