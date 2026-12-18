#!/usr/bin/env python3
"""SKILL 自动沉淀编排器 —— 认知记忆 → proposed 草稿 → 注册表 → 索引。

把「挖掘（skill_candidate_miner）→ 双位置草稿落盘 → 重建 registry → 重生成
SKILL_INDEX」串成一条幂等流水线，供两个入口调用：

  1. 对话/收尾时（AI 层）：任务完成后手动或由收尾 SKILL 调用；
  2. 提交时（机器层）：.git/hooks/post-commit 以非阻塞方式调用。

设计约束：
  - 只写 status: proposed 草稿，正文留 TODO，不自动升格为 active（人/AI 复核后才可用）；
  - 与 registry 现有 name 去重，绝不覆盖已存在的 SKILL 目录；
  - 双位置落盘（1-ARCHITECTURE/skills + .trae/skills），避免再产生单边副本；
  - FAIL-OPEN：任一步失败只记录，不阻塞提交或对话。

用法：
    python3 skill_autosediment.py                # 默认 evidence>=3、最多建 1 个
    python3 skill_autosediment.py --dry-run      # 只报告候选，不落盘
    python3 skill_autosediment.py --min-evidence 2 --max-create 2
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
REGISTRY = HERE.parent / "_registry" / "registry.json"
REJECTED = HERE.parent / "_registry" / "autosediment_rejected.json"
INDEX_MD = REPO / "1-ARCHITECTURE" / "工作索引" / "SKILL_INDEX.md"
LOG = REPO / "4-MEMORY" / "logs" / "skill_autosediment.log"
SKILL_ROOTS = [REPO / "1-ARCHITECTURE" / "skills", REPO / ".trae" / "skills"]


def _log(msg: str) -> None:
    """追加一行运行日志（FAIL-OPEN）。"""
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {msg}\n")
    except OSError:
        pass


def _existing_names() -> set[str]:
    """读 registry 现有 SKILL 名，用于去重。"""
    try:
        data = json.loads(REGISTRY.read_text(encoding="utf-8"))
        return {s.get("name", "") for s in data.get("skills", []) if s.get("name")}
    except Exception:
        return set()


def _load_rejected() -> set[str]:
    """读取人工否决过的候选名，避免每次提交重复生成同一垃圾草稿。"""
    try:
        data = json.loads(REJECTED.read_text(encoding="utf-8"))
        return set(data.get("names") or [])
    except Exception:
        return set()


def _add_rejected(names: list[str]) -> None:
    """把候选名写入否决清单（幂等）。"""
    current = _load_rejected() | {n for n in names if n}
    try:
        REJECTED.parent.mkdir(parents=True, exist_ok=True)
        REJECTED.write_text(
            json.dumps({"names": sorted(current)}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        _log(f"WARN 写否决清单失败: {exc}")


def _render_draft(cand: dict) -> str:
    """生成 proposed 草稿正文（正文留 TODO，交由 AI/人补写）。"""
    name = cand.get("name", "dream-auto-mined")
    desc = cand.get("description", "").replace('"', "'")
    triggers = cand.get("triggers") or []
    category = cand.get("category", "tooling")
    evidence = cand.get("evidence_count", 0)
    sources = cand.get("source_memories") or []
    trigger_lines = "\n".join(f"- {t}" for t in triggers[:5]) or "- (待补)"
    source_lines = "\n".join(f"- {s}" for s in sources[:5]) or "- (无)"
    today = datetime.now().strftime("%Y-%m-%d")
    return f"""---
name: {name}
description: "{desc}"
version: 0.1.0
status: proposed
category: {category}
triggers:
{chr(10).join(f'  - "{t}"' for t in triggers[:5]) or '  - "待补"'}
created: {today}
updated: {today}
---

# {name}

> 由 skill_autosediment 从 {evidence} 条认知记忆自动挖掘（pattern 聚类），**未经实战验证**。
> 复核通过后再把 status 改为 active，并补全下面各节。

