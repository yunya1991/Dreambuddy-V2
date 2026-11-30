# -*- coding: utf-8 -*-
"""SPEC-54e §4.8：L1 升级候选（escalate_l2）与缺口回流测试。"""

import json
import os
import subprocess
import sys

_SCRIPTS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "3.1-FRONTEND", "scripts")
)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import l1_route_signal as lrs  # noqa: E402

_MATRIX = (
    "l1_no_executor",
    "analysis_requires_l2",
    "compound_query",
    "intent_unknown",
    "recall_empty",
)


def test_unknown_result_single_escalation_per_matrix_reason():
    lrs._SUGGEST_REQ["message"] = "帮我做个组合再平衡"
    for reason in _MATRIX:
        result = lrs._unknown_result("t", "unknown", reason)
        assert len(result["suggestions"]) == 1
        chip = result["suggestions"][0]
        assert chip["kind"] == "escalate_l2"
        assert chip["l1_reason"] == reason
        assert chip["query"] == "帮我做个组合再平衡"
        assert chip["availability"] == "requires_model"


def test_unknown_result_no_escalation_for_other_reason():
    lrs._SUGGEST_REQ["message"] = "x"
    result = lrs._unknown_result("t", "price_query", "whatever")
    assert result["suggestions"] == []


def test_escalation_kill_switch(monkeypatch):
    """SPEC §八：ESCALATION_ENABLED=false 独立关闭升级推荐。"""
    monkeypatch.setenv("ESCALATION_ENABLED", "0")
    lrs._SUGGEST_REQ["message"] = "帮我做个组合再平衡"
    result = lrs._unknown_result("t", "unknown", "l1_no_executor")
    assert result["suggestions"] == []


def test_escalation_kill_switch_blocks_gap_write(tmp_path, monkeypatch):
    gaps = tmp_path / "gaps.jsonl"
    env = dict(
        os.environ,
        L1_SUGGEST_GAPS_PATH=str(gaps),
        L1_SUGGEST_GAP_ENABLED="1",
        ESCALATION_ENABLED="0",
    )
    payload = json.dumps({"message": "帮我做个组合再平衡", "intent": "unknown"})
    proc = subprocess.run(
        [sys.executable, "l1_route_signal.py", payload],
        cwd=_SCRIPTS,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0
    assert not gaps.exists(), "关闭升级推荐后不应写 gap"


def test_gap_written_by_main(tmp_path):
    gaps = tmp_path / "gaps.jsonl"
    env = dict(os.environ, L1_SUGGEST_GAPS_PATH=str(gaps), L1_SUGGEST_GAP_ENABLED="1")
    payload = json.dumps({"message": "帮我做个组合再平衡", "intent": "unknown"})
    proc = subprocess.run(
        [sys.executable, "l1_route_signal.py", payload],
        cwd=_SCRIPTS,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0
    rows = [
        json.loads(line) for line in gaps.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert rows, "未命中应写入 gap"
    row = rows[-1]
    for key in ("gap_id", "gap_type", "evidence", "expected_value", "status", "count"):
        assert key in row
    assert row["gap_type"] == "missing_capability"
    assert row["status"] == "open"
    assert row["source"] == "l1_suggest"


def test_gap_not_written_without_question(tmp_path):
    """仅传 intent 的内部调用不写缺口（避免空问题污染 D3 聚类）。"""
    gaps = tmp_path / "gaps.jsonl"
    env = dict(os.environ, L1_SUGGEST_GAPS_PATH=str(gaps), L1_SUGGEST_GAP_ENABLED="1")
    payload = json.dumps({"intent": "unknown"})
    proc = subprocess.run(
        [sys.executable, "l1_route_signal.py", payload],
        cwd=_SCRIPTS,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0
    assert not gaps.exists()


def test_suggestion_intents_are_executable():
    """AC4（静态面）：每条建议的 intent 都必须能命中 L1 执行器注册表。"""
    _module_root = os.path.abspath(os.path.join(_SCRIPTS, "..", "..", "54-L1架构能力聚合层"))
    if _module_root not in sys.path:
        sys.path.insert(0, _module_root)
    from l1agg.suggest import generate_candidates, rank_candidates

    availability = {
        "price": "ready",
        "compare": "ready",
        "correlation": "ready",
        "persistence": "ready",
        "news": "ready",
        "fundamental": "ready",
        "event": "ready",
        "series": "ready",
    }
    cands = generate_candidates(
        "ETH",
        current={"intent": "persistence_strength", "entity": "ETH"},
        derived={"top_metric": "恐惧贪婪指数"},
        availability=availability,
        peer="BTC",
        leader="BTC",
    )
    picked = rank_candidates(cands, current={"intent": "x", "entity": "NONE"}, asked=[], limit=3)
    assert picked
    executor_attrs = set(lrs._EXECUTOR_ATTRS)
    for item in picked:
        assert item["intent"] in executor_attrs, f"无执行器: {item['intent']}"
