# -*- coding: utf-8 -*-
"""diff_coverage_gate.py — GR-L2-002（E-H4 新增行覆盖率）CI 门禁（blocking）。

判定口径沿用 45 工程类评测器 `evaluators.engineering.tests` 的 E-H4：
新增行覆盖率 = 新增且被执行的行数 / 新增行数，≥ 0.80 才通过（无新增行 → 视为
INCONCLUSIVE，不阻断）。

因 45 评测器模块会级联导入存储层，本脚本自持一份零依赖的等价实现
（`compute_diff_coverage` / `DIFF_COVERAGE_MIN`）；与评测器的等价性由单测
`tests/unit/test_diff_coverage_gate.py::test_compute_diff_coverage_matches_evaluator`
与 `::test_threshold_matches_evaluator` 守卫（漂移即红）。

数据面（本轮接入范围）：
- 新增行来自 `git diff --unified=0 <base>...HEAD`（或 `--worktree` 用 `git diff HEAD`）；
- 覆盖行来自 `coverage json` 的 `files[*].executed_lines`（不信任提交方自报数字）；
- 分母只计 coverage 的**可执行语句行**（`executed_lines ∪ missing_lines`），空行/注释/
  文档字符串不计入——否则任何新增文档较多的小文件都会天然低于 80%，门禁不可用；
  文件整体不在 coverage 报告内（未被任何测试导入）时，其新增行**全部按未覆盖计**；
- 只统计 `.py` 且落在 `--scope` 前缀内的文件——本 workflow 在 `45-评测系统` 下运行
  coverage，其他域的新增行不在本次 coverage 数据面内，交由各自域的门禁负责。

退出码：0=通过（含无新增代码行）；1=覆盖率低于下限；2=参数/输入/git 错误。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

DIFF_COVERAGE_MIN = 0.80
DEFAULT_COVERAGE_JSON = "coverage.json"
DEFAULT_SCOPE = ("45-评测系统",)

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def compute_diff_coverage(
    added_lines: dict[str, tuple[int, ...]],
    covered_lines: dict[str, tuple[int, ...]],
) -> float | None:
    """新增行覆盖率 = 新增且被覆盖的行数 / 新增行数；无新增行返回 None。"""
    added = {(path, line) for path, lines in added_lines.items() for line in lines}
    if not added:
        return None
    covered = {(path, line) for path, lines in covered_lines.items() for line in lines}
    return len(added & covered) / len(added)


def _strip_path(raw: str) -> str:
    """去掉 git diff 路径的引号与 a//b/ 前缀。"""
    path = raw.strip()
    if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
        path = path[1:-1]
    if path.startswith(("a/", "b/")):
        path = path[2:]
    return path


def parse_unified_diff(diff_text: str) -> dict[str, tuple[int, ...]]:
    """解析 unified diff 文本，返回 {新文件路径: 新增行号元组}。

    只统计 `+` 行（context 行按新文件行号推进但不计入），因此同时对
    `--unified=0` 与带上下文的 diff 成立。
    """
    added: dict[str, list[int]] = {}
    current: str | None = None
    new_lineno = 0
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            path = _strip_path(line[4:])
            current = None if path == "/dev/null" else path
            new_lineno = 0
            continue
        if line.startswith("diff --git"):
            current = None
            continue
        match = _HUNK_RE.match(line)
        if match:
            new_lineno = int(match.group(1))
            continue
        if current is None or new_lineno == 0:
            continue
        if line.startswith("\\"):  # "\ No newline at end of file"
            continue
        if line.startswith("+"):
            added.setdefault(current, []).append(new_lineno)
            new_lineno += 1
        elif line.startswith("-"):
            continue
        else:  # context 行（' '）与 "\ No newline" 之外一律按 context 推进
            new_lineno += 1
    return {path: tuple(sorted(set(lines))) for path, lines in added.items()}


def select_scope(
    added: dict[str, tuple[int, ...]], repo_root: Path, scopes: list[str] | tuple[str, ...]
) -> dict[str, tuple[int, ...]]:
    """只保留 .py 且落在 scope 前缀内的新增行。"""
    roots = [(repo_root / scope).resolve() for scope in scopes]
    kept: dict[str, tuple[int, ...]] = {}
    for path, lines in added.items():
        if not path.endswith(".py"):
            continue
        absolute = (repo_root / path).resolve()
        if any(absolute == root or root in absolute.parents for root in roots):
            kept[path] = lines
    return kept


def to_coverage_keys(
    added: dict[str, tuple[int, ...]], repo_root: Path, coverage_cwd: Path
) -> dict[str, tuple[int, ...]]:
    """把仓库相对路径换算成 coverage 报告口径（coverage 运行目录相对路径）。"""
    mapped: dict[str, tuple[int, ...]] = {}
    for path, lines in added.items():
        relative = os.path.relpath((repo_root / path).resolve(), coverage_cwd.resolve())
        mapped[Path(relative).as_posix()] = lines
    return mapped


def load_covered_lines(path: Path) -> dict[str, tuple[int, ...]]:
    """从 `coverage json` 读被执行行；结构错误即抛 ValueError（fail-closed）。"""
    covered: dict[str, tuple[int, ...]] = {}
    for name, entry in _load_files(path).items():
        lines = entry.get("executed_lines")
        if not isinstance(lines, list):
            raise ValueError(f"覆盖率报告条目缺少 executed_lines：{name}")
        covered[name] = tuple(sorted({int(line) for line in lines}))
    return covered


