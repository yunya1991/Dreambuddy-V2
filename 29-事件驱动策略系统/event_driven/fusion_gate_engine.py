"""分层判定引擎：phase + PM 质量 + 语义 + 强度 + 校准 → 批准集合。

只决定哪些信号可以进入 22 的反向开仓拦截；不改方向、不开仓、不碰平仓。
任何异常都应在上层 FAIL-OPEN，本模块保持纯函数。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from event_driven.event_phase import phase_of
from event_driven.gate_strength import VETO_THRESHOLD, compose_strength, decide
from event_driven.pm_quality import score_pm
from event_driven.semantic_rules import check_direction

_QUALITY_KEYS = ("spread", "depth_usd", "volume_24h", "market_agreement")


def _as_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip():
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    else:
        moment = datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _quality(evidence: Mapping[str, Any]) -> dict[str, Any]:
    if not all(evidence.get(key) is not None for key in _QUALITY_KEYS):
        return {"score": 0.0, "grade": "degraded", "factors": {"missing": ["pm_quality"]}}
    return score_pm(
        evidence.get("spread"),
        evidence.get("depth_usd"),
        evidence.get("volume_24h"),
        evidence.get("market_agreement"),
    )


def _components(
    phase: str, signal: Mapping[str, Any], evidence: Mapping[str, Any]
) -> dict[str, Any]:
    if phase == "post":
        return {
            "surprise": evidence.get("surprise_score"),
            "cycle": evidence.get("cycle_consistency"),
            "baseline": evidence.get("baseline_consistency"),
        }
    return {
        "pm": signal.get("confidence"),
        "cycle": evidence.get("cycle_consistency"),
        "baseline": evidence.get("baseline_consistency"),
    }


def evaluate_signals(
    fusion_state: Mapping[str, Any],
    calibration_scores: Mapping[str, Any],
    *,
    now: datetime | None = None,
    veto_threshold: float = VETO_THRESHOLD,
) -> dict[str, Any]:
    moment = _as_utc(now) if now is not None else datetime.now(timezone.utc)
    signals = fusion_state.get("signals")
    if not isinstance(signals, list):
        signals = []

    approved: dict[str, float] = {}
    rejected: dict[str, str] = {}
    decisions: list[dict[str, Any]] = []

    for signal in signals:
        if not isinstance(signal, Mapping):
            continue
        payload = signal.get("payload") if isinstance(signal.get("payload"), Mapping) else {}
        forecast_id = str(payload.get("forecast_id") or signal.get("signal_id") or "")
        if not forecast_id:
            continue
        evidence = payload.get("evidence") if isinstance(payload.get("evidence"), Mapping) else {}
        phase = str(payload.get("phase") or "") or phase_of(payload.get("release_at"), moment)
        quality = _quality(evidence)
        semantic = check_direction(
            payload.get("event_type"),
            payload.get("bucket"),
            signal.get("direction"),
            stance=evidence.get("event_stance"),
        )
        strength = compose_strength(phase, _components(phase, signal, evidence))
        verdict = decide(
            phase,
            direction=signal.get("direction"),
            strength=float(strength["value"]),
            quality_grade=str(quality["grade"]),
            semantic=semantic,
            veto_threshold=veto_threshold,
        )

        score = calibration_scores.get(forecast_id)
        if verdict["decision"] == "veto":
            if score is None:
                verdict = {"decision": "pass", "reason": "calibration_missing"}
            else:
                approved[forecast_id] = float(score)
        if verdict["decision"] in ("pass", "observe"):
            rejected.setdefault(forecast_id, verdict["reason"])

        decisions.append(
            {
                "forecast_id": forecast_id,
                "phase": phase,
                "direction": signal.get("direction"),
                "semantic_check": semantic,
                "quality": quality,
                "strength": strength,
                "decision": verdict["decision"],
                "reason": verdict["reason"],
            }
        )

    return {"approved": approved, "rejected": rejected, "decisions": decisions}


__all__ = ["evaluate_signals"]
