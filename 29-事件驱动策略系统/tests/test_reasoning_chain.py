"""reasoning_chain 单测：目标解析（不猜）、证据/摘要、引用白名单、方向泄漏标记。"""

from __future__ import annotations

import pytest
from event_driven.reasoning_chain import answer_question, resolve_target

TARGETS = [
    {
        "case_id": "evt-cpi-btc",
        "event_type": "cpi",
        "event_subtype": "cpi",
        "bucket": "crypto_l1l2",
        "release_at": "2026-12-10T13:30:00+00:00",
        "prediction": {"p_mag": 0.62},
        "meta": {"as_of": "2026-12-07T00:00:00+00:00"},
    },
    {
        "case_id": "evt-cpi-spx",
        "event_type": "cpi",
        "event_subtype": "cpi",
        "bucket": "us_index",
        "release_at": "2026-12-10T13:30:00+00:00",
        "prediction": {"p_mag": 0.62},
        "meta": {"as_of": "2026-12-07T00:00:00+00:00"},
    },
    {
        "case_id": "evt-nfp-btc",
        "event_type": "nfp",
        "event_subtype": "nfp",
        "bucket": "crypto_l1l2",
        "release_at": "2026-12-05T13:30:00+00:00",
        "meta": {"as_of": "2026-12-07T00:00:00+00:00"},
    },
]

CASES = [
    {
        "case_id": f"hist-{i}",
        "event_type": "cpi",
        "bucket": "crypto_l1l2",
        "release_at": f"2025-0{i}-10T13:30:00+00:00",
        "available_at": f"2025-0{i}-10T13:30:00+00:00",
        "features": {"surprise": 0.1 * i},
        "outcome": {"car_20d": 0.01 * i},
    }
    for i in range(1, 5)
]


class _StubLLM:
    def __init__(self, result):
        self._result = result
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str, **_: object) -> dict:
        self.calls.append((system, user))
        return dict(self._result)


def _ask(question: str, llm, **kwargs):
    return answer_question(
        question,
        targets=TARGETS,
        cases=CASES,
        llm=llm,
        with_text=False,
        with_frames=False,
        **kwargs,
    )


def test_resolve_by_event_id_prefix() -> None:
    picked = resolve_target("随意问题", TARGETS, event_id="evt-nfp")
    assert picked["mode"] == "event"
    assert picked["target"]["case_id"] == "evt-nfp-btc"


def test_resolve_by_keyword_and_bucket() -> None:
    picked = resolve_target("CPI 对 BTC 有什么影响？", TARGETS)
    assert picked["mode"] == "event"
    assert picked["target"]["case_id"] == "evt-cpi-btc"


def test_bucket_ambiguous_goes_clarify() -> None:
    picked = resolve_target("CPI 怎么看", TARGETS)
    assert picked["mode"] == "clarify"
    assert picked["reason"] == "bucket_ambiguous"
    assert {item["bucket"] for item in picked["candidates"]} == {"crypto_l1l2", "us_index"}


def test_no_match_goes_clarify() -> None:
    picked = resolve_target("今天天气如何", TARGETS)
    assert picked["mode"] == "clarify"
    assert picked["reason"] == "no_event_matched"
    assert picked["candidates"]


def test_unknown_event_id_goes_clarify() -> None:
    picked = resolve_target("随便", TARGETS, event_id="missing")
    assert picked["mode"] == "clarify"
    assert picked["reason"] == "event_id_unknown"


def test_digest_when_llm_unavailable() -> None:
    result = _ask("CPI 对 BTC", _StubLLM({"ok": False, "reason": "llm_unavailable"}))
    assert result["mode"] == "event"
    assert result["answer_source"] == "evidence_digest"
    assert "EV-ANALOG" in result["answer"]
    assert result["llm"]["used"] is False
    assert "r2_not_landed" in result["degraded"]
    assert "llm_unavailable" in result["degraded"]
    assert result["evidence"]["decision"]["verdict"] == "abstain"
    assert [item["id"] for item in result["citations"]][:2] == ["EV-ANALOG", "EV-CYCLE"]


def test_llm_answer_filters_unknown_citations() -> None:
    stub = _StubLLM(
        {
            "ok": True,
            "text": "结论：证据不足 [EV-ANALOG]，另见 [EV-FAKE] 与 [EV-DECISION]。",
            "provider": "fake",
            "model": "m",
            "latency_s": 0.1,
        }
    )
    result = _ask("CPI 对 BTC", stub)
    assert result["answer_source"] == "llm"
    assert result["cited_ids"] == ["EV-ANALOG", "EV-DECISION"]
    assert "citation_dropped" in result["degraded"]
    assert stub.calls and "EV-ANALOG" in stub.calls[0][1]


def test_direction_leak_is_flagged_not_rewritten() -> None:
    stub = _StubLLM({"ok": True, "text": "建议做多 [EV-ANALOG]", "provider": "fake", "model": "m"})
    result = _ask("CPI 对 BTC", stub)
    assert "llm_direction_leak" in result["degraded"]
    assert "做多" in result["answer"]


def test_empty_question_rejected() -> None:
    with pytest.raises(ValueError, match="question_required"):
        _ask("   ", _StubLLM({"ok": False, "reason": "llm_unavailable"}))
