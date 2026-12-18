# -*- coding: utf-8 -*-
"""到期预测的独立评分数学与资格门禁；仅使用标准库。

本模块只汇总已经到期且可评分的记录，不拟合校准器、不回写原预测，也不
根据结果调整模型。``min_samples=30`` 只是数学上的最低样本检查，不是统计
充分性、预注册要求或上线批准阈值；任何真实校准/上线结论仍需满足预先批准
的样本设计、PIT/vintage、样本外稳定性和增量价值门禁。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any

from .contracts import as_of_cutoff, validate_data_quality
from .errors import ForwardValidationError

# 30 只是数学最低样本检查，不是统计充分性或上线批准阈值。
DEFAULT_MIN_SAMPLES = 30
PROBABILITY_SUM_TOLERANCE = 1e-9
AUDIT_FIELDS = (
    "horizon_days",
    "asset",
    "model_version",
    "assumption_version",
    "scoring_contract_sha256",
)
_GROUP_KEY_TYPE = tuple[int, str, str, str, str]
OUTCOME_ENVELOPE_SCHEMA = "valuation_forward.outcome.v1"
OUTCOME_SCORING_SCHEMA = "valuation_forward.outcome_scoring.v1"
SHADOW_ARTIFACT_SCHEMA = "valuation_forward.shadow.v1"
FORECAST_SCHEMA = "valuation_forward.v1"
OUTCOME_SCORING_FIELDS = {
    "schema",
    "category_names",
    "return_boundaries",
    "return_basis",
    "boundary_convention",
}
TARGET_PRICE_FIELDS = {"low", "mid", "high"}
OUTCOME_BOUNDARY_CONVENTION = "lower_bound_inclusive_upper_bound_exclusive_except_last"
DEFAULT_ALLOWED_ASSETS = ("BTC", "ETH", "SOL")
DEFAULT_HORIZONS_DAYS = (90, 180, 365)
MAX_ENTRY_DELAY_DAYS = 3
OUTCOME_POLICY = {
    "schema": "valuation_forward.outcome_policy.v1",
    "horizons_days": list(DEFAULT_HORIZONS_DAYS),
    "allowed_assets": list(DEFAULT_ALLOWED_ASSETS),
    "entry_after_as_of_only": True,
    "max_entry_delay_calendar_days": MAX_ENTRY_DELAY_DAYS,
    "exit_on_or_after_as_of_plus_horizon": True,
    "return_basis": "entry_to_exit_price_return",
    "missing_exit": "unresolved_not_zero_return",
    "boundary_convention": OUTCOME_BOUNDARY_CONVENTION,
}


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        as_float = float(value)
        if math.isfinite(as_float) and Decimal(str(as_float)) == value:
            # Compatible with the original artifact canonical JSON for ordinary
            # decimal literals.  High-precision artifact values must not be
            # silently collapsed into a digest collision.
            return as_float
        raise ValueError("high-precision Decimal requires raw-artifact digest verification")
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _canonical_digest(value: Any) -> str:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_outcome_json(path: str | Path) -> Any:
    """Load an outcome envelope/artifact without losing decimal price precision."""
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal)


DEFAULT_OUTCOME_POLICY_SHA256 = _canonical_digest(OUTCOME_POLICY)


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _validate_binary_outcome(outcome: Any, name: str = "outcome") -> int:
    if isinstance(outcome, bool):
        raise ValueError(f"{name} must be 0 or 1")
    value = _finite_number(outcome, name)
    if value not in (0.0, 1.0):
        raise ValueError(f"{name} must be 0 or 1")
    return int(value)


def _validate_probability(probability: Any, name: str = "probability") -> float:
    value = _finite_number(probability, name)
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1")
    return value


def _validate_probabilities(probabilities: Any) -> list[float]:
    if isinstance(probabilities, (str, bytes)) or not isinstance(probabilities, Sequence):
        raise ValueError("probabilities must be a non-empty sequence")
    if len(probabilities) < 2:
        raise ValueError("probabilities must contain at least two ordered categories")

    values = [
        _validate_probability(raw, f"probabilities[{index}]")
        for index, raw in enumerate(probabilities)
    ]
    if abs(math.fsum(values) - 1.0) > PROBABILITY_SUM_TOLERANCE:
        raise ValueError(
            f"probabilities must sum to 1 within {PROBABILITY_SUM_TOLERANCE:g}, "
            f"got {math.fsum(values):.12g}"
        )
    return values


def _validate_observed_index(
    observed_index: Any, category_count: int, name: str = "observed_index"
) -> int:
    if isinstance(observed_index, bool) or not isinstance(observed_index, int):
        raise ValueError(f"{name} must be an integer category index")
    if not 0 <= observed_index < category_count:
        raise ValueError(f"{name} must be between 0 and {category_count - 1}")
    return observed_index


def brier_score(probability: Any, outcome: Any) -> float:
    """返回二元 Brier 分数 ``(p-y)^2``，越小越好。"""
    p = _validate_probability(probability)
    y = _validate_binary_outcome(outcome)
    return (p - y) ** 2


def ordered_rps(probabilities: Sequence[float], observed_index: int) -> float:
    """返回有序类别 RPS。

    对 K 个有序类别，令 ``P_k`` 为前 k 类累积预测概率、``O_k`` 为对应的
    累积 one-hot 结果，则 ``RPS = sum_{k=1}^{K-1}(P_k-O_k)^2 / (K-1)``。
    类别顺序由调用方保证，本函数不排序、不交换类别。
    """
    values = _validate_probabilities(probabilities)
    observed = _validate_observed_index(observed_index, len(values))

    cumulative_probability = 0.0
    cumulative_outcome = 0
    squared_error_sum = 0.0
    for index in range(len(values) - 1):
        cumulative_probability += values[index]
        if index == observed:
            cumulative_outcome = 1
        squared_error_sum += (cumulative_probability - cumulative_outcome) ** 2
    return squared_error_sum / (len(values) - 1)


def interval_coverage(low: Any, high: Any, outcome: Any) -> bool:
    """判断结果是否落入闭区间 ``[low, high]``；端点包含在内。"""
    lower = _finite_number(low, "low")
    upper = _finite_number(high, "high")
    observed = _finite_number(outcome, "outcome")
    if lower > upper:
        raise ValueError("low must be less than or equal to high")
    return lower <= observed <= upper


def climatology_probabilities(
    outcomes: Sequence[int], n_categories: int | None = None
) -> list[float]:
    """返回无平滑的经验类别频率，不注入任何先验或伪造样本。

    ``outcomes`` 中的类别必须是 ``[0, n_categories)`` 内的整数；空历史不能
    产生均匀分布，以免把“没有数据”误当成“各类等概率”。未显式给出
    ``n_categories`` 时，K 取 ``max(2, max(outcomes) + 1)``；若固定任务的
    某些类别在历史中从未出现，调用方必须显式传入完整 K。
    """
    if isinstance(outcomes, (str, bytes)) or not isinstance(outcomes, Sequence):
        raise ValueError("outcomes must be a non-empty sequence of category indices")
    if not outcomes:
        raise ValueError("at least one outcome is required for climatology probabilities")
    for index, outcome in enumerate(outcomes):
        if isinstance(outcome, bool) or not isinstance(outcome, int) or outcome < 0:
            raise ValueError(f"outcomes[{index}] must be a non-negative integer category index")

    if n_categories is None:
        category_count = max(2, max(outcomes) + 1)
    else:
        if isinstance(n_categories, bool) or not isinstance(n_categories, int) or n_categories < 2:
            raise ValueError("n_categories must be an integer greater than or equal to 2")
        category_count = n_categories

    counts = [0] * category_count
    for index, outcome in enumerate(outcomes):
        category = _validate_observed_index(outcome, category_count, f"outcomes[{index}]")
        counts[category] += 1
    total = len(outcomes)
    return [count / total for count in counts]


def _record_is_resolved(record: Mapping[str, Any]) -> bool:
    return record.get("observed_index") is not None and record.get("outcome") is not None


@dataclass(frozen=True)
class _PreparedRecord:
    index: int
    probabilities: list[float]
    observed_index: int
    low: float
    high: float
    outcome: float
    coverage_outcome: float


def _validate_audit_key(
    record: Mapping[str, Any],
) -> tuple[_GROUP_KEY_TYPE | None, list[str]]:
    """返回四元组审计键；缺失、空白或类型错误的字段不得进入有效组。"""
    invalid_fields: list[str] = []
    horizon = record.get("horizon_days")
    if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon < 1:
        invalid_fields.append("horizon_days")

    text_values: list[str] = []
    for field in ("asset", "model_version", "assumption_version", "scoring_contract_sha256"):
        value = record.get(field)
        if not isinstance(value, str) or not value.strip():
            invalid_fields.append(field)
        else:
            text_values.append(value.strip())

    contract_digest = record.get("scoring_contract_sha256")
    if isinstance(contract_digest, str) and not re.fullmatch(r"[0-9a-f]{64}", contract_digest):
        invalid_fields.append("scoring_contract_sha256")
    if invalid_fields:
        return None, invalid_fields
    assert isinstance(horizon, int) and len(text_values) == 4
    return (horizon, text_values[0], text_values[1], text_values[2], text_values[3]), []


VINTAGE_FIELDS = {
    "vintage_id",
    "source_id",
    "source_url",
    "source_reference",
    "content_sha256",
    "first_visible_at",
    "retrieved_at",
    "published_at",
    "observed_at",
    "revision_id",
    "revised_at",
}


def _iso_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty ISO datetime with timezone")
    raw = value.strip()
    normalized = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"{field} must be a valid ISO datetime with timezone") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include an explicit timezone")
    return parsed.astimezone(timezone.utc)


def _vintage_failure_reason(value: Any, cutoff: datetime) -> str | None:
    if not isinstance(value, Mapping) or not value:
        return "complete_vintage_evidence_mapping_required"
    unknown = set(value) - VINTAGE_FIELDS
    if unknown:
        return f"unknown_vintage_field(s):{sorted(unknown)}"
    for field in ("vintage_id", "source_id"):
        if not isinstance(value.get(field), str) or not value[field].strip():
            return f"{field}_required"
    if not value.get("revision_id") and not value.get("revised_at"):
        return "revision_id_or_revised_at_required"
    if "revision_id" in value and value.get("revision_id") is not None:
        if not isinstance(value["revision_id"], str) or not value["revision_id"].strip():
            return "revision_id_must_be_non_empty_string"

    parsed: dict[str, datetime] = {}
    for field in (
        "first_visible_at",
        "retrieved_at",
        "published_at",
        "observed_at",
        "revised_at",
    ):
        if field not in value or value[field] is None:
            if field in ("first_visible_at", "retrieved_at"):
                return f"{field}_required"
            continue
        try:
            parsed[field] = _iso_datetime(value[field], f"vintage_evidence.{field}")
        except ValueError as exc:
            return str(exc)
        if parsed[field] > cutoff:
            return f"{field}_must_not_be_after_scoring_as_of"

    first_visible = parsed["first_visible_at"]
    retrieved = parsed["retrieved_at"]
    if retrieved < first_visible:
        return "retrieved_at_must_not_be_earlier_than_first_visible_at"
    if "published_at" in parsed and first_visible < parsed["published_at"]:
        return "first_visible_at_must_not_be_earlier_than_published_at"
    if "revised_at" in parsed and parsed["revised_at"] < first_visible:
        return "revised_at_must_not_be_earlier_than_first_visible_at"
    return None


def _validate_forecast_audit_times(forecast: Mapping[str, Any]) -> None:
    as_of = str(forecast.get("as_of", ""))
    cutoff = as_of_cutoff(as_of)

    def check(triggers: Any, path: str) -> None:
        if triggers is None:
            return
        if not isinstance(triggers, Sequence) or isinstance(triggers, (str, bytes)):
            raise ValueError(f"{path} must be a sequence")
        for index, trigger in enumerate(triggers):
            if not isinstance(trigger, Mapping):
                raise ValueError(f"{path}[{index}] must be an object")
            if trigger.get("observed_at") is not None:
                observed = _iso_datetime(trigger["observed_at"], f"{path}[{index}].observed_at")
                if observed > cutoff:
                    raise ValueError(f"{path}[{index}].observed_at is after forecast as_of")

    check(forecast.get("falsification_triggers"), "forecast.falsification_triggers")
    scenarios = forecast.get("scenarios")
    if isinstance(scenarios, Sequence) and not isinstance(scenarios, (str, bytes)):
        for index, scenario in enumerate(scenarios):
            if isinstance(scenario, Mapping):
                check(
                    scenario.get("falsification_triggers"),
                    f"forecast.scenarios[{index}].falsification_triggers",
                )


def _validate_forecast_pit(artifact: Mapping[str, Any], forecast: Mapping[str, Any]) -> None:
    """Inherit the original forecast's PIT eligibility; outcome vintage is not enough."""
    _validate_forecast_audit_times(forecast)
    quality = artifact.get("data_quality")
    if not isinstance(quality, Mapping) or quality.get("strict_pit_eligible") is not True:
        raise ValueError(
            "artifact.data_quality.strict_pit_eligible=true is required for strict scoring"
        )
    as_of = str(forecast.get("as_of", ""))
    try:
        validate_data_quality(quality, as_of=as_of)
    except ForwardValidationError as exc:
        raise ValueError(f"invalid original forecast data_quality: {exc}") from exc
    observations = quality.get("observations")
    assert isinstance(observations, Mapping)
    cutoff = as_of_cutoff(as_of)
    for field in ("price", "market_cap", "circulating_supply"):
        observation = observations[field]
        assert isinstance(observation, Mapping)
        if observation.get("pit_eligible") is not True:
            raise ValueError(f"forecast observation {field}.pit_eligible must be true")
        reason = _vintage_failure_reason(observation.get("vintage_evidence"), cutoff)
        if reason is not None:
            raise ValueError(f"invalid forecast {field}.vintage_evidence: {reason}")
        vintage = observation["vintage_evidence"]
        source = observation.get("source")
        if not isinstance(source, str) or not source.strip():
            raise ValueError(f"forecast observation {field}.source is required")
        if vintage["source_id"].strip() != source.strip():
            raise ValueError(
                f"forecast {field}.vintage_evidence.source_id must match observation.source"
            )


