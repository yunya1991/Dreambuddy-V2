# -*- coding: utf-8 -*-
"""G0 提案单门禁：最小 schema 校验（缺项/定性预期阻断进入沙箱）。"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from api.cli import EXIT_BLOCK, EXIT_ERROR, EXIT_PASS, main
from core.proposal_gate import ProposalGateError, judge
from storage.repo import InMemoryRepo


def _proposal(**over) -> dict:
    base = {
        "provenance": {
            "theory": "Ernest Chan, Quantitative Trading",
            "practice": "23/趋势链路/exit",
        },
        "hypothesis": {
            "change": "chandelier_k 3.0→2.5",
            "metric": "calmar",
            "expected_delta": 0.15,
        },
        "baseline": {"run_id": "RUN-20261201"},
        "expected_gain": {"value": 0.15, "unit": "calmar"},
        "eval_plan": {"dataset": "BTC 1H 2024-2026", "method": "purged CV + DSR", "oos": "末 30%"},
        "blast_radius": ["13", "23", "22"],
    }
    base.update(over)
    return base


def test_valid_proposal_passes():
    report = judge(_proposal())
    assert report["ok"] is True
    assert report["verdict"] == "pass"
    assert report["missing"] == []
    assert report["errors"] == []


def test_missing_field_reports_missing():
    proposal = _proposal()
    del proposal["eval_plan"]
    report = judge(proposal)
    assert report["verdict"] == "reject"
    assert "eval_plan" in report["missing"]


def test_qualitative_expected_gain_rejected():
    report = judge(_proposal(expected_gain="显著提升收益"))
    assert report["verdict"] == "reject"
    assert any("expected_gain" in err for err in report["errors"])


def test_provenance_requires_theory_and_practice():
    report = judge(_proposal(provenance={"theory": "book"}))
    assert report["verdict"] == "reject"
    assert any("practice" in err for err in report["errors"])


def test_hypothesis_delta_must_be_numeric():
    report = judge(_proposal(hypothesis={"change": "x", "metric": "calmar"}))
    assert report["verdict"] == "reject"
    assert any("expected_delta" in err for err in report["errors"])


def test_eval_plan_requires_oos():
    report = judge(_proposal(eval_plan={"dataset": "d", "method": "m"}))
    assert report["verdict"] == "reject"
    assert any("eval_plan.oos" in err for err in report["errors"])


def test_blast_radius_must_be_nonempty_list():
    report = judge(_proposal(blast_radius=[]))
    assert report["verdict"] == "reject"
    assert "blast_radius" in report["missing"]


def test_non_object_raises():
    with pytest.raises(ProposalGateError):
        judge("not-a-dict")


def test_cli_pass_writes_report(tmp_path: Path):
    proposal_path = tmp_path / "proposal.json"
    proposal_path.write_text(json.dumps(_proposal()), encoding="utf-8")
    out_path = tmp_path / "report.json"
    code = main(
        ["proposal-gate", "--proposal", str(proposal_path), "--out", str(out_path)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
    )
    assert code == EXIT_PASS
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert report["verdict"] == "pass"


def test_cli_reject_returns_block(tmp_path: Path):
    proposal_path = tmp_path / "proposal.json"
    proposal_path.write_text(json.dumps(_proposal(expected_gain="定性")), encoding="utf-8")
    code = main(
        ["proposal-gate", "--proposal", str(proposal_path)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
    )
    assert code == EXIT_BLOCK


def test_cli_bad_json_is_error(tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    code = main(
        ["proposal-gate", "--proposal", str(bad)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
    )
    assert code == EXIT_ERROR
