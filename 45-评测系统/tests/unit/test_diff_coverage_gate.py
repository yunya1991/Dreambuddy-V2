# -*- coding: utf-8 -*-
"""test_diff_coverage_gate.py — GR-L2-002 / E-H4 新增行覆盖率门禁单测（全离线）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))  # noqa: guard-sys-path — 测试需导入 45 评测器
sys.path.insert(0, str(ROOT / "scripts"))  # noqa: guard-sys-path — scripts 非包，需直接导入

import diff_coverage_gate  # noqa: E402
from evaluators.engineering.tests import (  # noqa: E402
    DIFF_COVERAGE_MIN as EVAL_MIN,
)
from evaluators.engineering.tests import (  # noqa: E402
    compute_diff_coverage as eval_compute,
)

DIFF_SAMPLE = """diff --git a/45-评测系统/scripts/foo.py b/45-评测系统/scripts/foo.py
index 1111111..2222222 100644
--- a/45-评测系统/scripts/foo.py
+++ b/45-评测系统/scripts/foo.py
@@ -1,2 +1,3 @@
 a = 1
+b = 2
 c = 3
@@ -10,0 +12,2 @@
+x = 0
+y = 0
diff --git a/45-评测系统/docs/old.md b/45-评测系统/docs/old.md
deleted file mode 100644
--- a/45-评测系统/docs/old.md
+++ /dev/null
@@ -1,2 +0,0 @@
-# title
-body
"""


# ---------- SSoT 漂移守卫 ----------


def test_threshold_matches_evaluator():
    assert diff_coverage_gate.DIFF_COVERAGE_MIN == EVAL_MIN


@pytest.mark.parametrize(
    "added,covered",
    [
        ({"a.py": (1, 2, 3, 4)}, {"a.py": (1, 2)}),
        ({"a.py": (1,), "b.py": (2,)}, {"b.py": (2,)}),
        ({"a.py": (1, 2)}, {"a.py": (1, 2)}),
        ({"a.py": ()}, {}),
    ],
)
def test_compute_diff_coverage_matches_evaluator(added, covered):
    assert diff_coverage_gate.compute_diff_coverage(added, covered) == eval_compute(added, covered)


# ---------- diff 解析 ----------


def test_parse_unified_diff_keeps_only_added_lines():
    added = diff_coverage_gate.parse_unified_diff(DIFF_SAMPLE)
    assert added == {"45-评测系统/scripts/foo.py": (2, 12, 13)}


def test_parse_unified_diff_skips_deleted_file():
    added = diff_coverage_gate.parse_unified_diff(DIFF_SAMPLE)
    assert "45-评测系统/docs/old.md" not in added


def test_parse_unified_diff_empty():
    assert diff_coverage_gate.parse_unified_diff("") == {}


def test_parse_unified_diff_quoted_path():
    text = (
        'diff --git "a/x y/z.py" "b/x y/z.py"\n'
        '--- "a/x y/z.py"\n'
        '+++ "b/x y/z.py"\n'
        "@@ -0,0 +1,1 @@\n"
        "+pass\n"
    )
    assert diff_coverage_gate.parse_unified_diff(text) == {"x y/z.py": (1,)}


# ---------- 范围与路径归一 ----------


def test_select_scope_drops_non_python_and_outside(tmp_path):
    added = {
        "45-评测系统/scripts/foo.py": (2,),
        "45-评测系统/docs/a.md": (1,),
        "61-工程护栏工程/rules/x.py": (1,),
    }
    scoped = diff_coverage_gate.select_scope(added, tmp_path, ["45-评测系统"])
    assert scoped == {"45-评测系统/scripts/foo.py": (2,)}


def test_to_coverage_keys_relpath_from_coverage_cwd(tmp_path):
    added = {"45-评测系统/scripts/foo.py": (2,)}
    keys = diff_coverage_gate.to_coverage_keys(added, tmp_path, tmp_path / "45-评测系统")
    assert keys == {"scripts/foo.py": (2,)}


def test_load_covered_lines(tmp_path):
    payload = {
        "files": {
            "scripts/foo.py": {"executed_lines": [2, 12, 13], "summary": {}},
            "scripts/bar.py": {"executed_lines": []},
        }
    }
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert diff_coverage_gate.load_covered_lines(path) == {
        "scripts/foo.py": (2, 12, 13),
        "scripts/bar.py": (),
    }


def test_load_statement_lines_uses_executed_plus_missing(tmp_path):
    payload = {
        "files": {
            "scripts/foo.py": {"executed_lines": [2], "missing_lines": [5, 6], "summary": {}},
        }
    }
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert diff_coverage_gate.load_statement_lines(path) == {"scripts/foo.py": (2, 5, 6)}


def test_filter_statements_drops_blank_and_comment_lines():
    added = {"a.py": (1, 2, 3, 4, 5)}
    statements = {"a.py": (2, 4)}
    assert diff_coverage_gate.filter_statements(added, statements) == {"a.py": (2, 4)}


def test_filter_statements_keeps_whole_file_when_absent_from_report():
    added = {"a.py": (1, 2, 3)}
    assert diff_coverage_gate.filter_statements(added, {}) == {"a.py": (1, 2, 3)}


# ---------- 判定 ----------


def test_evaluate_pass():
    rc, detail = diff_coverage_gate.evaluate(
        {"a.py": (1, 2, 3, 4)}, {"a.py": (1, 2, 3, 4)}, min_coverage=0.80
    )
    assert rc == 0
    assert detail["status"] == "pass"


def test_evaluate_low_blocks():
    rc, detail = diff_coverage_gate.evaluate(
        {"a.py": (1, 2, 3, 4)}, {"a.py": (1, 2)}, min_coverage=0.80
    )
    assert rc == 1
    assert detail["status"] == "below_min"
    assert detail["coverage"] == pytest.approx(0.5)


def test_evaluate_no_new_lines_passes_as_inconclusive():
    rc, detail = diff_coverage_gate.evaluate({}, {}, min_coverage=0.80)
    assert rc == 0
    assert detail["status"] == "no_new_lines"


# ---------- CLI 集成 ----------


def _write_coverage(
    tmp_path: Path, files: dict[str, list[int]], missing: dict[str, list[int]] | None = None
) -> Path:
    missing = missing or {}
    payload = {
        "files": {
            name: {
                "executed_lines": lines,
                "missing_lines": missing.get(name, []),
                "summary": {},
            }
            for name, lines in files.items()
        }
    }
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _git_with(diff_text: str):
    def _git(args: list[str]) -> str:
        assert args[0] == "diff", args
        return diff_text

    return _git


def test_main_pass(tmp_path):
    cov = _write_coverage(tmp_path, {"scripts/b/x.py": [1, 2]})
    diff = (
        "diff --git a/45-评测系统/scripts/b/x.py b/45-评测系统/scripts/b/x.py\n"
        "--- a/45-评测系统/scripts/b/x.py\n"
        "+++ b/45-评测系统/scripts/b/x.py\n"
        "@@ -0,0 +1,2 @@\n"
        "+a = 1\n"
        "+b = 2\n"
    )
    rc = diff_coverage_gate.main(
        [
            "--coverage-json",
            str(cov),
            "--base-ref",
            "HEAD~1",
            "--repo-root",
            str(tmp_path),
            "--coverage-cwd",
            str(tmp_path / "45-评测系统"),
        ],
        git=_git_with(diff),
    )
    assert rc == 0


def test_main_low_coverage_blocks(tmp_path):
    cov = _write_coverage(
        tmp_path,
        {"scripts/b/x.py": [1]},
        missing={"scripts/b/x.py": [2]},
    )
    diff = (
        "diff --git a/45-评测系统/scripts/b/x.py b/45-评测系统/scripts/b/x.py\n"
        "--- a/45-评测系统/scripts/b/x.py\n"
        "+++ b/45-评测系统/scripts/b/x.py\n"
        "@@ -0,0 +1,2 @@\n"
        "+a = 1\n"
        "+b = 2\n"
    )
    rc = diff_coverage_gate.main(
        [
            "--coverage-json",
            str(cov),
            "--base-ref",
            "HEAD~1",
            "--repo-root",
            str(tmp_path),
            "--coverage-cwd",
            str(tmp_path / "45-评测系统"),
        ],
        git=_git_with(diff),
    )
    assert rc == 1


def test_main_ignores_blank_and_comment_lines_in_denominator(tmp_path):
    # 新增 5 行，其中只有 1/2/3 是可执行语句且全部被执行 → 100%，不应被空行/注释拉低
    cov = _write_coverage(
        tmp_path,
        {"scripts/c/y.py": [1, 2, 3]},
        missing={"scripts/c/y.py": [9]},
    )
    diff = (
        "diff --git a/45-评测系统/scripts/c/y.py b/45-评测系统/scripts/c/y.py\n"
        "--- a/45-评测系统/scripts/c/y.py\n"
        "+++ b/45-评测系统/scripts/c/y.py\n"
        "@@ -0,0 +1,5 @@\n"
        "+a = 1\n"
        "+b = 2\n"
        "+c = 3\n"
        "+\n"
        "+# 注释\n"
    )
    rc = diff_coverage_gate.main(
        [
            "--coverage-json",
            str(cov),
            "--base-ref",
            "HEAD~1",
            "--repo-root",
            str(tmp_path),
            "--coverage-cwd",
            str(tmp_path / "45-评测系统"),
        ],
        git=_git_with(diff),
    )
    assert rc == 0


def test_main_counts_uncovered_statements(tmp_path):
    # 语句 1/2 被执行、3 未执行；空行不计入分母 → 2/3 < 0.80 → 阻断
    cov = _write_coverage(
        tmp_path,
        {"scripts/d/z.py": [1, 2]},
        missing={"scripts/d/z.py": [3]},
    )
    diff = (
        "diff --git a/45-评测系统/scripts/d/z.py b/45-评测系统/scripts/d/z.py\n"
        "--- a/45-评测系统/scripts/d/z.py\n"
        "+++ b/45-评测系统/scripts/d/z.py\n"
        "@@ -0,0 +1,4 @@\n"
        "+a = 1\n"
        "+b = 2\n"
        "+c = 3\n"
        "+\n"
    )
    rc = diff_coverage_gate.main(
        [
            "--coverage-json",
            str(cov),
            "--base-ref",
            "HEAD~1",
            "--repo-root",
            str(tmp_path),
            "--coverage-cwd",
            str(tmp_path / "45-评测系统"),
        ],
        git=_git_with(diff),
    )
    assert rc == 1


def test_main_missing_coverage_json_rc2(tmp_path):
    rc = diff_coverage_gate.main(
        [
            "--coverage-json",
            str(tmp_path / "nope.json"),
            "--base-ref",
            "HEAD~1",
            "--repo-root",
            str(tmp_path),
            "--coverage-cwd",
            str(tmp_path),
        ],
        git=_git_with(""),
    )
    assert rc == 2


def test_main_bad_coverage_json_rc2(tmp_path):
    path = tmp_path / "coverage.json"
    path.write_text("{not json", encoding="utf-8")
    rc = diff_coverage_gate.main(
        [
            "--coverage-json",
            str(path),
            "--base-ref",
            "HEAD~1",
            "--repo-root",
            str(tmp_path),
            "--coverage-cwd",
            str(tmp_path),
        ],
        git=_git_with(""),
    )
    assert rc == 2


def test_main_git_failure_rc2(tmp_path):
    cov = _write_coverage(tmp_path, {})

    def _git(args: list[str]) -> str:
        raise RuntimeError("git 不可用")

    rc = diff_coverage_gate.main(
        [
            "--coverage-json",
            str(cov),
            "--base-ref",
            "HEAD~1",
            "--repo-root",
            str(tmp_path),
            "--coverage-cwd",
            str(tmp_path),
        ],
        git=_git,
    )
    assert rc == 2
