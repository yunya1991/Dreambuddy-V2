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

import hashlib
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from .direction_strength import DirectionStrength, FusedClass
from .event_arbiter import arbitrate
from .event_arbiter_adapter import build_asset_impacts, build_proposals
from .event_tag import strength_multiplier_from
from .news_event_source import NewsTarget, NewsTrack
from .sector_map import (
    load_thresholds,
)
from .technical_confirm import confirm_event

__all__ = ["EventGateRunner", "default_state_path"]

SCHEMA_VERSION = "1.5"
ARBITER_VERSION = "v0.2"
DEFAULT_ON = 0.75
DEFAULT_OFF = 0.55
DEFAULT_CLOSE_ON = 0.85  # 分档：更高强度才平逆向仓（先验，待回放标定）
DEFAULT_STALE_AFTER_S = 1800
DEFAULT_HALF_LIFE_H = 24.0

# G-04 政策底→市场底冷却（周期 RESEARCH §4.3；单位为交易日，简化日历不含节假日）
POLICY_COOLDOWN_DAYS = 10
POLICY_REENTRY_WATCH = (20, 60)
SECOND_BOTTOM_REARM_DAYS = 60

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
    # G-03：A 股桶已进矩阵，但指数 K 线数据缺口（G-14），暂不下发具体标的
    "cn_equity": [],
}


