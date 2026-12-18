#!/usr/bin/env python3
"""book-distiller — 书籍蒸馏机械层（解析 / 切章 / 卡片骨架 / 合规校验）。

设计红线（硬编码）：
  1. 全文只允许落在仓库外目录；输出目录在仓库内直接拒绝（退出码 2）。
  2. 仓库内只允许存知识卡：单卡 quote ≤ 120 字，且禁止出现全文字段。
  3. 不生成任何内容：claim / quote 一律留空，由 Agent 或人工填写。

子命令：parse / split / cards-init / validate
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

MAX_QUOTE = 120
FORBIDDEN_KEYS = {"text", "fulltext", "full_text", "content", "body", "raw"}

REPO_MARKERS = ("1-ARCHITECTURE", "40-周期神经网络系统")
CHAPTER_RE = re.compile(
    r"^\s*(第[一二三四五六七八九十百零〇\d]+[章部篇节]|Chapter\s+\d+|CHAPTER\s+\d+|\d{1,2}[.、]\s*\S)"
)


def find_repo_root(start: Path) -> Path | None:
    cur = start.resolve()
    for parent in [cur, *cur.parents]:
        if all((parent / m).exists() for m in REPO_MARKERS):
            return parent
    return None


def assert_outside_repo(out: Path) -> None:
    root = find_repo_root(out if out.exists() else out.parent)
    if root is not None and root in out.resolve().parents:
        print(f"[拒绝] 输出目录位于仓库内：{out}；全文禁止入库（只能写仓外目录）", file=sys.stderr)
        raise SystemExit(2)


def slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fa5]+", "-", text).strip("-").lower()
    return s[:48] or fallback


# ── parse ────────────────────────────────────────────────────────
def cmd_parse(args) -> int:
    src = Path(args.src).expanduser()
    out = Path(args.out).expanduser()
    if not src.exists():
        print(f"[错误] 源文件不存在：{src}", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    assert_outside_repo(out)

    if src.suffix.lower() == ".epub":
        try:
            import ebooklib  # noqa: F401
        except ImportError:
            print(
                "[错误] EPUB 需安装 ebooklib（pip install ebooklib），不静默降级", file=sys.stderr
            )
            return 1
        print("[提示] EPUB 解析未实现，请先转 PDF", file=sys.stderr)
        return 1

    import fitz  # PyMuPDF

    doc = fitz.open(str(src))
    pages_path = out / "pages.jsonl"
    with pages_path.open("w", encoding="utf-8") as f:
        for i, page in enumerate(doc, start=1):
            f.write(
                json.dumps({"page": i, "text": page.get_text("text")}, ensure_ascii=False) + "\n"
            )
    meta = {
        "source": src.name,
        "pages": doc.page_count,
        "toc": [{"level": lv, "title": t, "page": p} for lv, t, p in (doc.get_toc() or [])],
        "parsed_at": date.today().isoformat(),
    }
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ok] pages={meta['pages']} toc={len(meta['toc'])} → {pages_path}")
    return 0


# ── split ────────────────────────────────────────────────────────
def cmd_split(args) -> int:
    work = Path(args.work).expanduser()
    meta = json.loads((work / "meta.json").read_text(encoding="utf-8"))
    pages = [
        json.loads(line)
        for line in (work / "pages.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    chapters: list[dict] = []
    if meta.get("toc"):
        tops = [t for t in meta["toc"] if t["level"] <= args.max_level]
        for idx, item in enumerate(tops, start=1):
            chapters.append(
                {"id": f"ch{idx:02d}", "title": item["title"], "start_page": item["page"]}
            )
        for i in range(len(chapters) - 1):
            chapters[i]["end_page"] = chapters[i + 1]["start_page"] - 1
        if chapters:
            chapters[-1]["end_page"] = meta["pages"]
    else:
        for pg in pages:
            for line in pg["text"].splitlines():
                line = line.strip()
                if line and len(line) <= 40 and CHAPTER_RE.match(line):
                    chapters.append(
                        {
                            "id": f"ch{len(chapters) + 1:02d}",
                            "title": line,
                            "start_page": pg["page"],
                        }
                    )
        for i in range(len(chapters) - 1):
            chapters[i]["end_page"] = chapters[i + 1]["start_page"] - 1
        if chapters:
            chapters[-1]["end_page"] = meta["pages"]

    out = work / "chapters.json"
    out.write_text(
        json.dumps(
            {
                "source": meta["source"],
                "method": "toc" if meta.get("toc") else "regex",
                "chapters": chapters,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[ok] chapters={len(chapters)} method={'toc' if meta.get('toc') else 'regex'} → {out}")
    return 0


# ── cards-init ───────────────────────────────────────────────────
def _card_stub(book_id: str, seq: int, ch: dict) -> dict:
    return {
        "id": f"{book_id}-{seq:03d}",
        "book_id": book_id,
        "chapter": ch["id"],
        "chapter_title": ch["title"],
        "claim": "",
        "quote": "",
        "locator": {"page": ch.get("start_page"), "section": None},
        "evidence_level": "C",
        "falsifiable": "",
        "three_column": "",
        "contract_field": None,
        "status": "pending_source_verification",
        "source_tier": "primary-unverified",
    }


def cmd_cards_init(args) -> int:
    chapters_path = Path(args.chapters).expanduser()
    corpus = Path(args.corpus).expanduser().resolve()
    data = json.loads(chapters_path.read_text(encoding="utf-8"))
    chapters = data.get("chapters", [])
    if not chapters:
        print("[错误] chapters 为空，无法初始化卡片", file=sys.stderr)
        return 1

    book_dir = corpus / "cards" / args.book_id
    book_dir.mkdir(parents=True, exist_ok=True)
    created = []
    for seq, ch in enumerate(chapters, start=1):
        stub = _card_stub(args.book_id, seq, ch)
        rel = f"cards/{args.book_id}/{seq:03d}-{slug(ch['title'], ch['id'])}.json"
        (corpus / rel).write_text(json.dumps(stub, ensure_ascii=False, indent=2), encoding="utf-8")
        created.append(
            {
                "file": rel,
                "claim": "",
                "three_column": "",
                "contract_field": None,
                "status": "pending_source_verification",
                "source_tier": "primary-unverified",
            }
        )

    index_path = corpus / "INDEX.json"
    index = (
        json.loads(index_path.read_text(encoding="utf-8"))
        if index_path.exists()
        else {"schema": "corpus.index.v1", "updated_at": date.today().isoformat(), "books": []}
    )
    books = [b for b in index["books"] if b["id"] != args.book_id]
    books.append(
        {
            "id": args.book_id,
            "title": args.book_title,
            "author": args.author,
            "book_version": None,
            "source_acquisition": "legal-copy-local",
            "evidence_ceiling": "C",
            "chapters": [
                {"id": c["id"], "title": c["title"], "status": "split-done"} for c in chapters
            ],
            "cards": created,
        }
    )
    index["books"] = books
    index["updated_at"] = date.today().isoformat()
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ok] cards={len(created)} → {book_dir}（claim/quote 留空，待填写）")
    return 0


# ── validate ─────────────────────────────────────────────────────
def _walk_keys(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, f"{path}.{k}" if path else k
            yield from _walk_keys(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_keys(v, f"{path}[{i}]")


def cmd_validate(args) -> int:
    corpus = Path(args.corpus).expanduser().resolve()
    index = json.loads((corpus / "INDEX.json").read_text(encoding="utf-8"))
    violations: list[str] = []
    metrics: dict[str, float] = {}

    for book in index["books"]:
        cards = book.get("cards", [])
        ch_total = len(book.get("chapters", []))
        len({c["file"].split("/")[-1].split("-")[0] for c in cards}) if cards else 0
        covered_chapters = {c.get("chapter") for c in cards if c.get("claim")}
        metrics[f"{book['id']}.chapter_coverage"] = (
            round(len(covered_chapters) / ch_total, 3) if ch_total else 0.0
        )
        metrics[f"{book['id']}.three_column_coverage"] = (
            round(
                sum(
                    1
                    for c in cards
                    if c.get("three_column") in {"computable", "narrative", "rejected"}
                )
                / len(cards),
                3,
            )
            if cards
            else 0.0
        )

        total_quote = 0
        for entry in cards:
            fpath = corpus / entry["file"]
            if not fpath.exists():
                violations.append(f"缺失卡片文件：{entry['file']}")
                continue
            card = json.loads(fpath.read_text(encoding="utf-8"))
            quote = card.get("quote") or ""
            total_quote += len(quote)
            if len(quote) > MAX_QUOTE:
                violations.append(f"{entry['file']}: quote {len(quote)} 字 > {MAX_QUOTE}")
            if card.get("three_column") not in {"computable", "narrative", "rejected", ""}:
                violations.append(
                    f"{entry['file']}: three_column 非法值 {card.get('three_column')!r}"
                )
            if (
                card.get("claim")
                and card.get("three_column") == "computable"
                and not card.get("contract_field")
            ):
                violations.append(f"{entry['file']}: computable 卡缺 contract_field")
            for key, kp in _walk_keys(card):
                if key.lower() in FORBIDDEN_KEYS:
                    violations.append(f"{entry['file']}: 出现全文字段 {kp}")

        est = book.get("total_chars_estimate")
        if est:
            ratio = total_quote / est
            metrics[f"{book['id']}.quote_ratio"] = round(ratio, 4)
            if ratio > 0.05:
                violations.append(f"{book['id']}: 摘录占比 {ratio:.2%} > 5%")

        # 回写覆盖率
        if args.write_back:
            book.setdefault("metrics", {}).update(
                {
                    "chapter_coverage": metrics[f"{book['id']}.chapter_coverage"],
                    "three_column_coverage": metrics[f"{book['id']}.three_column_coverage"],
                }
            )

    if args.write_back:
        index["updated_at"] = date.today().isoformat()
        (corpus / "INDEX.json").write_text(
            json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    report = {"metrics": metrics, "violations": violations, "ok": not violations}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not violations else 1


def main() -> int:
    p = argparse.ArgumentParser(description="书籍蒸馏机械层")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("parse")
    a.add_argument("--src", required=True)
    a.add_argument("--out", required=True)
    a.set_defaults(func=cmd_parse)

    b = sub.add_parser("split")
    b.add_argument("--work", required=True)
    b.add_argument("--max-level", type=int, default=1)
    b.set_defaults(func=cmd_split)

    c = sub.add_parser("cards-init")
    c.add_argument("--chapters", required=True)
    c.add_argument("--book-id", required=True)
    c.add_argument("--book-title", required=True)
    c.add_argument("--author", default="")
    c.add_argument("--corpus", required=True)
    c.set_defaults(func=cmd_cards_init)

    d = sub.add_parser("validate")
    d.add_argument("--corpus", required=True)
    d.add_argument("--write-back", action="store_true")
    d.set_defaults(func=cmd_validate)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    raise SystemExit(main())
