# -*- coding: utf-8 -*-
"""GR-F5 写入级强制：共享准入器契约。"""

from __future__ import annotations

import json

import pytest

from dreamos.evolution.case_admission import (
    AdmissionDenied,
    build_admission_record,
    build_case_admission,
    verify_admission,
)


def _pass_runner(record, cwd):
    return 0, {
        "verdict": "pass",
        "allowed": True,
        "case_id": record["case_id"],
        "reasons": [],
    }


def test_build_record_maps_case_and_evidence():
    record = build_admission_record(
        case_id="c1",
        correctness=(0.9, "pnl 与逐笔一致"),
        reusability=(0.8, "可跨币种复用"),
        incremental=(0.7, "无同象限样本"),
        cost=(0.6, "单条 JSON"),
    )
    assert record["case_id"] == "c1"
    assert all(v is False for v in record["forbidden"].values())
    assert record["dimensions"]["correctness"] == {
        "score": 0.9,
        "evidence": "pnl 与逐笔一致",
    }


def test_missing_dimension_is_denied_before_subprocess():
    called = []
    with pytest.raises(AdmissionDenied) as exc:
        verify_admission(
            {"case_id": "c1"}, runner=lambda r, c: called.append(1) or _pass_runner(r, c)
        )
    assert exc.value.exit_code == 3
    assert "admission_record_invalid" in exc.value.reasons[0]
    assert called == []


def test_pass_allows_write():
    decision = verify_admission(
        build_admission_record(
            "c1",
            correctness=(0.9, "e"),
            reusability=(0.8, "e"),
            incremental=(0.7, "e"),
            cost=(0.6, "e"),
        ),
        runner=_pass_runner,
    )
    assert decision["allowed"] is True


def test_reject_denies_write():
    def runner(record, cwd):
        return 2, {"verdict": "reject", "allowed": False, "reasons": ["f5_forbidden:process_trace"]}

    with pytest.raises(AdmissionDenied) as exc:
        verify_admission(_record(), runner=runner)
    assert exc.value.exit_code == 2
    assert "f5_forbidden:process_trace" in exc.value.reasons


def test_insufficient_denies_write():
    def runner(record, cwd):
        return 3, {"verdict": "insufficient-evidence", "allowed": False, "reasons": ["gap"]}

    with pytest.raises(AdmissionDenied) as exc:
        verify_admission(_record(), runner=runner)
    assert exc.value.exit_code == 3


def test_gate_error_denies_write_fail_closed():
    def runner(record, cwd):
        return 4, {"error": "boom"}

    with pytest.raises(AdmissionDenied) as exc:
        verify_admission(_record(), runner=runner)
    assert exc.value.exit_code == 4


def test_inconsistent_payload_denies_write():
    def runner(record, cwd):
        return 0, {"verdict": "reject", "allowed": False, "reasons": []}

    with pytest.raises(AdmissionDenied) as exc:
        verify_admission(_record(), runner=runner)
    assert exc.value.exit_code == 4
    assert "inconsistent" in exc.value.reasons[0]


def test_real_cli_pass_and_reject(tmp_path):
    ok = build_admission_record(
        "c-real",
        correctness=(0.9, "pnl 与收盘价一致"),
        reusability=(0.8, "可复用"),
        incremental=(0.7, "无重复"),
        cost=(0.6, "存储低"),
    )
    decision = verify_admission(ok)
    assert decision["verdict"] == "pass"

    bad = json.loads(json.dumps(ok))
    bad["forbidden"]["process_trace"] = True
    with pytest.raises(AdmissionDenied) as exc:
        verify_admission(bad)
    assert exc.value.exit_code == 2


def _record() -> dict:
    return build_admission_record(
        "c1",
        correctness=(0.9, "e"),
        reusability=(0.8, "e"),
        incremental=(0.7, "e"),
        cost=(0.6, "e"),
    )


# ---------------------------------------------------------------- 自动证据生成


def _closed_case(**overrides):
    from dreamos.evolution.washout_case_library import WashoutCase

    pnl = overrides.pop("pnl_pct", 0.03)
    payload = {
        "case_id": "auto-1",
        "coin": "BTC",
        "entry_time": "2026-01-01T00:00:00Z",
        "exit_time": "2026-01-01T02:00:00Z",
        "features_snapshot": {f"F{i}": float(i) / 10 for i in range(1, 14)},
        "actual_label": "washout",
        "pnl_pct": pnl,
        "reward": WashoutCase.compute_reward(pnl),
        "timestamp": "2026-01-01T02:00:01Z",
    }
    payload.update(overrides)
    return WashoutCase(**payload)


