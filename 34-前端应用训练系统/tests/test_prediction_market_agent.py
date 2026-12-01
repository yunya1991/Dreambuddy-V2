# -*- coding: utf-8 -*-
"""预测市场 Agent L1：只读路由、19 事实回答、热点联想 FAIL-OPEN。"""

from __future__ import annotations

import json
import os
import sys

import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
_SCRIPTS = os.path.join(_ROOT, "3.1-FRONTEND", "scripts")
_L1AGG = os.path.join(_ROOT, "54-L1架构能力聚合层")
_DAL = os.path.join(_ROOT, "19-数据访问层")
for _path in (_SCRIPTS, _L1AGG, _DAL):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import data_query_executor as dqe  # noqa: E402
import l1_route_signal as lrs  # noqa: E402


@pytest.mark.parametrize(
    "message,expected",
    [
        ("预测市场热榜前 10", "prediction_market_hotlist"),
        ("Polymarket 上 BTC 相关市场怎么定价", "prediction_market_search"),
        ("Kalshi 对下次 Fed 降息的隐含概率", "prediction_market_search"),
        ("预测市场详情 polymarket:btc-up", "prediction_market_detail"),
        ("查看 polymarket:btc-up:yes 的历史概率", "prediction_market_history"),
    ],
)
def test_prediction_market_regex_routes(message, expected):
    assert lrs.detect_intent_regex(message) == expected


def test_pure_price_and_technical_queries_do_not_become_prediction_markets():
    assert lrs.detect_intent_regex("BTC 现在多少钱") == "price_query"
    assert lrs.detect_intent_regex("BTC 的 RSI 是多少") == "technical_indicator"


@pytest.mark.parametrize("strategy", ["S0", "S1"])
def test_prediction_query_precedes_analysis_gate(monkeypatch, strategy):
    monkeypatch.setenv("L1_ROUTING_STRATEGY", strategy)
    monkeypatch.setattr(lrs, "_attach_executor_hooks", lambda result, *a, **k: result)
    monkeypatch.setattr(lrs, "_settle", lambda *a, **k: False)
    monkeypatch.setitem(
        lrs.EXECUTORS,
        "prediction_market_search",
        lambda message: {
            "success": True,
            "answer": "19 fixture answer",
            "data": {"items": [{"implied_probability": 0.62}]},
        },
    )

    result = lrs._route_query_impl(
        "Kalshi 对下次 Fed 降息的隐含概率", intent="prediction_market_search"
    )

    assert result["handled"] is True
    assert result["intent"] == "prediction_market_search"
    assert result["data"]["items"][0]["implied_probability"] == 0.62
    assert result["route_signal"]["decision"] == "L1_DIRECT"


def test_prediction_market_trading_is_explicitly_refused():
    result = lrs._route_query_impl("替我在 Polymarket 买 100 美元 YES")

    assert result["handled"] is True
    assert result["route_signal"]["decision"] == "L1_DIRECT"
    assert "不支持" in result["answer"]
    assert result["data"] is None


def test_four_readonly_l2_capabilities_share_l1_intents():
    path = os.path.join(_ROOT, "3.1-FRONTEND", "src", "lib", "agent", "capability-registry.json")
    with open(path, encoding="utf-8") as fh:
        capabilities = json.load(fh)["capabilities"]
    expected = {
        "prediction_market.hotlist": "prediction_market_hotlist",
        "prediction_market.search": "prediction_market_search",
        "prediction_market.detail": "prediction_market_detail",
        "prediction_market.history": "prediction_market_history",
    }
    for capability_id, intent in expected.items():
        capability = next(item for item in capabilities if item["id"] == capability_id)
        assert capability["entry"] == {"kind": "l1_query", "intent_hint": intent}
        assert capability["readonly"] is True
        assert capability["l2_allowed"] is True
        assert capability["enabled"] is True


class _Envelope:
    def __init__(self, payload):
        self.payload = payload

    def to_dict(self):
        return self.payload


class _QueryService:
    def __init__(self):
        self.hotlist_query = None
        self.search_query = None
        self.detail_uid = None
        self.history_query = None

    def hotlist(self, query):
        self.hotlist_query = query
        return _Envelope({"items": [self._item()], "as_of": "2026-12-01T12:00:00Z"})

    def search(self, query):
        self.search_query = query
        return _Envelope({"items": [self._item()], "as_of": "2026-12-01T12:00:00Z"})

    def detail(self, market_uid, *, as_of=None):
        self.detail_uid = market_uid
        return _Envelope(
            {
                "market_uid": market_uid,
                "venue": "polymarket",
                "question": "Will BTC go up?",
                "rules_text": "Deterministic fixture rules",
                "source_url": "https://polymarket.com/event/btc-up",
                "outcomes": [],
            }
        )

    def history(self, query):
        self.history_query = query
        return _Envelope(
            {
                "outcome_uid": query.outcome_uid,
                "interval": query.interval,
                "points": [{"source_ts": "2026-12-01T12:00:00Z", "mid": 0.62}],
                "quality_flags": [],
            }
        )

    @staticmethod
    def _item():
        return {
            "market_uid": "polymarket:btc-up",
            "outcome_uid": "polymarket:btc-up:yes",
            "venue": "polymarket",
            "market_question": "Will BTC go up?",
            "outcome_label": "Yes",
            "implied_probability": 0.62,
            "bid": 0.61,
            "ask": 0.63,
            "quote_ts": "2026-12-01T12:00:00Z",
            "quality_flags": [],
            "source_url": "https://polymarket.com/event/btc-up",
        }


