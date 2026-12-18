# -*- coding: utf-8 -*-
"""G3 晋级闸门节点（G0→G4 状态机的 DreamOS 执行图入口）。

不直接 import 45 评测系统（B-001 跨域禁令），而是以子进程调用：

    python -m api.cli promotion advance|rollback ...

退出码即裁决（与 45 SPEC §13.4 一致）：

* 0 advanced / rolled_back → SUCCESS，并把新 state 写回 ``state.extra``；
* 2 blocked(reject)        → FAILED + ``hard_gate_blocked=True``，执行图必须停机；
* 2 blocked(human)         → PARKED/waiting_for_human（G2 起须人确认，D4）；
* 3 证据不足               → PARKED/async_tool，补齐证据后可从本节点续跑；
* 4 跳级/状态非法/IO 错误   → FAILED（执行错误，不可绕过）。

状态/证据通过 ``State.extra["promotion"]`` 或 ``state.intent["promotion"]`` 传入；
路径参数（state_path/evidence_path/out_path）由编排层给定，本节点不猜生产路径。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

from dreamos.registry.base import BaseNode
from dreamos.shared.state import NodeResult, NodeStatus, State

EVAL_DOMAIN = Path(__file__).resolve().parents[5] / "45-评测系统"
"""nodes/ → trading → capabilities → dreamos → 1-ARCHITECTURE → 仓库根。"""

EXIT_PASS = 0
EXIT_BLOCK = 2
EXIT_INCONCLUSIVE = 3
EXIT_ERROR = 4

LEVELS = ("G0", "G1", "G2", "G3", "G4")

Runner = Callable[[list[str], Path], Tuple[int, dict]]


def _default_runner(argv: list[str], cwd: Path) -> Tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, *argv],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    text = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    try:
        payload = json.loads(text.splitlines()[-1]) if text else {}
    except (json.JSONDecodeError, IndexError):
        payload = {"error": text[-2000:] or "evalctl 无输出"}
    return proc.returncode, payload


def _promotion_config(state: State) -> dict[str, Any]:
    extra = state.extra if isinstance(state.extra, dict) else {}
    intent = state.intent if isinstance(state.intent, dict) else {}
    raw = extra.get("promotion")
    if raw is None:
        raw = intent.get("promotion")
    return dict(raw) if isinstance(raw, dict) else {}


def _build_argv(cfg: dict[str, Any]) -> list[str]:
    action = cfg.get("action", "advance")
    if action not in ("advance", "rollback"):
        raise ValueError(f"promotion.action 只能是 advance/rollback，收到 {action!r}")

    argv = ["-m", "api.cli", "promotion", action]
    if cfg.get("state_path"):
        argv += ["--state", str(cfg["state_path"])]
    elif action == "advance" and cfg.get("proposal_id"):
        argv += ["--proposal-id", str(cfg["proposal_id"])]

    if action == "advance":
        target = cfg.get("target")
        if target not in LEVELS:
            raise ValueError(f"promotion.target 必须是 {LEVELS} 之一，收到 {target!r}")
        argv += ["--target", str(target)]
        if cfg.get("evidence_path"):
            argv += ["--evidence", str(cfg["evidence_path"])]
    else:
        if not cfg.get("reason"):
            raise ValueError("rollback 必须提供 promotion.reason")
        argv += ["--reason", str(cfg["reason"])]
        if cfg.get("to"):
            if cfg["to"] not in LEVELS:
                raise ValueError(f"promotion.to 必须是 {LEVELS} 之一，收到 {cfg['to']!r}")
            argv += ["--to", str(cfg["to"])]

    if cfg.get("confirmed_by"):
        argv += ["--confirmed-by", str(cfg["confirmed_by"])]
    if cfg.get("out_path"):
        argv += ["--out", str(cfg["out_path"])]
    return argv


def promotion_gate(state: State, runner: Optional[Runner] = None) -> NodeResult:
    """函数式入口（nodes.yaml handler）；``runner`` 仅供测试注入。"""
    run = runner or _default_runner
    cfg = _promotion_config(state)
    try:
        argv = _build_argv(cfg)
    except (TypeError, ValueError) as exc:
        return NodeResult(
            node_id="G3_promotion_gate",
            status=NodeStatus.FAILED,
            error_code="DATA_001",
            direction="HOLD",
            error=str(exc),
            outputs={"hard_gate_blocked": True, "exit_code": EXIT_ERROR},
        )

    try:
        rc, payload = run(argv, EVAL_DOMAIN)
    except (OSError, subprocess.SubprocessError) as exc:
        return NodeResult(
            node_id="G3_promotion_gate",
            status=NodeStatus.FAILED,
            error_code="EXEC_002",
            direction="HOLD",
            error=f"evalctl 调用失败: {exc}",
            outputs={"hard_gate_blocked": True, "exit_code": EXIT_ERROR},
        )

    next_state = payload.get("state") if isinstance(payload, dict) else None
    outputs = {
        "exit_code": rc,
        "verdict": payload.get("verdict") if isinstance(payload, dict) else None,
        "reasons": payload.get("reasons", []) if isinstance(payload, dict) else [],
        "blocking_class": (payload.get("blocking_class") if isinstance(payload, dict) else None),
        "level": (next_state or {}).get("level") if isinstance(next_state, dict) else None,
        "hard_gate_blocked": rc != EXIT_PASS,
        "evalctl": "promotion " + str(cfg.get("action", "advance")),
    }
    if isinstance(next_state, dict) and next_state:
        if not isinstance(state.extra, dict):
            state.extra = {}
        state.extra["promotion_state"] = next_state

    if rc == EXIT_PASS:
        return NodeResult(
            node_id="G3_promotion_gate",
            status=NodeStatus.SUCCESS,
            confidence=1.0,
            direction="HOLD",
            outputs=outputs,
        )

    reasons = outputs["reasons"] or [payload.get("error", "evalctl 未通过")]
    message = "; ".join(str(r) for r in reasons)

    if rc == EXIT_BLOCK and outputs["blocking_class"] == "reject":
        if "human_confirmation_required" in reasons:
            return NodeResult(
                node_id="G3_promotion_gate",
                status=NodeStatus.PARKED,
                parked_reason="waiting_for_human",
                confidence=0.0,
                direction="HOLD",
                error=message,
                outputs=outputs,
                suggestions=["由授权主体提供 confirmed_by 后从本节点续跑"],
            )
        return NodeResult(
            node_id="G3_promotion_gate",
            status=NodeStatus.FAILED,
            # DATA_001 不在 NodeRunner 可重试集合内：policy reject 重试无意义，
            # 避免同一拒绝结论重复调用 evalctl 三次。
            error_code="DATA_001",
            confidence=0.0,
            direction="HOLD",
            error=message,
            outputs=outputs,
        )

    if rc == EXIT_INCONCLUSIVE:
        return NodeResult(
            node_id="G3_promotion_gate",
            status=NodeStatus.PARKED,
            parked_reason="async_tool",
            confidence=0.0,
            direction="HOLD",
            error=message,
            outputs=outputs,
            suggestions=["补齐门禁证据后从本节点续跑（rc=3 不是放行）"],
        )

    return NodeResult(
        node_id="G3_promotion_gate",
        status=NodeStatus.FAILED,
        error_code="DATA_001",
        confidence=0.0,
        direction="HOLD",
        error=message,
        outputs=outputs,
    )


class G3PromotionGateNode(BaseNode):
    """类形式节点，便于注册表/能力推断与直接实例化。"""

    node_id = "G3_promotion_gate"
    name = "G0→G4 晋级闸门"
    description = (
        "调用 45 evalctl promotion：不可跳级、G2 起人确认、证据不足不放行；"
        "reject/跳级失败即停机，人确认/补证据为 parked"
    )
    chain = "G"
    tags = ["governance", "promotion", "hard-gate", "human-in-the-loop"]
    estimated_tokens = 0
    estimated_latency_ms = 1500

    def execute_core(self, state: State) -> NodeResult:
        runner = self.config.get("runner") if isinstance(self.config, dict) else None
        return promotion_gate(state, runner=runner)
