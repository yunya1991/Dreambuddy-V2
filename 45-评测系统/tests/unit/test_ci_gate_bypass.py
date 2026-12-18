# -*- coding: utf-8 -*-
"""test_ci_gate_bypass.py — GR-L2-006 / E-H5 旁路痕迹 ratchet 门禁单测。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))  # noqa: guard-sys-path — 测试需导入模块根 core/evaluators
sys.path.insert(0, str(ROOT / "scripts"))  # noqa: guard-sys-path — scripts 非包，需直接导入 ci_gate

import ci_gate  # noqa: E402
from evaluators.engineering.scan import BYPASS_PATTERNS as EVAL_PATTERNS  # noqa: E402


def _write_wf(dir: Path, name: str, body: str) -> Path:
    path = dir / name
    path.write_text(body, encoding="utf-8")
    return path


def test_patterns_match_evaluator():
    """SSoT 守卫：CI 门禁的模式表必须与 45 评测器完全一致，漂移即红。"""
    assert set(ci_gate.BYPASS_PATTERNS) == set(EVAL_PATTERNS)


def test_clean_workflow_passes(tmp_path):
    wf = tmp_path / "wf"
    wf.mkdir()
    _write_wf(wf, "clean.yml", "jobs:\n  build:\n    steps:\n      - run: pytest -q\n")
    hits = ci_gate.scan_workflows(wf)
    assert hits == []
    rc = ci_gate.main(["--workflows", str(wf), "--baseline", str(tmp_path / "b.txt"), "--ratchet"])
    assert rc == 0


def test_new_bypass_fails(tmp_path):
    wf = tmp_path / "wf"
    wf.mkdir()
    _write_wf(wf, "bad.yml", "jobs:\n  t:\n    steps:\n      - run: pytest -q || true\n")
    hits = ci_gate.scan_workflows(wf)
    assert len(hits) == 1 and hits[0]["label"] == "|| true"
    # 空基线 + ratchet → 新增即失败
    rc = ci_gate.main(["--workflows", str(wf), "--baseline", str(tmp_path / "b.txt"), "--ratchet"])
    assert rc == 1


def test_baselined_occurrence_passes(tmp_path):
    wf = tmp_path / "wf"
    wf.mkdir()
    _write_wf(wf, "legacy.yml", "jobs:\n  t:\n    steps:\n      - run: git stash pop || true\n")
    baseline = tmp_path / "b.txt"
    # 先用当前现状写基线，再 ratchet 应通过
    assert (
        ci_gate.main(["--workflows", str(wf), "--baseline", str(baseline), "--write-baseline"]) == 0
    )
    assert ci_gate.main(["--workflows", str(wf), "--baseline", str(baseline), "--ratchet"]) == 0


def test_incremental_beyond_baseline_fails(tmp_path):
    """基线已登记 1 处同内容痕迹，再新增第 2 处应判失败（只降不升）。"""
    wf = tmp_path / "wf"
    wf.mkdir()
    _write_wf(wf, "a.yml", "steps:\n  - run: pytest || true\n")
    baseline = tmp_path / "b.txt"
    ci_gate.main(["--workflows", str(wf), "--baseline", str(baseline), "--write-baseline"])
    _write_wf(wf, "b.yml", "steps:\n  - run: make test || true\n")  # 第二处，key 相同
    assert ci_gate.main(["--workflows", str(wf), "--baseline", str(baseline), "--ratchet"]) == 1


def test_continue_on_error_detected(tmp_path):
    wf = tmp_path / "wf"
    wf.mkdir()
    _write_wf(
        wf,
        "c.yml",
        "jobs:\n  t:\n    steps:\n      - run: pytest\n        continue-on-error: true\n",
    )
    hits = ci_gate.scan_workflows(wf)
    assert any(h["label"] == "continue-on-error" for h in hits)


def test_non_ratchet_fails_on_any_history(tmp_path):
    wf = tmp_path / "wf"
    wf.mkdir()
    _write_wf(wf, "c.yml", "steps:\n  - run: pytest || true\n")
    rc = ci_gate.main(["--workflows", str(wf), "--baseline", str(tmp_path / "b.txt")])
    assert rc == 1


def test_missing_workflow_dir_errors(tmp_path):
    rc = ci_gate.main(["--workflows", str(tmp_path / "nope")])
    assert rc == 2
