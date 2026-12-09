"""r4 分层判定引擎：把 phase/质量/语义/强度组合成批准集合。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _signal(*, direction="long", confidence=0.9, phase="pre", evidence=None, release_hours=2.0):
    return {
        "signal_id": "ef-1",
        "direction": direction,
        "confidence": confidence,
        "payload": {
            "forecast_id": "ef-1",
            "event_type": "fomc",
            "bucket": "us_equity_growth",
            "phase": phase,
            "release_at": (NOW + timedelta(hours=release_hours)).isoformat(),
            "evidence": evidence or {},
        },
    }


def _healthy_evidence():
    return {
        "spread": 0.01,
        "depth_usd": 50_000,
        "volume_24h": 200_000,
        "market_agreement": 0.9,
        "event_stance": "dovish",
        "cycle_consistency": 0.8,
        "baseline_consistency": 0.9,
    }


def test_pre_signal_with_quality_and_evidence_is_approved():
    from event_driven.fusion_gate_engine import evaluate_signals

    result = evaluate_signals(
        {"signals": [_signal(evidence=_healthy_evidence())]},
        {"ef-1": 0.8},
        now=NOW,
    )

    assert result["approved"] == {"ef-1": 0.8}
    decision = result["decisions"][0]
    assert decision["phase"] == "pre"
    assert decision["quality"]["grade"] == "ok"
    assert decision["semantic_check"] == "pass"
    assert decision["decision"] == "veto"


def test_missing_pm_quality_degrades_and_passes_in_pre():
    from event_driven.fusion_gate_engine import evaluate_signals

    result = evaluate_signals({"signals": [_signal()]}, {"ef-1": 0.8}, now=NOW)

    assert result["approved"] == {}
    assert result["rejected"] == {"ef-1": "pm_quality_degraded"}


def test_announce_phase_observes_and_never_approves():
    from event_driven.fusion_gate_engine import evaluate_signals

    result = evaluate_signals(
        {"signals": [_signal(phase="announce", release_hours=0.1, evidence=_healthy_evidence())]},
        {"ef-1": 0.8},
        now=NOW,
    )

    assert result["approved"] == {}
    assert result["decisions"][0]["decision"] == "observe"


def test_post_uses_surprise_without_requiring_pm_quality():
    from event_driven.fusion_gate_engine import evaluate_signals

    signal = _signal(direction="short", phase="post", release_hours=-2.0)
    signal["payload"]["evidence"] = {
        "surprise_score": 1.0,
        "cycle_consistency": 0.8,
        "baseline_consistency": 0.8,
    }

    result = evaluate_signals({"signals": [signal]}, {"ef-1": 0.8}, now=NOW)

    assert result["approved"] == {"ef-1": 0.8}
    assert result["decisions"][0]["decision"] == "veto"


def test_veto_without_calibration_score_is_not_approved():
    from event_driven.fusion_gate_engine import evaluate_signals

    result = evaluate_signals({"signals": [_signal(evidence=_healthy_evidence())]}, {}, now=NOW)

    assert result["approved"] == {}
    assert result["rejected"] == {"ef-1": "calibration_missing"}


def test_semantic_fail_blocks_pre_veto():
    from event_driven.fusion_gate_engine import evaluate_signals

    evidence = _healthy_evidence()
    evidence["event_stance"] = "hawkish"

    result = evaluate_signals({"signals": [_signal(evidence=evidence)]}, {"ef-1": 0.8}, now=NOW)

    assert result["approved"] == {}
    assert result["rejected"] == {"ef-1": "semantic_reject"}
