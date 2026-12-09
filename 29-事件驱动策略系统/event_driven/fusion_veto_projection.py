"""fusion_veto_projection — §5.5 融合预测到 22 VetoState 的受控投影。

只接受独立校准输入 ``gate_score``；融合 confidence 不是门禁强度。默认 shadow。
发布轴（``mode``/``shadow``，供 42/50）与门禁轴（``gate_mode``，供 22）解耦：
live 投影只要求 ``gate_mode=live``，不要求发布侧关闭 shadow。
普通低置信/证据分歧不生成双向禁开。
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Mapping

from event_driven.veto_reader import DEFAULT_CLOSE_THRESHOLD, DEFAULT_THRESHOLD

DEFAULT_MAX_EVIDENCE_AGE_S = 25 * 3600.0
_VALID_DIRECTIONS = ("long", "short")


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _gate_score(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    return score if math.isfinite(score) and 0.0 <= score <= 1.0 else None


def _reject(rejections: list[dict[str, Any]], forecast_id: str, reason: str) -> None:
    rejections.append({"forecast_id": forecast_id, "reason": reason})


def project_veto_state(
    fusion_state: Mapping[str, Any],
    gate_scores: Mapping[str, Any],
    *,
    now: datetime,
    mode: str = "shadow",
    open_threshold: float = DEFAULT_THRESHOLD,
    close_threshold: float = DEFAULT_CLOSE_THRESHOLD,
    max_evidence_age_s: float = DEFAULT_MAX_EVIDENCE_AGE_S,
) -> dict[str, Any]:
    """生成兼容既有 reader 的 VetoState；不写文件、不修改输入。

    每条信号必须分别通过显式分数、方向、有效期和证据新鲜度校验。任一失败仅
    记录该 forecast_id 的拒绝原因，不影响其他信号。
    """
    if mode not in ("shadow", "live"):
        raise ValueError("invalid_projection_mode")
    if not 0.0 <= open_threshold <= close_threshold <= 1.0:
        raise ValueError("invalid_gate_thresholds")
    moment = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    targets: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    signals = fusion_state.get("signals")
    if not isinstance(signals, list):
        signals = []

    for signal in signals:
        if not isinstance(signal, dict):
            continue
        payload = signal.get("payload") if isinstance(signal.get("payload"), dict) else {}
        forecast_id = str(payload.get("forecast_id") or signal.get("signal_id") or "")
        if forecast_id not in gate_scores:
            _reject(rejections, forecast_id, "gate_score_missing")
            continue
        raw_score = gate_scores.get(forecast_id)
        score = _gate_score(raw_score)
        if score is None:
            _reject(rejections, forecast_id, "gate_score_invalid")
            continue
        direction = str(signal.get("direction") or "").lower()
        if direction not in _VALID_DIRECTIONS:
            _reject(rejections, forecast_id, "direction_not_actionable")
            continue
        if mode == "live" and (
            fusion_state.get("gate_mode") != "live" or payload.get("gate_mode") != "live"
        ):
            _reject(rejections, forecast_id, "gate_mode_not_live")
            continue
        expires_at = _parse_time(signal.get("expires_at") or payload.get("valid_until"))
        if expires_at is None or expires_at <= moment:
            _reject(rejections, forecast_id, "signal_expired")
            continue
        evidence_as_of = _parse_time(payload.get("evidence_as_of"))
        if evidence_as_of is None:
            _reject(rejections, forecast_id, "evidence_time_missing")
            continue
        evidence_age = (moment - evidence_as_of).total_seconds()
        if evidence_age < 0:
            _reject(rejections, forecast_id, "evidence_in_future")
            continue
        if evidence_age > max_evidence_age_s:
            _reject(rejections, forecast_id, "evidence_stale")
            continue
        fusion_as_of = _parse_time(payload.get("fusion_as_of") or fusion_state.get("updated_at"))
        if fusion_as_of is None:
            _reject(rejections, forecast_id, "fusion_time_missing")
            continue
        if (moment - fusion_as_of).total_seconds() < 0:
            _reject(rejections, forecast_id, "fusion_in_future")
            continue
        if score < open_threshold:
            _reject(rejections, forecast_id, "open_threshold_not_met")
            continue
        bucket = str(payload.get("bucket") or "")
        if not bucket:
            _reject(rejections, forecast_id, "bucket_missing")
            continue
        targets.append(
            {
                "asset_class": bucket,
                "direction": direction,
                "strength": score,
                "event_ids": [str(value) for value in (payload.get("event_ids") or [])],
                "forecast_id": forecast_id,
                "source": "29-event-fusion",
                "gate_score": score,
                "evidence_as_of": evidence_as_of.isoformat(),
                "expires_at": expires_at.isoformat(),
            }
        )

    targets.sort(key=lambda row: (-float(row["strength"]), str(row["forecast_id"])))
    return {
        "schema_version": "1.1",
        "updated_at": moment.isoformat(),
        "mode": mode,
        "state": "active" if targets else "inactive",
        "thresholds": {"on": open_threshold, "close": close_threshold},
        "targets": targets,
        "open_block": {"mode": "none"},
        "degraded": False,
        "audit_id": "event-fusion-gate",
        "reason": "ok" if targets else "no_qualified_targets",
        "rejections": rejections,
        "counts": {
            "signals": len(signals),
            "projected": len(targets),
            "rejected": len(rejections),
        },
        "source_versions": {
            "fusion": str(fusion_state.get("schema_version") or "event_fusion.v1"),
            "gate_calibration": "event_fusion_gate_calibration.v1",
            "projection": "event_fusion_veto_projection.v1",
        },
    }
