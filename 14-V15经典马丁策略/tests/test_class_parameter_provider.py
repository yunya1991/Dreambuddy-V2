"""周期类别参数 Provider v1 的契约测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import class_parameter_provider as cpp  # noqa: E402

NOW = 1_798_824_000.0  # 2027-01-01T12:00:00+00:00 附近的固定观测时间
BASE_QUOTAS = {"crypto": 3, "tradfi": 2}
BASE_WEIGHTS = {"crypto": 3.0, "us_stock": 2.0, "commodity": 1.0}
HARD_CAPS = {"crypto": 4, "tradfi": 3}


def _write_proposal(
    path_like: Path, payload: dict | str | None = None, *, raw: str | None = None
) -> Path:
    path = path_like if path_like.suffix == ".json" else path_like / "v15_class_parameters.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _valid_payload(**overrides) -> dict:
    payload = {
        "schema": "v15_class_parameters.v1",
        "as_of": "2027-01-01",
        "generated_at": "2027-01-01T08:00:00+00:00",
        "source": {"idempotency_key": "quarter-2027Q1-v1"},
        "slot_group_quotas": {"crypto": 4, "tradfi": 1},
        "classes": {
            "crypto": {"budget_weight_multiplier": 1.0},
            "commodity": {"budget_weight_multiplier": 1.2},
        },
    }
    payload.update(overrides)
    return payload


def _resolve(loaded, *, mode="shadow", **kwargs):
    options = {
        "mode": mode,
        "base_group_quotas": BASE_QUOTAS,
        "base_budget_weights": BASE_WEIGHTS,
        "group_hard_caps": HARD_CAPS,
        "static_quota_source": "env_group_quotas",
        "now": NOW,
    }
    options.update(kwargs)
    return cpp.resolve_effective_policy(result=loaded, **options)


def test_null_provider_has_zero_file_io():
    result = cpp.NullClassParameterProvider().load()
    assert result.name == "none"
    assert result.status == "disabled"
    assert result.proposal is None
    assert result.segments == {}


def test_shadow_valid_proposal_is_audited_but_not_applied(tmp_path):
    path = _write_proposal(tmp_path, _valid_payload())
    loaded = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    resolution = _resolve(loaded, mode="shadow")

    assert resolution["status"] == "validated_shadow"
    assert resolution["applied_segments"] == []
    assert resolution["group_quotas"] == BASE_QUOTAS
    assert resolution["budget_weights"] == BASE_WEIGHTS
    assert resolution["segments"]["slot_group_quotas"]["valid"] is True
    assert resolution["segments"]["slot_group_quotas"]["applied"] is False
    assert resolution["segments"]["budget_weights"]["applied"] is False
    assert resolution["proposed_slot_group_quotas"] == {"crypto": 4, "tradfi": 1}
    assert resolution["proposed_budget_weight_multipliers"] == {
        "crypto": 1.0,
        "commodity": 1.2,
    }
    assert resolution["source_idempotency_key"] == "quarter-2027Q1-v1"


def test_absent_segment_is_valid_empty_and_warnings_stay_out_of_errors():
    absent = cpp._empty_segment(False)
    assert absent["valid"] is True
    assert absent["present"] is False

    segment = cpp._validate_weight_segment(
        {"classes": {"crypto": {"budget_weight_multiplier": 9.9}}}
    )
    assert segment["valid"] is True
    assert segment["errors"] == []
    assert any("multiplier_clamped" in item for item in segment["warnings"])


def test_enforce_applies_valid_quota_and_weight_segments(tmp_path):
    path = _write_proposal(tmp_path, _valid_payload())
    loaded = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    resolution = _resolve(loaded, mode="enforce")

    assert resolution["status"] == "applied"
    assert set(resolution["applied_segments"]) == {"slot_group_quotas", "budget_weights"}
    assert resolution["group_quotas"] == {"crypto": 4, "tradfi": 1}
    assert resolution["budget_weights"]["commodity"] == pytest.approx(1.2)
    assert resolution["quota_source"] == "provider_enforce"
    assert resolution["static_quota_source"] == "env_group_quotas"


def test_quota_over_hard_cap_rejects_quota_segment_but_weights_apply(tmp_path):
    payload = _valid_payload(
        slot_group_quotas={"crypto": 5, "tradfi": 0},
    )
    path = _write_proposal(tmp_path, payload)
    loaded = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    resolution = _resolve(loaded, mode="enforce")

    assert resolution["status"] == "partial_applied"
    assert resolution["segments"]["slot_group_quotas"]["valid"] is False
    assert resolution["segments"]["slot_group_quotas"]["applied"] is False
    assert resolution["segments"]["budget_weights"]["valid"] is True
    assert resolution["segments"]["budget_weights"]["applied"] is True
    assert resolution["group_quotas"] == BASE_QUOTAS
    assert resolution["budget_weights"]["commodity"] == pytest.approx(1.2)
    assert resolution["quota_source"] == "env_group_quotas"


def test_invalid_weight_segment_rejected_atomically(tmp_path):
    payload = _valid_payload(
        classes={
            "crypto": {"budget_weight_multiplier": 1.1},
            "commodity": {"budget_weight_multiplier": "not-a-number"},
        }
    )
    path = _write_proposal(tmp_path, payload)
    loaded = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    resolution = _resolve(loaded, mode="enforce")

    assert resolution["status"] == "partial_applied"
    assert resolution["segments"]["budget_weights"]["valid"] is False
    assert resolution["segments"]["budget_weights"]["applied"] is False
    # 段内原子拒绝：crypto 的合法乘数也不能单独生效。
    assert resolution["budget_weights"]["crypto"] == pytest.approx(3.0)
    assert resolution["group_quotas"] == {"crypto": 4, "tradfi": 1}


def test_both_segments_invalid_status_invalid_parameters(tmp_path):
    payload = _valid_payload(
        slot_group_quotas={"crypto": 4, "tradfi": 0},  # 和=4
        classes={"commodity": {"budget_weight_multiplier": None}},
    )
    path = _write_proposal(tmp_path, payload)
    loaded = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    resolution = _resolve(loaded, mode="enforce")

    assert resolution["status"] == "invalid_parameters"
    assert resolution["applied_segments"] == []
    assert resolution["group_quotas"] == BASE_QUOTAS
    assert resolution["budget_weights"] == BASE_WEIGHTS


def test_single_invalid_quota_segment_status_invalid_quota(tmp_path):
    payload = {
        "schema": "v15_class_parameters.v1",
        "generated_at": "2027-01-01T08:00:00+00:00",
        "slot_group_quotas": {"crypto": 9, "tradfi": -4},
    }
    path = _write_proposal(tmp_path, payload)
    loaded = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    resolution = _resolve(loaded, mode="enforce")
    assert resolution["status"] == "invalid_quota"
    assert resolution["segments"]["slot_group_quotas"]["errors"]


def test_out_of_range_multiplier_is_clamped_not_rejected(tmp_path):
    payload = _valid_payload(
        classes={"crypto": {"budget_weight_multiplier": 9.9}},
    )
    path = _write_proposal(tmp_path, payload)
    loaded = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    resolution = _resolve(loaded, mode="enforce")

    assert resolution["status"] == "applied"
    assert resolution["budget_weights"]["crypto"] == pytest.approx(3.0 * 1.3)
    assert any("clamped" in w for w in resolution["warnings"])


@pytest.mark.parametrize(
    "filename,raw,expected_status",
    [
        ("bad.json", "{not json", "bad_json"),
        ("schema.json", json.dumps({"schema": "wrong"}), "schema_mismatch"),
    ],
)
def test_bad_json_and_schema_are_proposal_level_errors(tmp_path, filename, raw, expected_status):
    path = _write_proposal(tmp_path, {}, raw=raw)
    result = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    resolution = _resolve(result, mode="enforce")
    assert result.status == expected_status
    assert resolution["status"] == expected_status
    assert resolution["applied_segments"] == []
    assert resolution["group_quotas"] == BASE_QUOTAS


def test_missing_source_file_status_source_missing(tmp_path):
    result = cpp.JsonFileClassParameterProvider(str(tmp_path / "missing.json")).load(now=NOW)
    resolution = _resolve(result, mode="enforce")
    assert result.status == "source_missing"
    assert resolution["status"] == "source_missing"


def test_expired_and_not_yet_available_are_rejected(tmp_path):
    expired = _write_proposal(
        tmp_path / "expired.json",
        _valid_payload(
            generated_at="2026-09-01T00:00:00+00:00",
            ttl_seconds=86400,
        ),
    )
    expired_result = cpp.JsonFileClassParameterProvider(str(expired)).load(now=NOW)
    assert expired_result.status == "expired"

    future = _write_proposal(
        tmp_path / "future.json",
        _valid_payload(available_at="2027-01-02T00:00:00+00:00"),
    )
    future_result = cpp.JsonFileClassParameterProvider(str(future)).load(now=NOW)
    assert future_result.status == "not_yet_available"


def test_mode_off_skips_file_io_even_for_file_provider(tmp_path):
    provider = cpp.JsonFileClassParameterProvider(str(tmp_path / "missing.json"))
    result = cpp.load_proposal(provider, mode="off", now=NOW)
    assert result.name == "file"
    assert result.mode == "off"
    assert result.status == "disabled"


def test_source_hash_is_deterministic_and_audit_dict_complete(tmp_path):
    path = _write_proposal(tmp_path, _valid_payload())
    first = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    second = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)
    assert first.source_hash == second.source_hash
    assert len(first.source_hash) == 64

    resolution = _resolve(first, mode="shadow")
    audit = cpp.to_audit_dict(resolution)
    for key in [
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
    ]:
        assert key in audit


def test_double_count_gate_blocks_enforce_unless_explicit_overlap(tmp_path):
    path = _write_proposal(tmp_path, _valid_payload())
    loaded = cpp.JsonFileClassParameterProvider(str(path)).load(now=NOW)

    blocked = _resolve(
        loaded,
        mode="enforce",
        k_class_overlap_active=True,
        allow_k_class_overlap=False,
    )
    assert blocked["status"] == "blocked_double_count"
    assert blocked["applied_segments"] == []
    assert blocked["group_quotas"] == BASE_QUOTAS
    assert any("CYCLE_DOUBLE_COUNT_RISK" in w for w in blocked["warnings"])

    allowed = _resolve(
        loaded,
        mode="enforce",
        k_class_overlap_active=True,
        allow_k_class_overlap=True,
    )
    assert allowed["status"] == "applied"
    assert allowed["group_quotas"] == {"crypto": 4, "tradfi": 1}
    assert any("CYCLE_DOUBLE_COUNT_RISK" in w for w in allowed["warnings"])


def test_build_configured_provider_falls_back_for_unknown_name():
    provider, warnings = cpp.build_configured_provider(
        {
            "V15_CLASS_PARAM_PROVIDER": "mystery",
        }
    )
    assert provider.name == "none"
    assert any("unknown_provider" in w for w in warnings)
