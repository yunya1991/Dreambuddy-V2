"""llm_client 单测：provider 解析、降级语义、超时与空回复、本机 MLX 分支。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from event_driven.llm_client import (
    LLMClient,
    cached_mlx_model,
    is_available,
    local_mlx_model,
    resolve_provider,
)

_KEYS = (
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "OLLAMA_MODEL",
    "DREAMBUDDY_LLM_MLX_MODEL",
    "DREAMBUDDY_LLM_MLX_AUTO",
    "DREAMBUDDY_MLX_MODELS_DIR",
    "DEEPSEEK_BASE_URL",
    "DREAMBUDDY_LLM_DISABLE",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)
    # 隔离本机 HF 缓存：默认关自动探测，避免「恰好缓存了模型」污染用例
    monkeypatch.setenv("DREAMBUDDY_LLM_MLX_AUTO", "0")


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


def test_mlx_explicit_model_uses_local_generator(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DREAMBUDDY_LLM_MLX_MODEL", "mlx-community/Qwen3.5-4B-MLX-4bit")
    seen: dict[str, object] = {}

    def local(model: str, system: str, user: str, max_tokens: int, temperature: float) -> str:
        seen.update(model=model, system=system, max_tokens=max_tokens)
        return "  本地回答 [EV-ANALOG]  "

    provider = resolve_provider()
    assert provider is not None and provider["name"] == "mlx"
    result = LLMClient(local=local).complete("sys", "user")
    assert result["ok"] is True
    assert result["text"] == "本地回答 [EV-ANALOG]"
    assert result["provider"] == "mlx"
    assert seen["model"] == "mlx-community/Qwen3.5-4B-MLX-4bit"
    assert seen["max_tokens"] == 420


def test_mlx_local_failure_degrades() -> None:
    def local(model: str, system: str, user: str, max_tokens: int, temperature: float) -> str:
        raise RuntimeError("weights missing")

    client = LLMClient(
        provider={"name": "mlx", "api_key": "", "base_url": "", "model": "m"},
        local=local,
    )
    assert client.complete("s", "u")["reason"] == "llm_error:RuntimeError"


def test_cached_mlx_model_requires_complete_weights(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    model_id = "mlx-community/Qwen3.5-4B-MLX-4bit"
    snapshot = (
        tmp_path / ".cache" / "huggingface" / "hub" / "models--mlx-community--Qwen3.5-4B-MLX-4bit"
        "/snapshots" / "abc"
    )
    snapshot.mkdir(parents=True)
    (snapshot / "model.safetensors.index.json").write_text(
        json.dumps({"weight_map": {"a": "model-00001.safetensors"}}), encoding="utf-8"
    )
    assert cached_mlx_model(model_id) is None  # 只有 index，权重没下完

    (snapshot / "model-00001.safetensors").write_bytes(b"w")
    assert cached_mlx_model(model_id) == str(snapshot)

    monkeypatch.setenv("DREAMBUDDY_LLM_MLX_AUTO", "1")
    provider = resolve_provider()
    assert provider is not None and provider["name"] == "mlx"


def _write_safetensors(path: Path, *, truncate: bool) -> None:
    header = json.dumps({"w": {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}}).encode(
        "utf-8"
    )
    payload = b"\x00" * 8
    blob = len(header).to_bytes(8, "little") + header + payload
    path.write_bytes(blob[:-4] if truncate else blob)


def test_local_mlx_model_checks_head_declared_size(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DREAMBUDDY_MLX_MODELS_DIR", str(tmp_path))
    model_id = "mlx-community/Qwen3.5-4B-MLX-4bit"
    target = tmp_path / "Qwen3.5-4B-MLX-4bit"
    target.mkdir()
    (target / "config.json").write_text("{}", encoding="utf-8")
    _write_safetensors(target / "model.safetensors", truncate=True)
    assert local_mlx_model(model_id) is None  # curl 中断的半截权重不算可用

    _write_safetensors(target / "model.safetensors", truncate=False)
    assert local_mlx_model(model_id) == str(target)

    monkeypatch.setenv("DREAMBUDDY_LLM_MLX_AUTO", "1")
    provider = resolve_provider()
    assert provider is not None and provider["model"] == str(target)
