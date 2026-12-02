#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""29 层 Publisher 适配器（42 层 registry.yaml 的 ``29-event`` 接入点）。

数据源（只读，按优先级）：
1. 29 ``runtime/event_signal_state.json``（P3 标准化 ``event_signal.v1``）；
2. 回退 ``runtime/event_veto_state.json``（VetoState schema 1.1/1.2）。

event_signal 转换：
- 29 已给出 ``direction`` / ``confidence`` / ``expires_at`` / ``payload``，
  适配器只做 Schema 校验、阴影标记与 ``mode`` 注入；
- 过期/非法方向丢弃；同 (source, symbol) 由总线按 ts 去重。

VetoState 回退转换：
- 每个 ``symbol_targets`` 发一条信号；无 symbol_targets 时展开
  ``sector_targets[].symbols``；再回退 ``targets[].symbols``；
- ``direction`` = target.direction（long/short），``confidence`` = strength，
  ``horizon`` = hours，``expires_at`` 优先取 target.expires_at（缺失 → now+4h）；
- 同一 symbol 多方向冲突时保留强度更高者，payload 记录冲突；
- ``mode`` / ``state`` 原样放入 payload 并标 ``shadow = (mode != "live")``，
  消费方自行甄别；适配器不做拦截决策。

fail-open：文件缺失/损坏、``updated_at`` 超过 4h、无有效 target → 回退/``unavailable``，
不阻断总线。

用法：``python3 event_driven_adapter.py [--state PATH] [--signal-state PATH]``
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

_DREAMBUDDY_ROOT = os.environ.get("DREAMBUDDY_ROOT") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
_29_STATE_PATH = os.path.join(
    _DREAMBUDDY_ROOT, "29-事件驱动策略系统", "runtime", "event_veto_state.json"
)
_29_SIGNAL_STATE_PATH = os.path.join(
    _DREAMBUDDY_ROOT, "29-事件驱动策略系统", "runtime", "event_signal_state.json"
)
_42_ROOT = os.path.join(_DREAMBUDDY_ROOT, "42-神经网络交易协调层")

_MAX_AGE_SECONDS = 4 * 3600
_DEFAULT_TTL = timedelta(hours=4)
_VALID_DIRECTIONS = ("long", "short")


def _record_degraded(reason: str, detail: str = "") -> None:
    """P1：event_signal 降级（陈旧/非法/空）写入 42 统一降级审计。"""
    try:
        if _42_ROOT not in sys.path:
            sys.path.insert(0, _42_ROOT)
        from degraded_events import record_degraded_event

        record_degraded_event("42", "29-event", reason, detail)
    except Exception:  # noqa: BLE001 — 审计失败不影响主流程
        pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value):
    """解析 ISO 时间戳（容忍无时区写法，按 UTC 处理）。"""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def load_state(path: str | None = None):
    """只读加载 29 VetoState（fail-open）。返回 ``(state, note)``。"""
    target = path or _29_STATE_PATH
    try:
        if not os.path.exists(target):
            return None, "event_veto_state.json 不存在（fail-open）"
        with open(target, encoding="utf-8") as handle:
            state = json.load(handle)
        if not isinstance(state, dict):
            return None, "event_veto_state 格式非法（fail-open）"
        if _parse_ts(state.get("updated_at")) is None:
            return None, "event_veto_state 缺 updated_at（fail-open）"
        return state, None
    except Exception as exc:  # noqa: BLE001
        return None, "加载失败（fail-open）: {}".format(exc)


def load_signal_state(path: str | None = None):
    """只读加载 29 ``event_signal_state.json``（fail-open）。"""
    target = path or _29_SIGNAL_STATE_PATH
    try:
        if not os.path.exists(target):
            return None, "event_signal_state.json 不存在（fail-open）"
        with open(target, encoding="utf-8") as handle:
            state = json.load(handle)
        if not isinstance(state, dict) or not isinstance(state.get("signals"), list):
            return None, "event_signal_state 格式非法（fail-open）"
        if _parse_ts(state.get("updated_at")) is None:
            return None, "event_signal_state 缺 updated_at（fail-open）"
        return state, None
    except Exception as exc:  # noqa: BLE001
        return None, "加载失败（fail-open）: {}".format(exc)


