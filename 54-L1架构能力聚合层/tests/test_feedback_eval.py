# -*- coding: utf-8 -*-
"""SPEC-54e：suggest_events 离线评估（CTR / NDCG@K）测试。"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

_EVAL_FILE = Path(__file__).resolve().parent / "eval" / "suggest_feedback_eval.py"
_spec = importlib.util.spec_from_file_location("suggest_feedback_eval", _EVAL_FILE)
assert _spec and _spec.loader
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

build_slates = _mod.build_slates
evaluate = _mod.evaluate
run = _mod.run
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


def _imp(message_id, rank, intent, entity="ETH"):
    return {
        "action": "impression",
        "message_id": message_id,
        "rank": rank,
        "intent": intent,
        "entity": entity,
    }


def _click(message_id, rank, intent, entity="ETH"):
    return {
        "action": "click",
        "message_id": message_id,
        "rank": rank,
        "intent": intent,
        "entity": entity,
    }


def test_build_slates_groups_and_sorts_by_rank():
    events = [
        _imp("m1", 3, "news"),
        _imp("m1", 1, "price_query"),
        _imp("m2", 1, "leader_compare"),
    ]
    impressions, clicks = build_slates(events)
    assert sorted(impressions) == ["m1", "m2"]
    assert [r["rank"] for r in impressions["m1"]] == [1, 3]
    assert clicks == {}


def test_ndcg_perfect_click_at_top():
    events = [
        _imp("m1", 1, "price_query"),
        _imp("m1", 2, "news"),
        _click("m1", 1, "price_query"),
    ]
    report = evaluate(events, k=3)
    assert report["ndcg_at_k"] == 1.0
    assert report["ctr"] == 0.5
    assert report["click_coverage"] == 1.0


def test_ndcg_penalises_low_rank_click():
    events = [
        _imp("m1", 1, "price_query"),
        _imp("m1", 2, "news"),
        _imp("m1", 3, "leader_compare"),
        _click("m1", 3, "leader_compare"),
    ]
    report = evaluate(events, k=3)
    assert 0 < report["ndcg_at_k"] < 1


def test_slate_without_click_excluded_from_ndcg():
    events = [
        _imp("m1", 1, "price_query"),
        _imp("m2", 1, "news"),
        _click("m2", 1, "news"),
    ]
    report = evaluate(events)
    assert report["slates"] == 2
    assert report["slates_with_click"] == 1
    assert report["ndcg_at_k"] == 1.0
    assert report["click_coverage"] == 0.5


def test_grouped_ctr_sorted_deterministically():
    events = [
        _imp("m1", 1, "news"),
        _imp("m1", 2, "price_query"),
        _click("m1", 1, "news"),
    ]
    report = evaluate(events)
    rows = report["by_intent_entity"]
    assert rows[0]["intent"] == "news" and rows[0]["ctr"] == 1.0
    assert rows[1]["intent"] == "price_query" and rows[1]["ctr"] == 0.0


def test_run_reads_file_and_empty_is_safe(tmp_path):
    path = tmp_path / "events.jsonl"
    assert run(path)["slates"] == 0
    path.write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in [_imp("m1", 1, "news")]) + "\n",
        encoding="utf-8",
    )
    report = run(path)
    assert report["slates"] == 1
    assert report["ndcg_at_k"] is None
