"""order_gate_registry — 22 统一下单前门控注册表（插件化 / 配置驱动 / 可审计 / FAIL-OPEN）。

设计目标（2026-12-02 用户确认）：
    1. 门控收口在 22，不在 50/23 内部各写一套；
    2. 通用插件契约，``sources`` / ``actions`` / ``mode`` 全部由
       ``config/order_gates.json`` 决定 —— 23 域后续启用只改配置，不改代码；
    3. 开仓门拥有 deny 否决权；平仓门默认 ``observe``（只记录不阻断）；
    4. 每次判定写 ``runtime/order_gate_audit.jsonl``，供 15 监控与后期复盘；
    5. 默认放行；插件异常 / 配置损坏 / 状态不可用一律 FAIL-OPEN；支持 kill-switch。

契约：
    ``Gate.evaluate(intent, context) -> GateVerdict | None``
        * 返回 None 表示本门对本次意图不表态（放行）；
        * ``decision="deny"`` 仅代表"本门想拒绝"，是否真正阻断由注册表按 ``mode`` 决定；
        * ``mode="observe"`` 时 deny 会被降级为 allow，并在 evidence 标记 ``would_deny``。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config" / "order_gates.json"
DEFAULT_AUDIT_PATH = BASE_DIR / "runtime" / "order_gate_audit.jsonl"
DEFAULT_STATE_DIR = BASE_DIR / "runtime"
KILL_ENV = "22_ORDER_GATE_KILL"
KILL_FILE = DEFAULT_STATE_DIR / "ORDER_GATE_KILL"

# 动作分组：开仓 / 平仓（平仓门默认 observe）。
OPEN_ACTIONS = ("open",)
CLOSE_ACTIONS = ("close", "reduce", "reduce_only", "stop_loss", "take_profit")
_KILL_VALUES = ("1", "on", "true", "yes")


@dataclass(frozen=True)
class OrderIntent:
    """门控看到的订单意图（只读快照，不依赖 gateway 的具体 signal 类型）。"""

    signal_id: str
    source: str
    action: str
    symbol: str
    direction: str
    decision_id: str = ""
    pos_side: str = ""
    ts: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_signal(cls, sig: Any) -> "OrderIntent":
        payload = getattr(sig, "payload", None)
        return cls(
            signal_id=str(getattr(sig, "signal_id", "") or ""),
            source=str(getattr(sig, "source", "") or ""),
            action=str(getattr(sig, "action", "") or "open").lower(),
            symbol=str(getattr(sig, "symbol", "") or ""),
            direction=str(getattr(sig, "direction", "") or "neutral").lower(),
            decision_id=str(getattr(sig, "decision_id", "") or ""),
            pos_side=str(getattr(sig, "pos_side", "") or "").lower(),
            ts=str(getattr(sig, "ts", "") or ""),
            payload=payload if isinstance(payload, Mapping) else {},
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "source": self.source,
            "action": self.action,
            "symbol": self.symbol,
            "direction": self.direction,
            "decision_id": self.decision_id,
            "pos_side": self.pos_side,
            "ts": self.ts,
        }


@dataclass
class GateVerdict:
    """单个门的判定结果。"""

    gate: str
    version: str
    mode: str = "enforce"  # enforce / observe（注册表按配置覆写）
    decision: str = "allow"  # allow / deny / error
    reason: str = ""
    reason_code: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    degraded: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "gate": self.gate,
            "version": self.version,
            "mode": self.mode,
            "decision": self.decision,
            "reason": self.reason,
            "reason_code": self.reason_code,
            "evidence": dict(self.evidence),
            "degraded": bool(self.degraded),
        }


@dataclass
class GateOutcome:
    """注册表对一次订单意图的汇总结论。"""

    allowed: bool
    verdicts: list[GateVerdict] = field(default_factory=list)
    denied_by: str = ""
    reason: str = ""
    reason_code: str = ""
    skipped: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": bool(self.allowed),
            "denied_by": self.denied_by,
            "reason": self.reason,
            "reason_code": self.reason_code,
            "skipped": self.skipped,
            "verdicts": [v.as_dict() for v in self.verdicts],
        }


@runtime_checkable
class OrderGate(Protocol):
    name: str
    version: str

    def evaluate(self, intent: OrderIntent, context: Mapping[str, Any]) -> GateVerdict | None: ...


def _now() -> datetime:
    return datetime.now(timezone.utc)


class OrderGateRegistry:
    """配置驱动的门控注册表。

    Args:
        gates: 内置插件列表；None 时加载 ``order_gates.default_gates()``。
        config_path: 门控配置；缺失/损坏 → 全部不启用（默认放行）。
        audit_path: 审计台账 JSONL。
        state_dir: 开仓门/平仓门心跳状态目录。
    """

    def __init__(
        self,
        gates: list[OrderGate] | None = None,
        *,
        config_path: str | Path | None = None,
        audit_path: str | Path | None = None,
        state_dir: str | Path | None = None,
    ) -> None:
        if gates is None:
            from order_gates import default_gates  # 局部导入，避免契约模块反向依赖插件

            gates = default_gates()
        self._gates: dict[str, OrderGate] = {str(g.name): g for g in gates}
        self.config_path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
        self.audit_path = Path(audit_path) if audit_path else DEFAULT_AUDIT_PATH
        self.state_dir = Path(state_dir) if state_dir else DEFAULT_STATE_DIR
        self.config = self._load_config(self.config_path)

    # ---------------------------------------------------------- 配置

    @staticmethod
    def _load_config(path: Path) -> dict[str, Any]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"enabled": False, "version": 0, "gates": {}}
        if not isinstance(payload, dict):
            return {"enabled": False, "version": 0, "gates": {}}
        payload.setdefault("enabled", True)
        payload.setdefault("version", 0)
        if not isinstance(payload.get("gates"), dict):
            payload["gates"] = {}
        return payload

    def _spec(self, name: str) -> dict[str, Any]:
        spec = (self.config.get("gates") or {}).get(name)
        return spec if isinstance(spec, dict) else {}

    @staticmethod
    def _matches(values: Any, candidate: str) -> bool:
        if not values:
            return False
        seq = values if isinstance(values, (list, tuple, set)) else [values]
        norm = {str(item).lower() for item in seq}
        return "*" in norm or str(candidate).lower() in norm

    # ---------------------------------------------------------- 主入口

    def evaluate(
        self,
        intent: OrderIntent,
        context: Mapping[str, Any] | None = None,
        *,
        now: datetime | None = None,
    ) -> GateOutcome:
        """按配置顺序执行门控；任一 enforce 门 deny 即阻断。"""
        moment = now or _now()
        ctx = dict(context or {})

        if not bool(self.config.get("enabled", False)):
            return GateOutcome(allowed=True, skipped="registry_disabled")
        if self._killed():
            outcome = GateOutcome(allowed=True, skipped="kill_switch")
            self._write_audit(intent, outcome, moment)
            return outcome

        outcome = GateOutcome(allowed=True)
        matched = False
        for name, gate in self._gates.items():
            spec = self._spec(name)
            if not bool(spec.get("enabled", False)):
                continue
            if not self._matches(spec.get("sources"), intent.source):
                continue
            if not self._matches(spec.get("actions"), intent.action):
                continue
            matched = True
            mode = str(spec.get("mode") or "enforce").lower()
            verdict = self._run_gate(gate, intent, ctx, mode)
            if verdict is None:
                continue
            outcome.verdicts.append(verdict)
            if verdict.decision == "deny" and mode != "observe":
                outcome.allowed = False
                outcome.denied_by = verdict.gate
                outcome.reason = verdict.reason or f"order_gate_denied gate={verdict.gate}"
                outcome.reason_code = verdict.reason_code or "ORDER_GATE_DENIED"
                break

        if matched:
            self._write_audit(intent, outcome, moment)
            self._write_state(intent, outcome, moment)
        return outcome

    def _run_gate(
        self,
        gate: OrderGate,
        intent: OrderIntent,
        context: Mapping[str, Any],
        mode: str,
    ) -> GateVerdict | None:
        try:
            verdict = gate.evaluate(intent, context)
        except Exception as exc:  # noqa: BLE001 — 插件异常一律放行（FAIL-OPEN）
            return GateVerdict(
                gate=str(getattr(gate, "name", "unknown")),
                version=str(getattr(gate, "version", "0")),
                mode=mode,
                decision="error",
                reason=f"gate_error:{exc}",
                reason_code="ORDER_GATE_ERROR",
                evidence={"error": str(exc)},
                degraded=True,
            )
        if verdict is None:
            return None
        verdict.gate = verdict.gate or str(getattr(gate, "name", "unknown"))
        verdict.version = verdict.version or str(getattr(gate, "version", "0"))
        verdict.mode = mode
        if mode == "observe" and verdict.decision == "deny":
            # 影子门：只记录"本来会拒绝"，不改变执行
            verdict.evidence["would_deny"] = True
            verdict.decision = "allow"
        return verdict

    # ---------------------------------------------------------- 开关

    @staticmethod
    def _killed() -> bool:
        if str(os.getenv(KILL_ENV, "")).lower() in _KILL_VALUES:
            return True
        try:
            return KILL_FILE.exists()
        except OSError:
            return False

    # ---------------------------------------------------------- 落盘

    def _write_audit(self, intent: OrderIntent, outcome: GateOutcome, moment: datetime) -> None:
        record = {
            "ts": moment.isoformat(),
            **intent.as_dict(),
            "allowed": outcome.allowed,
            "denied_by": outcome.denied_by,
            "reason": outcome.reason,
            "reason_code": outcome.reason_code,
            "skipped": outcome.skipped,
            "config_version": self.config.get("version"),
            "verdicts": [v.as_dict() for v in outcome.verdicts],
        }
        self._append_jsonl(self.audit_path, record)

    def _write_state(self, intent: OrderIntent, outcome: GateOutcome, moment: datetime) -> None:
        """分别刷新开仓门/平仓门心跳与最近判定（供 15 监控消费）。"""
        for verdict in outcome.verdicts:
            if intent.action in OPEN_ACTIONS:
                name = "order_gate_opening_state.json"
            elif intent.action in CLOSE_ACTIONS:
                name = "order_gate_closing_state.json"
            else:
                continue
            payload = {
                "updated_at": moment.isoformat(),
                "gate": verdict.gate,
                "config_version": self.config.get("version"),
                "last_intent": intent.as_dict(),
                "last_verdict": verdict.as_dict(),
            }
            self._write_json(self.state_dir / name, payload)

    @staticmethod
    def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass  # 审计失败不阻断交易（FAIL-OPEN）

    @staticmethod
    def _write_json(path: Path, payload: dict[str, Any]) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass


__all__ = [
    "CLOSE_ACTIONS",
    "DEFAULT_AUDIT_PATH",
    "DEFAULT_CONFIG_PATH",
    "GateOutcome",
    "GateVerdict",
    "KILL_ENV",
    "KILL_FILE",
    "OPEN_ACTIONS",
    "OrderGate",
    "OrderGateRegistry",
    "OrderIntent",
]
