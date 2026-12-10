#!/usr/bin/env python3
"""P4b 全局宏观约束层：40 产出物 → macro_constraint.v1（P0-1）。

定位（SPEC v0.4 §3.2 / §5）：
  - 只输出约束包络（上限/区间/状态），只收紧不放松，不产方向票；
  - 规则映射（P1-P4 规则层），不依赖 P6 模型；
  - 参数全部来自 config/macro_constraint_params.json，代码不硬编码数值。

输入：cycle_state / sector_transmission / washout_verdicts / asset_rotation
输出：40-周期神经网络系统/macro_constraint.json（原子写 tmp + os.replace）

fail-safe：
  - 缺输入 / 输入过期 → stale=true，保持上次确认 caps 并按 TTL 每 24h 收紧 10%；
  - 从未有过上次约束 → 使用参数表最防守档位（risk_off），不得回退为无约束；
  - 新鲜约束的单日相对变化限幅 ±10%。
"""

from __future__ import annotations

import argparse
import json
import math
import os
from datetime import datetime, timedelta, timezone

SCHEMA = "macro_constraint.v1"
SOURCE_VERSION = "40-p1p4"

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PARAMS = os.path.join(BASE, "config", "macro_constraint_params.json")
DEFAULT_OUTPUT = os.path.join(BASE, "macro_constraint.json")

INPUT_FILES = {
    "cycle_state": "cycle_state.json",
    "sector_transmission": "sector_transmission.json",
    "washout_verdicts": "washout_verdicts.json",
    "asset_rotation": "asset_rotation.json",
}
REQUIRED_INPUTS = ("cycle_state", "sector_transmission", "washout_verdicts")


# ── 基础工具 ──────────────────────────────────────────────────────


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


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


