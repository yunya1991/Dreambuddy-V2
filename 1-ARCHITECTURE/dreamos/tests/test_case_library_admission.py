# -*- coding: utf-8 -*-
"""GR-F5 写入级强制：washout 三库 add() 无 pass 证据不得落盘。"""

from __future__ import annotations

import json

import pytest

from dreamos.evolution.case_admission import AdmissionDenied
from dreamos.evolution.pump_dump_reversal_case_library import (
    PumpDumpReversalCaseLibrary,
)
from dreamos.evolution.washout_case_library import WashoutCase, WashoutCaseLibrary
from dreamos.evolution.washout_reversal_case_library import WashoutReversalCaseLibrary


def _case(case_id: str = "c1") -> WashoutCase:
    return WashoutCase(
        case_id=case_id,
        coin="BTC",
        entry_time="2026-01-01T00:00:00Z",
        exit_time="2026-01-01T01:00:00Z",
        features_snapshot={f"F{i}": float(i) / 10 for i in range(1, 14)},
        actual_label="washout",
        pnl_pct=0.02,
        reward=WashoutCase.compute_reward(0.02),
        timestamp="2026-01-01T01:00:00Z",
    )


PASS_RECORD = {
    "case_id": "c1",
    "forbidden": {
        "base_model_reproducible": False,
        "ssot_covered": False,
        "process_trace": False,
        "reverse_engineerable": False,
    },
    "dimensions": {
        "correctness": {"score": 0.9, "evidence": "闭环 pnl 已核对"},
        "reusability": {"score": 0.8, "evidence": "可跨币种复用"},
        "incremental": {"score": 0.7, "evidence": "库内无同模式"},
        "cost": {"score": 0.6, "evidence": "单条 JSON"},
    },
}


@pytest.mark.parametrize(
    "library_cls",
    [WashoutCaseLibrary, WashoutReversalCaseLibrary, PumpDumpReversalCaseLibrary],
)
def test_add_without_admission_record_denied(tmp_path, library_cls):
    lib = library_cls(persist_path=str(tmp_path / f"{library_cls.__name__}.json"))
    with pytest.raises(AdmissionDenied) as exc:
        lib.add(_case())
    assert exc.value.exit_code == 3
    assert len(lib) == 0
    assert not (tmp_path / f"{library_cls.__name__}.json").exists()


@pytest.mark.parametrize(
    "library_cls",
    [WashoutCaseLibrary, WashoutReversalCaseLibrary, PumpDumpReversalCaseLibrary],
)
def test_add_with_passing_admission_record_persists(tmp_path, library_cls):
    path = tmp_path / f"{library_cls.__name__}.json"
    lib = library_cls(persist_path=str(path))
    lib.add(_case(), admission=PASS_RECORD)
    assert len(lib) == 1
    assert json.loads(path.read_text(encoding="utf-8"))[0]["case_id"] == "c1"


def test_add_rejected_admission_does_not_replace_existing_case(tmp_path):
    lib = WashoutCaseLibrary()
    lib.add(_case("c1"), admission=PASS_RECORD)
    rejected = json.loads(json.dumps(PASS_RECORD))
    rejected["case_id"] = "c1"
    rejected["dimensions"]["correctness"]["score"] = 0.1

    with pytest.raises(AdmissionDenied):
        lib.add(_case("c1"), admission=rejected)
    assert len(lib) == 1
    assert lib.get("c1").pnl_pct == 0.02


def test_record_case_auto_generates_admission_when_absent():
    from dreamos.evolution.washout_classifier import WashoutClassifier

    classifier = WashoutClassifier(case_library=WashoutCaseLibrary())
    classifier.record_case(_case())
    assert len(classifier.case_library) == 1


def test_record_case_explicit_rejected_admission_still_raises():
    from dreamos.evolution.washout_classifier import WashoutClassifier

    classifier = WashoutClassifier(case_library=WashoutCaseLibrary())
    rejected = json.loads(json.dumps(PASS_RECORD))
    rejected["dimensions"]["correctness"]["score"] = 0.1
    with pytest.raises(AdmissionDenied):
        classifier.record_case(_case(), admission=rejected)
    assert len(classifier.case_library) == 0


def test_record_case_passes_admission_through():
    from dreamos.evolution.washout_classifier import WashoutClassifier

    classifier = WashoutClassifier(case_library=WashoutCaseLibrary())
    classifier.record_case(_case(), admission=PASS_RECORD)
    assert len(classifier.case_library) == 1


@pytest.mark.parametrize(
    ("genome_cls", "library_cls"),
    [
        (
            __import__(
                "dreamos.evolution.washout_reversal_genome", fromlist=["WashoutReversalGenome"]
            ).WashoutReversalGenome,
            WashoutReversalCaseLibrary,
        ),
        (
            __import__(
                "dreamos.evolution.pump_dump_reversal_genome", fromlist=["PumpDumpReversalGenome"]
            ).PumpDumpReversalGenome,
            PumpDumpReversalCaseLibrary,
        ),
    ],
)
def test_genomes_auto_generate_admission(genome_cls, library_cls):
    from dataclasses import replace

    genome = genome_cls.__new__(genome_cls)
    genome.case_library = library_cls()
    # 反转/泵dump 回测产物实际为 5 个特征，不应按 washout 13 维判定不可复用
    case = replace(
        _case(),
        features_snapshot={
            "washout_confidence": 0.8,
            "ending_confidence": 0.7,
            "combined_confidence": 0.75,
            "entry_price": 100.0,
            "hold_days": 2.0,
        },
    )
    genome.record_case(case)
    assert len(genome.case_library) == 1


def test_admission_case_id_mismatch_denied():
    lib = WashoutCaseLibrary()
    record = json.loads(json.dumps(PASS_RECORD))
    record["case_id"] = "other"
    with pytest.raises(AdmissionDenied) as exc:
        lib.add(_case("c1"), admission=record)
    assert exc.value.exit_code == 4
    assert "case_id_mismatch" in exc.value.reasons[0]
