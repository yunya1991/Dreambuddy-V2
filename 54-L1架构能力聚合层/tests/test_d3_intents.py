# -*- coding: utf-8 -*-
"""SPEC-54e §五 P2：escalation 缺口 → D3 意图候选聚类测试。"""

from __future__ import annotations

import json
import os
import sys

_MODULE_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
if _MODULE_ROOT not in sys.path:
    sys.path.insert(0, _MODULE_ROOT)

from l1agg.d3_intents import (  # noqa: E402
    cluster_gaps,
    run,
    write_intent_candidates,
)


def _gap(question, intent, reason, count=1, status="open", gap_id=None):
    return {
        "gap_id": gap_id or f"gap:{question}",
        "gap_type": "missing_capability",
        "question": question,
        "intent_guess": intent,
        "l1_reason": reason,
        "status": status,
        "count": count,
    }


def test_cluster_same_key_sums_count_and_samples():
    rows = [
        _gap("问题A", "portfolio_rebalance", "l1_no_executor", count=2),
        _gap("问题B", "portfolio_rebalance", "l1_no_executor", count=1),
    ]
    out = cluster_gaps(rows, min_count=2)
    assert len(out) == 1
    cand = out[0]
    assert cand["count"] == 3
    assert cand["sample_questions"] == ["问题A", "问题B"]
    assert cand["promote"] is True and cand["status"] == "ready_for_d3"


def test_cluster_distinct_keys_and_min_count():
    rows = [
        _gap("A", "x_intent", "l1_no_executor", count=2),
        _gap("B", "y_intent", "intent_unknown", count=1),
    ]
    out = cluster_gaps(rows, min_count=2)
    assert len(out) == 1  # B 低于 min_count 被过滤
    assert out[0]["intent_guess"] == "x_intent"


def test_cluster_ignores_non_open_and_is_deterministic():
    rows = [
        _gap("A", "x", "r", count=2),
        _gap("B", "x", "r", count=2),
        _gap("C", "x", "r", count=9, status="closed"),
    ]
    first = cluster_gaps(rows)
    second = cluster_gaps(list(reversed(rows)))
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert first[0]["count"] == 4  # closed 不计入


def test_generic_intent_bucketed_by_keywords():
    rows = [
        _gap("帮我做个组合再平衡", "unsupported_query", "l1_no_executor", count=2),
        _gap("组合怎么再平衡", "unsupported_query", "l1_no_executor", count=2),
        _gap("期权波动率怎么看", "unsupported_query", "l1_no_executor", count=2),
        _gap("随便问问", "unsupported_query", "l1_no_executor", count=2),
    ]
    out = cluster_gaps(rows, min_count=2)
    by_kw = {row["keywords"]: row["count"] for row in out}
    assert by_kw["再平衡+组合"] == 4
    assert by_kw["期权+波动率"] == 2
    assert by_kw["other"] == 2
    ids = [row["candidate_id"] for row in out]
    assert len(set(ids)) == len(ids)


def test_non_generic_intent_keeps_single_bucket():
    rows = [
        _gap("A", "portfolio_rebalance", "l1_no_executor", count=3),
        _gap("B", "portfolio_rebalance", "l1_no_executor", count=1),
    ]
    out = cluster_gaps(rows, min_count=2)
    assert len(out) == 1
    assert out[0]["keywords"] == ""
    assert out[0]["count"] == 4


def test_generic_gap_without_question_is_skipped():
    rows = [
        _gap("", "unsupported_query", "unknown", count=37),
        _gap("帮我做个组合再平衡", "unsupported_query", "unknown", count=2),
    ]
    out = cluster_gaps(rows, min_count=2)
    assert len(out) == 1
    assert out[0]["keywords"] == "再平衡+组合"
    assert out[0]["count"] == 2


def test_write_candidates_and_run(tmp_path):
    gaps = tmp_path / "gaps.jsonl"
    cands = tmp_path / "intent_candidates.jsonl"
    rows = [
        _gap("A", "portfolio_rebalance", "l1_no_executor", count=3),
    ]
    gaps.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )
    produced = run(gaps_path=gaps, candidates_path=cands, min_count=2, promote_at=3)
    assert len(produced) == 1
    written = [
        json.loads(line) for line in cands.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert written[0]["candidate_id"].startswith("ic:")
    assert written[0]["promote"] is True


def test_write_fail_open_on_unwritable_path():
    ok = write_intent_candidates(
        [{"candidate_id": "ic:1", "count": 2}],
        path="/proc/definitely-not-writable/intent_candidates.jsonl",
    )
    assert ok is False
