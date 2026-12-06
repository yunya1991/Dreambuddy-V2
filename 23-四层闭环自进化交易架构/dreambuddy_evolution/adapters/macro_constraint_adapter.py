"""40-周期神经网络系统 宏观约束只读适配器。

两条链路（单向依赖，绝不回写 40）：
  路1 约束包络：40 `macro_constraint.json`（macro_constraint.v1）→ 23 entry_loop
      `macro_constraint_fn` 的仓位上限输入；默认 shadow 只观测，不改变实盘定容。
  路2 周期上下文：40 `cycle_state.json` → `kline_data["macro_constraint"]` 宏观上下文。

fail-open：40 产出物缺失/损坏/过期时返回 `available=False`，不影响 23 主链路。
只收紧不放松：caps 只是上限，消费方只能取 min。

用法（data_pipeline 注入点）：
    kline_data["macro_constraint"] = load_macro_constraint()
用法（entry_runner 装配）：
    EvolutionEntryLoop(..., macro_constraint_fn=load_macro_constraint)
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone

# R-42-04/P1-03：DREAMBUDDY_ROOT 环境变量统一模块根路径；未设置时按 __file__ 推导（仓库内模块同级布局）
_DREAMBUDDY_ROOT = os.environ.get("DREAMBUDDY_ROOT") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)

logger = logging.getLogger("dc.macro_constraint")

_CYCLE_STATE_PATH = os.path.join(_DREAMBUDDY_ROOT, "40-周期神经网络系统", "cycle_state.json")
_MACRO_CONSTRAINT_PATH = os.path.join(
    _DREAMBUDDY_ROOT, "40-周期神经网络系统", "macro_constraint.json"
)
_MACRO_SCHEMA = "macro_constraint.v1"
_MAX_AGE_HOURS = 72  # 超过 72h 视为过期，返回空（fail-open）

_TRUE = ("1", "true", "yes", "on", "live")


def _env_on(name: str) -> bool:
    return str(os.environ.get(name, "")).strip().lower() in _TRUE


def is_macro_constraint_live() -> bool:
    """40 宏观约束默认只影子观测；MACRO_CONSTRAINT_ENFORCE=true 才允许影响实盘。"""
    return _env_on("MACRO_CONSTRAINT_ENFORCE")


def _parse_ts(ts):
    if not ts:
        return None
    try:
        s = str(ts).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError):
        return None


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _context_view(path: str) -> dict:
    """路2：40 cycle_state 精简上下文视图。缺失/过期/异常 → available=False。"""
    try:
        if not os.path.exists(path):
            return {"available": False, "note": "cycle_state 不存在（fail-open）"}
        with open(path, encoding="utf-8") as f:
            cs = json.load(f)
        gen = _parse_ts(cs.get("generated_at"))
        stale = True
        age_h = None
        if gen is not None:
            age_h = (datetime.now(timezone.utc) - gen).total_seconds() / 3600.0
            stale = age_h > _MAX_AGE_HOURS
        if stale:
            return {
                "available": False,
                "stale": True,
                "age_hours": age_h,
                "note": "cycle_state 过期（fail-open）",
            }
        ta = (cs.get("technical_anchor") or {}).get("assets", {}).get("BTC/USDT", {})
        return {
            "available": True,
            "stale": False,
            "age_hours": round(age_h, 1) if age_h is not None else None,
            "real_cycle_state": (cs.get("real_cycle") or {}).get("state"),
            "technical_anchor_btc_above": ta.get("above"),
            "transmission_state": (cs.get("sector_transmission") or {}).get("state"),
            "context_source": "40-周期神经网络系统/cycle_state.json",
        }
    except Exception as e:
        logger.warning("[macro_constraint] 加载失败（fail-open）: %s", e)
        return {"available": False, "note": f"加载异常（fail-open）: {e}"}


def _load_macro_caps() -> dict | None:
    """路1：读取 40 macro_constraint.v1 的约束包络。缺失/损坏/非契约 → None。"""
    path = os.environ.get("MACRO_CONSTRAINT_PATH") or _MACRO_CONSTRAINT_PATH
    try:
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or data.get("schema") != _MACRO_SCHEMA:
            return None
        caps = data.get("caps")
        if not isinstance(caps, dict):
            return None
        per_class = {}
        for key, value in (caps.get("per_class_pct") or {}).items():
            num = _finite(value)
            if num is not None:
                per_class[str(key)] = num
        per_symbol = _finite(caps.get("per_symbol_pct"))
        if per_symbol is None and not per_class:
            return None

        generated_at = data.get("generated_at")
        expires_at = data.get("expires_at")
        expires_dt = _parse_ts(expires_at)
        generated_dt = _parse_ts(generated_at)
        now = datetime.now(timezone.utc)
        expired = expires_dt is not None and expires_dt <= now
        aged_out = False
        if generated_dt is not None:
            aged_out = (now - generated_dt).total_seconds() / 3600.0 > _MAX_AGE_HOURS
        degraded = list(data.get("degraded") or [])
        if expired:
            degraded.append("expired")

        # per_class_allocation：跨类别建议配置比例（落地到 build_quota_plan 的 allocation）
        per_class_allocation = {}
        raw_alloc = data.get("per_class_allocation")
        if isinstance(raw_alloc, dict):
            for key, value in raw_alloc.items():
                num = _finite(value)
                if num is not None:
                    per_class_allocation[str(key)] = num

        # direction_bias_range：归一化为 {cls: (lo, hi)}（与 13 constraint_envelope 同口径）
        direction_bias = {}
        raw_dbr = data.get("direction_bias_range")
        if isinstance(raw_dbr, dict):
            for key, value in raw_dbr.items():
                if isinstance(value, (list, tuple)) and len(value) == 2:
                    lo = _finite(value[0])
                    hi = _finite(value[1])
                    if lo is not None and hi is not None:
                        direction_bias[str(key)] = (lo, hi)

        return {
            "per_class": per_class,
            "per_symbol": per_symbol,
            "gross_exposure": _finite(caps.get("gross_exposure_pct")),
            "leverage_cap": _finite(caps.get("leverage_cap")),
            "concentration_cap": _finite(caps.get("concentration_cap")),
            "per_class_allocation": per_class_allocation,
            "direction_bias": direction_bias,
            "generated_at": generated_at,
            "expires_at": expires_at,
            "stale": bool(data.get("stale")) or expired or aged_out,
            "degraded": degraded,
            "regime": data.get("regime") if isinstance(data.get("regime"), dict) else {},
            "confidence": _finite(data.get("confidence")),
        }
    except Exception as e:
        logger.warning("[macro_constraint] 约束包络加载失败（fail-open）: %s", e)
        return None


def load_macro_constraint(cls: str | None = None, path: str | None = None) -> dict:
    """只读加载 40 宏观约束。

    Args:
        cls: 资产类别（crypto_usdt/us_stock/precious_metal）；为 None 时只返回全类视图。
        path: 覆盖 cycle_state 路径（测试用）；macro_constraint 路径用
            `MACRO_CONSTRAINT_PATH` 或模块常量覆盖。

    Returns:
        合并视图：40 约束包络字段（caps/mode/stale/constraint_ref）+ 周期上下文字段。
        默认 `mode="shadow"`（只观测）；`MACRO_CONSTRAINT_ENFORCE=true` → `mode="live"`。
        任何异常 fail-open，返回 `available=False`。
    """
    out = _context_view(path or _CYCLE_STATE_PATH)
    caps = _load_macro_caps()
    if caps is None:
        out.setdefault("mode", "shadow")
        out.setdefault("source", out.get("context_source"))
        return out

    out.update(
        {
            "available": True,
            "stale": bool(caps["stale"]),
            "source": "40-macro-constraint",
            "constraint_ref": (
                f"{_MACRO_SCHEMA}@{caps['generated_at']}" if caps["generated_at"] else None
            ),
            "generated_at": caps["generated_at"],
            "expires_at": caps["expires_at"],
            "mode": "live" if is_macro_constraint_live() else "shadow",
            "regime": caps["regime"],
            "confidence": caps["confidence"],
            "gross_exposure_pct": caps["gross_exposure"],
            "per_symbol_pct": caps["per_symbol"],
            "leverage_cap": caps["leverage_cap"],
            "concentration_cap": caps["concentration_cap"],
            "per_class_cap": dict(caps["per_class"]),
            "aggregate_position_cap_pct": dict(caps["per_class"]),
            "per_class_allocation": dict(caps["per_class_allocation"]),
            "direction_bias_range": dict(caps["direction_bias"]),
            "degraded": caps["degraded"],
            "note": "40 宏观约束（只读；默认 shadow 只观测，只收紧不放松）",
        }
    )
    if cls:
        out["cls"] = cls
        cap = caps["per_class"].get(cls)
        if cap is not None:
            out["band_upper_pct"] = cap * 100.0
            out["exposure_hint"] = 1.0
        # 落地 per_class_allocation：优先用 40 建议配置（全类权重，供 build_quota_plan 分摊）；
        # 40 未提供时 fallback 单类归一 1.0（保持旧行为：quota[cls]=equity×lev×per_class_cap）。
        alloc = caps.get("per_class_allocation") or {}
        out["allocation"] = dict(alloc) if alloc else {cls: 1.0}
    return out


if __name__ == "__main__":
    print(json.dumps(load_macro_constraint(), ensure_ascii=False, indent=2))
