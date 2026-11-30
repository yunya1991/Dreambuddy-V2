# -*- coding: utf-8 -*-
"""SPEC-54e §4.8.4：能力缺口回流测试（聚合 / promote / 字段 / FAIL-OPEN）。"""

from __future__ import annotations

import json
import os
import sys

_MODULE_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
if _MODULE_ROOT not in sys.path:
    sys.path.insert(0, _MODULE_ROOT)

from l1agg.gaps import build_gap, record_escalation_gap  # noqa: E402

_REQUIRED = ("gap_id", "gap_type", "evidence", "expected_value", "status")


def _rows(path):
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def test_build_gap_has_consumer_fields():
    gap = build_gap(
        question="帮我做个组合再平衡", l1_reason="l1_no_executor", intent_guess="l1_no_executor"
    )
    for key in _REQUIRED:
        assert key in gap
    assert gap["gap_type"] == "missing_capability"
    assert gap["status"] == "open"
    assert gap["source"] == "l1_suggest"
    assert gap["count"] == 1
    assert gap["promote"] is False
    assert gap["gap_id"].startswith("gap:l1_suggest:")


def test_record_appends_then_aggregates(tmp_path):
    path = tmp_path / "gaps.jsonl"
    assert record_escalation_gap(
        question="帮我做个组合再平衡",
        l1_reason="l1_no_executor",
        intent_guess="l1_no_executor",
        path=path,
    )
    rows = _rows(path)
    assert len(rows) == 1
    assert rows[0]["count"] == 1 and rows[0]["promote"] is False

    # 同缺口第二次 → 不新增行，count+1 且 promote
    assert record_escalation_gap(
        question="帮我做个组合再平衡",
        l1_reason="l1_no_executor",
        intent_guess="l1_no_executor",
        path=path,
    )
    rows = _rows(path)
    assert len(rows) == 1
    assert rows[0]["count"] == 2
    assert rows[0]["promote"] is True


def test_distinct_question_creates_new_row(tmp_path):
    path = tmp_path / "gaps.jsonl"
    record_escalation_gap(question="问题A", l1_reason="intent_unknown", path=path)
    record_escalation_gap(question="问题B", l1_reason="intent_unknown", path=path)
    assert len(_rows(path)) == 2


def test_fail_open_on_unwritable_path():
    # 目录不可写 → 返回 False，不抛异常
    bad = "/proc/definitely-not-writable/gaps.jsonl"
    assert record_escalation_gap(question="q", l1_reason="l1_no_executor", path=bad) is False


def test_env_switch_off(tmp_path, monkeypatch):
    path = tmp_path / "gaps.jsonl"
    monkeypatch.setenv("L1_SUGGEST_GAP_ENABLED", "0")
    assert record_escalation_gap(question="q", l1_reason="l1_no_executor", path=path) is False
    assert not path.exists()


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
