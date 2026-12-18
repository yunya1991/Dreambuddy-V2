# -*- coding: utf-8 -*-
"""GR-F6：参数优化不得调成过拟合（三态裁决 + CLI 退出码）。"""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from api.cli import EXIT_BLOCK, EXIT_ERROR, EXIT_INCONCLUSIVE, EXIT_PASS, main
from core.optimization_gate import OptimizationGateError, judge
from storage.repo import InMemoryRepo

NOW = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)


def _journal(**over) -> dict:
    base = {
        "strategy_id": "strategy-a",
        "run_id": "OPT-RUN-1",
        "baseline_run_id": "RUN-BASE",
        "n_trials": 12,
        "walk_forward_folds": 5,
        "selection_split": "is",
        "selected_trial_id": "t1",
        "pbo": 0.10,
        "trials": [
            {"trial_id": "t1", "params_id": "p1", "split": "is", "metric": 1.5},
            {"trial_id": "t2", "params_id": "p1", "split": "oos", "metric": 0.4},
            {"trial_id": "t3", "params_id": "p2", "split": "is", "metric": 1.0},
            {"trial_id": "t4", "params_id": "p2", "split": "oos", "metric": 0.2},
        ],
    }
    base.update(over)
    return base


def test_clean_journal_passes():
    report = judge(_journal(), clock=lambda: NOW)
    assert report["verdict"] == "pass"
    assert report["allowed"] is True
    assert report["reasons"] == []


def test_unregistered_trials_rejected():
    report = judge(_journal(n_trials=0), clock=lambda: NOW)
    assert report["verdict"] == "reject"
    assert "f6_n_trials_missing" in report["reasons"]


def test_selection_on_oos_rejected():
    report = judge(_journal(selection_split="oos"), clock=lambda: NOW)
    assert report["verdict"] == "reject"
    assert "f6_selected_on_oos" in report["reasons"]


def test_pbo_exceeded_rejected():
    report = judge(_journal(pbo=0.61), clock=lambda: NOW)
    assert report["verdict"] == "reject"
    assert any(reason.startswith("f6_pbo_exceeded") for reason in report["reasons"])


def test_pbo_missing_is_insufficient():
    report = judge(_journal(pbo=None), clock=lambda: NOW)
    assert report["verdict"] == "insufficient-evidence"
    assert "f6_pbo_missing" in report["reasons"]


def test_folds_low_is_insufficient():
    report = judge(_journal(walk_forward_folds=3), clock=lambda: NOW)
    assert report["verdict"] == "insufficient-evidence"
    assert any(reason.startswith("f6_folds_low") for reason in report["reasons"])


def test_no_oos_confirmation_is_insufficient():
    trials = [trial for trial in _journal()["trials"] if trial["split"] == "is"]
    report = judge(_journal(trials=trials), clock=lambda: NOW)
    assert report["verdict"] == "insufficient-evidence"
    assert "f6_no_oos_confirmation" in report["reasons"]


def test_winner_oos_collapse_rejected():
    """样本内最优 IS>0 但样本外 <=0 → 典型过拟合，reject。"""
    trials = [
        {"trial_id": "t1", "params_id": "p1", "split": "is", "metric": 1.5},
        {"trial_id": "t2", "params_id": "p1", "split": "oos", "metric": -0.1},
        {"trial_id": "t3", "params_id": "p2", "split": "is", "metric": 1.0},
        {"trial_id": "t4", "params_id": "p2", "split": "oos", "metric": 0.2},
    ]
    report = judge(_journal(trials=trials), clock=lambda: NOW)
    assert report["verdict"] == "reject"
    assert "f6_winner_oos_collapsed" in report["reasons"]


def test_winner_without_oos_is_insufficient():
    """IS 最优参数缺样本外确认（其他参数有 OOS）→ 证据不足。"""
    trials = [
        {"trial_id": "t1", "params_id": "p1", "split": "is", "metric": 1.5},
        {"trial_id": "t3", "params_id": "p2", "split": "is", "metric": 1.0},
        {"trial_id": "t4", "params_id": "p2", "split": "oos", "metric": 0.2},
    ]
    report = judge(_journal(trials=trials), clock=lambda: NOW)
    assert report["verdict"] == "insufficient-evidence"
    assert "f6_winner_oos_missing" in report["reasons"]


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-dict",
        {"strategy_id": "s"},
    ],
)
def test_schema_errors_raise(bad):
    with pytest.raises(OptimizationGateError):
        judge(bad)


def test_selected_trial_must_exist():
    with pytest.raises(OptimizationGateError, match="selected_trial_id"):
        judge(_journal(selected_trial_id="missing"), clock=lambda: NOW)


def test_cli_pass_and_out_report(tmp_path: Path):
    journal_path = tmp_path / "journal.json"
    journal_path.write_text(json.dumps(_journal()), encoding="utf-8")
    out_path = tmp_path / "report.json"
    buf = io.StringIO()

    code = main(
        ["optimize-gate", "--journal", str(journal_path), "--out", str(out_path)],
        out=buf,
        repo=InMemoryRepo(),
        clock=lambda: NOW,
    )

    assert code == EXIT_PASS
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert report["verdict"] == "pass"
    assert report["allowed"] is True


def test_cli_reject_and_insufficient_exit_codes(tmp_path: Path):
    reject_path = tmp_path / "reject.json"
    reject_path.write_text(json.dumps(_journal(pbo=0.9)), encoding="utf-8")
    insufficient_path = tmp_path / "insufficient.json"
    insufficient_path.write_text(json.dumps(_journal(pbo=None)), encoding="utf-8")

    assert (
        main(
            ["optimize-gate", "--journal", str(reject_path)],
            out=io.StringIO(),
            repo=InMemoryRepo(),
            clock=lambda: NOW,
        )
        == EXIT_BLOCK
    )
    assert (
        main(
            ["optimize-gate", "--journal", str(insufficient_path)],
            out=io.StringIO(),
            repo=InMemoryRepo(),
            clock=lambda: NOW,
        )
        == EXIT_INCONCLUSIVE
    )


def test_cli_bad_journal_is_error(tmp_path: Path):
    bad_path = tmp_path / "bad.json"
    bad_path.write_text("{not json", encoding="utf-8")
    code = main(
        ["optimize-gate", "--journal", str(bad_path)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
        clock=lambda: NOW,
    )
    assert code == EXIT_ERROR