def default_state_path() -> Path:
    return Path(__file__).resolve().parents[1] / "runtime" / "event_veto_state.json"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _env_bool(value: Any) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _trading_days_between(start: Any, end: datetime) -> int:
    """start → end 的交易日数（Mon-Fri，不含起始日、含结束日；简化日历）。"""
    first = _parse_ts(start)
    if first is None:
        return 0
    day = first.date()
    last = end.date()
    if last <= day:
        return 0
    count = 0
    while day < last:
        day += timedelta(days=1)
        if day.weekday() < 5:
            count += 1
    return count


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
        close_on: float = DEFAULT_CLOSE_ON,
        stale_after_s: float = DEFAULT_STALE_AFTER_S,
        half_life_h: float = DEFAULT_HALF_LIFE_H,
        mode: str = "shadow",
        notifier: Callable[[dict], None] | None = None,
        regime_provider: Callable[[datetime], dict] | None = None,
        tech_provider: Callable[[NewsTrack], dict] | None = None,
        rhythm_provider: Callable[[NewsTrack], dict] | None = None,
        positioning_provider: Callable[[str], dict] | None = None,
        m1_provider: Callable[[NewsTrack, datetime], dict] | None = None,
        macro_provider: Callable[[datetime], dict] | None = None,
        jev_provider: Callable[[dict, dict], dict] | None = None,
        pm_overlay_provider: Callable[[datetime, dict], dict] | None = None,
        sector_enabled: bool = True,
        sector_on: float | None = None,
        sector_off: float | None = None,
        sector_thresholds_path: str | Path | None = None,
        history_provider: Callable[[str, str], dict | None] | None = None,
        history_log_path: str | Path | None = None,
    ) -> None:
        self.state_path = Path(state_path) if state_path else default_state_path()
        self.audit_path = (
            Path(audit_path) if audit_path else self.state_path.parent / "event_gate_audit.jsonl"
        )
        self.on = float(on)
        self.off = float(off)
        self.close_on = float(close_on)
        self.stale_after_s = float(stale_after_s)
        self.half_life_h = float(half_life_h)
        self.mode = str(mode)
        self.arbiter_mode = str(os.getenv("EVENT_ARBITER_MODE", "shadow")).strip().lower()
        self.arbiter_allow_live = _env_bool(os.getenv("EVENT_ARBITER_ALLOW_LIVE"))
        label_path = os.getenv("EVENT_ARBITER_LABEL_PATH")
        self.arbiter_label_path = (
            Path(label_path)
            if label_path
            else self.state_path.parent / "event_arbiter_decisions.jsonl"
        )
        self.notifier = notifier
        self.regime_provider = regime_provider
        self.tech_provider = tech_provider
        self.rhythm_provider = rhythm_provider
        self.positioning_provider = positioning_provider
        self.m1_provider = m1_provider
        self.macro_provider = macro_provider
        self.jev_provider = jev_provider
        self.pm_overlay_provider = pm_overlay_provider
        self.sector_enabled = bool(sector_enabled)
        default_on, default_off, thresholds_degraded = load_thresholds(sector_thresholds_path)
        self.sector_on = float(sector_on if sector_on is not None else default_on)
        self.sector_off = float(sector_off if sector_off is not None else default_off)
        self.sector_thresholds_degraded = thresholds_degraded
        self._seq = 0
        self.audit_retain_days = max(1, int(audit_retain_days))
        self._audit_rotated_day: str | None = None
        self.history_provider = history_provider
        self.history_log_path = (
            Path(history_log_path)
            if history_log_path
            else self.state_path.parent / "history_regulator_log.jsonl"
        )
        self._direction = DirectionStrength(
            on=self.on,
            off=self.off,
            half_life_h=self.half_life_h,
            history_provider=history_provider,
        )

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
        audit_id = self._next_audit_id(moment)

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

        scaled_targets = {
            bucket: self._scale_by_tag(target) for bucket, target in track.targets.items()
        }
        macro_payload = self._macro(moment)
        history_event_types = self._bucket_event_types(track)
        evaluation = self._direction.evaluate(
            scaled_targets,
            macro_view=macro_payload.get("view") or {},  # 宏观日历轨（A4 接线）
            previous=previous,
            now=moment,
            history_event_types=history_event_types,
        )
        state_name = evaluation.state
        regime_context = self._regime_context(moment)
        multiplier = float((regime_context or {}).get("strength_multiplier") or 1.0)
        targets = [
            self._target_payload(fc, scaled_targets.get(fc.asset_class), multiplier, track)
            for fc in evaluation.classes
        ]
        reason_parts.insert(0, evaluation.reason)

        # 宏观轨标注：事前窗口内同向 target 挂 hard_veto（消费端低阈值拦反向开仓）
        macro_component = macro_payload.get("component") or {}
        if macro_component:
            macro_phase = str(macro_component.get("phase") or "")
            macro_dir = str(macro_component.get("direction") or "")
            for item in targets:
                if (
                    macro_phase in ("pre_event", "hard_veto")
                    and macro_dir
                    and str(item.get("direction") or "") == macro_dir
                ):
                    item["hard_veto"] = True
                    item["macro_confidence"] = macro_component.get("confidence")
                    item["chain_trace"] = list(macro_component.get("chain_trace") or [])

        open_block = macro_payload.get("open_block") or {"mode": "none"}
        if open_block.get("mode") in ("both", "long", "short"):
            # both=低置信双向禁开；long/short=PM 事前兜底单边禁开。均只禁开、不平仓
            state_name = "active"
            reason_parts.insert(0, f"macro_open_block: {open_block.get('reason')}")

        # A/B 统一裁决（P1）：shadow 只审计；live 需 ALLOW_LIVE，KILL 可一键回退
        arbiter_result = self._apply_arbiter(
            macro_payload=macro_payload,
            track=track,
            scaled_targets=scaled_targets,
            moment=moment,
            legacy_open_block=open_block,
            audit_id=audit_id,
        )
        if arbiter_result.get("applied"):
            open_block = arbiter_result["open_block"]
            if open_block.get("mode") in ("both", "long", "short", "by_bucket"):
                state_name = "active"
                reason_parts.insert(0, f"arbiter: {open_block.get('reason')}")

        sector_targets, symbol_targets, sector_component = self._sector_payload(
            track, previous, moment
        )
        # 赛道层独立生效：类别层 inactive 但有赛道目标时，顶层状态置 active 以允许拦截
        if (sector_targets or symbol_targets) and state_name == "inactive":
            state_name = "active"
            if sector_component.get("conflict"):
                state_name = "inactive"
            else:
                reason_parts.insert(0, "sector: active")

        components = {
            "macro": macro_component or evaluation.macro,
            "arbiter": arbiter_result["component"],
            "news": {
                "window_h": 24,
                "events": self._events_payload(track, targets),
                "degraded": bool(track.degraded),
                "degraded_reason": str(track.degraded_reason or ""),
                "ingest_stats": dict(track.ingest_stats or {}),
            },
        }
        if regime_context is not None:
            components["regime"] = regime_context
        # PM 事前兜底审计（shadow 也写；enforce 且 apply 时 open_block 已带方向）
        pm_pre_event = macro_payload.get("pm_pre_event")
        if isinstance(pm_pre_event, dict) and pm_pre_event:
            components["pm_pre_event"] = dict(pm_pre_event)
        timing = self._timing_vol(track)
        if timing is not None:
            components["timing_vol"] = timing
        rhythm = self._rhythm(track)
        if rhythm is not None:
            components["vol_linkage"] = rhythm
        m1 = self._m1(track, moment)
        if m1 is not None:
            components["m1"] = m1
        components["sector"] = sector_component
        # §5.8 历史经验调节器审计（未注入 provider → 不写键，VetoState 向后兼容）
        history_component = self._history_component(
            evaluation, history_event_types, moment, audit_id, state_name
        )
        if history_component is not None:
            components["history_regulator"] = history_component
        # jev AI 审核员（Phase C，shadow-only）：只写 components.jev，绝不改变门禁
        if self.jev_provider is not None and macro_component:
            try:
                jev_component = self.jev_provider(
                    dict(macro_component),
                    {"macro": dict(macro_component), "open_block": dict(open_block)},
                )
            except Exception:  # noqa: BLE001 — 模型故障不得阻断门禁
                jev_component = {"verdict": "unavailable", "error": "provider_error"}
            if jev_component:
                components["jev"] = jev_component

        # PM 冲突否决 overlay（SPEC-29 PM 接入事件风控 v0.1）：
        # 始终写 components.pm_overlay 审计；仅 enforce + 非 degraded 才改 open_block / tighten。
        pm_tighten = False
        if self.pm_overlay_provider is not None and macro_component:
            pm_comp = {
                "available": False,
                "degraded": True,
                "reason": "pm_overlay_provider_error",
            }
            try:
                pm_payload = self.pm_overlay_provider(moment, dict(macro_component))
            except Exception:  # noqa: BLE001 — provider 故障不得阻断门禁
                pm_payload = None
            if isinstance(pm_payload, dict):
                pm_comp = pm_payload.get("component") or {
                    "available": False,
                    "degraded": True,
                    "reason": "no_component",
                }
                pm_state = str(pm_payload.get("state") or "off")
                pm_degraded = bool(pm_payload.get("degraded"))
                hint = pm_payload.get("veto_hint") or {}
                hint_mode = str(hint.get("mode") or "none")
                pm_comp.setdefault("state", pm_state)
                if pm_state == "enforce" and not pm_degraded and hint_mode in ("block", "tighten"):
                    hint_reason = str(hint.get("reason") or "")
                    if hint_mode == "block":
                        # 只能 none→both，禁止解除已有封锁（不把 both 改回 none）
                        if open_block.get("mode") != "both":
                            open_block = {"mode": "both", "reason": f"pm_conflict: {hint_reason}"}
                            state_name = "active"
                            reason_parts.insert(0, f"pm_conflict_block: {hint_reason}")
                    else:
                        pm_tighten = True
            components["pm_overlay"] = pm_comp

        state = {
            "schema_version": SCHEMA_VERSION,
            "updated_at": moment.isoformat(),
            "mode": self.mode,
            "state": state_name,
            "thresholds": {"on": self.on, "off": self.off, "close": self.close_on},
            "targets": targets,
            "symbol_targets": symbol_targets,
            "sector_targets": sector_targets,
            "sub_sector_targets": (components.get("arbiter") or {}).get("sub_sector_targets") or [],
            "open_block": open_block,
            "components": components,
            "reason": "; ".join(reason_parts),
            "audit_id": audit_id,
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
                "cap_round": float(rhythm.get("cap_round", 0.30)),
                "on_eff": float(rhythm.get("on_eff", self.on)),
                "max_symbols": int(rhythm.get("max_symbols", 5)),
                "staged": bool(rhythm.get("staged", False)),
                "vol_state_id": rhythm.get("vol_state_id"),
                "linkage_id": rhythm.get("linkage_id"),
                "beta": rhythm.get("beta"),
                "rho": rhythm.get("rho"),
            }

        if pm_tighten:
            state.setdefault("execution_hint", {})["tighten_only"] = True

        # G-06：拥挤度只收紧 size / 分批，不改方向；未注入 provider 时行为不变
        positioning = self._positioning(targets)
        if positioning:
            state["positioning"] = positioning
            hint = state.get("execution_hint")
            if isinstance(hint, dict):
                mults = [
                    float(item.get("size_mult", 1.0))
                    for item in positioning.values()
                    if isinstance(item, dict)
                ]
                if mults:
                    hint["size_mult"] = round(float(hint.get("size_mult", 1.0)) * min(mults), 4)
                    hint["positioning_size_mult"] = round(min(mults), 4)
                crowds = [
                    float(item.get("crowd"))
                    for item in positioning.values()
                    if isinstance(item, dict) and item.get("crowd") is not None
                ]
                if crowds:
                    hint["crowd"] = round(max(crowds), 4)
                if any(
                    bool(item.get("staged"))
                    for item in positioning.values()
                    if isinstance(item, dict)
                ):
                    hint["staged"] = True

        policy_clock = self._advance_policy_clock(previous, track, moment)
        if policy_clock is not None:
            state["policy_clock"] = policy_clock
            # 政策冷却期内不因信号衰减解除门禁：保留上一轮 targets
            if (
                policy_clock.get("cooldown")
                and str((previous or {}).get("state")) == "active"
                and state["state"] != "active"
            ):
                state["state"] = "active"
                state["targets"] = list(previous.get("targets") or [])
                state["active_since"] = previous.get("active_since")
                state["active_direction"] = previous.get("active_direction")
                state["reason"] = "; ".join(
                    part for part in (state.get("reason"), "policy_cooldown") if part
                )

        self._persist(state, moment)
        self._maybe_notify(previous, state)
        return state

    # ---------------------------------------------------------- 内部

    def _advance_policy_clock(
        self, previous: dict | None, track: NewsTrack, moment: datetime
    ) -> dict | None:
        """推进政策冷却钟（G-04）；非政策事件 / 关闭开关 → None（FAIL-OPEN）。"""
        if str(os.environ.get("EVENT_POLICY_CLOCK", "1")) == "0":
            return None

        prev = (previous or {}).get("policy_clock")
        clock = dict(prev) if isinstance(prev, dict) else None
        types = tuple(getattr(track, "policy_event_types", ()) or ())
        kind = None
        if "policy_tightening" in types:
            kind = "policy_tightening"
        elif "policy_support" in types:
            kind = "policy_support"

        if clock is not None:
            days = _trading_days_between(clock.get("since"), moment)
            if days >= SECOND_BOTTOM_REARM_DAYS or (kind and kind != clock.get("kind")):
                # 超过 60 个交易日或政策方向切换 → 重新武装，等待新事件
                clock = None

        if kind:
            if clock is None:
                clock = {
                    "kind": kind,
                    "since": moment.isoformat(),
                    "events": 1,
                    "rearmed": bool(prev),
                }
            else:
                clock["events"] = int(clock.get("events") or 0) + 1

        if clock is None:
            return None

        days = _trading_days_between(clock.get("since"), moment)
        clock["trading_days"] = days
        clock["cooldown"] = days < POLICY_COOLDOWN_DAYS
        clock["reentry_watch"] = POLICY_REENTRY_WATCH[0] <= days <= POLICY_REENTRY_WATCH[1]
        clock.setdefault("rearmed", False)
        return clock

    @staticmethod
    def _scale_by_tag(target: NewsTarget) -> NewsTarget:
        """按事件四维可信度/承接能力缩放脉冲强度（只调强度，不改方向）。

        无四维（credibility=None）→ 原样返回，保持旧行为；FAIL-OPEN。
        """
        if target.credibility is None:
            return target
        multiplier = strength_multiplier_from(
            target.credibility, target.capacity if target.capacity is not None else 0.4
        )
        if multiplier == 1.0:
            return target
        scaled = _clamp(float(target.strength) * multiplier, 0.0, 1.0)
        return replace(target, strength=round(scaled, 6))

    # ---------------------------------------------------------- §5.8 历史调节器

    @staticmethod
    def _bucket_event_types(track: NewsTrack) -> dict[str, str]:
        """桶 → 事件类型（取该桶首个真实事件的 event_type；无则缺省）。"""
        mapping: dict[str, str] = {}
        meta = getattr(track, "event_meta", None) or {}
        for bucket, target in (track.targets or {}).items():
            for event_id in getattr(target, "event_ids", ()) or ():
                item = meta.get(event_id) if isinstance(meta, Mapping) else None
                if isinstance(item, Mapping) and item.get("event_type"):
                    mapping[str(bucket)] = str(item["event_type"])
                    break
        return mapping

    def _history_component(
        self,
        evaluation: Any,
        history_event_types: Mapping[str, str],
        moment: datetime,
        audit_id: str,
        state_name: str,
    ) -> dict | None:
        """把各桶调节器结果压成 components.history_regulator，并写案例留痕。"""
        if self.history_provider is None:
            return None
        by_bucket: dict[str, dict] = {}
        for cls in getattr(evaluation, "all_classes", ()) or ():
            reg = getattr(cls, "history_regulator", None)
            if not isinstance(reg, Mapping):
                continue
            by_bucket[str(cls.asset_class)] = {
                "direction": str(cls.direction),
                "event_type": str(history_event_types.get(cls.asset_class) or ""),
                "multiplier": round(float(reg.get("multiplier") or 1.0), 6),
                "base_strength": reg.get("base_strength"),
                "adjusted_strength": reg.get("adjusted_strength"),
                "final_strength": cls.strength,
                "factors": dict(reg.get("factors") or {}),
                "degraded": bool(reg.get("degraded")),
                "reason": str(reg.get("reason") or ""),
            }
        degraded_count = sum(1 for item in by_bucket.values() if item["degraded"])
        applied_count = sum(
            1 for item in by_bucket.values() if abs(float(item["multiplier"]) - 1.0) > 1e-9
        )
        component = {
            "enabled": True,
            "by_bucket": by_bucket,
            "applied_count": applied_count,
            "degraded_count": degraded_count,
        }
        self._append_history_log(moment, audit_id, state_name, by_bucket)
        return component

    def _append_history_log(
        self,
        moment: datetime,
        audit_id: str,
        state_name: str,
        by_bucket: Mapping[str, Mapping],
    ) -> None:
        """append-only 案例台账：每次 tick 每桶一行，供复盘与反思进化。"""
        if not by_bucket:
            return
        try:
            self.history_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.history_log_path.open("a", encoding="utf-8") as handle:
                for bucket, item in by_bucket.items():
                    row = {
                        "ts": moment.isoformat(),
                        "audit_id": audit_id,
                        "state": state_name,
                        "bucket": str(bucket),
                        **dict(item),
                    }
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass  # 案例留痕失败不阻断门禁（FAIL-OPEN）

    def _maybe_notify(self, previous: dict | None, state: dict) -> None:
        """inactive→active 或首次升入平仓档时推飞书（SPEC §7.4）；失败不影响门禁。"""
        if self.notifier is None:
            return
        if state.get("state") != "active":
            return
        close_on = self.close_on
        if isinstance(state.get("thresholds"), dict):
            try:
                close_on = float(state["thresholds"].get("close", self.close_on))
            except (TypeError, ValueError):
                close_on = self.close_on

        def _close_hit(payload: dict | None) -> bool:
            for key in ("targets", "sector_targets"):
                for item in (payload or {}).get(key) or []:
                    if isinstance(item, dict) and float(item.get("strength") or 0.0) >= close_on:
                        return True
            return False

        prev_state = str((previous or {}).get("state") or "inactive")
        if prev_state == "active":
            # 已在 active：只有首次跨入平仓档才补发一次风险升级预警
            if not (_close_hit(state) and not _close_hit(previous)):
                return
        try:
            self.notifier(state)
        except Exception:  # noqa: BLE001 — 通知失败不阻断状态落盘
            pass

    def _macro(self, moment: datetime) -> dict:
        """宏观日历轨（macro_event_source.evaluate_gate_view）；未注入/异常 → 空轨 FAIL-OPEN。"""
        if self.macro_provider is None:
            return {}
        try:
            payload = self.macro_provider(moment)
        except Exception:  # noqa: BLE001 — 宏观轨故障不得阻断新闻轨
            return {
                "view": {},
                "component": {
                    "available": False,
                    "degraded": True,
                    "reason": "macro_provider_error",
                },
                "open_block": {"mode": "none"},
            }
        return payload if isinstance(payload, dict) else {}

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

    def _m1(self, track: NewsTrack, moment: datetime) -> dict | None:
        """M1 影子概率：只写 ``components.m1`` 供审计，不改方向/强度。

        未注入 → None；provider 异常/非法载荷 → FAIL-OPEN degraded，不阻断门禁。
        """
        if self.m1_provider is None:
            return None
        try:
            payload = self.m1_provider(track, moment)
        except Exception:  # noqa: BLE001 — 模型不可用不得阻断门禁
            return {"available": False, "degraded": True, "reason": "m1_provider_error"}
        if not isinstance(payload, dict):
            return {"available": False, "degraded": True, "reason": "m1_invalid_payload"}
        return payload

    def _positioning(self, targets: list[dict]) -> dict:
        """G-06：按target桶取拥挤度；只含 crowd/size/分批，不含方向。

        未注入 provider → {}（行为与接线前一致）；单桶异常/None → 跳过（FAIL-OPEN）。
        """
        if self.positioning_provider is None:
            return {}
        result: dict[str, dict] = {}
        seen: set[str] = set()
        for target in targets:
            if not isinstance(target, dict):
                continue
            bucket = str(target.get("asset_class") or "")
            if not bucket or bucket in seen:
                continue
            seen.add(bucket)
            try:
                payload = self.positioning_provider(bucket)
            except Exception:  # noqa: BLE001 — 19 DAL 不可用不得阻断门禁
                continue
            if isinstance(payload, dict):
                result[bucket] = payload
        return result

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
        self,
        fused: FusedClass,
        target: NewsTarget | None,
        multiplier: float = 1.0,
        track: NewsTrack | None = None,
    ) -> dict:
        symbols = list(target.symbols) if target is not None else []
        event_ids = list(target.event_ids) if target is not None else []
        strength = max(0.0, min(1.0, float(fused.strength) * float(multiplier or 1.0)))
        tighten_only = bool(target.tighten_only) if target is not None else False
        event_tag = None
        if target is not None and target.credibility is not None:
            event_tag = {
                "actor": target.actor,
                "surprise": target.surprise,
                "credibility": target.credibility,
                "capacity": target.capacity,
                "quality": target.quality,
                "tighten_only": tighten_only,
                "notes": list(target.tag_notes),
            }
        payload = {
            "asset_class": fused.asset_class,
            "direction": fused.direction,
            "strength": round(strength, 6),
            "tighten_only": tighten_only,
            "event_tag": event_tag,
            "tech_confirm": self._tech_confirm(track, target, fused),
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
        if fused.history_regulator is not None:
            payload["history_regulator"] = {
                "multiplier": fused.history_multiplier,
                "base_strength": fused.history_regulator.get("base_strength"),
                "adjusted_strength": fused.history_regulator.get("adjusted_strength"),
                "degraded": bool(fused.history_regulator.get("degraded")),
                "reason": str(fused.history_regulator.get("reason") or ""),
            }
        return payload

    @staticmethod
    def _tech_confirm(
        track: NewsTrack | None, target: NewsTarget | None, fused: FusedClass
    ) -> dict:
        """低置信度辅助标签：事件后 MA20+量能确认，仅审计，不改方向/强度/执行。"""
        unavailable = {"available": False, "confirmed": None, "reason": "no_target"}
        if track is None or target is None:
            return unavailable
        if fused.direction not in ("long", "short"):
            return {"available": False, "confirmed": None, "reason": "no_direction"}
        meta = getattr(track, "event_meta", None) or {}
        stamps: list[datetime] = []
        for event_id in target.event_ids:
            item = meta.get(event_id)
            if not isinstance(item, dict):
                continue
            moment = _parse_ts(item.get("published_at"))
            if moment is not None:
                stamps.append(moment)
        if not stamps:
            return {"available": False, "confirmed": None, "reason": "no_event_time"}
        direction = 1 if fused.direction == "long" else -1
        result = confirm_event(fused.asset_class, max(stamps), direction)
        if not result.get("available"):
            return {
                "available": False,
                "confirmed": None,
                "reason": str(result.get("reason") or "unavailable"),
            }
        vol_ratio = result.get("vol_ratio")
        return {
            "available": True,
            "confirmed": bool(result.get("confirmed")),
            "reason": "ok",
            "vol_ratio": round(float(vol_ratio), 4) if vol_ratio is not None else None,
            "above_ma": result.get("above_ma"),
            "entry_ts": result.get("entry_ts"),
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
            "open_block": {"mode": "none"},
            "thresholds": {"on": self.on, "off": self.off, "close": self.close_on},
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
            news_target = track.targets.get(target["asset_class"])
            if news_target is None:
                continue  # 宏观轨独有桶：无新闻事件可留痕
            for event_id in news_target.event_ids:
                signs_by_event.setdefault(event_id, {})[target["asset_class"]] = (
                    2 if target["direction"] == "long" else -2
                )
        rows: list[dict] = []
        for event_id, signs in signs_by_event.items():
            row = {"event_id": event_id, "signs": signs}
            meta = track.event_meta.get(event_id) if isinstance(track.event_meta, dict) else None
            if isinstance(meta, dict):
                for key in (
                    "title",
                    "event_type",
                    "sub_type",
                    "importance",
                    "published_at",
                    "source_count",
                ):
                    if meta.get(key) is not None:
                        row[key] = meta[key]
            rows.append(row)
        return rows

    def _next_audit_id(self, moment: datetime) -> str:
        self._seq += 1
        return f"EG-{moment.strftime('%Y%m%d-%H%M%S')}-{self._seq % 10000:04d}"

    # ---------------------------------------------------------- 赛道层

    def _sector_payload(
        self,
        track: NewsTrack,
        previous: dict | None,
        moment: datetime,
    ) -> tuple[list[dict], list[dict], dict]:
        """合并赛道候选与上一轮（滞回），返回 (sector_targets, symbol_targets, component)。"""
        component = {
            "available": self.sector_enabled,
            "conflict": False,
            "degraded": self.sector_thresholds_degraded,
            "thresholds": {"on": self.sector_on, "off": self.sector_off},
            "as_of": moment.isoformat(),
        }
        if not self.sector_enabled:
            return [], [], component

        previous_targets = [
            item
            for item in ((previous or {}).get("sector_targets") or [])
            if isinstance(item, dict)
        ]
        candidates = [
            item for item in (getattr(track, "sector_targets", ()) or ()) if isinstance(item, dict)
        ]
        active: list[dict] = []
        for item in candidates:
            if not self._target_fresh(item, moment):
                continue
            if float(item.get("strength") or 0.0) >= self.sector_on:
                active.append(item)
        active_ids = {str(item.get("sector_id")) for item in active}
        for item in previous_targets:
            if str(item.get("sector_id")) in active_ids:
                continue
            if not self._target_fresh(item, moment):
                continue
            if float(item.get("strength") or 0.0) >= self.sector_off:
                active.append(item)

        # 同一标的命中相反方向 → 赛道层冲突，本轮整层放行（不影响类别层）
        directions: dict[str, set[str]] = {}
        for item in active:
            for symbol in item.get("symbols") or []:
                directions.setdefault(str(symbol), set()).add(str(item.get("direction")))
        if any(len(value) > 1 for value in directions.values()):
            component["conflict"] = True
            component["reason"] = "sector_conflict"
            return [], [], component

        symbols: list[dict] = []
        for item in getattr(track, "symbol_targets", ()) or ():
            if not isinstance(item, dict) or not self._target_fresh(item, moment):
                continue
            if float(item.get("strength") or 0.0) >= self.sector_on:
                symbols.append(item)
        return active, symbols, component

    @staticmethod
    def _target_fresh(item: dict, moment: datetime) -> bool:
        expires = _parse_ts(item.get("expires_at"))
        return expires is None or expires > moment

    # ---------------------------------------------------------- A/B 裁决

    def _apply_arbiter(
        self,
        *,
        macro_payload: dict,
        track: NewsTrack,
        scaled_targets: dict,
        moment: datetime,
        legacy_open_block: dict,
        audit_id: str,
    ) -> dict:
        """A/B 统一裁决：shadow 只审计，live 才替换 open_block。FAIL-OPEN。"""
        killed = _env_bool(os.getenv("EVENT_ARBITER_KILL"))
        component: dict[str, Any] = {
            "mode": self.arbiter_mode,
            "version": ARBITER_VERSION,
            "applied": False,
            "killed": killed,
            "proposals": [],
            "decision": {},
            "asset_impacts": [],
        }
        if killed:
            component["reason"] = "killed"
            self._write_arbiter_labels(
                component, moment, audit_id=audit_id, applied=False, killed=True
            )
            return {"applied": False, "open_block": legacy_open_block, "component": component}

        try:
            proposals = build_proposals(
                macro_payload, track, scaled_targets, moment, threshold_on=self.on
            )
            impacts = build_asset_impacts(macro_payload, track, scaled_targets, moment)
            decision = arbitrate(proposals, moment)
        except Exception as exc:  # noqa: BLE001 — 裁决失败回退 legacy（FAIL-OPEN）
            component["error"] = type(exc).__name__
            component["reason"] = "arbiter_error"
            self._write_arbiter_labels(
                component,
                moment,
                audit_id=audit_id,
                applied=False,
                error=type(exc).__name__,
            )
            return {"applied": False, "open_block": legacy_open_block, "component": component}

        live = self.arbiter_mode == "live" and self.arbiter_allow_live
        if self.arbiter_mode == "live" and not self.arbiter_allow_live:
            component["reason"] = "live_blocked_by_flag"
        guarded = False
        if live:
            new_block, guarded = self._guard_legacy_block(
                self._block_from_decision(decision, audit_id), legacy_open_block
            )
        else:
            new_block = legacy_open_block
        component.update(
            {
                "decision": decision,
                "proposals": decision.get("proposals") or [],
                "asset_impacts": impacts,
                "open_block": new_block,
                "applied": live,
                "legacy_guarded": guarded,
            }
        )
        # 子板块层（默认 off）：只增字段，12 桶 asset_impacts 不变
        self._attach_sub_sector(component, macro_payload, track, scaled_targets, moment)
        self._write_arbiter_labels(component, moment, audit_id=audit_id, applied=live)
        return {"applied": live, "open_block": new_block, "component": component}

    def _attach_sub_sector(
        self,
        component: dict,
        macro_payload: dict,
        track: NewsTrack,
        scaled_targets: dict,
        moment: datetime,
    ) -> None:
        """计算并挂载子板块影响/目标；off 时不写任何键（字节级兼容）。FAIL-OPEN。"""
        from .sub_sector_wiring import (
            sub_sector_impacts_if_enabled,
            sub_sector_mode,
            sub_sector_targets_from_impacts,
        )

        mode = sub_sector_mode()
        if mode == "off":
            return
        impacts = sub_sector_impacts_if_enabled(macro_payload, track, scaled_targets, moment)
        targets = sub_sector_targets_from_impacts(impacts)
        inherited = sum(1 for row in impacts if row.get("inherit"))
        component["sub_sector_impacts"] = impacts
        component["sub_sector_targets"] = targets
        component["sub_sector"] = {
            "mode": mode,
            "schema_version": "1.5",
            "impacts": len(impacts),
            "targets": len(targets),
            "inherit": inherited,
            "registered": sum(1 for row in impacts if row.get("reason_code") == "registered"),
            "no_tradable_member": sum(
                1 for row in impacts if row.get("reason_code") == "no_tradable_member"
            ),
            "unregistered": sum(1 for row in impacts if row.get("reason_code") == "unregistered"),
            "conflict": False,
            "degraded": not bool(impacts),
        }

    def _guard_legacy_block(
        self, new_block: dict, legacy: dict, audit_id: str = ""
    ) -> tuple[dict, bool]:
        """live 下裁决器只能加严/细化，不得解除 legacy 封锁（安全护栏）。"""
        legacy_mode = str(legacy.get("mode") or "none")
        new_mode = str(new_block.get("mode") or "none")
        if legacy_mode not in ("both", "long", "short"):
            return new_block, False
        if new_mode == "none":
            return {
                **legacy,
                "reason": legacy.get("reason") or "legacy_kept",
                "guarded_by": "legacy",
            }, True
        if legacy_mode == "both" and new_mode != "both":
            return {
                **legacy,
                "reason": "legacy_both_kept",
                "guarded_by": "legacy",
            }, True
        if (
            legacy_mode in ("long", "short")
            and new_mode in ("long", "short")
            and new_mode != legacy_mode
        ):
            merged = {
                **legacy,
                "mode": "both",
                "reason": "legacy_direction_conflict",
                "buckets": legacy.get("buckets") or new_block.get("buckets") or [],
                "guarded_by": "legacy",
                "decision_id": self._decision_id(
                    audit_id, "", "both", "legacy_direction_conflict", legacy.get("expires_at")
                ),
            }
            return merged, True
        return new_block, False

    def _block_from_decision(self, decision: dict, audit_id: str) -> dict:
        """把裁决结果转成 VetoState.open_block（支持 by_bucket）。"""
        by_bucket = decision.get("by_bucket") or {}
        if by_bucket:
            entries: dict[str, dict] = {}
            for bucket, item in by_bucket.items():
                block = item.get("open_block") or {}
                mode = str(block.get("mode") or "none")
                if mode not in ("both", "long", "short"):
                    continue
                entries[str(bucket)] = {
                    "mode": mode,
                    "reason": str(block.get("reason") or ""),
                    "class": str(block.get("class") or ""),
                    "tier": str(block.get("tier") or ""),
                    "expires_at": block.get("expires_at"),
                    "decision_id": self._decision_id(
                        audit_id,
                        str(bucket),
                        mode,
                        block.get("reason"),
                        block.get("expires_at"),
                    ),
                }
            if not entries:
                return {
                    "mode": "none",
                    "reason": "arbiter_none",
                    "decision_id": self._decision_id(audit_id, "", "none", "", ""),
                }
            modes = {entry["mode"] for entry in entries.values()}
            if len(modes) == 1:
                mode = modes.pop()
                first = entries[sorted(entries)[0]]
                return {
                    **first,
                    "mode": mode,
                    "buckets": sorted(entries),
                    "by_bucket": entries,
                    "decision_id": self._decision_id(
                        audit_id, "", mode, first.get("reason"), first.get("expires_at")
                    ),
                }
            return {
                "mode": "by_bucket",
                "reason": "per_bucket",
                "buckets": [],
                "by_bucket": entries,
                "decision_id": self._decision_id(audit_id, "", "by_bucket", "per_bucket", ""),
            }

        block = decision.get("open_block") or {}
        mode = str(block.get("mode") or "none")
        if mode not in ("both", "long", "short"):
            return {
                "mode": "none",
                "reason": str(block.get("reason") or "arbiter_none"),
                "decision_id": self._decision_id(audit_id, "", "none", "", ""),
            }
        return {
            **block,
            "decision_id": self._decision_id(
                audit_id, "", mode, block.get("reason"), block.get("expires_at")
            ),
        }

    @staticmethod
    def _decision_id(audit_id: str, bucket: str, mode: str, reason: Any, expires: Any) -> str:
        raw = f"{audit_id}|{bucket}|{mode}|{reason or ''}|{expires or ''}|{ARBITER_VERSION}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def _write_arbiter_labels(
        self,
        component: dict,
        moment: datetime,
        *,
        audit_id: str,
        applied: bool,
        killed: bool = False,
        error: str = "",
    ) -> None:
        """append-only 决策标签（供回溯统计；失败不阻断门禁）。"""
        decision = component.get("decision") or {}
        by_bucket = decision.get("by_bucket") or {}
        impacts = component.get("asset_impacts") or []
        base = {
            "ts": moment.isoformat(),
            "audit_id": audit_id,
            "arbiter_version": ARBITER_VERSION,
            "arbiter_mode": self.arbiter_mode,
            "applied": bool(applied),
            "killed": bool(killed),
            "error": error,
            "legacy_guarded": bool(component.get("legacy_guarded")),
            "final_mode": str((component.get("open_block") or {}).get("mode") or "none"),
        }
        rows: list[dict] = []
        if by_bucket:
            for bucket, item in by_bucket.items():
                block = item.get("open_block") or {}
                mode = str(block.get("mode") or "none")
                rows.append(
                    {
                        **base,
                        "bucket": str(bucket),
                        "mode": mode,
                        "reason": str(block.get("reason") or component.get("reason") or ""),
                        "class": str(block.get("class") or ""),
                        "tier": str(block.get("tier") or ""),
                        "expires_at": block.get("expires_at"),
                        "decision_id": self._decision_id(
                            audit_id,
                            str(bucket),
                            mode,
                            block.get("reason"),
                            block.get("expires_at"),
                        ),
                        "rules_fired": block.get("rules_fired")
                        or decision.get("rules_fired")
                        or [],
                        "dominant": decision.get("dominant"),
                        "asset_impacts": impacts,
                    }
                )
        else:
            block = decision.get("open_block") or {}
            mode = str(block.get("mode") or "none")
            rows.append(
                {
                    **base,
                    "bucket": "",
                    "mode": mode,
                    "reason": str(block.get("reason") or component.get("reason") or ""),
                    "class": str(block.get("class") or ""),
                    "tier": str(block.get("tier") or ""),
                    "expires_at": block.get("expires_at"),
                    "decision_id": self._decision_id(
                        audit_id, "", mode, block.get("reason"), block.get("expires_at")
                    ),
                    "rules_fired": decision.get("rules_fired") or [],
                    "dominant": decision.get("dominant"),
                    "asset_impacts": impacts,
                }
            )
        try:
            self.arbiter_label_path.parent.mkdir(parents=True, exist_ok=True)
            with self.arbiter_label_path.open("a", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass  # 标签失败不阻断门禁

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
