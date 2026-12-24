"""llm_client — 29 域薄 LLM 客户端（对话推理链路专用）。

只解决一件事：把 ``(system, user) → 文本`` 发出去。**不**做决策、**不**做证据校验
（那属于 ``reasoning_chain``），也**不**跨域 import 16 域 ``llm_bridge``（B-001）。

三条约定的降级语义：

* 没有任何可用 provider（无 key / 显式停用）→ ``{"ok": False, "reason": "llm_unavailable"}``；
* 超时 → ``llm_timeout``；HTTP 非 2xx → ``llm_http_<code>``；异常 → ``llm_error:<type>``；
* 空回复 → ``llm_empty``。

调用方永远拿到 dict，异常不外溢——上层据此回退到确定性证据摘要。

provider 顺序：DeepSeek → OpenAI → 本机 Ollama（需显式 ``OLLAMA_MODEL``）→ 本机 MLX
（``DREAMBUDDY_LLM_MLX_MODEL``，或自动探测已完整缓存的 ``mlx-community/Qwen3.5-*``）。
前三者都走 OpenAI 兼容的 ``/chat/completions``；MLX 直接在本进程内 ``mlx_lm`` 生成
（冷启动需加载权重，超时由上层 route 的 60s 兜底，不在此处硬切）。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping

__all__ = [
    "DEFAULT_TIMEOUT_S",
    "PROVIDERS",
    "LLMClient",
    "cached_mlx_model",
    "is_available",
    "local_mlx_model",
    "resolve_provider",
]

DEFAULT_TIMEOUT_S = 45.0
MLX_MAX_TOKENS = 420
_MLX_PREFILL = "结论："
_DISABLE_ENV = "DREAMBUDDY_LLM_DISABLE"
_MLX_MODEL_ENV = "DREAMBUDDY_LLM_MLX_MODEL"
_MLX_AUTO_ENV = "DREAMBUDDY_LLM_MLX_AUTO"
_MLX_CANDIDATES = (
    "mlx-community/Qwen3.5-4B-MLX-4bit",
    "mlx-community/Qwen3.5-2B-MLX-4bit",
)
_MLX_LOCAL_ENV = "DREAMBUDDY_MLX_MODELS_DIR"
_MLX_CACHE: dict[str, tuple[Any, Any]] = {}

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


def _mlx_auto_enabled() -> bool:
    return _env(_MLX_AUTO_ENV).lower() not in {"0", "false", "off", "no"}


def cached_mlx_model(model_id: str) -> str | None:
    """HF 缓存里**权重齐全**的快照路径；下载未完成（只有 index/tokenizer）返回 ``None``。"""
    hub = Path.home() / ".cache" / "huggingface" / "hub" / f"models--{model_id.replace('/', '--')}"
    snapshots = hub / "snapshots"
    if not snapshots.is_dir():
        return None
    for snapshot in sorted((item for item in snapshots.iterdir() if item.is_dir()), reverse=True):
        index = snapshot / "model.safetensors.index.json"
        if index.is_file():
            try:
                weight_map = json.loads(index.read_text(encoding="utf-8")).get("weight_map") or {}
            except ValueError:
                continue
            shards = {str(name) for name in weight_map.values()}
            if shards and all((snapshot / name).exists() for name in shards):
                return str(snapshot)
            continue
        if any(snapshot.glob("*.safetensors")):
            return str(snapshot)
    return None


def _safetensors_complete(path: Path) -> bool:
    """按 safetensors 头部声明校验权重是否完整（防止把 curl 中断的半截文件当可用）。"""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            header_len = int.from_bytes(handle.read(8), "little")
            if header_len <= 0 or header_len > 100_000_000:
                return False
            header = json.loads(handle.read(header_len))
        offsets = [
            int(value["data_offsets"][1])
            for key, value in header.items()
            if key != "__metadata__" and isinstance(value, Mapping)
        ]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return bool(offsets) and size >= 8 + header_len + max(offsets)


def local_mlx_model(model_id: str) -> str | None:
    """本地平铺目录（手动下载）里的完整模型；不完整返回 ``None``。"""
    name = str(model_id).split("/")[-1]
    override = _env(_MLX_LOCAL_ENV)
    roots = [Path(override)] if override else [Path.home() / ".cache" / "dreambuddy" / "models"]
    for base in roots:
        candidate = base / name
        weights = candidate / "model.safetensors"
        if (candidate / "config.json").is_file() and weights.is_file():
            if _safetensors_complete(weights):
                return str(candidate)
    return None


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
    explicit = _env(_MLX_MODEL_ENV)
    if explicit:
        return {"name": "mlx", "api_key": "", "base_url": "", "model": explicit}
    if _mlx_auto_enabled():
        for candidate in _MLX_CANDIDATES:
            found = local_mlx_model(candidate) or cached_mlx_model(candidate)
            if found:
                return {"name": "mlx", "api_key": "", "base_url": "", "model": found}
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


def _mlx_generate(
    model_id: str, system: str, user: str, max_tokens: int, temperature: float
) -> str:
    """本机 MLX 生成；模型在进程内缓存，同一次 CLI 调用内不重复加载。"""
    from mlx_lm import generate, load  # noqa: PLC0415 — 只有走 MLX 时才需要这个重依赖

    if model_id not in _MLX_CACHE:
        _MLX_CACHE[model_id] = load(model_id)
    model, tokenizer = _MLX_CACHE[model_id]
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    try:
        # Qwen3.5 默认走 thinking，会把 token 预算烧在推理过程上，这里显式关掉
        prompt = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
    except TypeError:  # pragma: no cover - 老模板不认识该变量
        prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    # 关 thinking 后 4B 仍会用「Thinking Process:」复述规则；assistant 预填强制它直接给结论
    prompt += _MLX_PREFILL
    # mlx_lm ≥0.26 用 sampler 取代旧的 temp= 关键字；旧版本回退 temp=
    try:
        from mlx_lm.sample_utils import make_sampler  # noqa: PLC0415

        sampler = make_sampler(temp=temperature)
        text = str(
            generate(
                model,
                tokenizer,
                prompt=prompt,
                max_tokens=max_tokens,
                sampler=sampler,
                verbose=False,
            )
        )
    except ImportError:
        text = str(
            generate(
                model,
                tokenizer,
                prompt=prompt,
                max_tokens=max_tokens,
                verbose=False,
                temp=temperature,
            )
        )
    return text if text.startswith(_MLX_PREFILL) else f"{_MLX_PREFILL}{text}"


class LLMClient:
    """可注入 transport / provider / 本地生成器的薄客户端；默认按环境变量自动选 provider。"""

    def __init__(
        self,
        *,
        timeout_s: float | None = None,
        provider: Mapping[str, str] | None = None,
        transport: Callable[[str, Mapping[str, str], Mapping[str, Any], float], dict] | None = None,
        local: Callable[[str, str, str, int, float], str] | None = None,
    ) -> None:
        self.timeout_s = float(timeout_s) if timeout_s else default_timeout()
        self._provider = dict(provider) if provider else None
        self._transport = transport or _post_json
        self._local = local or _mlx_generate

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
        if provider.get("name") == "mlx":
            return self._complete_local(provider, system, user, temperature, max_tokens)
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

    def _complete_local(
        self,
        provider: Mapping[str, str],
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        """本机 MLX 分支：无 HTTP、无 key；异常同样只降级。"""
        started = time.time()
        tokens = min(int(max_tokens), MLX_MAX_TOKENS)
        try:
            text = self._local(str(provider.get("model")), system, user, tokens, temperature)
        except TimeoutError:
            return {
                "ok": False,
                "reason": "llm_timeout",
                "provider": provider.get("name"),
                "model": provider.get("model"),
            }
        except Exception as exc:  # noqa: BLE001 — 模型加载失败/生成失败都只降级
            return {
                "ok": False,
                "reason": f"llm_error:{type(exc).__name__}",
                "provider": provider.get("name"),
                "model": provider.get("model"),
            }
        latency = round(time.time() - started, 3)
        if not str(text or "").strip():
            return {
                "ok": False,
                "reason": "llm_empty",
                "provider": provider.get("name"),
                "model": provider.get("model"),
                "latency_s": latency,
            }
        return {
            "ok": True,
            "text": str(text).strip(),
            "provider": provider.get("name"),
            "model": provider.get("model"),
            "latency_s": latency,
        }
