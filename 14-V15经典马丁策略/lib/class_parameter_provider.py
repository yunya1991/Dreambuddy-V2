"""V15 类别参数周期提案 Provider（v1 契约）。

本模块只负责：

* 读取版本化 ``v15_class_parameters.v1`` JSON；
* 时间窗、schema、段级结构与边界校验；
* ``none/file`` Provider 与 ``off/shadow/enforce`` resolver；
* 输出可写入 ``class_policy_snapshot.parameter_provider`` 的审计字典。

它不 import 40/62 域的 scripts/internal，也不直接修改交易配置。真正是否覆盖
运行时配额/权重由 ``resolve_effective_policy`` 的 mode 与安全门禁决定。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Protocol

PROPOSAL_SCHEMA = "v15_class_parameters.v1"
DEFAULT_MAX_AGE_DAYS = 100
WEIGHT_BOUND_MIN = 0.7
WEIGHT_BOUND_MAX = 1.3
KNOWN_GROUPS = ("crypto", "tradfi")
KNOWN_CLASSES = ("crypto", "us_stock", "commodity")
FUTURE_TOLERANCE_SEC = 300

DISABLED = "disabled"
NO_PROPOSAL = "no_proposal"
VALIDATED_SHADOW = "validated_shadow"
VALIDATED_SHADOW_PARTIAL = "validated_shadow_partial"
APPLIED = "applied"
PARTIAL_APPLIED = "partial_applied"
BLOCKED_DOUBLE_COUNT = "blocked_double_count"
SOURCE_MISSING = "source_missing"
BAD_JSON = "bad_json"
SCHEMA_MISMATCH = "schema_mismatch"
EXPIRED = "expired"
NOT_YET_AVAILABLE = "not_yet_available"
INVALID_QUOTA = "invalid_quota"
INVALID_WEIGHTS = "invalid_weights"
INVALID_PARAMETERS = "invalid_parameters"
ERROR = "error"

PROPOSAL_LEVEL_STATUSES = frozenset(
    {SOURCE_MISSING, BAD_JSON, SCHEMA_MISMATCH, EXPIRED, NOT_YET_AVAILABLE, ERROR}
)


class ClassParameterProvider(Protocol):
    """周期参数提供方协议；未来可增加 http/allocation_plan 实现。"""

    name: str

    def load(self, *, now: float | None = None) -> "LoadedProposal": ...


@dataclass
class LoadedProposal:
    """Provider 读取与提案级校验结果。"""

    name: str
    status: str
    mode: str | None = None
    proposal: dict[str, Any] | None = None
    source_hash: str | None = None
    source_idempotency_key: str | None = None
    warnings: list[str] = field(default_factory=list)
    loaded_at: str | None = None
    error: str | None = None
    segments: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mode": self.mode,
            "status": self.status,
            "proposal": self.proposal,
            "source_hash": self.source_hash,
            "source_idempotency_key": self.source_idempotency_key,
            "warnings": list(self.warnings),
            "loaded_at": self.loaded_at,
            "error": self.error,
        }


def _utc_now(now: float | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return datetime.fromtimestamp(float(now), tz=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _empty_segment(present: bool = False) -> dict[str, Any]:
    return {
        "present": bool(present),
        # 缺席段没有非法输入，视为“无需应用的合法空段”；present=false 已足够区分。
        "valid": True,
        "applied": False,
        "value": None,
        "errors": [],
        "warnings": [],
    }


class NullClassParameterProvider:
    """默认 Provider：不读取任何文件。"""

    name = "none"

    def load(self, *, now: float | None = None) -> LoadedProposal:
        return LoadedProposal(
            name=self.name,
            status=DISABLED,
            loaded_at=_iso(_utc_now(now)),
        )


class JsonFileClassParameterProvider:
    """从本地版本化 JSON 文件读取提案（只读）。"""

    name = "file"

    def __init__(self, path: str | os.PathLike[str], *, max_age_days: int = DEFAULT_MAX_AGE_DAYS):
        self.path = Path(path)
        try:
            self.max_age_days = max(1, int(max_age_days))
        except (TypeError, ValueError):
            self.max_age_days = DEFAULT_MAX_AGE_DAYS

    def load(self, *, now: float | None = None) -> LoadedProposal:
        current = _utc_now(now)
        loaded_at = _iso(current)
        try:
            raw_bytes = self.path.read_bytes()
        except FileNotFoundError:
            return LoadedProposal(
                name=self.name,
                status=SOURCE_MISSING,
                warnings=[f"proposal_file_missing:{self.path}"],
                loaded_at=loaded_at,
                error="file_not_found",
            )
        except OSError as exc:
            return LoadedProposal(
                name=self.name,
                status=ERROR,
                warnings=["proposal_file_read_error"],
                loaded_at=loaded_at,
                error=type(exc).__name__,
            )

        source_hash = hashlib.sha256(raw_bytes).hexdigest()
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return LoadedProposal(
                name=self.name,
                status=BAD_JSON,
                source_hash=source_hash,
                warnings=["proposal_json_decode_failed"],
                loaded_at=loaded_at,
            )

        if not isinstance(data, dict) or data.get("schema") != PROPOSAL_SCHEMA:
            return LoadedProposal(
                name=self.name,
                status=SCHEMA_MISMATCH,
                proposal=data if isinstance(data, dict) else None,
                source_hash=source_hash,
                warnings=["proposal_schema_mismatch"],
                loaded_at=loaded_at,
            )

        generated_at = _parse_datetime(data.get("generated_at"))
        if generated_at is None:
            return LoadedProposal(
                name=self.name,
                status=SCHEMA_MISMATCH,
                proposal=data,
                source_hash=source_hash,
                warnings=["generated_at_invalid"],
                loaded_at=loaded_at,
            )

        if generated_at > current + timedelta(seconds=FUTURE_TOLERANCE_SEC):
            return LoadedProposal(
                name=self.name,
                status=SCHEMA_MISMATCH,
                proposal=data,
                source_hash=source_hash,
                warnings=["generated_at_in_future"],
                loaded_at=loaded_at,
            )

        as_of = data.get("as_of")
        if as_of is not None:
            as_of_dt = _parse_datetime(as_of) or _parse_date(as_of)
            if as_of_dt is None:
                return LoadedProposal(
                    name=self.name,
                    status=SCHEMA_MISMATCH,
                    proposal=data,
                    source_hash=source_hash,
                    warnings=["as_of_invalid"],
                    loaded_at=loaded_at,
                )

        available_at = _parse_datetime(data.get("available_at"))
        if available_at is not None and available_at > current:
            return LoadedProposal(
                name=self.name,
                status=NOT_YET_AVAILABLE,
                proposal=data,
                source_hash=source_hash,
                warnings=["proposal_not_yet_available"],
                loaded_at=loaded_at,
            )

        ttl_seconds = self.max_age_days * 86400
        if "ttl_seconds" in data and data.get("ttl_seconds") is not None:
            ttl_value = data.get("ttl_seconds")
            if isinstance(ttl_value, bool) or not isinstance(ttl_value, (int, float)):
                return LoadedProposal(
                    name=self.name,
                    status=SCHEMA_MISMATCH,
                    proposal=data,
                    source_hash=source_hash,
                    warnings=["ttl_seconds_invalid"],
                    loaded_at=loaded_at,
                )
            try:
                ttl_seconds = max(1, int(ttl_value))
            except (TypeError, ValueError):
                return LoadedProposal(
                    name=self.name,
                    status=SCHEMA_MISMATCH,
                    proposal=data,
                    source_hash=source_hash,
                    warnings=["ttl_seconds_invalid"],
                    loaded_at=loaded_at,
                )

        if current > generated_at + timedelta(seconds=ttl_seconds):
            return LoadedProposal(
                name=self.name,
                status=EXPIRED,
                proposal=data,
                source_hash=source_hash,
                warnings=["proposal_expired"],
                loaded_at=loaded_at,
            )

        source = data.get("source") if isinstance(data.get("source"), dict) else {}
        idempotency_key = source.get("idempotency_key") if source else None
        return LoadedProposal(
            name=self.name,
            status="loaded",
            proposal=data,
            source_hash=source_hash,
            source_idempotency_key=str(idempotency_key) if idempotency_key is not None else None,
            loaded_at=loaded_at,
        )


def _parse_date(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.strptime(value.strip(), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    if parsed > _utc_now(None) + timedelta(days=1):
        return None
    return parsed


def load_proposal(
    provider: ClassParameterProvider,
    *,
    mode: str,
    now: float | None = None,
) -> LoadedProposal:
    """按模式读取提案；``off`` 时保证零文件 IO。"""

    normalized_mode = str(mode or "shadow").strip().lower()
    if normalized_mode == "off" or provider.name == NullClassParameterProvider.name:
        result = NullClassParameterProvider().load(now=now)
        result.name = provider.name if normalized_mode == "off" else "none"
        result.mode = normalized_mode
        if normalized_mode == "off" and provider.name != "none":
            result.warnings.append("provider_disabled_by_mode_off")
        return result

    result = provider.load(now=now)
    result.mode = normalized_mode
    return result


def _is_real_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _flatten_multiplier_proposal(classes: Any) -> dict[str, Any] | None:
    """把 ``classes.<class>.budget_weight_multiplier`` 摊平为 class→原始值。"""

    if not isinstance(classes, Mapping):
        return None
    result: dict[str, Any] = {}
    for klass, entry in classes.items():
        name = str(klass).strip().lower()
        if name not in KNOWN_CLASSES:
            continue
        if isinstance(entry, Mapping) and "budget_weight_multiplier" in entry:
            result[name] = entry.get("budget_weight_multiplier")
    return result or None


def _validate_quota_segment(
    proposal: Mapping[str, Any],
    *,
    hard_caps: Mapping[str, int],
    total_slots: int,
) -> dict[str, Any]:
    if "slot_group_quotas" not in proposal or proposal.get("slot_group_quotas") is None:
        return _empty_segment(False)

    raw = proposal.get("slot_group_quotas")
    segment = _empty_segment(True)
    errors: list[str] = []
    warnings: list[str] = []
    candidate: dict[str, int] = {}

    if not isinstance(raw, Mapping):
        errors.append("slot_group_quotas_not_object")
        segment.update(valid=False, errors=errors, warnings=warnings, value=None)
        return segment

    for group in KNOWN_GROUPS:
        if group not in raw:
            errors.append(f"missing_group:{group}")
            continue
        value = raw.get(group)
        if not _is_real_int(value):
            errors.append(f"quota_not_integer:{group}")
            continue
        number = int(value)
        if number < 0 or number > total_slots:
            errors.append(f"quota_out_of_range:{group}={number}")
        candidate[group] = number

    for group in raw:
        if str(group) not in KNOWN_GROUPS:
            warnings.append(f"unknown_group_ignored:{group}")

    if len(candidate) == len(KNOWN_GROUPS) and all(_is_real_int(raw.get(g)) for g in KNOWN_GROUPS):
        if sum(candidate.values()) != total_slots:
            errors.append(f"quota_sum_must_equal_{total_slots}")
        for group in KNOWN_GROUPS:
            cap = int(hard_caps.get(group, total_slots))
            if candidate[group] > cap:
                errors.append(f"quota_exceeds_hard_cap:{group}={candidate[group]}>{cap}")

    segment["valid"] = not errors
    segment["errors"] = errors
    segment["warnings"] = warnings
    segment["value"] = candidate if candidate else None
    return segment


def _validate_weight_segment(proposal: Mapping[str, Any]) -> dict[str, Any]:
    if "classes" not in proposal or proposal.get("classes") is None:
        return _empty_segment(False)

    raw_classes = proposal.get("classes")
    segment = _empty_segment(True)
    errors: list[str] = []
    multipliers: dict[str, float] = {}
    warnings: list[str] = []

    if not isinstance(raw_classes, Mapping):
        segment.update(valid=False, errors=["classes_not_object"], value=None)
        return segment

    for klass, entry in raw_classes.items():
        name = str(klass).strip().lower()
        if name not in KNOWN_CLASSES:
            warnings.append(f"unknown_class_ignored:{name}")
            continue
        if not isinstance(entry, Mapping) or "budget_weight_multiplier" not in entry:
            errors.append(f"missing_multiplier:{name}")
            continue
        value = entry.get("budget_weight_multiplier")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(f"multiplier_not_number:{name}")
            continue
        number = float(value)
        if not math.isfinite(number):
            errors.append(f"multiplier_not_finite:{name}")
            continue
        clamped = max(WEIGHT_BOUND_MIN, min(WEIGHT_BOUND_MAX, number))
        if clamped != number:
            warnings.append(f"multiplier_clamped:{name}:{number}->{clamped}")
        multipliers[name] = round(clamped, 6)

    segment["valid"] = not errors
    segment["errors"] = errors
    segment["warnings"] = warnings
    segment["value"] = multipliers if multipliers else {}
    return segment


def _aggregate_status(
    quota_seg: Mapping[str, Any],
    weight_seg: Mapping[str, Any],
    *,
    mode: str,
) -> str:
    present = [
        name for name, seg in (("quota", quota_seg), ("weights", weight_seg)) if seg.get("present")
    ]
    invalid = [
        name
        for name, seg in (("quota", quota_seg), ("weights", weight_seg))
        if seg.get("present") and not seg.get("valid")
    ]

    if not present:
        return NO_PROPOSAL

    all_invalid = len(invalid) == len(present)
    if all_invalid:
        if "quota" in invalid and "weights" in invalid:
            return INVALID_PARAMETERS
        if "quota" in invalid:
            return INVALID_QUOTA
        return INVALID_WEIGHTS

    if invalid:
        return VALIDATED_SHADOW_PARTIAL if mode == "shadow" else PARTIAL_APPLIED

    return VALIDATED_SHADOW if mode == "shadow" else APPLIED


def _iso_now(now: float | None) -> str:
    return _iso(_utc_now(now))


def resolve_effective_policy(
    *,
    result: LoadedProposal,
    mode: str,
    base_group_quotas: Mapping[str, int],
    base_budget_weights: Mapping[str, float],
    group_hard_caps: Mapping[str, int],
    static_quota_source: str = "default",
    total_slots: int = 5,
    k_class_overlap_active: bool = False,
    allow_k_class_overlap: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """校验提案段并生成 effective policy 与完整审计对象。"""

    normalized_mode = str(mode or "shadow").strip().lower()
    if result.name == "none":
        normalized_mode = "off"

    proposal = result.proposal if isinstance(result.proposal, dict) else {}
    warnings = list(result.warnings or [])
    quota_seg = _empty_segment(False)
    weight_seg = _empty_segment(False)

    effective_quotas = {str(k): int(v) for k, v in base_group_quotas.items()}
    effective_weights = {str(k): float(v) for k, v in base_budget_weights.items()}
    applied_segments: list[str] = []
    quota_source = static_quota_source
    status = result.status

    common_audit = {
        "name": result.name,
        "mode": normalized_mode,
        "schema": proposal.get("schema") if proposal else None,
        "as_of": proposal.get("as_of") if proposal else None,
        "generated_at": proposal.get("generated_at") if proposal else None,
        "source_hash": result.source_hash,
        "source_idempotency_key": result.source_idempotency_key,
        "static_quota_source": static_quota_source,
        "proposed_slot_group_quotas": (proposal.get("slot_group_quotas") if proposal else None),
        "proposed_budget_weight_multipliers": _flatten_multiplier_proposal(
            proposal.get("classes") if proposal else None
        ),
        "evaluated_at": _iso_now(now),
    }

    if normalized_mode == "off" or result.name == "none":
        status = DISABLED
    elif result.status in PROPOSAL_LEVEL_STATUSES or result.status != "loaded":
        # 提案级错误：不解析、不应用任何段。
        status = result.status if result.status in PROPOSAL_LEVEL_STATUSES else ERROR
    else:
        quota_seg = _validate_quota_segment(
            proposal,
            hard_caps=group_hard_caps,
            total_slots=total_slots,
        )
        weight_seg = _validate_weight_segment(proposal)
        for seg in (quota_seg, weight_seg):
            warnings.extend(str(message) for message in seg.get("warnings", []))

        status = _aggregate_status(quota_seg, weight_seg, mode=normalized_mode)

        overlap_blocked = (
            normalized_mode == "enforce"
            and bool(k_class_overlap_active)
            and not bool(allow_k_class_overlap)
        )
        if k_class_overlap_active:
            warning = "CYCLE_DOUBLE_COUNT_RISK"
            if normalized_mode == "shadow":
                warning += ":shadow_only_enforce_would_block"
            elif allow_k_class_overlap:
                warning += ":explicit_overlap_override"
            warnings.append(warning)

        if overlap_blocked:
            status = BLOCKED_DOUBLE_COUNT
        elif normalized_mode == "enforce":
            if quota_seg.get("valid") and quota_seg.get("present"):
                quota_seg["applied"] = True
                applied_segments.append("slot_group_quotas")
                value = quota_seg.get("value") or {}
                effective_quotas.update({k: int(v) for k, v in value.items() if k in KNOWN_GROUPS})
                quota_source = "provider_enforce"
            if weight_seg.get("valid") and weight_seg.get("present"):
                weight_seg["applied"] = True
                applied_segments.append("budget_weights")
                multipliers = weight_seg.get("value") or {}
                for klass, multiplier in multipliers.items():
                    if klass in effective_weights:
                        effective_weights[klass] = round(
                            effective_weights[klass] * float(multiplier), 6
                        )

    segments = {
        "slot_group_quotas": quota_seg,
        "budget_weights": weight_seg,
    }

    audit = {
        **common_audit,
        "status": status,
        "segments": segments,
        "applied_segments": applied_segments,
        "effective_slot_group_quotas": effective_quotas,
        "effective_budget_weights": effective_weights,
        "group_quotas": effective_quotas,
        "budget_weights": effective_weights,
        "quota_source": quota_source,
        "warnings": list(dict.fromkeys(warnings)),
    }
    return audit


def to_audit_dict(resolution: Mapping[str, Any]) -> dict[str, Any]:
    """返回可 JSON 序列化、可直接放入 snapshot 的审计对象。"""

    allowed_keys = (
        "name",
        "mode",
        "status",
        "schema",
        "as_of",
        "generated_at",
        "source_hash",
        "source_idempotency_key",
        "segments",
        "static_quota_source",
        "effective_slot_group_quotas",
        "effective_budget_weights",
        "proposed_slot_group_quotas",
        "proposed_budget_weight_multipliers",
        "warnings",
        "evaluated_at",
        "applied_segments",
        "quota_source",
    )
    result = {key: resolution[key] for key in allowed_keys if key in resolution}
    # 同时保留 SPEC 中的短键，方便 trader/API 内部使用；API 输出时可按需裁剪。
    return result


def build_configured_provider(
    env: Mapping[str, str] | None = None,
) -> tuple[ClassParameterProvider, list[str]]:
    """从 env 构造 Provider；未知名称安全回退 none。"""

    source = env if env is not None else os.environ
    name = str(source.get("V15_CLASS_PARAM_PROVIDER", "none") or "none").strip().lower()
    warnings: list[str] = []

    if name == "none" or not name:
        return NullClassParameterProvider(), warnings

    if name != "file":
        warnings.append(f"unknown_provider:{name}:fallback_none")
        return NullClassParameterProvider(), warnings

    path = str(source.get("V15_CLASS_PARAM_PROPOSAL_PATH", "") or "").strip()
    if not path:
        warnings.append("provider_path_missing:fallback_none")
        return NullClassParameterProvider(), warnings

    try:
        max_age_days = int(source.get("V15_CLASS_PARAM_MAX_AGE_DAYS", DEFAULT_MAX_AGE_DAYS))
    except (TypeError, ValueError):
        max_age_days = DEFAULT_MAX_AGE_DAYS
        warnings.append("invalid_max_age_days_using_default")

    return JsonFileClassParameterProvider(path, max_age_days=max_age_days), warnings


def configured_mode(env: Mapping[str, str] | None = None) -> str:
    source = env if env is not None else os.environ
    mode = str(source.get("V15_CLASS_PARAM_MODE", "shadow") or "shadow").strip().lower()
    if mode not in {"off", "shadow", "enforce"}:
        return "shadow"
    return mode
