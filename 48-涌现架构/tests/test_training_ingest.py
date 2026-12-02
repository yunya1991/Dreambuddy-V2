"""training_ingest.py 单元测试（G1 补强）。
覆盖：sample_id 幂等、normalize_sample 字段映射、load_source_rows FAIL-OPEN、ingest 幂等 append-only。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, "/home/luke/dreambuddy/48-涌现架构/metrics")

import training_ingest as ti


class TestSampleId(unittest.TestCase):
    def test_deterministic(self):
        row = {"doc_id": "d1", "as_of": "2026-11-11", "gate": "g1"}
        self.assertEqual(ti._sample_id("p3a", row), ti._sample_id("p3a", row))

    def test_differs_by_source_and_fields(self):
        row = {"doc_id": "d1", "as_of": "2026-11-11", "gate": "g1"}
        self.assertNotEqual(ti._sample_id("p3a", row), ti._sample_id("p3b", row))
        row2 = dict(row, doc_id="d2")
        self.assertNotEqual(ti._sample_id("p3a", row), ti._sample_id("p3a", row2))

    def test_prefix(self):
        row = {"doc_id": "d1", "as_of": "a", "gate": "g"}
        self.assertTrue(ti._sample_id("p3a", row).startswith("TS-"))


class TestNormalizeSample(unittest.TestCase):
    def test_field_mapping(self):
        row = {
            "doc_id": "d1",
            "as_of": "2026-11-11",
            "title": "t",
            "dominant_factor": "F1",
            "dominant_dimension": "DIM",
            "direction": "up",
            "horizon": "1w",
            "urgency": "high",
            "impact": "mid",
            "gate": "g1",
            "weight": 0.5,
            "agreement": 0.8,
            "measured_top": "F1",
            "measured_direction": "up",
            "measured_z": 1.2,
            "measured_strength": 0.7,
        }
        s = ti.normalize_sample("p3a", row)
        self.assertEqual(s["schema_version"], ti.SCHEMA_VERSION)
        self.assertEqual(s["source"], "p3a")
        self.assertEqual(s["doc_id"], "d1")
        self.assertEqual(s["dominant_factor"], "F1")
        self.assertEqual(s["measured"]["top"], "F1")
        self.assertEqual(s["measured"]["z"], 1.2)
        self.assertTrue(s["sample_id"].startswith("TS-"))

    def test_missing_fields_tolerated(self):
        s = ti.normalize_sample("p3b", {})
        self.assertIsNone(s["doc_id"])
        self.assertIsNone(s["measured"]["z"])


class TestLoadSourceRows(unittest.TestCase):
    def test_missing_file_returns_empty(self):
        self.assertEqual(ti.load_source_rows(Path("/tmp/__no_such_file__.jsonl")), [])

    def test_bad_lines_skipped(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
            f.write(json.dumps({"doc_id": "d1"}) + "\n")
            f.write("not-json\n")
            f.write("\n")
            f.write(json.dumps([1, 2]) + "\n")
            f.write(json.dumps({"doc_id": "d2"}) + "\n")
            path = f.name
        rows = ti.load_source_rows(Path(path))
        self.assertEqual([r["doc_id"] for r in rows], ["d1", "d2"])


class TestIngest(unittest.TestCase):
    def _make_source(self, tmpdir: str, name: str, rows: list) -> Path:
        p = Path(tmpdir) / f"{name}.jsonl"
        with p.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        return p

    def test_ingest_idempotent_append_only(self):
        with tempfile.TemporaryDirectory() as td:
            src = self._make_source(
                td,
                "p3a",
                [
                    {"doc_id": "d1", "as_of": "a", "gate": "g"},
                    {"doc_id": "d2", "as_of": "a", "gate": "g"},
                ],
            )
            out = Path(td) / "out"
            st1 = ti.ingest(sources={"p3a": src}, out_dir=out)
            self.assertEqual(st1["total"], 2)
            self.assertEqual(st1["per_source"]["p3a"]["appended"], 2)
            st2 = ti.ingest(sources={"p3a": src}, out_dir=out)
            self.assertEqual(st2["total"], 0)
            self.assertEqual(st2["per_source"]["p3a"]["appended"], 0)
            self.assertEqual(st2["per_source"]["p3a"]["total_in_file"], 2)
            lines = (out / "p3a_samples.jsonl").read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 2)

    def test_ingest_missing_source_fail_open(self):
        with tempfile.TemporaryDirectory() as td:
            st = ti.ingest(
                sources={"p3a": Path(td) / "missing.jsonl"},
                out_dir=Path(td) / "out",
            )
            self.assertEqual(st["total"], 0)
            self.assertEqual(st["per_source"]["p3a"]["n_rows"], 0)


def _nn_event(decision_id: str, symbol: str = "BTC-USDT-SWAP") -> dict:
    return {
        "schema_version": "training_event.v0.1",
        "event_id": f"TE-{decision_id}",
        "decision_id": decision_id,
        "source": "50-nn",
        "symbol": symbol,
        "ts": "2026-12-01T18:45:00Z",
        "signals": {
            "source": "50-nn",
            "direction": "short",
            "confidence": 0.28,
            "horizon": "hours",
            "intent": None,
            "dimension_hint": "D3",
        },
        "evidence": {"provenance": None, "agreement": 0.5, "conflict_flags": []},
        "decision": {"action": "short", "tier": "live", "position_mult": 0.5},
        "execution": {},
        "pnl": {},
    }


class TestNn50Source(unittest.TestCase):
    """C2：training_ingest 消费 50 决策事件流（training_events/ 目录）。"""

    def test_load_source_rows_reads_directory(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "a.jsonl").write_text(json.dumps({"decision_id": "d1"}) + "\n", encoding="utf-8")
            (d / "b.jsonl").write_text(json.dumps({"decision_id": "d2"}) + "\n", encoding="utf-8")
            rows = ti.load_source_rows(d)
            self.assertEqual([r["decision_id"] for r in rows], ["d1", "d2"])

    def test_normalize_nn_event_mapping(self):
        s = ti.normalize_sample("nn50", _nn_event("D1"))
        self.assertEqual(s["source"], "50-nn")
        self.assertEqual(s["doc_id"], "D1")
        self.assertEqual(s["as_of"], "2026-12-01T18:45:00Z")
        self.assertEqual(s["direction"], "short")
        self.assertEqual(s["horizon"], "hours")
        self.assertEqual(s["dominant_dimension"], "D3")
        self.assertEqual(s["weight"], 0.28)
        self.assertEqual(s["gate"], "live")
        self.assertTrue(s["sample_id"].startswith("TS-"))

    def test_nn50_sample_id_idempotent_by_decision_id(self):
        self.assertEqual(
            ti.normalize_sample("nn50", _nn_event("D1"))["sample_id"],
            ti.normalize_sample("nn50", _nn_event("D1"))["sample_id"],
        )
        self.assertNotEqual(
            ti.normalize_sample("nn50", _nn_event("D1"))["sample_id"],
            ti.normalize_sample("nn50", _nn_event("D2"))["sample_id"],
        )

    def test_ingest_nn50_directory_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            events = Path(td) / "events"
            events.mkdir()
            (events / "train_50_decisions.jsonl").write_text(
                "\n".join(json.dumps(_nn_event(x)) for x in ("D1", "D2")) + "\n",
                encoding="utf-8",
            )
            out = Path(td) / "out"
            st1 = ti.ingest(sources={"nn50": events}, out_dir=out)
            self.assertEqual(st1["per_source"]["nn50"]["appended"], 2)
            st2 = ti.ingest(sources={"nn50": events}, out_dir=out)
            self.assertEqual(st2["per_source"]["nn50"]["appended"], 0)
            self.assertEqual(st2["per_source"]["nn50"]["total_in_file"], 2)
            self.assertTrue((out / "nn50_samples.jsonl").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