def _validate_outcome_vintage_binding(
    envelope: Mapping[str, Any],
    *,
    entry: Mapping[str, Any],
    exit_point: Mapping[str, Any] | None,
    cutoff: datetime,
) -> None:
    """Bind strict-PIT evidence to the actual entry/exit price sources."""
    legs = [("entry", entry)]
    if exit_point is not None:
        legs.append(("exit", exit_point))
    has_leg_evidence = any(envelope.get(f"{kind}_vintage_evidence") is not None for kind, _ in legs)
    shared = envelope.get("vintage_evidence")
    if has_leg_evidence and shared is not None:
        raise ValueError(
            "vintage_evidence cannot be combined with entry/exit_vintage_evidence; "
            "use either one shared source or explicit per-leg evidence"
        )
    for kind, point in legs:
        evidence = envelope.get(f"{kind}_vintage_evidence") if has_leg_evidence else shared
        field = f"{kind}_vintage_evidence" if has_leg_evidence else "vintage_evidence"
        reason = _vintage_failure_reason(evidence, cutoff)
        if reason is not None:
            raise ValueError(f"invalid {field}: {reason}")
        if point.get("source_id") and evidence["source_id"].strip() != point["source_id"].strip():
            raise ValueError(
                f"{field}.source_id must match {kind}.source_id "
                f"({point['source_id']!r}); provide separate entry/exit vintage evidence "
                "when their price sources differ"
            )


def _pit_failure(record: Mapping[str, Any], index: int) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    if record.get("pit_eligible") is not True:
        failures.append(
            {
                "index": index,
                "field": "pit_eligible",
                "reason": "explicit_pit_eligible_true_required",
            }
        )

    cutoff_raw = record.get("scoring_as_of", record.get("evaluated_at"))
    try:
        cutoff = _iso_datetime(cutoff_raw, "scoring_as_of")
    except ValueError as exc:
        failures.append({"index": index, "field": "scoring_as_of", "reason": str(exc)})
        return failures

    exit_point = (
        {"source_id": record.get("exit_source_id")} if record.get("exit_source_id") else None
    )
    try:
        _validate_outcome_vintage_binding(
            record,
            entry={"source_id": record.get("entry_source_id")},
            exit_point=exit_point,
            cutoff=cutoff,
        )
    except ValueError as exc:
        failures.append({"index": index, "field": "vintage_evidence", "reason": str(exc)})
    return failures


def _unavailable_baseline(
    reason: str,
    *,
    min_history_samples: int,
    history_n: int | None = None,
) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "reason": reason,
        "mean_rps": None,
        "rps_skill_score": None,
        "skill_status": "unavailable",
        "skill_reason": reason,
        "paired_n": None,
        "history_n": history_n,
        "min_history_samples": min_history_samples,
        "min_history_is_not_approval": True,
    }


