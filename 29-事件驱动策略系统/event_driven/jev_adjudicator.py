"""jev_adjudicator — 交易裁决 AI 审核员（Phase C，shadow-only）。

定位（2026-12-05 用户确认）：在**基础链路 `evaluate_macro` 输出之后**追加一个 AI 审核员，
对"是否放行 / 是否拦截"给出建议；**不替换规则链**，初期限定 shadow——只写审计，
绝不修改 VetoState 的 targets / open_block / state。

纪律（复用 `event_llm_reasoner` 的 LLM 纪律）：
    * 严格 JSON；``evidence_refs`` 必须是输入证据里真实存在的引用，否则丢弃输出；
    * 超时 / 解析失败 / 服务不可用 / 无 API Key → ``unavailable``（完全回退基础链路）；
    * ``abstain`` = 模型弃权（门禁侧后续可视为低置信，本期 shadow 不消费）；
    * 模型不得下单、不得改阈值/窗口、不得在无证据包时定向。

云端模型：默认 DeepSeek（``DEEPSEEK_API_KEY``，可用 ``JEV_MODEL`` / ``JEV_BASE_URL`` 覆盖）。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

__all__ = [
    "JevDecision",
    "JevAdjudicator",
    "build_prompt",
    "default_deepseek_llm",
    "run_shadow",
]

VALID_VERDICTS = ("pass", "block", "abstain")
DEFAULT_TIMEOUT_S = 8.0
DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"

SYSTEM_PROMPT = (
    "你是交易事件裁决审核员。输入包含基础链路（规则）给出的方向/强度/置信度与证据包。"
    "你的职责是审核基础链路结论是否可信，给出 pass（放行）、block（不放行）或 abstain（弃权）。"
    "只能依据输入证据，不得编造；不得改变阈值或下单。"
    "只输出一个 JSON 对象，字段：verdict(pass|block|abstain)、scenario、chain_valid(boolean)、"
    "broken_at(string|null)、resolved_direction(long|short|neutral)、confidence_adjust(-0.3~0.3)、"
    "rationale(string,<=200字)、evidence_refs(string 数组，必须是输入 evidence 的键)。"
)


@dataclass
class JevDecision:
    verdict: str = "unavailable"  # pass | block | abstain | unavailable
    scenario: str = "unclear"
    chain_valid: bool | None = None
    broken_at: str | None = None
    resolved_direction: str = "neutral"
    confidence_adjust: float = 0.0
    rationale: str = ""
    evidence_refs: tuple[str, ...] = field(default_factory=tuple)
    error: str = ""
    latency_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "scenario": self.scenario,
            "chain_valid": self.chain_valid,
            "broken_at": self.broken_at,
            "resolved_direction": self.resolved_direction,
            "confidence_adjust": round(float(self.confidence_adjust), 4),
            "rationale": self.rationale,
            "evidence_refs": list(self.evidence_refs),
            "error": self.error,
            "latency_ms": self.latency_ms,
            "shadow": True,
        }


def build_prompt(base_view: Mapping[str, Any], evidence: Mapping[str, Any]) -> str:
    """把基础链路结论与证据包序列化为单个 JSON 提示（确定性、可回放）。"""
    payload = {
        "base_view": {
            key: base_view.get(key)
            for key in (
                "event_type",
                "phase",
                "regime",
                "direction",
                "strength",
                "confidence",
                "open_block",
                "reason",
                "chain_trace",
            )
            if isinstance(base_view, Mapping)
        },
        "evidence": evidence,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _allowed_refs(evidence: Mapping[str, Any]) -> set[str]:
    """允许的引用集合：顶层键、嵌套点路径、叶子名，以及 ``evidence.`` 前缀形式。

    只做"引用必须真实存在"校验，不要求模型使用特定引用粒度。
    """
    refs: set[str] = set()

    def walk(node: Any, prefix: str) -> None:
        if not isinstance(node, Mapping):
            return
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            refs.add(path)
            refs.add(str(key))
            walk(value, path)

    if isinstance(evidence, Mapping):
        walk(evidence, "")
        extra = evidence.get("evidence_ids")
        if isinstance(extra, (list, tuple, set)):
            refs |= {str(item) for item in extra}
    refs |= {f"evidence.{path}" for path in list(refs)}
    return refs


def _strip_fences(text: str) -> str:
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3]
    return cleaned.strip()


def _parse_decision(text: str, evidence: Mapping[str, Any]) -> JevDecision:
    """解析模型输出；任何不合规 → unavailable（绝不猜测/补全）。"""
    cleaned = _strip_fences(text)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return JevDecision(error="invalid_json")
    try:
        payload = json.loads(cleaned[start : end + 1])
    except ValueError:
        return JevDecision(error="invalid_json")
    if not isinstance(payload, Mapping):
        return JevDecision(error="invalid_json")

    verdict = str(payload.get("verdict") or "").strip().lower()
    if verdict not in VALID_VERDICTS:
        return JevDecision(error="invalid_verdict")

    refs_raw = payload.get("evidence_refs") or []
    refs = tuple(str(item) for item in refs_raw) if isinstance(refs_raw, (list, tuple)) else ()
    allowed = _allowed_refs(evidence)
    if any(ref not in allowed for ref in refs):
        return JevDecision(error="evidence_ref_mismatch")

    direction = str(payload.get("resolved_direction") or "neutral").strip().lower()
    if direction not in ("long", "short", "neutral"):
        direction = "neutral"
    try:
        adjust = float(payload.get("confidence_adjust") or 0.0)
    except (TypeError, ValueError):
        adjust = 0.0
    chain_valid = payload.get("chain_valid")
    return JevDecision(
        verdict=verdict,
        scenario=str(payload.get("scenario") or "unclear"),
        chain_valid=chain_valid if isinstance(chain_valid, bool) else None,
        broken_at=payload.get("broken_at") if isinstance(payload.get("broken_at"), str) else None,
        resolved_direction=direction,
        confidence_adjust=max(-0.3, min(0.3, adjust)),
        rationale=str(payload.get("rationale") or "")[:200],
        evidence_refs=refs,
    )


class JevAdjudicator:
    """可插拔裁决器；默认无 llm_fn → unavailable（完全回退基础链路）。"""

    def __init__(
        self,
        llm_fn: Callable[[str], str] | None = None,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self.llm_fn = llm_fn
        self.timeout_s = float(timeout_s)

    def adjudicate(
        self, base_view: Mapping[str, Any], evidence: Mapping[str, Any] | None = None
    ) -> JevDecision:
        payload = evidence if isinstance(evidence, Mapping) else {}
        if self.llm_fn is None:
            return JevDecision(error="llm_unavailable")
        prompt = build_prompt(base_view, payload)
        started = time.perf_counter()
        try:
            text = self.llm_fn(prompt)
        except TimeoutError:
            return JevDecision(error="timeout")
        except Exception as exc:  # noqa: BLE001 — 模型故障必须回退基础链路
            return JevDecision(error=f"llm_error:{type(exc).__name__}")
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        if latency_ms > self.timeout_s * 1000.0:
            decision = JevDecision(error="timeout")
            decision.latency_ms = latency_ms
            return decision
        decision = _parse_decision(text, payload)
        decision.latency_ms = latency_ms
        return decision


def run_shadow(
    adjudicator: JevAdjudicator,
    base_view: Mapping[str, Any],
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """shadow 包装：返回审计载荷；任何异常都降级为 unavailable，绝不抛出。"""
    try:
        decision = adjudicator.adjudicate(base_view, evidence)
    except Exception as exc:  # noqa: BLE001 — shadow 绝不影响门禁
        decision = JevDecision(error=f"adjudicator_error:{type(exc).__name__}")
    base = {
        key: base_view.get(key)
        for key in ("event_type", "phase", "direction", "strength", "confidence", "open_block")
        if isinstance(base_view, Mapping)
    }
    return {"base": base, "jev": decision.to_dict()}


def default_deepseek_llm(
    prompt: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    system_prompt: str | None = None,
) -> str:
    """DeepSeek Chat Completions（stdlib urllib，无新依赖）。失败抛异常由调用方降级。"""
    key = api_key or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("JEV_API_KEY")
    if not key:
        raise RuntimeError("deepseek_api_key_missing")
    endpoint = (base_url or os.environ.get("JEV_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    body = {
        "model": model or os.environ.get("JEV_MODEL") or DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt or SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.0,
        "max_tokens": 500,
    }
    request = urllib.request.Request(
        f"{endpoint}/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError) as exc:
        raise TimeoutError(str(exc)) from exc
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("deepseek_empty_response")
    message = choices[0].get("message") or {}
    return str(message.get("content") or "")
