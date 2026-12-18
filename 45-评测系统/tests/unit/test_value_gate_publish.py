# -*- coding: utf-8 -*-
"""A-1：GR-F3 裁决必须落成 eval 报告，deploy 凭证链才取得到（否则生产可绕）。"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from api.cli import EXIT_BLOCK, EXIT_PASS, main
from storage.file_repo import FileRepo

FLOOR = {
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
        }
    },
    "history": [],
}

REJECT = {
    "run_id": "RUN-REJECT",
    "metrics": {"sharpe": {"value": 0.8, "ci_lower": 0.75, "ci_upper": 0.85, "n": 200}},
}
PASS = {
    "run_id": "RUN-PASS",
    "metrics": {"sharpe": {"value": 1.4, "ci_lower": 1.25, "ci_upper": 1.55, "n": 200}},
}


class _Audit:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def append(self, row: dict) -> None:
        self.rows.append(row)


def _write(tmp_path: Path, name: str, payload: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _publish(tmp_path: Path, repo: FileRepo, candidate: dict) -> str:
    out = io.StringIO()
    code = main(
        [
            "value-gate",
            "--registry",
            str(_write(tmp_path, "floor.yaml", FLOOR)),
            "--candidate",
            str(_write(tmp_path, "candidate.json", candidate)),
            "--publish",
            "--purpose",
            "deploy",
        ],
        repo=repo,
        out=out,
    )
    payload = json.loads(out.getvalue())
    assert payload["eval_id"].startswith("EV-")
    assert (
        code
        == {"pass": EXIT_PASS, "reject": EXIT_BLOCK, "insufficient-evidence": 3}[payload["verdict"]]
    )
    return payload["eval_id"]


@pytest.mark.parametrize(("candidate", "expected"), [(REJECT, EXIT_BLOCK), (PASS, EXIT_PASS)])
def test_published_report_controls_deploy_credential(tmp_path, candidate, expected) -> None:
    store = tmp_path / "eval_store.json"
    eval_id = _publish(tmp_path, FileRepo(store), candidate)

    # 新进程：只靠落盘记录即可取到报告并裁决
    fresh = FileRepo(store)
    assert fresh.get_report(eval_id)["verdict"] == ("PASS" if expected == EXIT_PASS else "BLOCK")

    audit = _Audit()
    code = main(
        ["enforce", "--kind", "deploy", "--eval-id", eval_id],
        repo=fresh,
        out=io.StringIO(),
        shadow=False,
        audit_log=audit,
    )
    assert code == expected
    assert audit.rows and audit.rows[-1]["decision"] in {"PASS", "BLOCK"}


def test_shadow_mode_observes_without_blocking(tmp_path) -> None:
    eval_id = _publish(tmp_path, FileRepo(tmp_path / "s.json"), REJECT)
    out = io.StringIO()
    code = main(
        ["enforce", "--kind", "deploy", "--eval-id", eval_id],
        repo=FileRepo(tmp_path / "s.json"),
        out=out,
        shadow=True,
        audit_log=_Audit(),
    )
    assert code == EXIT_PASS
    assert json.loads(out.getvalue())["decision"] == "SHADOW_WOULD_BLOCK"


def test_publish_is_idempotent_by_eval_id(tmp_path) -> None:
    repo = FileRepo(tmp_path / "s.json")
    eval_id = _publish(tmp_path, repo, REJECT)
    again = _publish(tmp_path, repo, REJECT)
    assert again == eval_id
    assert repo.count_for_day(eval_id.split("-")[1]) == 1