def load_params(path=None):
    path = path or DEFAULT_PARAMS
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def atomic_write_json(path, obj):
    """同目录 tmp 写入后 os.replace，避免跨进程读到半截 JSON。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# ── 状态判定 ──────────────────────────────────────────────────────


def _washout_weakness_ratio(washout):
    verdicts = (washout or {}).get("verdicts") or {}
    labels = [
        str(v.get("label", "")).lower()
        for v in verdicts.values()
        if isinstance(v, dict) and v.get("label")
    ]
    if not labels:
        return 0.0
    return sum(1 for label in labels if label == "weakness") / len(labels)


def _classify_state(inputs, params, coverage):
    """规则映射：取触发条件中最防守的档位（severity 最大）。"""
    # severity 由松到紧：risk_on < neutral < defensive < risk_off
    order = params["state_severity_order"]
    neutral_idx = order.index("neutral")
    level = neutral_idx

    cycle = inputs.get("cycle_state") or {}
    real_cycle = cycle.get("real_cycle") or {}
    confidence = real_cycle.get("confidence")
    anchor = (cycle.get("technical_anchor") or {}).get("assets") or {}
    btc_above = (anchor.get("BTC/USDT") or {}).get("above")
    regime = (inputs.get("sector_transmission") or {}).get("regime")
    weakness_ratio = _washout_weakness_ratio(inputs.get("washout_verdicts"))

    risk_on = (
        confidence == "high"
        and regime in params["risk_on_regimes"]
        and btc_above is True
        and coverage == "full"
    )
    if confidence == "low" or coverage == "partial":
        level = max(level, order.index("risk_off"))
    if regime in params["bear_regimes"] or weakness_ratio >= params["weakness_ratio_threshold"]:
        level = max(level, order.index("defensive"))

    state = order[level]
    if risk_on and level == neutral_idx:
        state = "risk_on"
    return state, weakness_ratio


def _apply_hysteresis(prev, candidate, params):
    """状态切换需连续 N 期同向证据；首期（无 prev）直接采用候选。"""
    need = max(1, int(params["hysteresis_periods"]))
    if not isinstance(prev, dict) or not prev.get("constraint_state"):
        return candidate, {"candidate_state": None, "candidate_count": 0}

    current = prev["constraint_state"]
    if candidate == current:
        return current, {"candidate_state": None, "candidate_count": 0}

    hist = prev.get("hysteresis") or {}
    if hist.get("candidate_state") == candidate:
        count = int(hist.get("candidate_count") or 0) + 1
    else:
        count = 1

    if count >= need:
        return candidate, {"candidate_state": None, "candidate_count": 0}
    return current, {"candidate_state": candidate, "candidate_count": count}


# ── caps 计算 ─────────────────────────────────────────────────────


def _caps_from_state(params, state):
    cfg = params["states"][state]
    return {
        "gross_exposure_pct": float(cfg["gross_exposure_pct"]),
        "per_class_pct": {k: float(v) for k, v in cfg["per_class_pct"].items()},
        "per_symbol_pct": float(cfg["per_symbol_pct"]),
        "leverage_cap": float(cfg["leverage_cap"]),
        "concentration_cap": float(cfg["concentration_cap"]),
    }


def _scale_caps(caps, factor):
    return {
        "gross_exposure_pct": caps["gross_exposure_pct"] * factor,
        "per_class_pct": {k: v * factor for k, v in caps["per_class_pct"].items()},
        "per_symbol_pct": caps["per_symbol_pct"] * factor,
        "leverage_cap": max(1.0, caps["leverage_cap"] * factor),
        "concentration_cap": caps["concentration_cap"] * factor,
    }


def _limit_daily_change(new_caps, prev, max_change):
    """新鲜约束单日相对变化限幅 ±max_change；无 prev 时不限幅。"""
    prev_caps = (prev or {}).get("caps") if isinstance(prev, dict) else None
    if not isinstance(prev_caps, dict):
        return new_caps

    def clamp(new_value, prev_value):
        if prev_value is None:
            return new_value
        lo = prev_value * (1.0 - max_change)
        hi = prev_value * (1.0 + max_change)
        return max(lo, min(hi, new_value))

    prev_class = prev_caps.get("per_class_pct") or {}
    return {
        "gross_exposure_pct": clamp(
            new_caps["gross_exposure_pct"], prev_caps.get("gross_exposure_pct")
        ),
        "per_class_pct": {
            k: clamp(v, prev_class.get(k)) for k, v in new_caps["per_class_pct"].items()
        },
        "per_symbol_pct": clamp(new_caps["per_symbol_pct"], prev_caps.get("per_symbol_pct")),
        "leverage_cap": clamp(new_caps["leverage_cap"], prev_caps.get("leverage_cap")),
        "concentration_cap": clamp(
            new_caps["concentration_cap"], prev_caps.get("concentration_cap")
        ),
    }


def _stale_decay_days(prev, now):
    """上次约束生成到现在经过的整天数（至少 1 天）。"""
    ts = _parse_ts(prev.get("generated_at")) or _parse_ts(prev.get("expires_at"))
    if ts is None:
        return 1
    hours = max(0.0, (now - ts).total_seconds() / 3600.0)
    if hours <= 0:
        return 1
    return max(1, math.ceil(hours / 24.0))


# ── 主构建 ────────────────────────────────────────────────────────


def build_constraint(inputs=None, params=None, prev=None, now=None):
    inputs = inputs or {}
    params = params or load_params()
    now = now or datetime.now(timezone.utc)

    degraded = []
    stale_reasons = []
    ttl_hours = float(params["ttl_hours"])

    for name in INPUT_FILES:
        obj = inputs.get(name)
        if obj is None:
            degraded.append(f"{name}_missing")
            if name in REQUIRED_INPUTS:
                stale_reasons.append(f"{name}_missing")
            continue
        ts = _parse_ts(obj.get("generated_at"))
        if ts is not None and (now - ts).total_seconds() > ttl_hours * 3600.0:
            degraded.append(f"{name}_stale")
            if name in REQUIRED_INPUTS:
                stale_reasons.append(f"{name}_stale")

    coverage = "full" if not degraded else "partial"
    stale = bool(stale_reasons)

    candidate, weakness_ratio = _classify_state(inputs, params, coverage)
    effective_state, hysteresis = _apply_hysteresis(prev, candidate, params)

    if stale:
        prev_caps = (prev or {}).get("caps") if isinstance(prev, dict) else None
        if isinstance(prev_caps, dict):
            days = _stale_decay_days(prev, now)
            ratio = float(params["stale_tighten_ratio_per_day"])
            caps = _scale_caps(prev_caps, (1.0 - ratio) ** days)
            degraded.append(f"stale_decay_{days}d")
        else:
            # 从未有过约束：用最防守档位，不得回退为无约束
            caps = _caps_from_state(params, "risk_off")
            degraded.append("stale_no_previous_caps_use_risk_off")
    else:
        caps = _caps_from_state(params, effective_state)
        # 参数表版本升级 = 用户显式调整基表，跳过 ±max_change/日 限幅，
        # 否则新基线会被旧生成的 caps 逐日钳回，调参不生效。
        prev_version = (prev or {}).get("params_version")
        if prev_version is None or str(prev_version) == str(params.get("version")):
            caps = _limit_daily_change(caps, prev, float(params["max_daily_change_pct"]))

    cycle = inputs.get("cycle_state") or {}
    real_cycle = cycle.get("real_cycle") or {}
    anchor = (cycle.get("technical_anchor") or {}).get("assets") or {}
    rotation = inputs.get("asset_rotation") or {}
    quadrant = ((rotation.get("merrill_clock") or {}).get("quadrant")) or None
    regime = (inputs.get("sector_transmission") or {}).get("regime")
    confidence = real_cycle.get("confidence")

    conf_score = float(params["confidence_score"].get(confidence, 0.35))
    conf_score *= float(params["coverage_factor"].get(coverage, 0.7))
    if stale:
        conf_score *= float(params["stale_confidence_factor"])

    state_cfg = params["states"][effective_state]
    return {
        "schema": SCHEMA,
        "generated_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=ttl_hours)).isoformat(),
        "source_version": SOURCE_VERSION,
        "params_version": params.get("version"),
        "regime": {
            "real_cycle_state": real_cycle.get("state"),
            "merrill_phase": str(quadrant).upper() if quadrant else None,
            "confidence": confidence,
            "sector_regime": regime,
            "btc_ma200_above": (anchor.get("BTC/USDT") or {}).get("above"),
        },
        "caps": caps,
        "per_class_allocation": state_cfg.get("per_class_allocation", {}),
        "direction_bias_range": state_cfg.get("direction_bias_range", {}),
        "confidence": round(conf_score, 4),
        "stale": stale,
        "degraded": degraded,
        "inputs": {
            "cycle_state_generated_at": (inputs.get("cycle_state") or {}).get("generated_at"),
            "washout_generated_at": (inputs.get("washout_verdicts") or {}).get("generated_at"),
            "coverage": coverage,
            "weakness_ratio": round(weakness_ratio, 4),
        },
        "constraint_state": effective_state,
        "hysteresis": hysteresis,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="40 全局宏观约束生成器")
    parser.add_argument("--base", default=BASE, help="40 模块根目录（读取输入）")
    parser.add_argument("--output", default=None, help="macro_constraint.json 路径")
    parser.add_argument("--params", default=DEFAULT_PARAMS, help="参数表路径")
    parser.add_argument("--now", default=None, help="测试用固定时间（ISO8601）")
    parser.add_argument("--dry-run", action="store_true", help="只打印不写盘")
    args = parser.parse_args(argv)

    output = args.output or os.path.join(args.base, "macro_constraint.json")
    params = load_params(args.params)
    inputs = {
        name: _read_json(os.path.join(args.base, fname)) for name, fname in INPUT_FILES.items()
    }
    prev = _read_json(output)
    now = _parse_ts(args.now) or datetime.now(timezone.utc)

    result = build_constraint(inputs=inputs, params=params, prev=prev, now=now)
    if not args.dry_run:
        atomic_write_json(output, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == "__main__":
    main()
