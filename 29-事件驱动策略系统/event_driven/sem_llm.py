"""sem_llm — 本地 LLM 金融语义推理：标题 → stance + 逐资产方向（SPEC-29 §7.9）。

与 FinBERT 语气层的关键差别：这里让模型做**立场推理**（偏鹰/偏鸽、超预期/不及预期），
并**逐 bucket** 给方向与理由——同一事件对不同资产方向可以相反，单一全局方向不成立。

契约（§7.9.3，硬校验）：
    {"stance": "hawkish|dovish|neutral|na", "confidence": 0.0,
     "assets": {"<bucket>": {"direction": "up|down|neutral", "reason": "<=20字"}},
     "reason": "<=40字"}
不合规（JSON 解析失败/枚举越界/bucket 不在清单/confidence 越界）一律判 ``None``，
计入 ``degraded``，绝不用默认方向填充。

运行方式：本地 MLX（``mlx-community/Qwen3.5-4B-MLX-4bit``），无守护进程、无 API 依赖；
模型与 prompt 的 hash 一并落盘，换模型/换 prompt 即视为新实验（§7.9.5）。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

__all__ = [
    "MODEL_ID",
    "SYSTEM_PROMPT",
    "build_messages",
    "directions_from_results",
    "extract_directions",
    "make_generator",
    "parse_output",
    "prompt_hash",
]

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "experiments" / "event_samples_1400d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "config" / "r2_llm_semantic.json"
MODEL_ID = "mlx-community/Qwen3.5-4B-MLX-4bit"

SYSTEM_PROMPT = (
    "你是宏观与加密资产交易员。读一条新闻标题，判断它对指定资产未来 24 小时价格方向的影响。"
    "要求：①区分立场（hawkish=偏紧缩、dovish=偏宽松、neutral=无明确取向、na=非货币政策类）；"
    "②对每个资产分别给方向，因为同一事件对不同资产影响可能相反；"
    "③只输出一个 JSON 对象，不要解释、不要代码块标记。"
)

_DIRECTIONS = ("up", "down", "neutral")
_STANCES = ("hawkish", "dovish", "neutral", "na")
_DIRECTION_SIGN = {"up": 1, "down": -1, "neutral": 0}


def prompt_hash(buckets: Sequence[str]) -> str:
    """prompt 指纹：system + 模板 + bucket 清单一起 hash，换任一即变。"""
    payload = json.dumps(
        {"system": SYSTEM_PROMPT, "buckets": list(buckets), "version": "v1"}, ensure_ascii=False
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def build_messages(title: str, buckets: Sequence[str]) -> list[dict[str, str]]:
    """构造对话消息；资产清单只放该事件真实存在的 bucket，减少幻觉。"""
    instruction = (
        f"资产列表: {list(buckets)}\n"
        'JSON 格式: {"stance":"hawkish|dovish|neutral|na","confidence":0.0,'
        '"assets":{"<bucket>":{"direction":"up|down|neutral","reason":"<=20字"}},'
        '"reason":"<=40字"}\n'
        f"标题: {title}"
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": instruction},
    ]


def _strip_wrappers(raw: str) -> str:
    text = str(raw or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    if not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
    return text


def parse_output(raw: str, buckets: Sequence[str]) -> dict[str, Any] | None:
    """严格校验 LLM 输出；任何不合规返回 ``None``（调用方计入 degraded）。"""
    try:
        payload = json.loads(_strip_wrappers(raw))
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    stance = str(payload.get("stance") or "")
    if stance not in _STANCES:
        return None
    try:
        confidence = float(payload.get("confidence"))
    except (TypeError, ValueError):
        return None
    if not 0.0 <= confidence <= 1.0:
        return None
    assets = payload.get("assets")
    if not isinstance(assets, dict) or not assets:
        return None
    cleaned: dict[str, dict[str, Any]] = {}
    allowed = {str(bucket) for bucket in buckets}
    for bucket, item in assets.items():
        key = str(bucket)
        if key not in allowed or not isinstance(item, dict):
            continue
        direction = str(item.get("direction") or "")
        if direction not in _DIRECTIONS:
            continue
        cleaned[key] = {
            "direction": direction,
            "reason": str(item.get("reason") or "")[:40],
        }
    if not cleaned:
        return None
    return {
        "stance": stance,
        "confidence": confidence,
        "assets": cleaned,
        "reason": str(payload.get("reason") or "")[:80],
    }


def make_generator(
    model_id: str = MODEL_ID,
    *,
    backend: str = "mlx",
    host: str = "http://127.0.0.1:11434",
    max_tokens: int = 260,
    temperature: float = 0.0,
) -> Callable[[str, Sequence[str]], str]:
    """返回 ``(title, buckets) -> 原始文本``。

    ``backend="mlx"``：本机 Apple Silicon（``mlx_lm``）；
    ``backend="ollama"``：云端/Linux（HTTP ``/api/chat``，``format=json``）。
    两条路径共用同一 ``build_messages``，故 prompt 与契约完全一致。
    """
    if backend == "ollama":
        import urllib.request

        def _generate_ollama(title: str, buckets: Sequence[str]) -> str:
            payload = json.dumps(
                {
                    "model": model_id,
                    "messages": build_messages(title, buckets),
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": temperature, "num_predict": max_tokens},
                }
            ).encode("utf-8")
            request = urllib.request.Request(
                f"{host.rstrip('/')}/api/chat",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=600) as response:
                body = json.loads(response.read().decode("utf-8"))
            return str((body.get("message") or {}).get("content") or "")

        return _generate_ollama

    if backend != "mlx":
        raise ValueError(f"unsupported_backend:{backend}")

    from mlx_lm import generate, load

    model, tokenizer = load(model_id)

    def _generate(title: str, buckets: Sequence[str]) -> str:
        text = tokenizer.apply_chat_template(
            build_messages(title, buckets), tokenize=False, add_generation_prompt=True
        )
        return generate(
            model, tokenizer, prompt=text, max_tokens=max_tokens, verbose=False, temp=temperature
        )

    return _generate


def extract_directions(
    events: Iterable[Mapping[str, Any]],
    *,
    generator: Callable[[str, Sequence[str]], str],
    model_id: str = MODEL_ID,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """逐事件调用生成器；返回 ``{event_id: {stance, confidence, assets, reason, ok}}``。

    ``events`` 每项需含 ``event_id``、``title``、``buckets``。``cache_path`` 存在时先读缓存，
    只对缺失事件调用模型（保证重跑不重复付费/耗时）。
    """
    cached: dict[str, Any] = {}
    if cache_path is not None and cache_path.is_file():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if item.get("ok") and item.get("event_id"):
                cached[str(item["event_id"])] = item

    results: dict[str, Any] = dict(cached)
    written: list[dict[str, Any]] = []
    for event in events:
        event_id = str(event.get("event_id") or "")
        if not event_id or event_id in results:
            continue
        buckets = list(event.get("buckets") or [])
        raw = generator(str(event.get("title") or ""), buckets)
        parsed = parse_output(raw, buckets)
        record = {
            "event_id": event_id,
            "title": event.get("title"),
            "buckets": buckets,
            "stance": (parsed or {}).get("stance"),
            "confidence": (parsed or {}).get("confidence"),
            "assets": (parsed or {}).get("assets") or {},
            "reason": (parsed or {}).get("reason"),
            "ok": parsed is not None,
            "raw": "" if parsed is not None else str(raw)[:400],
        }
        results[event_id] = record
        written.append(record)

    if cache_path is not None and written:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with cache_path.open("a", encoding="utf-8") as handle:
            for record in written:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    valid = sum(1 for item in results.values() if item.get("ok"))
    return {
        "model": model_id,
        "prompt_hash": prompt_hash(sorted({b for e in events for b in (e.get("buckets") or [])})),
        "n_events": len(results),
        "n_valid": valid,
        "compliance": round(valid / len(results), 6) if results else 0.0,
        "results": results,
    }


def directions_from_results(
    results: Mapping[str, Any],
) -> Callable[[Mapping[str, Any]], tuple[int, float]]:
    """把事件级 LLM 结果转成 ``row -> (direction, confidence)``；缺失/弃权返回 ``(0, 0.0)``。"""

    def direction_of(row: Mapping[str, Any]) -> tuple[int, float]:
        event = results.get(str(row.get("event_id") or ""))
        if not event or not event.get("ok"):
            return 0, 0.0
        item = (event.get("assets") or {}).get(str(row.get("bucket") or ""))
        if not item:
            return 0, 0.0
        sign = _DIRECTION_SIGN.get(str(item.get("direction") or ""), 0)
        if sign == 0:
            return 0, 0.0
        return sign, float(event.get("confidence") or 0.0)

    return direction_of
