"""jev 裁决器测试（Phase C shadow-only）。

约束：
    * 正常/弃权/超时/解析失败/证据引用矛盾 → 明确 verdict 或 unavailable；
    * 任何失败都必须回退基础链路，不抛异常；
    * shadow 只写 components.jev，绝不改变 targets/open_block/state。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from event_driven.event_gate_runner import EventGateRunner
from event_driven.jev_adjudicator import JevAdjudicator, run_shadow
from event_driven.news_event_source import NewsTrack

EVIDENCE = {"macro": {"direction": "long"}, "open_block": {"mode": "none"}}


def _llm_returning(payload: dict):
    return lambda prompt: json.dumps(payload, ensure_ascii=False)


def test_pass_decision_parsed():
    adjudicator = JevAdjudicator(
        llm_fn=_llm_returning(
            {
                "verdict": "pass",
                "scenario": "policy_dominant",
                "chain_valid": True,
                "resolved_direction": "long",
                "confidence_adjust": 0.05,
                "rationale": "证据一致",
                "evidence_refs": ["macro"],
            }
        )
    )
    decision = adjudicator.adjudicate({"direction": "long"}, EVIDENCE)
    assert decision.verdict == "pass"
    assert decision.evidence_refs == ("macro",)
    assert decision.confidence_adjust == 0.05
    assert decision.error == ""


def test_abstain_verdict():
    adjudicator = JevAdjudicator(llm_fn=_llm_returning({"verdict": "abstain", "evidence_refs": []}))
    decision = adjudicator.adjudicate({"direction": "neutral"}, EVIDENCE)
    assert decision.verdict == "abstain"


def test_invalid_json_falls_back_unavailable():
    adjudicator = JevAdjudicator(llm_fn=lambda prompt: "not a json")
    decision = adjudicator.adjudicate({}, EVIDENCE)
    assert decision.verdict == "unavailable"
    assert decision.error == "invalid_json"


def test_evidence_ref_mismatch_discarded():
    adjudicator = JevAdjudicator(
        llm_fn=_llm_returning({"verdict": "block", "evidence_refs": ["unknown_ref"]})
    )
    decision = adjudicator.adjudicate({}, EVIDENCE)
    assert decision.verdict == "unavailable"
    assert decision.error == "evidence_ref_mismatch"


def test_nested_evidence_ref_accepted():
    # 模型引用嵌套路径（macro.surprise_z）或叶子名（surprise_z）都应视为真实引用
    evidence = {"macro": {"surprise_z": 1.2}}
    for ref in ("macro.surprise_z", "surprise_z", "evidence.macro.surprise_z"):
        adjudicator = JevAdjudicator(
            llm_fn=_llm_returning({"verdict": "pass", "evidence_refs": [ref]})
        )
        decision = adjudicator.adjudicate({}, evidence)
        assert decision.verdict == "pass", ref
        assert decision.error == ""


def test_timeout_falls_back_unavailable():
    def _raise_timeout(prompt):
        raise TimeoutError("slow")

    decision = JevAdjudicator(llm_fn=_raise_timeout).adjudicate({}, EVIDENCE)
    assert decision.verdict == "unavailable"
    assert decision.error == "timeout"


def test_no_llm_returns_unavailable():
    decision = JevAdjudicator().adjudicate({}, EVIDENCE)
    assert decision.verdict == "unavailable"
    assert decision.error == "llm_unavailable"


def test_run_shadow_does_not_mutate_base_view():
    base = {"event_type": "nfp", "direction": "long", "strength": 0.8, "open_block": "none"}
    snapshot = dict(base)
    payload = run_shadow(JevAdjudicator(), base, EVIDENCE)
    assert base == snapshot
    assert payload["jev"]["verdict"] == "unavailable"
    assert payload["base"]["direction"] == "long"


def _macro_payload() -> dict:
    return {
        "component": {
            "available": True,
            "event_type": "nfp",
            "phase": "repricing",
            "direction": "long",
            "strength": 0.8,
            "confidence": 0.8,
            "open_block": "none",
            "chain_trace": ["event=nfp"],
        },
        "view": {},
        "open_block": {"mode": "none"},
    }


def test_gate_runner_records_jev_component(tmp_path):
    calls = []

    def jev_provider(macro_component, evidence):
        calls.append((macro_component, evidence))
        return {"verdict": "pass", "rationale": "ok"}

    runner = EventGateRunner(
        state_path=tmp_path / "state.json",
        audit_path=tmp_path / "audit.jsonl",
        macro_provider=lambda now: _macro_payload(),
        jev_provider=jev_provider,
    )
    state = runner.update(NewsTrack(), now=datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert calls, "jev_provider 未被调用"
    assert state["components"]["jev"]["verdict"] == "pass"
    # shadow：不改变门禁状态与 open_block
    assert state["open_block"]["mode"] == "none"


def test_gate_runner_jev_failure_is_fail_open(tmp_path):
    def jev_provider(macro_component, evidence):
        raise RuntimeError("model_down")

    runner = EventGateRunner(
        state_path=tmp_path / "state.json",
        audit_path=tmp_path / "audit.jsonl",
        macro_provider=lambda now: _macro_payload(),
        jev_provider=jev_provider,
    )
    state = runner.update(NewsTrack(), now=datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert state["components"]["jev"]["verdict"] == "unavailable"
    assert state["open_block"]["mode"] == "none"