def _rps_skill(model_score: float, benchmark_score: float) -> tuple[float | None, str, str | None]:
    """技能分 ``1 - model/benchmark``；基准为 0 时不产生无穷或满分。"""
    if benchmark_score == 0.0:
        return None, "unavailable", "benchmark_score_zero"
    return 1.0 - model_score / benchmark_score, "available", None


def _baseline_scores(
    *,
    prepared: list[_PreparedRecord],
    model_mean_rps: float,
    category_count: int,
    group_key: _GROUP_KEY_TYPE,
    group_count: int,
    min_samples: int,
    climatology_outcomes: Sequence[int] | Mapping[Any, Sequence[int]] | None,
    min_climatology_samples: int,
) -> dict[str, dict[str, Any]]:
    n = len(prepared)
    if n < min_samples:
        return {
            "equal_scenario_probabilities": _unavailable_baseline(
                "insufficient_model_samples", min_history_samples=min_climatology_samples
            ),
            "climatology": _unavailable_baseline(
                "insufficient_model_samples", min_history_samples=min_climatology_samples
            ),
        }

    equal_probability = [1.0 / category_count] * category_count
    equal_values = [ordered_rps(equal_probability, item.observed_index) for item in prepared]
    equal_mean = math.fsum(equal_values) / n
    equal_skill, equal_skill_status, equal_skill_reason = _rps_skill(model_mean_rps, equal_mean)
    equal = {
        "status": "available",
        "reason": None,
        "mean_rps": equal_mean,
        "rps_skill_score": equal_skill,
        "skill_status": equal_skill_status,
        "skill_reason": equal_skill_reason,
        "paired_n": n,
        "history_n": None,
        "min_history_samples": min_climatology_samples,
        "min_history_is_not_approval": True,
        "formula": "1 - model_mean_rps / equal_probability_mean_rps",
    }

    history: Any = None
    history_n: int | None = None
    if climatology_outcomes is None:
        climatology = _unavailable_baseline(
            "missing_climatology_outcomes", min_history_samples=min_climatology_samples
        )
    elif group_count > 1 and not isinstance(climatology_outcomes, Mapping):
        climatology = _unavailable_baseline(
            "ambiguous_climatology_history_requires_group_mapping",
            min_history_samples=min_climatology_samples,
        )
    else:
        if isinstance(climatology_outcomes, Mapping):
            if group_key not in climatology_outcomes:
                climatology = _unavailable_baseline(
                    "no_matched_climatology_history_for_group",
                    min_history_samples=min_climatology_samples,
                )
            else:
                history = climatology_outcomes[group_key]
        else:
            history = climatology_outcomes

        if history is not None:
            if isinstance(history, (str, bytes)) or not isinstance(history, Sequence):
                climatology = _unavailable_baseline(
                    "invalid_climatology_outcomes",
                    min_history_samples=min_climatology_samples,
                )
            else:
                history_n = len(history)
                if history_n < min_climatology_samples:
                    climatology = _unavailable_baseline(
                        "insufficient_climatology_outcomes",
                        min_history_samples=min_climatology_samples,
                        history_n=history_n,
                    )
                else:
                    try:
                        climatology_probabilities(history, n_categories=category_count)
                        history_probabilities = climatology_probabilities(
                            history, n_categories=category_count
                        )
                        climatology_values = [
                            ordered_rps(history_probabilities, item.observed_index)
                            for item in prepared
                        ]
                    except ValueError as exc:
                        climatology = _unavailable_baseline(
                            "invalid_climatology_outcomes",
                            min_history_samples=min_climatology_samples,
                            history_n=history_n,
                        )
                        climatology["detail"] = str(exc)
                    else:
                        climatology_mean = math.fsum(climatology_values) / n
                        skill, skill_status, skill_reason = _rps_skill(
                            model_mean_rps, climatology_mean
                        )
                        climatology = {
                            "status": "available",
                            "reason": None,
                            "mean_rps": climatology_mean,
                            "rps_skill_score": skill,
                            "skill_status": skill_status,
                            "skill_reason": skill_reason,
                            "paired_n": n,
                            "history_n": history_n,
                            "min_history_samples": min_climatology_samples,
                            "min_history_is_not_approval": True,
                            "formula": "1 - model_mean_rps / climatology_mean_rps",
                            "history_source": "explicit_call_supplied_not_inferred_from_current_outcomes",
                        }

    return {
        "equal_scenario_probabilities": equal,
        "climatology": climatology,
    }


def _diagnostics_unavailable() -> dict[str, dict[str, Any]]:
    return {
        "reliability": {
            "status": "unavailable",
            "reason": "preregistered_probability_bins_and_minimum_cell_support_required",
        },
        "resolution": {
            "status": "unavailable",
            "reason": "preregistered_outcome_base_rate_and_binning_required",
        },
        "statistical_significance": {
            "status": "unavailable",
            "reason": "significance_test_and_multiple_comparison_plan_not_preregistered",
        },
    }


def _score_group(
    *,
    group_key: _GROUP_KEY_TYPE,
    group_count: int,
    prepared: list[_PreparedRecord],
    input_n: int,
    unresolved_n: int,
    pit_failures: list[dict[str, Any]],
    min_samples: int,
    strict_pit: bool,
    climatology_outcomes: Sequence[int] | Mapping[Any, Sequence[int]] | None,
    min_climatology_samples: int,
    registration_verified: bool = False,
) -> dict[str, Any]:
    n = len(prepared)
    group_key_dict = dict(zip(AUDIT_FIELDS, group_key, strict=True))
    result: dict[str, Any] = {
        "group_key": group_key_dict,
        "n": n,
        "input_n": input_n,
        "unresolved_n": unresolved_n,
        "min_samples": min_samples,
        "status": "insufficient_samples",
        "calibrated": False,
        "strict_calibrated": False,
        "strict_pit": strict_pit,
        "registration_verified": registration_verified,
        "pit_verified": bool(registration_verified and strict_pit and not pit_failures),
        "pit_failures": pit_failures,
        "min_samples_is_not_approval": True,
        "calibration_conclusion": "not_calibrated_insufficient_samples",
        "mean_brier": None,
        "brier_n": 0,
        "mean_rps": None,
        "coverage_rate": None,
        "mean_interval_coverage": None,
        "mean_interval_width": None,
        "category_count": None,
        "baselines": {},
        **_diagnostics_unavailable(),
    }

    category_counts = {len(item.probabilities) for item in prepared}
    if len(category_counts) > 1:
        result["category_count"] = sorted(category_counts)
        result["baselines"] = {
            "equal_scenario_probabilities": _unavailable_baseline(
                "mixed_category_counts_within_group",
                min_history_samples=min_climatology_samples,
            ),
            "climatology": _unavailable_baseline(
                "mixed_category_counts_within_group",
                min_history_samples=min_climatology_samples,
            ),
        }
        if pit_failures or (not strict_pit and n >= min_samples):
            result["status"] = "non_pit_not_calibratable"
            result["calibration_conclusion"] = (
                "descriptive_scores_only_not_strictly_calibrated_without_verified_pit_and_vintage"
            )
        else:
            result["status"] = "invalid_probability_layout"
            result["calibration_conclusion"] = "mixed_category_counts_within_audit_group"
        return result

    category_count = next(iter(category_counts)) if category_counts else None
    result["category_count"] = category_count
    model_mean_rps = 0.0
    if n >= min_samples and category_count is not None:
        rps_values = [ordered_rps(item.probabilities, item.observed_index) for item in prepared]
        brier_values = []
        coverage_values = []
        interval_widths = []
        for item in prepared:
            if len(item.probabilities) == 2:
                binary_outcome = _validate_binary_outcome(item.observed_index, "observed_index")
                brier_values.append(brier_score(item.probabilities[0], 1 - binary_outcome))
            coverage_values.append(
                float(interval_coverage(item.low, item.high, item.coverage_outcome))
            )
            interval_widths.append(item.high - item.low)

        model_mean_rps = math.fsum(rps_values) / n
        coverage_rate = math.fsum(coverage_values) / n
        result.update(
            {
                "mean_rps": model_mean_rps,
                "mean_brier": (
                    math.fsum(brier_values) / len(brier_values) if brier_values else None
                ),
                "brier_n": len(brier_values),
                "coverage_rate": coverage_rate,
                "mean_interval_coverage": coverage_rate,
                "mean_interval_width": math.fsum(interval_widths) / n,
            }
        )

    if category_count is not None:
        result["baselines"] = _baseline_scores(
            prepared=prepared,
            model_mean_rps=model_mean_rps,
            category_count=category_count,
            group_key=group_key,
            group_count=group_count,
            min_samples=min_samples,
            climatology_outcomes=climatology_outcomes,
            min_climatology_samples=min_climatology_samples,
        )
    else:
        result["baselines"] = {
            "equal_scenario_probabilities": _unavailable_baseline(
                "insufficient_model_samples", min_history_samples=min_climatology_samples
            ),
            "climatology": _unavailable_baseline(
                "insufficient_model_samples", min_history_samples=min_climatology_samples
            ),
        }

    if pit_failures or (not strict_pit and n >= min_samples):
        result["status"] = "non_pit_not_calibratable"
        result["calibration_conclusion"] = (
            "descriptive_scores_only_not_strictly_calibrated_without_verified_pit_and_vintage"
        )
    elif n < min_samples:
        result["status"] = "insufficient_samples"
        result["calibration_conclusion"] = "not_calibrated_insufficient_samples"
    else:
        result["status"] = "evaluated"
        result["calibration_conclusion"] = (
            "descriptive_scores_only_not_calibrated_and_not_approved_for_launch"
        )
    return result


