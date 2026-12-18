# -*- coding: utf-8 -*-
"""FileRepo：单机持久化 eval 记录，使 deploy preflight 能跨进程读到报告。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from core.gateway import EvalRequestRecord
from storage.file_repo import FileRepo
from storage.repo import EvalRunRecord, EvidenceRow, sha256_hex

NOW = datetime(2026, 12, 12, 8, 0, 0, tzinfo=timezone.utc)


def _request(eval_id: str = "EV-20261212-000001", key: str = "k-1") -> EvalRequestRecord:
    return EvalRequestRecord(
        eval_id=eval_id,
        idempotency_key=key,
        object_ref="strategy:demo",
        category="finance",
        object_type="strategy",
        submitter="value-gate",
        purpose="deploy",
        priority="normal",
        spec_id="GR-F3@1.0.0",
        env_manifest={},
        spec_hash="a" * 64,
        status="succeeded",
        created_at=NOW,
    )


def _run(eval_id: str = "EV-20261212-000001") -> EvalRunRecord:
    return EvalRunRecord(
        run_id=f"RUN-{eval_id}",
        eval_id=eval_id,
        evaluator_id="GR-F3.incremental-value",
        evaluator_version="1.0.0",
        scorer_versions=None,
        attempt=1,
        spec_hash="a" * 64,
        code_commit=None,
        env_snapshot=None,
        budget_ms=None,
        degraded=False,
        started_at=NOW,
        ended_at=NOW,
        status="succeeded",
    )


def _evidence(run_id: str) -> EvidenceRow:
    digest = sha256_hex("evidence")
    return EvidenceRow(
        evidence_id=f"{run_id}-ev",
        run_id=run_id,
        sha256=digest,
        uri="local://evidence/x.json",
        prev_hash=None,
        hash=digest,
        signed_by=None,
        created_at=NOW,
    )


def _report(eval_id: str = "EV-20261212-000001", verdict: str = "PASS") -> dict:
    return {
        "eval_id": eval_id,
        "run_id": f"RUN-{eval_id}",
        "spec_hash": "a" * 64,
        "verdict": verdict,
        "score": 1.0,
        "n": 182,
        "ci": {"lower": 1.1, "upper": 1.3},
        "thresholds_version": "gr-f3@1",
        "baseline_run_id": "RUN-BASE",
        "block_reasons": [] if verdict == "PASS" else ["not_better_than_baseline:sharpe"],
        "evidence": {"uri": "local://evidence/x.json", "sha256": sha256_hex("evidence")},
        "evaluated_at": "2026-12-12T08:00:00Z",
        "expires_at": "2026-12-19T08:00:00Z",
    }


def _seed(repo: FileRepo, eval_id: str = "EV-20261212-000001", verdict: str = "PASS") -> None:
    repo.insert_request(_request(eval_id))
    repo.insert_run(_run(eval_id))
    repo.insert_evidence(_evidence(f"RUN-{eval_id}"))
    repo.insert_report(_report(eval_id, verdict))


def test_report_survives_new_instance(tmp_path) -> None:
    store = tmp_path / "eval_store.json"
    _seed(FileRepo(store))
    reloaded = FileRepo(store)

    assert reloaded.get_request("EV-20261212-000001").purpose == "deploy"
    assert reloaded.latest_run_for_eval("EV-20261212-000001").evaluator_version == "1.0.0"
    report = reloaded.get_report("EV-20261212-000001")
    assert report["verdict"] == "PASS"
    assert report["evidence"]["sha256"] == sha256_hex("evidence")
    assert report["spec_hash"] == "a" * 64


def test_duplicate_eval_id_and_idempotency_key_rejected(tmp_path) -> None:
    repo = FileRepo(tmp_path / "eval_store.json")
    _seed(repo)

    with pytest.raises(ValueError, match="eval_id 冲突"):
        repo.insert_request(_request())
    with pytest.raises(ValueError, match="幂等键冲突"):
        repo.insert_request(_request("EV-20261212-000002", key="k-1"))


def test_count_for_day_and_unknown_lookups(tmp_path) -> None:
    repo = FileRepo(tmp_path / "eval_store.json")
    _seed(repo)

    assert repo.count_for_day("20261212") == 1
    assert repo.count_for_day("20260101") == 0
    assert repo.get_request("EV-20260101-000001") is None
    assert repo.get_report("EV-20260101-000001") is None
    assert repo.latest_run_for_eval("EV-20260101-000001") is None
