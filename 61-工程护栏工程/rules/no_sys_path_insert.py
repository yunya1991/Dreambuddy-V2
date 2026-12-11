#!/usr/bin/env python3
"""61 原生 AST 规则 · 禁止新增 sys.path.insert（B-003）。

背景：本仓库顶层目录为中文编号名（如 `14-V15经典马丁策略`），不是合法 Python 包名，
导致大量 test/script 用 `sys.path.insert(0, ...)` 手动拼导入路径。这是技术债存量，
B-003 以 ratchet 节奏治理：存量登记豁免，新增即拦截。

用法:
  python3 rules/no_sys_path_insert.py                 # 扫全仓（报告所有命中）
  python3 rules/no_sys_path_insert.py path/to/file.py # 扫指定文件/目录
  python3 rules/no_sys_path_insert.py --json          # 机器可读输出（CI 接入）
  python3 rules/no_sys_path_insert.py --write-whitelist  # 存量收编：写 rules/sys_path_whitelist.tsv
  python3 rules/no_sys_path_insert.py --ratchet       # CI 门禁：白名单外新增/超量 exit 1

ratchet 语义（与 C10 DB 直连门禁同构）:
  - 白名单外文件出现 insert → 违规，exit 1；
  - 白名单内文件 insert 数超过登记值 → 违规，exit 1（存量只减不增）；
  - 白名单内减少/收编的文件不影响结果（允许只减）；
  - `# noqa: guard-sys-path` 豁免的调用不计入任何计数。

语义:
  - 命中 `sys.path.insert(...)` 调用 → 违规（exit 1）；
  - 同一逻辑行（含跨行调用的任意物理行）含 `# noqa: guard-sys-path` → 豁免；
  - `sys.path.append` 等其他 sys.path 操作不在本规则范围（B-003 仅约束 insert）。

测试:
  python3 -m pytest rules/tests -q
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

NOQA_TAG = "guard-sys-path"
RULE_ID = "B-003"

REPO_ROOT = Path(__file__).resolve().parents[2]

# C10 同构白名单：存量登记（path<TAB>max_count），新增/超量即 ratchet 违规
DEFAULT_WHITELIST = Path(__file__).resolve().parent / "sys_path_whitelist.tsv"

EXCLUDE_PARTS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".workbuddy",
    ".cognitive",
    ".trae",
}


def _is_sys_path_insert(node: ast.Call) -> bool:
    """判断是否为 `sys.path.insert(...)` 调用。"""
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr != "insert":
        return False
    value = func.value
    return (
        isinstance(value, ast.Attribute)
        and value.attr == "path"
        and isinstance(value.value, ast.Name)
        and value.value.id == "sys"
    )


def _line_has_noqa(source_lines: list[str], lineno: int, end_lineno: int) -> bool:
    """调用起止行范围内任一物理行含 noqa 标签即豁免。"""
    start = max(0, lineno - 1)
    end = min(len(source_lines), end_lineno)
    for i in range(start, end):
        if NOQA_TAG in source_lines[i]:
            return True
    return False


def check_text(source: str, filename: str = "<source>") -> list[dict]:
    """对源码文本做规则检查，返回违规列表。空/不可解析返回 []。"""
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError:
        return []
    source_lines = source.splitlines()
    violations: list[dict] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not _is_sys_path_insert(node):
            continue
        end_lineno = getattr(node, "end_lineno", node.lineno)
        if _line_has_noqa(source_lines, node.lineno, end_lineno):
            continue
        violations.append(
            {
                "rule": RULE_ID,
                "path": filename,
                "line": node.lineno,
                "message": f"sys.path.insert 不允许新增（存量须 # noqa: {NOQA_TAG} 登记豁免）",
            }
        )
    return violations


def scan_path(path: Path) -> list[dict]:
    """递归扫描路径（文件或目录），返回违规列表。"""
    violations: list[dict] = []
    if path.is_file():
        if path.suffix != ".py":
            return violations
        targets = [path]
    else:
        targets = [
            p for p in path.rglob("*.py") if not any(part in EXCLUDE_PARTS for part in p.parts)
        ]
    for py in targets:
        try:
            text = py.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = py.relative_to(REPO_ROOT).as_posix() if py.is_relative_to(REPO_ROOT) else str(py)
        violations.extend(check_text(text, filename=rel))
    return violations


# ── C10 同构白名单 ratchet ─────────────────────────────────────────
def violation_counts(violations: list[dict]) -> dict:
    """{path: count}，违规已扣 noqa 豁免。"""
    counts: dict = {}
    for v in violations:
        counts[v["path"]] = counts.get(v["path"], 0) + 1
    return counts


def write_whitelist(violations: list[dict], path: Path) -> int:
    """把当前存量写入白名单（TSV：path<TAB>max_count）。返回登记行数。"""
    counts = violation_counts(violations)
    lines = [
        f"# {RULE_ID} sys.path.insert 门禁白名单（存量登记，新增会被 CI ratchet 拦截）",
        "# 格式: path<TAB>max_count —— 存量只减不增；收编/包化后请删除对应行",
        "# noqa: guard-sys-path 豁免的调用不计入；刷新用 --write-whitelist",
    ]
    for path_, n in sorted(counts.items()):
        lines.append(f"{path_}\t{n}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(counts)


def load_whitelist(path: Path) -> dict:
    counts: dict = {}
    if not path.exists():
        return counts
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        counts[parts[0]] = int(parts[1])
    return counts


def ratchet_check(violations: list[dict], whitelist: dict) -> list[dict]:
    """比对当前扫描与白名单：新文件/超登记数为违规；白名单内只减允许。"""
    result = []
    current = violation_counts(violations)
    for path_, n in sorted(current.items()):
        allowed = whitelist.get(path_)
        if allowed is None:
            result.append({"type": "new_file", "path": path_, "count": n, "allowed": 0})
        elif n > allowed:
            result.append({"type": "count_exceeded", "path": path_, "count": n, "allowed": allowed})
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=f"{RULE_ID} 禁止新增 sys.path.insert")
    ap.add_argument("paths", nargs="*", help="待扫描的文件/目录，缺省扫全仓")
    ap.add_argument("--json", action="store_true", help="机器可读 JSON 输出")
    ap.add_argument(
        "--write-whitelist", action="store_true", help="把当前存量写入白名单（收编基线）"
    )
    ap.add_argument(
        "--ratchet", action="store_true", help="门禁：白名单外新增/超量 exit 1（CI blocking 用）"
    )
    ap.add_argument("--whitelist", default=str(DEFAULT_WHITELIST), help="白名单路径")
    args = ap.parse_args(argv)

    targets = [Path(p) for p in args.paths] if args.paths else [REPO_ROOT]
    all_violations: list[dict] = []
    for t in targets:
        if not t.exists():
            print(f"警告: 路径不存在，跳过 {t}", file=sys.stderr)
            continue
        all_violations.extend(scan_path(t))

    if args.write_whitelist:
        n = write_whitelist(all_violations, Path(args.whitelist))
        print(f"白名单已写入 {args.whitelist}（{n} 行登记）")
        return 0

    if args.ratchet:
        violations = ratchet_check(all_violations, load_whitelist(Path(args.whitelist)))
        if args.json:
            print(
                json.dumps(
                    {"rule": RULE_ID, "mode": "ratchet", "violations": violations},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        elif violations:
            print(f"{RULE_ID} ratchet 违规（白名单外新增/超量，存量只减不增）:")
            for v in violations:
                print(f"  [{v['type']}] {v['path']} 当前 {v['count']} 处 / 登记 {v['allowed']} 处")
            print(
                f"\n处置：新代码改用包化导入；确属存量收编请 --write-whitelist 刷新白名单，"
                f"或单行 # noqa: {NOQA_TAG} 豁免。"
            )
        else:
            print(f"{RULE_ID} ratchet 通过：白名单外无新增 sys.path.insert。")
        return 1 if violations else 0

    if args.json:
        print(
            json.dumps(
                {
                    "rule": RULE_ID,
                    "violations": all_violations,
                    "count": len(all_violations),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        if not all_violations:
            print(f"{RULE_ID} 通过：未发现 sys.path.insert 调用。")
        else:
            print(f"{RULE_ID} 发现 {len(all_violations)} 处违规（存量须 # noqa: {NOQA_TAG} 豁免）:")
            for v in all_violations:
                print(f"  {v['path']}:{v['line']}  {v['message']}")
    return 1 if all_violations else 0


if __name__ == "__main__":
    sys.exit(main())