@pytest.fixture
def query_service(monkeypatch):
    service = _QueryService()
    monkeypatch.setattr(dqe, "_get_prediction_market_service", lambda: service)
    return service


def test_hotlist_executor_uses_19_and_parses_limit(query_service):
    result = dqe.exec_prediction_market_hotlist("预测市场热榜前 10")

    assert query_service.hotlist_query.limit == 10
    assert result["data"]["items"][0]["implied_probability"] == 0.62
    assert "未校准" in result["answer"]
    assert "62.00%" in result["answer"]


def test_search_executor_uses_venue_and_symbol_filters(query_service):
    result = dqe.exec_prediction_market_search("Polymarket 上 BTC 相关市场怎么定价")

    assert query_service.search_query.venues == ("polymarket",)
    assert query_service.search_query.symbol == "BTC"
    assert result["data"]["items"][0]["source_url"].startswith("https://polymarket.com/")
    assert "未校准" in result["answer"]


def test_detail_and_history_executors_use_explicit_ids(query_service):
    detail = dqe.exec_prediction_market_detail("预测市场详情 polymarket:btc-up")
    history = dqe.exec_prediction_market_history("查看 polymarket:btc-up:yes 的历史概率")

    assert query_service.detail_uid == "polymarket:btc-up"
    assert detail["data"]["rules_text"] == "Deterministic fixture rules"
    assert "Deterministic fixture rules" in detail["answer"]
    assert query_service.history_query.outcome_uid == "polymarket:btc-up:yes"
    assert history["data"]["points"][0]["mid"] == 0.62


def test_agent_prediction_service_uses_dal_db_path(monkeypatch):
    """Agent 执行器与面板共用 19 主库，不依赖前端进程默认 ./data。"""
    import dreambuddy_dal

    captured = {}

    def _capture(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(dreambuddy_dal, "get_prediction_market_query_service", _capture)
    dqe._get_prediction_market_service()

    assert captured["db_path"] == dqe._DAL_DB_PATH


def test_history_executor_falls_back_to_real_hourly_candles_when_raw_is_empty(monkeypatch):
    class HistoryService(_QueryService):
        def __init__(self):
            super().__init__()
            self.history_queries = []

        def history(self, query):
            self.history_queries.append(query)
            points = (
                []
                if query.interval == "raw"
                else [{"source_ts": "2026-12-01T12:00:00Z", "close": 0.61}]
            )
            return _Envelope(
                {
                    "outcome_uid": query.outcome_uid,
                    "interval": query.interval,
                    "points": points,
                    "quality_flags": [],
                }
            )

    service = HistoryService()
    monkeypatch.setattr(dqe, "_get_prediction_market_service", lambda: service)

    result = dqe.exec_prediction_market_history("查看 polymarket:btc-up:yes 的历史概率")

    assert [query.interval for query in service.history_queries] == ["raw", "1h"]
    assert result["data"]["requested_interval"] == "raw"
    assert result["data"]["fallback_interval"] == "1h"
    assert result["data"]["points"][0]["close"] == 0.61
    assert "61.00%" in result["answer"]


def test_association_failure_preserves_original_answer(monkeypatch):
    class BrokenProvider:
        def associate(self, **kwargs):
            raise RuntimeError("19 unavailable")

    monkeypatch.setattr(dqe, "_get_prediction_market_provider", lambda: BrokenProvider())
    original = {"success": True, "answer": "原热点回答", "data": {"items": []}}

    result = dqe._attach_prediction_market_association(
        dict(original), "BTC 最近有什么热点", "event_listing"
    )

    assert result == original


def test_association_adds_structured_items_only_for_event_context(monkeypatch):
    class Provider:
        def __init__(self):
            self.calls = []

        def associate(self, **kwargs):
            self.calls.append(kwargs)
            return [_QueryService._item()]

    provider = Provider()
    monkeypatch.setattr(dqe, "_get_prediction_market_provider", lambda: provider)
    result = dqe._attach_prediction_market_association(
        {"success": True, "answer": "原热点回答", "data": {}},
        "BTC 最近有什么热点",
        "event_listing",
    )

    assert result["related_prediction_markets"][0]["implied_probability"] == 0.62
    assert result["data"]["related_prediction_markets"] == result["related_prediction_markets"]
    assert "相关预测市场" in result["answer"]
    assert "62.00%" in result["answer"]

    pure_price = {"success": True, "answer": "价格回答", "data": {}}
    assert (
        dqe._attach_prediction_market_association(pure_price, "BTC 现在多少钱", "price_query")
        == pure_price
    )
    assert len(provider.calls) == 1
