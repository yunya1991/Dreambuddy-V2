"""regime_context — 复用 48 regime + 40 美林象限的确认/平滑与强度乘数（SPEC-29 P1-10）。

29 侧**不重复实现** regime 计算：
    * 48 `metrics/regime.py` 负责 VIX/F&G → `risk_on / risk_off / risk_neutral / crisis`；
    * 40 `p2_asset_rotation` / `p4_strategy_mapping` 负责美林四象限
      （recovery / reflation / overheat / stagflation）。
本模块只做三件事：
    1. 读取最新 48 RegimeSchema 与 40 象限（缺失 → 降级，不阻断）；
    2. 按 D14 做「确认 2 日、最短 3 日」的平滑，输出可追溯的四态；
    3. 给出强度乘数（risk_off 收紧；crisis 0.65 按 D15 默认不启用）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping

__all__ = [
    "RegimeTracker",
    "normalize_label",
    "strength_multiplier",
    "build_regime_context",
    "load_latest_regime",
    "load_quadrant",
    "make_default_provider",
]

DEFAULT_REGIME_DIR = Path(__file__).resolve().parents[2] / "48-涌现架构" / "runtime" / "regime"
DEFAULT_QUADRANT_PATH = (
    Path(__file__).resolve().parents[2] / "40-周期神经网络系统" / "asset_rotation.json"
)
DEFAULT_CONFIRM_DAYS = 2
DEFAULT_MIN_DAYS = 3

_LABEL_MAP = {
    "risk_on": "risk_on",
    "risk_off": "risk_off",
    "risk_neutral": "neutral",
    "neutral": "neutral",
    "crisis": "crisis",
}

# D15：危机 0.65 与分批平仓暂不启用（保持 1.0，待回放验证后打开）
CRISIS_MULTIPLIER_ENABLED = False
_BASE_MULTIPLIER = {"risk_on": 1.0, "neutral": 1.0, "risk_off": 0.85, "crisis": 0.65}
_QUADRANT_MULTIPLIER = {
    "recovery": 1.0,
    "reflation": 1.0,
    "overheat": 0.95,
    "stagflation": 0.90,
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def normalize_label(label: Any) -> str:
    return _LABEL_MAP.get(str(label or "").lower(), "neutral")


class RegimeTracker:
    """四态平滑器：连续 2 日同向且累计 ≥3 日才确认，否则沿用上次确认值。"""

    def __init__(
        self,
        *,
        confirm_days: int = DEFAULT_CONFIRM_DAYS,
        min_days: int = DEFAULT_MIN_DAYS,
        max_history: int = 10,
    ) -> None:
        self.confirm_days = max(1, int(confirm_days))
        self.min_days = max(1, int(min_days))
        self.max_history = max(self.min_days, int(max_history))
        self.history: list[tuple[str | None, str]] = []
        self.confirmed_label = "neutral"

    def update(self, label: Any, *, as_of: str | None = None) -> dict:
        raw = normalize_label(label)
        self.history.append((as_of, raw))
        if len(self.history) > self.max_history:
            self.history = self.history[-self.max_history :]

        streak = 0
        for _day, value in reversed(self.history):
            if value != raw:
                break
            streak += 1
        confirmed = len(self.history) >= self.min_days and streak >= self.confirm_days
        if confirmed:
            self.confirmed_label = raw
        return {
            "label": self.confirmed_label,
            "raw_label": raw,
            "confirmed": confirmed,
            "observed_days": len(self.history),
            "confirm_days": self.confirm_days,
            "min_days": self.min_days,
        }


def strength_multiplier(
    label: Any,
    quadrant: str | None = None,
    *,
    crisis_enabled: bool | None = None,
) -> float:
    """按 regime 与象限给出强度乘数（只收紧，不放大）。"""
    normalized = normalize_label(label)
    enabled = CRISIS_MULTIPLIER_ENABLED if crisis_enabled is None else bool(crisis_enabled)
    multiplier = _BASE_MULTIPLIER.get(normalized, 1.0)
    if normalized == "crisis" and not enabled:
        multiplier = 1.0
    if quadrant:
        multiplier *= _QUADRANT_MULTIPLIER.get(str(quadrant).lower(), 1.0)
    return round(_clamp(multiplier, 0.5, 1.0), 4)


def load_latest_regime(directory: str | Path | None = None) -> dict | None:
    """读取 48 runtime/regime 下按日期命名的最后一个 JSON；缺失/损坏返回 None。"""
    path = Path(directory) if directory else DEFAULT_REGIME_DIR
    try:
        files = sorted(item for item in path.glob("*.json") if item.is_file())
    except OSError:
        return None
    for candidate in reversed(files):
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict):
            payload.setdefault("_source_path", str(candidate))
            return payload
    return None


def load_quadrant(path: str | Path | None) -> dict | None:
    """读取 40 旋转/映射产物里的 `merrill_clock`；缺失返回 None。"""
    if not path:
        return None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    clock = payload.get("merrill_clock") if isinstance(payload, Mapping) else None
    return dict(clock) if isinstance(clock, Mapping) else None


def build_regime_context(
    regime_schema: Mapping[str, Any] | None = None,
    quadrant: Mapping[str, Any] | str | None = None,
    *,
    tracker: RegimeTracker | None = None,
    crisis_enabled: bool | None = None,
) -> dict:
    """组合 48 四态 + 40 象限，输出带平滑与乘数的上下文。"""
    if not isinstance(regime_schema, Mapping):
        return {
            "available": False,
            "degraded": True,
            "label": "neutral",
            "raw_label": None,
            "quadrant": None,
            "confirmed": False,
            "strength_multiplier": 1.0,
            "reason": "regime_unavailable",
        }

    raw_label = regime_schema.get("label")
    classifier = tracker or RegimeTracker()
    smooth = classifier.update(raw_label, as_of=regime_schema.get("as_of"))
    if isinstance(quadrant, Mapping):
        quadrant_name = quadrant.get("quadrant")
    else:
        quadrant_name = quadrant
    confidence = regime_schema.get("confidence")
    degraded = bool(regime_schema.get("degraded")) or (
        confidence is not None and float(confidence) < 0.5
    )
    return {
        "available": True,
        "degraded": degraded,
        "as_of": regime_schema.get("as_of"),
        "label": smooth["label"],
        "raw_label": smooth["raw_label"],
        "quadrant": quadrant_name,
        "confirmed": smooth["confirmed"],
        "observed_days": smooth["observed_days"],
        "confirm_days": smooth["confirm_days"],
        "min_days": smooth["min_days"],
        "confidence": confidence,
        "strength_multiplier": strength_multiplier(
            smooth["label"], quadrant_name, crisis_enabled=crisis_enabled
        ),
        "source": {
            "regime_48": regime_schema.get("_source_path") or "48/runtime/regime",
            "quadrant_40": "40/p4_strategy_mapping.merrill_clock" if quadrant_name else None,
        },
        "reason": "ok",
    }


def make_default_provider(
    quadrant_path: str | Path | None = None,
    *,
    tracker: RegimeTracker | None = None,
    regime_dir: str | Path | None = None,
) -> Any:
    """构造 gate runner 用的 regime_provider（48 最新态 + 40 象限 + 平滑器）。"""
    quadrant_path = quadrant_path or os.getenv("REGIME_QUADRANT_PATH") or DEFAULT_QUADRANT_PATH
    state_tracker = tracker or RegimeTracker()

    def _provider(_moment: Any = None) -> dict:
        schema = load_latest_regime(regime_dir)
        quadrant = load_quadrant(quadrant_path)
        return build_regime_context(schema, quadrant, tracker=state_tracker)

    return _provider
