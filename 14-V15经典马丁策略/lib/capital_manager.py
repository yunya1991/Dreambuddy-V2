#!/usr/bin/env python3
"""
资金管理计算器 - 马丁策略专用（贝叶斯优化版）

核心策略：底仓现货思维 + 黑天鹅加仓 + 三屏趋势过滤
- 底仓22%资金 + 5倍杠杆 ≈ 110%现货敞口（平时略占优，有止盈机制）
- 加仓间距保持不变（8%基准），用于黑天鹅时拉低成本
- 止盈固定4%（BTC基准，其他币种按波动率放大）
- 趋势过滤：周线+日线MA104双周期都看空时禁止做多马丁

三大维度参数来源：
1. 波动率维度：止盈/加仓间距按币种波动率动态调整（BTC基准）
2. 趋势过滤维度：周线+日线MA104双周期趋势一致性检查
3. 资金管理维度：底仓22%/杠杆5x/加仓分配由贝叶斯优化确定

计算逻辑：
1. 单仓位完整资金需求 = 底仓 + 3次加仓
2. 底仓 = BASE_POSITION_PCT * TOTAL_BUDGET
3. 加仓1 = ADDON1_PCT * TOTAL_BUDGET
4. 加仓2 = ADDON2_PCT * TOTAL_BUDGET
5. 加仓3 = ADDON3_PCT * TOTAL_BUDGET
6. 单仓位总需求 = 底仓 + 加仓1 + 加仓2 + 加仓3

可用资金 >= 单仓位总需求 * 2 时，允许开新单
可用资金 < 单仓位总需求 时，禁止开新单
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(BASE_DIR / "lib"))
from asset_budget_policy import (  # noqa: E402
    DEFAULT_BUDGET_TIER_FALLBACK,
    DEFAULT_BUDGET_TIER_MODE,
    DEFAULT_CLASS_BUDGET_WEIGHTS,
    DEFAULT_GROUP_HARD_CAPS,
    DEFAULT_GROUP_QUOTAS,
    DEFAULT_MARGIN_TARGET_PCT,
    DEFAULT_POLICY_SNAPSHOT_MAX_AGE_SEC,
    DEFAULT_TOTAL_SLOTS,
    budget_slots_for_class,
    budget_tier_for_risk_band,
    build_class_budget,
    derive_budget_weights,
    derive_group_quotas,
    evaluate_slot_group,
    parse_class_value_map,
    parse_group_hard_caps,
    parse_group_map,
    resolve_asset_class,
)
from token_pool_loader import load_coins_with_override  # noqa: E402

try:
    from config_loader import (
        get_config,
        get_config_float,
        get_config_int,
        load_config,
    )

    load_config("v15")
except Exception:
    pass

# 统一交易对适配层
try:
    from symbol_mapper import is_supported as _coin_supported
    from symbol_mapper import to_swap
except Exception:

    def to_swap(coin, exchange="okx"):
        return f"{coin}-USDT-SWAP"

    def _coin_supported(coin, exchange="okx"):
        return True


# ── 贝叶斯优化后的参数（底仓现货思维 + 黑天鹅加仓，最大5单：1首单+4加仓）──
TOTAL_BUDGET = get_config_float("TOTAL_BUDGET", 100)
MAX_CONCURRENT_POSITIONS = get_config_int("MAX_CONCURRENT_POSITIONS", DEFAULT_TOTAL_SLOTS)
MAX_ADDONS_PER_POSITION = get_config_int(
    "MAX_ADDONS_PER_POSITION", 4
)  # 4档加仓=总5单（实盘测试版本）
ADDON_PCT = get_config_float("ADDON_PCT", 0.08)  # 加仓间距（保持不变）

# 底仓22% + 杠杆5x（现货思维）
BASE_POSITION_PCT = get_config_float("BASE_POSITION_PCT", 0.22)
LEVERAGE = get_config_float("LEVERAGE", 5.0)

# Kelly 底仓优化开关（true=凯利公式计算底仓，false=固定22%基线等价）
V15_USE_KELLY = str(get_config("V15_USE_KELLY", "false")).lower() == "true"

# ── 资金模式切换开关（默认 dynamic，暂时禁用 fixed；保留配置允许未来切换）──
#   "dynamic" : 优先读取 OKX 实盘账户余额（total_eq / avail_balance），失败时回退到 TOTAL_BUDGET（仅兜底，不改变模式判定）
#   "fixed"   : 完全忽略 OKX 余额，强制使用配置的 TOTAL_BUDGET 作为预算源（总权益=可用余额=TOTAL_BUDGET，已用保证金=0）
_V15_CAPITAL_MODE_RAW = str(get_config("V15_CAPITAL_MODE", "dynamic")).lower().strip()
V15_CAPITAL_MODE = "fixed" if _V15_CAPITAL_MODE_RAW == "fixed" else "dynamic"
# 显式兜底：若配置错误（拼写错误/未知值），默认走 dynamic
if V15_CAPITAL_MODE not in ("dynamic", "fixed"):
    V15_CAPITAL_MODE = "dynamic"


def _get_effective_base_pct() -> float:
    """获取生效的底仓比例。

    V15_USE_KELLY=true: 从 trade_history.json 读取历史交易，用凯利公式计算最优底仓
                        样本不足（<20笔）或计算失败时回退 BASE_POSITION_PCT
    V15_USE_KELLY=false: 固定返回 BASE_POSITION_PCT（基线等价）
    """
    if not V15_USE_KELLY:
        return BASE_POSITION_PCT
    try:
        trade_history_file = BASE_DIR / "data" / "trade_history.json"
        if not trade_history_file.exists():
            return BASE_POSITION_PCT
        history = json.loads(trade_history_file.read_text(encoding="utf-8"))
        if not isinstance(history, list) or len(history) < 20:
            return BASE_POSITION_PCT
        from kelly_optimizer import calculate_kelly_from_trades

        kp = calculate_kelly_from_trades(history, base_pct=BASE_POSITION_PCT)
        if kp.used_kelly:
            return kp.final_pct
        return BASE_POSITION_PCT
    except Exception:
        return BASE_POSITION_PCT


# 加仓资金分配（金字塔结构：越跌加仓越大，经典马丁）
ADDON1_PCT = get_config_float("ADDON1_PCT", 0.05)  # 加仓1：5%（黑天鹅第一档）
ADDON2_PCT = get_config_float("ADDON2_PCT", 0.10)  # 加仓2：10%
ADDON3_PCT = get_config_float("ADDON3_PCT", 0.20)  # 加仓3：20%
ADDON4_PCT = get_config_float("ADDON4_PCT", 0.35)  # 加仓4：35%（最深档，5单结构的末端黑天鹅加仓）

MAX_POSITION_PCT = get_config_float("MAX_POSITION_PCT", 0.60)
MIN_MARGIN_USD = get_config_float("MIN_MARGIN_USD", 30)


# ═══════════════════════════════════════════════════════════════════════════
# §1/§2/§3 动态V15预算池配置（spec 2026-09-01）
# 全部 FAIL-OPEN：任何异常/非数字/拼写错误→硬编码安全默认值，不抛异常
# ═══════════════════════════════════════════════════════════════════════════
def _safe_cfg_float(key: str, default: float) -> float:
    try:
        v = get_config(key, None)
        if v is None or str(v).strip() == "":
            return float(default)
        return float(v)
    except Exception:
        return float(default)


def _safe_cfg_bool(key: str, default: bool) -> bool:
    try:
        v = get_config(key, None)
        if v is None or str(v).strip() == "":
            return bool(default)
        return str(v).strip().lower() in ("1", "true", "yes", "on", "enabled")
    except Exception:
        return bool(default)


def _safe_cfg_str(key: str, default: str) -> str:
    try:
        v = get_config(key, None)
        if v is None or str(v).strip() == "":
            return str(default)
        return str(v).strip().lower()
    except Exception:
        return str(default)


# §1 预算分子：默认POOL=$200, UTIL=1.0, CAP=50%权益
# ⚠️ V15_POOL_SIZE_USDT 是预算池的**下限保障（floor）**，不是单笔/总额上限：
#    gross = max(POOL_SIZE_USDT, avail_balance) × UTIL，账户余额 4065 时预算仍是千级。
#    要限制规模请用下面两个 V15_MAX_* 键（默认 0 = 不钳制，字节等价旧行为）。
V15_POOL_SIZE_USDT = _safe_cfg_float("V15_POOL_SIZE_USDT", 200.0)
V15_BUDGET_UTIL_PCT = _safe_cfg_float("V15_BUDGET_UTIL_PCT", 1.0)
V15_MAX_RATIO_CAP = _safe_cfg_float("V15_MAX_RATIO_CAP", 0.5)
# T9 规模上限（名义口径，USDT）：0/未设 → 不钳制
V15_MAX_POSITION_USD = _safe_cfg_float("V15_MAX_POSITION_USD", 0.0)
V15_MAX_TOTAL_NOTIONAL_USD = _safe_cfg_float("V15_MAX_TOTAL_NOTIONAL_USD", 0.0)
# §2 已用扣减 & §3 MIN自适应
V15_DEDUCT_V15_USED = _safe_cfg_bool("V15_DEDUCT_V15_USED", True)
V15_DYNAMIC_MIN_MARGIN = _safe_cfg_bool("V15_DYNAMIC_MIN_MARGIN", True)
V15_MIN_MARGIN_FLOOR = _safe_cfg_float("V15_MIN_MARGIN_FLOOR", 5.0)
# 保证金目标模式（默认 0=关闭，行为与旧口径字节等价）：>0 时进入 margin_envelope_v2，
# 直接按「权益×PCT − 账户真实已用保证金（含外部仓/挂单冻结）」分配保证金 envelope。
V15_MARGIN_TARGET_PCT = _safe_cfg_float("V15_MARGIN_TARGET_PCT", DEFAULT_MARGIN_TARGET_PCT)
# 信号乘数中枢校准：原始 combined_mult 由置信度/趋势/波动连乘，通过门槛的强趋势信号
# 实测中位数约 1.6。v2 envelope 先除以该系数，使典型信号回到 16% 标准档；1.0=不校准。
V15_ENVELOPE_CENTER_MULT = _safe_cfg_float("V15_ENVELOPE_CENTER_MULT", 1.60)
# 已废弃：v2 envelope 直接按分层保证金预算分配，不再用经验网格系数反推名义池。
# 保留配置解析仅为兼容旧 env / 部署文件。
V15_GRID_NOTIONAL_FACTOR = _safe_cfg_float("V15_GRID_NOTIONAL_FACTOR", 2.4)
# 可用保证金缓冲：规划满档网格时预留手续费/价格与合约张数取整误差。
V15_AVAIL_CASH_BUFFER = _safe_cfg_float("V15_AVAIL_CASH_BUFFER", 1.10)
# 单币预算弹性区间（相对均分份额 base_per_coin=16%）：10%~20% → 0.625~1.25
V15_COIN_BUDGET_MIN_RATIO = _safe_cfg_float("V15_COIN_BUDGET_MIN_RATIO", 0.625)
V15_COIN_BUDGET_MAX_RATIO = _safe_cfg_float("V15_COIN_BUDGET_MAX_RATIO", 1.25)
# 单币「首单 + 全部加仓」合计保证金占权益的硬上限（用户口径：常规16%，最大20%）
V15_COIN_MARGIN_CAP_PCT = _safe_cfg_float("V15_COIN_MARGIN_CAP_PCT", 0.20)
# v2 envelope 内首单占比（base22_* profile 使用；用户确认 22%）。
V15_BASE_ENVELOPE_RATIO = _safe_cfg_float("V15_BASE_ENVELOPE_RATIO", 0.22)
# 分层策略 profile：normalized（当前云端生产形状）/ base22_equal / base22_pyramid。
LAYER_PROFILE_NORMALIZED = "normalized"
LAYER_PROFILE_EQUAL = "base22_equal"
LAYER_PROFILE_PYRAMID = "base22_pyramid"
LAYER_PROFILES = (
    LAYER_PROFILE_NORMALIZED,
    LAYER_PROFILE_EQUAL,
    LAYER_PROFILE_PYRAMID,
)
V15_LAYER_PROFILE = _safe_cfg_str("V15_LAYER_PROFILE", LAYER_PROFILE_NORMALIZED)

# 资产类别槽位/保证金子池（一期默认强制槽位配额；类别 target 随预算档）。
V15_CLASS_BUDGET_ENABLED = _safe_cfg_bool("V15_CLASS_BUDGET_ENABLED", True)
V15_CLASS_QUOTA_ENFORCE = _safe_cfg_bool("V15_CLASS_QUOTA_ENFORCE", True)
V15_CLASS_SLOT_QUOTAS_RAW = str(get_config("V15_CLASS_SLOT_QUOTAS", "") or "").strip()
V15_SLOT_GROUP_MAP_RAW = str(get_config("V15_SLOT_GROUP_MAP", "") or "").strip()
V15_SLOT_GROUP_QUOTAS_RAW = str(get_config("V15_SLOT_GROUP_QUOTAS", "") or "").strip()
V15_SLOT_GROUP_HARD_CAPS_RAW = str(get_config("V15_SLOT_GROUP_HARD_CAPS", "") or "").strip()
V15_CLASS_BUDGET_WEIGHTS_RAW = str(get_config("V15_CLASS_BUDGET_WEIGHTS", "") or "").strip()
V15_ASSET_CLASS_OVERRIDES_RAW = str(get_config("V15_ASSET_CLASS_OVERRIDES", "") or "").strip()
V15_SLOT_OVERFLOW_MAX = get_config_int("V15_SLOT_OVERFLOW_MAX", 1)
V15_CLASS_POLICY_SNAPSHOT_MAX_AGE_SEC = max(
    60,
    int(
        get_config_int(
            "V15_CLASS_POLICY_SNAPSHOT_MAX_AGE_SEC",
            DEFAULT_POLICY_SNAPSHOT_MAX_AGE_SEC,
        )
        or DEFAULT_POLICY_SNAPSHOT_MAX_AGE_SEC
    ),
)
V15_BUDGET_TIER_DEFAULT = _safe_cfg_str("V15_BUDGET_TIER_DEFAULT", DEFAULT_BUDGET_TIER_FALLBACK)
V15_BUDGET_TIER_MODE = _safe_cfg_str("V15_BUDGET_TIER_MODE", DEFAULT_BUDGET_TIER_MODE)


def _resolve_asset_class_for_symbol(symbol: str) -> str:
    overrides = parse_class_value_map(V15_ASSET_CLASS_OVERRIDES_RAW or None)
    return resolve_asset_class(symbol, overrides=overrides)


def _resolve_group_policy_config() -> dict:
    """读取当前模块配置并派生组配额/权重；测试可 patch 模块级 RAW 常量。"""

    total_slots = max(1, int(MAX_CONCURRENT_POSITIONS))
    group_map = parse_group_map(V15_SLOT_GROUP_MAP_RAW or None)
    quotas, quota_source, warnings = derive_group_quotas(
        explicit_group_quotas=V15_SLOT_GROUP_QUOTAS_RAW or None,
        legacy_class_quotas=V15_CLASS_SLOT_QUOTAS_RAW or None,
        group_map=group_map,
        total_slots=total_slots,
    )
    hard_caps, cap_warnings = parse_group_hard_caps(
        V15_SLOT_GROUP_HARD_CAPS_RAW or None,
        group_quotas=quotas,
        total_slots=total_slots,
    )
    weights, weight_source, weight_warnings = derive_budget_weights(
        explicit_weights=V15_CLASS_BUDGET_WEIGHTS_RAW or None,
        legacy_class_quotas=V15_CLASS_SLOT_QUOTAS_RAW or None,
        defaults=DEFAULT_CLASS_BUDGET_WEIGHTS,
    )
    asset_overrides = parse_class_value_map(V15_ASSET_CLASS_OVERRIDES_RAW or None)
    return {
        "total_slots": total_slots,
        "group_map": group_map,
        "asset_overrides": asset_overrides,
        "group_quotas": quotas,
        "quota_source": quota_source,
        "weight_source": weight_source,
        "config_warnings": list(warnings) + list(cap_warnings) + list(weight_warnings),
        "group_hard_caps": hard_caps,
        "budget_weights": weights,
        "overflow_max": max(0, int(V15_SLOT_OVERFLOW_MAX)),
    }


def _build_runtime_class_budget(
    *,
    asset_class: str,
    equity: float,
    class_used_margin: float,
    class_positions: int,
    budget_tier: str | None,
    slot_decision: dict | None = None,
    budget_weight: float | None = None,
    budget_slots_active: float | None = None,
    budget_slots_prospective: float | None = None,
    total_positions: int | None = None,
    group_positions: int | None = None,
    group_positions_by_group: dict | None = None,
    group_soft_quota: int | None = None,
    group_hard_cap: int | None = None,
    slot_overflow_allowed: bool | None = None,
    slot_donor_group: str | None = None,
) -> dict:
    policy_config = _resolve_group_policy_config()
    group_map = policy_config["group_map"]
    quotas = policy_config["group_quotas"]
    hard_caps = policy_config["group_hard_caps"]
    weights = policy_config["budget_weights"]
    resolved_class = str(asset_class or "").strip().lower()

    decision = slot_decision if isinstance(slot_decision, dict) else None
    if decision is None:
        decision = evaluate_slot_group(
            asset_class=resolved_class,
            class_positions=class_positions,
            group_positions=group_positions,
            group_positions_by_group=group_positions_by_group,
            total_positions=max(
                0,
                int(total_positions if total_positions is not None else class_positions),
            ),
            group_map=group_map,
            group_quotas=quotas,
            group_hard_caps=hard_caps,
            overflow_max=policy_config["overflow_max"],
            quota_enforce=V15_CLASS_QUOTA_ENFORCE,
            total_slots=policy_config["total_slots"],
        )

    slot_group = decision.get("slot_group") or resolve_asset_class(resolved_class)
    if budget_weight is None:
        budget_weight = weights.get(
            resolved_class, DEFAULT_CLASS_BUDGET_WEIGHTS.get(resolved_class, 1.0)
        )

    if budget_slots_active is None or budget_slots_prospective is None:
        active, prospective = budget_slots_for_class(
            asset_class=resolved_class,
            class_positions=class_positions,
            budget_weights=weights,
            group_map=group_map,
            group_hard_caps=hard_caps,
            slot_allowed=bool(decision.get("allowed", True)),
        )
        if budget_slots_active is None:
            budget_slots_active = active
        if budget_slots_prospective is None:
            budget_slots_prospective = prospective

    candidate_slots = (
        budget_slots_prospective if budget_slots_prospective is not None else budget_slots_active
    )
    soft_quota = group_soft_quota
    if soft_quota is None:
        soft_quota = int(
            decision.get("group_soft_quota")
            or quotas.get(slot_group, DEFAULT_GROUP_QUOTAS.get(slot_group, 0))
        )
    hard_cap = group_hard_cap
    if hard_cap is None:
        hard_cap = int(
            decision.get("group_hard_cap")
            or hard_caps.get(slot_group, DEFAULT_GROUP_HARD_CAPS.get(slot_group, 0))
        )

    return build_class_budget(
        asset_class=resolved_class,
        equity=equity,
        total_slots=policy_config["total_slots"],
        slot_quota=candidate_slots,
        budget_tier=budget_tier or V15_BUDGET_TIER_DEFAULT,
        class_used_margin=class_used_margin,
        class_positions=class_positions,
        quota_enforce=V15_CLASS_QUOTA_ENFORCE,
        budget_enforce=V15_CLASS_BUDGET_ENABLED,
        budget_weight=budget_weight,
        budget_slots_active=budget_slots_active,
        budget_slots_prospective=budget_slots_prospective,
        slot_decision=decision,
        slot_group=slot_group,
        group_positions=(
            group_positions
            if group_positions is not None
            else decision.get("group_positions", class_positions)
        ),
        group_soft_quota=soft_quota,
        group_hard_cap=hard_cap,
        slot_overflow_allowed=(
            slot_overflow_allowed
            if slot_overflow_allowed is not None
            else decision.get("slot_overflow_allowed")
        ),
        slot_donor_group=(
            slot_donor_group if slot_donor_group is not None else decision.get("slot_donor_group")
        ),
    )


def _normalize_layer_profile(profile: str | None = None) -> str:
    """Return a supported layer profile, failing back to config/default."""

    candidate = str(profile or V15_LAYER_PROFILE or "").strip().lower()
    aliases = {
        "equal": LAYER_PROFILE_EQUAL,
        "base_equal": LAYER_PROFILE_EQUAL,
        "balanced": LAYER_PROFILE_EQUAL,
        "pyramid": LAYER_PROFILE_PYRAMID,
        "base22": LAYER_PROFILE_PYRAMID,
        "defensive": LAYER_PROFILE_PYRAMID,
        "norm": LAYER_PROFILE_NORMALIZED,
        "aggressive": LAYER_PROFILE_NORMALIZED,
    }
    candidate = aliases.get(candidate, candidate)
    if candidate in LAYER_PROFILES:
        return candidate
    configured = str(V15_LAYER_PROFILE or "").strip().lower()
    configured = aliases.get(configured, configured)
    return configured if configured in LAYER_PROFILES else LAYER_PROFILE_NORMALIZED


# v2：per_coin_budget 直接表示「首单 + 全部启用加仓网格」的保证金 envelope。
MARGIN_ENVELOPE_SCHEMA = "margin_envelope_v2"
# v1：旧仓位仍使用 base/addon 比例预算 × 信号 vol_mult/size_mult 的历史口径。
LEGACY_BUDGET_SCHEMA = "ratio_scaled_v1"


# 币种池：公共代币池(token_registry.json) > V15_COINS env(override) > 硬编码默认
_RAW_COINS = load_coins_with_override(
    "V15_COINS", ["BTC", "ETH", "SOL", "ARB", "OP", "UNI", "HYPE", "OKB"]
)
FILTERED_COINS = [c for c in _RAW_COINS if _coin_supported(c, "okx")] or _RAW_COINS
V15CT_COINS = FILTERED_COINS


def _get_okx_client():
    try:
        from okx_client import OKXSimulatedClient

        config = {
            "api_key": get_config("OKX_API_KEY", ""),
            "secret_key": get_config("OKX_SECRET_KEY", ""),
            "passphrase": get_config("OKX_PASSPHRASE", ""),
            "simulated": False,
            "dry_run": False,
            "base_url": "https://www.okx.com",
            "default_inst_id": "BTC-USDT-SWAP",
            "default_usdt_amount": 100,
            "default_leverage": 5.0,
        }
        client = OKXSimulatedClient(config=config)
        return client
    except Exception:
        return None


def get_account_balance():
    client = _get_okx_client()
    if not client:
        return {
            "ok": False,
            "error": "无法连接OKX客户端",
            "total_eq": TOTAL_BUDGET,
            "avail_balance": TOTAL_BUDGET,
            "used_margin": 0,
        }

    try:
        bal = client.get_balance()
        if not bal.get("ok"):
            return {
                "ok": False,
                "error": bal.get("error", "获取余额失败"),
                "total_eq": TOTAL_BUDGET,
                "avail_balance": TOTAL_BUDGET,
                "used_margin": 0,
            }

        total_eq = float(bal.get("total_eq", TOTAL_BUDGET))
        assets = bal.get("assets", {})
        usdt = assets.get("USDT", {})
        # 优先账户级 availEq（全币种保证金口径）；旧 client/异常结构再回退 USDT availBal。
        # 禁止在 USDT 明细缺失时把 total_eq 当成可用保证金——那会在可用为 0 时严重高估。
        avail_balance = float(
            bal.get("avail_eq") if bal.get("avail_eq") is not None else usdt.get("avail", 0.0)
        )
        frozen = float(usdt.get("frozen", 0))
        used_margin = frozen

        return {
            "ok": True,
            "total_eq": round(total_eq, 2),
            "avail_balance": round(avail_balance, 2),
            "used_margin": round(used_margin, 2),
        }
    except Exception as e:
        return {
            "ok": False,
            "error": str(e),
            "total_eq": TOTAL_BUDGET,
            "avail_balance": TOTAL_BUDGET,
            "used_margin": 0,
        }


def get_current_positions():
    """获取账户所有持仓（一次性查询，不局限于 V15_COINS 配置列表）

    使用 get_all_positions() 避免：
    1. 逐个查询触发 API 限流
    2. 遗漏不在 V15_COINS 中的持仓（如外部开仓的 NEAR、ZEC）
    """
    client = _get_okx_client()
    positions = []

    if not client:
        return positions

    try:
        r = client.get_all_positions()
        if not r.get("ok"):
            return positions

        pos_map = r.get("positions", {})
        for coin, p in pos_map.items():
            pos_sz = float(p.get("pos", 0))
            if pos_sz == 0:
                continue
            pos_side = p.get("pos_side", "net")
            is_long = pos_side == "long" or (pos_side == "net" and pos_sz > 0)
            inst_id = p.get("inst_id", to_swap(coin))
            positions.append(
                {
                    "symbol": coin,
                    "inst_id": inst_id,
                    "direction": "LONG" if is_long else "SHORT",
                    "pos_side": pos_side,
                    "pos_sz": abs(pos_sz),
                    "entry_price": float(p.get("avg_px", 0)),
                    "mark_price": float(p.get("mark_px", 0)),
                    "margin": float(p.get("margin", 0)),
                    "unrealized_pnl": float(p.get("upl", 0)),
                    "upl_ratio": float(p.get("upl_ratio", 0)),
                    "lever": p.get("lever", ""),
                }
            )
    except Exception:
        pass

    return positions


def calculate_single_position_cost(budget=None):
    """计算单个仓位完整资金需求（底仓+所有加仓）

    资金模式由 ``V15_CAPITAL_MODE`` 统一开关控制（见 :func:`_resolve_capital_budget`）：

    * ``dynamic``（默认）：当 *budget* =None 时，使用 OKX 实盘账户余额；
      OKX 查询失败时自动回退到 ``TOTAL_BUDGET``（仅兜底，不改变模式判定）
    * ``fixed``：无论 *budget* 是否传值，预算都强制等于配置的 ``TOTAL_BUDGET``

    贝叶斯优化后的资金分配：
    - 底仓 = BASE_POSITION_PCT(22%) * budget
    - 加仓1 = ADDON1_PCT(5%) * budget   ← 黑天鹅第一档
    - 加仓2 = ADDON2_PCT(10%) * budget
    - 加仓3 = ADDON3_PCT(20%) * budget
    - 加仓4 = ADDON4_PCT(35%) * budget  ← 最深档黑天鹅加仓
    """
    cap = _resolve_capital_budget()
    # Fixed 模式：强制 TOTAL_BUDGET（即使外部显式传了 budget，也按配置拦截，避免口径分裂）
    if V15_CAPITAL_MODE == "fixed":
        budget = cap["total_eq"]
    elif budget is None:
        budget = cap["total_eq"]

    effective_base_pct = _get_effective_base_pct()
    base_usd = budget * effective_base_pct

    addon1_usd = budget * ADDON1_PCT
    addon2_usd = budget * ADDON2_PCT
    addon3_usd = budget * ADDON3_PCT
    addon4_usd = budget * ADDON4_PCT
    addon_total = addon1_usd + addon2_usd + addon3_usd + addon4_usd

    total_cost = base_usd + addon_total
    return {
        "capital_mode": cap["mode"],
        "budget_source": cap["budget_source"],
        "fallback_used": cap["fallback_used"],
        "base_usd": round(base_usd, 2),
        "addon_total_usd": round(addon_total, 2),
        "total_cost_usd": round(total_cost, 2),
        "budget_value": round(budget, 2),
        "total_budget_config": TOTAL_BUDGET,
        "addon_details": [
            {
                "addon": 1,
                "cost_usd": round(addon1_usd, 2),
                "pct": ADDON1_PCT,
                "label": "黑天鹅第一档",
            },
            {
                "addon": 2,
                "cost_usd": round(addon2_usd, 2),
                "pct": ADDON2_PCT,
                "label": "黑天鹅第二档",
            },
            {
                "addon": 3,
                "cost_usd": round(addon3_usd, 2),
                "pct": ADDON3_PCT,
                "label": "黑天鹅第三档",
            },
            {
                "addon": 4,
                "cost_usd": round(addon4_usd, 2),
                "pct": ADDON4_PCT,
                "label": "黑天鹅第四档（最深）",
            },
        ],
    }


def _active_grid_weights(
    eff_base_pct: float,
    layer_profile: str | None = None,
    max_addons: int | None = None,
) -> tuple[list[float], list[float], str]:
    """Return raw configured ratios and normalized envelope weights.

    Profiles:
    - ``normalized``: normalize BASE/ADDON raw values over active layers.
    - ``base22_equal``: first order fixed at 22%, remaining 78% split equally.
    - ``base22_pyramid``: first order fixed at 22%, remaining 78% split by
      ADDON1..N raw weights (default 5:10:20(:35)).
    """
    profile = _normalize_layer_profile(layer_profile)
    layer_limit = MAX_ADDONS_PER_POSITION if max_addons is None else max(0, int(max_addons))
    raw = [
        float(eff_base_pct),
        ADDON1_PCT,
        ADDON2_PCT,
        ADDON3_PCT,
        ADDON4_PCT,
    ][: max(1, min(5, layer_limit + 1))]

    n_addons = len(raw) - 1
    if n_addons <= 0:
        return raw, [1.0], profile

    if profile == LAYER_PROFILE_NORMALIZED:
        total = sum(max(0.0, x) for x in raw)
        if total <= 0:
            weights = [1.0 / len(raw)] * len(raw)
        else:
            weights = [max(0.0, float(x)) / total for x in raw]
        return raw, weights, profile

    configured_base_share = float(V15_BASE_ENVELOPE_RATIO)
    if not 0.0 < configured_base_share < 1.0:
        configured_base_share = 0.22
    addon_share_total = 1.0 - configured_base_share
    addon_raw = raw[1:]

    if profile == LAYER_PROFILE_EQUAL:
        addon_weights = [addon_share_total / n_addons] * n_addons
    else:
        addon_total = sum(max(0.0, x) for x in addon_raw)
        if addon_total <= 0:
            addon_weights = [addon_share_total / n_addons] * n_addons
        else:
            addon_weights = [
                addon_share_total * max(0.0, float(x)) / addon_total for x in addon_raw
            ]

    weights = [configured_base_share] + addon_weights
    return raw, weights, profile


def apply_phase_d_addon_trim(
    allocation: dict,
    *,
    effective_max_addons: int | None,
    baseline_max_addons: int,
    shadow: bool = False,
) -> dict:
    """Zero disabled add-on layers without redistributing their budget.

    Phase D may reduce the number of grid layers after allocation. The removed
    amounts stay unused; they are not moved into lower layers. ``total_usd`` is
    refreshed to the sum of currently active layer amounts, while
    ``per_coin_budget`` / ``planned_margin_total`` retain the original envelope
    for conservative budget accounting and position audit.
    """

    if shadow or effective_max_addons is None:
        return allocation

    baseline = max(0, min(4, int(baseline_max_addons)))
    effective = max(0, min(baseline, int(effective_max_addons)))
    disabled = list(range(effective + 1, baseline + 1))
    if not disabled:
        return allocation

    for k in disabled:
        allocation[f"addon{k}_usd"] = 0.0

    allocation["phase_d_disabled_layers"] = disabled
    allocation["effective_max_addons"] = effective
    allocation["total_usd"] = round(
        sum(
            float(allocation.get(f"{key}_usd", 0.0) or 0.0)
            for key in ("base", "addon1", "addon2", "addon3", "addon4")
        ),
        2,
    )
    return allocation


def _compute_margin_envelope(
    *,
    cap: dict,
    pool_info: dict,
    remaining_slots: int,
    combined_mult: float,
    budget_multiplier: float,
    eff_base_pct: float,
    effective_min_margin: float,
    layer_profile: str | None = None,
    asset_class: str | None = None,
    class_budget: dict | None = None,
) -> dict:
    """v2：计算单币「首单 + 全部启用网格」真实保证金 envelope 与分层金额。"""
    equity = max(0.0, float(cap.get("total_eq") or 0.0))
    avail_cash = max(0.0, float(cap.get("avail_balance") or 0.0))
    target_pct = max(0.0, float(V15_MARGIN_TARGET_PCT or 0.0))
    n_slots_total = max(1, int(MAX_CONCURRENT_POSITIONS))

    cb = class_budget if isinstance(class_budget, dict) else None
    if cb is not None:
        standard = max(0.0, float(cb.get("per_coin_standard_usd") or 0.0))
        if standard <= 0.0:
            standard = equity * target_pct / n_slots_total
        coin_cap_pct = float(cb.get("coin_margin_cap_pct") or V15_COIN_MARGIN_CAP_PCT)
    else:
        standard = equity * target_pct / n_slots_total
        coin_cap_pct = float(V15_COIN_MARGIN_CAP_PCT)

    floor_envelope = standard * float(V15_COIN_BUDGET_MIN_RATIO)
    equity_cap = equity * coin_cap_pct
    band_ceiling = min(standard * float(V15_COIN_BUDGET_MAX_RATIO), equity_cap)

    raw_signal_scale = max(0.0, float(combined_mult))
    center_mult = max(1e-9, float(V15_ENVELOPE_CENTER_MULT or 1.0))
    signal_scale_centered = raw_signal_scale / center_mult
    budget_scale = max(0.0, float(budget_multiplier))
    strength_scale = signal_scale_centered * budget_scale
    desired = standard * strength_scale
    desired = max(floor_envelope, min(desired, band_ceiling)) if band_ceiling > 0 else desired

    # pool_info 在 target 模式下单位已是保证金 USDT（账户级 target - frozen）。
    target_room = max(0.0, float(pool_info.get("budget_pool_gross") or 0.0))
    cash_buffer = max(1.0, float(V15_AVAIL_CASH_BUFFER or 1.10))

    # target_room / cash 是账户级硬约束；不在此处按剩余槽数做平均除法——
    # 那会让强度高的币也无法超过标准 16%。同一轮连续开仓时，下单+网格冻结会
    # 实时改变 frozenBal/availEq，下一笔分配重新读取账户，自然顺序占用额度。
    cash_room = avail_cash / cash_buffer
    account_funding_cap = max(0.0, min(target_room, cash_room))

    class_room = None
    class_gate_blocked = False
    class_reason_codes: list[str] = []
    if cb is not None:
        class_room = max(0.0, float(cb.get("class_budget_remaining_usd") or 0.0))
        class_gate_blocked = not bool(cb.get("allowed_for_new_position", True))
        class_reason_codes = list(cb.get("reason_codes") or [])
        funding_cap = min(account_funding_cap, class_room)
    else:
        funding_cap = account_funding_cap

    # 10% 下限是策略口径：若账户或类别剩余空间连最低 envelope 都不够，就不开「缩水仓」。
    account_room_below_floor = account_funding_cap + 1e-9 < floor_envelope
    class_room_below_floor = class_room is not None and class_room + 1e-9 < floor_envelope
    room_below_floor = account_room_below_floor or class_room_below_floor
    envelope = 0.0 if (room_below_floor or class_gate_blocked) else min(desired, funding_cap)

    _, weights, profile = _active_grid_weights(eff_base_pct, layer_profile)
    amounts = [envelope * w for w in weights]
    while len(amounts) < 5:
        amounts.append(0.0)
    base_usd, a1, a2, a3, a4 = amounts[:5]

    min_base_margin = max(0.0, float(effective_min_margin or 0.0))
    allowed = envelope > 0 and base_usd + 1e-9 >= min_base_margin
    if class_gate_blocked:
        reason = ",".join(class_reason_codes) or "CLASS_BUDGET_BLOCKED"
    elif class_room_below_floor:
        reason = (
            f"资产类别剩余保证金额度 ${class_room:.2f} 低于单币下限 "
            f"${floor_envelope:.2f}（类别配额/子池约束）"
        )
    elif account_room_below_floor:
        reason = (
            f"账户级剩余保证金额度 ${account_funding_cap:.2f} 低于单币下限 "
            f"${floor_envelope:.2f}（10%权益；含外部仓占用/可用余额约束）"
        )
    elif envelope <= 0:
        reason = "账户级/类别保证金目标空间不足（target/class room=0）"
    elif not allowed:
        reason = (
            f"目标空间/可用资金限制后底仓保证金 ${base_usd:.2f} "
            f"< MIN ${min_base_margin:.2f}（envelope=${envelope:.2f}）"
        )
    else:
        reason = "ok"

    return {
        "allowed": allowed,
        "reason": reason,
        "per_coin_budget": envelope,
        "planned_margin_total": envelope,
        "base_usd": base_usd,
        "addon1_usd": a1,
        "addon2_usd": a2,
        "addon3_usd": a3,
        "addon4_usd": a4,
        "layer_weights": weights,
        "layer_profile": profile,
        "asset_class": (cb or {}).get("asset_class") or asset_class,
        "account_equity_usd": equity,
        "budget_tier": (cb or {}).get("budget_tier"),
        "class_target_pct": (cb or {}).get("class_target_pct"),
        "class_target_margin_usd": (cb or {}).get("class_target_margin_usd"),
        "class_budget_remaining_usd": class_room,
        "class_slot_quota": (cb or {}).get("slot_quota"),
        "class_positions": (cb or {}).get("class_positions"),
        "class_gate_reason_codes": class_reason_codes,
        "budget_weight": (cb or {}).get("budget_weight"),
        "budget_slots_active": (cb or {}).get("budget_slots_active"),
        "budget_slots_prospective": (cb or {}).get("budget_slots_prospective"),
        "slot_group": (cb or {}).get("slot_group"),
        "group_positions": (cb or {}).get("group_positions"),
        "group_soft_quota": (cb or {}).get("group_soft_quota"),
        "group_hard_cap": (cb or {}).get("group_hard_cap"),
        "slot_overflow_allowed": (cb or {}).get("slot_overflow_allowed"),
        "slot_donor_group": (cb or {}).get("slot_donor_group"),
        "coin_margin_cap_pct": coin_cap_pct,
        "base_envelope_ratio": weights[0] if weights else 0.0,
        "standard_envelope": standard,
        "desired_envelope": desired,
        "floor_envelope": floor_envelope,
        "ceiling_envelope": band_ceiling,
        "signal_mult_raw": raw_signal_scale,
        "signal_scale_centered": signal_scale_centered,
        "budget_scale": budget_scale,
        "strength_scale": strength_scale,
        "center_mult": center_mult,
        "target_room": target_room,
        "cash_room": cash_room,
        "funding_cap": funding_cap,
        "cash_buffer": cash_buffer,
    }


def calculate_per_coin_allocation(
    symbol,
    confidence=60,
    elder_ray=None,
    available_budget=None,
    pos_count_override=None,
    v15_used_usd=None,
    v15_state_positions=None,
    budget_multiplier=1.0,
    layer_profile: str | None = None,
    risk_eval: dict | None = None,
    risk_eval_applied: bool | None = None,
    asset_class: str | None = None,
    class_budget: dict | None = None,
    class_used_margin: float | None = None,
    class_positions: int | None = None,
    budget_tier: str | None = None,
    slot_decision: dict | None = None,
    budget_weight: float | None = None,
    budget_slots_active: float | None = None,
    budget_slots_prospective: float | None = None,
    slot_group: str | None = None,
    group_positions: int | None = None,
    group_positions_by_group: dict | None = None,
    group_soft_quota: int | None = None,
    group_hard_cap: int | None = None,
    slot_overflow_allowed: bool | None = None,
    slot_donor_group: str | None = None,
):
    """基于趋势强度+置信度+波动率的智能资金分配

    资金管理器三大职责：
    1. 最大持仓币种数控制
    2. 各币种总预算管理（基于 Elder-ray 趋势强度 + 信号置信度）
    3. 3次加仓资金预算分配

    V15动态预算池（spec 2026-09-01）：优先使用独立的V15_POOL_SIZE下限保障计算出的
    budget_pool_net作为available_budget；调用方可显式传available_budget覆盖（传统fixed兼容）。

    FIX-C(override) + 预算池override扩展：
    - pos_count_override（int）：V15 state内持有的仓位数量（不含L4/polling_trader外部仓位）
    - v15_used_usd（float，可选）：V15 state中已占用per_coin_budget总和（§2扣减项分子）
    - v15_state_positions（dict/list，可选）：v15_used_usd未传时从此state累加per_coin_budget

    固定参数（不参与优化）：
    - BTC 基础仓 22%
    - 5x 杠杆
    - 加仓间距 8%（按波动率放大）
    其他币种按波动率放大

    动态参数（由贝叶斯优化确定）：
    - addon1/2/3_pct: 加仓资金比例
    - max_concurrent_positions: 最大持仓数

    分配逻辑：
    1. per_coin_budget = available_budget / remaining_slots
    2. 根据 Elder-ray 趋势强度调整 (0.3x - 1.5x)
    3. 根据信号置信度调整 (0.5x - 1.5x)
    4. 扣除基础仓占用 + 下跌带来保证金占用

    备注：
    * ``V15_CAPITAL_MODE == "fixed"`` 时，忽略外部传入的 available_budget，
      强制使用配置的 ``TOTAL_BUDGET`` 作为可用余额，避免口径分裂。
    * ``V15_CAPITAL_MODE == "dynamic"`` 且 available_budget=None 时，
      通过 OKX 实盘查询可用余额；失败时自动回退 ``TOTAL_BUDGET`` 兜底。
    """
    # ── 统一资金口径（所有返回值中附带模式/来源/兜底三字段）──
    cap = _resolve_capital_budget()

    # ── V15动态预算池（spec 2026-09-01 §1/§2/§3）优先于cap.avail_balance ──
    #   只有当调用方显式传入available_budget（fixed/回归兼容）时才用旧口径；
    #   否则（默认路径）计算budget_pool_net，替换available_budget。
    pool_info = _resolve_v15_budget_pool(
        cap, v15_used_usd=v15_used_usd, v15_state_positions=v15_state_positions
    )
    if V15_CAPITAL_MODE == "fixed" and available_budget is None:
        # fixed模式按配置TOTAL_BUDGET（不改原有行为，但仍返回预算池字段）
        available_budget = cap["avail_balance"]
    elif available_budget is None:
        # 动态预算池默认路径
        available_budget = pool_info["budget_pool_net"]
    else:
        # 调用方显式传available_budget：保持旧行为，但同步§3 MIN自适应口径
        # （将pool_info当作仅用于MIN计算，需基于override值临时重算一次MIN保持一致）
        # 简化：不重算，沿用pool_info的MIN；扣减不再影响
        pass
    _EFF_MIN = pool_info["effective_min_margin"]

    # 获取当前持仓数
    # FIX-C: 调用方（V15主循环）传入state中持仓数，避免计入L4/polling_trader等外部仓位
    # 若未传入则回退到OKX账户全量持仓（向后兼容）
    if (
        pos_count_override is not None
        and isinstance(pos_count_override, int)
        and pos_count_override >= 0
    ):
        current_count = pos_count_override
    else:
        positions = get_current_positions()
        current_count = len(positions)
    remaining_slots = MAX_CONCURRENT_POSITIONS - current_count

    if remaining_slots <= 0:
        return {
            "allowed": False,
            "reason": f"已达最大持仓数({MAX_CONCURRENT_POSITIONS})",
            "capital_mode": cap["mode"],
            "budget_source": cap["budget_source"],
            "fallback_used": cap["fallback_used"],
            "current_positions": current_count,
            "remaining_slots": 0,
            "available_budget": round(available_budget, 2),
            "degraded": [],
            "max_position_usd": V15_MAX_POSITION_USD or None,
            "max_total_notional_usd": V15_MAX_TOTAL_NOTIONAL_USD or None,
        }

    # 获取币种波动率
    try:
        from strategy_params import get_coin_strategy_params

        params = get_coin_strategy_params(symbol, "LONG")
        vol_ratio = params.get("volatility", {}).get("vol_ratio", 1.0)
    except Exception:
        vol_ratio = 1.0
    vol_ratio = max(0.5, min(2.0, vol_ratio))

    # ── Elder-ray 趋势强度调整 (0.3x - 1.5x) ──
    if elder_ray:
        strength = elder_ray.get("strength", 50)
        direction = elder_ray.get("direction", "BULL_TREND")
        ema_trend = elder_ray.get("ema_trend", "flat")
        both_weakening = elder_ray.get("both_weakening", False)
        bullish_div = elder_ray.get("bullish_divergence", False)

        # 基于 EMA 趋势方向 + Elder-ray 状态决定乘数
        if ema_trend == "up":
            if direction == "STRONG_BULL":
                strength_mult = 1.2 + (strength / 100) * 0.3  # 1.2 - 1.5
            elif direction == "BULL_TREND":
                strength_mult = 1.0 + (strength / 100) * 0.3  # 1.0 - 1.3
            elif direction == "BULL_REVERSAL":
                strength_mult = 0.5 + (strength / 100) * 0.3  # 0.5 - 0.8
            else:
                strength_mult = 0.8 + (strength / 100) * 0.2  # 0.8 - 1.0
        elif ema_trend == "down":
            if direction == "STRONG_BEAR":
                strength_mult = 0.3 + (strength / 100) * 0.2  # 0.3 - 0.5
            elif direction == "BEAR_TREND":
                strength_mult = 0.4 + (strength / 100) * 0.2  # 0.4 - 0.6
            elif direction == "BEAR_REVERSAL":
                strength_mult = 0.7 + (strength / 100) * 0.3  # 0.7 - 1.0
            else:
                strength_mult = 0.5 + (strength / 100) * 0.2  # 0.5 - 0.7
        else:  # flat
            strength_mult = 0.7 + (strength / 100) * 0.3  # 0.7 - 1.0

        # 看涨背离 + EMA上升 → 强做多信号 → 加成
        if bullish_div and ema_trend == "up":
            strength_mult *= 1.2

        # 多空都减弱 → 变盘风险 → 降仓
        if both_weakening:
            strength_mult *= 0.7
    else:
        strength_mult = 1.0

    # ── 信号置信度调整 (0.5x - 1.5x) ──
    # conf=60 → 0.8x, conf=80 → 1.2x, conf=100 → 1.5x
    conf_mult = 0.5 + (confidence / 100) * 1.0
    conf_mult = max(0.5, min(1.5, conf_mult))

    # ── 波动率反向调整：高波动率币种减小仓位 ──
    # BTC vol_ratio=1.0 → 1.0x, 高波动币种 vol_ratio=2.0 → 0.7x
    vol_adjust = 1.0 / (0.5 + vol_ratio * 0.5)  # vol=1→1.0, vol=2→0.67, vol=0.5→1.33
    vol_adjust = max(0.5, min(1.5, vol_adjust))

    # ── 综合调整因子 ──
    combined_mult = strength_mult * conf_mult * vol_adjust
    combined_mult = max(0.2, min(2.0, combined_mult))

    # ── 每币种预算 ──
    # 分母固定为总名额 MAX_CONCURRENT_POSITIONS（2026-12-30 修正）：原用 remaining_slots，
    # 已持 3 仓时只剩 2 个名额 → 均分份额被放大 2.5 倍，ZEC 单币拿到池的 40%（全网格≈权益 30%）。
    # 周期/估值乘数（SPEC §5.2）：k_class × k_coin × k_global，默认 1.0 时字节等价。
    # 刻意放在 combined_mult 夹紧之外——它有自己的夹紧区间，不应被 0.2~2.0 二次截断。
    base_per_coin = available_budget / max(1, MAX_CONCURRENT_POSITIONS)
    _budget_mult = float(budget_multiplier)
    # 口径（2026-12-29 用户确认）：保证金目标占比 80% 指「首单 + 全部加仓」的合计占用，
    # 均分到 N 个仓后每币标准 16%（= 80%/N），弹性区间 10%~20%（±25%），
    # combined_mult 只在该区间内做强弱分配，不得突破 20% 上限。
    per_coin_budget = base_per_coin * combined_mult * _budget_mult
    per_coin_budget = max(base_per_coin * V15_COIN_BUDGET_MIN_RATIO, per_coin_budget)
    per_coin_budget = min(per_coin_budget, base_per_coin * V15_COIN_BUDGET_MAX_RATIO)

    # 单币预算两道闸：
    #  a) 池口径 MAX_POSITION_PCT（保留旧闸）
    #  b) 权益口径硬上限：单币「首单 + 全部加仓」合计保证金 ≤ 权益 × V15_COIN_MARGIN_CAP_PCT
    _eff_base_pct = _get_effective_base_pct()

    actual_layer_profile = _normalize_layer_profile(layer_profile)
    _risk_eval = risk_eval if isinstance(risk_eval, dict) else {}
    if risk_eval_applied is None:
        risk_eval_applied = bool(_risk_eval.get("applied", False))

    resolved_asset_class = str(asset_class or "").strip().lower() or (
        _resolve_asset_class_for_symbol(symbol)
    )

    # trader 未预构造 class_budget 时，在资金层用真实权益和类别用量构造。
    runtime_class_budget = class_budget if isinstance(class_budget, dict) else None
    if runtime_class_budget is None and V15_CLASS_BUDGET_ENABLED:
        if budget_tier:
            resolved_tier = budget_tier
        elif str(V15_BUDGET_TIER_MODE or "static").strip().lower() == "risk" and risk_eval_applied:
            resolved_tier = budget_tier_for_risk_band(_risk_eval.get("risk_band") or "unknown")
        else:
            resolved_tier = V15_BUDGET_TIER_DEFAULT
        runtime_class_budget = _build_runtime_class_budget(
            asset_class=resolved_asset_class,
            equity=max(0.0, float(cap.get("total_eq") or 0.0)),
            class_used_margin=max(0.0, float(class_used_margin or 0.0)),
            class_positions=max(0, int(class_positions or 0)),
            budget_tier=resolved_tier,
            slot_decision=slot_decision,
            budget_weight=budget_weight,
            budget_slots_active=budget_slots_active,
            budget_slots_prospective=budget_slots_prospective,
            total_positions=current_count,
            group_positions=group_positions,
            group_positions_by_group=group_positions_by_group,
            group_soft_quota=group_soft_quota,
            group_hard_cap=group_hard_cap,
            slot_overflow_allowed=slot_overflow_allowed,
            slot_donor_group=slot_donor_group,
        )

    # ── v2 保证金 envelope：target 模式下直接分配真实保证金分层预算 ──
    if float(V15_MARGIN_TARGET_PCT or 0.0) > 0:
        env = _compute_margin_envelope(
            cap=cap,
            pool_info=pool_info,
            remaining_slots=remaining_slots,
            combined_mult=combined_mult,
            budget_multiplier=_budget_mult,
            eff_base_pct=_eff_base_pct,
            effective_min_margin=_EFF_MIN,
            layer_profile=actual_layer_profile,
            asset_class=resolved_asset_class,
            class_budget=runtime_class_budget,
        )
        _envelope = env["per_coin_budget"]
        _base = env["base_usd"]
        _a1 = env["addon1_usd"]
        _a2 = env["addon2_usd"]
        _a3 = env["addon3_usd"]
        _a4 = env["addon4_usd"]
        return {
            "allowed": env["allowed"],
            "reason": env["reason"],
            "symbol": symbol,
            "budget_schema": MARGIN_ENVELOPE_SCHEMA,
            "planned_margin_total": round(env["planned_margin_total"], 2),
            "capital_mode": cap["mode"],
            "budget_source": cap["budget_source"],
            "fallback_used": cap["fallback_used"],
            "degraded": [],
            "max_position_usd": V15_MAX_POSITION_USD or None,
            "max_total_notional_usd": V15_MAX_TOTAL_NOTIONAL_USD or None,
            "base_usd_before_cap": round(_base, 2),
            "pool_size_usdt": pool_info["pool_size_usdt"],
            "budget_unit": pool_info.get("budget_unit", "margin"),
            "target_margin": pool_info.get("target_margin"),
            "budget_pool_gross": pool_info["budget_pool_gross"],
            "v15_used_deducted": pool_info["v15_used_deducted"],
            "budget_pool_net": pool_info["budget_pool_net"],
            "effective_min_margin": pool_info["effective_min_margin"],
            "dynamic_min_applied": pool_info["dynamic_min_applied"],
            "per_coin_budget": round(_envelope, 2),
            "base_usd": round(_base, 2),
            "addon1_usd": round(_a1, 2),
            "addon2_usd": round(_a2, 2),
            "addon3_usd": round(_a3, 2),
            "addon4_usd": round(_a4, 2),
            "total_usd": round(_base + _a1 + _a2 + _a3 + _a4, 2),
            "drawdown_margin": 0.0,
            "remaining_after": round(
                min(env["target_room"], max(0.0, float(cap.get("avail_balance") or 0.0)))
                - _envelope,
                2,
            ),
            "layer_weights": [round(x, 6) for x in env["layer_weights"]],
            "layer_profile": env["layer_profile"],
            "asset_class": env.get("asset_class"),
            "account_equity_usd": env.get("account_equity_usd"),
            "budget_tier": env.get("budget_tier"),
            "class_target_pct": env.get("class_target_pct"),
            "class_target_margin_usd": env.get("class_target_margin_usd"),
            "class_budget_remaining_usd": env.get("class_budget_remaining_usd"),
            "class_slot_quota": env.get("class_slot_quota"),
            "class_positions": env.get("class_positions"),
            "class_gate_reason_codes": env.get("class_gate_reason_codes"),
            "budget_weight": env.get("budget_weight"),
            "budget_slots_active": env.get("budget_slots_active"),
            "budget_slots_prospective": env.get("budget_slots_prospective"),
            "slot_group": env.get("slot_group"),
            "group_positions": env.get("group_positions"),
            "group_soft_quota": env.get("group_soft_quota"),
            "group_hard_cap": env.get("group_hard_cap"),
            "slot_overflow_allowed": env.get("slot_overflow_allowed"),
            "slot_donor_group": env.get("slot_donor_group"),
            "coin_margin_cap_pct": env.get("coin_margin_cap_pct"),
            "risk_band": _risk_eval.get("risk_band"),
            "risk_ratio": _risk_eval.get("ratio"),
            "risk_eval_applied": bool(risk_eval_applied),
            "risk_eval_schema_version": _risk_eval.get("schema_version"),
            "base_envelope_ratio": round(env["base_envelope_ratio"], 6),
            "envelope_bounds": {
                "standard": round(env["standard_envelope"], 2),
                "desired": round(env["desired_envelope"], 2),
                "floor": round(env["floor_envelope"], 2),
                "ceiling": round(env["ceiling_envelope"], 2),
                "signal_scale_centered": round(env["signal_scale_centered"], 4),
                "center_mult": round(env["center_mult"], 4),
                "target_room": round(env["target_room"], 2),
                "cash_room": round(env["cash_room"], 2),
                "funding_cap": round(env["funding_cap"], 2),
                "cash_buffer": env["cash_buffer"],
            },
            "adjustments": {
                "strength_mult": round(strength_mult, 3),
                "conf_mult": round(conf_mult, 3),
                "vol_adjust": round(vol_adjust, 3),
                "combined_mult": round(combined_mult, 3),
                "signal_scale_centered": round(env["signal_scale_centered"], 3),
                "budget_multiplier": round(_budget_mult, 3),
                "elder_ray_direction": elder_ray.get("direction") if elder_ray else "N/A",
                "elder_ray_ema_trend": elder_ray.get("ema_trend") if elder_ray else "N/A",
                "elder_ray_strength": elder_ray.get("strength") if elder_ray else 0,
                "confidence": confidence,
                "vol_ratio": round(vol_ratio, 3),
            },
            "current_positions": current_count,
            "remaining_slots": remaining_slots,
            "available_budget": round(available_budget, 2),
        }

    _addon_pcts = [ADDON1_PCT, ADDON2_PCT, ADDON3_PCT, ADDON4_PCT][
        : max(0, min(4, MAX_ADDONS_PER_POSITION))
    ]
    _grid_margin_ratio = _eff_base_pct + sum(_addon_pcts)
    _total_eq = float(cap.get("total_eq") or 0)
    _max_by_equity = (
        _total_eq * V15_COIN_MARGIN_CAP_PCT / _grid_margin_ratio if _grid_margin_ratio > 0 else 0.0
    )
    max_per_coin = min(available_budget * MAX_POSITION_PCT, _max_by_equity)
    per_coin_budget = min(per_coin_budget, max_per_coin)

    # 不低于 _EFF_MIN / BASE_POSITION_PCT（确保底仓 >= §3自适应的MIN门槛，默认$20或更小）
    min_budget = _EFF_MIN / _eff_base_pct if _eff_base_pct > 0 else _EFF_MIN * 5
    per_coin_budget = max(per_coin_budget, min_budget) if per_coin_budget > 0 else 0

    # ── 资金分配 ──
    # 固定：底仓22%，5x杠杆
    # 动态（贝叶斯优化）：addon1/2/3/4
    base_usd = per_coin_budget * _eff_base_pct
    addon1_usd = per_coin_budget * ADDON1_PCT
    addon2_usd = per_coin_budget * ADDON2_PCT
    addon3_usd = per_coin_budget * ADDON3_PCT
    addon4_usd = per_coin_budget * ADDON4_PCT
    total_needed = base_usd + addon1_usd + addon2_usd + addon3_usd + addon4_usd

    # ── 检查资金充足性（扣除基础仓 + 下跌保证金）──
    # 下跌8%时，5x杠杆的保证金需求增加约 8% * 5 = 40% 的 base_usd
    # 加仓1触发时需要 addon1_usd + 浮亏保证金
    drawdown_margin = base_usd * 0.4 * LEVERAGE / LEVERAGE  # 简化：base_usd * 0.4
    total_with_drawdown = total_needed + drawdown_margin

    if total_with_drawdown > available_budget * 0.85:
        # 按比例缩减，保留15%缓冲
        scale = available_budget * 0.85 / total_with_drawdown
        base_usd *= scale
        addon1_usd *= scale
        addon2_usd *= scale
        addon3_usd *= scale
        addon4_usd *= scale
        total_needed = base_usd + addon1_usd + addon2_usd + addon3_usd + addon4_usd
        drawdown_margin *= scale

    remaining_after = available_budget - total_needed - drawdown_margin
    allowed = remaining_after > _EFF_MIN and base_usd >= _EFF_MIN

    # ── T9 单笔/总额名义上限（默认关闭：两键均未设 → 不钳制，数值与旧行为等价）──
    base_usd_before_cap = base_usd
    degraded: list = []
    _cap_margin = None
    if V15_MAX_POSITION_USD > 0:
        _cap_margin = V15_MAX_POSITION_USD / LEVERAGE if LEVERAGE > 0 else V15_MAX_POSITION_USD
    if V15_MAX_TOTAL_NOTIONAL_USD > 0:
        # 已用名义优先按 state 里实际开仓保证金估算；无 state 时退回预算扣减口径
        _used_notional = _calc_v15_open_notional(v15_state_positions)
        if _used_notional <= 0:
            _used_notional = float(pool_info["v15_used_deducted"]) * LEVERAGE
        _rest_notional = V15_MAX_TOTAL_NOTIONAL_USD - _used_notional
        if _rest_notional <= 0:
            _cap_msg = (
                f"[{symbol}] V15 总名义已满(capped_by_total_notional): "
                f"used=${_used_notional:.2f}/{V15_MAX_TOTAL_NOTIONAL_USD:.2f}"
            )
            return {
                "allowed": False,
                "reason": _cap_msg,
                "symbol": symbol,
                "capital_mode": cap["mode"],
                "budget_source": cap["budget_source"],
                "fallback_used": cap["fallback_used"],
                "pool_size_usdt": pool_info["pool_size_usdt"],
                "budget_pool_gross": pool_info["budget_pool_gross"],
                "v15_used_deducted": pool_info["v15_used_deducted"],
                "budget_pool_net": pool_info["budget_pool_net"],
                "effective_min_margin": pool_info["effective_min_margin"],
                "dynamic_min_applied": pool_info["dynamic_min_applied"],
                "degraded": ["capped_by_total_notional"],
                "max_position_usd": V15_MAX_POSITION_USD or None,
                "max_total_notional_usd": V15_MAX_TOTAL_NOTIONAL_USD,
                "base_usd_before_cap": round(base_usd_before_cap, 2),
                "base_usd": round(base_usd, 2),
                "available_budget": round(available_budget, 2),
            }
        _rest_margin = _rest_notional / LEVERAGE if LEVERAGE > 0 else _rest_notional
        _cap_margin = _rest_margin if _cap_margin is None else min(_cap_margin, _rest_margin)

    if _cap_margin is not None:
        _cap_hit = False
        if base_usd > _cap_margin:
            base_usd = _cap_margin
            _cap_hit = True
        _addons = [addon1_usd, addon2_usd, addon3_usd, addon4_usd]
        for _i, _v in enumerate(_addons):
            if _v > _cap_margin:
                _addons[_i] = _cap_margin
                _cap_hit = True
        addon1_usd, addon2_usd, addon3_usd, addon4_usd = _addons
        if _cap_hit:
            total_needed = base_usd + addon1_usd + addon2_usd + addon3_usd + addon4_usd
            drawdown_margin = base_usd * 0.4
            remaining_after = available_budget - total_needed - drawdown_margin
            # 上限是用户显式设置的硬约束：若上限保证金低于 MIN 门禁（如 cap=40 →
            # 保证金 8 < eff_MIN 30），以下限放宽到 cap，否则「设了上限」永远开不出仓。
            _eff_min_after_cap = min(_EFF_MIN, _cap_margin)
            allowed = remaining_after > _eff_min_after_cap and base_usd >= _eff_min_after_cap
            degraded.append("capped_by_max_position")

    return {
        "allowed": allowed,
        "symbol": symbol,
        "capital_mode": cap["mode"],
        "budget_source": cap["budget_source"],
        "fallback_used": cap["fallback_used"],
        # ── T9 规模上限（未设 → None/[]，不改变既有数值字段）──
        "degraded": degraded,
        "max_position_usd": V15_MAX_POSITION_USD or None,
        "max_total_notional_usd": V15_MAX_TOTAL_NOTIONAL_USD or None,
        "base_usd_before_cap": round(base_usd_before_cap, 2),
        # ── 动态预算池6字段（spec §1/§2/§3）──
        "pool_size_usdt": pool_info["pool_size_usdt"],
        "budget_pool_gross": pool_info["budget_pool_gross"],
        "v15_used_deducted": pool_info["v15_used_deducted"],
        "budget_pool_net": pool_info["budget_pool_net"],
        "effective_min_margin": pool_info["effective_min_margin"],
        "dynamic_min_applied": pool_info["dynamic_min_applied"],
        # ── 分配明细 ──
        "per_coin_budget": round(per_coin_budget, 2),
        "base_usd": round(base_usd, 2),
        "addon1_usd": round(addon1_usd, 2),
        "addon2_usd": round(addon2_usd, 2),
        "addon3_usd": round(addon3_usd, 2),
        "addon4_usd": round(addon4_usd, 2),
        "total_usd": round(total_needed, 2),
        "drawdown_margin": round(drawdown_margin, 2),
        "remaining_after": round(remaining_after, 2),
        "adjustments": {
            "strength_mult": round(strength_mult, 3),
            "conf_mult": round(conf_mult, 3),
            "vol_adjust": round(vol_adjust, 3),
            "combined_mult": round(combined_mult, 3),
            "elder_ray_direction": elder_ray.get("direction") if elder_ray else "N/A",
            "elder_ray_ema_trend": elder_ray.get("ema_trend") if elder_ray else "N/A",
            "elder_ray_strength": elder_ray.get("strength") if elder_ray else 0,
            "elder_ray_both_weakening": elder_ray.get("both_weakening") if elder_ray else False,
            "elder_ray_bullish_div": elder_ray.get("bullish_divergence") if elder_ray else False,
            "confidence": confidence,
            "vol_ratio": round(vol_ratio, 3),
        },
        "current_positions": current_count,
        "remaining_slots": remaining_slots,
        "available_budget": round(available_budget, 2),
    }


def _resolve_capital_budget() -> dict:
    """统一资金口径解析器（按 V15_CAPITAL_MODE 开关决定预算来源）。

    对外返回标准 dict，所有计算函数只应通过本函数取数，避免三处口径不一致。

    返回结构::

        {
          "mode":              "dynamic" | "fixed",                 # 当前实际模式（等于 V15_CAPITAL_MODE，不因 fallback 改变）
          "budget_source":     str,                                  # 人类可读的来源说明（用于日志/报告）
          "fallback_used":     bool,                                 # dynamic 模式下是否因 OKX 失败而回退到 TOTAL_BUDGET
          "total_eq":          float,                                # 总权益（马丁预算基数）
          "avail_balance":     float,                                # 可用余额（开仓/加仓门禁基数）
          "used_margin":       float,                                # 已用保证金
          "balance_raw":       dict,                                 # get_account_balance() 原始返回（保留 OKX 错误信息）
        }
    """
    # ── Fixed 模式：完全忽略 OKX，强制用配置值 ──
    if V15_CAPITAL_MODE == "fixed":
        _tb = float(TOTAL_BUDGET)
        return {
            "mode": "fixed",
            "budget_source": f"config(TOTAL_BUDGET={_tb:.2f})",
            "fallback_used": False,
            "total_eq": _tb,
            "avail_balance": _tb,
            "used_margin": 0.0,
            "balance_raw": {
                "ok": True,
                "mode_note": "fixed_mode_forced_TOTAL_BUDGET",
                "total_eq": _tb,
                "avail_balance": _tb,
                "used_margin": 0.0,
            },
        }

    # ── Dynamic 模式（默认）：优先 OKX 实盘，失败兜底 TOTAL_BUDGET 但不改 mode ──
    bal = {
        "ok": False,
        "error": "unknown",
        "total_eq": TOTAL_BUDGET,
        "avail_balance": TOTAL_BUDGET,
        "used_margin": 0.0,
    }
    try:
        bal = get_account_balance()
    except Exception as _e:
        bal = dict(bal)
        bal["error"] = f"get_account_balance_exception:{_e}"

    if bal.get("ok") and float(bal.get("total_eq", 0) or 0) > 0:
        total_eq = float(bal["total_eq"])
        avail = float(bal.get("avail_balance", total_eq) or total_eq)
        used = float(bal.get("used_margin", 0) or 0)
        return {
            "mode": "dynamic",
            "budget_source": "okx_live_api",
            "fallback_used": False,
            "total_eq": round(total_eq, 2),
            "avail_balance": round(avail, 2),
            "used_margin": round(used, 2),
            "balance_raw": bal,
        }

    # OKX 失败：fallback 到 TOTAL_BUDGET，但保持 mode=dynamic（不伪装成 fixed）
    _tb = float(TOTAL_BUDGET)
    return {
        "mode": "dynamic",
        "budget_source": f"static_fallback(TOTAL_BUDGET={_tb:.2f})",
        "fallback_used": True,
        "total_eq": _tb,
        "avail_balance": _tb,
        "used_margin": 0.0,
        "balance_raw": bal,
    }


# ═══════════════════════════════════════════════════════════════════════════
# §1+§2 V15独立动态预算池计算（spec 2026-09-01）
# ═══════════════════════════════════════════════════════════════════════════
def _calc_v15_used_from_state(v15_state_positions) -> float:
    """§2 从V15 state的positions dict累加per_coin_budget，算出已占用预算。
    位置信息缺失/字段为空时视为0（FAIL-OPEN）。"""
    if not v15_state_positions:
        return 0.0
    try:
        total = 0.0
        if isinstance(v15_state_positions, dict):
            iterator = v15_state_positions.values()
        else:
            iterator = iter(v15_state_positions)
        for pos in iterator:
            try:
                v = pos.get("per_coin_budget", 0) if isinstance(pos, dict) else 0
                if isinstance(v, (int, float)):
                    total += float(v)
            except Exception:
                continue
        return max(0.0, total)
    except Exception:
        return 0.0


def _calc_v15_open_notional(v15_state_positions) -> float:
    """T9 总名义闸用「已用名义」：按实际开仓保证金 × LEVERAGE 估算。

    与 `_calc_v15_used_from_state`（用 per_coin_budget，口径为预算扣减）刻意分离：
    per_coin_budget 是钳制前的预算值，直接乘杠杆会把已用名义放大数倍，
    导致设了总额上限后其它币永远 skip（云端 2026-12-21 实测）。缺失时回退 0。
    """
    if not v15_state_positions:
        return 0.0
    try:
        total = 0.0
        iterator = (
            v15_state_positions.values()
            if isinstance(v15_state_positions, dict)
            else iter(v15_state_positions)
        )
        for pos in iterator:
            if not isinstance(pos, dict):
                continue
            _base = float(pos.get("base_usd", 0) or 0)
            if _base > 0:
                total += _base * LEVERAGE
                continue
            if float(pos.get("sz", 0) or 0) > 0:
                total += float(pos.get("per_coin_budget", 0) or 0) * LEVERAGE
        return max(0.0, total)
    except Exception:
        return 0.0


def _resolve_v15_budget_pool(
    cap: dict, v15_used_usd: Optional[float] = None, v15_state_positions=None
) -> dict:
    """§1预算分子 + §2已用扣减 计算。
    纯函数（只依赖cap入参），不直接读OKX或配置——便于单元测试mock。

    Args:
        cap: _resolve_capital_budget()的返回（必含total_eq/avail_balance）
        v15_used_usd: 可选。调用方显式传的V15已占用预算（若传则优先用）。
        v15_state_positions: 可选。v15_used_usd未传时，从此状态累加per_coin_budget。

    Returns:
        附带§3 effective_min_margin/dynamic_min_applied字段的统一预算池dict：
        {pool_size_usdt, budget_pool_gross, v15_used_deducted, budget_pool_net,
         effective_min_margin, dynamic_min_applied}
    """
    # §0 安全钳制输入
    total_eq = float(cap.get("total_eq") or 0)
    if total_eq <= 0:
        total_eq = float(TOTAL_BUDGET)
    avail_balance = float(cap.get("avail_balance") or 0)
    if avail_balance < 0:
        avail_balance = 0.0

    pool_size = float(V15_POOL_SIZE_USDT)
    util_pct = float(V15_BUDGET_UTIL_PCT)
    max_ratio = float(V15_MAX_RATIO_CAP)
    # 钳制比例到(0, 1.0] 防止配置填错放大到2x/5x权益
    if max_ratio <= 0:
        max_ratio = 0.5
    if max_ratio > 1.0:
        max_ratio = 1.0

    # §1 预算分子公式
    margin_target_pct = float(V15_MARGIN_TARGET_PCT or 0.0)
    target_margin = None
    if margin_target_pct > 0:
        # ── 保证金目标模式（v2 envelope 口径）──
        # 目标占用保证金 = 权益×PCT；剩余额度 = 目标 − 账户真实已用保证金
        # （含 V15 持仓/网格冻结，也含 SOL 等外部仓，由 cap.used_margin 提供）。
        # 该池单位就是保证金 USDT，不再乘杠杆/网格系数做名义换算；单币分层 envelope
        # 在 calculate_per_coin_allocation 中直接分配。
        target_margin = total_eq * min(1.0, margin_target_pct)
        used_margin = float(cap.get("used_margin") or 0)
        remain_margin = max(0.0, target_margin - used_margin)
        budget_pool_gross = float(remain_margin)
        budget_pool_net = budget_pool_gross
        deducted = 0.0
    else:
        raw_pool = max(pool_size, avail_balance)
        utilized = raw_pool * util_pct
        cap_by_equity = total_eq * max_ratio
        # clamp: util_pct如果负→0；超过equity cap→cap
        budget_pool_gross = float(max(0.0, min(utilized, cap_by_equity)))

        # §2 已用扣减
        deducted = 0.0
        if V15_DEDUCT_V15_USED:
            if isinstance(v15_used_usd, (int, float)):
                deducted = max(0.0, float(v15_used_usd))
            elif v15_state_positions is not None:
                deducted = _calc_v15_used_from_state(v15_state_positions)
            # 安全钳制：
            #  a) 不允许扣减后净池为负（deducted ≤ gross基础）
            #  b) H4改进：扣减最多到 gross - (max(gross, POOL_SIZE)×50%)，即保底保留池一半
            #     防止历史遗留大仓位（如LINK per_coin=$202 > $200池）把整池吃死。
            #     名义预算不是交易所真实保证金（unified账户用EQ共享），所以扣减过度会
            #     误伤新开机会但无实际风险缓解。
            half_pool = max(budget_pool_gross, pool_size) * 0.5
            max_allowed_deduct = max(0.0, budget_pool_gross - half_pool)
            # 当used ≤ max_allowed_deduct → 全数扣；反之扣到 net=half_pool 为止
            if deducted > max_allowed_deduct:
                deducted = max_allowed_deduct
            # 理论上a)应已满足，最后防线
            if deducted > budget_pool_gross:
                deducted = budget_pool_gross
        budget_pool_net = max(0.0, budget_pool_gross - deducted)

    # §3 MIN自适应
    effective_min = float(MIN_MARGIN_USD)
    dynamic_applied = bool(V15_DYNAMIC_MIN_MARGIN)
    if dynamic_applied:
        # 净预算池的10% 与 MIN_MARGIN 取更小者
        ratio_bound = budget_pool_net * 0.10
        # 若净预算池太小（≤50即10%≤5），用MIN_FLOOR兜底防止名义值低于交易所最低
        eff = min(MIN_MARGIN_USD, ratio_bound) if budget_pool_net > 0 else MIN_MARGIN_USD
        floor = float(V15_MIN_MARGIN_FLOOR)
        if floor < 1.0:
            floor = 1.0
        effective_min = max(floor, eff)

    return {
        "pool_size_usdt": round(pool_size, 2),
        "budget_unit": "margin" if target_margin is not None else "legacy_budget",
        "target_margin": round(target_margin, 2) if target_margin is not None else None,
        "budget_pool_gross": round(budget_pool_gross, 2),
        "v15_used_deducted": round(deducted, 2),
        "budget_pool_net": round(budget_pool_net, 2),
        "effective_min_margin": round(effective_min, 2),
        "dynamic_min_applied": dynamic_applied,
    }


def _get_dynamic_budget():
    """获取动态预算（已废弃，保留向后兼容——新代码请用 _resolve_capital_budget()）。

    优先使用 OKX 实际账户余额，失败时回退到配置的 TOTAL_BUDGET。
    Fixed 模式下强制返回 TOTAL_BUDGET。
    """
    return _resolve_capital_budget()["total_eq"]


def calculate_capital_allocation():
    cap = _resolve_capital_budget()
    positions = get_current_positions()

    single_cost = calculate_single_position_cost(budget=cap["total_eq"])

    total_eq = cap["total_eq"]
    avail_balance = cap["avail_balance"]
    used_margin = cap["used_margin"]

    current_positions_count = len(positions)
    max_positions_allowed = MAX_CONCURRENT_POSITIONS - current_positions_count

    total_cost_per_position = single_cost["total_cost_usd"]
    base_usd = single_cost["base_usd"]

    positions_can_open = 0
    if total_cost_per_position > 0:
        positions_can_open = int(avail_balance / total_cost_per_position)
    positions_can_open = min(positions_can_open, max_positions_allowed)

    remaining_after_open = avail_balance - (positions_can_open * total_cost_per_position)

    margin_usage_pct = (used_margin / total_eq) * 100 if total_eq > 0 else 0

    allocation = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "balance": cap["balance_raw"],
        "capital_mode": cap["mode"],
        "budget_source": cap["budget_source"],
        "fallback_used": cap["fallback_used"],
        "positions": positions,
        "coins_monitored": V15CT_COINS,
        "single_position_cost": single_cost,
        "parameters": {
            "total_budget": round(cap["total_eq"], 2),
            "total_budget_config": TOTAL_BUDGET,
            "budget_mode": cap["mode"],
            "budget_source_detail": cap["budget_source"],
            "capital_mode_switch": V15_CAPITAL_MODE,
            "max_concurrent_positions": MAX_CONCURRENT_POSITIONS,
            "max_addons_per_position": MAX_ADDONS_PER_POSITION,
            "addon_pct": ADDON_PCT,
            "base_position_pct": BASE_POSITION_PCT,
            "addon1_pct": ADDON1_PCT,
            "addon2_pct": ADDON2_PCT,
            "addon3_pct": ADDON3_PCT,
            "max_position_pct": MAX_POSITION_PCT,
            "leverage": LEVERAGE,
            "min_margin_usd": MIN_MARGIN_USD,
            "strategy": "底仓现货思维 + 黑天鹅加仓 + 三屏趋势过滤",
        },
        "calculations": {
            "current_positions_count": current_positions_count,
            "max_positions_allowed": max_positions_allowed,
            "total_cost_per_position_usd": total_cost_per_position,
            "base_usd": base_usd,
            "positions_can_open": positions_can_open,
            "remaining_after_open_usd": round(remaining_after_open, 2),
            "margin_usage_pct": round(margin_usage_pct, 2),
            "avail_balance_pct": round((avail_balance / total_eq) * 100, 2),
            "avail_balance": avail_balance,
            "total_eq": total_eq,
            "used_margin": used_margin,
        },
        "recommendations": {
            "allow_open_new_position": positions_can_open > 0
            and remaining_after_open > MIN_MARGIN_USD,
            "allow_addon": remaining_after_open > MIN_MARGIN_USD,
            "risk_level": _assess_risk_level(margin_usage_pct, current_positions_count),
            "advice": _generate_advice(
                positions_can_open,
                margin_usage_pct,
                current_positions_count,
                total_cost_per_position,
            ),
        },
    }

    return allocation


def _assess_risk_level(margin_pct, position_count):
    if margin_pct > 80 or position_count >= MAX_CONCURRENT_POSITIONS:
        return "HIGH"
    elif margin_pct > 50 or position_count >= MAX_CONCURRENT_POSITIONS * 0.75:
        return "MEDIUM"
    else:
        return "LOW"


def _generate_advice(positions_can_open, margin_pct, position_count, total_cost_per_position):
    if margin_pct > 80:
        return f"⚠️ 保证金使用率过高({margin_pct:.0f}%)，建议平仓或等待"
    if position_count >= MAX_CONCURRENT_POSITIONS:
        return f"⚠️ 已达最大持仓数({position_count}/{MAX_CONCURRENT_POSITIONS})，无法开新仓"
    if positions_can_open == 0:
        return f"⚠️ 可用资金不足，无法开新仓（单仓位需${total_cost_per_position}）"
    if positions_can_open >= 2:
        return "⚠️ 资金过于充足，建议只开1个仓位确保加仓空间"
    return f"✅ 可开1个新仓位（单仓位需${total_cost_per_position}，包含3次加仓）"


def check_can_open_position(symbol=None):
    allocation = calculate_capital_allocation()
    return allocation["recommendations"]["allow_open_new_position"]


def check_can_addon():
    allocation = calculate_capital_allocation()
    return allocation["recommendations"]["allow_addon"]


def get_coin_allocation(symbol):
    allocation = calculate_capital_allocation()
    base_usd = allocation["single_position_cost"]["base_usd"]

    for pos in allocation["positions"]:
        if pos["symbol"] == symbol:
            return {
                "symbol": symbol,
                "has_position": True,
                "current_margin": pos["margin"],
                "base_position_usd": base_usd,
                "can_addon": allocation["recommendations"]["allow_addon"],
                "unrealized_pnl": pos["unrealized_pnl"],
            }

    return {
        "symbol": symbol,
        "has_position": False,
        "current_margin": 0,
        "base_position_usd": base_usd,
        "can_open": allocation["recommendations"]["allow_open_new_position"],
        "can_addon": False,
        "unrealized_pnl": 0,
    }


def get_signal_trigger_status():
    allocation = calculate_capital_allocation()
    can_open = allocation["recommendations"]["allow_open_new_position"]

    trigger_status = {}
    for symbol in V15CT_COINS:
        has_position = any(pos["symbol"] == symbol for pos in allocation["positions"])
        trigger_status[symbol] = {
            "can_trigger": can_open and not has_position,
            "has_position": has_position,
            "can_addon": has_position and allocation["recommendations"]["allow_addon"],
        }

    return {
        "can_open_new_position": can_open,
        "current_positions_count": allocation["calculations"]["current_positions_count"],
        "max_positions_allowed": allocation["calculations"]["max_positions_allowed"],
        "coins": trigger_status,
    }


def get_coin_strategy_params(symbol, direction="LONG"):
    try:
        from strategy_params import get_coin_strategy_params as _get_params

        return _get_params(symbol, direction)
    except Exception as e:
        return {"error": str(e)}


def get_all_coins_strategy_params():
    result = {}
    for symbol in V15CT_COINS:
        try:
            result[symbol] = get_coin_strategy_params(symbol, "LONG")
        except Exception as e:
            result[symbol] = {"error": str(e)}
    return result


def calculate_position_risk(pos):
    """计算单个仓位的风险参数"""
    try:
        symbol = pos["symbol"]
        direction = pos.get("direction", "LONG")
        entry = pos.get("entry_price", 0)
        open_price = pos.get("open_price", entry)
        current = pos.get("mark_price", 0)

        params = get_coin_strategy_params(symbol, direction)
        if "error" in params:
            return {"error": params["error"]}

        sl = params.get("stop_loss", {})
        tp_pct = params.get("take_profit_pct", 0) / 100
        addon_pct = params.get("addon_pct", 0) / 100

        tp_price = entry * (1 + tp_pct) if direction == "LONG" else entry * (1 - tp_pct)

        addon_levels = []
        for i in range(1, 4):
            target_drop = addon_pct * i
            if direction == "LONG":
                level_price = open_price * (1 - target_drop)
            else:
                level_price = open_price * (1 + target_drop)
            addon_levels.append(
                {
                    "level": i,
                    "price": round(level_price, 4),
                    "drop_pct": round(target_drop * 100, 2),
                }
            )

        profit_pct = (current - entry) / entry if direction == "LONG" else (entry - current) / entry
        distance_to_tp = (
            (tp_price - current) / current
            if direction == "LONG"
            else (current - tp_price) / current
        )

        sl_price = sl.get("stop_loss_price")
        if sl_price is not None and sl_price > 0:
            distance_to_sl = (
                (current - sl_price) / current
                if direction == "LONG"
                else (sl_price - current) / current
            )
            distance_to_sl_pct = round(distance_to_sl * 100, 2)
        else:
            distance_to_sl_pct = None

        return {
            "symbol": symbol,
            "direction": direction,
            "entry_price": entry,
            "open_price": open_price,
            "current_price": current,
            "profit_pct": round(profit_pct * 100, 2),
            "take_profit_price": round(tp_price, 4),
            "take_profit_pct": params.get("take_profit_pct", 0),
            "stop_loss_price": sl_price,
            "stop_loss_pct": sl.get("stop_loss_pct"),
            "stop_loss_type": sl.get("stop_type"),
            "stop_loss_triggered": sl.get("is_triggered", False),
            "addon_pct": params.get("addon_pct", 0),
            "addon_levels": addon_levels,
            "distance_to_tp_pct": round(distance_to_tp * 100, 2),
            "distance_to_sl_pct": distance_to_sl_pct,
            "volatility": params.get("volatility", {}),
            "last_daily_close": params.get("last_daily_close"),
            "last_weekly_close": params.get("last_weekly_close"),
            "trend_filter": params.get("trend_filter", {}),
        }
    except Exception as e:
        return {"error": str(e)}


if __name__ == "__main__":
    alloc = calculate_capital_allocation()
    print(json.dumps(alloc, indent=2, ensure_ascii=False))

    print("\n=== 信号触发状态 ===")
    trigger = get_signal_trigger_status()
    print(json.dumps(trigger, indent=2, ensure_ascii=False))
