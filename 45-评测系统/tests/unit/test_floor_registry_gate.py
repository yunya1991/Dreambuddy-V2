# -*- coding: utf-8 -*-
"""GR-F3 baseline floor 台账完整性门禁单测。

约束来源（GR-F3 / 双层护栏 SPEC §2.2）：
- baseline floor 只升不降（gte 只增 / lte 只减），手工下调即违约；
- 登记与晋级必须带 ``approved_by``（D2 人确认），且审计链不得脱节；
- 同一 strategy_id 不得出现两份 floor（双台账必然漂移）。

门禁本身不另立口径：基础字段校验复用 ``core.incremental_value.BaselineFloorRegistry.load``
（SSoT），本测试用 ``ci_lower <= value <= ci_upper`` 违规用例守卫该复用不被改回自实现。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import yaml
from core.floor_registry_gate import (
    EXIT_BLOCK,
    EXIT_ERROR,
    EXIT_PASS,
    audit_dir,
    main,
    validate_floor,
)
from core.incremental_value import VERSION

REPO_FLOORS = Path(__file__).resolve().parents[2] / "config" / "baseline_floors"


def _metric(
    value: float = -0.12,
    ci_lower: float = -0.27,
    ci_upper: float = 0.001,
    n: int = 213,
    direction: str = "gte",
    min_n: int = 100,
) -> dict:
    return {
        "value": value,
        "ci_lower": ci_lower,
        "ci_upper": ci_upper,
        "n": n,
        "direction": direction,
        "min_n": min_n,
    }


def _document(**over) -> dict:
    doc = {
        "version": VERSION,
        "strategy_id": "demo-strategy",
        "run_id": "bt-demo-0001",
        "registered_at": "2026-12-13T11:00:27Z",
        "approved_by": "user:tester",
        "metrics": {"ret": _metric()},
        "history": [
            {
                "kind": "initial",
                "run_id": "bt-demo-0001",
                "approved_by": "user:tester",
                "registered_at": "2026-12-13T11:00:27Z",
            }
        ],
    }
    doc.update(over)
    return doc


def _write(dir_path: Path, doc: dict, name: str = "floor.yaml") -> Path:
    dir_path.mkdir(parents=True, exist_ok=True)
    path = dir_path / name
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _kinds(issues: list[dict]) -> set[str]:
    return {issue["kind"] for issue in issues}


def test_repo_floor_registry_passes():
    """仓库现存 floor 必须全通过（防止本就失效的台账被门禁"养成"绿）。"""
    issues = audit_dir(REPO_FLOORS)
    assert issues == []
    assert main(["--dir", str(REPO_FLOORS)]) == EXIT_PASS


def test_valid_floor_passes(tmp_path):
    _write(tmp_path, _document())
    assert audit_dir(tmp_path) == []


def test_missing_approved_by_blocks(tmp_path):
    """缺人确认（D2）不得作为基线台账（由 load 的 SSoT 校验兜住）。"""
    doc = _document()
    doc.pop("approved_by")
    path = _write(tmp_path, doc)
    issues = validate_floor(path)
    assert _kinds(issues) == {"invalid_floor"}
    assert main(["--dir", str(tmp_path)]) == EXIT_BLOCK


def test_ci_ordering_violation_caught(tmp_path):
    """ci_lower <= value <= ci_upper 由 SSoT 校验；本门禁不得自实现而漂移。"""
    doc = _document(metrics={"ret": _metric(value=0.5, ci_lower=-0.27, ci_upper=0.001)})
    path = _write(tmp_path, doc)
    assert "invalid_floor" in _kinds(validate_floor(path))


def test_manual_weakening_blocks_for_gte(tmp_path):
    """人手把 gte floor 调低（-0.05 → -0.20）必须被 previous_values 审计链识别。"""
    doc = _document(
        metrics={"ret": _metric(value=-0.20, ci_lower=-0.35, ci_upper=-0.05)},
        history=[
            {
                "kind": "initial",
                "run_id": "bt-demo-0001",
                "approved_by": "user:tester",
                "registered_at": "2026-12-13T11:00:27Z",
            },
            {
                "previous_run_id": "bt-demo-0001",
                "previous_values": {"ret": -0.05},
                "run_id": "bt-demo-0002",
                "approved_by": "user:tester",
                "registered_at": "2026-12-13T12:00:00Z",
            },
        ],
    )
    path = _write(tmp_path, doc)
    assert _kinds(validate_floor(path)) == {"floor_regression"}


def test_regression_blocks_for_lte(tmp_path):
    doc = _document(
        metrics={"mdd": _metric(value=0.25, ci_lower=0.18, ci_upper=0.31, direction="lte")},
        history=[
            {
                "kind": "initial",
                "run_id": "bt-demo-0001",
                "approved_by": "user:tester",
                "registered_at": "2026-12-13T11:00:27Z",
            },
            {
                "previous_run_id": "bt-demo-0001",
                "previous_values": {"mdd": 0.20},
                "run_id": "bt-demo-0002",
                "approved_by": "user:tester",
                "registered_at": "2026-12-13T12:00:00Z",
            },
        ],
    )
    path = _write(tmp_path, doc)
    assert _kinds(validate_floor(path)) == {"floor_regression"}


def test_improvement_passes(tmp_path):
    """gte floor 上调（-0.12 → -0.05）是合法晋级，不得误杀。"""
    doc = _document(
        metrics={"ret": _metric(value=-0.05, ci_lower=-0.20, ci_upper=0.10)},
        history=[
            {
                "kind": "initial",
                "run_id": "bt-demo-0001",
                "approved_by": "user:tester",
                "registered_at": "2026-12-13T11:00:27Z",
            },
            {
                "previous_run_id": "bt-demo-0001",
                "previous_values": {"ret": -0.12},
                "run_id": "bt-demo-0002",
                "approved_by": "user:tester",
                "registered_at": "2026-12-13T12:00:00Z",
            },
        ],
    )
    path = _write(tmp_path, doc)
    assert validate_floor(path) == []


def test_history_missing_approver_blocks(tmp_path):
    doc = _document()
    doc["history"] = [{"kind": "initial", "run_id": "bt-demo-0001"}]
    path = _write(tmp_path, doc)
    assert _kinds(validate_floor(path)) == {"history_missing_approver"}


def test_top_approver_mismatch_blocks(tmp_path):
    """顶层 approved_by 与审计链最后一条不一致 → 台账脱节。"""
    doc = _document()
    doc["history"] = [
        {
            "kind": "initial",
            "run_id": "bt-demo-0001",
            "approved_by": "user:someone-else",
            "registered_at": "2026-12-13T11:00:27Z",
        }
    ]
    path = _write(tmp_path, doc)
    assert _kinds(validate_floor(path)) == {"approver_mismatch"}


def test_empty_history_blocks(tmp_path):
    path = _write(tmp_path, _document(history=[]))
    assert _kinds(validate_floor(path)) == {"empty_history"}


def test_duplicate_strategy_id_across_files_blocks(tmp_path):
    _write(tmp_path, _document(), name="a.yaml")
    _write(tmp_path, _document(run_id="bt-demo-0002"), name="b.yaml")
    assert _kinds(audit_dir(tmp_path)) == {"duplicate_strategy_id"}


def test_empty_dir_passes(tmp_path):
    assert audit_dir(tmp_path) == []
    assert main(["--dir", str(tmp_path)]) == EXIT_PASS


def test_missing_dir_is_error(tmp_path):
    assert main(["--dir", str(tmp_path / "nope")]) == EXIT_ERROR


def test_non_yaml_files_ignored(tmp_path):
    _write(tmp_path, _document())
    (tmp_path / "notes.txt").write_text("not a floor", encoding="utf-8")
    assert audit_dir(tmp_path) == []


def test_json_report_written(tmp_path):
    doc = copy.deepcopy(_document())
    doc.pop("approved_by")
    _write(tmp_path, doc)
    out = tmp_path / "report.json"
    assert main(["--dir", str(tmp_path), "--json", str(out)]) == EXIT_BLOCK
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["ok"] is False
    assert payload["floor_count"] == 1
    assert payload["issues"][0]["kind"] == "invalid_floor"
