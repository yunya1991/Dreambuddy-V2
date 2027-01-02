"""资产级 TP profile 的资产分类、配置读取与旧仓兼容解析。

纯计算放在 ``tp_policy``；本模块允许读取 V15 配置和资产注册表，供实盘、
回测与资金/贝叶斯优化器共用同一套 profile 构造规则。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from config_loader import get_config_float
from symbol_mapper import get_category

PROFILE_SCHEMA = "asset_tp_profile_v1"
LEGACY_TP_PROFILE_SCHEMA = "ratio_scaled_v1_legacy"

_LEGACY_TP_PROFILE: Dict[str, Any] = {
    "profile_schema": LEGACY_TP_PROFILE_SCHEMA,
    "asset_class": "crypto",
    "initial_mode": "dynamic",
    "base_pct": 0.04,
    "floor_pct": 0.04,
    "cap_pct": 0.08,
    "decay_start_hours": 24.0,
    "decay_end_hours": 72.0,
}


def canonical_asset_class(
    coin_or_class: Optional[str],
    category_getter=None,
) -> str:
    """把 SymbolMapper 的 stock/crypto 分类统一成 profile 使用的资产类别。"""
    value = str(coin_or_class or "").strip().lower()
    if value in {"us_stock", "stock", "equity", "us_equity", "etf", "us_etf"}:
        return "us_stock"
    if value in {"crypto", "cryptocurrency", "digital_asset"}:
        return "crypto"
    if value in {"commodity", "precious_metal", "industrial_metal", "energy", "agriculture"}:
        return "commodity"

    getter = category_getter or get_category
    try:
        category = getter(value)
        category_value = getattr(category, "value", category)
        category_text = str(category_value or "").strip().lower()
        if category_text in {"stock", "us_stock", "equity", "etf", "us_etf"}:
            return "us_stock"
        if category_text in {"commodity", "industrial_metal", "precious_metal"}:
            # 预算层使用独立 commodity 桶；TP 参数仍沿用动态 profile 口径。
            return "commodity"
    except Exception:
        # 未知代币默认按加密高波动 profile 处理；分类器异常不应阻断交易/回测。
        pass
    return "crypto"


def build_asset_tp_profile(coin_or_class: Optional[str]) -> Dict[str, Any]:
    """读取当前 ENV/配置，构造资产级 TP profile（实盘开仓时应冻结进 state）。"""
    asset_class = canonical_asset_class(coin_or_class)

    if asset_class == "us_stock":
        return {
            "profile_schema": PROFILE_SCHEMA,
            "asset_class": asset_class,
            "initial_mode": "anchored",
            "base_pct": get_config_float("V15_STOCK_TP_BASE_PCT", 0.05),
            "floor_pct": get_config_float("V15_STOCK_TP_FLOOR_PCT", 0.02),
            "cap_pct": get_config_float("V15_STOCK_TP_CAP_PCT", 0.05),
            "decay_start_hours": get_config_float("V15_STOCK_TP_DECAY_START_HOURS", 24.0),
            "decay_end_hours": get_config_float("V15_STOCK_TP_DECAY_END_HOURS", 72.0),
        }

    if asset_class == "commodity":
        # 第一版仅冻结类别标签；TP/floor/cap 与原 crypto 动态参数完全一致。
        return {
            "profile_schema": PROFILE_SCHEMA,
            "asset_class": "commodity",
            "initial_mode": "dynamic",
            "base_pct": get_config_float("BASE_TP_PCT", 0.04),
            "floor_pct": get_config_float("TP_FLOOR_PCT", 0.04),
            "cap_pct": get_config_float("TP_CAP_PCT", 0.08),
            "decay_start_hours": get_config_float("TP_DECAY_START_HOURS", 24.0),
            "decay_end_hours": get_config_float("TP_DECAY_END_HOURS", 72.0),
        }

    return {
        "profile_schema": PROFILE_SCHEMA,
        "asset_class": "crypto",
        "initial_mode": "dynamic",
        "base_pct": get_config_float("BASE_TP_PCT", 0.04),
        "floor_pct": get_config_float("TP_FLOOR_PCT", 0.04),
        "cap_pct": get_config_float("TP_CAP_PCT", 0.08),
        "decay_start_hours": get_config_float("TP_DECAY_START_HOURS", 24.0),
        "decay_end_hours": get_config_float("TP_DECAY_END_HOURS", 72.0),
    }


def legacy_tp_profile() -> Dict[str, Any]:
    """旧仓缺少冻结 profile 时使用的不可变历史口径副本。"""
    return dict(_LEGACY_TP_PROFILE)


def resolve_position_tp_profile(
    pos: Optional[Dict[str, Any]],
    coin: Optional[str] = None,
) -> Dict[str, Any]:
    """优先使用开仓冻结的 profile；旧仓缺字段时回退历史 legacy profile。"""
    if isinstance(pos, dict):
        stored = pos.get("tp_profile")
        if isinstance(stored, dict) and stored.get("floor_pct") is not None:
            profile = dict(stored)
            profile.setdefault("profile_schema", PROFILE_SCHEMA)
            profile.setdefault(
                "asset_class",
                pos.get("asset_class") or canonical_asset_class(coin),
            )
            return profile
    return legacy_tp_profile()
