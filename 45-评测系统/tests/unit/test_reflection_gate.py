# -*- coding: utf-8 -*-
"""GR-F5 反思准入门禁：4 维价值评估 + 认知四禁入（三态裁决）。"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from api.cli import EXIT_BLOCK, EXIT_ERROR, EXIT_INCONCLUSIVE, EXIT_PASS, main
from core.reflection_gate import ReflectionGateError, judge
from storage.repo import InMemoryRepo


def _record(**over) -> dict:
    base = {
        "case_id": "CASE-1",
        "forbidden": {
            "base_model_reproducible": False,
            "ssot_covered": False,
            "process_trace": False,
            "reverse_engineerable": False,
        },
        "dimensions": {
            "correctness": {"score": 0.9, "evidence": "与回测统计一致"},
            "reusability": {"score": 0.8, "evidence": "可跨资产复用"},
            "incremental": {"score": 0.7, "evidence": "不可由现有案例推导"},
            "cost": {"score": 0.6, "evidence": "存储/检索成本低"},
        },
    }
    base.update(over)
    return base


def test_clean_record_passes():
    report = judge(_record())
    assert report["verdict"] == "pass"
    assert report["allowed"] is True
    assert report["reasons"] == []


def test_forbidden_flag_rejects():
    record = _record()
    record["forbidden"]["ssot_covered"] = True
    report = judge(record)
    assert report["verdict"] == "reject"
    assert "f5_forbidden:ssot_covered" in report["reasons"]


def test_undeclared_forbidden_is_insufficient():
    record = _record()
    del record["forbidden"]
    report = judge(record)
    assert report["verdict"] == "insufficient-evidence"
    assert "f5_forbidden_undeclared" in report["reasons"]


def test_below_threshold_rejects():
    record = _record()
    record["dimensions"]["correctness"]["score"] = 0.3
    report = judge(record)
    assert report["verdict"] == "reject"
    assert any(r.startswith("f5_dim_below_threshold:correctness") for r in report["reasons"])


def test_missing_evidence_is_insufficient():
    record = _record()
    record["dimensions"]["incremental"] = {"score": 0.9}
    report = judge(record)
    assert report["verdict"] == "insufficient-evidence"
    assert "f5_dim_evidence_missing:incremental" in report["reasons"]


def test_missing_dimensions_is_insufficient():
    report = judge(_record(dimensions={}))
    assert report["verdict"] == "insufficient-evidence"
    assert "f5_dim_evidence_missing:correctness" in report["reasons"]


def test_score_out_of_range_is_insufficient():
    record = _record()
    record["dimensions"]["cost"]["score"] = 1.5
    report = judge(record)
    assert report["verdict"] == "insufficient-evidence"


def test_threshold_override_applied():
    record = _record(min_scores={"correctness": 0.95})
    report = judge(record)
    assert report["verdict"] == "reject"
    assert any(r.startswith("f5_dim_below_threshold:correctness") for r in report["reasons"])


def test_non_object_raises():
    with pytest.raises(ReflectionGateError):
        judge("not-a-dict")


def test_missing_case_id_raises():
    with pytest.raises(ReflectionGateError):
        judge({"forbidden": {}, "dimensions": {}})


def test_cli_pass_and_out(tmp_path: Path):
    record_path = tmp_path / "record.json"
    record_path.write_text(json.dumps(_record()), encoding="utf-8")
    out_path = tmp_path / "eval.json"
    code = main(
        ["case-admission-gate", "--record", str(record_path), "--out", str(out_path)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
    )
    assert code == EXIT_PASS
    assert json.loads(out_path.read_text(encoding="utf-8"))["verdict"] == "pass"


def test_cli_reject_and_insufficient_codes(tmp_path: Path):
    reject = _record()
    reject["dimensions"]["correctness"]["score"] = 0.2
    reject_path = tmp_path / "reject.json"
    reject_path.write_text(json.dumps(reject), encoding="utf-8")

    insufficient = _record()
    insufficient["dimensions"]["cost"] = {"score": 0.9}
    insufficient_path = tmp_path / "insufficient.json"
    insufficient_path.write_text(json.dumps(insufficient), encoding="utf-8")

    assert (
        main(
            ["case-admission-gate", "--record", str(reject_path)],
            out=io.StringIO(),
            repo=InMemoryRepo(),
        )
        == EXIT_BLOCK
    )
    assert (
        main(
            ["case-admission-gate", "--record", str(insufficient_path)],
            out=io.StringIO(),
            repo=InMemoryRepo(),
        )
        == EXIT_INCONCLUSIVE
    )


def test_cli_bad_record_is_error(tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    code = main(
        ["case-admission-gate", "--record", str(bad)],
        out=io.StringIO(),
        repo=InMemoryRepo(),
    )
    assert code == EXIT_ERROR
