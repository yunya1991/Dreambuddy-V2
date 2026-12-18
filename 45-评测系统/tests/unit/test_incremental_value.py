# -*- coding: utf-8 -*-
"""GR-F3：候选策略必须统计显著优于已登记基线，baseline floor 只升不降。"""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from api.cli import EXIT_BLOCK, EXIT_INCONCLUSIVE, EXIT_PASS, main
from core.incremental_value import BaselineFloorRegistry, IncrementalValueError
from storage.repo import InMemoryRepo

NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)


def _baseline_doc() -> dict:
    return {
        "version": "incremental-value-floor.v1",
        "strategy_id": "strategy-a",
        "run_id": "RUN-BASE",
        "registered_at": "2026-12-01T00:00:00Z",
        "approved_by": "risk-admin",
        "metrics": {
            "sharpe": {
                "value": 1.0,
                "ci_lower": 0.9,
                "ci_upper": 1.1,
                "n": 200,
                "min_n": 100,
                "direction": "gte",
            },
            "max_drawdown": {
                "value": 0.20,
                "ci_lower": 0.18,
                "ci_upper": 0.22,
                "n": 200,
                "min_n": 100,
                "direction": "lte",
            },
        },
        "history": [],
    }


def _write_registry(path: Path) -> None:
    path.write_text(yaml.safe_dump(_baseline_doc(), sort_keys=False), encoding="utf-8")


def _candidate(sharpe: dict | None = None, max_drawdown: dict | None = None) -> dict:
    return {
        "run_id": "RUN-CANDIDATE",
        "metrics": {
            "sharpe": sharpe or {"value": 1.4, "ci_lower": 1.25, "ci_upper": 1.55, "n": 200},
            "max_drawdown": max_drawdown
            or {"value": 0.12, "ci_lower": 0.10, "ci_upper": 0.14, "n": 200},
        },
    }


