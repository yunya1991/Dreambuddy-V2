#!/usr/bin/env python3
"""dream-wrapup —— 对话/提交收尾的三合一沉淀编排器。

一次运行把三层沉淀串起来（顺序执行、逐层 FAIL-OPEN，互不阻塞）：

  1) 经验层（认知记忆）：统计本次窗口新增记忆的来源/质量分布；若没有主动写入，
     输出「经验缺口」告警（不伪造 record，只提示该记什么）。
  2) SKILL 层：调用 skill_autosediment（挖掘 → proposed 草稿 → 重建 registry/索引）。
  3) 文档层：找出本次变更但 INDEX 未提及的文档 → 可选写入「自动收尾登记」小节；
     跑 doc_lint 并与上次基线比对，只报新增违规。

三个入口：
  - 对话收尾：`python3 1-ARCHITECTURE/scripts/dream_wrapup.py`
  - 提交后：1-ARCHITECTURE/scripts/git-hooks/post-commit-skill-sediment.sh 调用
  - 手动核查：`--dry-run` 只看不动

用法：
    python3 dream_wrapup.py                       # 三层都跑，文档只报告
    python3 dream_wrapup.py --write-index         # 未登记文档写入 INDEX 自动收尾小节
    python3 dream_wrapup.py --dry-run             # 只报告
    python3 dream_wrapup.py --since-hours 48      # 记忆窗口
    python3 dream_wrapup.py --no-skill --no-docs  # 只做经验层
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GOV = REPO / "1-ARCHITECTURE" / "skills" / "dream-skill-index-governance"
MEM_DB = REPO / "4-MEMORY" / "data" / "cognitive_memory.db"
INDEX_MD = REPO / "0-系统文档管理" / "INDEX.md"
DOC_LINT = REPO / "0-系统文档管理" / "4-工具与自动化" / "doc_lint.py"
STATE = REPO / "4-MEMORY" / "logs" / "wrapup_state.json"
LOG = REPO / "4-MEMORY" / "logs" / "dream_wrapup.log"

AUTO_SECTION = "## 自动收尾登记（dream-wrapup）"
DOC_EXCLUDE = (
    "node_modules/",
    ".trae/worktrees/",
    "/dist/",
    "/build/",
    "/.git/",
    "4-MEMORY/logs/",
    "0-系统文档管理/4-工具与自动化/",
)


def _log(msg: str) -> None:
    """追加运行日志（FAIL-OPEN）。"""
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {msg}\n")
    except OSError:
        pass


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(data: dict) -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        _log(f"WARN 状态写入失败: {exc}")


# ---------------------------------------------------------------- 1) 经验层
def step_memory(since_hours: int) -> dict:
    """统计窗口内新增记忆，并给出经验缺口提示。"""
    since = (datetime.now() - timedelta(hours=since_hours)).strftime("%Y-%m-%d")
    result: dict = {"since": since, "total": 0, "by_source": {}, "by_quality": {}, "gap_hint": ""}
    try:
        conn = sqlite3.connect(f"file:{MEM_DB}?mode=ro", uri=True, timeout=10)
        rows = conn.execute(
            "SELECT source, quality_level, COUNT(*) FROM memories "
            "WHERE created_at >= ? GROUP BY source, quality_level",
            (since,),
        ).fetchall()
        conn.close()
    except Exception as exc:
        result["gap_hint"] = f"认知库不可读: {exc}"
        return result

    for source, quality, count in rows:
        result["by_source"][source or "unknown"] = (
            result["by_source"].get(source or "unknown", 0) + count
        )
        result["by_quality"][quality or "unknown"] = (
            result["by_quality"].get(quality or "unknown", 0) + count
        )
        result["total"] += count

    proactive = sum(v for k, v in result["by_source"].items() if k in ("mcp", "trae"))
    if result["total"] == 0:
        result["gap_hint"] = (
            "窗口内没有任何经验沉淀：本次改动用 record 落库（硬约束/教训优先，B 级以上）"
        )
    elif proactive == 0:
        result["gap_hint"] = "只有自动来源写入，无主动经验：请补 record 本次的关键决策/踩坑"
    return result


# ---------------------------------------------------------------- 2) SKILL 层
def step_skill(dry_run: bool) -> dict:
    """调用 skill_autosediment（其内部完成挖掘 → 草稿 → 注册表 → 索引）。"""
    script = GOV / "skill_autosediment.py"
    if not script.exists():
        return {"skipped": "skill_autosediment.py 不存在"}
    cmd = [sys.executable, str(script)]
    if dry_run:
        cmd.append("--dry-run")
    try:
        proc = subprocess.run(cmd, cwd=str(GOV), timeout=420, capture_output=True, text=True)
        try:
            return (
                json.loads(proc.stdout[proc.stdout.find("{") :])
                if "{" in proc.stdout
                else {"raw": proc.stdout[-400:]}
            )
        except Exception:
            return {"raw": (proc.stdout or proc.stderr)[-400:]}
    except Exception as exc:
        return {"error": str(exc)}


# ---------------------------------------------------------------- 3) 文档层
def _changed_docs() -> list[str]:
    """收集本次变更的 .md（未提交 + 未跟踪 + 最近一次提交），过滤噪声目录。"""
    files: set[str] = set()
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=120,
        )
        for line in out.stdout.splitlines():
            path = line[3:].strip().strip('"')
            if " -> " in path:
                path = path.split(" -> ", 1)[1].strip().strip('"')
            if path:
                files.add(path)
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["git", "diff", "--name-only", "HEAD~1"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=120,
        )
        files.update(line.strip() for line in out.stdout.splitlines() if line.strip())
    except Exception:
        pass
    docs = [
        f
        for f in files
        if f.endswith(".md") and not any(x in f for x in DOC_EXCLUDE) and (REPO / f).exists()
    ]
    return sorted(docs)


def step_docs(write_index: bool, dry_run: bool) -> dict:
    """检测未登记文档 + doc_lint 增量。"""
    result: dict = {"changed": 0, "unregistered": [], "lint_total": None, "lint_delta": None}
    docs = _changed_docs()
    result["changed"] = len(docs)

    try:
        index_text = INDEX_MD.read_text(encoding="utf-8")
    except Exception:
        index_text = ""
    unregistered = [d for d in docs if Path(d).name not in index_text]
    result["unregistered"] = unregistered

    if unregistered and write_index and not dry_run:
        _append_index_section(unregistered)
        result["index_written"] = len(unregistered)

    if DOC_LINT.exists():
        try:
            proc = subprocess.run(
                [sys.executable, str(DOC_LINT)],
                cwd=str(REPO),
                timeout=300,
                capture_output=True,
                text=True,
            )
            text = (proc.stdout or "") + (proc.stderr or "")
            match = re.search(r"(\d+)\s*(?:项|个)?\s*(?:违规|问题|告警)", text)
            total = int(match.group(1)) if match else None
            if total is None:
                total = len(re.findall(r"\[(?:E|W)\d", text))
            result["lint_total"] = total
            baseline = _state().get("doc_lint_total")
            if isinstance(baseline, int) and total is not None:
                result["lint_delta"] = total - baseline
        except Exception as exc:
            result["lint_error"] = str(exc)
    return result


def _append_index_section(docs: list[str]) -> None:
    """把未登记文档追加到 INDEX 的自动收尾小节（幂等，不触碰人工维护的表）。"""
    try:
        text = INDEX_MD.read_text(encoding="utf-8")
    except OSError:
        return
    rows = "\n".join(f"| [待归位] | [{Path(d).name}](../{d}) |" for d in docs)
    block = f"{AUTO_SECTION}\n\n> 由 dream-wrapup 自动追加，请人工归位到对应 L 层后删除本行。\n\n| 状态 | 文档 |\n|---|---|\n{rows}\n"
    if AUTO_SECTION in text:
        head, _, tail = text.partition(AUTO_SECTION)
        rest = tail.split("\n## ", 1)
        tail_body = rest[1] if len(rest) > 1 else ""
        merged_rows = []
        existing = re.findall(r"^\| \[待归位\] \| .*$", tail, re.M)
        for line in existing + rows.splitlines():
            if line not in merged_rows:
                merged_rows.append(line)
        rebuilt = f"{AUTO_SECTION}\n\n| 状态 | 文档 |\n|---|---|\n" + "\n".join(merged_rows) + "\n"
        text = head + rebuilt + ("\n## " + tail_body if tail_body else "")
    else:
        text = text.rstrip() + "\n\n" + block
    try:
        INDEX_MD.write_text(text, encoding="utf-8")
    except OSError as exc:
        _log(f"WARN INDEX 写入失败: {exc}")


# ---------------------------------------------------------------- 汇总
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dream-wrapup", description=__doc__.splitlines()[0])
    parser.add_argument("--since-hours", type=int, default=24)
    parser.add_argument(
        "--write-index", action="store_true", help="未登记文档写入 INDEX 自动收尾小节"
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-skill", action="store_true")
    parser.add_argument("--no-docs", action="store_true")
    parser.add_argument("--json", action="store_true", help="只输出 JSON 摘要")
    args = parser.parse_args(argv)

    report: dict = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "dry_run": args.dry_run,
    }
    report["memory"] = step_memory(args.since_hours)
    if not args.no_skill:
        report["skill"] = step_skill(args.dry_run)
    if not args.no_docs:
        report["docs"] = step_docs(args.write_index, args.dry_run)

    state = _state()
    if report.get("docs", {}).get("lint_total") is not None:
        state["doc_lint_total"] = report["docs"]["lint_total"]
    state["last_run"] = report["generated_at"]
    state["last_report"] = {
        "memory_total": report["memory"]["total"],
        "docs_unregistered": len(report.get("docs", {}).get("unregistered", [])),
    }
    if not args.dry_run:
        _save_state(state)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        mem, skill, docs = report["memory"], report.get("skill", {}), report.get("docs", {})
        print(
            f"[经验] 近 {args.since_hours}h 新增 {mem['total']} 条 | 来源 {mem['by_source'] or '-'}"
        )
        if mem.get("gap_hint"):
            print(f"       ⚠ {mem['gap_hint']}")
        if skill:
            print(
                f"[SKILL] 候选 {skill.get('candidates_total', '-')} | 入选 {len(skill.get('picked', []) or [])} "
                f"| 落盘 {len(skill.get('created_files', []) or [])}"
            )
        if docs:
            print(
                f"[文档] 变更 {docs.get('changed', 0)} | 未登记 {len(docs.get('unregistered', []))} "
                f"| lint {docs.get('lint_total')} (Δ{docs.get('lint_delta')})"
            )
            for d in docs.get("unregistered", [])[:5]:
                print(f"       - 待登记: {d}")
    _log(
        f"memory={report['memory']['total']} skill={bool(report.get('skill'))} "
        f"docs_unreg={len(report.get('docs', {}).get('unregistered', []))} dry_run={args.dry_run}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
