"""不可变离场参数快照与自动生命周期。

快照文件写入后不修改；shadow/active/previous_good 由独立原子状态指针管理。
provider 只做短时只读缓存，任何损坏或未知上下文都回安全基线。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence

P0_RULES = ("max_loss_stop", "liquidation_buffer", "max_hold_time")
P0_PRIORITIES = {"max_loss_stop": 5, "liquidation_buffer": 8, "max_hold_time": 10}
OPTIMIZABLE_RULES = frozenset(
    {"stop_loss_barrier", "take_profit_barrier", "time_barrier", "trailing_stop", "exit_regimes"}
)
REQUIRED_FIELDS = frozenset(
    {
        "snapshot_id",
        "previous_id",
        "context",
        "code_sha",
        "dataset_hash",
        "params",
        "p0_safety_hash",
        "metrics",
        "status",
    }
)


def _canonical(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(data: Any) -> str:
    return hashlib.sha256(_canonical(data).encode("utf-8")).hexdigest()


def _atomic_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def context_key(context: Dict[str, str]) -> str:
    return "|".join(
        str(context.get(name) or "unknown")
        for name in ("strategy_id", "symbol", "side", "exit_regime")
    )


def p0_safety_hash(config: Dict[str, Any]) -> str:
    return _sha256(
        {"rules": {name: config.get(name, {}) for name in P0_RULES}, "priorities": P0_PRIORITIES}
    )


def build_snapshot(
    context: Dict[str, str],
    overrides: Dict[str, Any],
    base_config: Dict[str, Any],
    metrics: Dict[str, Any],
    *,
    code_sha: str,
    dataset_hash: str,
    previous_id: Optional[str] = None,
) -> Dict[str, Any]:
    """构造 candidate； overrides 只能触碰 P2/P3，P0 修改立即拒绝。"""
    forbidden = set(overrides) - OPTIMIZABLE_RULES
    if forbidden:
        label = "P0" if forbidden.intersection(P0_RULES) else "unsupported"
        raise ValueError(f"{label} parameters are frozen: {sorted(forbidden)}")
    if not code_sha or not dataset_hash:
        raise ValueError("code_sha and dataset_hash are required")
    normalized_context = {
        name: str(context.get(name) or "unknown")
        for name in ("strategy_id", "symbol", "side", "exit_regime")
    }
    params = _merge(base_config, overrides)
    snapshot: Dict[str, Any] = {
        "snapshot_id": "",
        "previous_id": previous_id,
        "context": normalized_context,
        "code_sha": str(code_sha),
        "dataset_hash": str(dataset_hash),
        "params": params,
        "p0_safety_hash": p0_safety_hash(params),
        "metrics": copy.deepcopy(metrics),
        "status": "candidate",
    }
    snapshot["snapshot_id"] = "exit_" + _sha256(snapshot)[:24]
    return snapshot


def _as_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _ewma(values: Sequence[float], alpha: float = 0.3) -> float:
    if not values:
        return 0.0
    current = float(values[0])
    for value in values[1:]:
        current = alpha * float(value) + (1.0 - alpha) * current
    return current


def performance_metrics(samples: Sequence[Any]) -> Dict[str, float]:
    returns = [float(s.get("net_return", 0.0) if isinstance(s, dict) else s) for s in samples]
    wins = [1.0 if value > 0 else 0.0 for value in returns]
    equity, peak, max_dd = 0.0, 0.0, 0.0
    for value in returns:
        equity += value
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak)
    calmar = equity / max_dd if max_dd > 1e-12 else (equity if equity > 0 else 0.0)
    return {
        "net_return": _ewma(returns),
        "win_rate": _ewma(wins),
        "calmar": float(calmar),
    }


def detect_decay(
    samples: Sequence[Any],
    reference: Dict[str, float],
    *,
    min_samples: int = 10,
) -> bool:
    """真实闭合回合 EWMA 衰减：净收益/胜率/Calmar 任一显著退化即触发。"""
    if len(samples) < min_samples:
        return False
    current = performance_metrics(samples)
    ref_net = float(reference.get("net_return", 0.0))
    ref_win = float(reference.get("win_rate", 0.0))
    ref_calmar = float(reference.get("calmar", 0.0))
    net_floor = ref_net - max(abs(ref_net) * 0.10, 0.001)
    if current["net_return"] < net_floor:
        return True
    if current["win_rate"] < ref_win - 0.10:
        return True
    return ref_calmar > 0 and current["calmar"] < ref_calmar * 0.90


class SnapshotStore:
    """快照与生命周期状态存储；所有状态迁移均可审计、可重复调用。"""

    def __init__(
        self,
        root: Path,
        base_config: Dict[str, Any],
        *,
        alert_sink: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.root = Path(root)
        self.base_config = copy.deepcopy(base_config)
        self.expected_p0_hash = p0_safety_hash(self.base_config)
        self.alert_sink = alert_sink

    def _path(self, snapshot_id: str) -> Path:
        return self.root / "snapshots" / f"{snapshot_id}.json"

    @property
    def _state_path(self) -> Path:
        return self.root / "state.json"

    def _validate(self, data: Any) -> Dict[str, Any]:
        if not isinstance(data, dict) or not REQUIRED_FIELDS.issubset(data):
            raise ValueError("invalid_snapshot_fields")
        if not isinstance(data.get("params"), dict) or not isinstance(data.get("context"), dict):
            raise ValueError("invalid_snapshot_payload")
        if data["p0_safety_hash"] != self.expected_p0_hash:
            raise ValueError("P0_safety_hash_mismatch")
        if p0_safety_hash(data["params"]) != data["p0_safety_hash"]:
            raise ValueError("P0_snapshot_tampered")
        expected_id = "exit_" + _sha256({**data, "snapshot_id": ""})[:24]
        if data["snapshot_id"] != expected_id:
            raise ValueError("snapshot_id_mismatch")
        return data

    def _read_snapshot(self, snapshot_id: str) -> Optional[Dict[str, Any]]:
        try:
            return self._validate(json.loads(self._path(snapshot_id).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    def _state(self) -> Dict[str, Any]:
        try:
            state = json.loads(self._state_path.read_text(encoding="utf-8"))
            if isinstance(state.get("active"), dict) and isinstance(state.get("shadow"), dict):
                return state
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
        return {"active": {}, "shadow": {}}

    def _write_state(self, state: Dict[str, Any]) -> None:
        _atomic_json(self._state_path, state)

    def _audit(self, event: str, key: str, **details: Any) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "context_key": key,
            **details,
        }
        with (self.root / "audit.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    def _alert(self, event: str, key: str, snapshot_id: str) -> None:
        if self.alert_sink is not None:
            self.alert_sink({"event": event, "context_key": key, "snapshot_id": snapshot_id})

    def put_candidate(self, snapshot: Dict[str, Any]) -> str:
        data = self._validate(copy.deepcopy(snapshot))
        if data.get("status") != "candidate":
            raise ValueError("only_candidate_can_be_persisted")
        path = self._path(data["snapshot_id"])
        if path.exists():
            if json.loads(path.read_text(encoding="utf-8")) != data:
                raise ValueError("immutable_snapshot_collision")
            return data["snapshot_id"]
        _atomic_json(path, data)
        return data["snapshot_id"]

    def start_shadow(self, snapshot_id: str, now: Any) -> None:
        snapshot = self._read_snapshot(snapshot_id)
        if snapshot is None or not snapshot["metrics"].get("walk_forward", {}).get("passed", False):
            raise ValueError("walk_forward_gate_not_passed")
        key = context_key(snapshot["context"])
        state = self._state()
        state["shadow"][key] = {
            "snapshot_id": snapshot_id,
            "started_at": _as_datetime(now).isoformat(),
        }
        self._write_state(state)
        self._audit("shadow_started", key, snapshot_id=snapshot_id)

    def maybe_promote(
        self,
        key: str,
        closed_round_ids: Sequence[str],
        now: Any,
        *,
        kill: bool = False,
        min_hours: float = 24.0,
        min_rounds: int = 10,
    ) -> bool:
        if kill:
            return False
        state = self._state()
        shadow = state["shadow"].get(key)
        if not shadow:
            return False
        elapsed = (_as_datetime(now) - _as_datetime(shadow["started_at"])).total_seconds()
        distinct = {str(item) for item in closed_round_ids if str(item)}
        if elapsed < min_hours * 3600 or len(distinct) < min_rounds:
            return False
        snapshot = self._read_snapshot(str(shadow["snapshot_id"]))
        if snapshot is None or context_key(snapshot["context"]) != key:
            return False
        current = state["active"].get(key) or {}
        previous = current.get("snapshot_id") or snapshot.get("previous_id")
        if previous and self._read_snapshot(str(previous)) is None:
            previous = None
        state["active"][key] = {"snapshot_id": snapshot["snapshot_id"], "previous_good": previous}
        del state["shadow"][key]
        self._write_state(state)
        self._audit("promoted", key, snapshot_id=snapshot["snapshot_id"], previous_id=previous)
        return True

    def active(self, key: str) -> Optional[Dict[str, Any]]:
        pointer = self._state()["active"].get(key)
        if not pointer:
            return None
        snapshot = self._read_snapshot(str(pointer.get("snapshot_id") or ""))
        if snapshot is None:
            return None
        result = copy.deepcopy(snapshot)
        result["status"] = "active"
        result["previous_id"] = pointer.get("previous_good")
        return result

    def review_active(self, key: str, samples: Sequence[Any], *, kill: bool = False) -> str:
        if kill:
            return "kill"
        active = self.active(key)
        if active is None:
            return "no_active"
        metrics = active.get("metrics", {})
        reference = metrics.get("shadow") or metrics.get("oos") or {}
        if not detect_decay(samples, reference):
            return "ok"
        state = self._state()
        pointer = state["active"].get(key) or {}
        previous_id = pointer.get("previous_good")
        previous = self._read_snapshot(str(previous_id)) if previous_id else None
        if previous is not None:
            state["active"][key] = {
                "snapshot_id": previous["snapshot_id"],
                "previous_good": previous.get("previous_id"),
            }
            self._write_state(state)
            self._audit("rolled_back", key, snapshot_id=active["snapshot_id"], restored=previous_id)
            self._alert("decay_rollback", key, active["snapshot_id"])
            return "rolled_back"
        state["active"].pop(key, None)
        self._write_state(state)
        self._audit("safe_baseline", key, snapshot_id=active["snapshot_id"])
        self._alert("decay_safe_baseline", key, active["snapshot_id"])
        return "safe_baseline"


class SnapshotParamProvider:
    """22 热路径 provider：60s TTL，坏快照不覆盖最后良品，未知上下文回基线。"""

    def __init__(
        self,
        store: SnapshotStore,
        *,
        ttl_sec: float = 60.0,
        clock: Optional[Callable[[], float]] = None,
    ):
        self.store = store
        self.ttl_sec = float(ttl_sec)
        self.clock = clock or time.monotonic
        self._cache: Dict[str, Dict[str, Any]] = {}

    def get_params(self, strategy_id: str, symbol: str, side: str, regime: str) -> Dict[str, Any]:
        if not strategy_id or strategy_id == "unknown":
            return {}
        key = context_key(
            {"strategy_id": strategy_id, "symbol": symbol, "side": side, "exit_regime": regime}
        )
        now = float(self.clock())
        cached = self._cache.get(key)
        if cached is not None and now - float(cached["read_at"]) < self.ttl_sec:
            return copy.deepcopy(cached["params"])
        active = self.store.active(key)
        if active is not None:
            params = copy.deepcopy(active["params"])
            self._cache[key] = {"read_at": now, "params": params}
            return copy.deepcopy(params)
        if cached is not None:
            return copy.deepcopy(cached["params"])
        return {}

    def for_position(self, position: Any, regime: Optional[str]) -> Dict[str, Any]:
        metadata = getattr(position, "metadata", {}) or {}
        side = getattr(getattr(position, "side", ""), "value", getattr(position, "side", ""))
        return self.get_params(
            str(metadata.get("strategy_id") or metadata.get("source") or "unknown"),
            str(getattr(position, "coin", "")),
            str(side or "unknown"),
            str(regime or "default"),
        )

    def __call__(self, symbol: str, regime: str) -> Dict[str, Any]:
        # 旧 (symbol, regime) 契约缺少精确策略与方向，不能使用可能错配的 active 参数。
        return {}
