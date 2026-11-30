"""vol_linkage — vol_state + linkage → 门禁节奏约束（SPEC-29 P1-11）。

背景（RESEARCH-波动联动与门禁节奏 / RESEARCH-金融理论深化汇总 §1）：
    方向、强度、节奏必须分层治理。本模块只处理**节奏**：
        * vol_state：波动档位 → 单轮平仓上限与执行倍数（高波动收紧）；
        * linkage：β/ρ 显著性与 breadth/dispersion → 是否允许平仓；
        * β/ρ 不显著 → 只收紧（``close_allowed=False``），不盲目平仓；
        * 方向由矩阵决定，本模块**不改 sign / 不改 targets**。

数据来源（54 能力）：
    * D-G09 波动率目标 → ``scale = target_vol / realized_vol``；
    * D-A11 滚动相关 → ``rho``；
    * D-G04 宽度/离散 → ``breadth`` / ``dispersion``。

缺失/异常 → FAIL-OPEN：normal / 单轮 5 / size 1.0 / 允许平仓。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, Mapping

__all__ = [
    "BATCH_BY_VOL",
    "DEFAULT_CLOSE_BATCH",
    "LINKAGE_RHO_MIN",
    "SIZE_BY_VOL",
    "build_linkage",
    "build_rhythm",
    "build_vol_state",
    "classify_vol",
    "rhythm_from_evidence",
]

DEFAULT_CLOSE_BATCH = 5
BATCH_BY_VOL: dict[str, int] = {"low": 5, "normal": 5, "high": 3, "extreme": 2}
SIZE_BY_VOL: dict[str, float] = {"low": 1.0, "normal": 1.0, "high": 0.7, "extreme": 0.5}
LINKAGE_RHO_MIN = 0.20

# G-05：单轮名义上限（RESEARCH §5.2）与危机降门槛
CAP_ROUND_BY_VOL: dict[str, float] = {"low": 0.30, "normal": 0.30, "high": 0.255, "extreme": 0.15}
DEFAULT_ON_EFF = 0.75
CRISIS_ON_EFF = 0.65
DELTA_RHO_TRIGGER = 0.20
MAX_SYMBOLS_PER_ROUND = 5


def _to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def classify_vol(scale: Any) -> str:
    """按 ``scale = target_vol / realized_vol`` 划分波动档位。

    scale 越大表示实现波动越低于目标（低波动）；缺失按 normal（FAIL-OPEN）。
    """
    value = _to_float(scale)
    if value is None:
        return "normal"
    if value >= 1.25:
        return "low"
    if value >= 0.80:
        return "normal"
    if value >= 0.50:
        return "high"
    return "extreme"


def build_vol_state(
    *,
    scale: Any = None,
    realized_vol: Any = None,
    atr_percentile: Any = None,
) -> dict:
    """构造 vol_state；只有 scale 才能定档，缺失时降级为 normal。"""
    scale_value = _to_float(scale)
    realized = _to_float(realized_vol)
    percentile = _to_float(atr_percentile)
    level = classify_vol(scale_value)
    if scale_value is None and percentile is not None:
        # ATR 分位兜底（0-1 或 0-100）
        normalized = percentile / 100.0 if abs(percentile) > 1.0 else percentile
        level = "extreme" if normalized >= 0.9 else "high" if normalized >= 0.7 else "normal"
    available = scale_value is not None or realized is not None or percentile is not None
    degraded = scale_value is None
    reasons = [f"vol={level}"]
    if scale_value is None:
        reasons.append("scale_missing")
    return {
        "level": level,
        "scale": scale_value,
        "realized_vol": realized,
        "atr_percentile": percentile,
        "available": available,
        "degraded": degraded,
        "reason": "; ".join(reasons),
    }


def build_linkage(
    *,
    rho: Any = None,
    beta: Any = None,
    breadth: Any = None,
    dispersion: Any = None,
    delta_rho: Any = None,
) -> dict:
    """构造 linkage；β/ρ 不显著或缺失 → significant=False（只收紧）。"""
    rho_value = _to_float(rho)
    beta_value = _to_float(beta)
    delta_rho_value = _to_float(delta_rho)
    breadth_value = _to_float(breadth)
    dispersion_value = _to_float(dispersion)
    available = any(
        value is not None for value in (rho_value, beta_value, breadth_value, dispersion_value)
    )
    significant = rho_value is not None and abs(rho_value) >= LINKAGE_RHO_MIN
    reasons = [f"significant={significant}"]
    if rho_value is None:
        reasons.append("rho_missing")
    if beta_value is None:
        reasons.append("beta_missing")
    return {
        "rho": rho_value,
        "beta": beta_value,
        "delta_rho": delta_rho_value,
        "breadth": breadth_value,
        "dispersion": dispersion_value,
        "significant": significant,
        "available": available,
        "degraded": rho_value is None,
        "reason": "; ".join(reasons),
    }


def _stable_id(prefix: str, payload: Mapping[str, Any] | None) -> str:
    raw = json.dumps(payload or {}, sort_keys=True, ensure_ascii=False, default=str)
    return f"{prefix}-{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:12]}"


def build_rhythm(
    vol_state: Mapping[str, Any] | None,
    linkage: Mapping[str, Any] | None,
    *,
    base_batch: int = DEFAULT_CLOSE_BATCH,
) -> dict:
    """把 vol_state + linkage 压成执行节奏；只收紧，不放大。"""
    vol_available = isinstance(vol_state, Mapping) and bool(vol_state.get("available"))
    linkage_available = isinstance(linkage, Mapping) and bool(linkage.get("available"))

    level = str(vol_state.get("level") or "normal") if vol_available else "normal"
    if level not in BATCH_BY_VOL:
        level = "normal"

    limit = max(0, int(base_batch))
    batch = min(limit, BATCH_BY_VOL[level])
    size_mult = SIZE_BY_VOL[level]

    significant = bool(linkage.get("significant")) if linkage_available else True
    close_allowed = significant
    degraded = not (vol_available and linkage_available)
    if vol_available and bool(vol_state.get("degraded")):
        degraded = True
    if linkage_available and bool(linkage.get("degraded")):
        degraded = True

    reasons = [f"vol={level}", f"close_allowed={close_allowed}"]
    if not linkage_available:
        reasons.append("linkage_missing")
    elif not significant:
        reasons.append("linkage_insignificant:tighten_only")

    # G-05：危机 + Δρ 飙升才把平仓门槛降到 0.65；其余保持 0.75
    delta_rho = linkage.get("delta_rho") if linkage_available else None
    delta_value = _to_float(delta_rho)
    on_eff = DEFAULT_ON_EFF
    if level == "extreme" and delta_value is not None and delta_value >= DELTA_RHO_TRIGGER:
        on_eff = CRISIS_ON_EFF

    return {
        "available": vol_available or linkage_available,
        "degraded": degraded,
        "vol_level": level,
        "close_batch_max": batch,
        "size_mult": size_mult,
        "close_allowed": close_allowed,
        "tighten_only": not close_allowed,
        "cap_round": CAP_ROUND_BY_VOL[level],
        "on_eff": on_eff,
        "max_symbols": MAX_SYMBOLS_PER_ROUND,
        "staged": False,
        "vol_state_id": _stable_id("vs", vol_state if vol_available else {}),
        "linkage_id": _stable_id("lk", linkage if linkage_available else {}),
        "beta": _to_float(linkage.get("beta")) if linkage_available else None,
        "rho": _to_float(linkage.get("rho")) if linkage_available else None,
        "reason": "; ".join(reasons),
    }


_EVIDENCE_FIELDS: dict[str, str] = {
    "D-G09": "scale",
    "D-A11": "rho",
    "D-G04": "breadth",
}


def rhythm_from_evidence(
    evidence: Iterable[Mapping[str, Any]],
    *,
    base_batch: int = DEFAULT_CLOSE_BATCH,
) -> dict:
    """54 证据项 → 节奏约束；只消费已入包的 vol/linkage 能力。"""
    values: dict[str, float] = {}
    for item in evidence or []:
        if not isinstance(item, Mapping):
            continue
        field = _EVIDENCE_FIELDS.get(str(item.get("capability_id") or ""))
        if field is None:
            continue
        value = _to_float(item.get("value"))
        if value is not None:
            values[field] = value

    vol_state = build_vol_state(
        scale=values.get("scale"),
        atr_percentile=values.get("atr_percentile"),
    )
    linkage = build_linkage(rho=values.get("rho"), breadth=values.get("breadth"))
    return build_rhythm(vol_state, linkage, base_batch=base_batch)
