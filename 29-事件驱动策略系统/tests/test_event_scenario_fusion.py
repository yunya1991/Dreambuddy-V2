"""时序场景融合：真实历史响应 × 显式实时场景证据。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from event_driven.event_scenario_fusion import (
    build_fusion_signal,
    fuse_scenario_forecast,
)

AS_OF = datetime(2026, 12, 7, tzinfo=timezone.utc)


def _sample(case_id, weight, value):
    return {
        "case_id": case_id,
        "weight": weight,
        "returns": dict.fromkeys(("1d", "5d", "20d", "60d"), value),
    }


def _distribution(samples):
    return {"n": len(samples), "n_eff": len(samples), "samples": samples}


def _analog():
    return {
        "as_of": AS_OF.isoformat(),
        "availability": "ok",
        "baseline": "analog",
        "n": 4,
        "n_eff": 3.5,
        "degraded": [],
        "scenario_distributions": {
            "above": _distribution([_sample("a1", 0.25, 0.02), _sample("a2", 0.75, -0.02)]),
            "in_line": _distribution([_sample("i1", 1.0, 0.0)]),
            "below": _distribution([_sample("b1", 1.0, -0.04)]),
        },
    }


def _target():
    return {
        "case_id": "event-1",
        "event_type": "cpi",
        "bucket": "crypto_l1l2",
        "release_at": "2026-12-10T13:30:00+00:00",
        "phase": "pre",
    }


def _evidence(**overrides):
    value = {
        "schema_version": "event_scenario_evidence.v1",
        "event_id": "event-1",
        "event_type": "cpi",
        "release_at": "2026-12-10T13:30:00+00:00",
        "as_of": "2026-12-07T00:00:00+00:00",
        "phase": "pre",
        "scenario_probabilities": {"above": 0.5, "in_line": 0.25, "below": 0.25},
        "source": "prediction_market",
        "observed_scenario": None,
        "degraded": [],
    }
    value.update(overrides)
    return value


def test_mixture_recomputes_direction_and_weighted_quantiles():
    result = fuse_scenario_forecast(_target(), _analog(), _evidence(), as_of=AS_OF)
    assert result["availability"] == "ok"
    assert result["direction"] == "down"
    assert result["direction_prob"] == pytest.approx({"up": 0.125, "down": 0.625, "neutral": 0.25})
    assert result["horizons"]["20d"]["p50"] == -0.02
    assert result["horizons"]["20d"]["p25"] == -0.04
    assert result["horizons"]["20d"]["p75"] == 0.0
    assert result["evidence"]["source"] == "prediction_market"
    assert result["analog"]["n"] == 4

    signal = build_fusion_signal(result)
    assert signal["source"] == "29-event-fusion"
    assert signal["direction"] == "short"
    assert signal["confidence"] == 0.625
    assert signal["horizon"] == "days"
    assert signal["payload"]["direction_bias"] == -0.5
    assert signal["payload"]["veto_active"] is False
    assert signal["payload"]["gate_mode"] == "shadow"
    assert signal["payload"]["quantiles"]["20d"]["p50"] == -0.02


def test_observed_post_event_scenario_is_one_hot():
    target = _target()
    target["release_at"] = "2026-12-06T13:30:00+00:00"
    evidence = _evidence(
        release_at=target["release_at"],
        phase="post",
        observed_scenario="below",
        scenario_probabilities={"above": 0.9, "in_line": 0.1},
    )
    result = fuse_scenario_forecast(target, _analog(), evidence, as_of=AS_OF)
    assert result["scenario_probabilities"] == {"above": 0.0, "in_line": 0.0, "below": 1.0}
    assert result["direction_prob"]["down"] == 1.0


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"as_of": "2026-12-08T00:00:00+00:00"}, "future_scenario_evidence"),
        ({"event_id": "other"}, "event_identity_mismatch"),
        (
            {"scenario_probabilities": {"above": -0.1, "below": 1.1}},
            "invalid_scenario_probabilities",
        ),
        ({"source": ""}, "scenario_source_missing"),
    ],
)
def test_invalid_evidence_never_produces_direction(override, reason):
    result = fuse_scenario_forecast(_target(), _analog(), _evidence(**override), as_of=AS_OF)
    assert result["availability"] == "none"
    assert result["reason"] == reason
    assert result["direction"] is None
    assert build_fusion_signal(result) is None


def test_positive_probability_scenario_missing_response_is_not_renormalized():
    analog = _analog()
    analog["scenario_distributions"]["below"] = None
    result = fuse_scenario_forecast(_target(), analog, _evidence(), as_of=AS_OF)
    assert result["availability"] == "none"
    assert result["reason"] == "scenario_response_missing"
    assert result["missing_scenarios"] == ["below"]

    # 零概率场景不需要历史响应，也不会阻塞融合。
    result = fuse_scenario_forecast(
        _target(),
        analog,
        _evidence(scenario_probabilities={"above": 0.75, "in_line": 0.25, "below": 0.0}),
        as_of=AS_OF,
    )
    assert result["availability"] == "ok"


def test_signal_payload_carries_top_level_evidence_and_fusion_as_of():
    result = fuse_scenario_forecast(_target(), _analog(), _evidence(), as_of=AS_OF)
    signal = build_fusion_signal(result)
    payload = signal["payload"]
    assert payload["fusion_as_of"] == AS_OF.isoformat()
    assert payload["evidence_as_of"] == "2026-12-07T00:00:00+00:00"
    # 原 as_of 保留，兼容既有消费方
    assert payload["as_of"] == AS_OF.isoformat()


def test_signal_payload_lineage_survives_evidence_summary():
    result = fuse_scenario_forecast(_target(), _analog(), _evidence(), as_of=AS_OF)
    signal = build_fusion_signal(result)
    payload = signal["payload"]
    # 原始证据字段不得被融合值覆盖：scenario_probabilities 与 evidence 摘要并存
    assert payload["scenario_probabilities"] == {"above": 0.5, "in_line": 0.25, "below": 0.25}
    assert payload["evidence"]["source"] == "prediction_market"
    assert payload["analog"]["n"] == 4
    assert "quantiles" in payload and "degraded" in payload


def test_positive_probability_scenario_with_empty_samples_is_not_renormalized():
    analog = _analog()
    analog["scenario_distributions"]["below"] = _distribution([])

    result = fuse_scenario_forecast(_target(), analog, _evidence(), as_of=AS_OF)

    assert result["availability"] == "none"
    assert result["reason"] == "scenario_response_missing"
    assert result["missing_scenarios"] == ["below"]
    assert build_fusion_signal(result) is None