def _iso_date(value: Any, field: str) -> date:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty ISO date (YYYY-MM-DD)")
    raw = value.strip()
    try:
        parsed = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{field} must be a valid ISO date") from exc
    if parsed.isoformat() != raw:
        raise ValueError(f"{field} must use YYYY-MM-DD format")
    return parsed


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


ENVELOPE_FIELDS = {
    "schema",
    "artifact_sha256",
    "input_sha256",
    "forecast_sha256",
    "forecast_snapshot",
    "scoring_contract_sha256",
    "scoring_contract",
    "outcome_policy_sha256",
    "forecast_binding",
    "entry",
    "exit",
    "exit_availability",
    "entry_price",
    "entry_date",
    "exit_price",
    "exit_date",
    "probabilities",
    "low",
    "high",
    "outcome",
    "observed_index",
    "evaluated_at",
    "scoring_as_of",
    "pit_eligible",
    "vintage_evidence",
    "entry_vintage_evidence",
    "exit_vintage_evidence",
}
FORECAST_BINDING_FIELDS = {
    "asset",
    "as_of",
    "target_date",
    "horizon_days",
    "model_version",
    "assumption_version",
    "currency",
}
PRICE_POINT_FIELDS = {
    "date",
    "price",
    "currency",
    "quote_unit",
    "series_id",
    "observed_at",
    "published_at",
    "retrieved_at",
    "source_id",
    "source_url",
    "source_reference",
}
EXIT_AVAILABILITY_FIELDS = {
    "schema",
    "series_id",
    "source_id",
    "target_date",
    "first_available_date",
    "query_start",
    "query_end",
    "observations_between_target_and_exit",
    "empty_window_confirmed",
    "source_url",
    "source_reference",
}
FORBIDDEN_ENVELOPE_FIELDS = {
    "action",
    "signal",
    "position_size",
    "target_weight",
    "stop_loss",
    "take_profit",
    "allowed",
    "undervalued_score",
    "exit_rules",
}


def _reject_unknown_fields(value: Mapping[str, Any], allowed: set[str], path: str) -> None:
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"{path} has unknown field(s): {sorted(unknown)}")


def _reject_forbidden_fields_deep(value: Any, path: str = "outcome") -> None:
    if isinstance(value, Mapping):
        forbidden = set(value) & FORBIDDEN_ENVELOPE_FIELDS
        if forbidden:
            raise ValueError(f"{path} has forbidden field(s): {sorted(forbidden)}")
        for key, item in value.items():
            _reject_forbidden_fields_deep(item, f"{path}.{key}")
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for index, item in enumerate(value):
            _reject_forbidden_fields_deep(item, f"{path}[{index}]")


def _sha256_binding(envelope: Mapping[str, Any], field: str, actual: str) -> None:
    supplied = envelope.get(field)
    if supplied is not None and supplied != actual:
        raise ValueError(f"{field} does not match the bound original content")


