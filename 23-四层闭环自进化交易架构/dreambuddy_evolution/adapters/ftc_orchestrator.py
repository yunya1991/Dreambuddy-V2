"""
ftc_orchestrator — 金融思维链编排器

职责:
  1. 管理 FTC 种子库（从 PathLibrary 拆解）
  2. 三轨道分轨: 利用(exploit) / 混合(mixed) / 探索(explore) / 丢弃(discard)
  3. ε 探索因子(L1): 控制探索轨道 FTC 被选中的概率权重
  4. 轨道选择: 根据 ε 和 ESS 从各轨道中选取 FTC

探索因子 ε:
  - ε ∈ [0.2, 0.6]，初始 0.3
  - 盈利(CS≥0.7 & TP) → ε × 0.95 (微降)
  - 亏损(CS≤-0.2 & SL) → ε × 1.2 (增加)
  - 连续无 ESS 提升 → ε × 1.15
  - 永不低于 0.2（周期相似但不雷同）
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import random
import re
import tempfile
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    import fcntl
except ImportError:  # pragma: no cover - POSIX production/test targets
    fcntl = None

from .ftc_backtest import backtest_ftc, backtest_ftc_list
from .ftc_combiner import generate_combinations
from .ftc_schema import FTC
from .ftc_similarity import align_to_anchors, get_track_by_similarity
from .ftc_state_store import FTCStateStore, FTCStateUnavailable
from .path_library import PathLibrary

logger = logging.getLogger(__name__)


# 探索因子常量
EPSILON_INIT = 0.3
EPSILON_MIN = 0.2  # 结构性底线: 周期不雷同
EPSILON_MAX = 0.6
EPSILON_DECAY_PROFIT = 0.95
EPSILON_RISE_LOSS = 1.2
EPSILON_RISE_STAGNATION = 1.15
OBSERVATION_SOURCES = {"ripple", "reflection", "mutation", "exploration"}
RUNTIME_RANDOM_ID_RE = re.compile(r"^FTC-(?:RIPPLE|REFLECT|NEW|L2-VAL)-[0-9A-F]{8}$", re.IGNORECASE)


class FTCSelectionResult(list):
    """List-compatible selection result with an audit trail.

    Iteration/indexing behave exactly like the old ``list[FTC]`` return value;
    selection metadata is available through attributes and ``to_dict``.
    """

    def __init__(
        self,
        selected: list[FTC],
        *,
        selection_mode: str,
        reason: str = "",
        epsilon: float = EPSILON_INIT,
        candidate_reasons: Optional[dict[str, str]] = None,
        context: Optional[dict[str, Any]] = None,
        candidates: Optional[list[str]] = None,
        rule_version: str = "ftc-selection-v1",
    ):
        super().__init__(selected)
        self.selected = list(selected)
        self.primary = selected[0] if selected else None
        self.rule_version = rule_version
        self.selection_mode = selection_mode
        self.reason = reason
        self.epsilon = float(epsilon)
        self.candidate_reasons = dict(candidate_reasons or {})
        self.context = dict(context or {"market": "BTC", "execution_mode": "shadow"})
        self.candidates = list(candidates or [])
        self.explore_candidate_empty = reason == "explore_candidate_empty"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ftc_ids": [ftc.ftc_id for ftc in self.selected],
            "selection_mode": self.selection_mode,
            "reason": self.reason,
            "epsilon": self.epsilon,
            "candidates": self.candidates,
            "candidate_reasons": dict(self.candidate_reasons),
            "context": dict(self.context),
            "rule_version": self.rule_version,
            "primary_ftc_id": self.primary.ftc_id if self.primary is not None else None,
            "explore_candidate_empty": self.explore_candidate_empty,
        }


class ExplorationFactor:
    """L1 探索因子 ε — 控制组合探索力度。

    ``state_store`` accepts an injectable :class:`FTCStateStore` or a SQLite
    path.  Trade and ESS stagnation counters are independent; each event is
    applied to the latest committed state under a cross-process write lock.
    """

    def __init__(
        self,
        value: float = EPSILON_INIT,
        persist_path: Optional[str] = None,
        state_store: Any = None,
    ):
        self._initial_value = self._clamp(value)
        self.value = self._initial_value
        self._persist_path = persist_path
        self._stagnation_count = 0
        self._prev_max_ess = 0.0
        self._store: Optional[FTCStateStore] = None
        if state_store is not None:
            self._store = (
                state_store
                if hasattr(state_store, "apply_epsilon_event")
                else FTCStateStore(state_store)
            )
            self._store.initialize_epsilon(self._initial_value)
        self.load()

    @staticmethod
    def _clamp(value: float) -> float:
        return max(EPSILON_MIN, min(EPSILON_MAX, float(value)))

    def _apply(
        self,
        event_type: str,
        payload: dict[str, Any],
        mutate: Callable[[dict[str, Any]], dict[str, Any]],
        event_key: Optional[str],
    ) -> dict[str, Any]:
        if self._store is None:
            if self._persist_path:
                return self._apply_json_event(event_type, payload, mutate, event_key)
            state = {
                "epsilon": self.value,
                "trade_stagnation_count": self._stagnation_count,
                "ess_stagnation_count": getattr(self, "_ess_stagnation_count", 0),
                "prev_max_ess": self._prev_max_ess,
            }
            result = mutate(state)
            self._hydrate(state)
            return {"duplicate": False, **result}

        state, result, duplicate = self._store.apply_epsilon_event(
            event_key=event_key,
            event_type=event_type,
            payload=payload,
            mutate=mutate,
        )
        self._hydrate(state)
        return {"duplicate": duplicate, **result}

    def _hydrate(self, state: dict[str, Any]) -> None:
        self.value = self._clamp(state["epsilon"])
        self._stagnation_count = int(state.get("trade_stagnation_count", 0))
        self._ess_stagnation_count = int(state.get("ess_stagnation_count", 0))
        self._prev_max_ess = float(state.get("prev_max_ess", 0.0))

    def on_trade_result(
        self,
        confidence_score: float,
        pnl_pct: float,
        *,
        event_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """Update epsilon from one finalized trade event, at most once per key."""
        for name, number in (
            ("confidence_score", confidence_score),
            ("pnl_pct", pnl_pct),
        ):
            if not math.isfinite(float(number)):
                raise ValueError(f"{name} must be finite")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            epsilon = float(state["epsilon"])
            stagnation = int(state.get("trade_stagnation_count", 0))
            is_tp = pnl_pct > 0
            is_sl = pnl_pct < 0

            if confidence_score >= 0.7 and is_tp:
                epsilon *= EPSILON_DECAY_PROFIT
                stagnation = 0
            elif confidence_score <= -0.2 and is_sl:
                epsilon *= EPSILON_RISE_LOSS
                stagnation = 0
            elif is_sl:
                epsilon *= 1.05

            if abs(pnl_pct) < 0.001:
                stagnation += 1
            else:
                stagnation = 0

            stagnation_triggered = stagnation >= 10
            if stagnation_triggered:
                epsilon *= EPSILON_RISE_STAGNATION
                stagnation = 0

            state["epsilon"] = self._clamp(epsilon)
            state["trade_stagnation_count"] = stagnation
            return {
                "epsilon": state["epsilon"],
                "trade_stagnation_count": stagnation,
                "stagnation_triggered": stagnation_triggered,
            }

        return self._apply(
            "trade_result",
            {"confidence_score": confidence_score, "pnl_pct": pnl_pct},
            mutate,
            event_key,
        )

    def on_ess_update(
        self,
        max_ess: float,
        *,
        event_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """Update ESS stagnation without resetting trade stagnation state."""
        if not math.isfinite(float(max_ess)):
            raise ValueError("max_ess must be finite")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            previous = float(state.get("prev_max_ess", 0.0))
            stagnation = int(state.get("ess_stagnation_count", 0))
            epsilon = float(state["epsilon"])
            improved = max_ess > previous + 0.001
            if improved:
                state["prev_max_ess"] = max_ess
                stagnation = 0
            else:
                stagnation += 1

            stagnation_triggered = stagnation >= 10
            if stagnation_triggered:
                epsilon *= EPSILON_RISE_STAGNATION
                stagnation = 0

            state["epsilon"] = self._clamp(epsilon)
            state["ess_stagnation_count"] = stagnation
            return {
                "epsilon": state["epsilon"],
                "ess_stagnation_count": stagnation,
                "stagnation_triggered": stagnation_triggered,
                "improved": improved,
            }

        return self._apply("ess_update", {"max_ess": max_ess}, mutate, event_key)

    def _read_json_state(self) -> dict[str, Any]:
        state = {
            "epsilon": self._initial_value,
            "trade_stagnation_count": 0,
            "ess_stagnation_count": 0,
            "prev_max_ess": 0.0,
            "events": {},
        }
        try:
            with open(self._persist_path, encoding="utf-8") as f:
                data = json.load(f)
            state.update(
                {
                    "epsilon": self._clamp(data.get("epsilon", EPSILON_INIT)),
                    "trade_stagnation_count": int(
                        data.get("trade_stagnation_count", data.get("stagnation_count", 0))
                    ),
                    "ess_stagnation_count": int(data.get("ess_stagnation_count", 0)),
                    "prev_max_ess": float(data.get("prev_max_ess", 0.0)),
                    "events": dict(data.get("events") or {}),
                }
            )
        except FileNotFoundError:
            # First run: missing optional JSON state is the documented initial state.
            logger.debug(
                "FTC JSON state not found; using initial state: %s",
                self._persist_path,
            )
        return state

    def _apply_json_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        mutate: Callable[[dict[str, Any]], dict[str, Any]],
        event_key: Optional[str],
    ) -> dict[str, Any]:
        path = Path(self._persist_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = path.with_name(path.name + ".lock")
        with open(lock_path, "a+", encoding="utf-8") as lock:
            if fcntl is not None:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                state = self._read_json_state()
                key = str(event_key).strip() if event_key is not None else ""
                if key and key in state["events"]:
                    result = state["events"][key]
                    self._hydrate(state)
                    return {"duplicate": True, **result}

                result = mutate(state)
                if key:
                    state["events"][key] = result
                    # Keep the legacy file bounded; SQLite is preferred for
                    # long-lived idempotency history.
                    events = state["events"]
                    if len(events) > 4096:
                        state["events"] = dict(list(events.items())[-2048:])
                self._write_json_state_atomic(state)
                self._hydrate(state)
                return {"duplicate": False, **result}
            finally:
                if fcntl is not None:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def _write_json_state_atomic(self, state: dict[str, Any]) -> None:
        path = Path(self._persist_path)
        payload = {
            "epsilon": state["epsilon"],
            "stagnation_count": state["trade_stagnation_count"],
            "trade_stagnation_count": state["trade_stagnation_count"],
            "ess_stagnation_count": state["ess_stagnation_count"],
            "prev_max_ess": state["prev_max_ess"],
            "events": state.get("events", {}),
        }
        fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_name, path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def _save(self) -> None:
        if not self._persist_path or self._store is not None:
            return
        # Kept for compatibility with direct callers; updates now go through
        # the locked read-modify-write path whenever an event is applied.
        try:
            state = {
                "epsilon": self.value,
                "trade_stagnation_count": self._stagnation_count,
                "ess_stagnation_count": getattr(self, "_ess_stagnation_count", 0),
                "prev_max_ess": self._prev_max_ess,
                "events": {},
            }
            self._write_json_state_atomic(state)
        except Exception as e:
            logger.debug(f"epsilon persist failed: {e}")

    def load(self) -> None:
        if self._store is not None:
            self._hydrate(self._store.load_epsilon_state())
            return
        if not self._persist_path:
            return
        try:
            with open(self._persist_path) as f:
                data = json.load(f)
            self.value = self._clamp(data.get("epsilon", EPSILON_INIT))
            self._stagnation_count = int(data.get("stagnation_count", 0))
            self._ess_stagnation_count = int(data.get("ess_stagnation_count", 0))
            self._prev_max_ess = float(data.get("prev_max_ess", 0.0))
        except Exception as e:
            # 首次运行无持久化文件，降级为默认 ε 值
            logger.debug("[FO] epsilon load fail: %s", e)


class _FTCRegistry(dict[str, FTC]):
    """Dict compatibility hook for legacy direct ``_ftcs[...] = ftc`` writes."""

    def __init__(self, owner: "FTCOrchestrator"):
        super().__init__()
        self._owner = owner

    def __setitem__(self, key: str, value: FTC) -> None:
        is_new = key not in self
        super().__setitem__(key, value)
        self._owner._on_registry_insert(value, is_new=is_new)

    def update(self, *args: Any, **kwargs: Any) -> None:
        for key, value in dict(*args, **kwargs).items():
            self[key] = value


class FTCOrchestrator:
    """FTC 编排器 — 管理种子库、分轨、探索因子"""

    def __init__(
        self,
        path_library: Optional[PathLibrary] = None,
        epsilon_persist_path: Optional[str] = None,
        state_path: Optional[str | Path] = None,
        state_store: Optional[FTCStateStore] = None,
    ):
        self._path_lib = path_library or PathLibrary()
        self._store = state_store or (FTCStateStore(state_path) if state_path else None)
        self.state_store = self._store
        self._batch_depth = 0
        # Mutable mapping retains compatibility with existing bridge code that
        # inserts directly into ``_ftcs``.  New code should use register_ftc.
        self._ftcs: dict[str, FTC] = _FTCRegistry(self)
        self._gmax = 0.3
        self._exploration_enabled = True
        self._exploration_stop_reason = ""
        if self._store is not None:
            for data in self._store.load_ftc_records():
                ftc = FTC.from_dict(data)
                self._mark_legacy_if_needed(ftc)
                self._bind_ftc(ftc)
                dict.__setitem__(self._ftcs, ftc.ftc_id, ftc)
            self._gmax = float(self._store.get_meta("gmax", 0.3))
            self._exploration_enabled = bool(self._store.get_meta("exploration_enabled", True))
            self._exploration_stop_reason = str(self._store.get_meta("exploration_stop_reason", ""))
        self._epsilon = ExplorationFactor(
            persist_path=epsilon_persist_path,
            state_store=self._store,
        )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def is_runtime_random_id(ftc_id: str) -> bool:
        return bool(RUNTIME_RANDOM_ID_RE.fullmatch(str(ftc_id or "")))

    def _mark_legacy_if_needed(self, ftc: FTC) -> None:
        if ftc.legacy_unmapped or not self.is_runtime_random_id(ftc.ftc_id):
            return
        ftc.legacy_unmapped = True
        if self._store is not None:
            self._store.mark_legacy_unmapped(
                ftc.ftc_id,
                reason="random_runtime_id_without_stable_seed_mapping",
            )
            self._store.patch_ftc_fields(ftc.ftc_id, {"legacy_unmapped": True})

    @contextmanager
    def _state_batch(self):
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth -= 1

    def _refresh_evidence_status(self, ftc: FTC) -> None:
        online_n = self._online_sample_count(ftc)
        ftc.observation_eligible = ftc.source in OBSERVATION_SOURCES and online_n == 0
        ftc.evidence_status = "insufficient" if online_n == 0 else "ready"

    def _bind_ftc(self, ftc: FTC) -> None:
        def persist_changed(candidate: FTC) -> None:
            if not (name := getattr(candidate, "_last_changed_field", "")):
                return
            values = {name: getattr(candidate, name)}
            if name in {"n_live_direction", "n_live_execution", "source"}:
                self._refresh_evidence_status(candidate)
                values.update(
                    {
                        "observation_eligible": candidate.observation_eligible,
                        "evidence_status": candidate.evidence_status,
                    }
                )
            if self._store is None or self._batch_depth:
                return
            values["state_updated_at"] = self._now()
            self._store.patch_ftc_fields(candidate.ftc_id, values)

        ftc.set_change_callback(persist_changed)

    def _on_registry_insert(self, ftc: FTC, *, is_new: bool = True) -> None:
        # Legacy callers often assign an already classified FTC directly.  Do
        # not recompute similarity here; only rescue eligible new-source
        # candidates from an otherwise permanent knowledge-similarity discard.
        if is_new and ftc.knowledge_track is None:
            ftc.knowledge_track = ftc.track
        online_n = self._online_sample_count(ftc)
        ftc.observation_eligible = ftc.source in OBSERVATION_SOURCES and online_n == 0
        if online_n == 0:
            ftc.evidence_status = "insufficient"
        elif ftc.evidence_status == "insufficient":
            ftc.evidence_status = "ready"
        if (
            is_new
            and ftc.observation_eligible
            and ftc.track == "discard"
            and not ftc.track_reason
            and ftc.is_active
        ):
            ftc.track = "explore"
            ftc.track_reason = "new_source_observation_no_online_samples"
        self._mark_legacy_if_needed(ftc)
        self._bind_ftc(ftc)
        if self._store is not None:
            ftc.state_updated_at = self._now()
            self._store.save_ftc(ftc)

    def initialize_seeds(self) -> int:
        """从 PathLibrary 补齐缺失种子，返回本次新增数；不覆盖恢复状态。"""
        ftcs = self._path_lib.decompose_to_ftc()
        added = 0
        for ftc in ftcs:
            if ftc.ftc_id in self._ftcs:
                continue
            self.register_ftc(ftc)
            added += 1
        logger.info("[FTC] 拆解 %s 条经验路径，新增 %s 条种子", len(ftcs), added)
        return added

    def save_ftc(self, ftc: FTC) -> None:
        if self._store is None:
            return
        ftc.state_updated_at = self._now()
        self._store.save_ftc(ftc)

    @property
    def gmax(self) -> float:
        return self._gmax

    def set_gmax(self, value: float) -> None:
        self._gmax = max(0.1, min(0.5, float(value)))
        if self._store is not None:
            self._store.set_meta("gmax", self._gmax)

    def set_exploration_enabled(self, enabled: bool, *, reason: str = "") -> None:
        self._exploration_enabled = bool(enabled)
        self._exploration_stop_reason = str(reason or "")
        if self._store is not None:
            self._store.set_meta("exploration_enabled", self._exploration_enabled)
            self._store.set_meta("exploration_stop_reason", self._exploration_stop_reason)

    def exploration_summary(self) -> dict[str, Any]:
        tracks = {"exploit": 0, "mixed": 0, "explore": 0, "discard": 0}
        for ftc in self._ftcs.values():
            tracks[ftc.track] = tracks.get(ftc.track, 0) + 1
        tracks["total"] = len(self._ftcs)
        return {
            "epsilon": self.epsilon,
            "gmax": self.gmax,
            "exploration_enabled": self._exploration_enabled,
            "exploration_stop_reason": self._exploration_stop_reason,
            "tracks": tracks,
            "trade_stagnation_count": self._epsilon._stagnation_count,
            "ess_stagnation_count": getattr(self._epsilon, "_ess_stagnation_count", 0),
            "prev_max_ess": self._epsilon._prev_max_ess,
            "state_persisted": self._store is not None,
            "rule_version": "ftc-state-v1",
        }

    def get_ftc(self, ftc_id: str) -> Optional[FTC]:
        return self._ftcs.get(ftc_id)

    def get_all_ftcs(self) -> list[FTC]:
        return list(self._ftcs.values())

    def get_by_track(self, track: str) -> list[FTC]:
        """按轨道获取 FTC"""
        return [f for f in self._ftcs.values() if f.track == track]

    def recompute_tracks(self) -> None:
        """重算知识轨道，但不清除新来源候选的在线观察资格。"""
        for ftc in self._ftcs.values():
            knowledge_track = get_track_by_similarity(ftc.max_similarity)
            ftc.knowledge_track = knowledge_track  # type: ignore[assignment]
            if ftc.observation_eligible and self._online_sample_count(ftc) == 0:
                if ftc.track != "explore":
                    ftc.track = "explore"
                    ftc.track_reason = "new_source_observation_no_online_samples"
            elif ftc.track != "discard" or ftc.track_reason != "manual_discard":
                ftc.track = knowledge_track  # type: ignore[assignment]

    @property
    def epsilon(self) -> float:
        return self._epsilon.value

    def update_epsilon_on_trade(
        self,
        confidence_score: float,
        pnl_pct: float,
        *,
        event_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """交易结果驱动 ε 更新；生产结算应传唯一 upstream decision 事件键。"""
        return self._epsilon.on_trade_result(confidence_score, pnl_pct, event_key=event_key)

    def update_epsilon_on_ess(
        self,
        max_ess: float,
        *,
        event_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """ESS 更新驱动 ε 停滞检测；周期回测应传稳定批次事件键。"""
        return self._epsilon.on_ess_update(max_ess, event_key=event_key)

    @staticmethod
    def _online_sample_count(ftc: FTC) -> int:
        return int(ftc.n_live_direction or 0) + int(ftc.n_live_execution or 0)

    def register_ftc(self, ftc: FTC, *, preserve_state: bool = False) -> FTC:
        """Register a candidate without conflating similarity and evidence.

        New sources with no online evidence may be observed in ``explore`` even
        when knowledge similarity would put them in ``discard``.  Existing seed
        behavior is unchanged; inactive/manually discarded candidates stay out.
        """
        if preserve_state:
            dict.__setitem__(self._ftcs, ftc.ftc_id, ftc)
            self._bind_ftc(ftc)
            if self._store is not None:
                self.save_ftc(ftc)
            return ftc

        knowledge_track = get_track_by_similarity(ftc.max_similarity)
        ftc.knowledge_track = knowledge_track  # type: ignore[assignment]
        online_n = self._online_sample_count(ftc)
        ftc.observation_eligible = ftc.source in OBSERVATION_SOURCES and online_n == 0
        if online_n == 0:
            ftc.evidence_status = "insufficient"
        elif ftc.evidence_status == "insufficient":
            ftc.evidence_status = "ready"

        explicit_discard = ftc.track == "discard" and ftc.track_reason in {
            "manual_discard",
            "performance_discard",
        }
        if not ftc.is_active or explicit_discard:
            ftc.track = "discard"
            if not ftc.track_reason:
                ftc.track_reason = "inactive" if not ftc.is_active else "manual_discard"
        elif ftc.observation_eligible and knowledge_track == "discard":
            ftc.track = "explore"
            ftc.track_reason = "new_source_observation_no_online_samples"
        else:
            ftc.track = knowledge_track  # type: ignore[assignment]
            ftc.track_reason = "knowledge_similarity"
        dict.__setitem__(self._ftcs, ftc.ftc_id, ftc)
        self._bind_ftc(ftc)
        if self._store is not None:
            self.save_ftc(ftc)
        return ftc

    def refresh_shared_state(self) -> None:
        """Reload selection-critical state committed by entry/exit processes."""
        if self._store is None:
            self._epsilon.load()
            return
        self._epsilon.load()
        for ftc in list(self._ftcs.values()):
            latest = self._store.load_ftc_record(ftc.ftc_id)
            if not latest:
                continue
            for name in (
                "track",
                "track_reason",
                "ess",
                "backtest_ess",
                "direction_ess",
                "execution_ess",
                "n_backtest",
                "n_live_direction",
                "n_live_execution",
                "direction_h",
                "direction_hits",
                "live_execution_pnl",
                "live_execution_fees",
                "evidence_status",
                "observation_eligible",
                "is_active",
                "deactivated_reason",
                "rule_version",
            ):
                if name in latest:
                    setattr(ftc, name, latest[name])

    def select_ftc(
        self,
        top_n: int = 3,
        *,
        rng: Optional[random.Random] = None,
        seed: Optional[int] = None,
        candidate_filter: Optional[Callable[[FTC], bool]] = None,
        min_online_samples: int = 0,
        require_evidence: bool = False,
        kill_switch: bool = False,
        context: Optional[dict[str, Any]] = None,
    ) -> FTCSelectionResult:
        """Select at most ``top_n`` eligible FTCs with an auditable result.

        ``rng``/``seed`` make exploration reproducible.  The optional filter is
        applied after active/discard guards and can encode market or
        executability restrictions without importing those subsystems.
        """
        self.refresh_shared_state()
        audit_context = dict(context or {"market": "BTC", "execution_mode": "shadow"})
        kill_switch = bool(kill_switch or not self._exploration_enabled)
        all_ftcs = sorted(self._ftcs.values(), key=lambda ftc: ftc.ftc_id)
        candidate_reasons: dict[str, str] = {}
        base_eligible: list[FTC] = []
        discarded = 0

        for ftc in all_ftcs:
            if not ftc.is_active:
                candidate_reasons[ftc.ftc_id] = "excluded_inactive"
                continue
            if ftc.track == "discard":
                candidate_reasons[ftc.ftc_id] = "excluded_discard"
                discarded += 1
                continue
            if candidate_filter is not None and not candidate_filter(ftc):
                candidate_reasons[ftc.ftc_id] = "excluded_by_filter"
                continue
            base_eligible.append(ftc)

        if top_n <= 0:
            return FTCSelectionResult(
                [],
                selection_mode="none",
                reason="invalid_top_n",
                epsilon=self._epsilon.value,
                candidate_reasons=candidate_reasons,
                context=audit_context,
                candidates=[ftc.ftc_id for ftc in all_ftcs],
            )

        if not base_eligible:
            if all_ftcs and discarded == len(all_ftcs):
                reason = "all_candidates_discarded"
            elif not all_ftcs:
                reason = "candidate_pool_empty"
            else:
                reason = "candidate_filter_empty"
            return FTCSelectionResult(
                [],
                selection_mode="none",
                reason=reason,
                epsilon=self._epsilon.value,
                candidate_reasons=candidate_reasons,
                context=audit_context,
                candidates=[ftc.ftc_id for ftc in all_ftcs],
            )

        eligible: list[FTC] = []
        online_rejected = 0
        evidence_rejected = 0
        required_online = max(0, int(min_online_samples))
        for ftc in base_eligible:
            if self._online_sample_count(ftc) < required_online:
                candidate_reasons[ftc.ftc_id] = "excluded_online_evidence_insufficient"
                online_rejected += 1
                continue
            has_evidence = (
                ftc.ess is not None
                or ftc.backtest_ess is not None
                or ftc.direction_ess is not None
                or ftc.execution_ess is not None
                or int(ftc.n_backtest or 0) + self._online_sample_count(ftc) > 0
            )
            if require_evidence and not ftc.observation_eligible and not has_evidence:
                candidate_reasons[ftc.ftc_id] = "excluded_evidence_insufficient"
                evidence_rejected += 1
                continue
            eligible.append(ftc)

        if not eligible:
            if required_online and online_rejected == len(base_eligible):
                reason = "online_evidence_insufficient"
            elif evidence_rejected == len(base_eligible):
                reason = "candidate_evidence_insufficient"
            else:
                reason = "no_eligible_candidates"
            return FTCSelectionResult(
                [],
                selection_mode="none",
                reason=reason,
                epsilon=self._epsilon.value,
                candidate_reasons=candidate_reasons,
                context=audit_context,
                candidates=[ftc.ftc_id for ftc in all_ftcs],
            )

        if rng is not None and seed is not None:
            raise ValueError("pass either rng or seed, not both")
        rng = rng or random.Random(seed)

        def ranked(track: str) -> list[FTC]:
            return sorted(
                (ftc for ftc in eligible if ftc.track == track),
                key=lambda item: (-(item.ess if item.ess is not None else 0.0), item.ftc_id),
            )

        exploit = ranked("exploit")
        mixed = ranked("mixed")
        explore = ranked("explore")
        selected: list[FTC] = []
        mode = "exploit"
        reason = ""

        if kill_switch:
            mode = "exploit"
            reason = "exploration_disabled"
            selected.extend(exploit[:top_n])
            if len(selected) < top_n:
                selected.extend(mixed[: top_n - len(selected)])
        elif rng.random() < self._epsilon.value and explore:
            mode = "explore"
            reason = "epsilon_explore_hit"
            shuffled = list(explore)
            rng.shuffle(shuffled)
            selected.extend(shuffled[:top_n])
            if len(selected) < top_n:
                selected.extend(mixed[: top_n - len(selected)])
        else:
            if not explore:
                reason = "explore_candidate_empty"
                mode = "fallback"
                # 探索池为空时优先 mixed，再退回 exploit；明确标记 fallback。
                selected.extend(mixed[:top_n])
                if len(selected) < top_n:
                    selected.extend(exploit[: top_n - len(selected)])
            else:
                reason = "epsilon_exploit_hit"
                selected.extend(exploit[:top_n])
                if len(selected) < top_n:
                    selected.extend(mixed[: top_n - len(selected)])

        if kill_switch and not selected:
            mode = "none"

        if not selected and mode != "fallback" and not kill_switch:
            # 请求轨道为空时允许其他合格轨道补位，但不伪称发生了探索。
            fallback: list[FTC] = []
            for pool in (mixed, exploit, explore):
                for ftc in pool:
                    if ftc not in fallback:
                        fallback.append(ftc)
            selected.extend(fallback[:top_n])
            if selected:
                reason = f"{mode}_candidate_empty_fallback"
                mode = "fallback"

        selected = selected[:top_n]
        selected_ids = {ftc.ftc_id for ftc in selected}
        for ftc in eligible:
            if ftc.ftc_id in selected_ids:
                candidate_reasons[ftc.ftc_id] = f"selected_{ftc.track}"
            else:
                candidate_reasons.setdefault(ftc.ftc_id, "not_selected_rank_limit")

        return FTCSelectionResult(
            selected,
            selection_mode=mode,
            reason=reason,
            epsilon=self._epsilon.value,
            candidate_reasons=candidate_reasons,
            context=audit_context,
            candidates=[ftc.ftc_id for ftc in all_ftcs],
        )

    def get_track_summary(self) -> dict:
        """返回各轨道的 FTC 数量统计"""
        return {
            "exploit": len(self.get_by_track("exploit")),
            "mixed": len(self.get_by_track("mixed")),
            "explore": len(self.get_by_track("explore")),
            "discard": len(self.get_by_track("discard")),
            "epsilon": round(self._epsilon.value, 4),
            "total": len(self._ftcs),
        }

    def to_dict(self) -> dict:
        """导出全部 FTC 状态（用于持久化/调试）"""
        return {
            "ftcs": [f.to_dict() for f in self._ftcs.values()],
            "epsilon": round(self._epsilon.value, 4),
            "track_summary": self.get_track_summary(),
        }

    # ─── Phase 2: 回测 + 组合 + 晋升降级 ────────────────────────

    def _apply_backtest_result(self, ftc: FTC, result: dict) -> None:
        now = self._now()
        n_backtest = int(result.get("N", 0) or 0)
        ess = float(result.get("ess", 0.0) or 0.0)
        values = {
            "n_samples": n_backtest,
            "n_backtest": n_backtest,
            "backtest_ess": ess,
            "backtest_h": result.get("H"),
            "backtest_s": result.get("S"),
            "backtest_updated_at": now,
            "evidence_source": "synthetic_backtest",
            "state_updated_at": now,
        }
        # Before online evidence exists, legacy ess remains the backtest ESS
        # for backwards-compatible promotion/ranking.
        if self._online_sample_count(ftc) == 0:
            values["ess"] = ess
        with self._state_batch():
            for name, value in values.items():
                setattr(ftc, name, value)
        if self._store is not None:
            latest = self._store.patch_ftc_backtest(ftc.ftc_id, values)
            if latest:
                with self._state_batch():
                    ftc.ess = latest.get("ess")

    def run_backtest_all(
        self,
        symbol: str = "BTC",
        *,
        event_key: Optional[str] = None,
    ) -> list[dict]:
        """Run synthetic backtests without touching online evidence fields."""
        ftcs = self.get_all_ftcs()
        results = backtest_ftc_list(ftcs, symbol)

        for result in results:
            ftc = self._ftcs.get(result["ftc_id"])
            if ftc:
                self._apply_backtest_result(ftc, result)

        max_ess = results[0]["ess"] if results else 0.0
        self._epsilon.on_ess_update(max_ess, event_key=event_key)
        return results

    def run_backtest_one(self, ftc_id: str, symbol: str = "BTC") -> dict | None:
        """对单条 FTC 跑合成回测，在线方向/执行统计保持不变。"""
        ftc = self._ftcs.get(ftc_id)
        if not ftc:
            return None
        result = backtest_ftc(ftc, symbol)
        self._apply_backtest_result(ftc, result)
        return result

    @staticmethod
    def generated_content_hash(ftc: FTC) -> str:
        """Hash executable semantics, excluding random step ids and runtime."""
        step_index = {step.step_id: index for index, step in enumerate(ftc.steps)}
        steps = []
        for index, step in enumerate(ftc.steps):
            dependencies = sorted(
                f"step:{step_index[dep]}" if dep in step_index else f"missing:{dep}"
                for dep in step.depends_on
            )
            steps.append(
                {
                    "index": index,
                    "type": step.type,
                    "gene_ref": step.gene_ref,
                    "data_required": sorted(step.data_required),
                    "threshold": step.threshold,
                    "logic": step.logic,
                    "knowledge_ref": step.knowledge_ref,
                    "depends_on": dependencies,
                }
            )
        payload = json.dumps(steps, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16].upper()

    def stabilize_generated_ftc(self, ftc: FTC) -> str:
        content_hash = self.generated_content_hash(ftc)
        stable_id = f"FTC-CONTENT-{content_hash}"
        ftc.ftc_id = stable_id
        ftc.content_hash = content_hash
        return stable_id

    def register_generated_ftc(self, ftc: FTC) -> FTC:
        """Deduplicate generated content while preserving existing evidence."""
        self.stabilize_generated_ftc(ftc)
        existing = self._ftcs.get(ftc.ftc_id)
        if existing is not None:
            return existing
        ftc.knowledge_alignment = align_to_anchors(ftc, top_k=3)
        self.register_ftc(ftc)
        return ftc

    def generate_new_combinations(self, n: int = 5, gmax: Optional[float] = None) -> list[FTC]:
        """
        从现有 FTC 池中生成新组合（基因重组 + gmax 变异）。
        新 FTC 自动对齐知识锚点并分轨；相同执行内容复用稳定 ID。
        """
        if gmax is None:
            gmax = self.gmax
        pool = self.get_all_ftcs()
        candidates = generate_combinations(pool, n_combinations=n, gmax=gmax)
        new_ftcs: list[FTC] = []
        for ftc in candidates:
            registered = self.register_generated_ftc(ftc)
            if registered not in new_ftcs:
                new_ftcs.append(registered)

        logger.info(f"[FTC] 生成 {len(candidates)} 条候选，去重后 {len(new_ftcs)} 条")
        return new_ftcs

    def promote_demote(self, *, shadow: bool = False) -> dict:
        """Apply an explicitly approved, online-evidence lifecycle policy.

        There is intentionally no built-in numeric promotion threshold: the
        former 300/50 synthetic-backtest rule must not change live tracks.
        Policy is read from ``ftc_meta['ftc_lifecycle_policy']`` and requires
        ``enabled=true`` plus a non-empty version and rules.  Every no-op is
        auditable; malformed policy fails closed before any track changes.
        """
        stats = {
            "promoted": 0,
            "demoted": 0,
            "unchanged": 0,
            "would_promoted": 0,
            "would_demoted": 0,
        }
        policy = (
            self._store.get_meta("ftc_lifecycle_policy", {}) if self._store is not None else {}
        ) or {}
        if not isinstance(policy, dict):
            raise ValueError("ftc_lifecycle_policy must be an object")
        enabled = policy.get("enabled") is True
        version = str(policy.get("version") or "unconfigured")
        rules = policy.get("rules") or []
        if enabled and (not version or not isinstance(rules, list) or not rules):
            raise ValueError("enabled lifecycle policy requires version and rules")

        for ftc in list(self._ftcs.values()):
            if self._store is not None:
                latest_definition = self._store.load_ftc_record(ftc.ftc_id)
                if latest_definition is not None:
                    latest = FTC.from_dict(latest_definition)
                    with self._state_batch():
                        for field_name in (
                            "track",
                            "n_backtest",
                            "n_live_direction",
                            "n_live_execution",
                            "execution_ess",
                            "execution_h",
                            "direction_ess",
                            "direction_h",
                            "live_execution_pnl",
                            "live_execution_fees",
                        ):
                            setattr(ftc, field_name, getattr(latest, field_name))
            old_track = str(ftc.track)
            if not enabled and (not shadow or not rules):
                stats["unchanged"] += 1
                if self._store is not None:
                    self._store.record_lifecycle_decision(
                        ftc,
                        reason="lifecycle_policy_not_configured",
                        rule_version=version,
                        details={"track": old_track},
                    )
                continue

            matched_rule = None
            rejection = "no_matching_lifecycle_rule"
            details: dict[str, Any] = {}
            for raw_rule in rules:
                if not isinstance(raw_rule, dict):
                    raise ValueError("each lifecycle rule must be an object")
                if str(raw_rule.get("from") or "") != old_track:
                    continue
                matched_rule = raw_rule
                reason, details = self._lifecycle_rule_block_reason(ftc, raw_rule)
                if reason:
                    rejection = reason
                    break
                new_track = str(raw_rule.get("to") or "")
                if new_track not in {"exploit", "mixed", "explore", "discard"}:
                    raise ValueError(f"invalid lifecycle target: {new_track}")
                if new_track == old_track:
                    rejection = "lifecycle_target_equals_current_track"
                    break
                reason = str(raw_rule.get("rule_id") or "approved_lifecycle_rule")
                if shadow:
                    if new_track == "discard":
                        stats["would_demoted"] += 1
                    else:
                        stats["would_promoted"] += 1
                    if self._store is not None:
                        self._store.record_lifecycle_decision(
                            ftc,
                            reason=(
                                "shadow_would_demote"
                                if new_track == "discard"
                                else "shadow_would_promote"
                            ),
                            rule_version=version,
                            to_track=new_track,
                            details={
                                **details,
                                "shadow": True,
                                "rule_id": reason,
                                "candidate_only": True,
                            },
                        )
                    rejection = ""
                    break
                self._apply_track_transition(
                    ftc,
                    old_track=old_track,
                    new_track=new_track,
                    reason=reason,
                    rule_version=version,
                )
                if new_track == "discard":
                    stats["demoted"] += 1
                else:
                    stats["promoted"] += 1
                rejection = ""
                break

            if rejection:
                stats["unchanged"] += 1
                if self._store is not None:
                    self._store.record_lifecycle_decision(
                        ftc,
                        reason=rejection,
                        rule_version=version,
                        to_track=(
                            str(matched_rule.get("to"))
                            if matched_rule is not None and matched_rule.get("to") is not None
                            else None
                        ),
                        details={**details, "shadow": shadow},
                    )

        logger.info("[FTC] 生命周期决策: %s policy=%s", stats, version)
        return stats

    @staticmethod
    def _lifecycle_rule_block_reason(ftc: Any, rule: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Return first unmet online gate; synthetic ESS/N never qualify."""
        gates = (
            (
                "min_n_live_execution",
                "n_live_execution",
                "insufficient_online_execution_samples",
                "min",
            ),
            (
                "min_n_live_direction",
                "n_live_direction",
                "insufficient_online_direction_samples",
                "min",
            ),
            ("min_execution_ess", "execution_ess", "execution_ess_unavailable", "min"),
            ("min_direction_ess", "direction_ess", "direction_ess_unavailable", "min"),
            ("min_execution_h", "execution_h", "execution_hit_rate_unavailable", "min"),
            ("min_direction_h", "direction_h", "direction_hit_rate_unavailable", "min"),
            ("max_execution_ess", "execution_ess", "execution_ess_unavailable", "max"),
            ("max_direction_ess", "direction_ess", "direction_ess_unavailable", "max"),
            ("max_execution_h", "execution_h", "execution_hit_rate_unavailable", "max"),
            ("max_direction_h", "direction_h", "direction_hit_rate_unavailable", "max"),
        )
        details = {
            "n_backtest": int(getattr(ftc, "n_backtest", 0) or 0),
            "n_live_execution": int(getattr(ftc, "n_live_execution", 0) or 0),
            "n_live_direction": int(getattr(ftc, "n_live_direction", 0) or 0),
        }
        for gate_key, field, reason, comparison in gates:
            if gate_key not in rule:
                continue
            try:
                threshold = float(rule[gate_key])
                if not math.isfinite(threshold):
                    raise ValueError("threshold must be finite")
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"invalid lifecycle gate {gate_key}: "
                    "finite lifecycle gate threshold required"
                ) from exc
            try:
                actual = getattr(ftc, field, None)
                actual_number = float(actual) if actual is not None else None
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid lifecycle evidence {field}") from exc
            if actual_number is not None and not math.isfinite(actual_number):
                # NaN comparisons are false for both min and max; never let
                # corrupted evidence satisfy a transition gate.
                actual_number = None
            details[field] = actual_number
            details[gate_key] = threshold
            unmet = (
                actual_number is None
                or (comparison == "min" and actual_number < threshold)
                or (comparison == "max" and actual_number > threshold)
            )
            if unmet:
                return reason, details
        return "", details

    def _apply_track_transition(
        self,
        ftc: Any,
        *,
        old_track: str,
        new_track: str,
        reason: str,
        rule_version: str,
    ) -> None:
        ess_before = ftc.execution_ess
        ftc.track = new_track  # type: ignore[assignment]
        ftc.track_reason = reason
        ftc.rule_version = rule_version
        if self._store is not None:
            latest = self._store.record_track_transition(
                ftc,
                from_track=old_track,
                to_track=new_track,
                reason=reason,
                ess_before=ess_before,
                rule_version=rule_version,
            )
            for name, value in latest.items():
                if name in {"steps", "knowledge_alignment"}:
                    continue
                with self._state_batch():
                    setattr(ftc, name, value)
        else:
            raise FTCStateUnavailable("lifecycle transition requires persistent state")

    def get_top_ftcs(self, n: int = 5) -> list[FTC]:
        """按 ESS 降序返回 top n FTC（仅 exploit 轨道）"""
        exploit = self.get_by_track("exploit")
        exploit = [f for f in exploit if f.ess is not None]
        exploit.sort(key=lambda f: f.ess, reverse=True)
        return exploit[:n]
