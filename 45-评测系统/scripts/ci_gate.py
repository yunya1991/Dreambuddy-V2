# -*- coding: utf-8 -*-
"""ci_gate.py — GR-L2-006（E-H5 旁路痕迹）CI ratchet 门禁（blocking）。

判定口径沿用 45 工程类评测器 `evaluators.engineering.scan` 的 E-H5 规则：
CI 中出现 `|| true` / `|| :` / `--exit-code 0` / `continue-on-error` /
`--no-verify` / skip 标记即视为「旁路痕迹」。

因 45 评测器模块会级联导入存储层，本脚本仅用于 CI 快速门禁，故**自持一份**
零依赖的 `BYPASS_PATTERNS`；与评测器的等价性由单测
`tests/unit/test_ci_gate_bypass.py::test_patterns_match_evaluator` 守卫（漂移即红）。

ratchet 语义（只降不升）：
- 已有历史痕迹登记在基线文件（默认 `config/ci_bypass_baseline.txt`）；
- `--ratchet` 只对**超出基线计数的新增痕迹**判失败，避免历史存量直接卡死 CI；
- 不带 `--ratchet` 时任意痕迹即失败（终态用）。
- `--write-baseline` 以当前工作流现状重写基线（收编动作，需人确认后使用）。

退出码：0=通过；1=发现新增/存在旁路痕迹；2=参数或路径错误。
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

# 与 evaluators/engineering/scan.py::BYPASS_PATTERNS 必须完全一致（单测守卫）。
BYPASS_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (r"\|\| true", "shell", "|| true"),
    (r"\|\| :", "shell", "|| :"),
    (r"--exit-code 0", "lint", "--exit-code 0"),
    (r"continue-on-error", "ci", "continue-on-error"),
    (r"--no-verify", "git", "--no-verify"),
    (r"-m 'not", "skip", "skip 标记"),
    (r"pytest\.mark\.skip", "skip", "skip 标记"),
    (r"unittest\.skip", "skip", "skip 标记"),
)

DEFAULT_BASELINE = Path("config") / "ci_bypass_baseline.txt"


def _iter_lines(path: Path):
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for lineno, line in enumerate(text.splitlines(), start=1):
        yield lineno, line


def scan_workflows(root: Path) -> list[dict]:
    """扫描工作流目录下所有 yml/yaml，返回命中的旁路痕迹清单。"""
    if not root.exists():
        raise FileNotFoundError(f"工作流目录不存在：{root}")
    hits: list[dict] = []
    files = sorted(
        [p for p in root.rglob("*") if p.suffix.lower() in (".yml", ".yaml") and p.is_file()]
    )
    for path in files:
        for lineno, line in _iter_lines(path):
            for pattern, kind, label in BYPASS_PATTERNS:
                if re.search(pattern, line):
                    hits.append(
                        {
                            "file": str(path),
                            "line": lineno,
                            "kind": kind,
                            "label": label,
                            "text": line.strip(),
                            # 基线键与行号解耦：只保留标签 + 去空白后的整行内容。
                            "key": f"{label}\t{line.strip()}",
                        }
                    )
                    break  # 一行只记一次，避免多重包含重复计数
    return hits


def load_baseline(path: Path) -> Counter:
    """基线为「key 每行一条」的文本，计数成多重集合以支持同内容多处出现。"""
    counts: Counter = Counter()
    if not path.exists():
        return counts
    for _, line in _iter_lines(path):
        key = line.rstrip("\n")
        if key:
            counts[key] += 1
    return counts


def write_baseline(path: Path, hits: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = sorted(hit["key"] for hit in hits)
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def _new_hits(hits: list[dict], baseline: Counter) -> list[dict]:
    """返回超出现有基线计数的增量痕迹（同一 key 第 N 次出现超过基线即新增）。"""
    seen: Counter = Counter()
    incremental: list[dict] = []
    for hit in hits:
        key = hit["key"]
        seen[key] += 1
        if seen[key] > baseline.get(key, 0):
            incremental.append(hit)
    return incremental


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="ci_gate", description="GR-L2-006 旁路痕迹 ratchet 门禁（E-H5）"
    )
    parser.add_argument("--workflows", default=".github/workflows", help="工作流目录")
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE), help="ratchet 基线文件")
    parser.add_argument("--ratchet", action="store_true", help="仅拦截超出基线的新增痕迹")
    parser.add_argument(
        "--write-baseline", action="store_true", help="用当前现状重写基线（需人确认）"
    )
    args = parser.parse_args(argv)

    root = Path(args.workflows)
    baseline_path = Path(args.baseline)
    try:
        hits = scan_workflows(root)
    except FileNotFoundError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if args.write_baseline:
        write_baseline(baseline_path, hits)
        print(f"已写基线：{baseline_path}（{len(hits)} 条痕迹）")
        return 0

    if args.ratchet:
        baseline = load_baseline(baseline_path)
        offenders = _new_hits(hits, baseline)
        if not offenders:
            print(
                f"GR-L2-006 ratchet OK：{root} 共 {len(hits)} 条历史痕迹，"
                f"无超出基线的新增（基线 {sum(baseline.values())} 条）"
            )
            return 0
        print("GR-L2-006 FAIL：发现超出基线的新增旁路痕迹：", file=sys.stderr)
        for hit in offenders:
            print(
                f"  {hit['file']}:{hit['line']}  [{hit['label']}]  {hit['text']}",
                file=sys.stderr,
            )
        return 1

    # 终态：任意痕迹即失败
    if hits:
        print(f"GR-L2-006 FAIL：存在 {len(hits)} 条旁路痕迹：", file=sys.stderr)
        for hit in hits:
            print(
                f"  {hit['file']}:{hit['line']}  [{hit['label']}]  {hit['text']}", file=sys.stderr
            )
        return 1
    print(f"GR-L2-006 OK：{root} 无旁路痕迹")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
