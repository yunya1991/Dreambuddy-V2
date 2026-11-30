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


def test_event_listing_executor_gets_hooks(monkeypatch):
    """新闻检索等直返执行器也要有追问挂载（否则第二波缺钩子）。"""
    lrs._SUGGEST_REQ.update({"asked": [], "session_id": "t-hooks"})
    monkeypatch.setitem(
        lrs.EXECUTORS,
        "event_listing",
        lambda msg: {
            "success": True,
            "intent": "event_listing",
            "handled": True,
            "answer": "近 24 小时检索到 6 条相关新闻",
            "data": {"items": []},
        },
    )
    result = lrs._run_executor("event_listing", "比特币最近 24 小时新闻")
    assert result.get("hooks") or result.get("suggestions")
    assert "您还可以继续问" in result["answer"]


def test_existing_hooks_not_duplicated(monkeypatch):
    lrs._SUGGEST_REQ.update({"asked": [], "session_id": "t-hooks2"})
    fake = {
        "success": True,
        "intent": "price_query",
        "handled": True,
        "answer": "答案",
        "hooks": [{"label": "x"}],
        "data": {"suggestions": [{"intent": "price_query"}]},
    }
    monkeypatch.setitem(lrs.EXECUTORS, "price_query", lambda msg: dict(fake))
    result = lrs._run_executor("price_query", "比特币价格")
    assert result["answer"] == "答案"
    assert result["hooks"] == [{"label": "x"}]


def test_stock_ranking_intent_mapping():
    for q in ("美股龙头排名", "龙头排名", "美股排名"):
        assert lrs.detect_intent_regex(q) == "stock_ranking", q
    assert "stock_ranking" in lrs.EXECUTORS


def test_calendar_answer_does_not_fall_back_to_crypto(monkeypatch):
    """经济日历是宏观题材：无市场实体时按宏观联想，不要推比特币。"""
    lrs._SUGGEST_REQ.update({"asked": [], "session_id": "t-cal"})
    monkeypatch.setitem(
        lrs.EXECUTORS,
        "calendar_event",
        lambda msg: {
            "success": True,
            "intent": "calendar_event",
            "handled": True,
            "answer": "下一次经济数据事件：2026-12-04 21:30",
            "data": None,
        },
    )
    result = lrs._run_executor("calendar_event", "美国经济日历")
    chips = result.get("suggestions") or []
    assert chips
    labels = " ".join(str(c.get("label")) for c in chips)
    assert "比特币" not in labels and "以太坊" not in labels
    assert "CPI" in labels


def test_technical_chart_maps_to_technical_analysis():
    for q in ("比特币日线技术图表", "ETH 走势图", "BTC 技术图表"):
        assert lrs.detect_intent_regex(q) == "technical_analysis", q


def test_data_intents_bypass_recall_gate_and_get_hooks():
    """基本面/数据研究：云端无认知召回时也要 L1 直答并带追问。"""
    for q, expect in (
        ("比特币基本面估值", "fundamental_valuation"),
        ("宏观数据研究", "data_query"),
    ):
        proc = subprocess.run(
            [sys.executable, "l1_route_signal.py", json.dumps({"message": q})],
            cwd=_SCRIPTS,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert proc.returncode == 0, proc.stderr[-300:]
        data = json.loads(proc.stdout)
        assert data["intent"] == expect, (q, data.get("intent"))
        assert data["handled"] is True, (q, data.get("route_signal"))
        suggestions = (data.get("data") or {}).get("suggestions") or data.get("suggestions") or []
        assert suggestions, (q, "缺少结构化 suggestions（只剩文本兜底）")


def test_route_deterministic_propagates_result_suggestions(monkeypatch):
    """执行器把 suggestions 挂 result 顶层时必须上抛（data 为 None 场景）。"""
    monkeypatch.setitem(
        lrs.EXECUTORS,
        "data_query",
        lambda msg: {
            "success": True,
            "answer": "A",
            "data": None,
            "suggestions": [{"intent": "price_query", "entity": "BTC"}],
        },
    )
    out = lrs._route_deterministic("data_query", "宏观数据研究")
    assert out["handled"] is True
    assert out["suggestions"] == [{"intent": "price_query", "entity": "BTC"}]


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
