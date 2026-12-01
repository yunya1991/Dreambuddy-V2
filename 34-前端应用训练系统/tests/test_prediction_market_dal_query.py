# ruff: noqa: E402  (sys.path 必须先于 core/dreambuddy_dal 导入)
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DAL_ROOT = ROOT / "19-数据访问层"
if str(DAL_ROOT) not in sys.path:
    sys.path.insert(0, str(DAL_ROOT))

from core import dsh_frontend_bridge as bridge

from dreambuddy_dal.models.prediction_market import HotlistQuery

UTC = timezone.utc
AS_OF = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
COMMANDS = {
    "prediction_market_hotlist",
    "prediction_market_search",
    "prediction_market_detail",
    "prediction_market_history",
}


class _Payload:
    def __init__(self, **values):
        self.values = values

    def to_dict(self):
        return self.values


class _Service:
    def __init__(self):
        self.calls = []

    def hotlist(self, query):
        self.calls.append(("hotlist", query))
        return _Payload(
            items=[],
            as_of="2026-12-01T08:00:00Z",
            query_id="query-hotlist",
            source_status=[{"venue": "polymarket", "status": "ok"}],
            stale=False,
            last_success_at="2026-12-01T07:59:00Z",
            score_version="pm_heat_v1",
            schema_version="pm_v1",
        )

    def search(self, query):
        self.calls.append(("search", query))
        return _Payload(items=[], as_of="2026-12-01T08:00:00Z", query_id="query-search")

    def detail(self, market_uid, *, as_of=None):
        self.calls.append(("detail", market_uid, as_of))
        if market_uid == "missing":
            return None
        return _Payload(market_uid=market_uid, schema_version="pm_v1")

    def history(self, query):
        self.calls.append(("history", query))
        return _Payload(
            outcome_uid=query.outcome_uid,
            points=[],
            as_of="2026-12-01T08:00:00Z",
            schema_version="pm_v1",
        )


def _patch_service(monkeypatch, service=None):
    service = service or _Service()
    import dreambuddy_dal

    monkeypatch.setattr(
        dreambuddy_dal, "get_prediction_market_query_service", lambda **kwargs: service
    )
    return service


def test_bridge_pins_prediction_service_to_core_db(monkeypatch, tmp_path):
    """云端前端进程无 19-DAL .env：必须显式指向主库，而不是默认 ./data。"""
    import dreambuddy_dal

    db = tmp_path / "core.db"
    db.write_bytes(b"")
    monkeypatch.setenv("DREAMBUDDY_CORE_DB", str(db))
    captured = {}

    def _capture(**kwargs):
        captured.update(kwargs)
        return _Service()

    monkeypatch.setattr(dreambuddy_dal, "get_prediction_market_query_service", _capture)
    result = bridge._handle_dal_query({"command": "prediction_market_hotlist"})

    assert result["ok"] is True
    assert captured["db_path"] == str(db)


def test_four_commands_are_whitelisted_and_have_47_readonly_contracts():
    assert COMMANDS <= set(bridge.IN_PROCESS_HANDLERS["data.dal_query"]["tools"])
    registry = yaml.safe_load(
        (ROOT / "47-MCP管理系统/registry/inprocess_capabilities.yaml").read_text(encoding="utf-8")
    )
    shell = next(
        item for item in registry["shells"] if item["shell_id"] == "l0.dal-query.inprocess"
    )
    tools = {item["name"]: item for item in shell["tools"]}
    assert COMMANDS == set(tools)
    assert shell["transport"] == "in-process"
    assert shell["exposure"] == "in-process-only"
    for tool in tools.values():
        assert tool["read_write"] == "read"
        assert tool["requires_mandate"] is False
        assert tool["timeout_ms"] > 0
        assert "invalid_argument" in tool["error_codes"]


