"""book-distiller 契约测试：合规闸门 + 卡片骨架 + 校验门禁。"""

import importlib.util
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SCRIPT = Path(__file__).resolve().parents[1] / "skill" / "scripts" / "distiller.py"
spec = importlib.util.spec_from_file_location("distiller", SCRIPT)
distiller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(distiller)


def make_pdf(path: Path, pages: list[str]) -> None:
    import fitz

    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((72, 100), text, fontsize=12)
    doc.save(str(path))
    doc.close()


class TestComplianceGuard(unittest.TestCase):
    def test_parse_rejects_repo_output(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "b.pdf"
            make_pdf(src, ["第一章 测试"])
            inside = REPO / "62-周期理论研究" / "corpus" / "_tmp_should_refuse"
            args = Namespace(src=str(src), out=str(inside))
            with self.assertRaises(SystemExit) as ctx:
                distiller.cmd_parse(args)
            self.assertEqual(ctx.exception.code, 2)
            self.assertFalse(inside.exists())

    def test_parse_writes_pages_outside_repo(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "b.pdf"
            make_pdf(src, ["第一章 四周期嵌套", "正文内容"])
            out = Path(td) / "work"
            self.assertEqual(distiller.cmd_parse(Namespace(src=str(src), out=str(out))), 0)
            lines = (out / "pages.jsonl").read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertIn("四周期嵌套", json.loads(lines[0])["text"])


class TestSplit(unittest.TestCase):
    def test_split_by_regex(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "meta.json").write_text(
                json.dumps({"source": "b.pdf", "pages": 3, "toc": []}), encoding="utf-8"
            )
            rows = [
                {"page": 1, "text": "第一章 康波"},
                {"page": 2, "text": "正文"},
                {"page": 3, "text": "第二章 库存"},
            ]
            (work / "pages.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8"
            )
            self.assertEqual(distiller.cmd_split(Namespace(work=str(work), max_level=1)), 0)
            data = json.loads((work / "chapters.json").read_text(encoding="utf-8"))
            self.assertEqual([c["title"] for c in data["chapters"]], ["第一章 康波", "第二章 库存"])
            self.assertEqual(data["chapters"][0]["end_page"], 2)


class TestCardsAndValidate(unittest.TestCase):
    def _corpus(self, td: Path) -> Path:
        corpus = td / "corpus"
        (corpus / "cards").mkdir(parents=True)
        (corpus / "INDEX.json").write_text(
            json.dumps({"schema": "corpus.index.v1", "updated_at": "2026-12-16", "books": []}),
            encoding="utf-8",
        )
        return corpus

    def _chapters(self, td: Path) -> Path:
        p = td / "chapters.json"
        p.write_text(
            json.dumps(
                {
                    "chapters": [
                        {"id": "ch01", "title": "第一章 康波", "start_page": 1},
                        {"id": "ch02", "title": "第二章 库存", "start_page": 30},
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return p

    def test_cards_init_then_validate_clean(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            corpus = self._corpus(td)
            args = Namespace(
                chapters=str(self._chapters(td)),
                book_id="tot",
                book_title="涛动周期论",
                author="周金涛",
                corpus=str(corpus),
            )
            self.assertEqual(distiller.cmd_cards_init(args), 0)
            index = json.loads((corpus / "INDEX.json").read_text(encoding="utf-8"))
            self.assertEqual(len(index["books"][0]["cards"]), 2)
            card = json.loads(
                (corpus / index["books"][0]["cards"][0]["file"]).read_text(encoding="utf-8")
            )
            self.assertEqual(card["claim"], "")
            self.assertEqual(card["quote"], "")
            self.assertEqual(
                distiller.cmd_validate(Namespace(corpus=str(corpus), write_back=False)), 0
            )

    def test_validate_flags_long_quote(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            corpus = self._corpus(td)
            distiller.cmd_cards_init(
                Namespace(
                    chapters=str(self._chapters(td)),
                    book_id="tot",
                    book_title="涛动周期论",
                    author="",
                    corpus=str(corpus),
                )
            )
            index = json.loads((corpus / "INDEX.json").read_text(encoding="utf-8"))
            f = corpus / index["books"][0]["cards"][0]["file"]
            card = json.loads(f.read_text(encoding="utf-8"))
            card["quote"] = "字" * 200
            card["claim"] = "测试主张"
            card["three_column"] = "narrative"
            f.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(
                distiller.cmd_validate(Namespace(corpus=str(corpus), write_back=False)), 1
            )

    def test_validate_flags_fulltext_field(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            corpus = self._corpus(td)
            distiller.cmd_cards_init(
                Namespace(
                    chapters=str(self._chapters(td)),
                    book_id="tot",
                    book_title="涛动周期论",
                    author="",
                    corpus=str(corpus),
                )
            )
            index = json.loads((corpus / "INDEX.json").read_text(encoding="utf-8"))
            f = corpus / index["books"][0]["cards"][0]["file"]
            card = json.loads(f.read_text(encoding="utf-8"))
            card["content"] = "整章正文"
            f.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(
                distiller.cmd_validate(Namespace(corpus=str(corpus), write_back=False)), 1
            )


if __name__ == "__main__":
    unittest.main()
