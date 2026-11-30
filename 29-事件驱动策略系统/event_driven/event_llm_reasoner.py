"""event_llm_reasoner — 受约束的 LLM 情景归类与强度微调（SPEC-29 §5.6）。

定位：只做「情景归类 + 证据冲突仲裁 + 强度微调」，不单独构成方向票。
触发范围：仅宏观事件（geopolitical / monetary / trade / sanctions / fiscal /
financial_stability）且 importance ≥ 70 且 source_count ≥ 2。

硬约束：
    * 温度 0、模型版本固定、超时 30s、每日上限 50 次、按 event_hash + pack_hash 缓存；
    * 输出必须通过三重校验：JSON schema / evidence_ids ≥2 且均存在 / 引用数值一致；
    * 任一校验失败、超时、异常 → ``used=False``，调用方回退统计基线；
    * ``abstain=true`` 不得携带方向。

本模块不直接决策，只返回每类别结果；权重与限幅由 ``direction_fusion`` 负责。
"""

from __future__ import annotations

import hashlib
import json
import queue
import threading
from collections import OrderedDict
from datetime import date, datetime, timezone
from typing import Any, Callable, Mapping

__all__ = ["LLMReasoner", "should_reason", "validate_output", "build_prompt"]

DEFAULT_TIMEOUT_S = 30.0
DEFAULT_DAILY_CAP = 50
DEFAULT_CACHE_SIZE = 256

MACRO_EVENT_TYPES = {
    "geopolitical",
    "monetary",
    "trade",
    "sanctions",
    "fiscal",
    "financial_stability",
    # 29 矩阵 canonical / 39 topic 常见别名
    "monetary_policy",
    "geopolitical_conflict",
    "trade_policy",
    "fiscal_policy",
    "rates_policy",
    "inflation",
    "labor",
    "geopolitics",
}
_MACRO_ALIASES = {
    "geopolitics": "geopolitical",
    "rates_policy": "monetary",
    "inflation": "monetary",
    "labor": "monetary",
    "monetary_policy": "monetary",
    "geopolitical_conflict": "geopolitical",
    "trade_policy": "trade",
    "fiscal_policy": "fiscal",
}
_MIN_IMPORTANCE = 70.0
_MIN_SOURCE_COUNT = 2
_MIN_EVIDENCE_IDS = 2
_VALUE_TOLERANCE = 1e-6


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def should_reason(event: Mapping[str, Any]) -> bool:
    """触发范围判定（不含缓存/限额）。"""
    etype = str(event.get("event_type") or event.get("event_group") or "").lower()
    if _MACRO_ALIASES.get(etype, etype) not in {
        _MACRO_ALIASES.get(v, v) for v in MACRO_EVENT_TYPES
    }:
        return False
    importance = _to_float(event.get("importance")) or 0.0
    try:
        source_count = int(event.get("source_count") or 0)
    except (TypeError, ValueError):
        source_count = 0
    return importance >= _MIN_IMPORTANCE and source_count >= _MIN_SOURCE_COUNT


def _pack_classes(pack: Mapping[str, Any]) -> dict[str, dict]:
    classes: dict[str, dict] = {}
    for cls in pack.get("classes") or []:
        if isinstance(cls, Mapping) and cls.get("asset_class"):
            classes[str(cls["asset_class"])] = cls
    return classes