## 何时使用

{trigger_lines}

## 可执行流程

[TODO] 把记忆里的成功路径抽象成可重复步骤（输入 → 动作 → 校验 → 产出）。

## 证据来源

{source_lines}

## 验收标准

- [ ] 在至少 1 个真实任务上跑通并记录证据
- [ ] 与既有 SKILL 无职责重叠（查 SKILL_INDEX）
- [ ] triggers 不与他人冲突（validate_registry 复核）
"""


def _create_draft(cand: dict) -> list[Path]:
    """双位置写入草稿，已存在则跳过。"""
    created: list[Path] = []
    body = _render_draft(cand)
    for root in SKILL_ROOTS:
        target = root / cand["name"] / "SKILL.md"
        if target.exists():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body, encoding="utf-8")
            created.append(target)
        except OSError as exc:
            _log(f"WARN 写入失败 {target}: {exc}")
    return created


def _rebuild() -> None:
    """重建 registry（含 schema 1.1 迁移）并重生成 SKILL_INDEX（FAIL-OPEN）。"""
    py = sys.executable
    steps = [
        [
            py,
            str(HERE / "skill_indexer.py"),
            "build",
            "--all",
            "--output",
            str(HERE.parent / "_registry"),
        ],
        [py, str(HERE.parent / "_registry" / "migrate_schema_1_1.py")],
        [
            py,
            "-c",
            f"import sys;sys.path.insert(0,{str(HERE)!r});"
            "from pathlib import Path;from skill_index_generator import generate_skill_index;"
            f"generate_skill_index(Path({str(REGISTRY)!r}),Path({str(INDEX_MD)!r}))",
        ],
    ]
    for cmd in steps:
        try:
            subprocess.run(
                cmd,
                cwd=str(HERE),
                timeout=300,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            _log(f"WARN rebuild 步骤失败 {cmd[-1][:40]}: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skill_autosediment", description=__doc__.splitlines()[0])
    parser.add_argument("--min-evidence", type=int, default=3, help="自动建草稿的最低证据条数")
    parser.add_argument("--max-create", type=int, default=1, help="单次最多创建草稿数")
    parser.add_argument("--dry-run", action="store_true", help="只报告候选，不落盘")
    parser.add_argument(
        "--reject", nargs="*", default=[], help="把指定候选名加入否决清单（不再生成）"
    )
    args = parser.parse_args(argv)

    if args.reject:
        _add_rejected(args.reject)

    sys.path.insert(
        0, str(HERE)
    )  # noqa: guard-sys-path — 技能脚本按目录自举导入（无包结构），存量沿用
    try:
        from skill_candidate_miner import mine_candidates
    except Exception as exc:
        _log(f"ERROR 导入挖掘器失败: {exc}")
        print(f"ERROR: {exc}")
        return 0

    try:
        candidates = mine_candidates(min_occurrences=2)
    except Exception as exc:
        _log(f"ERROR 挖掘失败: {exc}")
        print(f"ERROR: {exc}")
        return 0

    existing = _existing_names()
    rejected = _load_rejected()
    picked = [
        c
        for c in candidates
        if c.get("evidence_count", 0) >= args.min_evidence
        and c.get("name") not in existing
        and c.get("name") not in rejected
    ][: args.max_create]

    created_paths: list[Path] = []
    if not args.dry_run and picked:
        for cand in picked:
            created_paths.extend(_create_draft(cand))
        if created_paths:
            _rebuild()

    summary = {
        "candidates_total": len(candidates),
        "picked": [
            {"name": c["name"], "evidence": c["evidence_count"], "category": c["category"]}
            for c in picked
        ],
        "created_files": [str(p.relative_to(REPO)) for p in created_paths],
        "dry_run": args.dry_run,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    _log(
        f"candidates={len(candidates)} picked={len(picked)} created={len(created_paths)} dry_run={args.dry_run}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
