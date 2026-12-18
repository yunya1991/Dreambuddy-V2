# -*- coding: utf-8 -*-
"""valuation_forward.v1 假设包校验原语。仅使用标准库。"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timezone
from typing import Any, Dict, Mapping, Optional

from .errors import ForwardValidationError

ASSUMPTION_SCHEMA = "valuation_forward.assumption.v1"
RESULT_SCHEMA = "valuation_forward.v1"
SUPPLY_BASES = {"circulating", "fully_diluted"}
DRIVER_STATUSES = {"recomputed", "registered_only", "subjective"}
FORBIDDEN_FIELDS = {
    "action",
    "order",
    "orders",
    "order_action",
    "side",
    "signal",
    "trade_signal",
    "position",
    "position_size",
    "target_position",
    "target_weight",
    "entry_price",
    "exit_price",
    "exit_rule",
    "exit_rules",
    "stop_loss",
    "take_profit",
    "allowed",
    "allowed_list",
    "undervalued_score",
    "valuation_v2_score",
}
ROOT_FIELDS = {
    "schema",
    "asset",
    "as_of",
    "target_date",
    "currency",
    "model_version",
    "assumption_version",
    "author",
    "approver",
    "supply_basis",
    "market_snapshot",
    "sources",
    "scenarios",
    "falsification_triggers",
    "review_at",
    "calibration",
    "outcome_scoring",
}
SCENARIO_FIELDS = {
    "name",
    "probability",
    "valuation_method",
    "driver_chain_status",
    "drivers",
    "target_market_cap",
    "future_supply",
    "supply_basis",
    "target_price",
    "total_return",
    "source_ids",
    "rationale",
    "probability_rationale",
    "falsification_triggers",
    "review_at",
    "narrative",
    "downside_drivers",
}
MARKET_SNAPSHOT_FIELDS = {
    "price",
    "market_cap",
    "circulating_supply",
    "fully_diluted_supply",
    "fdv",
    "source_ids",
}
DRIVER_FIELDS = {"name", "formula_id", "inputs", "source_ids"}
SOURCE_FIELDS = {
    "id",
    "title",
    "provenance",
    "url",
    "source_url",
    "publisher",
    "published_at",
    "first_visible_at",
    "retrieved_at",
    "observed_at",
    "revised_at",
    "vintage_id",
    "revision_id",
    "evidence_type",
}
TRIGGER_FIELDS = {
    "metric",
    "threshold",
    "source_ids",
    "rationale",
    "review_action",
    "observed_at",
}
CALIBRATION_FIELDS = {"sample_count"}
OUTCOME_SCORING_FIELDS = {
    "schema",
    "category_names",
    "return_boundaries",
    "return_basis",
    "boundary_convention",
}
OUTCOME_SCORING_SCHEMA = "valuation_forward.outcome_scoring.v1"
OUTCOME_BOUNDARY_CONVENTION = "lower_bound_inclusive_upper_bound_exclusive_except_last"
RETURN_COVERAGE_FIELDS = {
    "price_supply_start",
    "price_supply_end",
    "issuance_dilution_start",
    "issuance_dilution_end",
    "supply_path_includes_issuance_and_unlocks",
    "non_overlap_basis",
}
TOTAL_RETURN_FIELDS = {"status", "basis", "expected_return", "components", "coverage", "reason"}
DATA_QUALITY_FIELDS = {
    "strict_pit_eligible",
    "degraded",
    "source_ids",
    "observations",
    "pit_warnings",
    "is_imputed",
    "as_of",
    "asset",
    "snapshot_at",
}
OBSERVATION_FIELDS = {
    "value",
    "data_at",
    "source",
    "age_days",
    "stale",
    "same_day_conflict",
    "conflict",
    "conflicting_values",
    "conflicting_sources",
    "is_imputed",
    "pit_eligible",
    "pit_warning",
    "provenance",
    "vintage_evidence",
}
OBSERVATION_PROVENANCE_FIELDS = {"sub_category", "metric_name", "business_timestamp"}
VINTAGE_EVIDENCE_FIELDS = {
    "vintage_id",
    "source_id",
    "first_visible_at",
    "retrieved_at",
    "revised_at",
    "revision_id",
}
RETURN_COMPONENTS = {
    "staking_yield",
    "issuance_dilution",
    "transaction_costs",
    "taxes",
}


def fail(path: str, message: str) -> None:
    raise ForwardValidationError(f"{path}: {message}")


def object_value(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        fail(path, "must be an object")
    return value


def reject_forbidden_fields_deep(value: Any, path: str = "input") -> None:
    """递归阻止交易动作/仓位字段藏在来源、驱动或其他嵌套对象中。"""
    if isinstance(value, Mapping):
        forbidden = set(value) & FORBIDDEN_FIELDS
        if forbidden:
            fail(path, f"forbidden field(s): {sorted(forbidden)}")
        for key, item in value.items():
            reject_forbidden_fields_deep(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            reject_forbidden_fields_deep(item, f"{path}[{index}]")


def validate_data_quality(
    value: Any, path: str = "data_quality", *, as_of: str | None = None
) -> None:
    """封闭只读行情质量 schema，同时递归阻止交易动作字段。"""
    reject_forbidden_fields_deep(value, path)
    if not isinstance(value, Mapping):
        fail(path, "must be an object")
    reject_unknown_fields(value, DATA_QUALITY_FIELDS, path)
    if as_of:
        cutoff = as_of_cutoff(as_of)
        if value.get("as_of") is not None and value["as_of"] != as_of:
            fail(f"{path}.as_of", f"must match forecast as_of={as_of}")
        if (
            value.get("snapshot_at") is not None
            and iso_datetime(value["snapshot_at"], f"{path}.snapshot_at") > cutoff
        ):
            fail(f"{path}.snapshot_at", f"must not be after as_of={as_of}")
    observations = value.get("observations")
    if observations is None:
        if value.get("strict_pit_eligible") is True:
            fail(f"{path}.observations", "required for strict PIT eligibility")
        return
    if not isinstance(observations, Mapping):
        fail(f"{path}.observations", "must be an object")
    for field, observation in observations.items():
        observation_path = f"{path}.observations.{field}"
        if observation is None:
            continue
        if not isinstance(observation, Mapping):
            fail(observation_path, "must be an object or null")
        reject_unknown_fields(observation, OBSERVATION_FIELDS, observation_path)
        if as_of:
            if (
                observation.get("data_at") is not None
                and iso_date(observation["data_at"], f"{observation_path}.data_at") > as_of
            ):
                fail(f"{observation_path}.data_at", f"must not be after as_of={as_of}")
        provenance = observation.get("provenance")
        if provenance is not None:
            if not isinstance(provenance, Mapping):
                fail(f"{observation_path}.provenance", "must be an object")
            reject_unknown_fields(
                provenance, OBSERVATION_PROVENANCE_FIELDS, f"{observation_path}.provenance"
            )
            business_timestamp = provenance.get("business_timestamp")
            if as_of and business_timestamp is not None:
                if isinstance(business_timestamp, bool) or not isinstance(
                    business_timestamp, (int, float, str)
                ):
                    fail(
                        f"{observation_path}.provenance.business_timestamp",
                        "must be a Unix timestamp or ISO date/datetime",
                    )
                if isinstance(business_timestamp, (int, float)):
                    try:
                        business_day = datetime.fromtimestamp(
                            float(business_timestamp), tz=timezone.utc
                        ).date()
                    except (OverflowError, OSError, ValueError):
                        fail(
                            f"{observation_path}.provenance.business_timestamp",
                            "must be a valid Unix timestamp",
                        )
                else:
                    try:
                        business_day = date.fromisoformat(
                            iso_date(
                                business_timestamp,
                                f"{observation_path}.provenance.business_timestamp",
                            )
                        )
                    except ForwardValidationError:
                        business_day = iso_datetime(
                            business_timestamp,
                            f"{observation_path}.provenance.business_timestamp",
                        ).date()
                if business_day.isoformat() > as_of:
                    fail(
                        f"{observation_path}.provenance.business_timestamp",
                        f"must not be after as_of={as_of}",
                    )
        vintage = observation.get("vintage_evidence")
        if vintage is not None:
            if not isinstance(vintage, Mapping):
                fail(f"{observation_path}.vintage_evidence", "must be an object")
            reject_unknown_fields(
                vintage, VINTAGE_EVIDENCE_FIELDS, f"{observation_path}.vintage_evidence"
            )
            for required in ("vintage_id", "source_id", "first_visible_at", "retrieved_at"):
                text(vintage.get(required), f"{observation_path}.vintage_evidence.{required}")
            if not vintage.get("revision_id") and not vintage.get("revised_at"):
                fail(
                    f"{observation_path}.vintage_evidence",
                    "revision_id or revised_at is required",
                )
            if as_of:
                cutoff = as_of_cutoff(as_of)
                for field in ("first_visible_at", "retrieved_at", "revised_at"):
                    if (
                        vintage.get(field) is not None
                        and iso_datetime(
                            vintage[field], f"{observation_path}.vintage_evidence.{field}"
                        )
                        > cutoff
                    ):
                        fail(
                            f"{observation_path}.vintage_evidence.{field}",
                            f"must not be after as_of={as_of}",
                        )
        if value.get("strict_pit_eligible") is True or observation.get("pit_eligible") is True:
            if vintage is None:
                fail(
                    f"{observation_path}.vintage_evidence",
                    "complete vintage evidence is required for strict PIT eligibility",
                )
            if observation.get("pit_eligible") is not True:
                fail(f"{observation_path}.pit_eligible", "must be true with vintage evidence")
    if value.get("strict_pit_eligible") is True:
        if not as_of:
            fail(path, "as_of is required to verify strict PIT evidence")
        for required in ("price", "market_cap", "circulating_supply"):
            observation = observations.get(required) if isinstance(observations, Mapping) else None
            if not isinstance(observation, Mapping):
                fail(f"{path}.observations.{required}", "required for strict PIT eligibility")


def reject_unknown_fields(value: Mapping[str, Any], allowed: set[str], path: str) -> None:
    reject_forbidden_fields_deep(value, path)
    unknown = set(value) - allowed
    if unknown:
        fail(path, f"unknown field(s): {sorted(unknown)}")


def number(
    value: Any,
    path: str,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float:
    if isinstance(value, bool) or value is None:
        fail(path, "must be a finite number")
    try:
        result = float(value)
    except (TypeError, ValueError):
        fail(path, "must be a finite number")
    if not math.isfinite(result):
        fail(path, "must be finite")
    if positive and result <= 0:
        fail(path, "must be greater than zero")
    if nonnegative and result < 0:
        fail(path, "must be non-negative")
    return result


def optional_number(value: Any, path: str, *, positive: bool = False) -> Optional[float]:
    if value is None:
        return None
    return number(value, path, positive=positive)


def text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        fail(path, "must be a non-empty string")
    return value.strip()


def iso_date(value: Any, path: str) -> str:
    raw = text(value, path)
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        fail(path, "must be a valid ISO date (YYYY-MM-DD)")
    if parsed.isoformat() != raw:
        fail(path, "must use YYYY-MM-DD format")
    return raw


def iso_datetime(value: Any, path: str) -> datetime:
    """RFC3339-like timezone-aware datetime；统一返回 UTC。"""
    raw = text(value, path)
    normalized = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        fail(path, "must be a valid ISO 8601 datetime with timezone")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        fail(path, "must include an explicit timezone")
    return parsed.astimezone(timezone.utc)


def as_of_cutoff(as_of: str) -> datetime:
    return datetime.combine(date.fromisoformat(as_of), time(23, 59, 59), tzinfo=timezone.utc)


def points(value: Any, path: str, *, required: bool = True) -> Optional[Dict[str, float]]:
    if value is None and not required:
        return None
    obj = object_value(value, path)
    unknown = set(obj) - {"low", "mid", "high"}
    if unknown:
        fail(path, f"unknown point field(s): {sorted(unknown)}")
    low = optional_number(obj.get("low"), f"{path}.low", positive=True)
    mid = optional_number(obj.get("mid"), f"{path}.mid", positive=True)
    high = optional_number(obj.get("high"), f"{path}.high", positive=True)
    if low is None or mid is None or high is None:
        fail(path, "low, mid and high are required")
    if not low <= mid <= high:
        fail(path, "requires low <= mid <= high")
    return {"low": low, "mid": mid, "high": high}


def source_ids(value: Any, path: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        fail(path, "must be an array of source ids")
    return list(dict.fromkeys(text(item, f"{path}[{i}]") for i, item in enumerate(value)))