def _evidence_index(pack: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for cls in pack.get("classes") or []:
        if not isinstance(cls, Mapping):
            continue
        for item in cls.get("evidence") or []:
            if isinstance(item, Mapping) and item.get("evidence_id"):
                index[str(item["evidence_id"])] = item
    return index


def build_prompt(event: Mapping[str, Any], pack: Mapping[str, Any]) -> str:
    """构造受约束提示词：只给结构化证据，要求严格 JSON 输出。"""
    payload = {
        "event": {
            "event_id": event.get("event_id"),
            "event_type": event.get("event_type") or event.get("event_group"),
            "sub_type": event.get("sub_type"),
            "importance": event.get("importance"),
            "source_count": event.get("source_count"),
            "title": event.get("title"),
        },
        "pack_id": pack.get("pack_id"),
        "pack_hash": pack.get("pack_hash"),
        "as_of": pack.get("as_of"),
        "classes": [
            {
                "asset_class": cls.get("asset_class"),
                "sufficient": cls.get("sufficient"),
                "evidence": [
                    {
                        "evidence_id": item.get("evidence_id"),
                        "capability_id": item.get("capability_id"),
                        "group": item.get("group"),
                        "value": item.get("value"),
                        "sample_n": item.get("sample_n"),
                        "degraded": item.get("degraded"),
                    }
                    for item in (cls.get("evidence") or [])
                    if isinstance(item, Mapping)
                ],
            }
            for cls in (pack.get("classes") or [])
            if isinstance(cls, Mapping)
        ],
    }
    schema = (
        '{"per_class":[{"asset_class":"crypto_l1l2","direction":"long|short|neutral",'
        '"strength":0.0,"confidence":0.0,"evidence_ids":["EV-..."],"counter_evidence_ids":[],'
        '"cited_values":{"EV-...":0.0},"regime_note":"","abstain":false,"abstain_reason":""}],'
        '"global_note":""}'
    )
    return (
        "你是宏观事件的受约束推理器。只能依据给定证据包判断，不得编造证据。\n"
        f"输出必须是严格 JSON（无 markdown），schema: {schema}\n"
        "规则：每个 asset_class 至少引用 2 个 evidence_id；abstain=true 时 direction 必须 neutral、"
        "strength=0；cited_values 只能引用证据包里存在的 evidence_id 且数值一致。\n"
        f"输入：{json.dumps(payload, ensure_ascii=False)}"
    )


def _parse_json(raw: Any) -> Mapping[str, Any] | None:
    if isinstance(raw, Mapping):
        return raw
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    try:
        parsed = json.loads(text.strip())
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, Mapping) else None


def validate_output(
    output: Mapping[str, Any], pack: Mapping[str, Any]
) -> tuple[list[str], dict[str, dict]]:
    """三重校验，返回 (errors, per_class 归一结果)。"""
    errors: list[str] = []
    classes = _pack_classes(pack)
    index = _evidence_index(pack)
    per_class = output.get("per_class") if isinstance(output, Mapping) else None
    if not isinstance(per_class, list) or not per_class:
        return ["schema:missing_per_class"], {}

    normalized: dict[str, dict] = {}
    for position, item in enumerate(per_class):
        if not isinstance(item, Mapping):
            errors.append(f"item{position}:not_object")
            continue
        asset_class = str(item.get("asset_class") or "")
        if asset_class not in classes:
            errors.append(f"item{position}:unknown_asset_class:{asset_class}")
            continue
        direction = str(item.get("direction") or "").lower()
        abstain = bool(item.get("abstain"))
        strength = _to_float(item.get("strength"))
        confidence = _to_float(item.get("confidence"))
        if confidence is None or not 0.0 <= confidence <= 1.0:
            errors.append(f"{asset_class}:bad_confidence")
        if abstain:
            if direction not in ("neutral", ""):
                errors.append(f"{asset_class}:abstain_with_direction")
            strength = 0.0
        else:
            if direction not in ("long", "short"):
                errors.append(f"{asset_class}:bad_direction")
            if strength is None or not 0.0 <= strength <= 1.0:
                errors.append(f"{asset_class}:bad_strength")

        allowed_ids = {
            str(e.get("evidence_id")) for e in classes[asset_class].get("evidence") or []
        }
        evidence_ids = [str(eid) for eid in (item.get("evidence_ids") or [])]
        if len(evidence_ids) < _MIN_EVIDENCE_IDS:
            errors.append(f"{asset_class}:evidence_ids_lt_{_MIN_EVIDENCE_IDS}")
        unknown = [eid for eid in evidence_ids if eid not in allowed_ids]
        if unknown:
            errors.append(f"{asset_class}:unknown_evidence:{','.join(unknown)}")
        counter_ids = [str(eid) for eid in (item.get("counter_evidence_ids") or [])]
        unknown_counter = [eid for eid in counter_ids if eid not in allowed_ids]
        if unknown_counter:
            errors.append(f"{asset_class}:unknown_counter_evidence:{','.join(unknown_counter)}")

        cited = item.get("cited_values")
        if isinstance(cited, Mapping):
            for eid, value in cited.items():
                eid = str(eid)
                if eid not in allowed_ids:
                    errors.append(f"{asset_class}:cited_unknown:{eid}")
                    continue
                expected = _to_float(index.get(eid, {}).get("value"))
                provided = _to_float(value)
                if (
                    expected is None
                    or provided is None
                    or abs(expected - provided) > _VALUE_TOLERANCE
                ):
                    errors.append(f"{asset_class}:cited_value_mismatch:{eid}")

        signed = 0.0
        if not abstain and direction in ("long", "short"):
            signed = (strength or 0.0) * (1.0 if direction == "long" else -1.0)
        normalized[asset_class] = {
            "asset_class": asset_class,
            "direction": direction or "neutral",
            "strength": round(float(strength or 0.0), 6),
            "confidence": round(float(confidence or 0.0), 6),
            "abstain": abstain,
            "abstain_reason": str(item.get("abstain_reason") or ""),
            "evidence_ids": evidence_ids,
            "counter_evidence_ids": counter_ids,
            "signed": round(signed, 6),
        }
    return errors, normalized


