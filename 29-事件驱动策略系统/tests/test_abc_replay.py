"""abc_replay 单元测试（SPEC-29 §5.6 准入 / §9 P1-7）。"""

from __future__ import annotations

import json

from event_driven.abc_replay import evaluate_samples, load_samples, run_replay


def _row(matrix=0.2, stat_score=0.6, stat_usable=True, llm_signed=0.6, forward=0.01, cost=0.0):
    return {
        "event_id": "EV-1",
        "asset_class": "crypto_l1l2",
        "matrix_score": matrix,
        "stat": {"score": stat_score, "usable": stat_usable},
        "llm": None if llm_signed is None else {"signed": llm_signed, "abstain": False},
        "forward_return": forward,
        "close_cost": cost,
    }


def test_abc_brier_ordering_and_acceptance():
    rows = [_row() for _ in range(20)]
    result = evaluate_samples(rows, min_n=10)
    assert result["a"]["brier"] > result["b"]["brier"] > result["c"]["brier"]
    assert result["llm_live_allowed"] is True
    assert result["reasons"] == []
    assert result["samples"] == 20


def test_insufficient_samples_blocks_llm():
    result = evaluate_samples([_row() for _ in range(5)], min_n=30)
    assert result["llm_live_allowed"] is False
    assert any("insufficient_samples" in reason for reason in result["reasons"])
    assert result["brier_gain_c_vs_b"] is None


def test_missing_stat_degrades_to_matrix():
    rows = [_row(stat_usable=False) for _ in range(10)]
    result = evaluate_samples(rows, min_n=5)
    assert result["b"]["brier"] == result["a"]["brier"]
    assert result["c"]["brier"] == result["a"]["brier"]


def test_wrong_close_cost_blocks_llm():
    rows = [_row(matrix=-0.5, stat_score=-0.5, llm_signed=-1.0, forward=0.01, cost=0.01)]
    result = evaluate_samples(rows, min_n=1)
    assert result["b"]["triggered"] == 0
    assert result["c"]["triggered"] == 1
    assert result["c"]["wrong_close_cost"] > 0
    assert result["llm_live_allowed"] is False
    assert any("wrong_close_cost" in reason for reason in result["reasons"])


def test_threshold_is_inclusive():
    rows = [_row(matrix=0.55, stat_score=0.55, llm_signed=0.55, forward=0.01)]
    result = evaluate_samples(rows, min_n=1, threshold=0.55)
    assert result["c"]["triggered"] == 1


def test_load_samples_skips_blank_and_bad(tmp_path):
    path = tmp_path / "samples.jsonl"
    path.write_text(
        json.dumps(_row()) + "\n\n" + "{bad json\n" + json.dumps([1, 2, 3]) + "\n",
        encoding="utf-8",
    )
    rows = load_samples(path)
    assert len(rows) == 1
    assert rows[0]["asset_class"] == "crypto_l1l2"


def test_run_replay_reads_file(tmp_path):
    path = tmp_path / "samples.jsonl"
    path.write_text("\n".join(json.dumps(_row()) for _ in range(12)), encoding="utf-8")
    result = run_replay(path, min_n=10)
    assert result["samples"] == 12
    assert result["llm_live_allowed"] is True
