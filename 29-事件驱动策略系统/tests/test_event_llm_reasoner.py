"""event_llm_reasoner 单元测试（SPEC-29 §5.6 三重校验 / 超时 / 限额 / 缓存）。"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from event_driven.event_llm_reasoner import (
    LLMReasoner,
    build_prompt,
    should_reason,
    validate_output,
)

NOW = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)


def _event(**overrides):
    payload = {
        "event_id": "EV-1",
        "event_hash": "hash-1",
        "event_type": "geopolitical",
        "importance": 80,
        "source_count": 2,
    }
    payload.update(overrides)
    return payload


def _pack(ids=("EV1", "EV2"), asset_class="crypto_l1l2"):
    return {
        "pack_id": "P1",
        "pack_hash": "pack-hash-1",
        "as_of": "2026-11-30T09:00:00+00:00",
        "classes": [
            {
                "asset_class": asset_class,
                "sufficient": True,
                "evidence": [
                    {
                        "evidence_id": eid,
                        "capability_id": "D-A05",
                        "group": "cycle_state",
                        "value": 0.1,
                        "sample_n": 30,
                        "degraded": False,
                    }
                    for eid in ids
                ],
            }
        ],
    }


def _output(**overrides):
    item = {
        "asset_class": "crypto_l1l2",
        "direction": "long",
        "strength": 0.7,
        "confidence": 0.6,
        "evidence_ids": ["EV1", "EV2"],
        "counter_evidence_ids": [],
        "abstain": False,
        "abstain_reason": "",
    }
    item.update(overrides)
    return {"per_class": [item], "global_note": ""}


def test_should_reason_trigger_matrix():
    assert should_reason(_event()) is True
    assert should_reason(_event(importance=69)) is False
    assert should_reason(_event(source_count=1)) is False
    assert should_reason(_event(event_type="earnings")) is False
    assert should_reason(_event(event_type="geopolitics")) is True


def test_validate_accepts_valid_output():
    errors, per_class = validate_output(_output(), _pack())
    assert errors == []
    assert per_class["crypto_l1l2"]["signed"] == 0.7


def test_validate_rejects_too_few_evidence_ids():
    errors, _ = validate_output(_output(evidence_ids=["EV1"]), _pack())
    assert any("evidence_ids_lt_2" in error for error in errors)


def test_validate_rejects_unknown_evidence():
    errors, _ = validate_output(_output(evidence_ids=["EV1", "EV9"]), _pack())
    assert any("unknown_evidence" in error for error in errors)


def test_validate_rejects_abstain_with_direction():
    errors, _ = validate_output(_output(abstain=True), _pack())
    assert any("abstain_with_direction" in error for error in errors)


def test_validate_rejects_numeric_mismatch():
    errors, _ = validate_output(_output(cited_values={"EV1": 9.9}), _pack())
    assert any("cited_value_mismatch" in error for error in errors)


def test_valid_output_via_llm_fn():
    calls = []

    def llm(prompt):
        calls.append(prompt)
        assert "严格 JSON" in prompt
        return json.dumps(_output())

    reasoner = LLMReasoner(llm)
    result = reasoner.reason(_event(), _pack(), now=NOW)
    assert result["used"] is True
    assert result["per_class"]["crypto_l1l2"]["strength"] == 0.7
    assert len(calls) == 1
    assert "EV1" in build_prompt(_event(), _pack())


def test_code_fenced_json_is_parsed():
    reasoner = LLMReasoner(lambda _p: "```json\n" + json.dumps(_output()) + "\n```")
    assert reasoner.reason(_event(), _pack(), now=NOW)["used"] is True


def test_timeout_falls_back():
    def slow(_prompt):
        time.sleep(0.5)
        return json.dumps(_output())

    reasoner = LLMReasoner(slow, timeout_s=0.05)
    result = reasoner.reason(_event(), _pack(), now=NOW)
    assert result["used"] is False
    assert result["reason"] == "timeout"


def test_daily_cap_blocks_after_limit():
    calls = []

    def llm(_prompt):
        calls.append(1)
        return json.dumps(_output())

    reasoner = LLMReasoner(llm, daily_cap=1)
    first = reasoner.reason(_event(event_id="E1", event_hash="h1"), _pack(), now=NOW)
    second = reasoner.reason(_event(event_id="E2", event_hash="h2"), _pack(), now=NOW)
    assert first["used"] is True
    assert second["reason"] == "daily_cap"
    assert len(calls) == 1


def test_cache_hit_skips_second_call():
    calls = []

    def llm(_prompt):
        calls.append(1)
        return json.dumps(_output())

    reasoner = LLMReasoner(llm)
    assert reasoner.reason(_event(), _pack(), now=NOW)["used"] is True
    cached = reasoner.reason(_event(), _pack(), now=NOW)
    assert cached["used"] is True
    assert cached["reason"] == "cache"
    assert len(calls) == 1


def test_no_client_degrades():
    result = LLMReasoner(None).reason(_event(), _pack(), now=NOW)
    assert result == {
        "used": False,
        "reason": "no_llm_client",
        "per_class": {},
        "global_note": "",
    }
