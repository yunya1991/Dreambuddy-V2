"""C4 当下宏观语义评估（只用于面板，不参与历史物化/训练矩阵）。

历史健康状态回答“样本是否足够校准”，当下评估回答“最新真实观测意味着什么”。
两者刻意分离：短历史可以有即时方向，但不能伪装成经过历史验证的概率或强度。
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any, Sequence

from . import panel_source as PS

MONTHLY_SERIES = {
    "cpi_z_momentum": ("CPIAUCSL", "value", "降温偏多", "升温偏空"),
    "ppi_z_momentum": ("PPIACO", "value", "降温偏多", "升温偏空"),
    "fed_funds": ("FEDFUNDS", "value", "利率下调偏多", "利率上调偏空"),
}
POLICY_PROBABILITIES = {
    "fed_hike_prob": "加息预期",
    "fed_hold_prob": "持稳预期",
}
_CURRENT_BASIS = {
    "cpi_z_momentum": "最新 CPI 观测环比方向",
    "ppi_z_momentum": "最新 PPI 观测环比方向",
    "fed_funds": "最新联邦基金利率观测变化",
    "fed_hike_prob": "当下加息概率：升高代表紧缩预期",
    "fed_hold_prob": "当下持稳概率：相对加息/降息更偏稳定",
}


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _base(factor_name: str, as_of: int | None) -> dict[str, Any]:
    return {
        "factor": factor_name,
        "direction": None,
        "strength": None,
        "direction_label": None,
        "basis": None,
        "basis_label": _CURRENT_BASIS.get(factor_name),
        "calibrated": False,
        "as_of": int(as_of) if as_of is not None else int(time.time()),
        "observation_ts": None,
        "release_ts": None,
        "release_age_days": None,
        "latest_value": None,
        "previous_value": None,
        "value_change": None,
        "reason": None,
    }


def assess_monthly_change(
    factor_name: str,
    *,
    timestamps: Sequence[int],
    values: Sequence[float],
    release_ts: Sequence[int] | None,
    as_of: int | None,
) -> dict[str, Any]:
    """最近两个已发布观测的增减；不按指数绝对值或月初形状猜测方向。"""
    out = _base(factor_name, as_of)
    out["basis"] = "latest_observation_change"
    if factor_name not in MONTHLY_SERIES:
        out["reason"] = "unsupported_factor"
        return out
    cutoff = int(as_of) if as_of is not None else int(time.time())
    visible: list[int] = []
    for i, ts in enumerate(timestamps):
        released = None
        if release_ts is not None and i < len(release_ts):
            candidate = release_ts[i]
            if candidate is not None and math.isfinite(float(candidate)):
                released = int(candidate)
        # 无该点发布证据时保留原观测；有证据则严格按真实可见时间截断。
        if released is not None and released > cutoff:
            continue
        if int(ts) > cutoff:
            continue
        visible.append(i)
    if not visible:
        out["reason"] = "current_observation_missing"
        return out

    by_period: dict[int, int] = {}
    for i in visible:
        by_period[int(timestamps[i])] = i
    ordered = [by_period[ts] for ts in sorted(by_period)]
    latest_i = ordered[-1]
    latest = _finite(values[latest_i]) if latest_i < len(values) else None
    if latest is None:
        out["reason"] = "current_observation_missing"
        return out
    out["observation_ts"] = int(timestamps[latest_i])
    out["latest_value"] = latest
    latest_release = (
        release_ts[latest_i] if release_ts is not None and latest_i < len(release_ts) else None
    )
    if latest_release is not None and math.isfinite(float(latest_release)):
        out["release_ts"] = int(latest_release)
        out["release_age_days"] = max(0, (cutoff - out["release_ts"]) // 86400)

    previous_i = next((i for i in reversed(ordered[:-1]) if _finite(values[i]) is not None), None)
    if previous_i is None:
        out["reason"] = "previous_observation_missing"
        return out
    previous = _finite(values[previous_i])
    assert previous is not None
    delta = latest - previous
    out.update(previous_value=previous, value_change=delta)
    cooling_label, heating_label = MONTHLY_SERIES[factor_name][2:]
    if delta < 0:
        direction, label = 1, cooling_label
    elif delta > 0:
        direction, label = -1, heating_label
    else:
        direction, label = 0, "维持不变"
    out.update(direction=direction, strength=None, direction_label=label)
    return out


def assess_policy_probability(
    factor_name: str,
    probability: Any,
    *,
    observed_ts: int | None,
    as_of: int | None = None,
) -> dict[str, Any]:
    """当前真实概率 → 风险资产方向；概率是强度，不是历史校准置信度。"""
    out = _base(factor_name, as_of)
    out["basis"] = "current_policy_probability"
    value = _finite(probability)
    if factor_name not in POLICY_PROBABILITIES or value is None or not 0.0 <= value <= 1.0:
        out["reason"] = "current_probability_missing"
        return out
    out["observation_ts"] = int(observed_ts) if observed_ts is not None else None
    out["latest_value"] = value
    if factor_name == "fed_hike_prob":
        direction = -1 if value > 0 else 0
        label = "加息预期偏空" if direction < 0 else "加息概率为零"
    else:
        direction = 1 if value > 0 else 0
        label = "持稳预期偏多" if direction > 0 else "持稳概率为零"
    out.update(direction=direction, strength=value, direction_label=label)
    return out


def load_current_assessment(
    db_path,
    factor_name: str,
    *,
    as_of: int | None,
    display_mode: bool = True,
) -> dict[str, Any] | None:
    """从面板库读取最新原始观测，复用 source policy 与 PIT 截断。"""
    db_path = Path(db_path)
    if factor_name in MONTHLY_SERIES:
        sub, metric = MONTHLY_SERIES[factor_name][:2]
        raw = PS.load_metric_series(db_path, sub, metric, as_of=as_of, display_mode=display_mode)
        # 历史严格 PIT 序列要求日历全覆盖；当下卡片只需要每个观测自己的发布证据。
        calendar = PS.load_release_calendar(db_path, sub, metric)
        releases = [calendar.get(int(ts), (None, ""))[0] for ts in raw.timestamps]
        return assess_monthly_change(
            factor_name,
            timestamps=raw.timestamps.tolist(),
            values=raw.values.tolist(),
            release_ts=releases,
            as_of=as_of,
        )
    if factor_name in POLICY_PROBABILITIES:
        raw = PS.load_metric_series(
            db_path,
            "fedwatch",
            factor_name.replace("fed_", ""),
            as_of=as_of,
            display_mode=display_mode,
        )
        if raw.n == 0:
            return assess_policy_probability(factor_name, None, observed_ts=None, as_of=as_of)
        return assess_policy_probability(
            factor_name,
            raw.values[-1],
            observed_ts=int(raw.timestamps[-1]),
            as_of=as_of,
        )
    return None


def latest_direction(factor: dict[str, Any]) -> int | None:
    """矩阵/表格优先采用当下语义；历史力量方向仅作已有数据的回退。"""
    current = factor.get("current_assessment") or {}
    direction = current.get("direction")
    if direction is not None:
        return int(direction)
    force_latest = (factor.get("force") or {}).get("latest") or {}
    direction = force_latest.get("direction")
    if direction is not None:
        return int(direction)
    for point in reversed(factor.get("series") or []):
        if point.get("dir") is not None:
            return int(point["dir"])
    return None
