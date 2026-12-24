"""I-08 模型评测脚本验收用例。

覆盖：指标 known-answer、缺失/多余对齐、混淆矩阵、ordinal MAE、prompt 不泄漏、
响应解析容错、单条失败不中断、CLI 端到端与 Δ 符号。
"""

from __future__ import annotations

import json

import pytest

GOLD = [
    {
        "task_id": "T-1",
        "text": "美联储宣布降息 50 个基点",
        "labels": {"event_type": "monetary_policy", "direction": "positive", "importance": "1"},
    },
    {
        "task_id": "T-2",
        "text": "非农就业数据大超预期",
        "labels": {"event_type": "macro_data", "direction": "negative", "importance": "3"},
    },
]


def _record(task_id, event_type, direction, importance):
    return {
        "task_id": task_id,
        "labels": {"event_type": event_type, "direction": direction, "importance": importance},
    }


# ---------------------------------------------------------------- 纯指标


def test_classification_known_answer(eval_mod):
    pairs = [
        ("monetary_policy", "monetary_policy"),
        ("monetary_policy", "fiscal_policy"),
        ("fiscal_policy", "fiscal_policy"),
        ("macro_data", "macro_data"),
    ]
    metrics = eval_mod.classification_metrics(pairs)

    assert metrics["accuracy"] == pytest.approx(0.75)
    assert metrics["micro_f1"] == pytest.approx(0.75)
    assert metrics["per_class"]["monetary_policy"]["f1"] == pytest.approx(0.6667, abs=1e-4)
    assert metrics["per_class"]["fiscal_policy"]["f1"] == pytest.approx(0.6667, abs=1e-4)
    assert metrics["per_class"]["macro_data"]["f1"] == pytest.approx(1.0)
    assert metrics["macro_f1"] == pytest.approx(0.7778, abs=1e-4)


def test_direction_confusion_matrix_uses_fixed_order(eval_mod):
    pairs = [("positive", "positive"), ("negative", "positive")]
    metrics = eval_mod.classification_metrics(pairs, eval_mod.DIRECTION_ORDER)

    assert metrics["accuracy"] == pytest.approx(0.5)
    assert set(metrics["confusion"]) == {"positive", "neutral", "negative"}
    assert metrics["confusion"]["negative"]["positive"] == 1


def test_ordinal_mae_known_answer(eval_mod):
    metrics = eval_mod.ordinal_metrics([("1", "2"), ("3", "3"), ("5", "4")])
    assert metrics["mae"] == pytest.approx(0.6667, abs=1e-4)
    assert metrics["exact_match"] == pytest.approx(1 / 3, abs=1e-4)


def test_ordinal_skips_invalid_predictions(eval_mod):
    metrics = eval_mod.ordinal_metrics([("1", "2"), ("x", "3")])
    assert metrics["n"] == 1
    assert metrics["invalid"] == 1


def test_empty_pairs_returns_zero_sample(eval_mod):
    assert eval_mod.classification_metrics([])["n"] == 0
    assert eval_mod.ordinal_metrics([])["n"] == 0


# ---------------------------------------------------------------- 对齐与覆盖率


def test_compute_metrics_counts_missing_and_extra(eval_mod):
    gold = [_record("T-1", "monetary_policy", "positive", "1")]
    pred = [_record("T-2", "macro_data", "neutral", "3")]
    metrics = eval_mod.compute_metrics(gold, pred)

    assert metrics["coverage"] == 0.0
    assert metrics["n_missing"] == 1
    assert metrics["n_extra"] == 1
    assert metrics["event_type"]["n"] == 0


def test_compute_metrics_full_coverage(eval_mod):
    pred = [
        _record("T-1", "monetary_policy", "positive", "2"),
        _record("T-2", "macro_data", "neutral", "3"),
    ]
    metrics = eval_mod.compute_metrics(GOLD, pred)

    assert metrics["coverage"] == 1.0
    assert metrics["event_type"]["macro_f1"] == pytest.approx(1.0)
    assert metrics["direction"]["accuracy"] == pytest.approx(0.5)
    # |1-2| + |3-3| = 1 → MAE 0.5
    assert metrics["importance"]["mae"] == pytest.approx(0.5)


# ---------------------------------------------------------------- prompt / 解析 / 推理


def test_build_prompt_excludes_objective_hint(eval_mod):
    schema = eval_mod.load_schema()
    record = {
        "task_id": "T-1",
        "text": "美联储宣布降息",
        "context": {"objective_hint": {"forward_return_24h": 0.02}},
    }
    prompt = eval_mod.build_prompt(record, schema)

    assert "美联储宣布降息" in prompt
    assert "objective_hint" not in prompt
    assert "forward_return" not in prompt
    for name in ("event_type", "direction", "importance"):
        assert name in prompt


