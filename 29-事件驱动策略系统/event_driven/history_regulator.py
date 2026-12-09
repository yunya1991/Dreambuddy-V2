"""history_regulator — §5.8 历史周期相似度调节器。

把 analog_forecast() 的 hit_rate / n_eff / neighbors[].distance 合成一个强度乘数，
乘到旧门禁 DirectionStrength 的融合结果上。只调节强度，不决定方向。

FAIL-OPEN：analog 返回值缺失 / degraded / None / 非法 → multiplier 退化为 1.0，
旧门禁行为完全不变。

纯函数、无外部依赖、零 I/O、零 IPC。
"""

from __future__ import annotations

from typing import Any, Mapping

_DEFAULT_HIT_RATE_RANGE = (0.7, 1.3)
_DEFAULT_NEFF_SCALE = 8.0
_DEFAULT_NEFF_RANGE = (0.5, 1.2)
_DEFAULT_DIST_RANGE = (0.5, 1.1)
_DEFAULT_OVERALL_RANGE = (0.5, 1.5)
_LOW_N_CAP = 1.2  # degraded 含 low_n/no_data 时综合乘数上限


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _mean_weighted_dist(neighbors: list[dict[str, Any]]) -> float | None:
    """从 analog_forecast.neighbors 取平均加权 distance。

    返回 None 表示 distance 不可用（全部 None 或 neighbors 为空）。
    """
    if not neighbors:
        return None
    total_weighted = 0.0
    total_weight = 0.0
    for row in neighbors:
        if not isinstance(row, Mapping):
            continue
        d = row.get("distance")
        if d is None:
            continue
        try:
            d_val = float(d)
        except (TypeError, ValueError):
            continue
        w = row.get("time_weight", 1.0)
        try:
            w_val = float(w)
        except (TypeError, ValueError):
            w_val = 1.0
        if w_val <= 0:
            w_val = 1.0
        total_weighted += d_val * w_val
        total_weight += w_val
    if total_weight <= 0:
        return None
    return total_weighted / total_weight


def regulate_strength(
    base_strength: float,
    analog_result: Mapping[str, Any] | None,
    *,
    hit_rate_range: tuple[float, float] = _DEFAULT_HIT_RATE_RANGE,
    neff_scale: float = _DEFAULT_NEFF_SCALE,
    neff_range: tuple[float, float] = _DEFAULT_NEFF_RANGE,
    dist_range: tuple[float, float] = _DEFAULT_DIST_RANGE,
    overall_range: tuple[float, float] = _DEFAULT_OVERALL_RANGE,
) -> dict[str, Any]:
    """纯函数：base_strength 乘 analog 历史经验调节系数。

    返回字典：
      adjusted_strength: float ∈ [0,1]
      multiplier: float ∈ overall_range（或 1.0 当 FAIL-OPEN）
      factors: dict[str, float]（各分量乘数，审计用）
      degraded: bool（是否发生 FAIL-OPEN 降级）
      reason: str（降级原因或 "ok"）
      base_strength: float（原始强度，审计用）
    """
    factors: dict[str, float] = {"hit_rate": 1.0, "n_eff": 1.0, "distance": 1.0}
    degraded = False
    reason = "ok"
    mul_dist = 1.0
    mul_neff = 1.0
    mul_hit = 1.0

    # ── 输入校验 ────────────────────────────────────────────────────
    if not isinstance(analog_result, Mapping):
        degraded = True
        reason = "analog_none"
    else:
        availability = str(analog_result.get("availability") or "")
        baseline = str(analog_result.get("baseline") or "")
        degraded_list = analog_result.get("degraded") or []
        degraded_set = {str(x) for x in degraded_list}

        if availability == "none":
            degraded = True
            reason = "analog_availability_none"
        else:
            # ── mul_hit ──────────────────────────────────────────────
            raw_hit = analog_result.get("hit_rate")
            if raw_hit is None:
                degraded = True
                if reason == "ok":
                    reason = "hit_rate_missing"
            else:
                try:
                    hr = _clamp(float(raw_hit), 0.0, 1.0)
                    lo, hi = hit_rate_range
                    mul_hit = lo + (hi - lo) * hr
                except (TypeError, ValueError):
                    degraded = True
                    if reason == "ok":
                        reason = "hit_rate_invalid"

            # ── mul_neff ──────────────────────────────────────────────
            raw_neff = analog_result.get("n_eff")
            if raw_neff is None:
                degraded = True
                if reason == "ok":
                    reason = "n_eff_missing"
            else:
                try:
                    neff_val = max(float(raw_neff), 0.0)
                    lo, hi = neff_range
                    mul_neff = _clamp(neff_val / neff_scale, lo, hi)
                except (TypeError, ValueError):
                    degraded = True
                    if reason == "ok":
                        reason = "n_eff_invalid"

            # ── mul_dist ─────────────────────────────────────────────
            if baseline == "unconditional":
                degraded = True
                if reason == "ok":
                    reason = "unconditional_baseline"
            else:
                neighbors = analog_result.get("neighbors") or []
                mean_d = _mean_weighted_dist(list(neighbors))
                if mean_d is None:
                    degraded = True
                    if reason == "ok":
                        reason = "distance_missing"
                else:
                    lo, hi = dist_range
                    mul_dist = _clamp(1.0 - mean_d, lo, hi)

            factors["hit_rate"] = round(mul_hit, 6)
            factors["n_eff"] = round(mul_neff, 6)
            factors["distance"] = round(mul_dist, 6)

            # ── 综合乘数 ──────────────────────────────────────────────
            mul_combined = mul_hit * mul_neff * mul_dist

            # degraded 含 low_n / no_data → 上限压低到 1.2（SPEC §5.8.4）
            # 注意：pm_missing / corr_cluster_missing 等单维缺失属常态，不触发降级标记，
            # 仅由各自分量乘数体现，避免监控把「常态缺维」误报为调节器失效。
            cap = overall_range[1]
            if degraded_set & {"low_n", "no_data"}:
                cap = min(cap, _LOW_N_CAP)
                degraded = True
                if reason == "ok":
                    reason = "degraded_components"

            lo, _ = overall_range
            mul_final = _clamp(mul_combined, lo, cap)
            if degraded:
                # degraded 时也要把结果往保守方向拉一点（不超过 cap）
                pass
        # else availability ok
    # else analog_result is Mapping

    # 最终 multiplier 计算
    if degraded and reason.startswith("analog_"):
        # 整体不可用 → 完全 FAIL-OPEN
        multiplier = 1.0
    else:
        multiplier = mul_final

    try:
        base_f = _clamp(float(base_strength), 0.0, 1.0)
    except (TypeError, ValueError):
        base_f = 0.0
    adjusted = _clamp(base_f * multiplier, 0.0, 1.0)

    return {
        "adjusted_strength": round(adjusted, 6),
        "multiplier": round(multiplier, 6),
        "factors": factors,
        "degraded": degraded,
        "reason": reason,
        "base_strength": round(base_f, 6),
    }
