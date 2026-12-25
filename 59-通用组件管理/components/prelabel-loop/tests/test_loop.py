"""prelabel-loop 验收用例：配额闸、增量口径解析、串写/主体错位质量门、黑名单过滤。

为什么这些必须测：本组件是夜间无人值守跑 8 小时的守护，写错一个判定就会整夜
把脏预标灌进 65 的人工裁决队列，或把好答案误删，第二天才发现就白跑一夜。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _loader

loop = _loader.load("prelabel_loop.py")


class BaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.originals = {}
        for name, value in {
            "RUNTIME_DIR": self.root,
            "BATCH_DIR": self.root / "batches",
            "RESULT_DIR": self.root / "results",
            "LOG_DIR": self.root / "logs",
            "STATE_FILE": self.root / "state.json",
            "LEDGER_FILE": self.root / "LEDGER.jsonl",
            "LOCK_FILE": self.root / "loop.lock",
            "STOP_FILE": self.root / "STOP",
            "BLOCK_FILE": self.root / "blocked.json",
            "ANSWER_INDEX_FILE": self.root / "answer_index.json",
            "REVIEW_QUEUE_FILE": self.root / "review_queue.jsonl",
            "LOG_FILE": self.root / "logs" / "prelabel-loop.log",
        }.items():
            self.originals[name] = getattr(loop, name)
            setattr(loop, name, value)

    def tearDown(self):
        for name, value in self.originals.items():
            setattr(loop, name, value)
        self.tmp.cleanup()


class LockTest(BaseTest):
    def test_second_instance_aborts(self):
        first = loop.Lock()
        self.assertTrue(first.acquire())
        self.assertFalse(loop.Lock().acquire(), "夜间守护不能两实例并存抢同一网页会话")
        first.release()
        self.assertTrue(loop.Lock().acquire())


class QuotaStateTest(BaseTest):
    def test_state_resets_on_new_day(self):
        loop._write_json(
            loop.STATE_FILE,
            {"date": "19700101", "used": 77, "runs": [{"at": "x"}], "results_offset": 9},
        )
        state = loop.load_state(80)
        self.assertEqual(state["used"], 0, "跨天必须归零，否则第二天直接判配额用尽")
        self.assertEqual(state["results_offset"], 0)
        self.assertEqual(state["quota"], 80)

    def test_iteration_stops_when_quota_exhausted(self):
        loop.save_state(
            {"date": loop._today(), "used": 80, "quota": 80, "runs": [], "results_offset": 0}
        )
        result = loop.run_iteration(batch=5, day=loop._today(), dry_run=True, daily_quota=80)
        self.assertEqual(result["status"], "quota_exhausted")


class SubjectMatchTest(unittest.TestCase):
    def test_rewritten_subject_still_matches(self):
        self.assertTrue(loop.subject_in_title("美联储降息25bp落地", "美联储降息 → 实际利率下行"))

    def test_off_topic_reasoning_is_flagged(self):
        self.assertFalse(loop.subject_in_title("以太坊完成上海升级", "美联储降息 → 实际利率下行"))

    def test_empty_reasoning_is_not_judged(self):
        self.assertTrue(loop.subject_in_title("任意标题", "  "))


def _row(task_id: str, reasoning: str, importance: str = "3") -> dict:
    return {
        "task_id": task_id,
        "labels": {"event_type": "monetary_policy", "importance": importance},
        "impact": {"has_impact": True},
        "reasoning": reasoning,
    }


class QualityGateTest(unittest.TestCase):
    def test_cross_round_duplicate_is_caught(self):
        rows = [_row("T-2", "美联储降息 → 实际利率下行 → 风险资产抬升")]
        index = {
            loop._answer_fingerprint(_row("T-1", "美联储降息 → 实际利率下行 → 风险资产抬升")): "T-1"
        }
        titles = {"T-2": "美联储降息 25bp"}
        duplicates, reviews, _ = loop.quality_gate(rows, index, titles)
        self.assertEqual([item["task_id"] for item in duplicates], ["T-2"])
        self.assertEqual(duplicates[0]["duplicate_of"], "T-1")
        self.assertEqual(reviews, [])

    def test_same_labels_different_reasoning_not_killed(self):
        rows = [
            _row("T-1", "美联储降息 → 实际利率下行 → 风险资产抬升"),
            _row("T-2", "财政部发债 → 供给增加 → 长端利率上行"),
        ]
        titles = {"T-1": "美联储降息", "T-2": "财政部发债"}
        duplicates, reviews, index = loop.quality_gate(rows, {}, titles)
        self.assertEqual(duplicates, [])
        self.assertEqual(reviews, [])
        self.assertEqual(len(index), 2)

    def test_subject_mismatch_goes_to_review_not_delete(self):
        rows = [_row("T-9", "美联储降息 → 实际利率下行")]
        duplicates, reviews, _ = loop.quality_gate(rows, {}, {"T-9": "以太坊完成上海升级"})
        self.assertEqual(duplicates, [], "主体错位可能是合理改写，不能直接删")
        self.assertEqual([item["task_id"] for item in reviews], ["T-9"])


class StepTest(BaseTest):
    def _stub(self, code: int, output: str):
        calls: list[list[str]] = []

        def _run(args, *, timeout):
            calls.append(list(args))
            return code, output

        self.originals["run_cli"] = loop.run_cli
        loop.run_cli = _run
        self.addCleanup(lambda: setattr(loop, "run_cli", self.originals["run_cli"]))
        return calls

    def test_gen_parses_created_count(self):
        calls = self._stub(0, "[gen] 写入任务 12 条  shortfall=0")
        result = loop.step_gen(80, "20261226", dry_run=False)
        self.assertTrue(result["ok"])
        self.assertEqual(result["created"], 12)
        self.assertIn("--incremental", calls[0], "持续标每天的新事件必须走增量模式")

    def test_gen_failure_is_reported(self):
        self._stub(3, "[gen] 门禁未过，不生成任务")
        result = loop.step_gen(80, "20261226", dry_run=False)
        self.assertFalse(result["ok"])

    def test_export_filters_blocked_tasks(self):
        self._stub(0, "[export-llm-input] 从 1500 条待标任务最旧优先抽 2 条")

        def fake_export(args, *, timeout):
            out = Path(args[args.index("--out") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                "\n".join(
                    json.dumps({"task_id": task_id, "text": "t"}) for task_id in ("T-1", "T-2")
                )
                + "\n",
                encoding="utf-8",
            )
            return 0, "ok"

        loop.run_cli = fake_export
        self.addCleanup(lambda: setattr(loop, "run_cli", self.originals["run_cli"]))
        loop._write_json(loop.BLOCK_FILE, {"T-1": {"reason": "duplicate_answer"}})

        result = loop.step_export(5, "20261226", dry_run=False)
        self.assertEqual(result["count"], 1)
        kept = [json.loads(line) for line in result["path"].read_text().splitlines() if line]
        self.assertEqual([row["task_id"] for row in kept], ["T-2"], "黑名单任务不得再烧时间重标")

    def test_export_no_pending_is_not_error(self):
        self._stub(2, "[export-llm-input] 没有待标任务")
        result = loop.step_export(5, "20261226", dry_run=False)
        self.assertTrue(result["ok"])
        self.assertIsNone(result["path"])


class IterationOrderTest(BaseTest):
    """先导出后建任务：库里还有上千条未标任务时，不该再按配额堆新任务。"""

    def _patch(self, export_count: int):
        calls: list[str] = []
        state = {"export_calls": 0}
        original = (loop.step_export, loop.step_gen, loop.step_label)

        def _export(batch, day, dry_run):
            state["export_calls"] += 1
            # 首次给出 export_count；补建任务后复导出应能看到新任务
            count = export_count if state["export_calls"] == 1 else batch
            return {
                "ok": True,
                "path": self.root / "batch.jsonl" if count else None,
                "count": count,
                "detail": "",
            }

        def _gen(quota, day, dry_run):
            calls.append(f"gen:{quota}")
            return {"ok": True, "created": quota, "detail": ""}

        def _label(path, day, state):
            return {
                "ok": True,
                "code": 0,
                "labeled": 2,
                "failed": 0,
                "occupied": False,
                "results": loop.results_file_of(state, day),
                "detail": "",
            }

        loop.step_export, loop.step_gen, loop.step_label = _export, _gen, _label
        for name, value in zip(("step_export", "step_gen", "step_label"), original, strict=True):
            self.addCleanup(lambda n=name, v=value: setattr(loop, n, v))
        return calls

    def test_gen_skipped_when_buffer_is_enough(self):
        calls = self._patch(export_count=5)
        result = loop.run_iteration(batch=5, day=loop._today(), dry_run=True, daily_quota=80)
        self.assertEqual(result["status"], "labeled")
        self.assertEqual(calls, [], "缓冲够一批就不建任务，否则积压只增不减")

    def test_gen_tops_up_one_batch_when_buffer_short(self):
        calls = self._patch(export_count=0)
        result = loop.run_iteration(batch=5, day=loop._today(), dry_run=True, daily_quota=80)
        self.assertEqual(result["status"], "labeled")
        self.assertEqual(calls, ["gen:5"], "只补一批，不按日配额一口气建 80 条")


if __name__ == "__main__":
    unittest.main()
