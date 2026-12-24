"""llm_client 单测：provider 解析、降级语义、超时与空回复。"""

from __future__ import annotations

import pytest
from event_driven.llm_client import LLMClient, is_available, resolve_provider

_KEYS = (
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "OLLAMA_MODEL",
    "DEEPSEEK_BASE_URL",
    "DREAMBUDDY_LLM_DISABLE",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)


def test_unavailable_without_key() -> None:
    assert resolve_provider() is None
    assert is_available() is False
    result = LLMClient().complete("sys", "user")
    assert result["ok"] is False
    assert result["reason"] == "llm_unavailable"
    assert result["provider"] is None


def test_disabled_env_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setenv("DREAMBUDDY_LLM_DISABLE", "1")
    assert resolve_provider() is None
    assert LLMClient().complete("s", "u")["reason"] == "llm_unavailable"


def test_provider_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
    provider = resolve_provider()
    assert provider is not None
    assert provider["name"] == "deepseek"
    assert provider["base_url"] == "https://api.deepseek.com/v1"


def test_ollama_requires_explicit_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "")
    assert resolve_provider() is None
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:3b")
    provider = resolve_provider()
    assert provider is not None
    assert provider["name"] == "ollama"
    assert provider["model"] == "qwen2.5:3b"


def test_transport_success() -> None:
    calls: list[tuple[str, dict]] = []

    def transport(url: str, headers: dict, payload: dict, timeout: float) -> dict:
        calls.append((url, payload))
        return {"choices": [{"message": {"content": "  结论  "}}]}

    client = LLMClient(
        provider={
            "name": "fake",
            "api_key": "k",
            "base_url": "http://fake/v1",
            "model": "m",
        },
        transport=transport,
    )
    result = client.complete("sys", "user")
    assert result["ok"] is True
    assert result["text"] == "结论"
    assert result["model"] == "m"
    assert calls[0][0] == "http://fake/v1/chat/completions"
    assert calls[0][1]["messages"][0]["role"] == "system"


def test_transport_timeout() -> None:
    def transport(url: str, headers: dict, payload: dict, timeout: float) -> dict:
        raise TimeoutError("slow")

    client = LLMClient(
        provider={"name": "fake", "api_key": "k", "base_url": "http://fake/v1", "model": "m"},
        transport=transport,
    )
    assert client.complete("s", "u")["reason"] == "llm_timeout"


def test_transport_empty_content() -> None:
    def transport(url: str, headers: dict, payload: dict, timeout: float) -> dict:
        return {"choices": [{"message": {"content": "   "}}]}

    client = LLMClient(
        provider={"name": "fake", "api_key": "k", "base_url": "http://fake/v1", "model": "m"},
        transport=transport,
    )
    assert client.complete("s", "u")["reason"] == "llm_empty"
