"""闭环单测：负向查重 → 准入判定 → 台账 → 负向索引 → 候选登记。

重点守三件事：
1) 多 agent 并行必须按 n_trials 校正，否则"挑最好的"必然造假改善；
2) 同一假设已判 negative 后必须阻断，不能重复造轮子；
3) 64 只产判定输入，不置 live_allowed、不动 champion 别名。
"""

from __future__ import annotations

import json

import pytest


def _bundle(**overrides):
    base = {
        "exp_id": "exp-1",
        "run_id": "run-1",
        "hypothesis": "宏观 surprise 入模可提升方向命中",
        "change_type": "feature",
        "domain": "29",
        "tier": 1,
        "model_id": "29-event-M2",
        "manifest_path": "29-事件驱动策略系统/models/model_manifest.json",
        "candidate": 0.18,
        "baseline": 0.20,
        "win_rate": 0.9,
        "pairs": 10,
        "n_trials": 1,
    }
    base.update(overrides)
    return base


def _paths(tmp_path):
    return {
        "ledger_path": tmp_path / "experiment_ledger.jsonl",
        "registry_path": tmp_path / "model_registry.json",
        "negative_path": tmp_path / "negative_index.json",
    }


def _ledger_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# ---------------------------------------------------------------- 负向查重


def test_normalize_hypothesis_is_case_and_space_insensitive(loop_mod):
    assert loop_mod.normalize_hypothesis("  宏观 Surprise  入模。 ") == "宏观 surprise 入模"


def test_normalize_rejects_blank(loop_mod):
    with pytest.raises(ValueError):
        loop_mod.normalize_hypothesis("   ")


def test_precheck_blocks_existing_negative(loop_mod):
    index = {
        "version": 1,
        "entries": [{"exp_id": "exp-old", "hypothesis": "宏观 surprise 入模"}],
    }
    hit = loop_mod.find_blocking_entry(index, "宏观  Surprise 入模。")
    assert hit["exp_id"] == "exp-old"


def test_precheck_allows_unknown_hypothesis(loop_mod):
    assert loop_mod.find_blocking_entry({"entries": []}, "新假设") is None


# ---------------------------------------------------------------- 判定逻辑


def test_binomial_p_matches_reference(loop_mod):
    # 8/10 双侧符号检验 = 2 * 56/1024
    assert loop_mod.binomial_two_sided_p(8, 10) == pytest.approx(0.109375)


def test_verdict_blocks_insufficient_improvement(loop_mod):
    result = loop_mod.admission_verdict(candidate=0.191, baseline=0.20, win_rate=0.9, pairs=10)
    assert result["verdict"] == "BLOCK"
    assert "改善" in result["reasons"][0]


def test_verdict_blocks_cost_regression(loop_mod):
    result = loop_mod.admission_verdict(
        candidate=0.17, baseline=0.20, win_rate=0.9, pairs=10, cost_delta=0.01
    )
    assert result["verdict"] == "BLOCK"
    assert "成本" in result["reasons"][0]


def test_verdict_blocks_when_pairwise_win_rate_below_half(loop_mod):
    result = loop_mod.admission_verdict(candidate=0.17, baseline=0.20, win_rate=0.4, pairs=10)
    assert result["verdict"] == "BLOCK"
    assert "胜率" in result["reasons"][0]


def test_verdict_inconclusive_after_multiple_comparison_correction(loop_mod):
    """9/10 胜，K=4 个并行变体 → 校正后不再显著。"""
    result = loop_mod.admission_verdict(
        candidate=0.18, baseline=0.20, win_rate=0.9, pairs=10, n_trials=4
    )
    assert result["verdict"] == "INCONCLUSIVE"
    assert result["p_adjusted"] > 0.05 > result["p_value"]


def test_verdict_pass(loop_mod):
    result = loop_mod.admission_verdict(candidate=0.18, baseline=0.20, win_rate=0.9, pairs=10)
    assert result["verdict"] == "PASS"
    assert result["improvement"] == pytest.approx(0.1)


def test_verdict_supports_higher_is_better(loop_mod):
    result = loop_mod.admission_verdict(
        candidate=0.62, baseline=0.58, win_rate=0.9, pairs=10, higher_is_better=True
    )
    assert result["verdict"] == "PASS"


def test_verdict_rejects_zero_baseline(loop_mod):
    with pytest.raises(ValueError):
        loop_mod.admission_verdict(candidate=0.1, baseline=0.0, win_rate=0.9, pairs=10)


def test_verdict_requires_n_trials_at_least_one(loop_mod):
    with pytest.raises(ValueError):
        loop_mod.admission_verdict(candidate=0.1, baseline=0.2, win_rate=0.9, pairs=10, n_trials=0)


