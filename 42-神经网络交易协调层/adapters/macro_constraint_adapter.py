#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""40 全局宏观约束 Publisher（42 registry: 40-macro-constraint）。

职责（SPEC v0.4 §3.4）：
- 只读 40 产出物 macro_constraint.json，不侵入 40 系统；
- 发布 source=40-macro-constraint、role=constraint、family=40-family 的信号；
- 约束不产方向票：direction 恒为 neutral，caps 放在 payload 供 13/23/50 只收紧消费；
- fail-open：文件缺失/损坏/schema 非法 → unavailable，不阻断总线；
- 文件已过期（expires_at 已过）→ 不发布（消费者按自身 fail-safe 保持上次约束）。

开关：
- MACRO_CONSTRAINT_PATH：约束文件路径（默认 40/macro_constraint.json）
- MACRO_CONSTRAINT_ENFORCE=1 时 shadow=false，否则 shadow=true（P0 只记录不生效）

用法：python3 macro_constraint_adapter.py
"""

import json
import os
import sys
from datetime import datetime, timezone

_DREAMBUDDY_ROOT = os.environ.get("DREAMBUDDY_ROOT") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
_42_ROOT = os.path.join(_DREAMBUDDY_ROOT, "42-神经网络交易协调层")

_MACRO_CONSTRAINT_PATH = os.path.join(
    _DREAMBUDDY_ROOT, "40-周期神经网络系统", "macro_constraint.json"
)
SCHEMA = "macro_constraint.v1"
SOURCE = "40-macro-constraint"


def _parse_ts(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def load_constraint(path: str = None) -> dict:
    """只读加载 40 约束文件（fail-open 返回 {available: False}）。"""
    path = path or os.environ.get("MACRO_CONSTRAINT_PATH") or _MACRO_CONSTRAINT_PATH
    try:
        if not os.path.exists(path):
            return {"available": False, "note": "macro_constraint.json 不存在（fail-open）"}
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "note": "加载失败（fail-open）: {}".format(exc)}

    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return {"available": False, "note": "macro_constraint schema 非法（fail-open）"}
    if not isinstance(data.get("caps"), dict):
        return {"available": False, "note": "macro_constraint 缺少 caps（fail-open）"}
    if _parse_ts(data.get("generated_at")) is None or _parse_ts(data.get("expires_at")) is None:
        return {"available": False, "note": "macro_constraint 时间字段非法（fail-open）"}
    return data


def build_signal(constraint: dict, now: datetime = None) -> dict:
    """约束 → 统一 SignalSchema。已过期返回 None；direction 恒 neutral。"""
    now = now or datetime.now(timezone.utc)
    expires_at = constraint.get("expires_at")
    if _parse_ts(expires_at) is None or _parse_ts(expires_at) <= now:
        return None

    generated_at = constraint.get("generated_at")
    gen_dt = _parse_ts(generated_at)
    caps = constraint.get("caps") or {}
    try:
        gross = float(caps.get("gross_exposure_pct", 0.0))
        confidence = float(constraint.get("confidence", 0.0))
    except (TypeError, ValueError):
        gross, confidence = 0.0, 0.0
    confidence = max(0.0, min(1.0, confidence))
    stale = bool(constraint.get("stale"))

    return {
        "signal_id": "sig_{}_MACRO_{}".format(SOURCE, gen_dt.strftime("%Y%m%dT%H%M%S")),
        "source": SOURCE,
        "ts": generated_at,
        "symbol": "MACRO",
        "direction": "neutral",  # 约束不产方向票，只进包络
        "confidence": confidence,
        "horizon": "days",
        "risk_exposure_hint": max(0.0, min(1.0, gross)),
        "expires_at": expires_at,
        "role": "constraint",
        "family": "40-family",
        "shadow": os.environ.get("MACRO_CONSTRAINT_ENFORCE", "0") != "1",
        "payload": {
            "constraint_ref": "{}@{}".format(SCHEMA, generated_at),
            "caps": caps,
            "regime": constraint.get("regime") or {},
            "direction_bias_range": constraint.get("direction_bias_range") or {},
            "constraint_state": constraint.get("constraint_state"),
            "stale": stale,
            "fresh": not stale,
            "degraded": constraint.get("degraded") or [],
            "inputs": constraint.get("inputs") or {},
        },
    }


def main() -> int:
    # 主开关默认关闭：未显式启用时不发布 40 约束（P0-7）。
    if os.environ.get("MACRO_CONSTRAINT_ENABLED", "0") != "1":
        print(
            json.dumps(
                {
                    "source": SOURCE,
                    "publish_result": "disabled",
                    "reason": "MACRO_CONSTRAINT_ENABLED != 1（默认关闭）",
                },
                ensure_ascii=False,
            )
        )
        return 0

    if _42_ROOT not in sys.path:
        sys.path.insert(0, _42_ROOT)
    from signal_bus import SignalBus  # noqa: E402

    constraint = load_constraint()
    if not constraint.get("available", True):
        print(
            json.dumps(
                {
                    "source": SOURCE,
                    "publish_result": "unavailable",
                    "reason": constraint.get("note"),
                },
                ensure_ascii=False,
            )
        )
        return 0

    signal = build_signal(constraint)
    if signal is None:
        print(
            json.dumps(
                {"source": SOURCE, "publish_result": "skipped", "reason": "约束已过期（不发布）"},
                ensure_ascii=False,
            )
        )
        return 0

    bus = SignalBus()
    result = bus.publish(signal)
    bus.flush()
    print(
        json.dumps(
            {
                "source": signal.get("source"),
                "signal_id": signal.get("signal_id"),
                "role": signal.get("role"),
                "family": signal.get("family"),
                "stale": signal["payload"].get("stale"),
                "publish_result": result.get("status"),
                "reason": result.get("reason"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result.get("status") in ("accepted", "rejected") else 1


if __name__ == "__main__":
    sys.exit(main())
