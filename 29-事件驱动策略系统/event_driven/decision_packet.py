"""decision_packet — L1 决策包 `DecisionPacket v1`（SPEC-20261224 §3.3）。

把 R1 幅度门控（``p_mag``）× R2 语义方向（``sem_dir/sem_conf``）× 事件资产矩阵
汇成一个**可审计但不融合**的裁决块：

* ``verdict ∈ {confirm, veto, abstain}``，**只门控方向、永不反转**；
* ``direction = sem_dir if verdict == confirm else 0``（``direction_source`` 仅
  ``semantic / none``，矩阵在 T3 不产方向）；
* R2 **未落地**（2026-12-23 裁决：``sem_dir_oof`` 仅作 R3 诊断，不得进方向通道）
  → 无论是否传了诊断文件，一律 ``abstain + direction=0 + r2_not_landed``；
  只有显式 ``sem_promoted=True`` 才走 adopted 分支，并强制留 ``r2_promotion_flag_manual``；
* ``p_mag`` 只读 R1 既有产物（参数 / target 自带 / 事件级 OOF 表 join），**不重训**；
* ``degraded`` 至少一条（``r2_not_landed`` / ``retrieval_missing`` / ``below_tau_hi`` …），
  禁止产出「看起来完全正常」的决策包。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from event_driven.event_asset_matrix import EVENT_ASSET_MATRIX, canonical_event_type, sign

__all__ = [
    "DECISION_SCHEMA",
    "build_decision_packet",
    "default_tau_hi",
    "resolve_decision_as_of",
]

logger = logging.getLogger(__name__)

DECISION_SCHEMA = "decision_packet.v1"
_TAU_CONFIG = Path(__file__).resolve().parents[1] / "config" / "r1_gate.json"
_SHRINK = 0.5


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    if len(text) == 10:
        text += "T00:00:00+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return (
        moment.replace(tzinfo=timezone.utc)
        if moment.tzinfo is None
        else moment.astimezone(timezone.utc)
    )


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def default_tau_hi() -> float | None:
    """R1 门控阈值只读 ``config/r1_gate.json:global.tau_hi``，不另行标定。"""
    try:
        payload = json.loads(_TAU_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _num((payload.get("global") or {}).get("tau_hi"))


def resolve_decision_as_of(
    target: Mapping[str, Any], retrieval: Mapping[str, Any] | None = None
) -> datetime | None:
    if isinstance(retrieval, Mapping):
        moment = _parse(retrieval.get("as_of"))
        if moment is not None:
            return moment
    meta = target.get("meta") or {}
    for value in (meta.get("as_of"), target.get("available_at"), target.get("release_at")):
        moment = _parse(value)
        if moment is not None:
            return moment
    return None


# ── p_mag ────────────────────────────────────────────────────────


def _p_mag_from_table(table: Mapping[str, Any] | None, keys: list[str]) -> tuple[float | None, str]:
    if not table:
        return None, "missing"
    for key in keys:
        if not key:
            continue
        row = table.get(key)
        if row is None:
            continue
        value = (
            _num(row.get("p_mag_oof") or row.get("p_mag"))
            if isinstance(row, Mapping)
            else _num(row)
        )
        if value is not None:
            return value, "table"
    return None, "missing"


def _resolve_p_mag(
    target: Mapping[str, Any],
    p_mag: Any,
    p_mag_table: Mapping[str, Any] | None,
) -> dict[str, Any]:
    value = _num(p_mag)
    source = "argument" if value is not None else "missing"
    if value is None:
        value = _num(target.get("p_mag"))
        if value is None:
            prediction = target.get("prediction") or {}
            if isinstance(prediction, Mapping):
                value = _num(prediction.get("p_mag"))
        source = "target" if value is not None else "missing"
    if value is None:
        value, source = _p_mag_from_table(
            p_mag_table, [str(target.get("case_id") or ""), str(target.get("event_id") or "")]
        )
    return {"value": value, "source": source, "gate": "unknown"}


# ── 矩阵 ─────────────────────────────────────────────────────────


def _matrix_block(target: Mapping[str, Any]) -> dict[str, Any]:
    event_type = str(target.get("event_type") or "")
    canonical = canonical_event_type(event_type)
    bucket = str(target.get("bucket") or "")
    given = target.get("event_subtype")
    subs = EVENT_ASSET_MATRIX.get(canonical) or {}
    sub_type: str | None = None
    degraded: list[str] = []
    if given and str(given) in subs:
        sub_type = str(given)
    else:
        surprise = _num(target.get("surprise"))
        if canonical == "macro_data" and event_type in {"cpi", "nfp"} and surprise:
            if event_type == "cpi":
                sub_type = "cpi_up" if surprise > 0 else "cpi_down"
            else:
                sub_type = "nfp_strong" if surprise > 0 else "nfp_weak"
        elif canonical == "monetary_policy":
            sub_type = {"hike": "tightening", "cut": "easing"}.get(str(given))
        if sub_type is None:
            degraded.append("matrix_subtype_unresolved")
    sign_value = sign(canonical, sub_type, bucket) if sub_type else 0
    if sub_type is not None and sign_value == 0:
        degraded.append("matrix_neutral")
    return {
        "sign": int(sign_value),
        "canonical_event_type": canonical,
        "sub_type": sub_type,
        "bucket": bucket,
        "source": "event_asset_matrix.sign",
        "degraded": degraded,
    }


# ── 证据链 ───────────────────────────────────────────────────────


def _evidence(retrieval: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(retrieval, Mapping):
        return None
    frames = ((retrieval.get("asset_frames") or {}).get("frames")) or []
    hits = ((retrieval.get("text_evidence") or {}).get("hits")) or []
    return {
        "retrieval_event_id": retrieval.get("event_id"),
        "retrieval_as_of": retrieval.get("as_of"),
        "retrieval_degraded": list(retrieval.get("degraded") or []),
        "frame_ids": [frame.get("frame_id") for frame in frames if frame.get("frame_id")],
        "text_hits": len(hits),
        "bodies_available": sum(1 for hit in hits if hit.get("body_available")),
    }


# ── 主入口 ───────────────────────────────────────────────────────


def build_decision_packet(
    target: Mapping[str, Any],
    *,
    retrieval: Mapping[str, Any] | None = None,
    p_mag: Any = None,
    p_mag_table: Mapping[str, Any] | None = None,
    sem: Mapping[str, Any] | None = None,
    sem_promoted: bool = False,
    tau_hi: float | None = None,
) -> dict[str, Any]:
    """构建一个事件的决策包；方向只能来自已落地的 R2，否则一律弃权。"""
    moment = resolve_decision_as_of(target, retrieval)
    if moment is None:
        raise ValueError("as_of_required")

    threshold = _num(tau_hi)
    if threshold is None:
        threshold = default_tau_hi()
    p_block = _resolve_p_mag(target, p_mag, p_mag_table)
    value = p_block["value"]
    if value is not None and threshold is not None:
        p_block["gate"] = "vol_high" if value >= threshold else "rest"
    p_block["tau_hi"] = threshold
    if value is None:
        p_block["degraded"] = ["p_mag_missing"]
    elif threshold is None:
        p_block["degraded"] = ["tau_hi_missing"]
    else:
        p_block["degraded"] = []

    matrix_block = _matrix_block(target)
    evidence = _evidence(retrieval)
    degraded: list[str] = []
    degraded.extend(matrix_block["degraded"])
    degraded.extend(p_block["degraded"])
    if evidence is None:
        degraded.append("retrieval_missing")

    sem_dir: int | None = None
    sem_conf: float | None = None
    if isinstance(sem, Mapping):
        sem_dir = int(_num(sem.get("sem_dir")) or 0)
        sem_conf = _num(sem.get("sem_conf"))
    sem_source = "provided" if isinstance(sem, Mapping) else "missing"

    verdict = "abstain"
    direction = 0
    direction_source = "none"
    confidence: float | None = None

    if not isinstance(sem, Mapping):
        degraded.append("r2_not_landed")
    elif not sem_promoted:
        degraded.append("r2_not_landed")
        degraded.append("r2_diagnostic_ignored")
    else:
        degraded.append("r2_promotion_flag_manual")
        if not sem_dir:
            degraded.append("sem_abstained")
        elif value is None:
            degraded.append("p_mag_missing")
        elif threshold is None:
            degraded.append("tau_hi_missing")
        elif value < threshold:
            verdict = "veto"
            degraded.append("below_tau_hi")
        else:
            verdict = "confirm"
            direction = int(sem_dir)
            direction_source = "semantic"
            confidence = sem_conf
            if matrix_block["sign"] and matrix_block["sign"] * sem_dir < 0:
                confidence = None if sem_conf is None else round(sem_conf * _SHRINK, 8)
                degraded.append("matrix_conflict_shrunk")

    return {
        "schema": DECISION_SCHEMA,
        "event_id": str(target.get("case_id") or target.get("event_id") or ""),
        "as_of": moment.isoformat(),
        "target": {
            "case_id": target.get("case_id"),
            "event_type": target.get("event_type"),
            "event_subtype": target.get("event_subtype"),
            "release_at": target.get("release_at"),
            "bucket": target.get("bucket"),
            "surprise": target.get("surprise"),
        },
        "p_mag": p_block,
        "sem": {
            "sem_dir": sem_dir,
            "sem_conf": sem_conf,
            "source": sem_source,
            "promoted": bool(sem_promoted and isinstance(sem, Mapping)),
        },
        "matrix_consensus": matrix_block,
        "verdict": verdict,
        "direction": direction,
        "direction_source": direction_source,
        "confidence": confidence,
        "evidence": evidence,
        "degraded": sorted(set(degraded)),
    }