def build_signals_from_event_signal_state(state: dict, now: datetime | None = None) -> list[dict]:
    """29 ``event_signal`` → 42 SignalSchema；过期/非法方向丢弃。"""
    moment = now or _now()
    mode = str(state.get("mode") or "shadow")
    shadow = mode != "live"
    signals: list[dict] = []
    for item in state.get("signals") or []:
        if not isinstance(item, dict):
            continue
        direction = str(item.get("direction") or "").lower()
        if direction not in ("long", "short", "neutral"):
            continue
        expires = _parse_ts(item.get("expires_at"))
        if expires is None or expires <= moment:
            continue
        payload = dict(item.get("payload") or {})
        payload.setdefault("schema_version", "event_signal.v1")
        payload["mode"] = mode
        payload["shadow"] = shadow
        payload["state_updated_at"] = state.get("updated_at")
        symbol = str(item.get("symbol") or payload.get("bucket") or "MACRO").strip() or "MACRO"
        confidence = max(0.0, min(1.0, _as_float(item.get("confidence"))))
        source = str(item.get("source") or "29-event")
        signal_id = item.get("signal_id") or "sig_29-event_{}_{}".format(
            re.sub(r"[^A-Za-z0-9]+", "_", symbol), moment.strftime("%Y%m%d")
        )
        signals.append(
            {
                "signal_id": signal_id,
                "source": source,
                "ts": item.get("ts") or moment.isoformat(),
                "symbol": symbol,
                "direction": direction,
                "confidence": round(confidence, 4),
                "horizon": item.get("horizon") or "hours",
                "risk_exposure_hint": round(
                    max(0.0, min(1.0, _as_float(item.get("risk_exposure_hint")))), 4
                ),
                "expires_at": expires.isoformat(),
                "payload": payload,
            }
        )
    return signals


def _target_rows(state: dict) -> list[dict]:
    """按 symbol_targets → sector_targets → targets 的优先级展开候选。"""
    rows: list[dict] = []
    for target in state.get("symbol_targets") or []:
        if not isinstance(target, dict):
            continue
        symbol = str(target.get("symbol") or "").strip()
        if symbol:
            rows.append({**target, "symbol": symbol, "layer": "symbol"})
    if rows:
        return rows

    for target in state.get("sector_targets") or []:
        if not isinstance(target, dict):
            continue
        for symbol in target.get("symbols") or []:
            symbol = str(symbol or "").strip()
            if symbol:
                rows.append({**target, "symbol": symbol, "layer": "sector"})
    if rows:
        return rows

    for target in state.get("targets") or []:
        if not isinstance(target, dict):
            continue
        for symbol in target.get("symbols") or []:
            symbol = str(symbol or "").strip()
            if symbol:
                rows.append({**target, "symbol": symbol, "layer": "class"})
    return rows