def test_significant_improvement_passes(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    _write_registry(path)
    report = BaselineFloorRegistry.load(path).evaluate(_candidate())

    assert report["verdict"] == "pass"
    assert report["allowed"] is True
    assert report["baseline_run_id"] == "RUN-BASE"
    assert report["candidate_run_id"] == "RUN-CANDIDATE"
    assert all(item["status"] == "pass" for item in report["items"].values())


def test_not_better_than_baseline_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    _write_registry(path)
    candidate = _candidate(sharpe={"value": 0.80, "ci_lower": 0.75, "ci_upper": 0.85, "n": 200})

    report = BaselineFloorRegistry.load(path).evaluate(candidate)

    assert report["verdict"] == "reject"
    assert report["allowed"] is False
    assert report["items"]["sharpe"]["status"] == "reject"
    assert report["items"]["sharpe"]["delta_ci_upper"] < 0
    assert "not_better_than_baseline:sharpe" in report["reasons"]


def test_confidence_interval_crossing_baseline_is_insufficient(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    _write_registry(path)
    candidate = _candidate(sharpe={"value": 1.05, "ci_lower": 0.95, "ci_upper": 1.15, "n": 200})

    report = BaselineFloorRegistry.load(path).evaluate(candidate)

    assert report["verdict"] == "insufficient-evidence"
    assert report["allowed"] is False
    assert report["items"]["sharpe"]["status"] == "insufficient-evidence"


def test_missing_metric_and_small_sample_are_insufficient(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    _write_registry(path)
    registry = BaselineFloorRegistry.load(path)

    missing = _candidate()
    del missing["metrics"]["sharpe"]
    missing_report = registry.evaluate(missing)
    small_report = registry.evaluate(
        _candidate(sharpe={"value": 1.4, "ci_lower": 1.25, "ci_upper": 1.55, "n": 50})
    )

    assert missing_report["verdict"] == "insufficient-evidence"
    assert "missing_metric:sharpe" in missing_report["reasons"]
    assert small_report["verdict"] == "insufficient-evidence"
    assert "insufficient_samples:sharpe:50<100" in small_report["reasons"]


def test_registration_requires_pass_and_human_approval(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    _write_registry(path)
    registry = BaselineFloorRegistry.load(path)
    rejected = registry.evaluate(
        _candidate(sharpe={"value": 0.8, "ci_lower": 0.75, "ci_upper": 0.85, "n": 200})
    )

    with pytest.raises(IncrementalValueError, match="仅 pass"):
        registry.register(rejected, approved_by="release-manager")
    passed = registry.evaluate(_candidate())
    with pytest.raises(IncrementalValueError, match="approved_by"):
        registry.register(passed, approved_by="")


def test_successful_registration_promotes_floor_and_writes_audit(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    _write_registry(path)
    registry = BaselineFloorRegistry.load(path)
    report = registry.evaluate(_candidate())

    registry.register(report, approved_by="release-manager", clock=lambda: NOW)
    promoted = BaselineFloorRegistry.load(path)

    assert promoted.run_id == "RUN-CANDIDATE"
    assert promoted.metrics["sharpe"]["value"] == pytest.approx(1.4)
    assert promoted.metrics["max_drawdown"]["value"] == pytest.approx(0.12)
    assert len(promoted.history) == 1
    assert promoted.history[0]["previous_run_id"] == "RUN-BASE"
    assert promoted.history[0]["approved_by"] == "release-manager"
    assert promoted.history[0]["registered_at"] == "2026-12-12T12:00:00Z"


def test_rachet_rejects_floor_downgrade_even_with_forged_pass_report(tmp_path: Path) -> None:
    path = tmp_path / "floor.yaml"
    _write_registry(path)
    registry = BaselineFloorRegistry.load(path)
    forged = registry.evaluate(_candidate())
    forged["candidate"]["metrics"]["sharpe"]["value"] = 0.7

    with pytest.raises(IncrementalValueError, match="floor 只升不降"):
        registry.register(forged, approved_by="release-manager")
    assert BaselineFloorRegistry.load(path).metrics["sharpe"]["value"] == pytest.approx(1.0)


def test_cli_negative_verification_writes_reject_evidence(tmp_path: Path) -> None:
    registry_path = tmp_path / "floor.yaml"
    candidate_path = tmp_path / "candidate.json"
    evidence_path = tmp_path / "decision.json"
    _write_registry(registry_path)
    candidate_path.write_text(
        json.dumps(_candidate(sharpe={"value": 0.8, "ci_lower": 0.75, "ci_upper": 0.85, "n": 200})),
        encoding="utf-8",
    )
    out = io.StringIO()

    code = main(
        [
            "value-gate",
            "--registry",
            str(registry_path),
            "--candidate",
            str(candidate_path),
            "--out",
            str(evidence_path),
        ],
        out=out,
        repo=InMemoryRepo(),
    )

    assert code == EXIT_BLOCK
    assert json.loads(out.getvalue())["verdict"] == "reject"
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert evidence["allowed"] is False
    assert "not_better_than_baseline:sharpe" in evidence["reasons"]


@pytest.mark.parametrize(
    ("sharpe", "expected_code", "expected_verdict"),
    [
        (None, EXIT_PASS, "pass"),
        (
            {"value": 1.05, "ci_lower": 0.95, "ci_upper": 1.15, "n": 200},
            EXIT_INCONCLUSIVE,
            "insufficient-evidence",
        ),
    ],
)
def test_cli_maps_pass_and_insufficient_exit_codes(
    tmp_path: Path, sharpe: dict | None, expected_code: int, expected_verdict: str
) -> None:
    registry_path = tmp_path / "floor.yaml"
    candidate_path = tmp_path / "candidate.json"
    _write_registry(registry_path)
    candidate_path.write_text(json.dumps(_candidate(sharpe=sharpe)), encoding="utf-8")

    code = main(
        ["value-gate", "--registry", str(registry_path), "--candidate", str(candidate_path)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
    )

    assert code == expected_code
