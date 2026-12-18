# -*- coding: utf-8 -*-
"""G0→G4 晋级状态机：不可跳级 / G2 起人确认 / 证据 fail-closed / 回退。"""

from __future__ import annotations

import copy
import io
import json
from pathlib import Path

import pytest
from api.cli import EXIT_BLOCK, EXIT_ERROR, EXIT_INCONCLUSIVE, EXIT_PASS, main
from core.promotion_state import (
    LEVELS,
    PromotionError,
    advance,
    new_state,
    rollback,
)
from storage.repo import InMemoryRepo


def _evidence(**over) -> dict:
    base = {"proposal": "pass", "sandbox_fidelity": "pass"}
    base.update(over)
    return base


def _at(level: str) -> dict:
    """构造正处于 level 的状态。"""
    state = new_state("P-1")
    while state["level"] != level:
        idx = LEVELS.index(state["level"])
        target = LEVELS[idx + 1]
        result = advance(
            state,
            target,
            evidence=_evidence(value_gate="pass", consistency="pass"),
            confirmed_by="alice",
        )
        assert result["verdict"] == "advanced", result["reasons"]
        state = result["state"]
    return state


def test_levels_are_ladder():
    assert LEVELS == ("G0", "G1", "G2", "G3", "G4")


def test_new_state_starts_at_g0():
    state = new_state("P-1")
    assert state["level"] == "G0"
    assert state["proposal_id"] == "P-1"
    assert state["history"][0]["action"] == "init"


def test_new_state_requires_proposal_id():
    with pytest.raises(PromotionError):
        new_state("  ")


def test_g0_to_g1_needs_proposal_and_sandbox_evidence():
    state = new_state("P-1")
    result = advance(state, "G1", evidence={})
    assert result["verdict"] == "blocked"
    assert result["blocking_class"] == "insufficient-evidence"
    assert "evidence_missing:proposal" in result["reasons"]
    assert "evidence_missing:sandbox_fidelity" in result["reasons"]
    assert result["state"]["level"] == "G0"


def test_g0_to_g1_advances_with_passing_evidence():
    result = advance(new_state("P-1"), "G1", evidence=_evidence(), now=None)
    assert result["verdict"] == "advanced"
    assert result["reasons"] == []
    assert result["state"]["level"] == "G1"
    assert result["state"]["history"][-1]["action"] == "advance"
    assert result["state"]["history"][-1]["from"] == "G0"
    assert result["state"]["history"][-1]["to"] == "G1"


def test_skip_level_is_rejected():
    with pytest.raises(PromotionError):
        advance(new_state("P-1"), "G2", evidence=_evidence(value_gate="pass"), confirmed_by="a")


def test_backward_target_is_rejected():
    state = _at("G1")
    with pytest.raises(PromotionError):
        advance(state, "G0", evidence=_evidence())


def test_unknown_target_is_rejected():
    with pytest.raises(PromotionError):
        advance(new_state("P-1"), "G9", evidence=_evidence())


def test_g1_to_g2_requires_human_confirmation():
    state = _at("G1")
    result = advance(state, "G2", evidence=_evidence(value_gate="pass"))
    assert result["verdict"] == "blocked"
    assert result["blocking_class"] == "reject"
    assert "human_confirmation_required" in result["reasons"]
    assert result["state"]["level"] == "G1"


def test_g1_to_g2_advances_with_confirmation():
    result = advance(_at("G1"), "G2", evidence=_evidence(value_gate="pass"), confirmed_by="alice")
    assert result["verdict"] == "advanced"
    assert result["state"]["level"] == "G2"
    assert result["state"]["history"][-1]["confirmed_by"] == "alice"


def test_rejected_evidence_blocks_as_reject():
    result = advance(
        _at("G1"),
        "G2",
        evidence=_evidence(value_gate="reject"),
        confirmed_by="alice",
    )
    assert result["verdict"] == "blocked"
    assert result["blocking_class"] == "reject"
    assert "evidence_reject:value_gate" in result["reasons"]
    assert result["state"]["level"] == "G1"


def test_insufficient_evidence_blocks_as_inconclusive():
    result = advance(
        _at("G1"),
        "G2",
        evidence=_evidence(value_gate="insufficient-evidence"),
        confirmed_by="alice",
    )
    assert result["verdict"] == "blocked"
    assert result["blocking_class"] == "insufficient-evidence"
    assert "evidence_insufficient:value_gate" in result["reasons"]


def test_malformed_evidence_blocks_as_inconclusive():
    result = advance(new_state("P-1"), "G1", evidence={"proposal": "maybe", "sandbox_fidelity": 1})
    assert result["verdict"] == "blocked"
    assert result["blocking_class"] == "insufficient-evidence"
    assert "evidence_malformed:proposal" in result["reasons"]