# ---------------------------------------------------------------- 台账写入


def test_append_ledger_requires_conclusion(loop_mod, tmp_path):
    entry = {
        "exp_id": "e1",
        "run_id": "r1",
        "hypothesis": "h",
        "change_type": "feature",
        "verdict": "BLOCK",
        "conclusion": "",
    }
    with pytest.raises(ValueError):
        loop_mod.append_ledger(tmp_path / "l.jsonl", entry)


def test_append_ledger_rejects_unknown_change_type(loop_mod, tmp_path):
    entry = {
        "exp_id": "e1",
        "run_id": "r1",
        "hypothesis": "h",
        "change_type": "magic",
        "verdict": "BLOCK",
        "conclusion": "negative",
    }
    with pytest.raises(ValueError):
        loop_mod.append_ledger(tmp_path / "l.jsonl", entry)


def test_append_ledger_is_append_only(loop_mod, tmp_path):
    path = tmp_path / "l.jsonl"
    base = {
        "exp_id": "e1",
        "run_id": "r1",
        "hypothesis": "h",
        "change_type": "feature",
        "verdict": "BLOCK",
        "conclusion": "negative",
    }
    loop_mod.append_ledger(path, base)
    loop_mod.append_ledger(path, {**base, "exp_id": "e2"})
    assert [line["exp_id"] for line in _ledger_lines(path)] == ["e1", "e2"]


def test_record_negative_only_for_negative(loop_mod):
    index = {"version": 1, "entries": []}
    positive = {
        "exp_id": "e1",
        "run_id": "r1",
        "hypothesis": "h",
        "change_type": "feature",
        "verdict": "PASS",
        "conclusion": "positive",
    }
    assert loop_mod.record_negative(index, positive) is False
    assert index["entries"] == []


# ---------------------------------------------------------------- 端到端闭环


def test_close_loop_pass_registers_candidate(loop_mod, registry_mod, tmp_path):
    paths = _paths(tmp_path)
    result = loop_mod.close_loop(_bundle(), registry_module=registry_mod, **paths)

    assert result["admission"]["verdict"] == "PASS"
    assert result["registered"] is True
    lines = _ledger_lines(paths["ledger_path"])
    assert len(lines) == 1 and lines[0]["conclusion"] == "positive"

    registry = json.loads(paths["registry_path"].read_text(encoding="utf-8"))
    assert registry["models"]["29-event-M2"]["promotion_state"] == "candidate"
    assert registry["aliases"]["champion"] is None  # 64 不越权晋升


def test_close_loop_block_writes_negative_index(loop_mod, registry_mod, tmp_path):
    paths = _paths(tmp_path)
    result = loop_mod.close_loop(_bundle(candidate=0.199), registry_module=registry_mod, **paths)

    assert result["admission"]["verdict"] == "BLOCK"
    assert result["registered"] is False
    index = json.loads(paths["negative_path"].read_text(encoding="utf-8"))
    assert len(index["entries"]) == 1


def test_close_loop_blocks_repeat_experiment(loop_mod, registry_mod, tmp_path):
    paths = _paths(tmp_path)
    loop_mod.close_loop(_bundle(candidate=0.199), registry_module=registry_mod, **paths)

    repeat = loop_mod.close_loop(
        _bundle(exp_id="exp-2", run_id="run-2"), registry_module=registry_mod, **paths
    )
    assert repeat["blocked"] is True
    assert repeat["stage"] == "precheck"
    assert len(_ledger_lines(paths["ledger_path"])) == 1


def test_close_loop_does_not_register_when_gate_blocks(loop_mod, registry_mod, tmp_path):
    paths = _paths(tmp_path)
    result = loop_mod.close_loop(
        _bundle(gate_verdict="BLOCK"), registry_module=registry_mod, **paths
    )
    assert result["admission"]["verdict"] == "PASS"
    assert result["registered"] is False
    assert "gate=BLOCK" in _ledger_lines(paths["ledger_path"])[0]["reusable_note"]


def test_close_loop_dry_run_writes_nothing(loop_mod, registry_mod, tmp_path):
    paths = _paths(tmp_path)
    result = loop_mod.close_loop(_bundle(), registry_module=registry_mod, dry_run=True, **paths)
    assert result["wrote"] is False
    assert not paths["ledger_path"].exists()
    assert not paths["registry_path"].exists()


def test_close_loop_validates_bundle(loop_mod, registry_mod, tmp_path):
    with pytest.raises(ValueError):
        loop_mod.close_loop({"exp_id": "x"}, registry_module=registry_mod, **_paths(tmp_path))