def test_parse_response_tolerates_markdown_fence(eval_mod):
    text = '好的，结果如下：\n```json\n{"labels": {"event_type": "monetary_policy"}, "rationale": {"event_type": "x"}}\n```'
    parsed = eval_mod.parse_response(text)
    assert parsed["labels"]["event_type"] == "monetary_policy"
    assert parsed["rationale"]["event_type"] == "x"


def test_parse_response_rejects_non_json(eval_mod):
    with pytest.raises(ValueError):
        eval_mod.parse_response("没有 JSON 的纯文本")


def test_predict_marks_single_failure_without_aborting(eval_mod):
    def generate(prompt: str) -> str:
        if "失败" in prompt:
            raise ValueError("boom")
        return '{"labels": {"event_type": "macro_data"}, "rationale": {}}'

    rows = eval_mod.predict(
        [{"task_id": "T-1", "text": "正常"}, {"task_id": "T-2", "text": "失败"}],
        eval_mod.load_schema(),
        generate,
    )
    assert rows[0]["labels"]["event_type"] == "macro_data"
    assert rows[1]["error"] == "boom"
    assert rows[1]["labels"] == {}


# ---------------------------------------------------------------- bootstrap 与对照表


def test_bootstrap_ci_brackets_point_estimate(eval_mod):
    pairs = [("macro_data", "macro_data")] * 8 + [("macro_data", "fiscal_policy")] * 2

    def accuracy(sample):
        return sum(1 for gold, pred in sample if gold == pred) / len(sample)

    ci = eval_mod.bootstrap_ci(pairs, accuracy, iterations=200)
    assert ci is not None
    assert ci["low"] <= accuracy(pairs) <= ci["high"]
    assert ci["low"] < ci["high"]


def test_compare_delta_sign_for_mae(eval_mod):
    baseline = {
        "event_type": {"macro_f1": 0.6},
        "importance": {"mae": 1.0},
        "direction": {"accuracy": 0.5},
        "coverage": 1.0,
    }
    candidate = {
        "event_type": {"macro_f1": 0.7},
        "importance": {"mae": 0.7},
        "direction": {"accuracy": 0.6},
        "coverage": 1.0,
    }
    rows = {row["metric"]: row for row in eval_mod.compare(baseline, candidate)}

    assert rows["event_type macro_f1"]["delta"] == pytest.approx(0.1)
    assert rows["importance MAE"]["delta"] == pytest.approx(-0.3)
    assert rows["direction accuracy"]["delta"] == pytest.approx(0.1)


def test_render_table_contains_all_metrics(eval_mod):
    rows = eval_mod.compare({"event_type": {"macro_f1": 0.5}, "coverage": 1.0}, None)
    table = eval_mod.render_table(rows)
    assert "event_type macro_f1" in table
    assert "coverage" in table


# ---------------------------------------------------------------- CLI 端到端


def test_cli_eval_writes_report(tmp_path, eval_mod):
    gold_path = tmp_path / "gold.jsonl"
    baseline_path = tmp_path / "base.jsonl"
    candidate_path = tmp_path / "cand.jsonl"
    report_path = tmp_path / "report.json"

    gold_path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in GOLD), "utf-8")
    baseline = [
        _record("T-1", "monetary_policy", "neutral", "2"),
        _record("T-2", "macro_data", "neutral", "4"),
    ]
    candidate = [
        _record("T-1", "monetary_policy", "positive", "1"),
        _record("T-2", "macro_data", "negative", "3"),
    ]
    baseline_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in baseline), "utf-8"
    )
    candidate_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in candidate), "utf-8"
    )

    code = eval_mod.main(
        [
            "eval",
            "--gold",
            str(gold_path),
            "--baseline",
            str(baseline_path),
            "--candidate",
            str(candidate_path),
            "--out",
            str(report_path),
        ]
    )

    assert code == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["candidate"]["metrics"]["coverage"] == 1.0
    mae_row = next(row for row in report["table"] if row["metric"] == "importance MAE")
    assert mae_row["baseline"] == pytest.approx(1.0)
    assert mae_row["candidate"] == pytest.approx(0.0)
    assert mae_row["delta"] == pytest.approx(-1.0)


def test_cli_eval_fails_on_low_coverage(tmp_path, eval_mod):
    gold_path = tmp_path / "gold.jsonl"
    baseline_path = tmp_path / "base.jsonl"
    gold_path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in GOLD), "utf-8")
    baseline_path.write_text(
        json.dumps(_record("T-1", "monetary_policy", "positive", "1"), ensure_ascii=False), "utf-8"
    )

    code = eval_mod.main(["eval", "--gold", str(gold_path), "--baseline", str(baseline_path)])
    assert code == 1
