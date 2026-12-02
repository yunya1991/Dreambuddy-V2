"""40/43 约束只读加载 + 仓位钳位（约束只钳位，不进矛盾评分）。

F5 direction_leak_check：constraint 通道只允许方向中性的幅度量（position_band/
leverage_cap/asset_count_cap/long_count_cap/short_count_cap），禁止携带 direction/
net_bias 等方向偏置。发现方向字段时剥离并审计 degraded=direction_leak_check。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]

# 与 13/23 域一致的真值集合：MACRO_CONSTRAINT_ENFORCE 是唯一 live/shadow 总开关，
# 默认（未设置/假值）= shadow，40 caps 只记录 would_be、不落实盘定容。
_TRUE = {"1", "true", "yes", "on", "live"}


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in _TRUE


DEFAULT_STRATEGY_PATH = REPO_ROOT / "40-周期神经网络系统" / "strategy_mapping.json"
DEFAULT_STRATEGIC_PATH = (
    REPO_ROOT / "43-战略承接推演层" / "runtime" / "strategic_extension_signal.json"
)
DEFAULT_MACRO_CONSTRAINT_PATH = REPO_ROOT / "40-周期神经网络系统" / "macro_constraint.json"

DEFAULT_BAND = [0, 100]

# F5：禁止进入 constraint 通道的方向字段
_DIRECTIONAL_FIELDS = ("direction", "net_bias", "bias", "sentiment")

# F5：允许的方向中性约束字段
_CONSTRAINT_FIELDS = (
    "leverage_cap",
    "asset_count_cap",
    "long_count_cap",
    "short_count_cap",
)


def _load_json(path: str | Path | None, default_path: Path) -> dict[str, Any]:
    target = Path(path) if path else default_path
    if not target.exists():
        return {}
    return json.loads(target.read_text(encoding="utf-8"))


def _record_degraded(layer: str, source: str, reason: str, detail: str = "") -> None:
    """F4：调用 42 统一降级审计流。导入失败静默忽略。"""
    try:
        sys.path.insert(0, str(REPO_ROOT / "42-神经网络交易协调层"))
        from degraded_events import record_degraded_event

        record_degraded_event(layer, source, reason, detail)
    except Exception:  # noqa: BLE001  审计写入失败不影响主流程
        pass


def _strip_directional_fields(per_asset_class: dict) -> tuple[dict, list[str]]:
    """F5：从 per_asset_class 各组中剥离方向字段，返回 (清理后, 被剥离字段列表)。"""
    stripped: list[str] = []
    cleaned: dict[str, Any] = {}
    for ac, group in per_asset_class.items():
        if not isinstance(group, dict):
            cleaned[ac] = group
            continue
        clean_group = {k: v for k, v in group.items() if k not in _DIRECTIONAL_FIELDS}
        for f in _DIRECTIONAL_FIELDS:
            if f in group:
                stripped.append(f"{ac}.{f}={group[f]!r}")
        cleaned[ac] = clean_group
    return cleaned, stripped


def _load_macro_constraint(path: str | Path | None, degraded: list[str]) -> dict[str, Any]:
    data = _load_json(path, DEFAULT_MACRO_CONSTRAINT_PATH)
    enforced = _env_flag("MACRO_CONSTRAINT_ENFORCE", False)
    if not data:
        degraded.append("macro_constraint_missing")
        return {"available": False, "enforced": enforced}
    caps = data.get("caps") if isinstance(data.get("caps"), dict) else {}
    return {
        "available": True,
        "enforced": enforced,
        "state": data.get("state"),
        "generated_at": data.get("generated_at"),
        "expires_at": data.get("expires_at"),
        "gross_exposure_pct": caps.get("gross_exposure_pct"),
        "per_class_pct": caps.get("per_class_pct") or {},
        "per_symbol_pct": caps.get("per_symbol_pct"),
    }


def load_constraints(
    strategy_mapping_path: str | Path | None = None,
    strategic_extension_path: str | Path | None = None,
    macro_constraint_path: str | Path | None = None,
) -> dict[str, Any]:
    degraded: list[str] = []
    strategy = _load_json(strategy_mapping_path, DEFAULT_STRATEGY_PATH)
    strategic = _load_json(strategic_extension_path, DEFAULT_STRATEGIC_PATH)
    macro_constraint = _load_macro_constraint(macro_constraint_path, degraded)

    if not strategy:
        degraded.append("strategy_mapping_missing")
        _record_degraded(
            "50",
            "constraint_loader",
            "bridge_closed_using_defaults",
            "strategy_mapping.json missing, using DEFAULT_BAND",
        )
    if not strategic:
        degraded.append("strategic_extension_missing")
        _record_degraded(
            "50",
            "constraint_loader",
            "bridge_closed_using_defaults",
            "strategic_extension_signal.json missing",
        )

    band = strategy.get("strategy_suggestion", {}).get("position_band_pct", DEFAULT_BAND)
    freeze = bool(strategy.get("risk_guards", {}).get("event_window", {}).get("in_window", False))
    confidence = strategy.get("risk_guards", {}).get("effective_confidence")

    # 43 落盘结构：per_asset_class/asset_groups 嵌套在 payload 内；兼容顶层旧格式（payload 优先，顶层回退）
    _payload = strategic.get("payload") if isinstance(strategic.get("payload"), dict) else {}
    per_asset_class = _payload.get("per_asset_class") or strategic.get("per_asset_class") or {}
    asset_groups = _payload.get("asset_groups") or strategic.get("asset_groups") or {}

    # F5：剥离方向字段，审计 direction_leak_check
    per_asset_class, stripped = _strip_directional_fields(per_asset_class)
    if stripped:
        degraded.append("direction_leak_check")
        _record_degraded(
            "50",
            "constraint_loader",
            "direction_leak_check",
            f"stripped directional fields: {', '.join(stripped)}",
        )

    tier_constraints: dict[str, Any] = {}
    for field in _CONSTRAINT_FIELDS:
        for group in per_asset_class.values():
            if isinstance(group, dict) and group.get(field) is not None:
                tier_constraints[field] = group[field]
                break

    return {
        "position_band": band,
        "freeze": freeze,
        "effective_confidence": confidence,
        "per_asset_class": per_asset_class,
        "asset_groups": asset_groups,
        "leverage_cap": tier_constraints.get("leverage_cap"),
        "asset_count_cap": tier_constraints.get("asset_count_cap"),
        "long_count_cap": tier_constraints.get("long_count_cap"),
        "short_count_cap": tier_constraints.get("short_count_cap"),
        "net_bias": None,  # F5：方向字段强制置空，不进约束通道
        "macro_constraint": macro_constraint,
        "degraded": degraded,
        "direction_leak_check": {
            "stripped_fields": stripped,
            "passed": not stripped,
        },
    }


def clamp_position(constraints: dict[str, Any], raw: float, asset_class: str) -> float:
    band = constraints.get("per_asset_class", {}).get(asset_class, {}).get("position_band")
    if not isinstance(band, (list, tuple)) or len(band) != 2:
        band = constraints.get("position_band", DEFAULT_BAND)
    low, high = float(band[0]), float(band[1])

    # P2-4：40 宏观约束只收紧（per_class 优先；gross 作为全局上限）。caps 为 0-1 比例。
    caps = constraints.get("macro_constraint") or {}
    per_class = caps.get("per_class_pct") or {}
    gross_cap = caps.get("gross_exposure_pct")
    enforced = bool(caps.get("enforced", False))

    # would_be：若 40 caps 生效会收紧到的上限（用于反事实对照审计）
    would_be_high = high
    class_cap = per_class.get(asset_class)
    if class_cap is not None:
        would_be_high = min(would_be_high, float(class_cap) * 100.0)
    if gross_cap is not None:
        would_be_high = min(would_be_high, float(gross_cap) * 100.0)

    # shadow 守卫：ENFORCE=false（默认）时 40 caps 不落实盘，只记录 would_be
    effective_high = would_be_high if enforced else high
    low = min(low, effective_high)
    result = max(low, min(effective_high, float(raw)))

    # 审计（仅当 40 caps 可用时记录；供决策 payload 透传与反事实复盘）
    if per_class or gross_cap is not None:
        would_be = max(min(low, would_be_high), min(would_be_high, float(raw)))
        audit = caps.setdefault("clamp_audit", {})
        audit[asset_class] = {
            "enforced": enforced,
            "cap_source": "40-macro-constraint" if enforced else "40-macro-constraint-shadow",
            "cap_before": float(raw),
            "cap_after": result if enforced else float(raw),
            "cap_after_would_be": would_be,
            "band_high": high,
            "class_cap_pct": class_cap,
            "gross_cap_pct": gross_cap,
        }
    return result
