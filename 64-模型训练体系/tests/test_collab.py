"""多智能体协作产物契约测试（SPEC §16.3 / §17.6）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

BASE = Path(__file__).resolve().parents[1]
CONTRACTS = BASE / "contracts"
EXAMPLES = CONTRACTS / "examples"

SCHEMAS = [
    ("training_proposal", "training_proposal.v1.json"),
    ("sandbox_run", "sandbox_run.v1.json"),
    ("verdict", "verdict.v1.json"),
    ("critique", "critique.v1.json"),
    ("research_program", "research_program.v1.json"),
]


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _example(name: str) -> dict:
    return _load(EXAMPLES / f"{name}.example.json")


def _validate(schema_name: str, payload: dict) -> None:
    Draft202012Validator(_load(CONTRACTS / schema_name)).validate(payload)


def _proposal() -> dict:
    return _example("training_proposal")


def _verdict() -> dict:
    return _example("verdict")


def _program() -> dict:
    return _example("research_program")


# ---------------------------------------------------------------- Schema 落地


@pytest.mark.parametrize("name,filename", SCHEMAS)
def test_schema_is_draft2020_and_example_validates(name, filename):
    schema = _load(CONTRACTS / filename)
    assert schema["$schema"].endswith("2020-12/schema")
    assert schema["type"] == "object"
    assert schema["$id"]
    _validate(filename, _example(name))


def test_proposal_requires_preregistration_fields():
    broken = copy.deepcopy(_proposal())
    broken["pre_registered"] = False
    with pytest.raises(ValidationError):
        _validate("training_proposal.v1.json", broken)

    no_falsify = copy.deepcopy(_proposal())
    no_falsify["falsify_condition"] = ""
    with pytest.raises(ValidationError):
        _validate("training_proposal.v1.json", no_falsify)


def test_verdict_requires_n_trials():
    broken = copy.deepcopy(_verdict())
    broken.pop("n_trials")
    with pytest.raises(ValidationError):
        _validate("verdict.v1.json", broken)


def test_program_objective_must_be_judgeable():
    broken = copy.deepcopy(_program())
    broken["objective"].pop("target")
    with pytest.raises(ValidationError):
        _validate("research_program.v1.json", broken)


# ---------------------------------------------------------------- 语义校验


def test_validate_proposal_ok(collab_mod):
    collab_mod.validate_proposal(_proposal())


def test_validate_proposal_rejects_unregistered(collab_mod):
    broken = _proposal()
    broken["pre_registered"] = False
    with pytest.raises(ValueError, match="预注册"):
        collab_mod.validate_proposal(broken)


def test_validate_proposal_rejects_blank_falsify(collab_mod):
    broken = _proposal()
    broken["falsify_condition"] = "  "
    with pytest.raises(ValueError):
        collab_mod.validate_proposal(broken)


def test_prereg_guard_blocks_mutation(collab_mod):
    original = _proposal()
    updated = copy.deepcopy(original)
    updated["falsify_condition"] = "跑完再改成另一个条件"
    with pytest.raises(ValueError, match="禁止修改"):
        collab_mod.prereg_guard(original, updated)

    same = copy.deepcopy(original)
    collab_mod.prereg_guard(original, same)


def test_validate_sandbox_run(collab_mod):
    collab_mod.validate_sandbox_run(_example("sandbox_run"))
    broken = _example("sandbox_run")
    broken["duration_min"] = -1
    with pytest.raises(ValueError):
        collab_mod.validate_sandbox_run(broken)


def test_validate_verdict_rules(collab_mod):
    collab_mod.validate_verdict(_verdict())

    zero_trials = _verdict()
    zero_trials["n_trials"] = 0
    with pytest.raises(ValueError, match="n_trials"):
        collab_mod.validate_verdict(zero_trials)

    bad_win = _verdict()
    bad_win["paired_win_rate"] = 1.2
    with pytest.raises(ValueError):
        collab_mod.validate_verdict(bad_win)

    bad_conclusion = _verdict()
    bad_conclusion["conclusion"] = "maybe"
    with pytest.raises(ValueError):
        collab_mod.validate_verdict(bad_conclusion)


def test_validate_critique(collab_mod):
    collab_mod.validate_critique(_example("critique"))
    broken = _example("critique")
    broken["concerns"][0]["severity"] = "critical"
    with pytest.raises(ValueError):
        collab_mod.validate_critique(broken)


def test_validate_program_and_unjudgeable_objective(collab_mod):
    collab_mod.validate_program(_program())

    vague = _program()
    vague["objective"]["metric"] = ""
    with pytest.raises(ValueError, match="可判定"):
        collab_mod.validate_program(vague)

    no_level = _program()
    no_level["level"] = "L3"
    with pytest.raises(ValueError):
        collab_mod.validate_program(no_level)


# ---------------------------------------------------------------- 台账只增


def test_proposal_ledger_appends_and_requires_reject_reason(collab_mod, tmp_path):
    path = tmp_path / "proposal_ledger.jsonl"
    collab_mod.append_proposal_ledger(
        path, {"proposal_id": "p1", "domain": "29", "status": "accepted"}
    )
    collab_mod.append_proposal_ledger(
        path,
        {"proposal_id": "p2", "domain": "29", "status": "rejected", "reject_reason": "与 p1 重复"},
    )
    rows = collab_mod.read_jsonl(path)
    assert [row["proposal_id"] for row in rows] == ["p1", "p2"]
    assert rows[1]["reject_reason"]

    with pytest.raises(ValueError, match="reject_reason"):
        collab_mod.append_proposal_ledger(
            path, {"proposal_id": "p3", "domain": "29", "status": "rejected"}
        )


def test_program_ledger_validates_before_write(collab_mod, tmp_path):
    path = tmp_path / "program_ledger.jsonl"
    collab_mod.append_program_ledger(path, _program())
    assert collab_mod.read_jsonl(path)[0]["program_id"] == _program()["program_id"]

    broken = _program()
    broken.pop("exit_criteria")
    with pytest.raises(ValueError):
        collab_mod.append_program_ledger(path, broken)
    assert len(collab_mod.read_jsonl(path)) == 1
