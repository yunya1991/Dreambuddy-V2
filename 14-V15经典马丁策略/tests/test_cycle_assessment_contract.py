"""6T cycle_assessment.v1 显式 unavailable envelope 与统一读取客户端测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import martin_risk_policy as policy  # noqa: E402
from cycle_assessment_client import load_cycle_assessment, summarize_cycle  # noqa: E402


def test_explicit_unavailable_envelope_is_not_invalid_bool():
    payload = {
        "schema": "cycle_assessment.v1",
        "gate_status": "unavailable",
        "martin_open_allowed": None,
        "reason_codes": ["CYCLE_SOURCE_MISSING"],
        "generated_at_ms": 1_700_000_000_000,
        "valid_until_ms": 1_700_003_600_000,
        "covered_asset_classes": ["crypto"],
    }

    gate = policy.resolve_cycle_gate(
        payload,
        asset_class="crypto",
        direction="LONG",
        provider_covered=True,
        as_of_ms=1_700_000_100_000,
    )

    assert gate["status"] == "unavailable"
    assert gate["allowed"] is None
    assert "CYCLE_SOURCE_MISSING" in gate["reason_codes"]
    assert "CYCLE_PROVIDER_UNAVAILABLE_FALLBACK" in gate["reason_codes"]
    assert "CYCLE_PROVIDER_INVALID" not in gate["reason_codes"]


def test_client_load_missing_file_and_summarize(tmp_path):
    missing = tmp_path / "missing.json"
    loaded = load_cycle_assessment(missing)
    assert loaded["payload"] is None
    assert "CYCLE_FILE_MISSING" in loaded["reason_codes"]

    summary = summarize_cycle(loaded, asset_class="crypto", direction="LONG")
    assert summary["status"] == "unavailable"
    assert summary["reason_codes"]


def test_client_loads_explicit_unavailable_file(tmp_path):
    path = tmp_path / "cycle.json"
    path.write_text(
        json.dumps(
            {
                "schema": "cycle_assessment.v1",
                "gate_status": "unavailable",
                "martin_open_allowed": None,
                "reason_codes": ["CYCLE_SOURCE_EXPIRED"],
                "generated_at_ms": 1_700_000_000_000,
                "valid_until_ms": 1_700_003_600_000,
                "covered_asset_classes": ["crypto"],
            }
        ),
        encoding="utf-8",
    )

    loaded = load_cycle_assessment(path)
    assert loaded["payload_present"] is True
    summary = summarize_cycle(
        loaded,
        asset_class="crypto",
        direction="LONG",
        as_of_ms=1_700_000_100_000,
    )
    assert summary["status"] == "unavailable"
    assert "CYCLE_SOURCE_EXPIRED" in summary["reason_codes"]
    assert summary["generated_at_ms"] == 1_700_000_000_000
    assert summary["valid_until_ms"] == 1_700_003_600_000