def test_evidence_must_be_object():
    with pytest.raises(PromotionError):
        advance(new_state("P-1"), "G1", evidence=["pass"])


def test_full_ladder_g0_to_g4():
    state = new_state("P-1")
    for target in ("G1", "G2", "G3", "G4"):
        result = advance(
            state,
            target,
            evidence=_evidence(value_gate="pass", consistency="pass"),
            confirmed_by="alice",
        )
        assert result["verdict"] == "advanced", result["reasons"]
        state = result["state"]
    assert state["level"] == "G4"
    assert len(state["history"]) == 5


def test_state_not_mutated_on_block_or_advance():
    state = _at("G1")
    snapshot = copy.deepcopy(state)
    advance(state, "G2", evidence=_evidence(value_gate="pass"))
    advance(state, "G2", evidence=_evidence(value_gate="pass"), confirmed_by="alice")
    assert state == snapshot


def test_invalid_state_raises():
    with pytest.raises(PromotionError):
        advance({"version": "bogus", "proposal_id": "P", "level": "G0", "history": []}, "G1")


def test_rollback_steps_down_one_level():
    state = _at("G3")
    result = rollback(state, "实盘偏离回测 3 倍")
    assert result["verdict"] == "rolled_back"
    assert result["state"]["level"] == "G2"
    assert result["state"]["history"][-1]["action"] == "rollback"
    assert result["state"]["history"][-1]["reason"] == "实盘偏离回测 3 倍"


def test_rollback_to_explicit_lower_level():
    result = rollback(_at("G3"), "信号链断裂", to="G1")
    assert result["state"]["level"] == "G1"


def test_rollback_requires_reason():
    with pytest.raises(PromotionError):
        rollback(_at("G2"), "  ")


def test_rollback_cannot_target_higher_level():
    with pytest.raises(PromotionError):
        rollback(_at("G2"), "x", to="G3")


def test_rollback_at_g0_raises():
    with pytest.raises(PromotionError):
        rollback(new_state("P-1"), "x")


# ---------------------------------------------------------------- CLI


def _write(tmp_path: Path, name: str, payload: dict) -> str:
    path = tmp_path / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _run(argv: list[str]) -> int:
    return main(argv, out=io.StringIO(), repo=InMemoryRepo())


def test_cli_advance_initializes_and_writes_state(tmp_path: Path):
    evidence = _write(tmp_path, "evidence.json", _evidence())
    out_path = tmp_path / "state.json"
    code = _run(
        [
            "promotion",
            "advance",
            "--proposal-id",
            "P-1",
            "--target",
            "G1",
            "--evidence",
            evidence,
            "--out",
            str(out_path),
        ]
    )
    assert code == EXIT_PASS
    state = json.loads(out_path.read_text(encoding="utf-8"))
    assert state["level"] == "G1"


def test_cli_skip_level_returns_error(tmp_path: Path):
    evidence = _write(tmp_path, "evidence.json", _evidence(value_gate="pass"))
    code = _run(
        [
            "promotion",
            "advance",
            "--proposal-id",
            "P-1",
            "--target",
            "G2",
            "--evidence",
            evidence,
            "--confirmed-by",
            "alice",
        ]
    )
    assert code == EXIT_ERROR


def test_cli_missing_confirmation_returns_block(tmp_path: Path):
    state = _write(tmp_path, "state.json", _at("G1"))
    evidence = _write(tmp_path, "evidence.json", _evidence(value_gate="pass"))
    code = _run(
        [
            "promotion",
            "advance",
            "--state",
            state,
            "--target",
            "G2",
            "--evidence",
            evidence,
        ]
    )
    assert code == EXIT_BLOCK


def test_cli_insufficient_evidence_returns_inconclusive(tmp_path: Path):
    state = _write(tmp_path, "state.json", _at("G1"))
    code = _run(["promotion", "advance", "--state", state, "--target", "G2"])
    assert code == EXIT_INCONCLUSIVE


def test_cli_rollback_writes_state(tmp_path: Path):
    state = _write(tmp_path, "state.json", _at("G3"))
    out_path = tmp_path / "rolled.json"
    code = _run(
        [
            "promotion",
            "rollback",
            "--state",
            state,
            "--reason",
            "实盘偏离",
            "--out",
            str(out_path),
        ]
    )
    assert code == EXIT_PASS
    assert json.loads(out_path.read_text(encoding="utf-8"))["level"] == "G2"


def test_cli_bad_state_json_is_error(tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    code = _run(["promotion", "advance", "--state", str(bad), "--target", "G1"])
    assert code == EXIT_ERROR


def test_cli_missing_state_and_proposal_id_is_error():
    code = _run(["promotion", "advance", "--target", "G1"])
    assert code == EXIT_ERROR
