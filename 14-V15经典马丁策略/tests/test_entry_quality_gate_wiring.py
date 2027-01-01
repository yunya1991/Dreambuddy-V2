"""初始开仓数据质量门禁与阻断告警接线测试。"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "core", _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import martin_risk_evaluator as evaluator  # noqa: E402
import okx_market_data as omd  # noqa: E402
import v15_trader as trader  # noqa: E402


@pytest.fixture
def entry_config(monkeypatch):
    config = {
        "V15_RISK_EVALUATOR_MODE": "enforce",
        "V15_LAYER_PROFILE": "normalized",
        "V15_ASSET_CLASS_OVERRIDES": "PANW:us_stock",
        "V15_CYCLE_PROVIDER_CLASSES": "",
        "V15_BUDGET_TIER_MODE": "static",
        "V15_BUDGET_TIER_DEFAULT": "neutral",
        "V15_RISK_UNKNOWN_POLICY": "defensive",
        "V15_RISK_ERROR_POLICY": "defensive",
        "V15_RISK_DATA_QUALITY_BLOCK": "true",
    }
    monkeypatch.setattr(trader, "get_config", lambda key, default=None: config.get(key, default))
    monkeypatch.setattr(trader, "get_config_float", lambda key, default=0.0: default)
    monkeypatch.setattr(trader, "_load_cycle_assessment_payload", lambda: None)
    return config


def test_block_alert_dedupes_by_coin_reason_and_day(monkeypatch):
    sent = []

    def fake_alert(*a, **k):
        sent.append((a, k))
        return "msg-id"

    monkeypatch.setattr(trader, "_feishu_alert_v15", fake_alert)
    trader._RISK_BLOCK_ALERTED_FINGERPRINTS.clear()

    decision = {
        "allowed": False,
        "mode": "enforce",
        "gate_source": "data_quality",
        "reason_codes": ["INSUFFICIENT_HISTORY"],
        "data_quality_reason_codes": ["INSUFFICIENT_HISTORY"],
        "anchor_status": "insufficient_history",
        "data_quality": "short_window",
        "range_position_120d": None,
        "range_source": "unavailable",
    }

    first = trader.notify_risk_entry_blocked("PANW", decision, {"symbol": "PANW"}, "us_stock")
    second = trader.notify_risk_entry_blocked("PANW", decision, {"symbol": "PANW"}, "us_stock")

    assert first is True
    assert second is False
    assert len(sent) == 1
    args = sent[0][0]
    assert args[0] == "risk"
    assert args[1] in {"warning", "error"}
    assert "PANW" in args[2]


def test_alert_fingerprint_uses_actual_gate_source_reason():
    quality_decision = {
        "gate_source": "data_quality",
        "reason_codes": ["ANCHOR_LEG_NOT_QUALIFIED"],
        "data_quality_reason_codes": ["ANCHOR_LEG_NOT_QUALIFIED"],
    }
    budget_decision = {
        "gate_source": "class_budget",
        "reason_codes": ["CLASS_BUDGET_EXHAUSTED"],
        "data_quality_reason_codes": ["ANCHOR_LEG_NOT_QUALIFIED"],
    }

    qf = trader._risk_block_fingerprint("PANW", quality_decision)
    bf = trader._risk_block_fingerprint("PANW", budget_decision)

    assert qf.split("|")[1] == "ANCHOR_LEG_NOT_QUALIFIED"
    assert bf.split("|")[1] == "CLASS_BUDGET_EXHAUSTED"
    assert qf != bf


def test_failed_alert_is_not_deduped_before_delivery(monkeypatch):
    calls = []

    def flaky_alert(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("feishu unavailable")
        return "msg-id"

    monkeypatch.setattr(trader, "_feishu_alert_v15", flaky_alert)
    trader._RISK_BLOCK_ALERTED_FINGERPRINTS.clear()
    decision = {
        "allowed": False,
        "mode": "enforce",
        "gate_source": "data_quality",
        "reason_codes": ["ANCHOR_LEG_NOT_QUALIFIED"],
        "data_quality_reason_codes": ["ANCHOR_LEG_NOT_QUALIFIED"],
    }

    assert trader.notify_risk_entry_blocked("PANW", decision, {}, "us_stock") is False
    assert trader.notify_risk_entry_blocked("PANW", decision, {}, "us_stock") is True
    assert len(calls) == 2


def test_unsuccessful_alert_delivery_is_not_deduped(monkeypatch):
    calls = []
    monkeypatch.setattr(
        trader,
        "_feishu_alert_v15",
        lambda *a, **k: (calls.append(a), False)[1],
    )
    trader._RISK_BLOCK_ALERTED_FINGERPRINTS.clear()
    decision = {
        "allowed": False,
        "mode": "enforce",
        "gate_source": "data_quality",
        "reason_codes": ["ANCHOR_LEG_NOT_QUALIFIED"],
        "data_quality_reason_codes": ["ANCHOR_LEG_NOT_QUALIFIED"],
    }

    assert trader.notify_risk_entry_blocked("PANW", decision, {}, "us_stock") is False
    assert trader.notify_risk_entry_blocked("PANW", decision, {}, "us_stock") is False
    assert len(calls) == 2


def test_shadow_would_block_does_not_send_alert(monkeypatch):
    sent = []
    monkeypatch.setattr(trader, "_feishu_alert_v15", lambda *a, **k: sent.append(a))
    trader._RISK_BLOCK_ALERTED_FINGERPRINTS.clear()

    decision = {
        "allowed": True,
        "mode": "shadow",
        "reason_codes": ["ANCHOR_LEG_NOT_QUALIFIED"],
        "would_block_reason_codes": ["ANCHOR_LEG_NOT_QUALIFIED"],
    }
    result = trader.notify_risk_entry_blocked("PANW", decision, {}, "us_stock")
    assert result is False
    assert sent == []


def test_entry_context_fetches_index_bundle_and_blocks_short_history(entry_config, monkeypatch):
    bundle_calls = []

    def fake_bundle(coin, **kwargs):
        bundle_calls.append((coin, kwargs))
        return {
            "index_daily_candles": [],
            "index_weekly_candles": [],
            "index_fetch_attempted": True,
        }

    monkeypatch.setattr(omd, "fetch_risk_index_candle_bundle", fake_bundle)

    ctx = trader._build_entry_risk_context(
        "PANW",
        "LONG",
        {"klines_1d": [], "klines_1w": [], "current_price": 510.0},
        {},
        client=None,
    )

    assert len(bundle_calls) == 1
    assert bundle_calls[0][0] == "PANW"
    decision = ctx["decision"]
    assert decision["allowed"] is False
    assert decision["quality_gate_enabled"] is True
    assert "INSUFFICIENT_HISTORY" in decision["reason_codes"]
    assert decision["anchor_status"] in {"insufficient_history", "invalid"}


def test_all_initial_entry_hard_block_paths_have_alert_hook():
    source_path = _ROOT / "core" / "v15_trader.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "notify_risk_entry_blocked"
    ]
    # legacy 风控引擎、风险/质量策略、class budget/资金分配、资金预检。
    assert len(calls) >= 4


def test_alert_extra_details_are_forwarded(monkeypatch):
    sent = []
    monkeypatch.setattr(
        trader,
        "_feishu_alert_v15",
        lambda *a, **k: (sent.append((a, k)), "msg-id")[1],
    )
    trader._RISK_BLOCK_ALERTED_FINGERPRINTS.clear()
    decision = {
        "allowed": False,
        "mode": "enforce",
        "gate_source": "class_budget",
        "reason_codes": ["CLASS_BUDGET_EXHAUSTED"],
    }

    assert trader.notify_risk_entry_blocked(
        "ETH",
        decision,
        {"anchor_status": "qualified"},
        "crypto",
        extra_details={"class_budget_remaining_usd": 0.0, "allocation_reason": "exhausted"},
    )

    details = sent[0][1]["details"] if "details" in sent[0][1] else sent[0][0][3]
    assert details["gate_source"] == "class_budget"
    assert details["class_budget_remaining_usd"] == 0.0
    assert details["allocation_reason"] == "exhausted"


def test_entry_blocks_api_contract_passes_state_mapping_through():
    api_source = (_ROOT / "lib" / "v15_api_server.py").read_text(encoding="utf-8")
    assert 'entry_blocks = v15_state.get("entry_blocks", {}) or {}' in api_source
    assert '"entry_blocks": entry_blocks' in api_source


def test_addon_execution_does_not_call_initial_entry_quality_gate():
    source_path = Path(trader.__file__)
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    addon_fn = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "execute_addon"
    )
    called = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_build_entry_risk_context"
        for node in ast.walk(addon_fn)
    )
    assert called is False


def test_context_exception_fails_closed_in_enforce(entry_config, monkeypatch):
    monkeypatch.setattr(
        omd,
        "fetch_risk_index_candle_bundle",
        lambda *a, **k: {
            "index_daily_candles": None,
            "index_weekly_candles": None,
            "index_fetch_attempted": False,
        },
    )

    def boom(*args, **kwargs):
        raise RuntimeError("evaluator boom")

    monkeypatch.setattr(evaluator, "evaluate_risk_bundle", boom)

    ctx = trader._build_entry_risk_context(
        "PANW",
        "LONG",
        {"klines_1d": [{"t": 1}], "klines_1w": [], "current_price": 510.0},
        {},
        client=None,
    )

    decision = ctx["decision"]
    assert decision["allowed"] is False
    assert decision["gate_source"] == "risk_context_error"
    assert "RISK_CONTEXT_INIT_ERROR" in decision["reason_codes"]
    assert decision["quality_gate_enabled"] is True
