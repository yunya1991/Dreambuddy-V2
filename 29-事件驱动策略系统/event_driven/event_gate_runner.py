"""event_gate_runner — 生成并落盘 VetoState（29 二层门禁）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §4.1 / §5.2 / §6
依赖: event_driven.news_event_source（NewsTrack）

职责：
    1. 把 NewsTrack 的 targets 转成 VetoState（schema 1.1）；
    2. 0.75 进 / 0.55 退的滞回状态机（active / hold / inactive）；
    3. 原子写（.tmp + os.replace）与审计 JSONL；
    4. 半截 JSON、过期状态一律容错并标记 degraded（fail-open）。

本模块只生成状态与平仓意图素材，不提交任何订单。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .direction_strength import DirectionStrength, FusedClass
from .news_event_source import NewsTarget, NewsTrack

__all__ = ["EventGateRunner", "default_state_path"]

SCHEMA_VERSION = "1.1"
DEFAULT_ON = 0.75
DEFAULT_OFF = 0.55
DEFAULT_STALE_AFTER_S = 1800
DEFAULT_HALF_LIFE_H = 24.0

_CRYPTO_LAYERS = ["L4_meme", "L3_growth", "L2_major", "L1_anchor"]

_DEFAULT_SYMBOLS: dict[str, list[str]] = {
    "crypto_l1l2": ["BTC", "ETH", "SOL"],
    "crypto_l3l4": ["DOGE", "PEPE", "WIF"],
    "precious_metal": ["XAU"],
    "industrial_metal": ["XCU"],
    "energy": ["CL"],
    "us_index": ["US500"],
    "us_etf": ["SPY"],
    "us_stock": ["NVDA"],
    "apac_index": ["JP225"],
    "rates_credit": ["TLT"],
    "fx": [],
}


def default_state_path() -> Path:
    return Path(__file__).resolve().parents[1] / "runtime" / "event_veto_state.json"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class EventGateRunner:
    """新闻轨 → VetoState 的滞回状态机与落盘器。"""

    def __init__(
        self,
        state_path: str | Path | None = None,
        *,
        audit_path: str | Path | None = None,
        audit_retain_days: int = 180,
        on: float = DEFAULT_ON,
        off: float = DEFAULT_OFF,
        stale_after_s: float = DEFAULT_STALE_AFTER_S,
        half_life_h: float = DEFAULT_HALF_LIFE_H,
        mode: str = "shadow",
        notifier: Callable[[dict], None] | None = None,
        regime_provider: Callable[[datetime], dict] | None = None,
        tech_provider: Callable[[NewsTrack], dict] | None = None,
        rhythm_provider: Callable[[NewsTrack], dict] | None = None,
    ) -> None:
        self.state_path = Path(state_path) if state_path else default_state_path()
        self.audit_path = (
            Path(audit_path) if audit_path else self.state_path.parent / "event_gate_audit.jsonl"
        )
        self.on = float(on)
        self.off = float(off)
        self.stale_after_s = float(stale_after_s)
        self.half_life_h = float(half_life_h)
        self.mode = str(mode)
        self.notifier = notifier
        self.regime_provider = regime_provider
        self.tech_provider = tech_provider
        self.rhythm_provider = rhythm_provider
        self._seq = 0
        self.audit_retain_days = max(1, int(audit_retain_days))
        self._audit_rotated_day: str | None = None
        self._direction = DirectionStrength(on=self.on, off=self.off, half_life_h=self.half_life_h)

    # ---------------------------------------------------------- 读取

    def load_state(self) -> dict | None:
        """容错读取；文件缺失/半截 JSON 返回 None。"""
        try:
            raw = self.state_path.read_text(encoding="utf-8")
        except OSError:
            return None
        try:
            payload = json.loads(raw)
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None

    # ---------------------------------------------------------- 主入口

    def update(self, track: NewsTrack | None, *, now: datetime | None = None) -> dict:
        """根据最新 NewsTrack 推进状态机并原子落盘。"""
        moment = now or datetime.now(timezone.utc)
        existed = self.state_path.exists()
        previous = self.load_state()
        degraded = False
        reason_parts: list[str] = []

        if existed and previous is None:
            degraded = True
            reason_parts.append("state_corrupt")

        if track is None:
            if previous is None:
                state = self._empty_state(moment, degraded=True, reason="stale: no_state_no_track")
                self._persist(state, moment)
                return state
            if self._is_stale(previous, moment):
                state = self._empty_state(
                    moment,
                    degraded=True,
                    reason=f"stale: last update {previous.get('updated_at')}",
                )
                self._persist(state, moment)
                return state
            return previous

        evaluation = self._direction.evaluate(
            track.targets,
            macro_view=None,  # P1: 接入 macro_event_source.evaluate_gate_view()
            previous=previous,
            now=moment,
        )
        state_name = evaluation.state
        regime_context = self._regime_context(moment)
        multiplier = float((regime_context or {}).get("strength_multiplier") or 1.0)
        targets = [
            self._target_payload(fc, track.targets.get(fc.asset_class), multiplier)
            for fc in evaluation.classes
        ]
        reason_parts.insert(0, evaluation.reason)

        components = {
            "macro": evaluation.macro,
            "news": {
                "window_h": 24,
                "events": self._events_payload(track, targets),
            },
        }
        if regime_context is not None:
            components["regime"] = regime_context
        timing = self._timing_vol(track)
        if timing is not None:
            components["timing_vol"] = timing
        rhythm = self._rhythm(track)
        if rhythm is not None:
            components["vol_linkage"] = rhythm

        state = {
            "schema_version": SCHEMA_VERSION,
            "updated_at": moment.isoformat(),
            "mode": self.mode,
            "state": state_name,
            "thresholds": {"on": self.on, "off": self.off},
            "targets": targets,
            "components": components,
            "reason": "; ".join(reason_parts),
            "audit_id": self._next_audit_id(moment),
            "degraded": degraded,
            "active_since": evaluation.active_since,
            "active_direction": evaluation.active_direction,
        }
        if rhythm is not None:
            state["execution_hint"] = {
                "close_batch_max": int(rhythm.get("close_batch_max", 5)),
                "size_mult": float(rhythm.get("size_mult", 1.0)),
                "close_allowed": bool(rhythm.get("close_allowed", True)),
                "vol_level": str(rhythm.get("vol_level") or "normal"),
                "tighten_only": bool(rhythm.get("tighten_only", False)),
            }
        self._persist(state, moment)
        self._maybe_notify(previous, state)
        return state

    # ---------------------------------------------------------- 内部

    def _maybe_notify(self, previous: dict | None, state: dict) -> None:
        """inactive→active 时推飞书（SPEC §7.4）；通知失败不影响门禁。"""
        if self.notifier is None:
            return
        prev_state = str((previous or {}).get("state") or "inactive")
        if prev_state == "active" or state.get("state") != "active":
            return
        try:
            self.notifier(state)
        except Exception:  # noqa: BLE001 — 通知失败不阻断状态落盘
            pass

    def _timing_vol(self, track: NewsTrack) -> dict | None:
        """读取技术指标节奏建议；仅写入 components 供审计，不改 targets。

        未注入 → None；provider 异常 → degraded advisory（FAIL-OPEN）。
        """
        if self.tech_provider is None:
            return None
        try:
            raw = self.tech_provider(track)
        except Exception:  # noqa: BLE001 — 技术指标不可用不得阻断门禁
            return {
                "available": False,
                "degraded": True,
                "reason": "tech_provider_error",
                "per_class": {},
            }
        from .timing_vol_gate import build_timing_vol_gate  # noqa: PLC0415 — 延迟导入

        directions = {bucket: target.direction for bucket, target in track.targets.items()}
        return build_timing_vol_gate(raw, directions)

    def _rhythm(self, track: NewsTrack) -> dict | None:
        """读取 vol_state/linkage 并压成执行节奏；仅 advisory，不改 targets。

        provider 可返回已构建的节奏 dict，或 ``{"vol_state":…, "linkage":…}``；
        未注入 → None；异常 → FAIL-OPEN 默认节奏（5 / 1.0 / 允许平仓）。
        """
        if self.rhythm_provider is None:
            return None
        from .vol_linkage import build_rhythm  # noqa: PLC0415 — 延迟导入

        try:
            payload = self.rhythm_provider(track)
        except Exception:  # noqa: BLE001 — 54 不可用不得阻断门禁
            return build_rhythm(None, None)
        if not isinstance(payload, dict):
            return build_rhythm(None, None)
        if "close_batch_max" in payload:
            return dict(payload)
        return build_rhythm(payload.get("vol_state"), payload.get("linkage"))

    def _regime_context(self, moment: datetime) -> dict | None:
        """读取 48/40 regime 上下文；未注入或异常 → None（FAIL-OPEN，乘数 1.0）。"""
        if self.regime_provider is None:
            return None
        try:
            context = self.regime_provider(moment)
        except Exception:  # noqa: BLE001 — regime 不可用不得阻断门禁
            return {
                "available": False,
                "degraded": True,
                "label": "neutral",
                "strength_multiplier": 1.0,
                "reason": "provider_error",
            }
        return context if isinstance(context, dict) else None

    def _target_payload(
        self, fused: FusedClass, target: NewsTarget | None, multiplier: float = 1.0
    ) -> dict:
        symbols = list(target.symbols) if target is not None else []
        event_ids = list(target.event_ids) if target is not None else []
        strength = max(0.0, min(1.0, float(fused.strength) * float(multiplier or 1.0)))
        return {
            "asset_class": fused.asset_class,
            "direction": fused.direction,
            "strength": round(strength, 6),
            "pulse": {
                "phase": fused.phase,
                "half_life_h": self.half_life_h,
                "elapsed_h": fused.elapsed_h,
                "handoff_weight": fused.handoff_weight,
            },
            "layers": list(_CRYPTO_LAYERS) if fused.asset_class.startswith("crypto_") else [],
            "symbols": symbols or list(_DEFAULT_SYMBOLS.get(fused.asset_class, [])),
            "event_ids": event_ids,
        }

    @staticmethod
    def _elapsed_hours(target: NewsTarget, previous: dict | None, moment: datetime) -> float:
        if not previous:
            return 0.0
        for prev_target in previous.get("targets") or []:
            if (
                prev_target.get("asset_class") == target.asset_class
                and prev_target.get("direction") == target.direction
            ):
                prev_moment = _parse_ts(previous.get("updated_at"))
                if prev_moment is not None:
                    hours = (moment - prev_moment).total_seconds() / 3600.0
                    return round(max(0.0, hours), 2)
        return 0.0

    def _is_stale(self, previous: dict, moment: datetime) -> bool:
        prev_moment = _parse_ts(previous.get("updated_at"))
        if prev_moment is None:
            return True
        return (moment - prev_moment).total_seconds() > self.stale_after_s

    def _empty_state(self, moment: datetime, *, degraded: bool, reason: str) -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "updated_at": moment.isoformat(),
            "mode": self.mode,
            "state": "inactive",
            "thresholds": {"on": self.on, "off": self.off},
            "targets": [],
            "components": {
                "macro": {
                    "event_type": "none",
                    "phase": "neutral",
                    "available": False,
                    "strength": 0.0,
                },
                "news": {"window_h": 24, "events": []},
            },
            "reason": reason,
            "audit_id": self._next_audit_id(moment),
            "degraded": degraded,
            "active_since": None,
            "active_direction": None,
        }

    @staticmethod
    def _events_payload(track: NewsTrack, targets: list[dict]) -> list[dict]:
        signs_by_event: dict[str, dict[str, int]] = {}
        for target in targets:
            for event_id in track.targets[target["asset_class"]].event_ids:
                signs_by_event.setdefault(event_id, {})[target["asset_class"]] = (
                    2 if target["direction"] == "long" else -2
                )
        return [
            {"event_id": event_id, "signs": signs} for event_id, signs in signs_by_event.items()
        ]

    def _next_audit_id(self, moment: datetime) -> str:
        self._seq += 1
        return f"EG-{moment.strftime('%Y%m%d-%H%M%S')}-{self._seq % 10000:04d}"

    def _persist(self, state: dict, moment: datetime) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        with tmp_path.open("w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_path, self.state_path)

        try:
            self._rotate_audit(moment)
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(state, ensure_ascii=False) + "\n")
        except OSError:
            pass  # 审计失败不阻断门禁主流程（FAIL-OPEN）

    def _rotate_audit(self, moment: datetime) -> None:
        """每天最多执行一次按周归档；异常不阻断。"""
        day = moment.date().isoformat()
        if self._audit_rotated_day == day:
            return
        self._audit_rotated_day = day
        from .audit_rotation import rotate_audit  # noqa: PLC0415 — 延迟导入

        try:
            rotate_audit(self.audit_path, now=moment, retain_days=self.audit_retain_days)
        except Exception:  # noqa: BLE001 — 归档失败不得影响审计追加
            pass