class LLMReasoner:
    """受约束 LLM 调用器（可注入 llm_fn；默认无模型 → 直接弃权）。"""

    def __init__(
        self,
        llm_fn: Callable[[str], Any] | None = None,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        daily_cap: int = DEFAULT_DAILY_CAP,
        cache_size: int = DEFAULT_CACHE_SIZE,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.llm_fn = llm_fn
        self.timeout_s = float(timeout_s)
        self.daily_cap = max(0, int(daily_cap))
        self.cache_size = max(0, int(cache_size))
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._daily: dict[date, int] = {}
        self._cache: OrderedDict[str, dict] = OrderedDict()

    def reason(
        self, event: Mapping[str, Any], pack: Mapping[str, Any], *, now: datetime | None = None
    ) -> dict:
        moment = now or self.clock()
        if self.llm_fn is None:
            return self._empty("no_llm_client")
        if not should_reason(event):
            return self._empty("not_triggered")

        key = self._cache_key(event, pack)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return {**cached, "reason": "cache"}

        day = moment.date()
        if self._daily.get(day, 0) >= self.daily_cap:
            return self._empty("daily_cap")

        self._daily[day] = self._daily.get(day, 0) + 1
        prompt = build_prompt(event, pack)
        try:
            raw = self._invoke(prompt)
        except TimeoutError:
            return self._empty("timeout")
        except Exception as exc:  # noqa: BLE001 — 调用异常一律降级
            return self._empty(f"error:{exc}")

        parsed = _parse_json(raw)
        if parsed is None:
            return self._empty("invalid:not_json")
        errors, per_class = validate_output(parsed, pack)
        if errors:
            return self._empty("invalid:" + ";".join(errors[:3]))
        result = {
            "used": True,
            "reason": (
                "abstain_all"
                if per_class and all(item["abstain"] for item in per_class.values())
                else "ok"
            ),
            "per_class": per_class,
            "global_note": str(parsed.get("global_note") or ""),
        }
        self._remember(key, result)
        return result

    # ---------------------------------------------------------- 内部

    def _invoke(self, prompt: str) -> Any:
        box: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

        def _run() -> None:
            try:
                box.put(("ok", self.llm_fn(prompt)))  # type: ignore[misc]
            except Exception as exc:  # noqa: BLE001
                box.put(("err", exc))

        worker = threading.Thread(target=_run, daemon=True)
        worker.start()
        worker.join(self.timeout_s)
        if worker.is_alive():
            raise TimeoutError("llm timeout")
        kind, value = box.get_nowait()
        if kind == "err":
            raise value
        return value

    def _cache_key(self, event: Mapping[str, Any], pack: Mapping[str, Any]) -> str:
        material = "|".join(
            [
                str(event.get("event_hash") or event.get("event_id") or ""),
                str(pack.get("pack_hash") or pack.get("pack_id") or ""),
            ]
        )
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _remember(self, key: str, result: dict) -> None:
        if self.cache_size <= 0:
            return
        self._cache[key] = result
        self._cache.move_to_end(key)
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)

    @staticmethod
    def _empty(reason: str) -> dict:
        return {"used": False, "reason": reason, "per_class": {}, "global_note": ""}
