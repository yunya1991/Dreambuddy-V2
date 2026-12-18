# -*- coding: utf-8 -*-
"""13 → 45 GR-F6 适配器：journal 映射 + 跨域 CLI 契约（fail-closed）。"""

import importlib.util
from pathlib import Path

import pytest

ADAPTER_PATH = Path(__file__).resolve().parents[1] / "core" / "gr_f6_adapter.py"
_spec = importlib.util.spec_from_file_location("gr_f6_adapter", ADAPTER_PATH)
adapter = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(adapter)  # type: ignore[union-attr]

_STUB = """\
import argparse, json, sys
p = argparse.ArgumentParser()
p.add_argument("cmd")
p.add_argument("--journal", required=True)
p.add_argument("--out", required=True)
a = p.parse_args()
j = json.load(open(a.journal, encoding="utf-8"))
verdict = j.get("_force_verdict", "pass")
default = {"pass": 0, "reject": 2, "insufficient-evidence": 3}[verdict]
exit_code = int(j.get("_force_exit", default))
json.dump({"verdict": verdict, "allowed": verdict == "pass"}, open(a.out, "w", encoding="utf-8"))
sys.exit(exit_code)
"""


def _fake_eval_root(tmp_path: Path) -> Path:
    root = tmp_path / "fake45"
    (root / "api").mkdir(parents=True)
    (root / "api" / "__init__.py").write_text("", encoding="utf-8")
    (root / "api" / "cli.py").write_text(_STUB, encoding="utf-8")
    return root


def test_build_journal_selects_best_is_trial():
    journal = adapter.build_journal(
        strategy_id="s",
        run_id="r",
        n_trials=3,
        is_trials=[{"params": {"a": 1}, "metric": 1.0}, {"params": {"a": 2}, "metric": 2.0}],
        pbo=0.1,
        walk_forward_folds=5,
    )
    assert journal["selected_trial_id"] == "is-1"
    assert journal["n_trials"] == 3
    assert journal["walk_forward_folds"] == 5
    assert {row["split"] for row in journal["trials"]} == {"is"}


def test_build_journal_requires_metric():
    with pytest.raises(ValueError):
        adapter.build_journal(strategy_id="s", run_id="r", n_trials=1, is_trials=[])


def test_journal_from_optimization_marks_in_sample():
    result = {
        "n_trials": 2,
        "history": [
            {"params": {"x": 1}, "calmar": 1.2},
            {"params": {"x": 2}, "calmar": 0.8},
        ],
    }
    journal = adapter.journal_from_optimization(
        result, strategy_id="13-exit-BTC-trend", run_id="R1"
    )
    assert journal["n_trials"] == 2
    assert journal["walk_forward_folds"] == 0
    assert all(row["split"] == "is" for row in journal["trials"])


def test_journal_from_walk_forward_marks_oos_and_folds():
    report = {
        "folds": 4,
        "history": [
            {"params": {"x": 1}, "candidate": {"calmar": 0.5}},
            {"params": {"x": 2}, "candidate": {"calmar": 0.4}},
        ],
    }
    journal = adapter.journal_from_walk_forward(report, strategy_id="s", run_id="R2", n_trials=30)
    assert journal["walk_forward_folds"] == 4
    assert all(row["split"] == "oos" for row in journal["trials"])


def test_evaluate_missing_root_is_fail_closed(tmp_path: Path):
    decision = adapter.evaluate_gr_f6({"a": 1}, eval_root=tmp_path / "absent")
    assert decision["allowed"] is False
    assert decision["verdict"] == "error"
    assert decision["reason"] == "eval_root_missing"


def test_evaluate_pass_via_stub(tmp_path: Path):
    root = _fake_eval_root(tmp_path)
    journal = adapter.build_journal(
        strategy_id="s",
        run_id="r",
        n_trials=10,
        is_trials=[{"params": {"a": 1}, "metric": 1.0}],
        oos_trials=[{"params": {"a": 1}, "metric": 0.3}] * 5,
        pbo=0.1,
    )
    journal["_force_verdict"] = "pass"
    decision = adapter.evaluate_gr_f6(journal, eval_root=root)
    assert decision["allowed"] is True
    assert decision["verdict"] == "pass"
    assert decision["exit_code"] == 0


def test_evaluate_reject_via_stub(tmp_path: Path):
    root = _fake_eval_root(tmp_path)
    journal = adapter.build_journal(
        strategy_id="s",
        run_id="r",
        n_trials=10,
        is_trials=[{"params": {"a": 1}, "metric": 1.0}],
    )
    journal["_force_verdict"] = "reject"
    decision = adapter.evaluate_gr_f6(journal, eval_root=root)
    assert decision["allowed"] is False
    assert decision["verdict"] == "reject"
    assert decision["exit_code"] == 2


def test_evaluate_inconsistent_exit_is_error(tmp_path: Path):
    root = _fake_eval_root(tmp_path)
    journal = adapter.build_journal(
        strategy_id="s",
        run_id="r",
        n_trials=10,
        is_trials=[{"params": {"a": 1}, "metric": 1.0}],
    )
    journal["_force_verdict"] = "pass"
    journal["_force_exit"] = 3  # 退出码与 verdict 不一致 → fail-closed
    decision = adapter.evaluate_gr_f6(journal, eval_root=root)
    assert decision["allowed"] is False
    assert decision["verdict"] == "error"
    assert decision["reason"] == "gr_f6_gate_inconsistent"
