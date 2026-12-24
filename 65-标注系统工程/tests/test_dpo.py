"""I-09 DPO pair 构造验收用例。

覆盖：同状态不同动作成对、阈值丢弃、同动作不构成偏好对、三动作取极值、
prompt 不泄漏 reward、坏行容错、确定性、抽样确定性与 CLI 端到端。
"""

from __future__ import annotations

import json

import pytest

STATE = {
    "R_up": 0.12,
    "R_down": -0.03,
    "R_smooth": 0.5,
    "R_flow": 0.2,
    "R_reflexivity": -0.1,
    "quality_score": 0.8,
}


def _sample(action, reward, symbol="BTC", state=None):
    return {"symbol": symbol, "state": dict(state or STATE), "action": action, "reward": reward}


# ---------------------------------------------------------------- 分组与成对


def test_same_state_different_action_builds_pair(dpo_mod):
    pairs, stats = dpo_mod.build_pairs([_sample("long", 0.2), _sample("short", -0.1)])

    assert len(pairs) == 1
    pair = pairs[0]
    assert pair["chosen_action"] == "long"
    assert pair["rejected_action"] == "short"
    assert pair["reward_gap"] == pytest.approx(0.3)
    assert stats["counts"]["n_pairs"] == 1
    assert pair["pair_id"].startswith("dpo-")


def test_gap_below_threshold_is_dropped(dpo_mod):
    pairs, stats = dpo_mod.build_pairs([_sample("long", 0.02), _sample("short", 0.0)], min_gap=0.05)
    assert pairs == []
    assert stats["counts"]["drop_small_gap"] == 1


def test_same_action_is_not_a_preference_pair(dpo_mod):
    """同一动作的两条样本只说明 reward 有噪声，不构成 chosen/rejected。"""
    pairs, stats = dpo_mod.build_pairs([_sample("long", 0.5), _sample("long", -0.5)])
    assert pairs == []
    assert stats["counts"]["drop_single_action"] == 1


def test_three_actions_take_extremes(dpo_mod):
    pairs, _ = dpo_mod.build_pairs(
        [_sample("long", 0.1), _sample("short", 0.9), _sample("WAIT", -0.4)]
    )
    assert len(pairs) == 1
    assert pairs[0]["chosen_action"] == "short"
    assert pairs[0]["rejected_action"] == "WAIT"


def test_different_symbols_are_not_grouped(dpo_mod):
    pairs, _ = dpo_mod.build_pairs(
        [_sample("long", 0.5, symbol="BTC"), _sample("short", -0.5, symbol="ETH")]
    )
    assert pairs == []


def test_direction_noise_is_reported(dpo_mod):
    pairs, stats = dpo_mod.build_pairs(
        [
            _sample("short", 0.4),
            _sample("long", -0.4),
            _sample("long", 0.4, state={**STATE, "R_up": 0.7}),
            _sample("short", -0.4, state={**STATE, "R_up": 0.7}),
        ]
    )
    assert len(pairs) == 2
    counts = stats["counts"]
    assert counts["short_over_long"] == 1
    assert counts["long_over_short"] == 1
    assert counts["opposing_direction_pairs"] == 1


# ---------------------------------------------------------------- 防泄漏与确定性


def test_prompt_excludes_reward_and_next_state(dpo_mod):
    """用 state 中不会出现的 reward 值，确保数值也没有泄漏进 prompt。"""
    pairs, _ = dpo_mod.build_pairs([_sample("long", 0.7777), _sample("short", -0.3333)])
    row = dpo_mod.to_dpo(pairs[0])

    assert "reward" not in row["prompt"]
    assert "next_state" not in row["prompt"]
    assert "0.7777" not in row["prompt"]
    assert "-0.3333" not in row["prompt"]
    assert "BTC" in row["prompt"]
    assert "R_up=0.1200" in row["prompt"]
    assert row["chosen"] == "long"
    # reward 只允许出现在 meta（审计用）
    assert row["meta"]["chosen_reward"] == pytest.approx(0.7777)


def test_pairs_are_deterministic(dpo_mod):
    samples = [_sample("long", 0.2), _sample("short", -0.1), _sample("WAIT", 0.05)]
    first, _ = dpo_mod.build_pairs(samples)
    second, _ = dpo_mod.build_pairs(list(reversed(samples)))

    assert [pair["pair_id"] for pair in first] == [pair["pair_id"] for pair in second]


def test_sample_pairs_is_deterministic(dpo_mod):
    pairs = [{"pair_id": f"p{index}"} for index in range(50)]
    first = dpo_mod.sample_pairs(pairs, 10, seed=7)
    second = dpo_mod.sample_pairs(pairs, 10, seed=7)

    assert [row["pair_id"] for row in first] == [row["pair_id"] for row in second]
    assert len(first) == 10
    assert len(dpo_mod.sample_pairs(pairs, 100, seed=7)) == 50


# ---------------------------------------------------------------- 坏行容错


def test_load_skips_bad_json_and_bad_state(dpo_mod, tmp_path):
    path = tmp_path / "rl.jsonl"
    rows = [
        json.dumps(_sample("long", 0.2), ensure_ascii=False),
        '{"symbol": "BTC", "state": {broken',
        json.dumps({"symbol": "BTC", "state": {"R_up": "nan-text"}, "action": "long", "reward": 1}),
        json.dumps({"symbol": "BTC", "state": STATE, "action": "", "reward": 1}),
    ]
    path.write_text("\n".join(rows), encoding="utf-8")

    samples, stats = dpo_mod.load_rl_samples(path)
    assert len(samples) == 1
    assert stats["n_bad_json"] == 1
    assert stats["n_bad_state"] == 1
    assert stats["n_bad_action"] == 1


# ---------------------------------------------------------------- CLI 端到端


def test_cli_writes_pairs_and_review(tmp_path, dpo_mod):
    import importlib.util
    import sys
    from pathlib import Path

    base = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "build_dpo_pairs_cli", base / "scripts" / "build_dpo_pairs.py"
    )
    cli = importlib.util.module_from_spec(spec)
    sys.modules["build_dpo_pairs_cli"] = cli
    spec.loader.exec_module(cli)

    source = tmp_path / "rl.jsonl"
    source.write_text(
        "\n".join(
            json.dumps(sample, ensure_ascii=False)
            for sample in [
                _sample("long", 0.6),
                _sample("short", -0.2),
                _sample("WAIT", 0.0),
            ]
        ),
        encoding="utf-8",
    )
    out = tmp_path / "dpo.jsonl"
    review = tmp_path / "review.jsonl"
    stats_path = tmp_path / "stats.json"

    code = cli.main(
        [
            "--source",
            str(source),
            "--out",
            str(out),
            "--review",
            str(review),
            "--stats",
            str(stats_path),
            "--review-count",
            "10",
        ]
    )

    assert code == 0
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) == 1
    assert rows[0]["chosen"] == "long"
    assert rows[0]["rejected"] == "short"
    report = json.loads(stats_path.read_text(encoding="utf-8"))
    assert report["n_pairs"] == 1
    assert report["review_count"] == 1