def test_pass_audit_preserves_dimension_evidence_and_forbidden_declaration(tmp_path):
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    record = build_case_admission(_closed_case(), WashoutCaseLibrary())
    audit_path = tmp_path / "washout.admission.jsonl"
    verify_admission(record, runner=_pass_runner, audit_path=str(audit_path))

    entry = json.loads(audit_path.read_text(encoding="utf-8").splitlines()[0])
    assert entry["case_id"] == record["case_id"]
    assert entry["verdict"] == "pass"
    assert entry["forbidden"] == record["forbidden"]
    assert entry["dimensions"] == record["dimensions"]
    assert "未提供成交回执" in entry["dimensions"]["correctness"]["evidence"]


def test_auto_evidence_complete_case_passes_real_gate():
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    case = _closed_case()
    record = build_case_admission(case, WashoutCaseLibrary())

    assert record["case_id"] == "auto-1"
    assert record["dimensions"]["correctness"]["score"] >= 0.6
    assert "未提供成交回执" in record["dimensions"]["correctness"]["evidence"]
    assert record["dimensions"]["reusability"]["score"] >= 0.6
    assert record["dimensions"]["incremental"]["score"] >= 0.6

    decision = verify_admission(record)
    assert decision["verdict"] == "pass"


def test_auto_evidence_external_fill_match_raises_correctness():
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    case = _closed_case(pnl_pct=0.03)
    record = build_case_admission(
        case, WashoutCaseLibrary(), realized_pnl_pct=0.03005, fill_ref="fill-123"
    )
    assert record["dimensions"]["correctness"]["score"] >= 0.9
    assert "fill-123" in record["dimensions"]["correctness"]["evidence"]
    assert verify_admission(record)["verdict"] == "pass"


def test_auto_evidence_external_pnl_mismatch_rejects():
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    case = _closed_case(pnl_pct=0.03)
    record = build_case_admission(case, WashoutCaseLibrary(), realized_pnl_pct=-0.02)
    assert record["dimensions"]["correctness"]["score"] == 0.0
    with pytest.raises(AdmissionDenied) as exc:
        verify_admission(record)
    assert exc.value.exit_code == 2
    assert any("correctness" in r for r in exc.value.reasons)


def test_auto_evidence_reward_inconsistency_rejects():
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    case = _closed_case(reward=0.01)
    record = build_case_admission(case, WashoutCaseLibrary())
    assert record["dimensions"]["correctness"]["score"] == 0.0


def test_auto_evidence_missing_features_lowers_reusability():
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    case = _closed_case(features_snapshot={"F1": 1.0})
    record = build_case_admission(case, WashoutCaseLibrary())
    assert record["dimensions"]["reusability"]["score"] < 0.6
    with pytest.raises(AdmissionDenied) as exc:
        verify_admission(record)
    assert exc.value.exit_code == 2


def test_auto_evidence_near_duplicate_lowers_incremental():
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    lib = WashoutCaseLibrary()
    original = _closed_case(case_id="orig")
    lib.add(original, admission=PASS_RECORD_FOR("orig"))
    duplicate = _closed_case(case_id="dup")
    record = build_case_admission(duplicate, lib)
    assert record["dimensions"]["incremental"]["score"] < 0.6
    assert "orig" in record["dimensions"]["incremental"]["evidence"]


def test_auto_evidence_same_id_update_excludes_self_from_duplicate_check():
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    lib = WashoutCaseLibrary()
    original = _closed_case(case_id="auto-1", pnl_pct=0.02)
    lib.add(original, admission=PASS_RECORD_FOR("auto-1"))
    update = _closed_case(case_id="auto-1", pnl_pct=0.021)
    record = build_case_admission(update, lib)
    assert record["dimensions"]["incremental"]["score"] >= 0.6


def test_auto_evidence_empty_knn_on_nonempty_library_is_not_treated_as_unique():
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    lib = WashoutCaseLibrary()
    lib.add(_closed_case(case_id="orig"), admission=PASS_RECORD_FOR("orig"))
    lib.knn_search = lambda *a, **k: []  # 模拟内部 FAIL-OPEN

    record = build_case_admission(_closed_case(case_id="dup"), lib)
    assert record["dimensions"]["incremental"]["score"] == 0.0
    assert "查重" in record["dimensions"]["incremental"]["evidence"]


def test_auto_evidence_cost_grows_with_payload():
    from dreamos.evolution.washout_case_library import WashoutCaseLibrary

    small = build_case_admission(_closed_case(), WashoutCaseLibrary())
    big_case = _closed_case(features_snapshot={f"F{i}": 1.0 for i in range(5000)})
    big = build_case_admission(big_case, WashoutCaseLibrary())
    assert big["dimensions"]["cost"]["score"] < small["dimensions"]["cost"]["score"]


def PASS_RECORD_FOR(case_id: str) -> dict:
    return build_admission_record(
        case_id,
        correctness=(0.9, "e"),
        reusability=(0.9, "e"),
        incremental=(0.9, "e"),
        cost=(0.9, "e"),
    )