def build_signals(state: dict, now: datetime | None = None) -> list[dict]:
    """VetoState → SignalSchema 列表（同一 symbol 冲突保留强度更高者）。"""
    moment = now or _now()
    mode = str(state.get("mode") or "shadow")
    shadow = mode != "live"
    chosen: dict[str, dict] = {}
    conflicts: dict[str, list[str]] = {}

    for row in _target_rows(state):
        direction = str(row.get("direction") or "").lower()
        if direction not in _VALID_DIRECTIONS:
            continue
        expires = _parse_ts(row.get("expires_at")) or (moment + _DEFAULT_TTL)
        if expires <= moment:
            continue
        strength = max(0.0, min(1.0, _as_float(row.get("strength"))))
        symbol = row["symbol"]
        candidate = {
            "signal_id": "sig_29-event_{}_{}".format(
                re.sub(r"[^A-Za-z0-9]+", "_", symbol), moment.strftime("%Y%m%d")
            ),
            "source": "29-event",
            "ts": moment.isoformat(),
            "symbol": symbol,
            "direction": direction,
            "confidence": round(strength, 4),
            "horizon": "hours",
            "risk_exposure_hint": round(strength, 4),
            "expires_at": expires.isoformat(),
            "payload": {
                "mode": mode,
                "state": state.get("state"),
                "shadow": shadow,
                "layer": row.get("layer"),
                "sector_id": row.get("sector_id"),
                "asset_class": row.get("asset_class"),
                "event_ids": row.get("event_ids") or [],
                "evidence": row.get("evidence") or {},
                "veto_audit_id": state.get("audit_id"),
                "state_updated_at": state.get("updated_at"),
            },
        }
        previous = chosen.get(symbol)
        if previous and previous["direction"] != direction:
            conflicts.setdefault(symbol, [previous["direction"]])
            conflicts[symbol].append(direction)
            if previous["confidence"] >= candidate["confidence"]:
                continue
        chosen[symbol] = candidate

    for symbol, directions in conflicts.items():
        if symbol in chosen:
            chosen[symbol]["payload"]["direction_conflict"] = sorted(set(directions))
    return sorted(chosen.values(), key=lambda item: item["confidence"], reverse=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 VetoState/event_signal → 42 SignalBus 适配器")
    parser.add_argument("--state", default=None, help="覆盖 VetoState 路径")
    parser.add_argument("--signal-state", default=None, help="覆盖 event_signal_state 路径")
    args = parser.parse_args([] if argv is None else argv)

    # 优先消费 P3 标准化 event_signal；缺失/陈旧/空 → 回退 VetoState（兼容旧链路）。
    signal_state, signal_note = load_signal_state(args.signal_state)
    signals: list[dict] = []
    origin = None
    mode = None
    state_name = None
    if signal_state is not None:
        updated = _parse_ts(signal_state.get("updated_at"))
        age = (_now() - updated).total_seconds() if updated else None
        if age is not None and age <= _MAX_AGE_SECONDS:
            signals = build_signals_from_event_signal_state(signal_state)
            if signals:
                origin = "event_signal"
                mode = signal_state.get("mode")
                state_name = signal_state.get("state")
            else:
                _record_degraded("event_signal_empty", signal_note)
        else:
            _record_degraded(
                "event_signal_stale",
                f"age={age:.0f}s" if age is not None else "missing updated_at",
            )
            signal_note = "event_signal_state 超过 4h，回退 VetoState"
    elif signal_note and ("格式非法" in signal_note or "缺 updated_at" in signal_note):
        _record_degraded("event_signal_invalid", signal_note)

    state = None
    note = signal_note
    if not signals:
        state, note = load_state(args.state)
        if state is None:
            print(
                json.dumps(
                    {"status": "unavailable", "reason": note, "signal_note": signal_note},
                    ensure_ascii=False,
                )
            )
            return 1

        updated = _parse_ts(state.get("updated_at"))
        age = (_now() - updated).total_seconds() if updated else None
        if age is not None and age > _MAX_AGE_SECONDS:
            _record_degraded("veto_state_stale", f"age={age:.0f}s")
            print(
                json.dumps(
                    {
                        "status": "stale",
                        "reason": "VetoState 超过 4h，不发布",
                        "age_seconds": round(age, 1),
                    },
                    ensure_ascii=False,
                )
            )
            return 1

        signals = build_signals(state)
        if signals:
            origin = "veto_state"
            mode = state.get("mode")
            state_name = state.get("state")

    if not signals:
        print(
            json.dumps(
                {
                    "status": "unavailable",
                    "reason": "29 无有效 target/signal（origin={}）".format(origin),
                },
                ensure_ascii=False,
            )
        )
        return 1

    if _42_ROOT not in sys.path:
        sys.path.insert(0, _42_ROOT)
    from signal_bus import SignalBus  # noqa: E402

    bus = SignalBus()
    results = [bus.publish(signal) for signal in signals]
    bus.flush()
    print(
        json.dumps(
            {
                "published": len(signals),
                "accepted": sum(1 for item in results if item.get("status") == "accepted"),
                "symbols": [signal["symbol"] for signal in signals],
                "origin": origin,
                "mode": mode,
                "state": state_name,
                "bus_signal_count": bus.snapshot()["signal_count"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
