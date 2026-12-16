#!/usr/bin/env python3
"""正文层守卫 — 方案 A：全文不入 git。

63 域只允许「卡片 + 索引 + META + 文档」入库。本脚本扫描域内是否混入正文副本
（PDF/EPUB/OCR 文本）、超大文件或 private/ 目录内容，供提交前体检。

用法：
  python3 tools/purge_private.py                 # 体检，只报告（默认，不删）
  python3 tools/purge_private.py --check         # 门禁：有命中即退出码 1
  python3 tools/purge_private.py --apply         # 删除命中文件（先跑默认模式确认）

判定规则（任一命中即报告）：
  R1 后缀属于正文格式（见 BODY_SUFFIXES）
  R2 体积超过 --max-mb（默认 20MB）
  R3 路径落在 private/ 或 books-private/ 目录下

白名单：卡片与索引（cards/*.json、META.json、chapters.json、*.md、tools/）不参与 R2，避免误删。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DOMAIN_ROOT = Path(__file__).resolve().parent.parent

BODY_SUFFIXES = {
    ".pdf",
    ".epub",
    ".mobi",
    ".azw",
    ".azw3",
    ".djvu",
    ".chm",
    ".txt",
    ".zip",
    ".rar",
    ".7z",
    ".gz",
    ".tar",
}

PRIVATE_DIR_NAMES = {"private", "_private", "books-private", "work", "chapters_raw"}

SKIP_DIR_NAMES = {".git", "__pycache__", ".pytest_cache", "node_modules"}

TEXT_WHITELIST_SUFFIXES = {".md", ".json", ".py", ".yaml", ".yml", ".sh"}


def iter_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        yield path


def check_file(path: Path, root: Path, max_bytes: int) -> list[str]:
    reasons: list[str] = []
    suffix = path.suffix.lower()

    if suffix in BODY_SUFFIXES:
        reasons.append(f"R1 正文格式 {suffix}")

    # R3 只看域内相对路径：macOS 下 /tmp 是指向 /private/tmp 的软链，
    # 用绝对路径会整体误判为 private 目录。
    rel_parts = path.relative_to(root).parts[:-1]
    if any(part in PRIVATE_DIR_NAMES for part in rel_parts):
        reasons.append("R3 private 目录")

    is_text_asset = suffix in TEXT_WHITELIST_SUFFIXES
    size = path.stat().st_size
    if size > max_bytes and not is_text_asset:
        reasons.append(f"R2 体积 {size / 1024 / 1024:.1f}MB > 上限")

    return reasons


def main() -> int:
    parser = argparse.ArgumentParser(description="63 域正文层守卫（方案 A）")
    parser.add_argument("--root", default=str(DOMAIN_ROOT), help="扫描根目录，默认 63 域根")
    parser.add_argument("--max-mb", type=float, default=20.0, help="单文件体积上限（MB），默认 20")
    parser.add_argument("--apply", action="store_true", help="删除命中文件（不可恢复）")
    parser.add_argument("--check", action="store_true", help="门禁模式：有命中即退出码 1")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"[ERR] 根目录不存在: {root}", file=sys.stderr)
        return 2

    max_bytes = int(args.max_mb * 1024 * 1024)
    hits: list[tuple[Path, list[str]]] = []

    for path in iter_files(root):
        reasons = check_file(path, root, max_bytes)
        if reasons:
            hits.append((path, reasons))

    def rel(p: Path) -> str:
        return p.relative_to(root).as_posix()

    if not hits:
        print(f"[OK] 未发现正文副本 / 超大文件 / private 目录内容（扫描根: {root}）")
        return 0

    print(f"[WARN] 命中 {len(hits)} 个文件：")
    for path, reasons in hits:
        print(f"  - {rel(path)}  ← {'; '.join(reasons)}")

    if args.apply:
        for path, _ in hits:
            path.unlink()
            print(f"  [DEL] {rel(path)}")
        print(f"[DONE] 已删除 {len(hits)} 个文件")
        return 0

    print("\n处置：确认无误后加 --apply 删除；正文副本应移到仓外 ~/Documents/books-private/。")
    return 1 if args.check else 0


if __name__ == "__main__":
    sys.exit(main())