def test_hotlist_maps_typed_query_and_returns_complete_envelope(monkeypatch):
    service = _patch_service(monkeypatch)
    result = bridge._handle_dal_query(
        {
            "command": "prediction_market_hotlist",
            "venues": ["polymarket"],
            "topic": "crypto",
            "symbol": "BTC",
            "limit": 5,
            "group_by_market": False,
            "as_of": "2026-12-01T08:00:00Z",
        }
    )

    assert result["ok"] is True
    assert result["error_code"] is None
    assert result["data"]["query_id"] == "query-hotlist"
    assert result["meta"]["query_id"] == "query-hotlist"
    assert result["meta"]["as_of"] == "2026-12-01T08:00:00Z"
    assert result["meta"]["last_success_at"] == "2026-12-01T07:59:00Z"
    assert result["meta"]["source_status"] == [{"venue": "polymarket", "status": "ok"}]
    query = service.calls[0][1]
    assert isinstance(query, HotlistQuery)
    assert query.venues == ("polymarket",)
    assert query.topic == "crypto"
    assert query.symbol == "BTC"
    assert query.limit == 5
    assert query.group_by_market is False


def test_search_detail_and_history_use_public_query_service(monkeypatch):
    service = _patch_service(monkeypatch)
    common = {"as_of": "2026-12-01T08:00:00Z"}

    search = bridge._handle_dal_query(
        {
            "command": "prediction_market_search",
            "q": "BTC",
            "standard_event": "FOMC",
            "active_only": False,
            **common,
        }
    )
    detail = bridge._handle_dal_query(
        {"command": "prediction_market_detail", "market_uid": "polymarket:1", **common}
    )
    history = bridge._handle_dal_query(
        {
            "command": "prediction_market_history",
            "outcome_uid": "polymarket:1:yes",
            "start": "2026-11-30T08:00:00Z",
            "end": "2026-12-01T08:00:00Z",
            "interval": "1h",
            **common,
        }
    )

    assert search["ok"] and detail["ok"] and history["ok"]
    assert service.calls[0][0] == "search" and service.calls[0][1].q == "BTC"
    assert service.calls[0][1].standard_event == "FOMC"
    assert service.calls[0][1].active_only is False
    assert service.calls[1][:2] == ("detail", "polymarket:1")
    assert service.calls[1][2] == AS_OF
    assert service.calls[2][1].outcome_uid == "polymarket:1:yes"
    assert service.calls[2][1].interval == "1h"
    assert history["meta"]["schema_version"] == "pm_v1"


def test_invalid_argument_and_not_found_are_not_fake_empty_success(monkeypatch):
    _patch_service(monkeypatch)
    invalid = bridge._handle_dal_query({"command": "prediction_market_hotlist", "limit": 0})
    missing = bridge._handle_dal_query(
        {"command": "prediction_market_detail", "market_uid": "missing"}
    )

    assert invalid["ok"] is False and invalid["error_code"] == "invalid_argument"
    assert invalid["data"] is None
    assert missing["ok"] is False and missing["error_code"] == "not_found"
    assert missing["data"] is None


def test_call_handler_preserves_prediction_envelope_for_success_and_error(monkeypatch):
    success = {
        "ok": True,
        "data": {"items": [1]},
        "error_code": None,
        "meta": {"as_of": "2026-12-01T08:00:00Z", "stale": False},
    }
    monkeypatch.setattr(bridge, "call_tool", lambda **kwargs: success)
    assert bridge.call_handler("dal_query", {"command": "prediction_market_hotlist"}) == success

    failure = {
        "ok": False,
        "data": None,
        "error_code": "source_unavailable",
        "meta": {"degraded": True, "source_status": []},
    }
    monkeypatch.setattr(bridge, "call_tool", lambda **kwargs: failure)
    assert bridge.call_handler("dal_query", {"command": "prediction_market_detail"}) == failure


def test_legacy_call_handler_still_extracts_output(monkeypatch):
    monkeypatch.setattr(
        bridge,
        "call_tool",
        lambda **kwargs: {"ok": True, "data": {"value": 1}, "error_code": None, "meta": {}},
    )
    result = bridge.call_handler("dal_query", {"command": "market"})
    assert result == {"ok": True, "output": {"value": 1}, "data": {"value": 1}}