def _load_files(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"覆盖率报告不可读：{path}（{exc}）") from exc
    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, dict):
        raise ValueError(f"覆盖率报告缺少 files 段：{path}")
    return {str(name): entry for name, entry in files.items() if isinstance(entry, dict)}


def load_statement_lines(path: Path) -> dict[str, tuple[int, ...]]:
    """从 `coverage json` 读可执行语句行（executed ∪ missing），用作覆盖率分母。"""
    statements: dict[str, tuple[int, ...]] = {}
    for name, entry in _load_files(path).items():
        executed = entry.get("executed_lines") or []
        missing = entry.get("missing_lines") or []
        if not isinstance(executed, list) or not isinstance(missing, list):
            raise ValueError(f"覆盖率报告条目行号非列表：{name}")
        statements[name] = tuple(sorted({int(line) for line in [*executed, *missing]}))
    return statements


def filter_statements(
    added: dict[str, tuple[int, ...]], statements: dict[str, tuple[int, ...]]
) -> dict[str, tuple[int, ...]]:
    """把新增行裁剪到 coverage 可执行语句行；文件不在报告内则保留全部新增行（按未覆盖计）。"""
    filtered: dict[str, tuple[int, ...]] = {}
    for path, lines in added.items():
        known = statements.get(path)
        if known is None:
            filtered[path] = lines
            continue
        known_set = set(known)
        kept = tuple(line for line in lines if line in known_set)
        if kept:
            filtered[path] = kept
    return filtered


def evaluate(
    added: dict[str, tuple[int, ...]],
    covered: dict[str, tuple[int, ...]],
    *,
    statements: dict[str, tuple[int, ...]] | None = None,
    min_coverage: float = DIFF_COVERAGE_MIN,
) -> tuple[int, dict]:
    """返回 (退出码, 明细)。无新增代码行 → 0/no_new_lines（对应评测器 INCONCLUSIVE）。"""
    if statements is not None:
        added = filter_statements(added, statements)
    total = sum(len(lines) for lines in added.values())
    coverage = compute_diff_coverage(added, covered)
    if coverage is None:
        return 0, {"status": "no_new_lines", "coverage": None, "added_lines": 0}
    detail = {
        "status": "pass" if coverage >= min_coverage else "below_min",
        "coverage": coverage,
        "min_coverage": min_coverage,
        "added_lines": total,
        "covered_lines": round(coverage * total),
    }
    return (0 if coverage >= min_coverage else 1), detail


def _default_git(args: list[str]) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败：{result.stderr.strip()}")
    return result.stdout


def _resolve_base(git: Callable[[list[str]], str]) -> str:
    try:
        return git(["merge-base", "origin/main", "HEAD"]).strip()
    except RuntimeError:
        return git(["rev-parse", "HEAD~1"]).strip()


def main(argv: list[str] | None = None, *, git: Callable[[list[str]], str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GR-L2-002 新增行覆盖率门禁（E-H4）")
    parser.add_argument("--coverage-json", default=DEFAULT_COVERAGE_JSON)
    parser.add_argument(
        "--base-ref", default=None, help="对比基线 ref（默认 origin/main 的 merge-base）"
    )
    parser.add_argument("--worktree", action="store_true", help="对比 HEAD 与工作区（本地自检用）")
    parser.add_argument("--min", type=float, default=DIFF_COVERAGE_MIN, dest="min_coverage")
    parser.add_argument("--scope", action="append", default=None, help="统计范围前缀（可多次）")
    parser.add_argument("--repo-root", default=None)
    parser.add_argument("--coverage-cwd", default=None, help="coverage 运行目录")
    args = parser.parse_args(argv)

    git = git or _default_git
    try:
        repo_root = (
            Path(args.repo_root).resolve()
            if args.repo_root
            else Path(git(["rev-parse", "--show-toplevel"]).strip()).resolve()
        )
        coverage_cwd = Path(args.coverage_cwd).resolve() if args.coverage_cwd else Path.cwd()
    except RuntimeError as exc:
        print(f"[GR-L2-002] 错误：{exc}", file=sys.stderr)
        return 2

    try:
        covered = load_covered_lines(Path(args.coverage_json))
        statements = load_statement_lines(Path(args.coverage_json))
    except ValueError as exc:
        print(f"[GR-L2-002] 错误：{exc}", file=sys.stderr)
        return 2

    try:
        if args.worktree:
            base = "HEAD(工作区)"
            diff_text = git(["diff", "--unified=0", "HEAD", "--"])
        else:
            base = args.base_ref or _resolve_base(git)
            diff_text = git(["diff", "--unified=0", "--no-color", f"{base}...HEAD", "--"])
    except RuntimeError as exc:
        print(f"[GR-L2-002] 错误：{exc}", file=sys.stderr)
        return 2

    scopes = args.scope or list(DEFAULT_SCOPE)
    added = to_coverage_keys(
        select_scope(parse_unified_diff(diff_text), repo_root, scopes), repo_root, coverage_cwd
    )
    rc, detail = evaluate(added, covered, statements=statements, min_coverage=args.min_coverage)
    detail["base"] = base
    detail["scope"] = scopes
    print(f"[GR-L2-002] {json.dumps(detail, ensure_ascii=False, sort_keys=True)}")
    return rc


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
