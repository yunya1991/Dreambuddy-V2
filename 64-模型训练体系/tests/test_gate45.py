"""45 门禁通道测试（全部离线，用注入 runner 模拟 45 CLI）。"""

from __future__ import annotations

import json

import pytest


class _Proc:
    def __init__(self, returncode: int, stdout: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def _payload(**overrides):
    data = {
        "eval_id": "e1",
        "verdict": "PASS",
        "score": 0.62,
        "n": 120,
        "block_reasons": [],
        "spec_hash": "abc",
    }
    data.update(overrides)
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------- 解析与映射


def test_parse_takes_last_json_line(gate45_mod):
    stdout = "banner line\n" + _payload(verdict="BLOCK") + "\n"
    assert gate45_mod.parse_gate_output(stdout)["verdict"] == "BLOCK"


def test_parse_returns_error_when_garbage(gate45_mod):
    assert "error" in gate45_mod.parse_gate_output("not json at all\n")


@pytest.mark.parametrize(
    ("code", "expected"),
    [(0, "PASS"), (2, "BLOCK"), (3, "INCONCLUSIVE"), (4, "ERROR")],
)
def test_exit_code_is_authority(gate45_mod, code, expected):
    verdict, conflict = gate45_mod.resolve_verdict(code, {})
    assert verdict == expected
    assert conflict is None or expected == "ERROR"


def test_conflict_between_exit_and_verdict_fails_closed(gate45_mod):
    verdict, conflict = gate45_mod.resolve_verdict(0, {"verdict": "BLOCK"})
    assert verdict == "ERROR"
    assert "冲突" in conflict


def test_unknown_exit_code_is_error(gate45_mod):
    verdict, conflict = gate45_mod.resolve_verdict(99, {})
    assert verdict == "ERROR" and "未知退出码" in conflict


def test_error_exit_surfaces_payload_error(gate45_mod):
    verdict, conflict = gate45_mod.resolve_verdict(4, {"error": "未知 eval_id"})
    assert verdict == "ERROR" and conflict == "未知 eval_id"


# ---------------------------------------------------------------- 调用


def test_run_gate_maps_verdict(gate45_mod, tmp_path):
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        return _Proc(0, _payload())

    result = gate45_mod.run_gate("eval-1", repo_root=tmp_path, runner=runner)
    assert result["verdict"] == "PASS"
    assert calls[0][-2:] == ["--eval-id", "eval-1"]


def test_run_gate_wait_adds_flags(gate45_mod, tmp_path):
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        return _Proc(3, _payload(verdict="INCONCLUSIVE"))

    result = gate45_mod.run_gate("eval-2", repo_root=tmp_path, runner=runner, wait=True, timeout=30)
    argv = calls[0]
    assert "--wait" in argv and argv[argv.index("--timeout") + 1] == "30"
    assert result["verdict"] == "INCONCLUSIVE"


def test_run_gate_rejects_blank_eval_id(gate45_mod):
    with pytest.raises(ValueError):
        gate45_mod.run_gate("", repo_root="/tmp", runner=lambda *a, **k: _Proc(0, ""))


# ---------------------------------------------------------------- 与闭环集成


def _bundle(**overrides):
    base = {
        "exp_id": "exp-g",
        "run_id": "run-g",
        "hypothesis": "门禁链路验证假设",
        "change_type": "feature",
        "domain": "29",
        "tier": 1,
        "model_id": "29-gate-test",
        "manifest_path": "m.json",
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
        "ledger_path": tmp_path / "ledger.jsonl",
        "registry_path": tmp_path / "registry.json",
        "negative_path": tmp_path / "negative.json",
    }


def test_loop_uses_gate45_and_skips_registration_on_block(
    loop_mod, registry_mod, gate45_mod, tmp_path
):
    def runner(argv, **kwargs):
        return _Proc(2, _payload(verdict="BLOCK"))

    result = loop_mod.close_loop(
        _bundle(),
        registry_module=registry_mod,
        gate_eval_id="eval-blk",
        gate_module=gate45_mod,
        gate_runner=runner,
        **_paths(tmp_path),
    )
    assert result["registered"] is False
    assert result["gate_verdict"] == "BLOCK"
    entry = json.loads(_paths(tmp_path)["ledger_path"].read_text(encoding="utf-8").splitlines()[0])
    assert entry["gate_verdict"] == "BLOCK"


def test_loop_registers_when_gate_passes(loop_mod, registry_mod, gate45_mod, tmp_path):
    def runner(argv, **kwargs):
        return _Proc(0, _payload())

    result = loop_mod.close_loop(
        _bundle(),
        registry_module=registry_mod,
        gate_eval_id="eval-ok",
        gate_module=gate45_mod,
        gate_runner=runner,
        **_paths(tmp_path),
    )
    assert result["registered"] is True
    assert result["gate_verdict"] == "PASS"


def test_loop_fail_closed_when_gate_errors(loop_mod, registry_mod, gate45_mod, tmp_path):
    def runner(argv, **kwargs):
        return _Proc(4, json.dumps({"error": "未知 eval_id"}))

    result = loop_mod.close_loop(
        _bundle(),
        registry_module=registry_mod,
        gate_eval_id="eval-missing",
        gate_module=gate45_mod,
        gate_runner=runner,
        **_paths(tmp_path),
    )
    assert result["registered"] is False
    assert result["gate_verdict"] == "ERROR"