def _validate_price_point(
    value: Any,
    *,
    kind: str,
    asset: str,
    currency: str,
    cutoff: datetime,
    partial: bool = False,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{kind} price must be an object")
    _reject_unknown_fields(value, PRICE_POINT_FIELDS, kind)
    if partial:
        provided_date = value.get("date")
        provided_price = value.get("price")
        date_missing = provided_date in (None, "")
        price_missing = provided_price in (None, "")
        if (
            date_missing
            and price_missing
            and any(
                value.get(field) not in (None, "")
                for field in (
                    "currency",
                    "quote_unit",
                    "source_id",
                    "source_url",
                    "source_reference",
                )
            )
        ):
            raise ValueError(f"{kind} empty exit cannot carry partial provenance as evidence")
        if date_missing or price_missing:
            if not date_missing:
                day = _iso_date(provided_date, f"{kind}.date")
                if cutoff.date() < day:
                    raise ValueError(f"{kind}.date must not be after scoring cutoff")
            if not price_missing:
                price = _finite_number(provided_price, f"{kind}.price")
                if price <= 0:
                    raise ValueError(f"{kind}.price must be greater than zero")
            for field in ("observed_at", "published_at", "retrieved_at"):
                if value.get(field) is not None:
                    parsed = _iso_datetime(value[field], f"{kind}.{field}")
                    if parsed > cutoff:
                        raise ValueError(f"{kind}.{field} must not be after scoring_as_of")
            return {"partial": True, "date": provided_date, "price": provided_price}
    day = _iso_date(value.get("date"), f"{kind}.date")
    price = _finite_number(value.get("price"), f"{kind}.price")
    exact_price = _exact_number(value.get("price"), f"{kind}.price")
    if price <= 0:
        raise ValueError(f"{kind}.price must be greater than zero")

    point_currency = _required_text(value.get("currency"), f"{kind}.currency")
    if point_currency != currency:
        raise ValueError(f"{kind}.currency must match forecast currency {currency}")
    quote_unit = _required_text(value.get("quote_unit"), f"{kind}.quote_unit")
    normalized_unit = quote_unit.replace(" ", "").upper()
    accepted_units = {currency.upper(), f"{asset.upper()}/{currency.upper()}"}
    if normalized_unit not in accepted_units:
        raise ValueError(f"{kind}.quote_unit must be consistent with {asset} and {currency}")

    source_id = _required_text(value.get("source_id"), f"{kind}.source_id")
    source_url = value.get("source_url")
    source_reference = value.get("source_reference")
    has_url = isinstance(source_url, str) and bool(source_url.strip())
    has_reference = (isinstance(source_reference, str) and bool(source_reference.strip())) or (
        isinstance(source_reference, Mapping) and bool(source_reference)
    )
    if not has_url and not has_reference:
        raise ValueError(f"{kind}.source_url or source_reference is required")

    times: dict[str, datetime] = {}
    for field in ("observed_at", "published_at", "retrieved_at"):
        if value.get(field) is None:
            continue
        parsed = _iso_datetime(value[field], f"{kind}.{field}")
        if parsed > cutoff:
            raise ValueError(f"{kind}.{field} must not be after scoring_as_of")
        times[field] = parsed

    return {
        "date": day,
        "price": price,
        "exact_price": exact_price,
        "currency": point_currency,
        "quote_unit": quote_unit,
        "source_id": source_id,
        "series_id": (
            _required_text(value["series_id"], f"{kind}.series_id")
            if value.get("series_id") is not None
            else None
        ),
        "source_url": source_url,
        "source_reference": source_reference,
        "times": times,
        "raw": dict(value),
    }


def _validate_exit_availability(
    evidence: Any,
    *,
    target_date: str,
    exit_point: Mapping[str, Any],
    cutoff: datetime,
) -> None:
    if not isinstance(evidence, Mapping):
        raise ValueError(
            "exit_availability is required for resolved outcomes: prove this is the "
            "first available exit price in the registered series on/after target_date"
        )
    _reject_unknown_fields(evidence, EXIT_AVAILABILITY_FIELDS, "exit_availability")
    if evidence.get("schema") != "valuation_forward.exit_availability.v1":
        raise ValueError("exit_availability.schema must be valuation_forward.exit_availability.v1")
    if _iso_date(evidence.get("target_date"), "exit_availability.target_date") != target_date:
        raise ValueError("exit_availability.target_date must match forecast target_date")
    if (
        _iso_date(evidence.get("first_available_date"), "exit_availability.first_available_date")
        != exit_point["date"]
    ):
        raise ValueError("exit_availability.first_available_date must match exit.date")
    source_id = _required_text(evidence.get("source_id"), "exit_availability.source_id")
    if source_id != exit_point["source_id"]:
        raise ValueError("exit_availability.source_id must match exit.source_id")
    series_id = _required_text(evidence.get("series_id"), "exit_availability.series_id")
    if not exit_point.get("series_id") or series_id != exit_point["series_id"]:
        raise ValueError("exit_availability.series_id must match exit.series_id")
    query_start = _iso_date(evidence.get("query_start"), "exit_availability.query_start")
    query_end = _iso_date(evidence.get("query_end"), "exit_availability.query_end")
    if query_start > target_date or query_end < exit_point["date"]:
        raise ValueError(
            "exit_availability query interval must cover target_date through exit.date"
        )
    if query_end > cutoff.date():
        raise ValueError("exit_availability.query_end must not be after scoring cutoff")
    count = evidence.get("observations_between_target_and_exit")
    if isinstance(count, bool) or not isinstance(count, int) or count != 0:
        raise ValueError(
            "exit_availability.observations_between_target_and_exit must be 0; "
            "an earlier available observation cannot be skipped"
        )
    if evidence.get("empty_window_confirmed") is not True:
        raise ValueError("exit_availability.empty_window_confirmed must be true")
    source_url = evidence.get("source_url")
    source_reference = evidence.get("source_reference")
    if not (
        (isinstance(source_url, str) and source_url.strip())
        or (isinstance(source_reference, str) and source_reference.strip())
        or (isinstance(source_reference, Mapping) and source_reference)
    ):
        raise ValueError("exit_availability.source_url or source_reference is required")


def _envelope_price(envelope: Mapping[str, Any], kind: str) -> Any:
    nested = envelope.get(kind)
    flat_price = envelope.get(f"{kind}_price")
    flat_date = envelope.get(f"{kind}_date")
    if nested is None and flat_price is None and flat_date is None:
        return None
    if nested is None:
        nested = {}
    if not isinstance(nested, Mapping):
        return nested
    result = dict(nested)
    if flat_price is not None:
        if "price" in result and result["price"] != flat_price:
            raise ValueError(f"conflicting {kind}.price and {kind}_price")
        result["price"] = flat_price
    if flat_date is not None:
        if "date" in result and result["date"] != flat_date:
            raise ValueError(f"conflicting {kind}.date and {kind}_date")
        result["date"] = flat_date
    return result


def _validate_outcome_scoring(
    forecast: Mapping[str, Any],
) -> tuple[Mapping[str, Any], list[Mapping[str, Any]], list[float]]:
    scoring = forecast.get("outcome_scoring")
    if not isinstance(scoring, Mapping):
        raise ValueError("artifact forecast.outcome_scoring is required for formal scoring")
    _reject_unknown_fields(scoring, OUTCOME_SCORING_FIELDS, "outcome_scoring")
    if scoring.get("schema") != OUTCOME_SCORING_SCHEMA:
        raise ValueError(f"outcome_scoring.schema must be {OUTCOME_SCORING_SCHEMA}")
    if scoring.get("return_basis") != "entry_to_exit_price_return":
        raise ValueError("outcome_scoring.return_basis must be entry_to_exit_price_return")
    if scoring.get("boundary_convention") != OUTCOME_BOUNDARY_CONVENTION:
        raise ValueError(
            "outcome_scoring.boundary_convention must be " + OUTCOME_BOUNDARY_CONVENTION
        )

    scenarios = forecast.get("scenarios")
    if not isinstance(scenarios, Sequence) or isinstance(scenarios, (str, bytes)):
        raise ValueError("forecast.scenarios must be an ordered sequence")
    if len(scenarios) < 2 or any(not isinstance(item, Mapping) for item in scenarios):
        raise ValueError("forecast.scenarios must contain at least two mappings")

    names = [_required_text(item.get("name"), "scenario.name") for item in scenarios]
    categories = scoring.get("category_names")
    if not isinstance(categories, Sequence) or isinstance(categories, (str, bytes)):
        raise ValueError("outcome_scoring.category_names must be a sequence")
    if list(categories) != names or len(set(categories)) != len(categories):
        raise ValueError(
            "outcome_scoring.category_names must exactly match scenario order and names"
        )

    raw_boundaries = scoring.get("return_boundaries")
    if not isinstance(raw_boundaries, Sequence) or isinstance(raw_boundaries, (str, bytes)):
        raise ValueError("outcome_scoring.return_boundaries must be a sequence")
    if len(raw_boundaries) != len(scenarios) - 1:
        raise ValueError("outcome_scoring.return_boundaries must contain N-1 values")
    boundaries = [
        _finite_number(item, f"outcome_scoring.return_boundaries[{index}]")
        for index, item in enumerate(raw_boundaries)
    ]
    if any(left >= right for left, right in zip(boundaries, boundaries[1:], strict=False)):
        raise ValueError("outcome_scoring.return_boundaries must be strictly increasing")

    mids = []
    for index, scenario in enumerate(scenarios):
        target_price = scenario.get("target_price")
        if not isinstance(target_price, Mapping):
            raise ValueError(f"scenarios[{index}].target_price is required")
        _reject_unknown_fields(
            target_price, TARGET_PRICE_FIELDS, f"scenarios[{index}].target_price"
        )
        lower = _finite_number(target_price.get("low"), f"scenarios[{index}].target_price.low")
        mid = _finite_number(target_price.get("mid"), f"scenarios[{index}].target_price.mid")
        upper = _finite_number(target_price.get("high"), f"scenarios[{index}].target_price.high")
        if min(lower, mid, upper) <= 0 or not lower <= mid <= upper:
            raise ValueError(
                f"scenarios[{index}].target_price requires positive low <= mid <= high"
            )
        mids.append(mid)
    if any(left >= right for left, right in zip(mids, mids[1:], strict=False)):
        raise ValueError(
            "scenario target_price.mid values must be strictly increasing in category order"
        )

    probabilities = _validate_probabilities([item.get("probability") for item in scenarios])
    return scoring, list(scenarios), probabilities


def _exact_number(value: Any, name: str) -> Fraction:
    """Preserve the caller's numeric literal for boundary classification."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be a finite number")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not number.is_finite():
        raise ValueError(f"{name} must be a finite number")
    return Fraction(number)


def _map_observed_index(outcome: Fraction, boundaries: Sequence[Fraction]) -> int:
    """Map with exact decimal comparisons and no tolerance snapping.

    The frozen convention is lower-bound inclusive / upper-bound exclusive
    except for the last category.  Decimal(str(...)) preserves ordinary
    decimal inputs such as 120 and 0.2 instead of treating 120/100-1 as just
    below 0.2 after a binary floating-point round trip.
    """
    observed = 0
    for boundary in boundaries:
        if outcome < boundary:
            break
        observed += 1
    return observed


def validate_outcome_envelope(
    artifact: Mapping[str, Any],
    envelope: Mapping[str, Any],
    *,
    allowed_assets: Sequence[str] | None = None,
    horizons_days: Sequence[int] | None = None,
    strict_pit: bool = True,
    scoring_as_of: Any = None,
) -> dict[str, Any]:
    """校验并规范化一个到期结果 envelope；不写入 artifact 或数据库。

    这是生产到期验收应使用的严格入口。``artifact`` 必须是包含原始
    ``forecast`` 和 ``artifact_sha256`` 的完整影子 artifact；``envelope``
    绑定摘要、预测身份、入退场价格证据及可选的自报结果。收益、类别和区间
    均从 artifact 与价格重新计算，自报 ``outcome/observed_index/low/high``
    若存在则必须与复算值一致。

    缺少退出价格或日期返回 ``status="unresolved"``，但非法日期、来源、
    摘要、horizon、预测契约或重复/篡改结果直接 ``ValueError``。
    ``strict_pit=False`` 只放宽 vintage 结构；价格来源、日期和 artifact
    绑定永不放宽。旧 :func:`evaluate_forecast_outcomes` 仅是数学汇总。
    """
    if not isinstance(artifact, Mapping):
        raise ValueError("artifact must be a mapping")
    if artifact.get("schema") != SHADOW_ARTIFACT_SCHEMA:
        raise ValueError(f"artifact.schema must be {SHADOW_ARTIFACT_SCHEMA}")
    _reject_forbidden_fields_deep(artifact, "artifact")
    if not isinstance(envelope, Mapping):
        raise ValueError("outcome envelope must be a mapping")
    if envelope.get("schema") != OUTCOME_ENVELOPE_SCHEMA:
        raise ValueError(f"outcome.schema must be {OUTCOME_ENVELOPE_SCHEMA}")
    _reject_unknown_fields(envelope, ENVELOPE_FIELDS, "outcome")
    _reject_forbidden_fields_deep(envelope)

    stored_digest = _required_text(artifact.get("artifact_sha256"), "artifact_sha256")
    unsigned_artifact = {key: value for key, value in artifact.items() if key != "artifact_sha256"}
    actual_digest = _canonical_digest(unsigned_artifact)
    if stored_digest != actual_digest:
        raise ValueError("artifact_sha256 does not match artifact content")
    if envelope.get("artifact_sha256") != stored_digest:
        raise ValueError("outcome.artifact_sha256 is required and must match original artifact")

    forecast = artifact.get("forecast")
    if not isinstance(forecast, Mapping):
        raise ValueError("artifact.forecast is required")
    if forecast.get("schema") != FORECAST_SCHEMA:
        raise ValueError(f"artifact.forecast.schema must be {FORECAST_SCHEMA}")
    forecast_digest = _canonical_digest(forecast)
    forecast_snapshot = envelope.get("forecast_snapshot")
    if forecast_snapshot is not None and forecast_snapshot != forecast:
        raise ValueError("forecast_snapshot does not match artifact.forecast")
    if envelope.get("forecast_sha256") is None and forecast_snapshot is None:
        raise ValueError("forecast_sha256 or complete forecast_snapshot is required")
    _sha256_binding(envelope, "forecast_sha256", forecast_digest)

    if "input_sha256" in envelope and envelope.get("input_sha256") is not None:
        actual_input = artifact.get("input_sha256")
        if actual_input is None or envelope["input_sha256"] != actual_input:
            raise ValueError("input_sha256 does not match the original artifact")

    supplied_policy = envelope.get("outcome_policy_sha256")
    policy_overridden = allowed_assets is not None or horizons_days is not None
    if supplied_policy is not None and (
        policy_overridden or supplied_policy != DEFAULT_OUTCOME_POLICY_SHA256
    ):
        raise ValueError(
            "outcome_policy_sha256 must match the default frozen policy; "
            "omit it when using explicit test-only asset/horizon overrides"
        )

    if allowed_assets is None:
        assets = set(DEFAULT_ALLOWED_ASSETS)
    else:
        if isinstance(allowed_assets, (str, bytes)) or not isinstance(allowed_assets, Sequence):
            raise ValueError("allowed_assets must be a sequence of asset symbols")
        assets = {_required_text(item, "allowed_assets") for item in allowed_assets}
    if horizons_days is None:
        horizons = set(DEFAULT_HORIZONS_DAYS)
    else:
        if isinstance(horizons_days, (str, bytes)) or not isinstance(horizons_days, Sequence):
            raise ValueError("horizons_days must be a sequence of integers")
        horizons = set()
        for horizon in horizons_days:
            if (
                isinstance(horizon, bool)
                or not isinstance(horizon, int)
                or horizon not in DEFAULT_HORIZONS_DAYS
            ):
                raise ValueError("horizons_days may only contain 90, 180 and 365")
            horizons.add(horizon)

    asset = _required_text(forecast.get("asset"), "forecast.asset")
    if asset not in assets:
        raise ValueError(f"asset {asset!r} is not in the allowed_assets policy")
    as_of = _iso_date(forecast.get("as_of"), "forecast.as_of")
    target_date = _iso_date(forecast.get("target_date"), "forecast.target_date")
    model_version = _required_text(forecast.get("model_version"), "forecast.model_version")
    assumption_version = _required_text(
        forecast.get("assumption_version"), "forecast.assumption_version"
    )
    currency = _required_text(forecast.get("currency"), "forecast.currency")
    horizon_days = (target_date - as_of).days
    if horizon_days not in horizons:
        raise ValueError(f"horizon_days {horizon_days} is not preregistered")
    if target_date != as_of + timedelta(days=horizon_days):
        raise ValueError("target_date must equal as_of + horizon_days")

    context = forecast.get("comparison_context")
    if context is not None:
        if not isinstance(context, Mapping):
            raise ValueError("forecast.comparison_context must be an object")
        expected_context = {
            "asset": asset,
            "as_of": as_of.isoformat(),
            "target_date": target_date.isoformat(),
            "horizon_days": horizon_days,
            "currency": currency,
            "model_version": model_version,
            "assumption_version": assumption_version,
        }
        for field, expected in expected_context.items():
            if field in context and context[field] != expected:
                raise ValueError(f"comparison_context.{field} does not match forecast")
        if context.get("return_basis") not in (None, "price_return_only"):
            raise ValueError("comparison_context.return_basis must be price_return_only")

    binding = envelope.get("forecast_binding", envelope)
    if not isinstance(binding, Mapping):
        raise ValueError("forecast_binding must be an object")
    if binding is not envelope:
        _reject_unknown_fields(binding, FORECAST_BINDING_FIELDS, "forecast_binding")
    expected_binding = {
        "asset": asset,
        "as_of": as_of.isoformat(),
        "target_date": target_date.isoformat(),
        "horizon_days": horizon_days,
        "model_version": model_version,
        "assumption_version": assumption_version,
        "currency": currency,
    }
    for field, expected in expected_binding.items():
        if binding.get(field) != expected:
            raise ValueError(f"forecast_binding.{field} does not match original artifact")

    evaluated_raw = scoring_as_of or envelope.get("scoring_as_of") or envelope.get("evaluated_at")
    cutoff = _iso_datetime(evaluated_raw, "scoring_as_of/evaluated_at")
    exit_is_declared = envelope.get("exit") is not None or (
        envelope.get("exit_price") is not None and envelope.get("exit_date") is not None
    )
    if cutoff.date() < target_date and exit_is_declared:
        raise ValueError("completed outcome cannot be evaluated before target_date")

    if strict_pit and envelope.get("pit_eligible") is not True:
        raise ValueError("pit_eligible=true is required for strict outcome registration")

    scoring, scenarios, probabilities = _validate_outcome_scoring(forecast)
    if strict_pit:
        _validate_forecast_pit(artifact, forecast)
    scoring_digest = _canonical_digest(scoring)
    if envelope.get("scoring_contract_sha256") is not None:
        _sha256_binding(envelope, "scoring_contract_sha256", scoring_digest)
    supplied_contract = envelope.get("scoring_contract")
    if supplied_contract is not None and supplied_contract != scoring:
        raise ValueError("scoring_contract does not match artifact outcome_scoring")

    entry_value = _envelope_price(envelope, "entry")
    if entry_value is None:
        raise ValueError("entry price is required")
    entry = _validate_price_point(
        entry_value, kind="entry", asset=asset, currency=currency, cutoff=cutoff
    )
    if not as_of < entry["date"] <= as_of + timedelta(days=MAX_ENTRY_DELAY_DAYS):
        raise ValueError("entry.date must be after as_of and no more than 3 calendar days later")
    if cutoff.date() < entry["date"]:
        raise ValueError("scoring_as_of/evaluated_at must not be earlier than entry.date")
    entry_day_start = datetime.combine(entry["date"], time.min, tzinfo=timezone.utc)
    for field, parsed in entry["times"].items():
        if field in ("observed_at", "published_at") and parsed < entry_day_start:
            raise ValueError(f"entry.{field} must not be earlier than entry.date")

    exit_value = _envelope_price(envelope, "exit")
    unresolved = exit_value is None or (
        isinstance(exit_value, Mapping)
        and (exit_value.get("price") in (None, "") or exit_value.get("date") in (None, ""))
    )
    if unresolved and isinstance(exit_value, Mapping) and exit_value:
        # 部分登记只能包含已提供的合法字段；未来日期/时间不得伪装成待退出。
        supplied_date = exit_value.get("date")
        if supplied_date not in (None, ""):
            exit_day = _iso_date(supplied_date, "exit.date")
            if exit_day < target_date:
                raise ValueError("exit.date must be on or after target_date")
        _validate_price_point(
            exit_value,
            kind="exit",
            asset=asset,
            currency=currency,
            cutoff=cutoff,
            partial=True,
        )
    interval_basis = "target_price_envelope_in_quote_currency"
    common = {
        "horizon_days": horizon_days,
        "asset": asset,
        "as_of": as_of.isoformat(),
        "target_date": target_date.isoformat(),
        "model_version": model_version,
        "assumption_version": assumption_version,
        "currency": currency,
        "probabilities": probabilities,
        "artifact_sha256": stored_digest,
        "input_sha256": artifact.get("input_sha256"),
        "forecast_sha256": forecast_digest,
        "scoring_contract_sha256": scoring_digest,
        "interval_basis": interval_basis,
        "entry_date": entry["date"].isoformat(),
        "entry_price": entry["price"],
        "entry_source_id": entry["source_id"],
        "scoring_as_of": cutoff.isoformat(),
        "evaluated_at": envelope.get("evaluated_at"),
        "pit_eligible": envelope.get("pit_eligible"),
        "vintage_evidence": envelope.get("vintage_evidence"),
        "entry_vintage_evidence": envelope.get("entry_vintage_evidence"),
        "exit_vintage_evidence": envelope.get("exit_vintage_evidence"),
    }

    all_lows = []
    all_highs = []
    for index, scenario in enumerate(scenarios):
        target_price = scenario.get("target_price")
        if not isinstance(target_price, Mapping):
            raise ValueError(f"scenarios[{index}].target_price is required")
        lower = _finite_number(target_price.get("low"), f"scenarios[{index}].target_price.low")
        upper = _finite_number(target_price.get("high"), f"scenarios[{index}].target_price.high")
        if lower <= 0 or upper <= 0 or lower > upper:
            raise ValueError(f"scenarios[{index}].target_price has invalid bounds")
        all_lows.append(lower)
        all_highs.append(upper)
    low = min(all_lows)
    high = max(all_highs)
    for field, expected in (("low", low), ("high", high)):
        if field in envelope and envelope[field] is not None:
            supplied = _finite_number(envelope[field], field)
            if not math.isclose(supplied, expected, rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError(f"{field} does not match artifact scenario price envelope")

    supplied_probabilities = envelope.get("probabilities")
    if supplied_probabilities is not None:
        supplied = _validate_probabilities(supplied_probabilities)
        if len(supplied) != len(probabilities) or any(
            not math.isclose(left, right, rel_tol=0.0, abs_tol=PROBABILITY_SUM_TOLERANCE)
            for left, right in zip(supplied, probabilities, strict=True)
        ):
            raise ValueError("probabilities do not match ordered artifact scenarios")

    if unresolved:
        if strict_pit:
            _validate_outcome_vintage_binding(envelope, entry=entry, exit_point=None, cutoff=cutoff)
        if envelope.get("outcome") is not None or envelope.get("observed_index") is not None:
            raise ValueError("unresolved outcome cannot assert outcome or observed_index")
        return {
            **common,
            "status": "unresolved",
            "unresolved_reason": "missing_exit",
            "observed_index": None,
            "outcome": None,
            "low": low,
            "high": high,
        }

    exit_point = _validate_price_point(
        exit_value, kind="exit", asset=asset, currency=currency, cutoff=cutoff
    )
    if strict_pit:
        _validate_outcome_vintage_binding(
            envelope, entry=entry, exit_point=exit_point, cutoff=cutoff
        )
    if exit_point["date"] < target_date:
        raise ValueError("exit.date must be on or after target_date")
    _validate_exit_availability(
        envelope.get("exit_availability"),
        target_date=target_date,
        exit_point=exit_point,
        cutoff=cutoff,
    )
    if cutoff.date() < exit_point["date"]:
        raise ValueError("scoring_as_of/evaluated_at must not be earlier than exit.date")
    exit_day_start = datetime.combine(exit_point["date"], time.min, tzinfo=timezone.utc)
    for field, parsed in exit_point["times"].items():
        if parsed < exit_day_start:
            raise ValueError(f"exit.{field} must not be earlier than exit.date")

    exact_outcome = exit_point["exact_price"] / entry["exact_price"] - 1
    try:
        outcome = float(exact_outcome)
    except OverflowError as exc:
        raise ValueError("entry/exit prices produce a non-finite return") from exc
    if not math.isfinite(outcome):
        raise ValueError("entry/exit prices produce a non-finite return")
    boundaries = _validate_outcome_scoring_boundaries(scoring)
    observed_index = _map_observed_index(exact_outcome, boundaries)
    if envelope.get("outcome") is not None:
        supplied_outcome = _finite_number(envelope["outcome"], "outcome")
        if not math.isclose(supplied_outcome, outcome, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("outcome is tampered or does not match entry/exit prices")
    if envelope.get("observed_index") is not None:
        supplied_index = _validate_observed_index(envelope["observed_index"], len(probabilities))
        if supplied_index != observed_index:
            raise ValueError("observed_index does not match preregistered return boundaries")

    return {
        **common,
        "status": "resolved",
        "unresolved_reason": None,
        "observed_index": observed_index,
        "outcome": outcome,
        "low": low,
        "high": high,
        "exit_date": exit_point["date"].isoformat(),
        "exit_price": exit_point["price"],
        "exit_source_id": exit_point["source_id"],
    }


def _validate_outcome_scoring_boundaries(scoring: Mapping[str, Any]) -> list[Fraction]:
    # ``_validate_outcome_scoring`` 已完成结构校验；此函数仅隔离边界读取。
    return [
        _exact_number(item, "outcome_scoring.return_boundaries")
        for item in scoring["return_boundaries"]
    ]


def prepare_outcome_records(
    registrations: Sequence[Mapping[str, Any]], *, strict_pit: bool = True, **kwargs: Any
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """批量登记，返回 ``(valid_records, invalid_outcomes)``，不抛整批错误。"""
    if isinstance(registrations, (str, bytes)) or not isinstance(registrations, Sequence):
        raise ValueError("registrations must be a sequence of artifact/outcome mappings")
    valid: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    seen_artifacts: set[str] = set()
    seen_forecasts: set[str] = set()
    for index, registration in enumerate(registrations):
        try:
            if not isinstance(registration, Mapping):
                raise ValueError("registration must be a mapping")
            artifact = registration.get("artifact")
            envelope = registration.get("outcome", registration.get("envelope"))
            if artifact is None or envelope is None:
                raise ValueError("registration requires artifact and outcome")
            record = validate_outcome_envelope(artifact, envelope, strict_pit=strict_pit, **kwargs)
            digest = record["artifact_sha256"]
            forecast_digest = record["forecast_sha256"]
            if digest in seen_artifacts or forecast_digest in seen_forecasts:
                raise ValueError("duplicate outcome registration for artifact/forecast")
            seen_artifacts.add(digest)
            seen_forecasts.add(forecast_digest)
        except (ValueError, TypeError, KeyError) as exc:
            invalid.append({"index": index, "reason": str(exc)})
        else:
            valid.append(record)
    return valid, invalid


def evaluate_registered_outcomes(
    registrations: Sequence[Mapping[str, Any]],
    min_samples: int = DEFAULT_MIN_SAMPLES,
    strict_pit: bool = True,
    climatology_outcomes: Sequence[int] | Mapping[Any, Sequence[int]] | None = None,
    min_climatology_samples: int | None = None,
    *,
    allowed_assets: Sequence[str] | None = None,
    horizons_days: Sequence[int] | None = None,
) -> dict[str, Any]:
    """严格登记入口：先绑定 artifact/结果证据，再复用既有数学评分。

    非法 envelope 记录在 ``invalid_outcomes``，不会进入有效组或被当作
    unresolved；缺退出的合法登记保留为 unresolved。存在任何 invalid 时，
    顶层不提供合并均值，调用方必须查看 ``groups`` 与 invalid 明细。
    """
    records, invalid = prepare_outcome_records(
        registrations,
        strict_pit=strict_pit,
        allowed_assets=allowed_assets,
        horizons_days=horizons_days,
    )
    result = evaluate_forecast_outcomes(
        records,
        min_samples=min_samples,
        strict_pit=strict_pit,
        climatology_outcomes=climatology_outcomes,
        min_climatology_samples=min_climatology_samples,
        _registration_verified=True,
    )
    result.update(
        {
            "registration_n": len(registrations),
            "input_n": len(registrations),
            "registered_n": len(records),
            "invalid_outcome_n": len(invalid),
            "invalid_outcomes": invalid,
            "invalid_outcome_status": "invalid_outcome" if invalid else "valid",
        }
    )
    if invalid:
        unresolved_n = sum(group["unresolved_n"] for group in result["groups"])
        result.update(
            {
                "n": None,
                "unresolved_n": unresolved_n,
                "top_level_aggregate": False,
                "status": "invalid_outcome",
                "calibration_conclusion": (
                    "no_top_level_score_with_invalid_or_tampered_outcome_envelopes"
                ),
                "mean_brier": None,
                "brier_n": None,
                "mean_rps": None,
                "coverage_rate": None,
                "mean_interval_coverage": None,
                "mean_interval_width": None,
                "baselines": None,
                "reliability": None,
                "resolution": None,
                "statistical_significance": None,
            }
        )
    return result


def evaluate_forecast_outcomes(
    records: Sequence[Mapping[str, Any]],
    min_samples: int = DEFAULT_MIN_SAMPLES,
    strict_pit: bool = False,
    climatology_outcomes: Sequence[int] | Mapping[Any, Sequence[int]] | None = None,
    min_climatology_samples: int | None = None,
    _registration_verified: bool = False,
) -> dict[str, Any]:
    """旧记录的数学汇总入口；**不得用于生产到期验收**。

    本函数为保持既有直接记录调用而保留：它信任调用方提供的
    ``outcome/observed_index/low/high``，不绑定原 artifact，不校验
    90/180/365、入退场日期、价格来源或预注册类别边界，因此 91 天等记录
    仍可在这里做描述性数学汇总。生产到期结果必须先经
    :func:`validate_outcome_envelope` / :func:`evaluate_registered_outcomes`。

    每条有效审计记录必须提供 ``horizon_days``、``asset``、``model_version``
    和 ``assumption_version``；缺失或非法字段进入 ``invalid_audit``，不会与
    其他记录混合。``strict_pit=True`` 时，每条记录还必须显式
    ``pit_eligible is True``、带时区的 ``scoring_as_of`` 和完整可核验的
    ``vintage_evidence``；否则该组状态为 ``non_pit_not_calibratable``，
    绝不能是 ``evaluated``。

    每组独立返回 ``n/status/mean_rps/mean_brier/coverage``、等概率 RPS 基准
    与 climatology 基准。climatology 只使用调用方显式传入的历史 outcomes，
    不从当前已到期样本反推。技能分为 ``1 - model_mean_rps/benchmark_mean_rps``；
    基准为 0、历史不足、未配对或模型样本不足时均显式 unavailable。

    只有唯一有效审计组且没有 invalid_audit 记录时，顶层才镜像该组的
    ``n`` 和均值以兼容旧调用。多组或存在无效审计时 ``top_level_aggregate``
    为 False，顶层 ``n`` 与所有混合均值均为 None；调用方必须读取 ``groups``。

    ``min_samples`` 与 ``min_climatology_samples`` 都只是描述性数学门槛，
    不是统计充分性、校准批准或上线阈值。``calibrated`` 和
    ``strict_calibrated`` 始终为 False；可靠性、分辨率和显著性在未预注册
    可靠分箱/检验方案时明确 unavailable。
    """
    if isinstance(min_samples, bool) or not isinstance(min_samples, int) or min_samples < 1:
        raise ValueError("min_samples must be an integer greater than or equal to 1")
    if min_climatology_samples is None:
        min_climatology_samples = min_samples
    if (
        isinstance(min_climatology_samples, bool)
        or not isinstance(min_climatology_samples, int)
        or min_climatology_samples < 1
    ):
        raise ValueError("min_climatology_samples must be an integer greater than or equal to 1")
    if not isinstance(strict_pit, bool):
        raise ValueError("strict_pit must be a boolean")
    if isinstance(records, (str, bytes)) or not isinstance(records, Sequence):
        raise ValueError("records must be a sequence of outcome mappings")

    input_n = len(records)
    invalid_audit_records: list[dict[str, Any]] = []
    accumulators: dict[_GROUP_KEY_TYPE, dict[str, Any]] = {}

    for index, raw_record in enumerate(records):
        if not isinstance(raw_record, Mapping):
            raise ValueError(f"records[{index}] must be a mapping")

        group_key, invalid_fields = _validate_audit_key(raw_record)
        if group_key is None:
            invalid_audit_records.append({"index": index, "fields": invalid_fields})
            continue

        accumulator = accumulators.setdefault(
            group_key,
            {"input_n": 0, "unresolved_n": 0, "prepared": [], "pit_failures": []},
        )
        accumulator["input_n"] += 1
        if strict_pit:
            accumulator["pit_failures"].extend(_pit_failure(raw_record, index))

        required_fields = ("probabilities", "observed_index", "low", "high", "outcome")
        missing_fields = [field for field in required_fields if field not in raw_record]
        if missing_fields:
            raise ValueError(f"records[{index}] is missing required field(s): {missing_fields}")
        if not _record_is_resolved(raw_record):
            accumulator["unresolved_n"] += 1
            continue

        path = f"records[{index}]"
        probabilities = _validate_probabilities(raw_record.get("probabilities"))
        observed_index = _validate_observed_index(
            raw_record.get("observed_index"), len(probabilities)
        )
        lower = _finite_number(raw_record.get("low"), f"{path}.low")
        upper = _finite_number(raw_record.get("high"), f"{path}.high")
        observed_value = _finite_number(raw_record.get("outcome"), f"{path}.outcome")
        if lower > upper:
            raise ValueError(f"{path}: low must be less than or equal to high")

        coverage_outcome = (
            raw_record["exit_price"]
            if raw_record.get("interval_basis") == "target_price_envelope_in_quote_currency"
            and raw_record.get("exit_price") is not None
            else observed_value
        )

        # 只保存内部规范化值，绝不向调用方预测记录写入结果或校准参数。
        accumulator["prepared"].append(
            _PreparedRecord(
                index=index,
                probabilities=probabilities,
                observed_index=observed_index,
                low=lower,
                high=upper,
                outcome=observed_value,
                coverage_outcome=_finite_number(
                    coverage_outcome, f"records[{index}].coverage_outcome"
                ),
            )
        )

    groups = [
        _score_group(
            group_key=group_key,
            group_count=len(accumulators),
            prepared=accumulator["prepared"],
            input_n=accumulator["input_n"],
            unresolved_n=accumulator["unresolved_n"],
            pit_failures=accumulator["pit_failures"],
            min_samples=min_samples,
            strict_pit=strict_pit,
            climatology_outcomes=climatology_outcomes,
            min_climatology_samples=min_climatology_samples,
            registration_verified=_registration_verified,
        )
        for group_key, accumulator in accumulators.items()
    ]
    invalid_audit = {
        "status": "invalid_audit" if invalid_audit_records else "valid",
        "n": len(invalid_audit_records),
        "records": invalid_audit_records,
    }
    unresolved_n = sum(group["unresolved_n"] for group in groups)

    if len(groups) == 1 and not invalid_audit_records:
        result = dict(groups[0])
        result.update(
            {
                "groups": groups,
                "group_count": 1,
                "invalid_audit": invalid_audit,
                "invalid_audit_n": 0,
                "top_level_aggregate": True,
            }
        )
        return result

    if not groups and not invalid_audit_records:
        unavailable = _unavailable_baseline(
            "insufficient_model_samples", min_history_samples=min_climatology_samples
        )
        return {
            "input_n": input_n,
            "n": 0,
            "unresolved_n": 0,
            "invalid_audit_n": 0,
            "invalid_audit": invalid_audit,
            "groups": [],
            "group_count": 0,
            "top_level_aggregate": True,
            "status": "insufficient_samples",
            "calibrated": False,
            "strict_calibrated": False,
            "strict_pit": strict_pit,
            "min_samples": min_samples,
            "min_samples_is_not_approval": True,
            "mean_brier": None,
            "mean_rps": None,
            "coverage_rate": None,
            "mean_interval_coverage": None,
            "mean_interval_width": None,
            "baselines": {
                "equal_scenario_probabilities": unavailable,
                "climatology": dict(unavailable),
            },
            **_diagnostics_unavailable(),
        }

    return {
        "input_n": input_n,
        "n": None,
        "unresolved_n": unresolved_n,
        "invalid_audit_n": len(invalid_audit_records),
        "invalid_audit": invalid_audit,
        "groups": groups,
        "group_count": len(groups),
        "top_level_aggregate": False,
        "status": "invalid_audit" if not groups else "grouped",
        "calibrated": False,
        "strict_calibrated": False,
        "strict_pit": strict_pit,
        "min_samples": min_samples,
        "min_samples_is_not_approval": True,
        "calibration_conclusion": "no_top_level_pooling_across_audit_groups_or_invalid_records",
        "mean_brier": None,
        "brier_n": None,
        "mean_rps": None,
        "coverage_rate": None,
        "mean_interval_coverage": None,
        "mean_interval_width": None,
        "baselines": None,
        "reliability": None,
        "resolution": None,
        "statistical_significance": None,
    }
