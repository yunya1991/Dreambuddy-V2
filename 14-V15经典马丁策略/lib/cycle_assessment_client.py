"""6T ``cycle_assessment.v1`` JSON 契约的只读客户端。

V15 交易器、risk-doctor 与 API 共用同一套文件解析、覆盖类别判断和 gate 语义。
本模块不生产周期结论，也不 import 59 域组件内部代码。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Mapping, Optional

import martin_risk_policy as policy

SCHEMA = "cycle_assessment.v1"
DEFAULT_CYCLE_FILE = Path(__file__).resolve().parents[1] / "data" / "cycle_assessment.json"
DEFAULT_PROVIDER_CLASSES = ("crypto",)


def default_cycle_file() -> Path:
    raw = str(os.getenv("V15_CYCLE_ASSESSMENT_FILE", "") or "").strip()
    return Path(raw).expanduser() if raw else DEFAULT_CYCLE_FILE


def provider_classes() -> set[str]:
    raw = str(os.getenv("V15_CYCLE_PROVIDER_CLASSES", "") or "").strip()
    if not raw:
        values = DEFAULT_PROVIDER_CLASSES
    else:
        values = tuple(item.strip().lower() for item in raw.split(",") if item.strip())
    return {item for item in values if item}


def load_cycle_assessment(path: str | Path | None = None) -> dict[str, Any]:
    """Load and minimally parse the cycle payload.

    Never raises for missing/invalid files; callers receive reason codes.
    """

    file_path = Path(path).expanduser() if path is not None else default_cycle_file()
    loaded_at_ms = int(time.time() * 1000)
    base: dict[str, Any] = {
        "path": str(file_path),
        "payload": None,
        "payload_present": False,
        "schema": SCHEMA,
        "loaded_at_ms": loaded_at_ms,
        "reason_codes": [],
        "read_error": None,
    }

    if not file_path.exists():
        base["reason_codes"] = ["CYCLE_FILE_MISSING"]
        return base

    try:
        raw = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        base["reason_codes"] = ["CYCLE_FILE_READ_ERROR"]
        base["read_error"] = str(exc)[:300]
        return base

    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        base["reason_codes"] = ["CYCLE_FILE_INVALID_JSON"]
        base["read_error"] = str(exc)[:300]
        return base

    if not isinstance(payload, dict):
        base["reason_codes"] = ["CYCLE_PAYLOAD_INVALID"]
        base["read_error"] = "payload is not a JSON object"
        return base

    # 兼容 {"cycle_assessment": {...}} 包装格式。
    if "martin_open_allowed" not in payload:
        nested = payload.get("cycle_assessment")
        if isinstance(nested, dict):
            payload = nested
            base["nested"] = True

    base["payload"] = payload
    base["payload_present"] = True
    schema = str(payload.get("schema") or "").strip()
    if schema and schema != SCHEMA:
        base["reason_codes"] = ["CYCLE_SCHEMA_UNSUPPORTED"]
    return base


def _as_ms(value: Any) -> Optional[int]:
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _provider_covered(asset_class: str, explicit: Optional[bool]) -> bool:
    if explicit is not None:
        return bool(explicit)
    return str(asset_class or "").strip().lower() in provider_classes()


def summarize_cycle(
    loaded: Mapping[str, Any],
    *,
    asset_class: str,
    direction: str = "LONG",
    provider_covered: Optional[bool] = None,
    as_of_ms: Optional[int] = None,
) -> dict[str, Any]:
    """Resolve the gate and return an API/doctor-friendly summary."""

    covered = _provider_covered(asset_class, provider_covered)
    payload = loaded.get("payload") if isinstance(loaded, Mapping) else None
    gate = policy.resolve_cycle_gate(
        payload if isinstance(payload, Mapping) else None,
        asset_class=asset_class,
        direction=direction,
        provider_covered=covered,
        as_of_ms=as_of_ms,
    )

    payload_map = payload if isinstance(payload, Mapping) else {}
    reason_codes = list(
        dict.fromkeys(list(loaded.get("reason_codes") or []) + list(gate.get("reason_codes") or []))
    )
    generated_ms = payload_map.get("generated_at_ms") or payload_map.get("as_of_ms")
    valid_until_ms = payload_map.get("valid_until_ms")
    return {
        "status": gate.get("status"),
        "source": gate.get("source"),
        "allowed": gate.get("allowed"),
        "reason_codes": reason_codes,
        "gate_reason": gate.get("gate_reason"),
        "provider_source": gate.get("provider_source") or payload_map.get("source"),
        "gate_status": payload_map.get("gate_status"),
        "covered_asset_classes": payload_map.get("covered_asset_classes")
        or payload_map.get("asset_classes"),
        "generated_at_ms": _as_ms(generated_ms),
        "valid_until_ms": _as_ms(valid_until_ms),
        "assessment_as_of_ms": _as_ms(payload_map.get("assessment_as_of_ms")),
        "payload_present": bool(loaded.get("payload_present")),
        "path": loaded.get("path"),
        "read_error": loaded.get("read_error"),
    }
