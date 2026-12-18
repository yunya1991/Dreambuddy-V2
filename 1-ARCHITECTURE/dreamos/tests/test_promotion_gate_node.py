# -*- coding: utf-8 -*-
"""G3_promotion_gate 节点：调用 45 evalctl，阻断时执行图不得继续。

跨域约束（B-001/B-003）：本节点不 import 45 的 core/api，而是以子进程调用
`python -m api.cli promotion ...`，只消费退出码与 JSON 契约。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dreamos.capabilities.trading.nodes.g3_promotion_gate import promotion_gate
from dreamos.core.compute.graph_executor import GraphExecutor
from dreamos.shared.state import NodeResult, NodeStatus, new_state


def _state(promotion: dict):
    state = new_state("cycle-promo")
    state.extra["promotion"] = promotion
    return state


def _fake_runner(rc: int, payload: dict, calls: list | None = None):
    def run(argv, cwd):
        if calls is not None:
            calls.append((argv, cwd))
        return rc, payload

    return run


def _advanced_payload(level: str = "G1") -> dict:
    return {
        "verdict": "advanced",
        "blocking_class": None,
        "reasons": [],
        "state": {"level": level, "history": []},
    }


def test_advance_success_returns_success_and_records_state():
    calls = []
    state = _state(
        {
            "action": "advance",
            "proposal_id": "P-1",
            "target": "G1",
            "evidence": {"proposal": "pass", "sandbox_fidelity": "pass"},
            "confirmed_by": None,
        }
    )

    result = promotion_gate(state, runner=_fake_runner(0, _advanced_payload(), calls))

    assert result.status == NodeStatus.SUCCESS
    assert result.outputs["level"] == "G1"
    assert result.outputs["exit_code"] == 0
    assert state.extra["promotion_state"]["level"] == "G1"
    argv, cwd = calls[0]
    assert argv[:4] == ["-m", "api.cli", "promotion", "advance"] or argv[:3] == [
        "-m",
        "api.cli",
        "promotion",
    ]
    assert "advance" in argv
    assert "--target" in argv and "G1" in argv
    assert Path(cwd).name == "45-评测系统"


def test_missing_confirmation_parks_for_human():
    payload = {
        "verdict": "blocked",
        "blocking_class": "reject",
        "reasons": ["human_confirmation_required"],
        "state": {"level": "G1"},
    }
    result = promotion_gate(
        _state({"target": "G2", "state": {"level": "G1"}}),
        runner=_fake_runner(2, payload),
    )

    assert result.status == NodeStatus.PARKED
    assert result.parked_reason == "waiting_for_human"
    assert result.outputs["hard_gate_blocked"] is True


def test_insufficient_evidence_parks_for_async_evidence():
    payload = {
        "verdict": "blocked",
        "blocking_class": "insufficient-evidence",
        "reasons": ["evidence_missing:consistency"],
        "state": {"level": "G2"},
    }
    result = promotion_gate(_state({"target": "G3"}), runner=_fake_runner(3, payload))

    assert result.status == NodeStatus.PARKED
    assert result.parked_reason == "async_tool"
    assert result.outputs["hard_gate_blocked"] is True


def test_rejected_evidence_fails_closed():
    payload = {
        "verdict": "blocked",
        "blocking_class": "reject",
        "reasons": ["evidence_reject:value_gate"],
        "state": {"level": "G1"},
    }
    result = promotion_gate(_state({"target": "G2"}), runner=_fake_runner(2, payload))

    assert result.status == NodeStatus.FAILED
    assert result.outputs["hard_gate_blocked"] is True
    assert result.direction == "HOLD"
    assert "evidence_reject:value_gate" in result.error


def test_skip_level_is_execution_error():
    result = promotion_gate(
        _state({"target": "G9"}),
        runner=_fake_runner(4, {"error": "目标等级非法"}),
    )
    assert result.status == NodeStatus.FAILED
    assert result.outputs["exit_code"] == 4
    assert result.outputs["hard_gate_blocked"] is True


def test_missing_target_fails_before_subprocess():
    calls = []
    result = promotion_gate(_state({}), runner=_fake_runner(0, {}, calls))
    assert result.status == NodeStatus.FAILED
    assert result.error_code == "DATA_001"
    assert calls == []


def test_rollback_command():
    calls = []
    result = promotion_gate(
        _state(
            {
                "action": "rollback",
                "state_path": "/tmp/state.json",
                "reason": "实盘偏离",
                "to": "G1",
            }
        ),
        runner=_fake_runner(0, {"verdict": "rolled_back", "state": {"level": "G1"}}, calls),
    )
    assert result.status == NodeStatus.SUCCESS
    assert "rollback" in calls[0][0]
    assert "--reason" in calls[0][0]


def test_real_evalctl_end_to_end(tmp_path: Path):
    """真实子进程：G0→G1 成功；跳级 G0→G2 被拒 rc=4。"""
    evidence = tmp_path / "evidence.json"
    evidence.write_text(
        json.dumps({"proposal": "pass", "sandbox_fidelity": "pass"}), encoding="utf-8"
    )
    state_path = tmp_path / "state.json"

    ok = promotion_gate(
        _state(
            {
                "proposal_id": "P-E2E",
                "target": "G1",
                "evidence_path": str(evidence),
                "out_path": str(state_path),
            }
        )
    )
    assert ok.status == NodeStatus.SUCCESS, ok.error
    assert json.loads(state_path.read_text(encoding="utf-8"))["level"] == "G1"

    skipped = promotion_gate(
        _state({"state_path": str(state_path), "target": "G3", "confirmed_by": "alice"})
    )
    # G1→G3 属跳级（下一级 G2），CLI rc=4
    assert skipped.status == NodeStatus.FAILED
    assert skipped.outputs["exit_code"] == 4


class _StubNode:
    def __init__(self, node_id: str, result: NodeResult):
        self.node_id = node_id
        self.name = node_id
        self.chain = "G"
        self.required_tokens = 0
        self._result = result
        self.calls = 0

    def execute(self, state):
        self.calls += 1
        return self._result

    def validate(self, state):
        return None


class _Graph:
    def __init__(self, nodes):
        self.nodes = list(nodes)
        self.ids = [n.node_id for n in nodes]

    def get_entry(self):
        return self.nodes[0]

    def get_next(self, current_id, state):
        i = self.ids.index(current_id)
        return self.nodes[i + 1] if i + 1 < len(self.nodes) else None

    def topological_order(self):
        return list(self.ids)

    def all_nodes(self):
        return list(self.nodes)

    def get_node(self, node_id):
        return next((n for n in self.nodes if n.node_id == node_id), None)


def test_executor_stops_graph_on_hard_gate_failure():
    gate = _StubNode(
        "G3_promotion_gate",
        NodeResult(
            node_id="G3_promotion_gate",
            status=NodeStatus.FAILED,
            error="evidence_reject:value_gate",
            outputs={"hard_gate_blocked": True, "exit_code": 2},
        ),
    )
    downstream = _StubNode("A5_execution", NodeResult(node_id="A5_execution"))
    graph = _Graph([gate, downstream])

    report = GraphExecutor(enable_reflect=True, enable_checkpoint=False).execute(
        graph, new_state("cycle-stop")
    )

    assert report.stop_reason == "error"
    assert downstream.calls == 0
    assert report.stop_detail["hard_gate"] == "G3_promotion_gate"
    assert report.stop_contract()["resumable"] is False


def test_nodes_yaml_registers_promotion_node():
    yaml = pytest.importorskip("yaml")
    path = Path(__file__).resolve().parents[1] / "config" / "nodes.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    entry = next(n for n in config["nodes"] if n["node_id"] == "G3_promotion_gate")
    assert entry["chain"] == "G"
    assert entry["handler"].endswith("promotion_gate")


def test_planner_builds_evolution_promotion_chain():
    from dreamos.core.arrange.graph_planner import GraphPlanner
    from dreamos.registry.node_registry import NodeRegistry

    registry = NodeRegistry()
    registry.register(_PlannerNode("G3_promotion_gate"))
    planner = GraphPlanner(registry=registry)

    plan = planner.plan_from_intent(
        intent_type="EVOLUTION_PROMOTION",
        recommended_chain="EVOLUTION_PROMOTION",
        confidence=1.0,
    )

    assert [m.node_id for m in plan.selected_nodes] == ["G3_promotion_gate"]
    graph = planner.build_graph(plan)
    assert graph.topological_order() == ["G3_promotion_gate"]


class _PlannerNode:
    def __init__(self, node_id: str):
        self.node_id = node_id
        self.name = node_id
        self.chain = "G"
        self.tags = []
        self.estimated_tokens = 0
        self.estimated_latency_ms = 1
        self.is_required = True

    def execute(self, state):  # pragma: no cover - 仅构图
        return NodeResult(node_id=self.node_id, status=NodeStatus.SUCCESS)

    def validate(self, state):
        return None
