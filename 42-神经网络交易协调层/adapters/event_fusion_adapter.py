#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""29 时序融合预测 → 42 SignalBus 独立 shadow publisher。

只读 29 ``runtime/event_fusion_state.json``；不读取、回退或删除旧
``29-event`` 信号。快照由 29 夜间任务每日刷新，文件级最大年龄为 25h；
每条信号仍须携带严格未过期的 ``expires_at``。

用法：``python3 event_fusion_adapter.py [--state PATH] [--out PATH]``
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from datetime import datetime, timezone

_DREAMBUDDY_ROOT = os.environ.get("DREAMBUDDY_ROOT") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
_29_FUSION_STATE_PATH = os.path.join(
    _DREAMBUDDY_ROOT, "29-事件驱动策略系统", "runtime", "event_fusion_state.json"
)
_42_ROOT = os.path.join(_DREAMBUDDY_ROOT, "42-神经网络交易协调层")

_MAX_AGE_SECONDS = 25 * 3600
_SOURCE = "29-event-fusion"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value):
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
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def load_state(path: str | None = None):
    """只读加载融合快照；格式、schema、mode 或时间字段非法时 fail-open。"""
    target = path or _29_FUSION_STATE_PATH
    try:
        if not os.path.exists(target):
            return None, "event_fusion_state.json 不存在（fail-open）"
        with open(target, encoding="utf-8") as handle:
            state = json.load(handle)
        if not isinstance(state, dict) or not isinstance(state.get("signals"), list):
            return None, "event_fusion_state 格式非法（fail-open）"
        if state.get("schema_version") != "event_fusion.v1":
            return None, "event_fusion_state schema 非 event_fusion.v1（fail-open）"
        if state.get("mode") != "shadow":
            return None, "event_fusion_state mode 非 shadow（fail-open）"
        if _parse_ts(state.get("updated_at")) is None:
            return None, "event_fusion_state 缺 updated_at（fail-open）"
        return state, None
    except Exception as exc:  # noqa: BLE001
        return None, "加载失败（fail-open）: {}".format(exc)


def build_signals(state: dict, now: datetime | None = None) -> list[dict]:
    """融合 event_signal → 42 SignalSchema；逐条严格校验 expires_at。"""
    moment = now or _now()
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
        raw_payload = item.get("payload")
        if raw_payload is not None and not isinstance(raw_payload, dict):
            continue
        payload = dict(raw_payload or {})
        payload.setdefault("schema_version", "event_signal.v1")
        payload["mode"] = "shadow"
        payload["shadow"] = True
        payload["gate_mode"] = "shadow"
        payload["veto_active"] = False
        payload["state_updated_at"] = state.get("updated_at")

        symbol = str(item.get("symbol") or payload.get("bucket") or "MACRO").strip() or "MACRO"
        confidence = max(0.0, min(1.0, _as_float(item.get("confidence"))))
        risk_hint = max(0.0, min(1.0, _as_float(item.get("risk_exposure_hint"))))
        bias = _as_float(payload.get("direction_bias"), default=None)
        if bias is not None:
            risk_hint = min(risk_hint, abs(bias))
        signal_id = item.get("signal_id") or "sig_{}_{}_{}".format(
            _SOURCE, re.sub(r"[^A-Za-z0-9]+", "_", symbol), moment.strftime("%Y%m%d")
        )
        signals.append(
            {
                "signal_id": signal_id,
                "source": _SOURCE,
                "ts": item.get("ts") or moment.isoformat(),
                "symbol": symbol,
                "direction": direction,
                "confidence": round(confidence, 4),
                "horizon": "days",
                "risk_exposure_hint": round(risk_hint, 4),
                "expires_at": expires.isoformat(),
                "payload": payload,
                "shadow": True,
            }
        )
    return signals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 融合预测 → 42 SignalBus shadow 适配器")
    parser.add_argument("--state", default=None, help="覆盖 event_fusion_state 路径")
    parser.add_argument("--out", default=None, help="覆盖 bus_state 输出路径（测试用）")
    args = parser.parse_args(argv)

    moment = _now()
    state, note = load_state(args.state)
    if state is None:
        print(json.dumps({"status": "unavailable", "reason": note}, ensure_ascii=False))
        return 1

    updated = _parse_ts(state.get("updated_at"))
    age = (moment - updated).total_seconds()
    if age > _MAX_AGE_SECONDS:
        print(
            json.dumps(
                {
                    "status": "stale",
                    "reason": "event_fusion_state 超过 25h，不发布",
                    "age_seconds": round(age, 1),
                },
                ensure_ascii=False,
            )
        )
        return 1

    signals = build_signals(state, now=moment)
    if not signals:
        print(
            json.dumps(
                {"status": "unavailable", "reason": "无有效融合信号（fail-open）"},
                ensure_ascii=False,
            )
        )
        return 1

    if _42_ROOT not in sys.path:
        sys.path.insert(0, _42_ROOT)
    from signal_bus import SignalBus  # noqa: E402

    bus = SignalBus(state_path=args.out) if args.out else SignalBus()
    results = [bus.publish(signal) for signal in signals]
    snapshot = bus.flush()
    accepted = sum(1 for result in results if result.get("status") == "accepted")
    print(
        json.dumps(
            {
                "status": "ok" if accepted == len(signals) else "partial",
                "published": len(signals),
                "accepted": accepted,
                "symbols": [signal["symbol"] for signal in signals],
                "source": _SOURCE,
                "mode": "shadow",
                "bus_signal_count": snapshot["signal_count"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if accepted == len(signals) else 1


if __name__ == "__main__":
    sys.exit(main())
