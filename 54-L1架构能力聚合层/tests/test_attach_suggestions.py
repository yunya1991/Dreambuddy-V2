# -*- coding: utf-8 -*-
"""SPEC-54e P0：执行器挂载联想推荐（_attach_hooks → suggestions，失败回退 4 钩子）。"""

from __future__ import annotations

import os
import sys
import time

import pytest

_MODULE_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_CORE_DIR = os.path.join(_MODULE_ROOT, "..", "34-前端应用训练系统", "core")
_FRONTEND_SCRIPTS = os.path.join(_MODULE_ROOT, "..", "3.1-FRONTEND", "scripts")
for _p in (_MODULE_ROOT, _CORE_DIR, _FRONTEND_SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import data_query_executor as dqe  # noqa: E402


def _result():
    return {
        "success": True,
        "answer": "ETH 趋势延续性强度：中等偏强。",
        "data": {"symbol": "ETH"},
    }


def test_subject_mode_returns_market_chips():
    """美股等非加密主题：实体必须来自龙头池/主题，不得出现 BTC/ETH。"""
    dqe._SUGGEST_CTX.update({"intent": "event_listing", "asked": (), "session_id": "t-sub"})
    result = dqe._attach_suggestions(_result(), "", subject="美股")
    assert result
    assert all(s["entity"] in {"NVDA", "AAPL", "MSFT", "美股"} for s in result)
    assert all("BTC" not in s["label"] and "ETH" not in s["label"] for s in result)


def _full_facts(symbol, derived):
    return {
        "price": {"resolved": True},
        "compare": {"resolved": True},
        "persistence": {"resolved": True},
        "news": {"mtime_ts": int(time.time()), "non_empty": True},
        "correlation": {"exists": True},
        "series": {"resolved": bool(derived.get("top_metric"))},
    }


@pytest.fixture(autouse=True)
def _reset_ctx():
    dqe.configure_suggestions(asked=[], session_id="", intent="", message="", enabled=None)
    yield
    dqe.configure_suggestions(asked=[], session_id="", intent="", message="", enabled=None)


def test_attach_hooks_produces_suggestions(monkeypatch):
    monkeypatch.setattr(dqe, "_availability_facts", _full_facts)
    dqe.configure_suggestions(
        enabled=True, intent="persistence_strength", asked=[], session_id="s1"
    )
    out = dqe._attach_hooks(_result(), "ETH")
    assert out["suggestions"], "应有确定性建议"
    assert out["data"]["suggestions"] == out["suggestions"]
    assert "您还可以继续问" in out["answer"]
    # 本轮意图/实体不得再被推荐
    assert not any(
        s["intent"] == "persistence_strength" and s["entity"] == "ETH" for s in out["suggestions"]
    )


def test_suggestion_fields_complete(monkeypatch):
    monkeypatch.setattr(dqe, "_availability_facts", _full_facts)
    dqe.configure_suggestions(enabled=True, intent="price_query", asked=[], session_id="s1")
    out = dqe._attach_hooks(_result(), "ETH")
    for s in out["suggestions"]:
        for key in ("id", "intent", "entity", "label", "query", "reason", "score", "availability"):
            assert key in s, f"缺字段 {key}"
        assert s["availability"] in ("ready", "stale")
        assert s["query"]


def test_fail_open_falls_back_to_hooks(monkeypatch):
    monkeypatch.setattr(dqe, "_availability_facts", _full_facts)

    def _boom(*args, **kwargs):
        raise RuntimeError("suggest exploded")

    monkeypatch.setattr(dqe, "_build_suggestions", _boom)
    dqe.configure_suggestions(enabled=True, intent="persistence_strength", asked=[])
    out = dqe._attach_hooks(_result(), "ETH")
    assert "suggestions" not in out
    assert out["hooks"], "异常时必须回退固定 4 钩子"
    assert "您还可以继续问" in out["answer"]


def test_switch_off_keeps_legacy_hooks(monkeypatch):
    monkeypatch.setattr(dqe, "_availability_facts", _full_facts)
    dqe.configure_suggestions(enabled=False, intent="persistence_strength", asked=[])
    out = dqe._attach_hooks(_result(), "ETH")
    assert "suggestions" not in out
    assert len(out["hooks"]) == 4


def test_suggest_scorer_env_linear(monkeypatch):
    monkeypatch.setattr(dqe, "_availability_facts", _full_facts)
    monkeypatch.setenv("SUGGEST_SCORER", "linear")
    dqe.configure_suggestions(enabled=True, intent="price_query", asked=[])
    out = dqe._attach_hooks(_result(), "ETH")
    assert out["suggestions"], "linear 模式也应产出建议"
    for s in out["suggestions"]:
        for key in ("id", "intent", "entity", "label", "query", "score"):
            assert key in s


# ---- 成对比较：peer 必须来自问句本身（币种别名表不含股票/指数/商品）----
@pytest.mark.parametrize(
    "message,exclude,expected",
    [
        ("对比NVDA和AAPL的涨跌幅", "NVDA", "AAPL"),
        ("对比黄金和标普500的涨跌幅", "XAU", "US500"),
        ("黄金和原油走势对比", "XAU", "CL"),
        ("对比苹果和微软涨跌幅", "AAPL", "MSFT"),
        # 口语简称：label 是完整名（纳斯达克综合），需靠 COMMON_ALIASES 命中
        ("纳指和BTC谁强", "BTC", "US100"),
    ],
)
def test_registry_peer_in_message(message, exclude, expected):
    assert dqe._registry_peer_in_message(message, exclude) == expected


def test_leader_compare_uses_named_peer(monkeypatch):
    captured = {}

    def _fake_gap(db_path, symbol, peer=None):
        captured["symbol"] = symbol
        captured["peer"] = peer
        return {"text": "ok"}

    monkeypatch.setattr(dqe, "_leader_gap", _fake_gap)
    monkeypatch.setattr(
        dqe,
        "_attach_hooks",
        lambda result, symbol, **kw: result,
    )
    out = dqe.exec_leader_compare("对比黄金和标普500的涨跌幅")
    assert captured == {"symbol": "XAU", "peer": "US500"}
    assert out["answer"] == "ok"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
