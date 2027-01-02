"""V15 HTTP API 风险上下文与技术信号口径测试。"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
for _p in (_ROOT, _ROOT / "lib", _ROOT / "core"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import risk_doctor  # noqa: E402
import v15_api_server as api  # noqa: E402


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), api.V15APIHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _get(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_risk_context_endpoint_returns_payload(server, monkeypatch):
    def fake_context(coin):
        return {
            "coin": coin,
            "asset_class": "crypto",
            "policy_decision": {"allowed": True},
            "cycle_assessment": {"status": "unavailable"},
        }

    monkeypatch.setattr(risk_doctor, "get_risk_context", fake_context)

    status, payload = _get(server, "/api/v15-ct/risk-context?coin=ETH")
    assert status == 200
    assert payload["schema"] == "v15_risk_context.v1"
    assert payload["coin"] == "ETH"
    assert payload["policy_decision"]["allowed"] is True


def test_risk_context_endpoint_maps_scope_error_to_400(server, monkeypatch):
    def raise_scope(coin):
        raise ValueError(f"COIN_NOT_IN_SCOPE: {coin}")

    monkeypatch.setattr(risk_doctor, "get_risk_context", raise_scope)

    try:
        _get(server, "/api/v15-ct/risk-context?coin=DOGE")
    except urllib.error.HTTPError as exc:
        assert exc.code == 400
        body = json.loads(exc.read().decode("utf-8"))
        assert "COIN_NOT_IN_SCOPE" in body["error"]
    else:
        raise AssertionError("expected HTTP 400")


def test_decision_endpoint_marked_signal_only(server, monkeypatch):
    monkeypatch.setattr(
        api,
        "v15_decision",
        lambda *_a, **_k: {
            "action": "WAIT",
            "confidence": 30,
            "reasons": [],
        },
    )
    monkeypatch.setattr(
        api,
        "get_coin_strategy_params",
        lambda *_a, **_k: {"stop_loss": {}, "vol_params": {}},
    )

    status, payload = _get(server, "/api/v15-ct/decision?coin=BTC")
    assert status == 200
    assert payload["risk_layer_included"] is False
    assert payload["decision_scope"] == "technical_signal_only"
    assert payload["risk_layer_endpoint"].startswith("/api/v15-ct/risk-context")


def test_v15_api_server_uses_threaded_http_server():
    spec = importlib.util.spec_from_file_location("v15_run_entry_for_test", _ROOT / "run.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    httpd = module.create_v15_api_server(0)
    try:
        assert isinstance(httpd, api.ThreadedHTTPServer)
    finally:
        httpd.server_close()
