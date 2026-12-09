"""融合门禁历史校准：事件×资产桶方向命中率 → gate_score。

真实融合信号（event_signal.v1）只有 ``event_type``/``bucket`` 与场景概率，
没有与历史 ``direction_prob`` 同尺度的置信度；因此校准按
``(event_type, bucket)`` 分组统计历史方向命中率，避免跨尺度分桶造成假覆盖。
样本不足的分组不产出分数，宁可拒绝投影。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from event_driven.case_outcomes import NEUTRAL_BAND

SCHEMA_VERSION = "event_fusion_gate_calibration.v1"
LABELS = ("up", "down", "neutral")


def _prob(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(max(number, 0.0), 1.0)


def _actual_label(outcome: Any, horizon: str) -> str | None:
    if not isinstance(outcome, Mapping):
        return None
    try:
        actual = float(outcome.get(f"car_{horizon}"))
    except (TypeError, ValueError):
        return None
    if abs(actual) < NEUTRAL_BAND:
        return "neutral"
    return "up" if actual > 0 else "down"


def _predicted_label(prediction: Any) -> str | None:
    if not isinstance(prediction, Mapping):
        return None
    probabilities = prediction.get("direction_prob")
    if not isinstance(probabilities, Mapping):
        return None
    scored = [(label, _prob(probabilities.get(label))) for label in LABELS]
    label, confidence = max(scored, key=lambda item: item[1])
    return None if confidence <= 0.0 else label


def fit(
    samples: Sequence[Mapping[str, Any]],
    *,
    horizon: str = "20d",
    min_group_n: int = 100,
) -> dict[str, Any]:
    """按 ``(phase, event_type, bucket)`` 统计历史方向命中率（Laplace 平滑）。"""
    stats: dict[tuple[str, str, str], dict[str, Any]] = {}
    total = 0
    total_hits = 0
    for sample in samples:
        if not isinstance(sample, Mapping):
            continue
        phase = str(sample.get("phase") or "pre")
        event_type = str(sample.get("event_type") or "")
        bucket = str(sample.get("bucket") or "")
        predicted = _predicted_label(sample.get("prediction"))
        actual = _actual_label(sample.get("outcome"), horizon)
        if not event_type or not bucket or predicted is None or actual is None:
            continue
        key = (phase, event_type, bucket)
        entry = stats.setdefault(
            key,
            {
                "phase": phase,
                "event_type": event_type,
                "bucket": bucket,
                "n": 0,
                "hits": 0,
            },
        )
        entry["n"] += 1
        total += 1
        if predicted == actual:
            entry["hits"] += 1
            total_hits += 1

    groups = []
    for entry in sorted(
        stats.values(), key=lambda row: (row["phase"], row["event_type"], row["bucket"])
    ):
        n = int(entry["n"])
        entry["hit_rate"] = None if n == 0 else round((entry["hits"] + 1) / (n + 2), 8)
        entry["sufficient"] = n >= min_group_n
        groups.append(entry)

    return {
        "schema_version": SCHEMA_VERSION,
        "method": "phase_event_bucket_hit_rate_laplace",
        "horizon": horizon,
        "neutral_band": NEUTRAL_BAND,
        "min_group_n": min_group_n,
        "n": total,
        "hits": total_hits,
        "phases": sorted({group["phase"] for group in groups}),
        "prior": None if total == 0 else round((total_hits + 1) / (total + 2), 8),
        "groups": groups,
    }


def score_signals(
    fusion_state: Mapping[str, Any],
    calibration: Mapping[str, Any],
) -> tuple[dict[str, float], dict[str, Any]]:
    """当前融合信号按 ``(event_type, bucket)`` 取历史命中率；样本不足不给分。"""
    signals = fusion_state.get("signals")
    if not isinstance(signals, list):
        signals = []
    min_group_n = int(calibration.get("min_group_n") or 0)
    index = {}
    for group in calibration.get("groups") or []:
        if not isinstance(group, Mapping):
            continue
        index[(str(group.get("phase")), str(group.get("event_type")), str(group.get("bucket")))] = (
            group
        )

    scores: dict[str, float] = {}
    insufficient: list[str] = []
    counted = 0
    for signal in signals:
        if not isinstance(signal, Mapping):
            continue
        payload = signal.get("payload") if isinstance(signal.get("payload"), Mapping) else {}
        forecast_id = str(payload.get("forecast_id") or signal.get("signal_id") or "")
        if not forecast_id:
            continue
        counted += 1
        group = index.get(
            (
                str(payload.get("phase") or "pre"),
                str(payload.get("event_type") or ""),
                str(payload.get("bucket") or ""),
            )
        )
        if group is None or int(group.get("n") or 0) < min_group_n or group.get("hit_rate") is None:
            insufficient.append(forecast_id)
            continue
        scores[forecast_id] = float(group["hit_rate"])

    coverage = (len(scores) / counted) if counted else 0.0
    return scores, {
        "coverage": round(coverage, 6),
        "insufficient_samples": insufficient,
        "scored": len(scores),
        "signals": counted,
    }


__all__ = ["SCHEMA_VERSION", "fit", "score_signals"]
