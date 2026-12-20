# -*- coding: utf-8 -*-
"""杠杆档位映射（单点定义，禁止在 23 域重复实现）。

阶段 0 只允许 `mode=fixed`（恒 3x）；`mode=tiered` 为阶段 2 预留。
所有异常路径一律回退 3x（FAIL-OPEN），不阻断下单。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config" / "leverage_tier_map.json"
DEFAULT_LEVERAGE = 3
MIN_LEVERAGE = 1
MAX_LEVERAGE = 7
_FALLBACK_TIERS: dict[str, int] = {"probe": 3, "low": 3, "mid": 5, "high": 7}
# 调用方 tier 取值域（23 域 track/tier 命名）；未知 tier 按 probe 处理。
_KNOWN_TIERS = {"probe", "standard", "trend"}

_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _resolve_path(config_path: str | Path | None) -> Path:
    if config_path is not None:
        return Path(config_path)
    env_path = os.environ.get("EXEC_LEVERAGE_TIER_MAP", "").strip()
    return Path(env_path) if env_path else DEFAULT_CONFIG_PATH


def _load_config(path: Path) -> dict[str, Any]:
    key = str(path)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    cached = _CACHE.get(key)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    _CACHE[key] = (mtime, data)
    return data


def _safe_leverage(value: Any) -> int | None:
    try:
        lev = int(value)
    except (TypeError, ValueError):
        return None
    if lev < MIN_LEVERAGE or lev > MAX_LEVERAGE:
        return None
    return lev


def _parse_confidence(value: Any) -> float | None:
    if value is None:
        return None
    try:
        conf = float(value)
    except (TypeError, ValueError):
        return None
    if conf != conf:  # NaN
        return None
    return min(max(conf, 0.0), 1.0)


def _parse_pct(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _tier_leverage(tiers: dict[str, Any], name: str) -> int | None:
    return _safe_leverage(tiers.get(name))


def with_high_vol_downgrade(leverage: int) -> int:
    """高波动降一档；无更低档时保持原值。"""
    lev = _safe_leverage(leverage)
    if lev is None:
        return DEFAULT_LEVERAGE
    ladder = sorted({v for v in _FALLBACK_TIERS.values() if v < lev}, reverse=True)
    return ladder[0] if ladder else lev


def resolve_leverage(
    tier: str | None,
    confidence: float | None = None,
    vol_regime: str | None = None,
    *,
    config_path: str | Path | None = None,
    config: dict[str, Any] | None = None,
) -> int:
    """返回本单杠杆倍数。

    - `mode=fixed`：恒返回 `fixed`（默认 3，越界回 3）。
    - `mode=tiered`：probe 恒 probe 档；缺失 confidence 回 probe；否则按 p40/p75 分档。
    - 配置缺失/损坏/字段非法：回 3，不抛异常。
    """
    cfg = config if isinstance(config, dict) else _load_config(_resolve_path(config_path))
    if not cfg:
        return DEFAULT_LEVERAGE

    tiers = cfg.get("tiers")
    if not isinstance(tiers, dict):
        tiers = _FALLBACK_TIERS

    mode = str(cfg.get("mode") or "fixed").strip().lower()
    name = str(tier or "").strip().lower()

    if mode != "tiered":
        return _safe_leverage(cfg.get("fixed")) or DEFAULT_LEVERAGE

    probe = _tier_leverage(tiers, "probe") or DEFAULT_LEVERAGE
    if name == "probe" or name not in _KNOWN_TIERS:
        return probe

    conf = _parse_confidence(confidence)
    if conf is None:
        return probe

    p40 = _parse_pct(cfg.get("p40"), 0.55)
    p75 = _parse_pct(cfg.get("p75"), 0.70)
    if conf >= p75:
        leverage = _tier_leverage(tiers, "high")
    elif conf >= p40:
        leverage = _tier_leverage(tiers, "mid")
    else:
        leverage = _tier_leverage(tiers, "low")
    leverage = leverage or probe

    if bool(cfg.get("high_vol_downgrade", True)) and str(vol_regime or "").strip().lower() in {
        "high",
        "extreme",
    }:
        leverage = with_high_vol_downgrade(leverage)
    return leverage
