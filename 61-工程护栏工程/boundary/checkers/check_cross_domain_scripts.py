#!/usr/bin/env python3
"""B-001 边界检查器：业务域不得 import 其他域的 scripts/ 或 *_internal 模块。

背景（2026-12-11 实证调研）：
  本仓库顶层域目录为中文编号名（如 `11-易经推理系统`），不是合法 Python 包名，
  跨域引用真实形式为 `from scripts.memory_l4.xxx import ...`——模块实体在其他域
  （如 16-调控系统/core/exit_executor.py 引用 11-易经推理系统/scripts/memory_l4）。
  同域合法形式：`from scripts.xxx`（本域 scripts）、`from dreambuddy_evolution.scripts.xxx`（本域包）。

判定算法（文件系统解析，防误报）:
  - 本域能解析该模块 → 同域合法，不报；
  - 本域不可解析、其他域存在该模块 → 跨域违规，附证据路径；
  - 双方都不可解析（动态 import / 第三方）→ unknown，不报。

用法:
  python3 check_cross_domain_scripts.py           # 全仓 report（人读，恒 exit 0）
  python3 check_cross_domain_scripts.py --json    # 机器可读
  python3 check_cross_domain_scripts.py --enforce # 有跨域违规时 exit 1（收编后接 CI）

局限：不覆盖 importlib 动态导入与 sys.path 运行期改写后的归属（静态不可判定）。
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from functools import lru_cache
from pathlib import Path

RULE_ID = "B-001"
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_WHITELIST = Path(__file__).resolve().parent / "cross_domain_whitelist.tsv"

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


@lru_cache(maxsize=1)
def _domain_dirs(root: str) -> tuple[str, ...]:
    dirs = []
    for p in Path(root).iterdir():
        if p.is_dir() and p.name not in EXCLUDE_PARTS and not p.name.startswith("."):
            dirs.append(p.name)
    return tuple(sorted(dirs))


def _module_exists(base: Path, sub: list[str]) -> bool:
    rel = "/".join(sub)
    return (base / (rel + ".py")).exists() or (base / rel / "__init__.py").exists()


@lru_cache(maxsize=256)
def _locate_top_package(root: str, top: str) -> tuple[str, ...]:
    """定位顶层包/模块所在的域集合（一层 pkg/ 或两层 domain/sub/pkg/）。"""
    domains = set()
    for d in _domain_dirs(root):
        base = Path(root) / d
        if (base / top / "__init__.py").exists() or (base / (top + ".py")).exists():
            domains.add(d)
            continue
        try:
            children = [c for c in base.iterdir() if c.is_dir()]
        except OSError:
            continue
        for c in children:
            if (c / top / "__init__.py").exists():
                domains.add(d)
                break
    return tuple(sorted(domains))


def resolve_module(modname: str, home_domain: str, root: Path) -> tuple[str, list[str]]:
    """解析 import 模块归属。返回 (local|cross|unknown|irrelevant, 证据路径列表)。"""
    if not modname:
        return "irrelevant", []
    parts = modname.split(".")
    is_scripts = "scripts" in parts
    is_internal = any(p.endswith("_internal") for p in parts)
    if not is_scripts and not is_internal:
        return "irrelevant", []

    # 形式A：scripts.a.b —— 域根/scripts 下的模块
    if parts[0] == "scripts":
        sub = parts[1:]
        if not sub:
            return "unknown", []
        if _module_exists(root / home_domain / "scripts", sub):
            return "local", []
        hits = []
        for d in _domain_dirs(str(root)):
            if d == home_domain:
                continue
            if _module_exists(root / d / "scripts", sub):
                hits.append(f"{d}/scripts/{'/'.join(sub)}")
        return ("cross", hits) if hits else ("unknown", [])

    # 形式B：pkg[.sub].scripts.a / pkg._internal.x —— 按顶层包定位所属域
    top = parts[0]
    domains = _locate_top_package(str(root), top)
    if not domains:
        return "unknown", []
    if home_domain in domains:
        return "local", []
    return "cross", [f"{d}/{top}" for d in domains]


def check_file(py: Path, root: Path) -> list[dict]:
    rel = py.relative_to(root).as_posix()
    home = rel.split("/")[0]
    try:
        tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"), filename=rel)
    except (OSError, SyntaxError):
        return []
    violations = []
    for node in ast.walk(tree):
        modules = []
        if isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        elif isinstance(node, ast.Import):
            modules = [a.name for a in node.names]
        for m in modules:
            verdict, evidence = resolve_module(m, home, root)
            if verdict == "cross":
                violations.append(
                    {
                        "rule": RULE_ID,
                        "path": rel,
                        "line": node.lineno,
                        "module": m,
                        "home_domain": home,
                        "evidence": evidence,
                        "message": f"跨域 import：{home} 引用其他域模块 {m}（实体位于 {evidence[0]}）",
                    }
                )
    return violations


def scan(root: Path) -> list[dict]:
    violations = []
    for py in root.rglob("*.py"):
        if any(part in EXCLUDE_PARTS for part in py.parts):
            continue
        try:
            head = py.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # 文本预筛：不含 scripts/_internal 字样的文件直接跳过 AST
        if "scripts" not in head and "_internal" not in head:
            continue
        violations.extend(check_file(py, root))
    return violations


# ── C10/B-003 同构白名单 ratchet（key = path+module）────────────────
def violation_counts(violations: list[dict]) -> dict:
    counts: dict = {}
    for v in violations:
        key = (v["path"], v["module"])
        counts[key] = counts.get(key, 0) + 1
    return counts


def write_whitelist(violations: list[dict], path: Path) -> int:
    counts = violation_counts(violations)
    lines = [
        f"# {RULE_ID} 跨域 import 门禁白名单（存量登记，新增跨域 import 会被 CI ratchet 拦截）",
        "# 格式: path<TAB>module<TAB>max_count —— 存量只减不增；收编（改走契约层）后请删除对应行",
    ]
    for (path_, module), n in sorted(counts.items()):
        lines.append(f"{path_}\t{module}\t{n}")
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
        if len(parts) != 3:
            continue
        counts[(parts[0], parts[1])] = int(parts[2])
    return counts


def ratchet_check(violations: list[dict], whitelist: dict) -> list[dict]:
    result = []
    for (path_, module), n in sorted(violation_counts(violations).items()):
        allowed = whitelist.get((path_, module))
        if allowed is None:
            result.append(
                {"type": "new_import", "path": path_, "module": module, "count": n, "allowed": 0}
            )
        elif n > allowed:
            result.append(
                {
                    "type": "count_exceeded",
                    "path": path_,
                    "module": module,
                    "count": n,
                    "allowed": allowed,
                }
            )
    return result


def scan_files(paths: list[str], root: Path) -> list[dict]:
    """只检查指定文件（pre-commit 暂存文件场景）；非 .py 或不在域目录下跳过。"""
    violations = []
    for raw in paths:
        py = Path(raw)
        if not py.is_absolute():
            py = Path.cwd() / py
        py = py.resolve()
        if py.suffix != ".py" or not py.is_file():
            continue
        try:
            rel = py.relative_to(root.resolve())
        except ValueError:
            continue
        if len(rel.parts) < 2:  # 仓库根文件无归属域，跳过
            continue
        violations.extend(check_file(py, root.resolve()))
    return violations


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=f"{RULE_ID} 跨域 scripts/_internal import 检查")
    ap.add_argument("--json", action="store_true", help="机器可读 JSON 输出")
    ap.add_argument(
        "--enforce",
        action="store_true",
        help="有跨域违规时 exit 1（全量模式，默认 report-only 恒 0）",
    )
    ap.add_argument(
        "--write-whitelist", action="store_true", help="把当前存量写入白名单（收编基线）"
    )
    ap.add_argument(
        "--ratchet", action="store_true", help="门禁：白名单外新增/超量 exit 1（CI blocking 用）"
    )
    ap.add_argument("--whitelist", default=str(DEFAULT_WHITELIST), help="白名单路径")
    ap.add_argument("--root", default=str(REPO_ROOT), help="仓库根（测试可指迷你仓）")
    ap.add_argument(
        "paths", nargs="*", help="只检查指定文件（pre-commit 传暂存文件用；缺省扫全仓）"
    )
    args = ap.parse_args(argv)

    root = Path(args.root)
    violations = scan_files(args.paths, root) if args.paths else scan(root)

    if args.write_whitelist:
        n = write_whitelist(violations, Path(args.whitelist))
        print(f"白名单已写入 {args.whitelist}（{n} 行登记）")
        return 0

    if args.ratchet:
        bad = ratchet_check(violations, load_whitelist(Path(args.whitelist)))
        if args.json:
            print(
                json.dumps(
                    {"rule": RULE_ID, "mode": "ratchet", "violations": bad},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        elif bad:
            print(f"{RULE_ID} ratchet 违规（白名单外新增/超量，存量只减不增）:")
            for v in bad:
                print(
                    f"  [{v['type']}] {v['path']}  {v['module']} 当前 {v['count']} / 登记 {v['allowed']}"
                )
            print("\n处置：新代码改走契约层/共享包；确属存量收编请 --write-whitelist 刷新白名单。")
        else:
            print(f"{RULE_ID} ratchet 通过：白名单外无新增跨域 import。")
        return 1 if bad else 0

    if args.json:
        print(
            json.dumps(
                {"rule": RULE_ID, "count": len(violations), "violations": violations},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"{RULE_ID} 跨域 scripts/_internal import 检查：{len(violations)} 处违规")
        for v in violations:
            print(f"  {v['path']}:{v['line']}  {v['module']}")
            print(f"      实体位于: {', '.join(v['evidence'])}")
        if not violations:
            print("  无跨域违规。")
    return 1 if (args.enforce and violations) else 0


if __name__ == "__main__":
    sys.exit(main())
