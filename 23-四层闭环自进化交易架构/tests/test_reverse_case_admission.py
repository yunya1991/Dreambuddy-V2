# -*- coding: utf-8 -*-
"""GR-F5 写入级强制：ReverseCaseStore.add_case 非 pass 不得入库。"""

from __future__ import annotations

import pytest
from dreambuddy_evolution.engines.gr_f5_adapter import AdmissionDenied
from dreambuddy_evolution.engines.reverse_case_store import ReverseCaseStore
from dreambuddy_evolution.engines.reverse_deriver import ReverseDeriveResult


def _derive():
    return ReverseDeriveResult(
        per_dimension_correctness={"C1": False},
        per_dimension_cs={"C1": -1.0},
        wrong_dimensions=["C1"],
        root_cause="因子计算错误",
        root_cause_type="factor_error",
        confidence=0.8,
        known_gaps=[],
        optimization_action="降权",
    )


def _admission(case_id="rc-1"):
    return {
        "case_id": case_id,
        "forbidden": {
            "base_model_reproducible": False,
            "ssot_covered": False,
            "process_trace": False,
            "reverse_engineerable": False,
        },
        "dimensions": {
            "correctness": {"score": 0.9, "evidence": "错误维度与实盘结果对齐"},
            "reusability": {"score": 0.8, "evidence": "同类因子错误可复用"},
            "incremental": {"score": 0.7, "evidence": "新错误模式"},
            "cost": {"score": 0.6, "evidence": "单条 JSON"},
        },
    }


def test_add_case_with_empty_admission_denied(tmp_path):
    """None 表示自动生成；显式空对象仍属无效记录，必须拒绝。"""
    store = ReverseCaseStore(storage_path=str(tmp_path / "rc.json"))
    with pytest.raises(AdmissionDenied) as exc:
        store.add_case(_derive(), {"symbol": "BTC"}, {"real_outcome": "SL"}, admission={})
    assert exc.value.exit_code == 4
    assert store.count() == 0


def test_add_case_rejected_denied(tmp_path):
    def verifier(record, *, case_id=None):
        raise AdmissionDenied(2, ["f5_dim_below_threshold:correctness=0.1<0.6"])

    store = ReverseCaseStore(storage_path=str(tmp_path / "rc.json"), verifier=verifier)
    with pytest.raises(AdmissionDenied) as exc:
        store.add_case(_derive(), {"symbol": "BTC"}, {"real_outcome": "SL"}, admission=_admission())
    assert exc.value.exit_code == 2
    assert store.count() == 0


def test_add_case_passed_admission_persists(tmp_path):
    def verifier(record, *, case_id=None):
        assert record["case_id"] == "rc-1"
        return {"verdict": "pass", "allowed": True, "case_id": "rc-1"}

    path = tmp_path / "rc.json"
    store = ReverseCaseStore(storage_path=str(path), verifier=verifier)
    case_id = store.add_case(
        _derive(), {"symbol": "BTC"}, {"real_outcome": "SL"}, admission=_admission()
    )
    assert case_id == "rc-1"
    assert store.count() == 1

    reloaded = ReverseCaseStore(storage_path=str(path), verifier=verifier)
    assert reloaded.count() == 1


def test_auto_evidence_allows_first_closed_error_case(tmp_path):
    store = ReverseCaseStore(storage_path=str(tmp_path / "rc.json"))
    case_id = store.add_case(_derive(), {"symbol": "BTC"}, {"real_outcome": "SL"})
    assert case_id
    assert store.count() == 1


def test_auto_evidence_rejects_unclosed_outcome(tmp_path):
    store = ReverseCaseStore(storage_path=str(tmp_path / "rc.json"))
    with pytest.raises(AdmissionDenied) as exc:
        store.add_case(_derive(), {"symbol": "BTC"}, {})
    assert exc.value.exit_code == 2
    assert store.count() == 0


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), -0.1, 1.1])
def test_auto_evidence_rejects_invalid_confidence(tmp_path, bad_value):
    store = ReverseCaseStore(storage_path=str(tmp_path / "rc.json"))
    derive = _derive()
    derive.confidence = bad_value
    with pytest.raises(AdmissionDenied) as exc:
        store.add_case(derive, {"symbol": "BTC"}, {"real_outcome": "SL"})
    assert exc.value.exit_code == 2
    assert "correctness" in str(exc.value)
    assert store.count() == 0


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf")])
def test_auto_evidence_rejects_nonfinite_outcome_pnl(tmp_path, bad_value):
    store = ReverseCaseStore(storage_path=str(tmp_path / "rc.json"))
    outcome = {
        "real_outcome": "SL",
        "expected_pnl_pct": 0.02,
        "realized_pnl_pct": bad_value,
    }
    with pytest.raises(AdmissionDenied) as exc:
        store.add_case(_derive(), {"symbol": "BTC"}, outcome)
    assert exc.value.exit_code == 2
    assert "correctness" in str(exc.value)
    assert store.count() == 0


def test_auto_evidence_rejects_same_dimension_duplicate(tmp_path):
    store = ReverseCaseStore(storage_path=str(tmp_path / "rc.json"))
    store.add_case(_derive(), {"symbol": "BTC"}, {"real_outcome": "SL"})
    with pytest.raises(AdmissionDenied) as exc:
        store.add_case(_derive(), {"symbol": "ETH"}, {"real_outcome": "TP"})
    assert "incremental" in str(exc.value)
    assert store.count() == 1


def test_auto_evidence_allows_new_dimension_combo(tmp_path):
    store = ReverseCaseStore(storage_path=str(tmp_path / "rc.json"))
    store.add_case(_derive(), {"symbol": "BTC"}, {"real_outcome": "SL"})

    derive = _derive()
    derive.wrong_dimensions = ["C1", "C2"]
    case_id = store.add_case(derive, {"symbol": "ETH"}, {"real_outcome": "SL"})
    assert case_id
    assert store.count() == 2


def test_real_cli_pass_and_forbidden_reject():
    from dreambuddy_evolution.engines.gr_f5_adapter import verify_admission

    decision = verify_admission(_admission("rc-real"))
    assert decision["verdict"] == "pass"

    bad = _admission("rc-real-bad")
    bad["forbidden"]["process_trace"] = True
    with pytest.raises(AdmissionDenied) as exc:
        verify_admission(bad)
    assert exc.value.exit_code == 2


def test_no_wrong_dimensions_still_skips_before_admission(tmp_path):
    """正确案例本就不入错误库：无 wrong_dimensions 时返回 None，也不调门禁。"""
    called = []
    store = ReverseCaseStore(
        storage_path=str(tmp_path / "rc.json"),
        verifier=lambda *a, **k: called.append(1),
    )
    good = ReverseDeriveResult(
        per_dimension_correctness={"C1": True},
        per_dimension_cs={"C1": 1.0},
        wrong_dimensions=[],
        root_cause="",
        root_cause_type="unknown",
        confidence=1.0,
        known_gaps=[],
        optimization_action="none",
    )
    assert store.add_case(good, {}, {}) is None
    assert called == []
