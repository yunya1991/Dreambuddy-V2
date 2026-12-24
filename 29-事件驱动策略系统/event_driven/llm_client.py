"""llm_client — 29 域薄 LLM 客户端（对话推理链路专用）。

只解决一件事：把 ``(system, user) → 文本`` 发出去。**不**做决策、**不**做证据校验
（那属于 ``reasoning_chain``），也**不**跨域 import 16 域 ``llm_bridge``（B-001）。

三条约定的降级语义：

* 没有任何可用 provider（无 key / 显式停用）→ ``{"ok": False, "reason": "llm_unavailable"}``；
* 超时 → ``llm_timeout``；HTTP 非 2xx → ``llm_http_<code>``；异常 → ``llm_error:<type>``；
* 空回复 → ``llm_empty``。

调用方永远拿到 dict，异常不外溢——上层据此回退到确定性证据摘要。

provider 顺序：DeepSeek → OpenAI → 本机 Ollama（可选，需显式给 ``OLLAMA_MODEL``）。
都在 OpenAI 兼容的 ``/chat/completions`` 协议下，换 provider 不改调用代码。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Mapping

__all__ = [
    "DEFAULT_TIMEOUT_S",
    "PROVIDERS",
    "LLMClient",
    "is_available",
    "resolve_provider",
]

DEFAULT_TIMEOUT_S = 45.0
_DISABLE_ENV = "DREAMBUDDY_LLM_DISABLE"

#: 环境变量约定：``*_API_KEY`` 存在即视为可用；``*_BASE_URL`` / ``*_MODEL`` 可覆盖默认。
PROVIDERS: tuple[dict[str, str], ...] = (
    {
        "name": "deepseek",
        "api_key": "DEEPSEEK_API_KEY",
        "base_url": "DEEPSEEK_BASE_URL",
        "model": "DEEPSEEK_MODEL",
        "default_base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
    },
    {
        "name": "openai",
        "api_key": "OPENAI_API_KEY",
        "base_url": "OPENAI_BASE_URL",
        "model": "OPENAI_MODEL",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
    },
    {
        # 本机 Ollama 只在显式给了模型名时启用：避免「装了 Ollama 但没模型」被误判为可用
        "name": "ollama",
        "api_key": "OLLAMA_MODEL",
        "base_url": "OLLAMA_BASE_URL",
        "model": "OLLAMA_MODEL",
        "default_base_url": "http://127.0.0.1:11434/v1",
        "default_model": "",
    },
)


def _env(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


def _disabled() -> bool:
    return _env(_DISABLE_ENV).lower() in {"1", "true", "yes", "on"}


def resolve_provider() -> dict[str, str] | None:
    """返回首个可用 provider 的 ``{name, api_key, base_url, model}``；无则 ``None``。"""
    if _disabled():
        return None
    for spec in PROVIDERS:
        key = _env(spec["api_key"])
        if not key:
            continue
        model = _env(spec["model"]) or spec["default_model"]
        if not model:
            continue
        return {
            "name": spec["name"],
            "api_key": key,
            "base_url": _env(spec["base_url"]) or spec["default_base_url"],
            "model": model,
        }
    return None


def is_available() -> bool:
    """是否有可用 provider（只看环境变量，不发网络请求）。"""
    return resolve_provider() is not None


def default_timeout() -> float:
    raw = _env("DREAMBUDDY_LLM_TIMEOUT")
    if not raw:
        return DEFAULT_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TIMEOUT_S
    return value if value > 0 else DEFAULT_TIMEOUT_S


def _post_json(
    url: str, headers: Mapping[str, str], payload: Mapping[str, Any], timeout: float
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **dict(headers)},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


class LLMClient:
    """可注入 transport / provider 的薄客户端；默认按环境变量自动选 provider。"""

    def __init__(
        self,
        *,
        timeout_s: float | None = None,
        provider: Mapping[str, str] | None = None,
        transport: Callable[[str, Mapping[str, str], Mapping[str, Any], float], dict] | None = None,
    ) -> None:
        self.timeout_s = float(timeout_s) if timeout_s else default_timeout()
        self._provider = dict(provider) if provider else None
        self._transport = transport or _post_json

    def provider(self) -> dict[str, str] | None:
        return self._provider if self._provider is not None else resolve_provider()

    def complete(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 900,
    ) -> dict[str, Any]:
        """返回 ``{ok, text, provider, model, latency_s}`` 或 ``{ok: False, reason}``。"""
        provider = self.provider()
        if provider is None:
            return {"ok": False, "reason": "llm_unavailable", "provider": None, "model": None}
        url = f"{str(provider.get('base_url') or '').rstrip('/')}/chat/completions"
        payload = {
            "model": provider.get("model"),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        headers = {"Authorization": f"Bearer {provider.get('api_key')}"}
        started = time.time()
        try:
            body = self._transport(url, headers, payload, self.timeout_s)
        except urllib.error.HTTPError as exc:  # pragma: no cover - 需要真实网络
            return {
                "ok": False,
                "reason": f"llm_http_{exc.code}",
                "provider": provider.get("name"),
                "model": provider.get("model"),
            }
        except TimeoutError:
            return {
                "ok": False,
                "reason": "llm_timeout",
                "provider": provider.get("name"),
                "model": provider.get("model"),
            }
        except Exception as exc:  # noqa: BLE001 — 任何异常都只降级，不阻断证据返回
            return {
                "ok": False,
                "reason": f"llm_error:{type(exc).__name__}",
                "provider": provider.get("name"),
                "model": provider.get("model"),
            }

        latency = round(time.time() - started, 3)
        choices = (body or {}).get("choices") or []
        text = ""
        if choices and isinstance(choices[0], Mapping):
            message = choices[0].get("message") or {}
            if isinstance(message, Mapping):
                text = str(message.get("content") or "")
        if not text.strip():
            return {
                "ok": False,
                "reason": "llm_empty",
                "provider": provider.get("name"),
                "model": provider.get("model"),
                "latency_s": latency,
            }
        return {
            "ok": True,
            "text": text.strip(),
            "provider": provider.get("name"),
            "model": provider.get("model"),
            "latency_s": latency,
        }
