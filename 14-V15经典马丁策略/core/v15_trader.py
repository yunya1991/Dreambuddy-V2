#!/usr/bin/env python3
"""
V15 经典马丁策略自动交易器
- 定时轮询币种信号
- 根据资金计算器决定是否开仓
- 马丁加仓：最多4次（=总5单），资金不足时禁止开新仓
- 多空双向：DirectionGate 基于 MA128 + BTC风向标三状态模型控制方向开关
- BTC风向标智能模式：BTC用自身MA128+DirectionGate，非BTC加密币种用BTC风向标3日确认+short_only
- 非加密资产（如美股）：旧版DirectionGate + MA200止损（与BTC走势无关）
  - 做多：价格在日 MA200 上方（LONG_PREFERRED）
  - 做空：跌破日 MA200 但在周 MA200 上方（SHORT_ALLOWED，反向马丁）
  - 强制做多：跌至周 MA200（LONG_ONLY_FORCE，禁止做空）

⚠️ P0 DAL 接入（对齐 ENGINEERING_INDEX §2.1 6 依赖注入入口）：
   P1 后本文件交易写入/查询将改为：
       from dreambuddy_dal import get_trade_repo, get_position_repo, get_config_repo
       trade_repo = get_trade_repo()  # 三后端自动切 + Kill-Switch 物理双保险
   SSoT 文档：19-数据访问层/docs/TECHNICAL_DESIGN.md §2.2 / §3.2
"""

import dataclasses
import json
import math
import os
import shutil
import signal as sig_module
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

BASE_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(BASE_DIR / "lib"))
sys.path.insert(0, str(BASE_DIR / "core"))

# 注入 19-数据访问层路径，使 dreambuddy_dal 可被 import（避免 ModuleNotFoundError）
_DAL_ROOT = str(BASE_DIR.parent / "19-数据访问层")
if os.path.isdir(_DAL_ROOT) and _DAL_ROOT not in sys.path:
    sys.path.insert(0, _DAL_ROOT)

from token_pool_loader import load_allowlist, load_coins_with_override  # noqa: E402

# L4 TradeEvent 注册（跨系统统一交易记录）
try:
    _L4_ROOT = Path(__file__).resolve().parents[1] / "11-易经推理系统"
    if str(_L4_ROOT) not in sys.path:
        sys.path.insert(0, str(_L4_ROOT))
    from scripts.memory_l4.case_registry import UnifiedCaseRegistry
    from scripts.memory_l4.trade_event import TradeEvent

    _L4_ENABLED = True
except Exception as _e:
    _L4_ENABLED = False

try:
    from config_loader import (
        get_config,
        get_config_bool,
        get_config_float,
        get_config_int,
        load_config,
    )

    load_config("v15")
except Exception:
    pass

# 统一交易对适配层（替代散落的 f"{coin}-USDT" / f"{coin}-USDT-SWAP" 硬编码）
try:
    from symbol_mapper import (
        get_category,
        to_spot,
        to_swap,
    )
    from symbol_mapper import (
        is_martin_safe as _coin_martin_safe,
    )
    from symbol_mapper import (
        is_supported as _coin_supported,
    )
except Exception:
    # 降级：保留原硬编码行为，保证向后兼容
    def to_spot(coin, exchange="okx"):
        return f"{coin}-USDT"

    def to_swap(coin, exchange="okx"):
        return f"{coin}-USDT-SWAP"

    def _coin_supported(coin, exchange="okx"):
        return True

    def get_category(coin):
        return "crypto"

    def _coin_martin_safe(coin, min_tier="mid", min_history_days=365):
        return True


try:
    import tp_policy as _tp_policy
    from asset_tp_profile_provider import (
        LEGACY_TP_PROFILE_SCHEMA as _PROVIDER_LEGACY_TP_PROFILE_SCHEMA,
    )
    from asset_tp_profile_provider import (
        PROFILE_SCHEMA as _PROVIDER_TP_PROFILE_SCHEMA,
    )
    from asset_tp_profile_provider import (
        build_asset_tp_profile as _provider_build_asset_tp_profile,
    )
    from asset_tp_profile_provider import (
        canonical_asset_class as _provider_canonical_asset_class,
    )
    from asset_tp_profile_provider import (
        legacy_tp_profile as _provider_legacy_tp_profile,
    )
    from asset_tp_profile_provider import (
        resolve_position_tp_profile as _provider_resolve_position_tp_profile,
    )
except ImportError:  # pragma: no cover - 同目录 lib 存在，降级仅为极端打包场景
    _tp_policy = None
    _provider_build_asset_tp_profile = None
    _provider_canonical_asset_class = None
    _provider_resolve_position_tp_profile = None
    _provider_legacy_tp_profile = None
    _PROVIDER_TP_PROFILE_SCHEMA = "asset_tp_profile_v1"
    _PROVIDER_LEGACY_TP_PROFILE_SCHEMA = "ratio_scaled_v1_legacy"

try:
    from bounce_potential_evaluator import evaluate_signals, monitor_bounce_signals

    BOUNCE_MONITOR_ENABLED = True
except ImportError:
    BOUNCE_MONITOR_ENABLED = False

BOUNCE_FILTER_ENABLED = get_config_bool("BOUNCE_FILTER_ENABLED", False)
BOUNCE_MIN_SIGNALS = get_config_int("BOUNCE_MIN_SIGNALS", 1)

# ── Phase C 易经推理开关（默认关闭：walk-forward 验证 C 相比 B+ 无额外收益）──
# true: 启用易经 risk/value 插值（实验性，需重新验证后才可开启）
# false: 仅使用 Phase B+ 子形态微调（v15 最终形态）
V15_YIJING_ENABLED = get_config_bool("V15_YIJING_ENABLED", False)

# 多空方向控制开关
V15_ALLOW_SHORT = str(get_config("V15_ALLOW_SHORT", "false")).lower() == "true"

# Phase 2: BTC风向标力学化总开关（true=弹簧力场+Verlet+减速动态确认；false=传统above/below+3日硬确认）
V15_USE_MECHANISTIC_DIRECTION_GATE = (
    str(get_config("V15_USE_MECHANISTIC_DIRECTION_GATE", "true")).lower() == "true"
)

# Phase 3: BTC风向标 swing 势垒/势阱开关（true=swing点高斯力叠加到F_net；false=仅MA弹簧）
# 实验性：开启前需回测验证 Phase 2 vs Phase 3 有正收益提升
V15_USE_SWING_POTENTIAL = str(get_config("V15_USE_SWING_POTENTIAL", "false")).lower() == "true"

# Phase 4: TimingGate 波浪+斐波那契时机软调控总开关
# false=关闭（保持现状，只靠 DirectionGate + 指标驱动，向后兼容）
V15_USE_TIMING_GATE = str(get_config("V15_USE_TIMING_GATE", "false")).lower() == "true"

# ── Phase 4: TimingGate 细粒度参数（与 v15_backtest.py BO最优默认值1:1对齐）──
V15_TIMING_SWING_WINDOW = int(get_config("V15_TIMING_SWING_WINDOW", "2"))
V15_TIMING_STRICT = str(get_config("V15_TIMING_STRICT", "false")).lower() == "true"
V15_TIMING_THRESHOLD = float(get_config("V15_TIMING_THRESHOLD", "0.30"))
V15_TIMING_FIB_RETRACE_LO = float(get_config("V15_TIMING_FIB_RETRACE_LO", "0.23"))
V15_TIMING_FIB_RETRACE_HI = float(get_config("V15_TIMING_FIB_RETRACE_HI", "0.71"))
V15_TIMING_FIB_EXT_RATIO = float(get_config("V15_TIMING_FIB_EXT_RATIO", "1.62"))
V15_TIMING_LENIENT_UNCLEAR = float(get_config("V15_TIMING_LENIENT_UNCLEAR", "0.58"))
V15_TIMING_STRICT_UNCLEAR_SCORE = float(get_config("V15_TIMING_STRICT_UNCLEAR_SCORE", "0.20"))
V15_TIMING_RETRACE_MU = float(get_config("V15_TIMING_RETRACE_MU", "0.62"))
V15_TIMING_RETRACE_SIGMA = float(get_config("V15_TIMING_RETRACE_SIGMA", "0.34"))
V15_TIMING_UNCLEAR_RETRACE_EXT = float(get_config("V15_TIMING_UNCLEAR_RETRACE_EXT", "0.88"))
# 软调控模式（核心）：True=只缩仓位不硬门禁；False=先硬门禁再打折
V15_TIMING_SOFT_MODE = str(get_config("V15_TIMING_SOFT_MODE", "true")).lower() == "true"
# 非线性惩罚指数：timing_mult = score ** V15_TIMING_SIZE_POWER
V15_TIMING_SIZE_POWER = float(get_config("V15_TIMING_SIZE_POWER", "2.49"))
# swing融合模式: "or" / "and" / "daily_only"
V15_TIMING_SWING_FUSION_MODE = str(get_config("V15_TIMING_SWING_FUSION_MODE", "or")).lower()
V15_TIMING_INTRADAY_SWING_WINDOW = int(get_config("V15_TIMING_INTRADAY_SWING_WINDOW", "3"))
# 软调控下仓位缩到极小就跳过（避免无意义挂单）
V15_TIMING_SKIP_MULT = float(get_config("V15_TIMING_SKIP_MULT", "0.02"))

# ── T8: 加仓网格下单节流 ──
# OKX 单合约下单频率上限约 10 req/2s，逐档串行无间隔会在第 4 档触发 sCode=50011。
# 档间最小间隔（毫秒）+ 仅对 50011/429 退避重试（最多 2 次，退避 0.5s / 1.5s）。
V15_ADDON_GRID_INTERVAL_MS = int(get_config("V15_ADDON_GRID_INTERVAL_MS", "350"))
V15_ADDON_GRID_RETRY_BACKOFF_S = (0.5, 1.5)

STATE_FILE = BASE_DIR / "data" / "v15_state.json"
REGIME_STATE_FILE = BASE_DIR / "data" / "regime_state.json"
LOG_DIR = BASE_DIR / "logs" / "v15"
LOG_DIR.mkdir(parents=True, exist_ok=True)
STATE_FILE.parent.mkdir(parents=True, exist_ok=True)

POLL_INTERVAL = int(get_config("V15_POLL_INTERVAL", "3600"))
AUTO_EXECUTE = str(get_config("V15_AUTO_EXECUTE", "true")).lower() == "true"

# ─── TEE (Trade Execution Engine) 集成开关 — Task 12 生产替换 ───
# 硬约束 AC-7：ENABLE_TEE=False 时，所有 place_order() 调用字节等价于 legacy。
# 可通过 config.json 中的 { "ENABLE_TEE": true, "TEE_SHADOW_MODE": true } 控制。
ENABLE_TEE = str(get_config("ENABLE_TEE", "false")).lower() == "true"
SHADOW_MODE = str(get_config("TEE_SHADOW_MODE", "false")).lower() == "true"
TEE_AUDIT_DIR = get_config("TEE_AUDIT_DIR", None)
# 单例：V15_ENGINE = None → 首次调用 _ensure_v15_engine() 时懒加载；
# 仅在 ENABLE_TEE 或 SHADOW_MODE 为真时构造；保持为 None 时基线完全不变。
V15_ENGINE: Any = None
_V15_ENGINE_INIT_LOCK = threading.Lock()


def _ensure_v15_engine(client: Any):
    """懒加载 TEE 引擎（NFR-4：构造发生在 tee_core 外部，raw_client 由本函数传入）。"""
    global V15_ENGINE
    if V15_ENGINE is not None:
        return V15_ENGINE
    if not ENABLE_TEE and not SHADOW_MODE:
        return None
    with _V15_ENGINE_INIT_LOCK:
        if V15_ENGINE is not None:
            return V15_ENGINE
        try:
            import importlib.util as _ilu
            import sys as _sys
            from pathlib import Path as _P

            _TEE_ROOT = _P(__file__).resolve().parents[2] / "22-执行引擎中心"
            _p = _TEE_ROOT / "tee_core/integrations/v15_integration.py"
            if not _p.is_file():
                return None
            _name = "_tee_v15_integration_lazy"
            _spec = _ilu.spec_from_file_location(_name, str(_p))
            _mod = _ilu.module_from_spec(_spec)
            _sys.modules.setdefault(_name, _mod)
            _spec.loader.exec_module(_mod)
            engine, _info = _mod.build_v15_engine(
                raw_client=client,
                enable_tee=ENABLE_TEE,
                shadow_mode=SHADOW_MODE,
                audit_dir=TEE_AUDIT_DIR,
            )
            V15_ENGINE = engine
        except BaseException:
            # FAIL-OPEN：集成加载失败 → 完全退化为 legacy 直传，不抛错阻塞轮询
            V15_ENGINE = None
    return V15_ENGINE


def _v15_place_order(
    *,
    client: Any,
    order_reason: str,
    source_coin: str,
    inst_id: str,
    side: str,
    sz: Any,
    td_mode: str,
    pos_side: str,
    ord_type: str | None = None,
    px: Any = None,
    leverage: Any = None,
    tag: str | None = None,
    reason: str | None = None,
    **_ignored_extra: Any,
) -> Dict[str, Any]:
    """V15 统一 place_order 分发器（字节等价基线 + TEE 升级双路径）。

    路由规则：
      ① LIMIT / 带 px / 带 tag / 非 None ord_type 且非 market 类型
        → 直传 raw client.place_order()（SmartPassive 暂不托管网格限价单）
      ② ENABLE_TEE=False 且 SHADOW_MODE=False → 直传（字节等价 AC-7）
      ③ ENABLE_TEE=True 或 SHADOW_MODE=True → engine.execute_market_compat()
        + FAIL-OPEN：任何 BaseException → 降级为 ② 直传，保证成交不阻塞。

    对于 case ②（legacy path），严格仅携带 **5 legacy 纯市价 keys**：
      inst_id, side, sz, td_mode, pos_side
    外加 ord_type=limit / px / leverage / tag / reason 当显式传入时（但
    这种情况在 case ② 只有限价才会出现，纯市价永远不带它们）。
    """
    is_limit = bool((ord_type and ord_type != "market") or px is not None)

    # ── 情况1：限价 / 网格类 → 始终直传 raw client 不经过 engine ──
    if is_limit:
        kwargs: Dict[str, Any] = {
            "inst_id": inst_id,
            "side": side,
            "sz": sz,
            "td_mode": td_mode,
            "pos_side": pos_side,
        }
        if ord_type is not None:
            kwargs["ord_type"] = ord_type
        if px is not None:
            kwargs["px"] = px
        if leverage is not None:
            kwargs["leverage"] = leverage
        if tag:
            kwargs["tag"] = tag
        kwargs["reason"] = reason or order_reason
        return client.place_order(**kwargs)

    # ── 情况2：基线关闭（ENABLE_TEE=False + SHADOW=False）→ 字节等价直传 ──
    if not ENABLE_TEE and not SHADOW_MODE:
        return client.place_order(
            inst_id=inst_id,
            side=side,
            sz=sz,
            td_mode=td_mode,
            pos_side=pos_side,
        )

    # ── 情况3：TEE 或 SHADOW 打开 → engine compat + FAIL-OPEN 兜底 ──
    try:
        engine = _ensure_v15_engine(client)
        if engine is None:
            return client.place_order(
                inst_id=inst_id,
                side=side,
                sz=sz,
                td_mode=td_mode,
                pos_side=pos_side,
            )
        compat_kwargs = {
            "inst_id": inst_id,
            "side": side,
            "sz": sz,
            "td_mode": td_mode,
            "pos_side": pos_side,
            # tag/source_coin 合并进 tag，方便审计查询
            "tag": f"V15|{source_coin}",
            "reason": order_reason,
        }
        if leverage is not None:
            compat_kwargs["leverage"] = leverage
        result = engine.execute_market_compat(**compat_kwargs)
        # V15 上层代码统一期望 r={ok, ord_id, data, error?}
        shadow_hit = bool(
            result.get("shadow_mode_hit") is True
            or result.get("shadow") is True
            or result.get("total_filled_sz", 1) == 0
        )
        ok = bool(result.get("ok") or result.get("status") == "FILLED" or shadow_hit)
        out: Dict[str, Any] = {
            "ok": ok,
            "shadow_mode_hit": shadow_hit,
            "ord_id": (
                result.get("parent_id")
                or result.get("ord_id")
                or f"tee_{order_reason}_{int(time.time()*1000)}"
            ),
            "data": [
                {
                    "ordId": result.get("parent_id") or "",
                    "fillSz": str(result.get("total_filled_sz", sz)),
                    "avgPx": str(
                        result.get("estimated_vwap")
                        or result.get("final_vwap")
                        or result.get("exec", {}).get("avg_fill_px")
                        or 0
                    ),
                    "engine": "TEE",
                    "reason": order_reason,
                    "tag": f"V15|{source_coin}",
                }
            ],
            "engine_result": result,
        }
        if not ok:
            err = (
                result.get("fail_open")
                or result.get("kill_switch")
                or result.get("error")
                or "tee_unknown"
            )
            out["error"] = err
        return out
    except BaseException:
        # FAIL-OPEN (Business AC-6 + AC-7)：engine 异常直接降级，保留字节等价 5 键
        return client.place_order(
            inst_id=inst_id,
            side=side,
            sz=sz,
            td_mode=td_mode,
            pos_side=pos_side,
        )


# 币种池：公共代币池(token_registry.json) > V15_COINS env(override) > 硬编码默认
_V15_DEFAULT_COINS = ["BTC", "ETH", "SOL", "ARB", "OP", "UNI", "HYPE", "OKB"]
_RAW_COINS = load_coins_with_override("V15_COINS", _V15_DEFAULT_COINS)
_OKX_SUPPORTED = [c for c in _RAW_COINS if _coin_supported(c, "okx")] or _RAW_COINS
# ── 马丁策略风控过滤：市值等级 + 上线时间 ──
# min_tier: 最低市值等级 (large/mid/small)，默认 mid（剔除 small）
# min_history_days: 最小上线天数，默认 365 天（避免新币暴涨暴跌风险）
_MARTIN_MIN_TIER = str(get_config("V15_MARTIN_MIN_TIER", "mid")).lower()
_MARTIN_MIN_HISTORY_DAYS = get_config_int("V15_MARTIN_MIN_HISTORY_DAYS", 365)
COINS = [
    c for c in _OKX_SUPPORTED if _coin_martin_safe(c, _MARTIN_MIN_TIER, _MARTIN_MIN_HISTORY_DAYS)
]
# 记录被风控剔除的币种（供启动日志输出）
_MARTIN_REJECTED = [c for c in _OKX_SUPPORTED if c not in COINS]

# ── 公共代币池 8h 刷新（方案B：运行时读取，无需重启）──
_last_pool_refresh_ts = 0.0
_POOL_TTL = 28800  # 8小时


def refresh_coin_pool(held_coins=None):
    """8h TTL 刷新公共代币池。更新模块级 COINS（原地修改保持引用一致）。

    Args:
        held_coins: 当前持仓币种列表，刷新时保留（不从池中移除有仓位的币）
    """
    global _last_pool_refresh_ts, _RAW_COINS, _OKX_SUPPORTED
    now = time.time()
    if (now - _last_pool_refresh_ts) < _POOL_TTL:
        return  # 未到刷新时间
    _last_pool_refresh_ts = now
    _RAW_COINS = load_coins_with_override("V15_COINS", _V15_DEFAULT_COINS)
    _OKX_SUPPORTED = [c for c in _RAW_COINS if _coin_supported(c, "okx")] or _RAW_COINS
    new_coins = [
        c
        for c in _OKX_SUPPORTED
        if _coin_martin_safe(c, _MARTIN_MIN_TIER, _MARTIN_MIN_HISTORY_DAYS)
    ]
    if held_coins:
        for c in held_coins:
            if c not in new_coins and c in _OKX_SUPPORTED:
                new_coins.append(c)
    COINS[:] = new_coins
    _MARTIN_REJECTED[:] = [c for c in _OKX_SUPPORTED if c not in COINS]
    try:
        _src = "白名单" if load_allowlist() else "季度池/公共池"
        _log(
            f"[币池刷新] 来源={_src} OKX支持={len(_OKX_SUPPORTED)} 风控通过={len(COINS)} "
            f"| {','.join(COINS)}"
        )
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════
# 周期/估值选币接入（SPEC-V15-周期资产配比与估值选币 §5.2 / I4 / I6 / I7）
#   V15_SELECT_MODE 是唯一总开关：
#     off    → 完全不读上游，COINS 原序 + 预算乘数恒 1.0（字节等价基线）
#     shadow → 读上游、算系数与排序，只记日志，不改下单
#     on     → 按 *_ENABLED 子开关施加系数与排序
#   off 时两个子开关取值被忽略（不是"与"关系，避免四态混淆）
# ═══════════════════════════════════════════════════════════════════════════
_SELECT_MODE_RAW = str(get_config("V15_SELECT_MODE", "off")).strip().lower()
V15_SELECT_MODE = _SELECT_MODE_RAW if _SELECT_MODE_RAW in ("off", "shadow", "on") else "off"

V15_CYCLE_ALLOC_ENABLED = get_config_bool("V15_CYCLE_ALLOC_ENABLED", False)
V15_VALUATION_RANK_ENABLED = get_config_bool("V15_VALUATION_RANK_ENABLED", False)
V15_OVERALL_EXPENSIVE_GUARD = get_config_bool("V15_OVERALL_EXPENSIVE_GUARD", True)
V15_VALUATION_BUDGET_RHO = get_config_float("V15_VALUATION_BUDGET_RHO", 0.2)
V15_CLASS_BOUND_MIN = get_config_float("V15_CLASS_BOUND_MIN", 0.7)
V15_CLASS_BOUND_MAX = get_config_float("V15_CLASS_BOUND_MAX", 1.3)
V15_ALLOC_MAX_AGE_DAYS = get_config_int("V15_ALLOC_MAX_AGE_DAYS", 100)
V15_VALUATION_MAX_AGE_DAYS = get_config_int("V15_VALUATION_MAX_AGE_DAYS", 3)

_ALLOC_PLAN_PATH_CFG = str(get_config("V15_ALLOC_PLAN_PATH", "") or "").strip()
V15_ALLOC_PLAN_PATH = (
    Path(_ALLOC_PLAN_PATH_CFG)
    if _ALLOC_PLAN_PATH_CFG
    else BASE_DIR.parent / "40-周期神经网络系统" / "allocation_plan.json"
)
_SNAPSHOT_DIR_CFG = str(get_config("V15_VALUATION_SNAPSHOT_DIR", "") or "").strip()
V15_VALUATION_SNAPSHOT_DIR = (
    Path(_SNAPSHOT_DIR_CFG)
    if _SNAPSHOT_DIR_CFG
    else BASE_DIR.parent / "11-易经推理系统" / ".workbuddy" / "bdsm"
)
# 影子日志落盘目录（SPEC §8：data/shadow/select_<YYYYMMDD>.jsonl，每轮 poll 一行）
V15_SHADOW_DIR = BASE_DIR / "data" / "shadow"
# 链路监控落盘目录（常开：data/monitor/chain_<YYYYMMDD>.jsonl，每轮一行）
V15_MONITOR_DIR = Path(str(get_config("V15_MONITOR_DIR", "") or (BASE_DIR / "data" / "monitor")))
# 本轮各币结局（wait/blocked_*/opened/open_rejected），供链路日志落盘
_CYCLE_OUTCOMES: Dict[str, Dict[str, str]] = {}
# 本轮加仓网格一致性巡检结果（供链路日志 grid 字段；空 dict=本轮未巡检）
_CYCLE_GRID_AUDIT: Dict[str, Dict[str, Any]] = {}
# 网格缺口告警去重：{coin: {"sig": 缺口指纹, "ts": 上次告警时间}}，同一缺口 TTL 内只告警一次
_GRID_ALERT_DEDUP: Dict[str, Dict[str, Any]] = {}
# 巡检跳过原因的一次性日志去重（避免每轮刷屏）：币种池外 / 执行环境不同源
_GRID_POOL_SKIP_LOGGED: set = set()
_GRID_ENV_SKIP_LOGGED: set = set()

# 每轮 poll 重建一次上游视图（避免同一轮内按币重复读文件）
_select_ctx = None
_select_warned = False
# 本轮已算出的技术决策：供影子日志 tech_* 字段复用，绝不为此额外拉 K 线
_poll_decisions = {}
# 信号强度优先级（方案B）：本轮预扫描产出的开仓遍历顺序；None=未启用/未扫描
_SIGNAL_PRIORITY_ORDER = None
V15_SIGNAL_PRIORITY_ENABLED = get_config_bool("V15_SIGNAL_PRIORITY_ENABLED", False)
_PRIO_COINS_CFG = get_config("V15_PRIORITY_COINS", None)
# 显式置空（V15_PRIORITY_COINS=）表示不设优先组，纯按技评/conf 排序
V15_PRIORITY_COINS = "ZEC,ANTHROPIC" if _PRIO_COINS_CFG is None else str(_PRIO_COINS_CFG)
# 技术指标评级（复用 yijing_bridge 8 维评分）：作为信号优先排序的第二排序键，0=关闭
V15_TECH_RATING_ENABLED = get_config_bool("V15_TECH_RATING_ENABLED", False)


def _tech_rating_of(coin):
    """取单币技术评级（0-100，K线复用 v15_signal.fetch_candles 缓存）；失败返回 None。"""
    try:
        from symbol_mapper import AssetCategory
        from tech_rating import rate
        from v15_signal import fetch_candles

        inst = to_swap(coin) if get_category(coin) == AssetCategory.STOCK else to_spot(coin)
        return rate(fetch_candles(inst, "4H", 200))
    except Exception as e:
        _log(f"[技术评级][{coin}] 计算失败(降级按 conf): {e}")
        return None


def _reset_select_context():
    """新一轮 poll 开始前清空上游视图与技术决策缓存。"""
    global _select_ctx, _SIGNAL_PRIORITY_ORDER
    _select_ctx = None
    _SIGNAL_PRIORITY_ORDER = None
    _poll_decisions.clear()
    _CYCLE_OUTCOMES.clear()


def _prescan_signal_priority(state):
    """按信号强度预排序开仓遍历顺序（方案B，不依赖估值数据）。

    排序键：优先币组（V15_PRIORITY_COINS，默认 ZEC/ANTHROPIC）→ 是否有合格信号
    （OPEN_* 且 conf≥60）→ conf 降序 → 白名单原序。持仓币排最后（只管理不占名额）。
    决策写入 ``_poll_decisions``，主循环直接复用，不重复拉 K 线。
    """
    global _SIGNAL_PRIORITY_ORDER
    try:
        prio = {c.strip().upper() for c in str(V15_PRIORITY_COINS).split(",") if c.strip()}
    except Exception:
        prio = set()
    held = state.get("positions", {}) or {}
    idx = {c: i for i, c in enumerate(COINS)}
    scored = []
    for c in COINS:
        if c in held:
            continue
        try:
            d = get_v15_decision(c)
        except Exception as e:
            _log(f"[信号优先][{c}] 决策计算异常(按无信号排): {e}")
            d = {}
        _poll_decisions[c] = d
        conf = int(d.get("confidence", 0) or 0)
        action = d.get("action", "WAIT")
        has_sig = 1 if action in ("OPEN_BULL", "OPEN_BEAR") and conf >= 60 else 0
        rating = None
        if V15_TECH_RATING_ENABLED:
            r = _tech_rating_of(c)
            if r:
                rating = r["score"]
                d["tech_rating"] = rating
                d["tech_rating_detail"] = r
        scored.append(
            (
                (0 if c in prio else 1),
                -has_sig,
                -(rating if rating is not None else 0.0),
                -conf,
                idx.get(c, 999),
                c,
            )
        )
    scored.sort()
    order = [row[-1] for row in scored]
    _SIGNAL_PRIORITY_ORDER = order + [c for c in COINS if c in held]
    if order:

        def _tag(c):
            d = _poll_decisions.get(c, {})
            conf_v = d.get("confidence", 0)
            if d.get("tech_rating") is None:
                return f"{c}({conf_v}%)"
            return f"{c}(conf{conf_v}%|技评{d['tech_rating']})"

        _log(
            "[信号优先] 开仓顺序: "
            + " > ".join(_tag(c) for c in order)
            + (f" | 持仓仅管理: {','.join(c for c in COINS if c in held)}" if held else "")
        )


def _build_select_context():
    """读一次上游，产出 类别系数 / 每币估值 / 排序结果（mode=off 时绝不调用）。"""
    from allocation_reader import read_allocation
    from coin_ranker import budget_multiplier as _coin_budget_multiplier
    from coin_ranker import mean_v as _coin_mean_v
    from coin_ranker import overall_guard, rank_coins
    from valuation_reader import read_valuation

    alloc = read_allocation(V15_ALLOC_PLAN_PATH, max_age_days=V15_ALLOC_MAX_AGE_DAYS)
    val = read_valuation(
        V15_VALUATION_SNAPSHOT_DIR, list(COINS), max_age_days=V15_VALUATION_MAX_AGE_DAYS
    )

    use_class = V15_CYCLE_ALLOC_ENABLED
    use_rank = V15_VALUATION_RANK_ENABLED

    k_class = float(alloc.k_class) if use_class else 1.0
    k_class = min(max(k_class, V15_CLASS_BOUND_MIN), V15_CLASS_BOUND_MAX)

    v_map = val.v_map() if use_rank else dict.fromkeys(COINS)
    tiers = val.tier_map() if use_rank else dict.fromkeys(COINS)

    k_global, guard_degraded = 1.0, []
    if use_rank and V15_OVERALL_EXPENSIVE_GUARD:
        k_global, guard_degraded = overall_guard(v_map)

    k_by_coin = {
        c: _coin_budget_multiplier(
            v_map.get(c), k_class=k_class, k_global=k_global, rho=V15_VALUATION_BUDGET_RHO
        )
        for c in COINS
    }
    ranked = rank_coins(COINS, v_map, tiers) if use_rank else list(COINS)

    return {
        "k_class": k_class,
        "k_global": k_global,
        "mean_v": _coin_mean_v(v_map) if use_rank else None,
        "v_map": v_map,
        "tiers": tiers,
        "k_by_coin": k_by_coin,
        "ranked": ranked,
        "alloc": alloc,
        "val": val,
        "degraded": tuple(alloc.degraded) + tuple(val.degraded) + tuple(guard_degraded),
    }


def _get_select_context():
    global _select_ctx
    if _select_ctx is None:
        _select_ctx = _build_select_context()
    return _select_ctx


def _iterate_coins():
    """开仓遍历顺序（I4）。信号优先 > 估值排序 > 原书写序。"""
    if _SIGNAL_PRIORITY_ORDER:
        return list(_SIGNAL_PRIORITY_ORDER)
    if V15_SELECT_MODE != "on" or not V15_VALUATION_RANK_ENABLED:
        return list(COINS)
    try:
        return list(_get_select_context()["ranked"]) or list(COINS)
    except Exception as e:
        _log(f"[选币] 排序读取异常(回落原序): {e}")
        return list(COINS)


def _select_budget_multiplier(coin):
    """开仓预算乘数 = k_class × k_coin × k_global（SPEC §5.2 / I6）。

    mode=off 恒 1.0 且不读任何上游（AC-A1 字节等价）；shadow 只算不用。
    """
    if V15_SELECT_MODE == "off":
        return 1.0
    try:
        k = float(_get_select_context()["k_by_coin"].get(coin, 1.0))
    except Exception as e:
        _log(f"[选币] 系数读取异常(降级基线): {e}")
        return 1.0
    if V15_SELECT_MODE == "shadow":
        _log(f"[选币-shadow][{coin}] k={k:.4f}（仅记录，不改变下单）")
        return 1.0
    return k


def _select_shadow_record(ctx):
    """组装 SPEC §8 的一行影子记录（字段只透传，零统计重算）。"""
    alloc = ctx["alloc"]
    val = ctx["val"]
    orig_idx = {c: i for i, c in enumerate(COINS)}
    ranked_idx = {c: i for i, c in enumerate(ctx["ranked"])}

    coins = []
    for c in COINS:
        tier = ctx["tiers"].get(c)
        v = ctx["v_map"].get(c)
        rec = {
            "c": c,
            "tier": tier,
            "V": None if v is None else round(float(v), 6),
            "k": round(float(ctx["k_by_coin"].get(c, 1.0)), 6),
            "orig_idx": orig_idx[c],
            "ranked_idx": ranked_idx.get(c, orig_idx[c]),
        }
        if v is None:
            cv = val.coins.get(c)
            if cv is not None and cv.reason:
                rec["reason"] = cv.reason
        # I13：技术指标字段只供 P4 展示，不回流排序与预算（AC-A22）
        decision = _poll_decisions.get(c)
        if isinstance(decision, dict):
            conf = decision.get("confidence")
            tier = decision.get("tier")
            rec["tech_conf"] = int(conf) if isinstance(conf, (int, float)) else None
            rec["tech_tier"] = (
                f"Tier{int(tier)}" if isinstance(tier, int) and 1 <= tier <= 16 else None
            )
            rec["tech_action"] = decision.get("action")
            rec["tech_main"] = (
                decision.get("trend_signal")
                or decision.get("fib_zone")
                or decision.get("boll_signal")
            )
        else:
            # 持仓币本轮不算技术信号，不额外拉 K 线
            rec["tech_conf"] = None
            rec["tech_tier"] = None
            rec["tech_reason"] = "no_decision_this_poll"
        coins.append(rec)

    tier_groups = {"L1": [], "L0.5": [], "L2": [], "L3": [], "none": []}
    for c in ctx["ranked"]:
        tier = ctx["tiers"].get(c)
        tier_groups["none" if tier is None else tier].append(c)

    mean_v = ctx.get("mean_v")
    return {
        "ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "quarter": alloc.as_of_quarter,
        "band": alloc.band_status,
        "k_class": round(float(ctx["k_class"]), 6),
        "k_global": ctx["k_global"],
        "mean_V": None if mean_v is None else round(float(mean_v), 6),
        "alloc_as_of": alloc.generated_at,
        "val_as_of": val.as_of,
        "tier_groups": tier_groups,
        "coins": coins,
        "degraded": list(ctx["degraded"]),
        "mode": V15_SELECT_MODE,
    }


def _write_select_shadow_log(ctx):
    """追加一行 NDJSON 到 data/shadow/select_<YYYYMMDD>.jsonl。

    新产物键，仅 mode != off 时写入（SPEC §5.2 / §8）。
    """
    day = datetime.now().strftime("%Y%m%d")
    path = Path(V15_SHADOW_DIR) / f"select_{day}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(_select_shadow_record(ctx), ensure_ascii=False, separators=(",", ":"))
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    return path


def _emit_select_shadow_log():
    """每轮 poll 落一行影子日志；off 跳过，任何异常都不影响交易主流程。"""
    if V15_SELECT_MODE == "off":
        return None
    try:
        return _write_select_shadow_log(_get_select_context())
    except Exception as e:
        _log(f"[选币-shadow] 影子日志写入失败(降级不影响交易): {e}")
        return None


def _mark_outcome(coin, outcome, reason=""):
    """记录本轮该币结局（wait/blocked_*/opened/open_rejected），仅供链路日志。"""
    _CYCLE_OUTCOMES[coin] = {"outcome": outcome, "reason": reason}


def _emit_chain_record(state):
    """每轮落一行结构化链路日志（常开）：信号/技评/排序/拦截结局/保证金利用率。

    异常一律吞掉，绝不影响交易主流程；保证金利用率 >97% 触发飞书告警。
    """
    try:
        cap = {}
        try:
            import capital_manager as _cm

            cap = _cm._resolve_capital_budget() or {}
        except Exception:
            cap = {}
        eq = float(cap.get("total_eq") or 0.0)
        used = float(cap.get("used_margin") or 0.0)
        avail = float(cap.get("avail_balance") or 0.0)
        util = round(used / eq, 4) if eq > 0 else None
        rec = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "equity": round(eq, 2),
            "used_margin": round(used, 2),
            "avail": round(avail, 2),
            "margin_util": util,
            "positions": list((state.get("positions") or {}).keys()),
            "order": list(_SIGNAL_PRIORITY_ORDER or []),
            "grid": dict(_CYCLE_GRID_AUDIT),
            "grid_gap": _grid_gap_total(_CYCLE_GRID_AUDIT),
            "coins": [
                {
                    "c": c,
                    "action": d.get("action"),
                    "conf": d.get("confidence"),
                    "tech": d.get("tech_rating"),
                    "outcome": (_CYCLE_OUTCOMES.get(c) or {}).get("outcome", "idle"),
                    "reason": (_CYCLE_OUTCOMES.get(c) or {}).get("reason", ""),
                }
                for c, d in _poll_decisions.items()
            ],
        }
        V15_MONITOR_DIR.mkdir(parents=True, exist_ok=True)
        path = V15_MONITOR_DIR / f"chain_{datetime.now().strftime('%Y%m%d')}.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if util is not None and util > 0.97:
            _feishu_alert_v15(
                "risk",
                "warning",
                f"保证金利用率 {util:.1%} 超过 97%",
                {"权益": eq, "已用保证金": used, "可用": avail},
            )
        return rec
    except Exception as e:
        _log(f"[链路日志] 写入失败(忽略): {e}")
        return None


def _warn_select_config_once():
    """启动后首次轮询校验：mode=off 时子开关被忽略（SPEC §5.2）。"""
    global _select_warned
    if _select_warned:
        return
    _select_warned = True
    if V15_SELECT_MODE == "off" and (V15_CYCLE_ALLOC_ENABLED or V15_VALUATION_RANK_ENABLED):
        _log(
            "⚠️ [选币] V15_SELECT_MODE=off，子开关被忽略"
            "（V15_CYCLE_ALLOC_ENABLED / V15_VALUATION_RANK_ENABLED 仅在 mode=shadow|on 生效）"
        )


V15_MAX_ADDONS = get_config_int("MAX_ADDONS_PER_POSITION", 4)  # 4档加仓=总5单（实盘测试版本）
MAX_ADDONS = V15_MAX_ADDONS
BASE_TP_PCT = get_config_float("BASE_TP_PCT", 0.04)
LEVERAGE = get_config_float("LEVERAGE", 5.0)
MAX_CONCURRENT_POSITIONS = get_config_int("MAX_CONCURRENT_POSITIONS", 5)
TOTAL_BUDGET = get_config_float("TOTAL_BUDGET", 260)
ADDON_PCT = get_config_float("ADDON_PCT", 0.08)

# ── Phase D: AI 闸门总开关（默认关闭=严格等价基线，字节级别不变异） ──
# 四大铁律 ① 基线可随时回退：env/config 改为 false 则完全不运行 Phase D 分支
# 四大铁律 ② 不超基线不启用：phase_d_gateway 内 apply_iron_clamp 保证不越界
# 四大铁律 ③ 最大最小调节边界：K_bound 由 ai_boundary_scaler 持久化
# 四大铁律 ④ 边界随表现缩放：每 N 轮更新 S_bt / S_live 重算 K_bound
V15_AI_ENABLED = str(get_config("V15_AI_ENABLED", "false")).lower() == "true"
# V15_AI_SHADOW: 只出决策日志不实际生效（便于先上线观察 AI 调参倾向）
V15_AI_SHADOW = str(get_config("V15_AI_SHADOW", "false")).lower() == "true"
V15_AI_STATE_FILE = BASE_DIR / "data" / "phase_d_ai_state.json"

# ── Phase E: PPO-LSTM 强化学习（默认关闭=字节等价基线） ──
V15_AI_PHASE_E_ENABLED = str(get_config("V15_AI_PHASE_E_ENABLED", "false")).lower() == "true"
V15_AI_PHASE_E_MODEL_PATH = str(get_config("V15_AI_PHASE_E_MODEL_PATH", ""))

# ── 增量在线学习（主循环末尾自动检查）──
V15_INCREMENTAL_LEARNING = str(get_config("V15_INCREMENTAL_LEARNING", "false")).lower() == "true"
V15_INCREMENTAL_MIN_TRADES = get_config_int("V15_INCREMENTAL_MIN_TRADES", 5)

_PHASE_E_GW_SINGLETON = None

_PHASE_D_GW_SINGLETON = None


def _get_phase_d_gateway():
    """懒加载 PhaseDGateway 单例。关闭开关时返回 None，保证调用方直接走基线分支。

    模型路径从配置读取（roadmap §7）：权重存在且加载成功 → 真实模型推理；
    否则 gateway 内部自动降级 heuristic 桥接（铁律1: 失败=基线）。
    """
    global _PHASE_D_GW_SINGLETON
    if not V15_AI_ENABLED:
        return None
    if _PHASE_D_GW_SINGLETON is not None:
        return _PHASE_D_GW_SINGLETON
    try:
        from phase_d_gateway import PhaseDGateway

        _pd_bilstm_path = str(get_config("V15_AI_PHASE_D_BILSTM_MODEL_PATH", "") or "")
        _pd_patchtst_path = str(get_config("V15_AI_PHASE_D_PATCHTST_MODEL_PATH", "") or "")
        import os as _os

        _bilstm_ok = bool(_pd_bilstm_path) and _os.path.exists(_pd_bilstm_path)
        _patchtst_ok = bool(_pd_patchtst_path) and _os.path.exists(_pd_patchtst_path)
        _log(
            f"[Phase-D] Gateway 初始化: BiLSTM={'加载' if _bilstm_ok else '缺失/启发式'} ({_pd_bilstm_path or 'None'}) PatchTST={'加载' if _patchtst_ok else '缺失/启发式'} ({_pd_patchtst_path or 'None'})"
        )
        _PHASE_D_GW_SINGLETON = PhaseDGateway(
            enabled=True,
            bilstm_model_path=_pd_bilstm_path or None,
            patchtst_model_path=_pd_patchtst_path or None,
            ab_comparator=_get_ab_comparator(),
        )
        return _PHASE_D_GW_SINGLETON
    except Exception as _e:
        _log(f"[Phase-D] Gateway 初始化失败(降级为None=基线): {_e}")
        _PHASE_D_GW_SINGLETON = None
        return None


def _get_phase_e_gateway():
    """懒加载 PhaseEGateway 单例。关闭开关时返回 None，保证基线等价。"""
    global _PHASE_E_GW_SINGLETON
    if not V15_AI_PHASE_E_ENABLED:
        return None
    if _PHASE_E_GW_SINGLETON is not None:
        return _PHASE_E_GW_SINGLETON
    try:
        from phase_e_gateway import PhaseEGateway

        _PHASE_E_GW_SINGLETON = PhaseEGateway(
            enabled=True,
            ppo_model_path=V15_AI_PHASE_E_MODEL_PATH or None,
        )
        return _PHASE_E_GW_SINGLETON
    except Exception as _e:
        _log(f"[Phase-E] Gateway 初始化失败(降级为None=基线): {_e}")
        _PHASE_E_GW_SINGLETON = None
        return None


def _phase_e_build_s_state(coin: str, params: dict, pos: dict = None) -> dict:
    """构建 34 维状态 dict（供 PhaseEGateway 使用）。
    MVP 阶段从 params 和 pos 中提取可用字段，缺失字段用中性值填充。"""
    return {
        "timing_score": float(params.get("timing_score", 0.5)),
        "structure_match_score": float(params.get("structure_match_score", 0.5)),
        "retrace_quality_score": float(params.get("retrace_quality_score", 0.5)),
        "extension_chase_score": float(params.get("extension_chase_score", 0.5)),
        "regime": str(params.get("regime", "ACCUM")),
        "long_enabled": bool(params.get("long_enabled", True)),
        "short_enabled": bool(params.get("short_enabled", False)),
        "btc_windvane_strength": float(params.get("btc_windvane_strength", 0.5)),
        "regime_zone": int(params.get("regime_zone", 2)),
        "days_in_current_zone": int(params.get("days_in_current_zone", 10)),
        "position_level": int(pos.get("current_level", 0)) if pos else 0,
        "avg_entry_price_pct_diff": float(params.get("avg_entry_pct_diff", 0.0)),
        "unrealized_pnl_ratio": float(params.get("unrealized_pnl_ratio", 0.0)),
        "distance_to_liq_ratio": float(params.get("distance_to_liq_ratio", 0.80)),
        "atr_14_pct": float(params.get("atr_pct", 0.03)),
        "atr_14_zscore_30": 0.0,
        "realized_vol_30d": float(params.get("vol_ratio", 0.04)),
        "vol_zscore_60": 0.0,
        "btc_corr_30d": 0.8,
        "btc_rsi_14": 50.0,
        "swing_window_daily": 2,
        "swing_window_4h": 3,
        "recent_10_win_rate": float(params.get("recent_win_rate", 0.5)),
        "recent_10_avg_pnl_ratio": 0.0,
        "max_drawdown_30d": 0.05,
        "account_margin_ratio": 0.10,
        "imr": 0.05,
        "coin_total_deployed": float(params.get("coin_total_deployed", 0.0)),
        "recent_10_count": int(params.get("recent_10_count", 0)),
    }


def _phase_d_heuristic_p_bust(klines_4h, params: dict, direction: str) -> float:
    """MVP 阶段 BiLSTM 权重未完成训练：用 4H 统计特征启发式预估 p_bust。
    真实训练后只需替换为加载 .pt 模型推理即可，接口保持不变。"""
    # 简化特征：ATR% / 最近 12 根最大回撤 / 方向一致性
    closes = []
    highs = []
    lows = []
    for k in klines_4h or []:
        if isinstance(k, dict) and "c" in k:
            closes.append(float(k["c"]))
            highs.append(float(k.get("h", k["c"])))
            lows.append(float(k.get("l", k["c"])))
        elif isinstance(k, (list, tuple)) and len(k) >= 5:
            closes.append(float(k[4]))
            highs.append(float(k[2]))
            lows.append(float(k[3]))
    if len(closes) < 12:
        return 0.10  # 数据不足 → 保守偏中性
    recent_c = closes[-12:]
    peak = max(recent_c)
    dd12 = (peak - min(recent_c)) / max(1e-9, peak)
    atr_sum = 0.0
    n = min(len(closes), 14)
    for i in range(-n, 0):
        tr = highs[i] - lows[i]
        atr_sum += tr
    atr_pct = (atr_sum / n) / max(1e-9, closes[-1])
    # elder_ray 为 dict（calc_elder_ray）→ 提取 strength 标量（≈50 中性，>50 偏多）
    _er = params.get("elder_ray", 0) if isinstance(params, dict) else 0
    if isinstance(_er, dict):
        elder = float(_er.get("strength", 50) or 50) - 50.0
    else:
        elder = float(_er or 0.0)
    # 方向冲突：做多但 elder<0 或 做空但 elder>0 → 恶化爆仓风险
    direction_ok = (direction == "LONG" and elder >= 0) or (direction == "SHORT" and elder <= 0)
    risk = (dd12 * 0.55) + (atr_pct * 0.25) + (0.0 if direction_ok else 0.20)
    return float(max(0.0, min(0.99, risk)))


def _phase_d_heuristic_dd24h(klines_1h) -> float:
    """MVP 阶段 PatchTST 权重未完成训练：用 1H 波动率启发式估计未来 24 根最大回撤。
    真实训练后替换为 .pt 推理即可，接口保持不变。"""
    closes = []
    for k in klines_1h or []:
        if isinstance(k, dict) and "c" in k:
            closes.append(float(k["c"]))
        elif isinstance(k, (list, tuple)) and len(k) >= 5:
            closes.append(float(k[4]))
    n = min(len(closes), 48)
    if n < 12:
        return 0.06  # 数据不足 → 默认 6% 回撤
    win = closes[-n:]
    rets = [(win[i] / win[i - 1] - 1.0) for i in range(1, len(win))]
    import math

    var = sum(r * r for r in rets) / max(1, len(rets))
    sigma = math.sqrt(var)
    # 未来 24 根 ≈ sigma * sqrt(24) * 系数1.2（保守）
    dd = sigma * math.sqrt(24) * 1.2
    return float(max(0.0, min(0.99, dd)))


# ── 移动止盈参数（从贝叶斯优化活跃参数加载）──
def _load_trailing_params():
    """从 active_params.json 加载移动止盈参数，失败则用默认值"""
    try:
        from bayesian_optimizer import load_active_params

        params = load_active_params()
        return {
            "enabled": get_config_bool("V15_USE_TRAILING_TP", True),
            "atr_mult": params.get("trailing_atr_mult", 1.0),
            "start_ratio": params.get("trailing_start_ratio", 0.8),
        }
    except Exception:
        return {
            "enabled": get_config_bool("V15_USE_TRAILING_TP", True),
            "atr_mult": 1.0,
            "start_ratio": 0.8,
        }


_TRAILING = _load_trailing_params()


# ── 周度释放器 allocation + risk_* 执行层（可经 V15_RELEASE_LAYER_MODE 回退）──
_RELEASE_MODE_SHADOW_RESOLVERS: dict[str, Any] = {}
_RELEASE_PARAMS_CACHE: dict[str, Any] = {"path": None, "mtime_ns": None, "params": {}}


def _release_allocation_path() -> Path:
    raw_path = str(
        get_config("V15_RELEASE_MODE_ALLOCATION_FILE", "")
        or (BASE_DIR / "data" / "risk_replay" / "release_mode_allocation.json")
    ).strip()
    return Path(raw_path)


def _resolve_release_allocation(coin: str) -> dict | None:
    """读取周度 walk-forward allocation；文件缺失/损坏时 fail-open 返回 None。"""

    try:
        path = _release_allocation_path()
        resolver = _RELEASE_MODE_SHADOW_RESOLVERS.get(str(path))
        if resolver is None:
            from release_mode_shadow import ReleaseModeShadowResolver

            resolver = ReleaseModeShadowResolver(path)
            _RELEASE_MODE_SHADOW_RESOLVERS[str(path)] = resolver
        return resolver.resolve(coin)
    except Exception as exc:  # 只读 allocation 不能影响交易主循环
        _log(f"[释放器][{coin}] allocation读取失败(降级默认): {exc}")
        return None


def _resolve_release_mode_shadow(coin: str) -> dict | None:
    """兼容旧 shadow 审计开关；执行层使用 _build_release_layer。"""

    if not get_config_bool("V15_RELEASE_MODE_SHADOW_ENABLED", True):
        return None
    return _resolve_release_allocation(coin)


def _load_release_risk_params() -> dict[str, Any]:
    """从 active_params.json 读取 risk_* 参数，按 mtime 缓存。"""

    try:
        from bayesian_optimizer import ACTIVE_PARAMS_FILE
        from release_execution_policy import read_active_risk_params

        path = Path(ACTIVE_PARAMS_FILE)
        cache = _RELEASE_PARAMS_CACHE
        try:
            stat = path.stat()
        except FileNotFoundError:
            # 尚未发布过治理参数是正常状态；缓存负结果，文件后续出现时 mtime 不匹配会自动重载。
            cache.update({"path": str(path), "mtime_ns": None, "params": {}})
            return {}
        if cache.get("path") == str(path) and cache.get("mtime_ns") == stat.st_mtime_ns:
            return dict(cache.get("params") or {})
        params = read_active_risk_params(path)
        cache.update({"path": str(path), "mtime_ns": stat.st_mtime_ns, "params": params})
        return dict(params)
    except Exception as exc:
        _log(f"[释放器] risk_* 参数读取失败(降级默认): {exc}")
        return {}


def _build_release_layer(
    coin: str,
    direction: str,
    daily_candles: list | None,
    asset_class: str | None,
) -> dict[str, Any]:
    """构造唯一的 release 层上下文；mode=shadow 只评估不执行，off 关闭评估。"""

    from release_execution_policy import (
        evaluate_live_release,
        normalize_execution_mode,
    )

    execution_mode = normalize_execution_mode(get_config("V15_RELEASE_LAYER_MODE", "enforce"))
    allocation = _resolve_release_allocation(coin)
    risk_params = _load_release_risk_params()
    if execution_mode == "off":
        return {
            "execution_mode": execution_mode,
            "enforce": False,
            "allocation": allocation,
            "risk_params": risk_params,
            "evaluation": None,
            "execution": None,
        }

    selected_mode = allocation.get("mode") if isinstance(allocation, dict) else None
    evaluation = evaluate_live_release(
        coin=coin,
        direction=direction,
        daily_candles=daily_candles or [],
        selected_mode=selected_mode,
        risk_params=risk_params,
        decision_ms=int(time.time() * 1000),
        asset_class=asset_class,
    )
    return {
        "execution_mode": execution_mode,
        "enforce": execution_mode == "enforce",
        "allocation": allocation,
        "risk_params": risk_params,
        "evaluation": evaluation,
        "execution": evaluation.get("execution"),
    }


def _position_effective_max_addons(pos: dict | None, global_max: int | None = None) -> int:
    """统一 Phase-D/AI 与 release 层的加仓上限口径，供开仓、加仓和网格巡检复用。"""

    from release_execution_policy import effective_max_addons

    if global_max is None:
        # 调用时读取模块全局，保留测试 monkeypatch MAX_ADDONS 的语义。
        global_max = MAX_ADDONS
    pos = pos or {}
    return effective_max_addons(
        global_max,
        pos.get("ai_effective_max_addons"),
        pos.get("release_max_addons"),
        global_max=global_max,
    )


# ── 通用风控引擎（13-通用风控模块接入）──
# 影子模式：只输出风控结果，不阻断交易
# 正式模式：RISK_GATE_ENABLED=true 时启用门禁
# 实盘风控参数（2026-07-31 用户要求落地）
V15_COOLDOWN_HOURS = get_config_int("V15_COOLDOWN_HOURS", 48)
V15_FEISHU_ALERT_ENABLED = get_config_bool("V15_FEISHU_ALERT_ENABLED", True)
V15_SYSTEM_NAME = "V15马丁实盘"

# ── 入场闸门参数（2026-12-30 用户确认："不要随便都能入"）──
# tier 分级门槛：Tier1-4（Fib 黄金区/浅区 + 布林结构信号）与 tier=None（IN_ZONE 震荡区
# 均值回归，用户 2026-12-31 明确维持）用 60；其余单指标层（Tier5-16）要求 72。
V15_MIN_CONF_STRUCTURE = get_config_int("V15_MIN_CONF_STRUCTURE", 60)
V15_MIN_CONF_SINGLE = get_config_int("V15_MIN_CONF_SINGLE", 72)
# 单指标层白名单（2026-12-31 用户确认，回测选定组合 C）：名单内 tier 按 STRUCTURE 档（60）
# 放行，名单外仍按 72。数据依据（27 币×250 天 = 5850 币·天 + 5 主流币×833 天对照）：
#   Tier8 Pivot 提供单指标层 64~68% 的独立机会、边际≈0（超额 -0.02%/-0.10%，n=192/90 最稳）；
#   Tier6 MACD / 9 OBV / 14 TEMA / 15 GoldenCross 两窗口中边际偏正；Tier10 SuperTrend 中性；
#   拦掉的 Tier7 ADX（胜率 33%）为负边际，Tier5/11/12/13 样本不足。
# 置空字符串 = 不启用白名单（单指标层全部按 72 拦）。
V15_SINGLE_TIER_ALLOW = frozenset(
    int(x)
    for x in str(get_config("V15_SINGLE_TIER_ALLOW", "6,8,9,10,14,15")).replace(" ", "").split(",")
    if x
)
# 同一根 4H K 线只允许开一次（信号新鲜度），平仓后 N 小时内禁止重开同币
V15_REENTRY_COOLDOWN_HOURS = float(get_config_float("V15_REENTRY_COOLDOWN_HOURS", 4.0))
# 急跌过滤：近 1 根 4H 跌幅 > N×ATR 或 24h 跌幅 > X% 时不开新仓（不接飞刀）
V15_DROP_FILTER_ATR_MULT = float(get_config_float("V15_DROP_FILTER_ATR_MULT", 1.5))
V15_DROP_FILTER_24H_PCT = float(get_config_float("V15_DROP_FILTER_24H_PCT", 8.0))
# 下单前可用保证金缓冲：覆盖手续费、价格/张数取整与网格冻结偏差。
V15_PRETRADE_MARGIN_BUFFER = float(get_config_float("V15_PRETRADE_MARGIN_BUFFER", 1.10))
MARGIN_ENVELOPE_SCHEMA = "margin_envelope_v2"


# ── 飞书告警接入（复用 15-监控告警系统 模块）──
def _init_feishu_alert():
    """懒加载飞书告警模块，失败降级为本地日志"""
    if not V15_FEISHU_ALERT_ENABLED:
        return None
    try:
        alert_path = BASE_DIR.parent / "15-监控告警系统"
        if str(alert_path) not in sys.path:
            sys.path.insert(0, str(alert_path))
        import feishu_alert as _feishu_module

        _log("[飞书告警] 初始化成功")
        # 直接持有模块，避免 type() 创建的实例把函数当方法调用(self注入)
        return _feishu_module
    except Exception as e:
        _log(f"[飞书告警] 初始化失败，降级为本地日志: {e}")
        return None


_FEISHU_ALERT = None


def _get_feishu_alert():
    global _FEISHU_ALERT
    if _FEISHU_ALERT is None:
        _FEISHU_ALERT = _init_feishu_alert()
    return _FEISHU_ALERT


def _feishu_alert_v15(alert_type, level, message, details=None) -> bool:
    """V15 飞书告警统一入口；发送失败静默降级并返回 ``False``。"""
    alert = _get_feishu_alert()
    if alert is None:
        _log(f"[告警-local][{level}] {message}")
        return False
    try:
        result = alert.send_alert(alert_type, level, message, details or {}, V15_SYSTEM_NAME)
        # 真实 send_alert 成功返回 message_id；凭证缺失/底层失败可能返回 None。
        return bool(result)
    except Exception as e:
        _log(f"[飞书告警] 发送失败，降级为本地日志: {e} | {alert_type}|{level}|{message}")
        return False


_RISK_BLOCK_ALERTED_FINGERPRINTS: set[str] = set()


def _risk_block_fingerprint(coin: str, decision: Dict[str, Any]) -> str:
    quality_codes = list(decision.get("data_quality_reason_codes") or [])
    reason_codes = list(decision.get("reason_codes") or [])
    gate_source = str(decision.get("gate_source") or "")
    if gate_source == "data_quality" and quality_codes:
        primary = quality_codes[0]
    elif reason_codes:
        primary = reason_codes[0]
    elif quality_codes:
        primary = quality_codes[0]
    else:
        primary = "RISK_GATE_BLOCKED"
    day = time.strftime("%Y-%m-%d", time.gmtime())
    return f"{str(coin or '').upper()}|{primary}|{day}"


def notify_risk_entry_blocked(
    coin: str,
    decision: Dict[str, Any] | None,
    risk_params: Dict[str, Any] | None = None,
    asset_class: str | None = None,
    *,
    extra_details: Dict[str, Any] | None = None,
) -> bool:
    """Send at most one Feishu alert per coin+primary reason+UTC day.

    Only real enforced entry blocks notify. Shadow ``would_block`` stays in
    logs and decision fields to avoid alert noise before enforcement. The
    helper also serves class-budget/funding gates by passing a synthetic
    ``allowed=False, mode=enforce`` decision.
    """

    decision = decision if isinstance(decision, dict) else {}
    if decision.get("allowed", True) is not False:
        return False
    if str(decision.get("mode") or "").lower() != "enforce":
        return False

    fingerprint = _risk_block_fingerprint(coin, decision)
    if fingerprint in _RISK_BLOCK_ALERTED_FINGERPRINTS:
        return False

    risk = risk_params if isinstance(risk_params, dict) else {}
    reasons = list(decision.get("reason_codes") or [])
    quality_codes = list(decision.get("data_quality_reason_codes") or [])
    message = (
        f"V15 初始开仓被阻断: {coin} "
        f"[{asset_class or decision.get('asset_class') or 'unknown'}] "
        f"source={decision.get('gate_source') or 'unknown'} "
        f"reasons={','.join(reasons) or 'ENTRY_BLOCKED'}"
    )
    details = {
        "coin": coin,
        "asset_class": asset_class or decision.get("asset_class"),
        "mode": decision.get("mode"),
        "gate_source": decision.get("gate_source"),
        "reason_codes": reasons,
        "data_quality_reason_codes": quality_codes,
        "anchor_status": decision.get("anchor_status") or risk.get("anchor_status"),
        "data_quality": decision.get("data_quality") or risk.get("data_quality"),
        "range_position_120d": (
            decision.get("range_position_120d") or risk.get("range_position_120d")
        ),
        "range_source": decision.get("range_source") or risk.get("range_source"),
        "anchor_candle_source": (
            decision.get("anchor_candle_source") or risk.get("anchor_candle_source")
        ),
        "candle_source_swap_bars": risk.get("candle_source_swap_bars"),
        "candle_source_index_bars": risk.get("candle_source_index_bars"),
        "risk_ratio": decision.get("risk_ratio"),
        "ts": int(time.time()),
    }
    if isinstance(extra_details, dict):
        for key, value in extra_details.items():
            if key not in details:
                details[key] = value
    try:
        delivered = bool(_feishu_alert_v15("risk", "warning", message, details))
    except Exception as exc:  # 告警失败不得影响交易阻断主路径；不写去重指纹，允许下轮重试
        _log(f"[{coin}] 阻断告警发送异常(已忽略): {exc}")
        return False
    if not delivered:
        # 统一告警入口可能在内部吞掉网络异常并返回 False；同样不能提前写日去重指纹。
        return False
    _RISK_BLOCK_ALERTED_FINGERPRINTS.add(fingerprint)
    return True


# ── 冷却状态管理 ──
def is_in_cooldown(state):
    """判断是否处于交易冷却暂停期，返回 (是否暂停, 剩余小时, 原因)"""
    cd_until = state.get("cooldown_until", "")
    if not cd_until:
        return False, 0.0, ""
    try:
        cd_dt = datetime.fromisoformat(cd_until.replace("Z", "+00:00"))
    except Exception:
        return False, 0.0, ""
    now_utc = datetime.now(timezone.utc)
    remain_sec = (cd_dt - now_utc).total_seconds()
    if remain_sec <= 0:
        return False, 0.0, ""
    return True, remain_sec / 3600.0, state.get("cooldown_reason", "连续亏损超限")


def enter_cooldown(state, reason: str, hours: int = None):
    """进入交易冷却期，自动飞书告警（只在首次触发时告警）

    并发安全：操作前从磁盘 reload 最新 state（避免多进程旧快照覆盖），
    操作后立即 save_state 落盘。
    """
    hours = hours or V15_COOLDOWN_HOURS
    now_utc = datetime.now(timezone.utc)
    cd_until = now_utc.timestamp() + hours * 3600
    # 从磁盘 reload 最新冷却状态，避免并发进程旧快照覆盖
    latest = load_state()
    if latest.get("cooldown_until"):
        # 已有冷却记录，仅同步到传入的 state 对象，不重复写入
        state["cooldown_until"] = latest["cooldown_until"]
        state["cooldown_reason"] = latest.get("cooldown_reason", "")
        state["cooldown_triggered_at"] = latest.get("cooldown_triggered_at", "")
        return
    cd_until_str = datetime.fromtimestamp(cd_until, tz=timezone.utc).isoformat()
    state["cooldown_until"] = cd_until_str
    state["cooldown_reason"] = reason
    state["cooldown_triggered_at"] = now_utc.isoformat()
    latest["cooldown_until"] = cd_until_str
    latest["cooldown_reason"] = reason
    latest["cooldown_triggered_at"] = now_utc.isoformat()
    save_state(latest)
    _log(f"[风控-冷却] 进入{hours}小时交易冷却暂停，原因: {reason}")
    _log(f"[风控-冷却] 冷却至: {state['cooldown_until']}")
    # 飞书告警：critical级别
    consec = state.get("consecutive_losses", 0)
    daily_pnl = state.get("daily_pnl", 0.0)
    details = {
        "连续亏损": f"{consec}次",
        "冷却时长": f"{hours}小时",
        "冷却至": state["cooldown_until"],
        "日盈亏": f"{daily_pnl:.2f} USDT",
        "持仓数": len(state.get("positions", {})),
        "原因": reason,
    }
    alert = _get_feishu_alert()
    if alert is not None:
        try:
            alert.notify_trading_halted(V15_SYSTEM_NAME, reason, consec, daily_pnl)
        except Exception as e:
            _log(f"[飞书告警] 暂停通知发送失败: {e}")
    # 兜底再发一条（防止 notify_trading_halted 路径异常）
    _feishu_alert_v15("trading", "critical", f"⚠️ 交易暂停{hours}h！{reason}", details)


def exit_cooldown_if_expired(state):
    """冷却期结束自动恢复交易，飞书通知恢复

    并发安全：从磁盘 reload 最新冷却状态判断，避免旧快照误清冷却。
    """
    # 从磁盘 reload 最新冷却状态，避免旧快照导致误判
    latest = load_state()
    cd_until_disk = latest.get("cooldown_until", "")
    if not cd_until_disk:
        # 磁盘上无冷却记录，同步传入的 state 并返回
        state["cooldown_until"] = ""
        state["cooldown_reason"] = ""
        return False
    # 用磁盘最新值判断是否仍在冷却期
    in_cd, remain, reason = is_in_cooldown(latest)
    if in_cd:
        # 仍在冷却期，同步到传入的 state，不可退出
        state["cooldown_until"] = cd_until_disk
        state["cooldown_reason"] = latest.get("cooldown_reason", "")
        state["cooldown_triggered_at"] = latest.get("cooldown_triggered_at", "")
        return False
    # 冷却确已过期（磁盘时间已过）→ 清零并落盘
    _log(f"[风控-冷却] 冷却期已结束，恢复正常交易（原因: {reason or '连续亏损超限'}）")
    details = {
        "冷却结束时间": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "原暂停原因": reason or "连续亏损超限",
        "连续亏损清零": "是",
    }
    state["consecutive_losses"] = 0
    state["cooldown_until"] = ""
    state["cooldown_reason"] = ""
    latest["consecutive_losses"] = 0
    latest["cooldown_until"] = ""
    latest["cooldown_reason"] = ""
    save_state(latest)
    _feishu_alert_v15("trading", "info", "✅ 冷却结束，恢复交易", details)
    return True


def _init_risk_engine():
    """初始化通用风控引擎（懒加载）"""
    try:
        risk_module_path = BASE_DIR.parent / "13-通用风控模块"
        if str(risk_module_path) not in sys.path:
            sys.path.insert(0, str(risk_module_path))
        from core.engine import RiskEngine

        engine = RiskEngine(
            {
                "max_daily_drawdown_pct": 0.10,
                "risk_per_trade_pct": 0.02,
                "max_concurrent_positions": MAX_CONCURRENT_POSITIONS,
                "gate": {
                    "max_concurrent_positions": MAX_CONCURRENT_POSITIONS,
                    "max_daily_loss_usd": abs(get_config_float("V15_DAILY_LOSS_LIMIT", -50)),
                    "max_consecutive_losses": get_config_int("V15_MAX_CONSECUTIVE_LOSSES", 5),
                },
            }
        )
        engine.register_default_rules()
        _log("[风控引擎] 通用风控引擎初始化成功（影子模式）")
        return engine
    except Exception as e:
        _log(f"[风控引擎] 初始化失败，降级: {e}")
        return None


_RISK_ENGINE = None
RISK_GATE_ENABLED = get_config_bool("V15_RISK_GATE_ENABLED", False)


def _get_risk_engine():
    """获取风控引擎单例"""
    global _RISK_ENGINE
    if _RISK_ENGINE is None:
        _RISK_ENGINE = _init_risk_engine()
    return _RISK_ENGINE


# ── 13 域离场引擎（影子模式：只观察，绝不驱动真实平仓）──
# 2026-12-01 用户决策 A：v15 先接 13 域 check_exit（影子）再停 16 域。
# 独立 ExitEngine 实例，不复用事前风控引擎配置，避免污染 pre_trade_check 语义。
V15_EXIT_SHADOW_ENABLED = get_config_bool("V15_EXIT_SHADOW_ENABLED", True)
# Task 10：13 域离场实盘开关（默认关）。需显式开启且**无** kill 文件才驱动真实平仓。
V15_EXIT_LIVE_ENABLED = get_config_bool("V15_EXIT_LIVE_ENABLED", False)
_V15_EXIT_KILL_FILE = BASE_DIR / "artifacts" / "V15_EXIT_LIVE_KILL"

_EXIT_SHADOW_CONFIG = {
    "max_loss_stop": {"max_loss_margin_pct": 0.5},
    "max_hold_time": {"max_hold_sec": 30 * 86400},
    "stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.04},
    "take_profit_barrier": {"tp_method": "pct", "take_profit_pct": 0.06, "tp_reduce_frac": 0.5},
    "time_barrier": {"time_barrier_sec": 86400, "time_barrier_min_profit_pct": 0.01},
    "trailing_stop": {"trailing_arm_pct": 0.02, "trailing_pct": 0.025},
    "exit_regimes": {
        "trend": {
            "trailing_stop": {
                "trailing_method": "chandelier",
                "trailing_arm_pct": 0.01,
                "chandelier_N": 22,
                "chandelier_k": 3.0,
            },
            "max_hold_time": {"max_hold_sec": 365 * 86400},
            "time_barrier": {"time_barrier_sec": 365 * 86400, "time_barrier_min_profit_pct": 0.01},
        },
        "chop": {
            "trailing_stop": {"trailing_arm_pct": 0.02, "trailing_pct": 0.02},
        },
    },
}

_EXIT_SHADOW_ENGINE = None
_EXIT_SHADOW_INIT_FAILED = False


def _get_exit_shadow_engine():
    """懒加载 13 域 ExitEngine（独立实例）；初始化失败后不再重试（fail-open）。"""
    global _EXIT_SHADOW_ENGINE, _EXIT_SHADOW_INIT_FAILED
    if _EXIT_SHADOW_ENGINE is not None or _EXIT_SHADOW_INIT_FAILED:
        return _EXIT_SHADOW_ENGINE
    try:
        risk_module_path = BASE_DIR.parent / "13-通用风控模块"
        if str(risk_module_path) not in sys.path:
            sys.path.insert(0, str(risk_module_path))
        from rules.exit_rules import register_default_exit_rules

        from core.exit_engine import ExitEngine
        from core.registry import RuleRegistry

        registry = RuleRegistry()
        register_default_exit_rules(registry, {})
        _EXIT_SHADOW_ENGINE = ExitEngine(registry=registry, config=_EXIT_SHADOW_CONFIG)
        _log("[离场-影子] 13 域 ExitEngine 初始化成功（只观察，不驱动平仓）")
    except Exception as e:
        _EXIT_SHADOW_INIT_FAILED = True
        _log(f"[离场-影子] 初始化失败，降级跳过: {e}")
    return _EXIT_SHADOW_ENGINE


def _shadow_check_exit(coin, pos, current_price, state=None):
    """13 域 check_exit 影子评估：只记录决策，**绝不**驱动真实平仓。

    返回 ExitResult 或 None（引擎不可用 / 数据不足 / 异常 → fail-open None）。
    影子状态写入 pos["shadow_*"]，供下一轮 Chandelier 滚动窗口与 armed 状态延续。
    """
    if not V15_EXIT_SHADOW_ENABLED:
        return None
    engine = _get_exit_shadow_engine()
    if engine is None:
        return None
    try:
        from core.context import Direction, MarketSnapshot, PositionState

        entry = float(pos.get("entry_price") or 0)
        if entry <= 0 or current_price <= 0:
            return None

        is_short = str(pos.get("direction", "LONG")).upper() == "SHORT"
        sign = -1.0 if is_short else 1.0
        pnl_pct = (current_price - entry) / entry * sign

        age_sec = 0.0
        open_time = pos.get("open_time")
        if open_time:
            try:
                opened = datetime.fromisoformat(str(open_time).replace("Z", "+00:00"))
                age_sec = max(0.0, (datetime.now(timezone.utc) - opened).total_seconds())
            except Exception:
                age_sec = 0.0

        try:
            from core.regime_adapter import resolve_exit_regime

            regime = resolve_exit_regime(coin).exit_regime
        except Exception:
            regime = "default"

        atr_pct = float(pos.get("atr_pct", 0.02) or 0.02)
        position = PositionState(
            coin=coin,
            side=Direction.SHORT if is_short else Direction.LONG,
            entry_price=entry,
            current_price=current_price,
            unrealized_pnl_pct=pnl_pct,
            position_age_sec=age_sec,
            atr_pct=atr_pct if atr_pct > 0 else 0.02,
            leverage=float(pos.get("leverage", 1.0) or 1.0),
            mfe_pnl_pct=float(pos.get("shadow_mfe_pnl_pct", 0.0) or 0.0),
            trailing_armed=bool(pos.get("shadow_trailing_armed", False)),
            trailing_stop_price=float(pos.get("shadow_trailing_stop", 0.0) or 0.0),
            metadata={"_px_window": list(pos.get("shadow_px_window", []))},
        )
        market = MarketSnapshot(coin=coin, price=current_price, atr_pct=position.atr_pct)

        res = engine.check(position, market, None, exit_regime=regime)

        # 回写影子状态（仅 shadow_* 字段，不触碰真实持仓/下单字段）
        pos["shadow_exit_regime"] = regime
        pos["shadow_mfe_pnl_pct"] = position.mfe_pnl_pct
        pos["shadow_trailing_armed"] = position.trailing_armed
        pos["shadow_trailing_stop"] = position.trailing_stop_price
        pos["shadow_px_window"] = list(position.metadata.get("_px_window", []))
        pos["shadow_last_action"] = res.action.value
        pos["shadow_last_reason"] = res.reason
        _log(
            f"[离场-影子][{coin}] {res.action.value} regime={regime} "
            f"pnl={pnl_pct:.2%} reason={res.reason}"
        )
        return res
    except Exception as e:
        _log(f"[离场-影子][{coin}] 检查异常(降级跳过): {e}")
        return None


def _exit_live_enabled():
    """实盘开关：需显式开启且 kill 文件不存在；异常一律视为关闭（fail-safe）。"""
    if not V15_EXIT_LIVE_ENABLED:
        return False
    try:
        return not _V15_EXIT_KILL_FILE.exists()
    except Exception:
        return False


def _apply_live_exit(client, coin, pos, state, current_price, res):
    """若实盘开关开启且 13 域决策为 CLOSE → 执行真实平仓一次；否则不动（返回 False）。

    kill switch：删除/创建 ``artifacts/V15_EXIT_LIVE_KILL`` 即可即时阻断（每 tick 检查）。
    """
    if res is None or not _exit_live_enabled():
        return False
    if getattr(getattr(res, "action", None), "value", None) != "close":
        return False
    reason = getattr(res, "reason", "")
    _log(f"[离场-实盘][{coin}] 13域 CLOSE 触发: {reason}")
    return _execute_close_position(
        client, coin, pos, state, reason=f"13域:{reason}", exit_price=current_price
    )


def _log(msg):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    log_file = LOG_DIR / f"v15_{datetime.now(timezone.utc).strftime('%Y%m%d')}.log"
    with open(log_file, "a") as f:
        f.write(line + "\n")


RESTART_AUDIT_FILE = BASE_DIR / "data" / "audit" / "restart_audit.jsonl"


def _code_version_info() -> Dict[str, Any]:
    """当前运行代码版本（git sha / 分支 / 代码是否脏）。

    2026-12-28 事故：白天 16:40/17:00/17:06/17:09 四次重启没有任何留痕，
    事后无法判断“是改了代码重启”还是“没改代码重启”。启动时记录版本并追加
    审计行，重启频率与变更与否都变成可查事实。

    dirty 只看 ``*.py``：云端 worktree 长期有回测缓存/行情 CSV 等运行期数据变动，
    若按全量状态判定会永远 dirty，反而失去“代码有没有改”的判别力。
    """
    info: Dict[str, Any] = {"sha": "unknown", "branch": "unknown", "dirty": None}

    def _git(*args):
        return subprocess.run(
            ["git", "-C", str(BASE_DIR), *args], capture_output=True, text=True, timeout=3
        )

    try:
        r = _git("rev-parse", "--short", "HEAD")
        if r.returncode == 0:
            info["sha"] = r.stdout.strip() or "unknown"
        r = _git("rev-parse", "--abbrev-ref", "HEAD")
        if r.returncode == 0:
            info["branch"] = r.stdout.strip() or "unknown"
        r = _git("status", "--porcelain", "--untracked-files=no", "--", "*.py")
        if r.returncode == 0:
            info["dirty"] = bool(r.stdout.strip())
    except Exception:
        pass
    return info


def _append_restart_audit(info: Dict[str, Any], path=None) -> Dict[str, Any]:
    """把本次启动（pid/版本/是否脏）追加到 data/audit/restart_audit.jsonl。"""
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "pid": os.getpid(),
        "sha": info.get("sha"),
        "branch": info.get("branch"),
        "dirty": info.get("dirty"),
    }
    try:
        target = Path(path) if path else RESTART_AUDIT_FILE
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as e:
        _log(f"[启动审计] 写入失败: {e}")
    return rec


def _dal_write_martin_trade_if_enabled(
    *,
    trade_id: str,
    inst_id: str,
    symbol: str,
    direction: str,
    entry_price: float,
    exit_price: float,
    ts_entry,
    ts_exit,
    pnl,
    pnl_pct,
    exit_reason: str,
    addons: int,
    leverage: int,
    pos: dict,
) -> None:
    """消费方最小侵入双写：DB_BACKEND ∈ {dual_write, sqlite_unified} → DAL.add_trade。"""
    import os

    backend = (os.environ.get("DB_BACKEND") or "json_legacy").lower()
    if backend not in {"dual_write", "sqlite_unified"}:
        return
    try:
        from dreambuddy_dal import di as _dal_di
        from dreambuddy_dal.unified_models import (
            CloseInfo,
            ExitReason,
            TradeDirection,
        )
        from dreambuddy_dal.unified_models import (
            TradeRecord as UnifiedTradeRecord,
        )
    except Exception as exc:  # pragma: no cover - 部署路径无 DAL
        _log(f"[DAL-p1] import failed: {exc}")
        return
    try:
        repo = _dal_di.get_trade_repo()
    except Exception as exc:  # pragma: no cover - Kill-Switch / schema
        _log(f"[DAL-p1] get_trade_repo fallback: {exc}")
        return
    try:
        direction_enum = (
            TradeDirection.SHORT if str(direction).lower() == "short" else TradeDirection.LONG
        )
        # 马丁策略平仓时调用本函数，因此 is_closed=True
        try:
            exit_reason_enum = ExitReason(str(exit_reason).lower())
        except Exception:
            exit_reason_enum = ExitReason.MANUAL
        close_info = CloseInfo(
            exit_price=float(exit_price or 0.0),
            exit_time=ts_exit,
            pnl=float(pnl or 0.0),
            pnl_pct=float(pnl_pct or 0.0),
            exit_reason=exit_reason_enum,
        )
        extra = {
            "strategy_source": "martin_v15",
            "addon_level": addons,
            "leverage": leverage,
            "martin_config": {
                "max_addons": MAX_ADDONS,
                "base_tp_pct": BASE_TP_PCT,
                "leverage": leverage,
            },
            "grid_params": pos.get("grid_params", {}),
            "take_profit_pct": pos.get("take_profit_pct"),
            "stop_loss_price": pos.get("stop_loss_price"),
            "regime": pos.get("regime", "unknown"),
            "volatility": pos.get("volatility"),
            "sz": pos.get("sz", 0),
            "margin_usdt": pos.get("margin_usdt", 0),
        }
        unified = UnifiedTradeRecord(
            trade_id=trade_id,
            inst_id=inst_id,
            symbol=symbol,
            direction=direction_enum,
            entry_price=float(entry_price or 0.0),
            entry_time=ts_entry,
            confidence=0.5,  # 马丁策略无独立置信度，中性 0.5
            is_closed=True,
            close_info=close_info,
            reduce_count=int(addons or 0),
            strategy_source="martin_v15",
            extra_payload=extra,
        )
    except Exception as exc:  # pragma: no cover - 字段构造失败
        _log(f"[DAL-p1] convert failed trade_id={trade_id}: {exc}")
        return
    try:
        repo.add_trade(unified)
    except Exception as exc:  # pragma: no cover - 约束/锁
        _log(f"[DAL-p1] add_trade failed trade_id={trade_id}: {exc}")


def _register_martin_trade_to_l4(
    coin: str,
    pos: dict,
    exit_price: float,
    exit_reason: str,
    pnl: float = None,
    pnl_pct: float = None,
):
    """将马丁策略交易记录注册到 L4 统一案例库"""
    if not _L4_ENABLED:
        return None, False

    try:
        trade_id = f"martin_{int(datetime.now(timezone.utc).timestamp())}_{coin}"

        direction = pos.get("direction", "LONG")
        addons = pos.get("addons", 0)
        entry_price = pos.get("entry_price", 0)

        if pnl_pct is None:
            if direction == "SHORT":
                pnl_pct = (entry_price - exit_price) / entry_price if entry_price > 0 else 0
            else:
                pnl_pct = (exit_price - entry_price) / entry_price if entry_price > 0 else 0

        if pnl is None:
            pnl = pnl_pct * pos.get("sz", 0) * entry_price

        event = TradeEvent(
            event_id=TradeEvent.generate_event_id(),
            system_source="martin_v15",
            trade_id=trade_id,
            ts_entry=pos.get("open_time", datetime.now(timezone.utc).isoformat()),
            ts_exit=datetime.now(timezone.utc).isoformat(),
            symbol=pos.get("inst_id", to_swap(coin)),
            direction=direction.lower(),
            entry_price=entry_price,
            exit_price=exit_price,
            position_size=pos.get("sz", 0),
            pnl=pnl,
            pnl_pct=pnl_pct * 100 if abs(pnl_pct) < 10 else pnl_pct,
            exit_reason=exit_reason,
            decision_context={
                "addon_level": addons,
                "martin_config": {
                    "max_addons": MAX_ADDONS,
                    "base_tp_pct": BASE_TP_PCT,
                    "leverage": LEVERAGE,
                },
                "grid_params": pos.get("grid_params", {}),
                "take_profit_pct": pos.get("take_profit_pct"),
                "stop_loss_price": pos.get("stop_loss_price"),
            },
            market_snapshot={
                "regime": pos.get("regime", "unknown"),
                "volatility": pos.get("volatility", 0.02),
            },
            leverage=_position_leverage(pos),
            margin_usdt=pos.get("margin_usdt", 0),
        )

        # P1 DAL 双写：JSON 薄写不变，额外写入 19-数据访问层 Unified SQLite
        _dal_write_martin_trade_if_enabled(
            trade_id=trade_id,
            inst_id=pos.get("inst_id", to_swap(coin)),
            symbol=coin,
            direction=direction.lower(),
            entry_price=entry_price,
            exit_price=exit_price,
            ts_entry=pos.get("open_time", datetime.now(timezone.utc).isoformat()),
            ts_exit=datetime.now(timezone.utc).isoformat(),
            pnl=pnl,
            pnl_pct=pnl_pct * 100 if abs(pnl_pct) < 10 else pnl_pct,
            exit_reason=exit_reason,
            addons=addons,
            leverage=_position_leverage(pos),
            pos=pos,
        )

        registry = UnifiedCaseRegistry()
        case_id, success = registry.register_trade_event(event)

        if success:
            _log(f"[{coin}] L4 案例已注册: {case_id}")
        else:
            _log(f"[{coin}] L4 案例注册失败")

        return case_id, success
    except Exception as e:
        _log(f"[{coin}] L4 注册异常: {e}")
        return None, False


# ── 启动日志：币种池风控过滤结果 ──
_log(
    f"马丁策略币种池: 原始={len(_RAW_COINS)}个, OKX支持={len(_OKX_SUPPORTED)}个, "
    f"风控通过={len(COINS)}个 (min_tier={_MARTIN_MIN_TIER}, min_history_days={_MARTIN_MIN_HISTORY_DAYS})"
)
if _MARTIN_REJECTED:
    _log(
        f"马丁风控剔除币种({len(_MARTIN_REJECTED)}个): {','.join(_MARTIN_REJECTED)} - 原因: 小市值或上线时间不足"
    )
_log(f"最终马丁币种池: {','.join(COINS)}")


def _get_okx_client():
    # PROP-20260816C 模块2（用户批准 2026-08-16）：Paper 执行开关
    # V15_EXECUTION=paper 时替换为本地纸面执行客户端（HL 行情 + 本地账本，无真实下单通道）
    exec_mode = get_config("V15_EXECUTION", "").strip().lower()
    if exec_mode == "paper":
        try:
            from v15_paper_client import V15PaperClient

            return V15PaperClient()
        except Exception as e:
            _log(f"Paper客户端初始化失败: {e}")
            return None
    # V15_EXECUTION=hyperliquid 时使用 Hyperliquid 实盘客户端
    if exec_mode == "hyperliquid":
        try:
            import sys as _sys

            _aster_dir = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                "experiments",
                "ab-trading",
                "execution",
            )
            if _aster_dir not in _sys.path:
                _sys.path.insert(0, _aster_dir)
            from aster_spot import HyperliquidClient

            client = HyperliquidClient(agent_id="v15")
            _log(f"Hyperliquid实盘客户端已连接 | wallet={client.user_addr[:12]}...")
            return client
        except Exception as e:
            _log(f"Hyperliquid客户端连接失败: {e}")
            return None
    # 硬安全闸：HL 数据源（网络封锁环境标志）只允许配合 paper/hyperliquid 执行，
    # 禁止构造 OKX 实盘客户端 —— 配置错误时快速失败而非静默降级
    if get_config("V15_DATA_SOURCE", "").strip().lower() == "hyperliquid":
        raise RuntimeError(
            "硬安全闸: V15_DATA_SOURCE=hyperliquid 必须配合 V15_EXECUTION=paper|hyperliquid, "
            "禁止在网络封锁环境构造 OKX 实盘客户端"
        )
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
        _log(f"OKX实盘客户端已连接 | simulated={client.simulated} dry_run={client.dry_run}")
        return client
    except Exception as e:
        _log(f"OKX客户端连接失败: {e}")
        return None


STATE_BACKUP_FILE = STATE_FILE.with_name(STATE_FILE.name + ".bak")
STATE_CORRUPT_DIR = BASE_DIR / "data" / "state_corrupt"
_STATE_ALERT_SENT = False


def _default_state() -> Dict[str, Any]:
    return {
        "positions": {},
        "total_trades": 0,
        "total_wins": 0,
        "daily_pnl": 0.0,
        "last_poll": "",
        "consecutive_losses": 0,
        "last_capital_rebuild": "",
        "cooldown_until": "",
        "cooldown_reason": "",
        "cooldown_triggered_at": "",
    }


def _normalize_state(state: dict) -> dict:
    """兼容旧 state 结构（补 open_price/vol_mult/冷却等字段）。"""
    for _coin, pos in state.get("positions", {}).items():
        if "open_price" not in pos:
            pos["open_price"] = pos.get("entry_price", 0)
        if "vol_mult" not in pos:
            pos["vol_mult"] = 1.0
    for f in ("cooldown_until", "cooldown_reason", "cooldown_triggered_at"):
        if f not in state:
            state[f] = ""
    if "consecutive_losses" not in state:
        state["consecutive_losses"] = 0
    if "total_equity" not in state:
        state["total_equity"] = TOTAL_BUDGET
    return state


def _alert_state_problem(title: str, details: dict):
    """state 损坏告警（进程内只发一次，避免每小时刷屏）。"""
    global _STATE_ALERT_SENT
    if _STATE_ALERT_SENT:
        return
    _STATE_ALERT_SENT = True
    try:
        _feishu_alert_v15("system", "critical", title, details)
    except Exception as e:
        _log(f"[state] 告警发送失败: {e}")


def _quarantine_corrupt_state():
    """把损坏的 state 原样留档，便于事后取证（不删除主文件，由 save_state 覆盖）。"""
    try:
        STATE_CORRUPT_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        dst = STATE_CORRUPT_DIR / f"v15_state_corrupt_{ts}.json"
        shutil.copy2(STATE_FILE, dst)
        _log(f"[state] 损坏文件已留档: {dst}")
    except Exception as e:
        _log(f"[state] 损坏文件留档失败: {e}")


def load_state():
    """读取 state；解析失败时回退最近备份并告警，绝不静默重置。

    背景（2026-12-28 云端事故）：解析失败静默返回默认 state → 冷却/连亏计数/持仓
    全部丢失，交易在 48h 冷却期内被放开；同时旧 save_state 非原子写也让
    半截文件可被覆盖成"合法"默认值，事故无任何审计痕迹。
    """
    if STATE_FILE.exists():
        try:
            return _normalize_state(json.loads(STATE_FILE.read_text(encoding="utf-8")))
        except Exception as e:
            _log(
                f"[state] ⚠️ 解析失败({type(e).__name__}: {e}) → 尝试回退备份 {STATE_BACKUP_FILE.name}"
            )
            _quarantine_corrupt_state()
            if STATE_BACKUP_FILE.exists():
                try:
                    st = _normalize_state(json.loads(STATE_BACKUP_FILE.read_text(encoding="utf-8")))
                    _log(
                        f"[state] ✅ 已回退备份: 持仓{len(st.get('positions', {}))}个 "
                        f"连亏{st.get('consecutive_losses', 0)} 冷却至{st.get('cooldown_until') or '无'}"
                    )
                    _alert_state_problem(
                        "⚠️ v15_state.json 损坏，已回退最近备份",
                        {
                            "错误": f"{type(e).__name__}: {e}",
                            "回退备份": STATE_BACKUP_FILE.name,
                            "持仓数": len(st.get("positions", {})),
                            "冷却至": st.get("cooldown_until") or "无",
                        },
                    )
                    return st
                except Exception as e2:
                    _log(f"[state] ❌ 备份同样损坏({type(e2).__name__}: {e2})")
            _alert_state_problem(
                "🔴 v15_state.json 损坏且无可用备份，已使用默认空状态",
                {
                    "错误": f"{type(e).__name__}: {e}",
                    "风险": "冷却/连亏/持仓口径已丢失，必须人工核对交易所持仓后确认",
                    "留档目录": str(STATE_CORRUPT_DIR),
                },
            )
            return _default_state()
    return _default_state()


TRADE_HISTORY_FILE = BASE_DIR / "data" / "trade_history.json"
_AB_COMPARATOR_SINGLETON = None  # 懒加载单例（在 _save_trade_to_history / 开仓决策注入中共享）


def _get_ab_comparator():
    # 懒加载 ABShadowComparator 单例；导入失败或 AB 禁用开关为真时返回 None（安全降级）。
    global _AB_COMPARATOR_SINGLETON
    if _AB_COMPARATOR_SINGLETON is False:
        return None  # 已判定不可用
    if _AB_COMPARATOR_SINGLETON is not None:
        return _AB_COMPARATOR_SINGLETON
    try:

        from ab_shadow_comparator import ABShadowComparator as _Cls

        state_file = BASE_DIR / "data" / "ab_comparator_state.json"
        _AB_COMPARATOR_SINGLETON = _Cls(state_file=str(state_file))
        return _AB_COMPARATOR_SINGLETON
    except Exception:
        _AB_COMPARATOR_SINGLETON = False
        return None


def _prep_ctx_position_ref(ctx, coin: str, pos=None):
    """在 should_skip_open_with_baseline 之前把 position_ref 写进 ctx（无损幂等）。

    - 如果 ctx 不是 dict 或已有 position_ref，直接返回
    - 优先用 pos.get("open_time")（已存在仓位缩档场景）；否则用当前时间（新开仓决策）。
    """
    if not isinstance(ctx, dict):
        return ctx
    if "position_ref" in ctx and ctx["position_ref"]:
        return ctx
    entry_ts = None
    if isinstance(pos, dict):
        entry_ts = pos.get("open_time")
    if not entry_ts:
        # 新决策：当前 UTC 分钟级时间戳作为近似锚；回填时 fallback 也能匹配。
        from datetime import datetime
        from datetime import timezone as _tz

        entry_ts = datetime.now(_tz.utc).replace(second=0, microsecond=0).isoformat()
    try:
        comp = _get_ab_comparator()
        if comp is not None:
            ref = comp.build_position_ref(coin, entry_ts)
        else:
            # 没有 comparator 也尽量生成一致格式
            from datetime import datetime

            if isinstance(entry_ts, datetime):
                dt = entry_ts
            elif isinstance(entry_ts, (int, float)):
                dt = datetime.utcfromtimestamp(float(entry_ts))
            else:
                s = str(entry_ts).strip()
                if s.endswith("Z"):
                    s = s[:-1] + "+00:00"
                try:
                    dt = datetime.fromisoformat(s)
                except Exception:
                    dt = datetime.utcnow()
                if dt.tzinfo is not None:
                    from datetime import timezone as _tz2

                    dt = dt.astimezone(_tz2.utc).replace(tzinfo=None)
                dt = dt.replace(second=0, microsecond=0)
            ref = f"{coin}|{dt.isoformat()}"
        ctx["position_ref"] = ref
    except Exception:
        pass
    return ctx


def _save_trade_to_history(coin: str, pos: dict, exit_price: float, reason: str, profit_pct: float):
    """平仓后持久化交易记录到 trade_history.json，供增量训练读取。

    记录字段：coin, direction, entry_price, exit_price, pnl_pct, addons,
    hold_hours, exit_reason, confidence, timing_score, ai_p_bust, timestamp。
    """
    try:
        # None/脏值兜底：exit_price 缺失（手动干预、对账缺失）会让 round(None) 抛
        # TypeError，整条成交记录丢失
        def _num(v, default=0.0):
            try:
                return float(v)
            except (TypeError, ValueError):
                return default

        profit_pct = _num(profit_pct)
        exit_price = _num(exit_price)

        entry_price = _num(pos.get("entry_price", 0))
        direction = pos.get("direction", "LONG")
        open_time = pos.get("open_time", "")
        addons = _num(pos.get("addons", 0))
        # Phase D 未启用时 ai_p_bust=None（v15_trader.py 开仓处显式写 None），
        # 以及 confidence/timing_score/per_coin_budget 均可能为 None → 逐个兜底，
        # 否则 round(None) 抛 TypeError 让整条成交记录丢失（云端 31 次实证）
        confidence = _num(pos.get("confidence", 50))
        timing_score = _num(pos.get("timing_score", 1.0))
        ai_p_bust = _num(pos.get("ai_p_bust", 0.0))
        per_coin_budget = _num(pos.get("per_coin_budget", 0))
        sz = _num(pos.get("sz", 0))

        # 计算持仓时长（小时）
        hold_hours = 0.0
        if open_time:
            try:
                if "+00:00" in open_time:
                    ot = datetime.fromisoformat(open_time)
                else:
                    ot = datetime.fromisoformat(open_time.replace("Z", "+00:00"))
                hold_hours = (datetime.now(timezone.utc) - ot).total_seconds() / 3600.0
            except Exception:
                hold_hours = 0.0

        # 计算 PnL (USDT)
        pnl_usdt = profit_pct * sz * entry_price if entry_price > 0 else 0.0

        record = {
            "coin": coin,
            "direction": direction,
            "entry_price": round(entry_price, 6),
            "exit_price": round(exit_price, 6),
            "pnl_pct": round(profit_pct, 6),
            "pnl_usdt": round(pnl_usdt, 4),
            "addons": addons,
            "hold_hours": round(hold_hours, 2),
            "exit_reason": reason,
            "confidence": confidence,
            "timing_score": timing_score,
            "ai_p_bust": round(ai_p_bust, 6),
            "per_coin_budget": per_coin_budget,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        # 读取现有历史
        history = []
        if TRADE_HISTORY_FILE.exists():
            try:
                history = json.loads(TRADE_HISTORY_FILE.read_text(encoding="utf-8"))
                if not isinstance(history, list):
                    history = []
            except Exception:
                history = []

        history.append(record)

        # 保留最近 500 条
        if len(history) > 500:
            history = history[-500:]

        # 原子写入
        import tempfile

        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=str(TRADE_HISTORY_FILE.parent),
            suffix=".tmp",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            json.dump(history, tmp, indent=2, ensure_ascii=False, default=str)
            tmp_path = tmp.name
        import os as _os

        _os.replace(tmp_path, str(TRADE_HISTORY_FILE))

        _log(f"[{coin}] 交易记录已保存到 trade_history.json (第{len(history)}条)")

        # ---- PnL 回填到 A/B Shadow Comparator（让 AB 晋升真正有 paired PnL） ----
        try:
            comp = _get_ab_comparator()
            if comp is not None:
                entry_time = pos.get("open_time", "")
                p_ref = comp.build_position_ref(coin, entry_time)  # noqa: F841
                backfilled = comp.backfill_trade_result(
                    symbol=coin,
                    entry_timestamp=entry_time,
                    baseline_pnl_usdt=float(pnl_usdt),
                    baseline_pnl_pct=float(profit_pct),
                    exit_reason=str(reason),
                )
                if backfilled:
                    # 每次回填后尝试 evaluate，状态变化会写入日志
                    try:
                        ev = comp.evaluate()
                        trans = ev.get("transition")
                        if trans:
                            _log(
                                f"[AB-Comparator] 状态变化: {trans} (新状态={ev.get('state')}, n={ev.get('n_samples')})"
                            )
                    except Exception:
                        pass
        except Exception:
            # AB 回填失败绝对不能影响主交易流程（铁律：不允许异常向核心冒泡）
            pass
    except Exception as e:
        _log(f"[{coin}] 交易记录保存失败: {type(e).__name__}: {e}")


def save_state(state):
    """原子写 state（tmp + fsync + os.replace），并把上一版可解析内容留作 .bak。

    旧实现直接 ``open(w)``：进程在写入中途被杀会留下半截 JSON，下一次
    ``load_state`` 解析失败 → 静默重置为默认 state（冷却/连亏/持仓全丢）。
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    state["last_poll"] = now_iso
    state["last_sync"] = now_iso
    payload = json.dumps(state, indent=2, ensure_ascii=False, default=str)

    tmp_path = None
    try:
        import tempfile as _tf

        fd, tmp_path = _tf.mkstemp(
            dir=str(STATE_FILE.parent), prefix=STATE_FILE.name + ".", suffix=".tmp"
        )
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        # 备份轮转：只有当前文件可解析才覆盖 .bak，避免把损坏内容转正成"备份"
        if STATE_FILE.exists():
            try:
                with open(STATE_FILE, encoding="utf-8") as bf:
                    json.load(bf)
                shutil.copy2(STATE_FILE, STATE_BACKUP_FILE)
            except Exception:
                pass
        os.replace(tmp_path, str(STATE_FILE))
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _on_win_trade(state, coin: str, reason: str):
    """统一的盈利交易处理：胜场计数+1、连亏清零、记录日盈亏。
    返回：(total_wins, consecutive_losses_reset_to_0)
    """
    prev_consec = int(state.get("consecutive_losses", 0) or 0)
    state["total_wins"] = state.get("total_wins", 0) + 1
    state["consecutive_losses"] = 0
    _log(f"[{coin}] ✅ 胜场记录: wins={state['total_wins']}, 连亏已清零 ({reason})")
    if prev_consec > 0:
        # 连亏计数变化（清零）→ 飞书 info，便于复盘“风险窗口已关闭”
        _feishu_alert_v15(
            "trading",
            "info",
            f"✅ {coin} 盈利，连亏计数清零（此前 {prev_consec} 次）",
            {"币种": coin, "清零前连亏": f"{prev_consec}次", "原因": reason},
        )
    return state["total_wins"], 0


def _on_loss_trade(state, coin: str, reason: str):
    """统一的亏损交易处理：连亏计数递增、告警、触发冷却（≥6次则48h暂停）。
    返回：(consecutive_losses, triggered_cooldown)
    """
    consec = state.get("consecutive_losses", 0) + 1
    state["consecutive_losses"] = consec
    threshold = get_config_int("V15_MAX_CONSECUTIVE_LOSSES", 6)

    # 连亏告警（warning 或 critical）
    if consec >= 3:
        details = {
            "币种": coin,
            "连续亏损": f"{consec}/{threshold}次",
            "原因": reason,
            "日盈亏": f"{state.get('daily_pnl', 0.0):.2f} USDT",
        }
        alert = _get_feishu_alert()
        if alert is not None:
            try:
                alert.notify_consecutive_losses(V15_SYSTEM_NAME, coin, consec, threshold)
            except Exception as e:
                _log(f"[飞书告警] 连亏通知失败: {e}")
        if consec >= threshold:
            _feishu_alert_v15(
                "trading",
                "critical",
                f"🔴 {coin} 连续亏损 {consec}/{threshold} 次，达到阈值！",
                details,
            )
        else:
            _feishu_alert_v15(
                "trading",
                "warning",
                f"⚠️ {coin} 连续亏损 {consec}/{threshold} 次，接近阈值",
                details,
            )
    else:
        # 连亏计数变化（1~2 次）→ info 通知，低噪音但保留计数可观测性
        _feishu_alert_v15(
            "trading",
            "info",
            f"{coin} 亏损，连亏计数 {consec}/{threshold}",
            {
                "币种": coin,
                "连续亏损": f"{consec}/{threshold}次",
                "原因": reason,
                "日盈亏": f"{state.get('daily_pnl', 0.0):.2f} USDT",
            },
        )

    # 达到阈值 → 进入冷却（只在首次触发时进入，避免重复告警）
    triggered_cooldown = False
    if consec >= threshold and not state.get("cooldown_until"):
        enter_cooldown(state, reason=f"连续{consec}次亏损达到阈值{threshold}笔")
        triggered_cooldown = True

    # 连亏触发资金优化（原有逻辑，保留）
    if consec >= MAX_CONSECUTIVE_LOSSES_REBUILD:
        trigger_capital_rebuild(state, reason=f"连续{consec}次亏损")

    return consec, triggered_cooldown


def get_v15_decision(coin):
    """获取单个币种的V15经典马丁策略决策（含多空方向控制）"""
    try:
        from v15_signal import v15_decision

        # 获取方向控制上下文
        direction_ctx = None
        if V15_ALLOW_SHORT:
            direction_ctx = _get_direction_ctx(coin)

        # 美股个股永续在 OKX 无现货，用 swap 合约拉 K 线
        from symbol_mapper import AssetCategory

        inst = to_swap(coin) if get_category(coin) == AssetCategory.STOCK else to_spot(coin)
        result = v15_decision(inst, direction_ctx=direction_ctx)
        if direction_ctx:
            result["direction_ctx"] = direction_ctx
        return result
    except Exception as e:
        _log(f"[{coin}] 决策失败: {e}")
        return {"action": "WAIT", "confidence": 0, "reasons": [str(e)]}


def _is_crypto_asset(coin):
    """判断币种是否为加密资产（基于V15_ASSET_TYPES配置）

    加密资产 → BTC风向标智能模式（§16）
    非加密资产（如美股）→ 旧版MA200止损+DirectionGate
    """
    asset_types_str = str(get_config("V15_ASSET_TYPES", ""))
    if not asset_types_str:
        # 配置为空时默认全部为加密资产（向后兼容）
        return True
    for entry in asset_types_str.split(","):
        entry = entry.strip()
        if ":" in entry:
            symbol, asset_type = entry.split(":", 1)
            if symbol.strip().upper() == coin.upper():
                return asset_type.strip().lower() == "crypto"
    # 未在配置中找到的币种，默认为非加密资产（安全默认）
    return False


def _get_direction_ctx(coin):
    """获取币种的多空方向控制上下文（含BTC风向标机制 + Phase A 连续3日确认 + Phase2力学化）

    双模式方向控制：
    - 加密资产：BTC风向标智能模式（§16）
      BTC用自身MA128+DirectionGate，非BTC加密币用BTC风向标3日确认+short_only
    - 非加密资产（如美股）：旧版DirectionGate（日/周MA200三状态模型）
    """
    # 非加密资产 → 旧版DirectionGate逻辑
    if not _is_crypto_asset(coin):
        try:
            from direction_gate import DirectionGate
            from strategy_params import calc_daily_ma128, get_coin_strategy_params

            params = get_coin_strategy_params(coin, "LONG")
            if "error" in params:
                return {"short_enabled": False, "long_enabled": True, "regime": "unknown"}

            klines_1d = params.get("klines_1d", [])
            daily_ma128 = calc_daily_ma128(klines_1d)
            recent_closes = [float(k["c"]) for k in klines_1d[-5:] if "c" in k]

            sl = params["stop_loss"]
            gate = DirectionGate(allow_short=V15_ALLOW_SHORT)
            result = gate.evaluate(
                current_price=params["current_price"],
                daily_ma128=daily_ma128,
                weekly_ma200=sl.get("weekly_ma200"),
                recent_daily_closes=recent_closes,
                btc_short_enabled=V15_ALLOW_SHORT,
            )
            ctx = result.to_dict()
            ctx["btc_short_enabled"] = V15_ALLOW_SHORT
            ctx["btc_confirmed_regime"] = result.regime.value
            ctx["regime_in_cooldown"] = False
            ctx["use_btc_windvane"] = False
            _log(
                f"[{coin}] 非加密资产模式: regime={result.regime.value}, 做多={result.long_enabled}, 做空={result.short_enabled}"
            )
            ctx["short_enabled"] = False  # 选项3硬闸（用户确认 2026-08-16）：保持做空关闭
            return ctx
        except Exception as e:
            _log(f"[{coin}] 方向控制评估失败(非加密): {e}, 默认只做多")
            return {"short_enabled": False, "long_enabled": True, "regime": "error"}

    # 加密资产 → BTC风向标智能模式（§16）
    try:
        from direction_gate import DirectionGate, VelocityIntegrator
        from regime_manager import RegimeManager
        from strategy_params import calc_daily_ma128, get_coin_strategy_params

        # Phase A: 加载 RegimeManager 状态 + (Phase2) VelocityIntegrator 状态
        rm = RegimeManager(confirm_days=3, initial_regime="LONG_ONLY")
        btc_vi = None  # Phase2: BTC风向标专用速度积分器
        state_blob = None
        try:
            if REGIME_STATE_FILE.exists():
                with open(REGIME_STATE_FILE) as f:
                    state_blob = json.load(f)
                    rm.load_state(state_blob)
                # Phase2: 从同一 state 文件加载 vi state
                if V15_USE_MECHANISTIC_DIRECTION_GATE:
                    vi_saved = (
                        state_blob.get("velocity_integrator_state")
                        if isinstance(state_blob, dict)
                        else None
                    )
                    if vi_saved:
                        btc_vi = VelocityIntegrator.load_state(vi_saved)
                    else:
                        btc_vi = VelocityIntegrator()
        except Exception:
            pass  # 文件不存在或损坏，用默认值
        if V15_USE_MECHANISTIC_DIRECTION_GATE and btc_vi is None:
            btc_vi = VelocityIntegrator()

        # 先获取BTC的方向控制结果作为风向标
        btc_short_enabled = False
        btc_confirmed_regime = "LONG_PREFERRED"
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if V15_ALLOW_SHORT:
            try:
                btc_params = get_coin_strategy_params("BTC", "LONG")
                if "error" not in btc_params:
                    btc_klines_1d = btc_params.get("klines_1d", [])
                    btc_daily_ma128 = calc_daily_ma128(btc_klines_1d)
                    if btc_daily_ma128 is not None:
                        btc_recent_closes = [float(k["c"]) for k in btc_klines_1d[-5:] if "c" in k]
                        # Phase3: swing 检测需要更长的序列（30条日线≈足够 3-6 个 swing 点）
                        btc_closes_30 = [float(k["c"]) for k in btc_klines_1d[-30:] if "c" in k]
                        swing_for_evaluate = btc_closes_30 if V15_USE_SWING_POTENTIAL else None

                        # Phase2: BTC风向标启用力学化
                        btc_gate = DirectionGate(
                            allow_short=True,
                            use_mechanistic=bool(V15_USE_MECHANISTIC_DIRECTION_GATE),
                        )
                        btc_result = btc_gate.evaluate(
                            current_price=btc_params["current_price"],
                            daily_ma128=btc_daily_ma128,
                            weekly_ma200=btc_params["stop_loss"].get("weekly_ma200"),
                            recent_daily_closes=btc_recent_closes,
                            btc_short_enabled=True,  # 自举：BTC风向标先允许，RM确认后再覆盖
                            velocity_integrator=(
                                btc_vi if V15_USE_MECHANISTIC_DIRECTION_GATE else None
                            ),
                            recent_closes_for_swing=swing_for_evaluate,  # Phase3: swing 势场
                            swing_weight=0.5,
                        )
                        # Phase A: 通过 RegimeManager 做确认 + sticky
                        # Phase2: 传 mechanistic_ctx → 动态 1/3/5 天减速检测
                        raw_regime = btc_result.regime.value
                        mechanistic_ctx = None
                        diag = btc_result.mechanistic_diag
                        if V15_USE_MECHANISTIC_DIRECTION_GATE and diag:
                            mechanistic_ctx = {
                                "a": float(diag.get("acceleration", 0.0) or 0.0),
                                "v": float(diag.get("velocity", 0.0) or 0.0),
                                "threshold": float(diag.get("threshold", 0.02) or 0.02),
                            }
                        confirmed_regime = rm.update(
                            raw_regime,
                            date_str=today,
                            mechanistic_ctx=mechanistic_ctx,
                        )
                        btc_confirmed_regime = confirmed_regime
                        btc_short_enabled = confirmed_regime in ("SHORT_ALLOWED",)
                        extra_log = ""
                        if mechanistic_ctx and rm.last_zone:
                            extra_log = (
                                f" [mechanistic zone={rm.last_zone},"
                                f" v={mechanistic_ctx['v']:+.4f}, a={mechanistic_ctx['a']:+.4f}]"
                            )
                        if btc_short_enabled != btc_result.short_enabled or extra_log:
                            _log(
                                f"[PhaseA] BTC形态确认: raw={raw_regime} →"
                                f" confirmed={confirmed_regime} (sticky){extra_log}"
                            )
            except Exception as e:
                _log(f"[BTC风向标] 获取失败: {e}")

        # Phase A: 保存 RegimeManager 状态 + (Phase2) vi state
        try:
            save_blob = rm.save_state()
            if V15_USE_MECHANISTIC_DIRECTION_GATE and btc_vi is not None:
                save_blob["velocity_integrator_state"] = btc_vi.save_state()
            with open(REGIME_STATE_FILE, "w") as f:
                json.dump(save_blob, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

        # Phase A+: 形态切换冷却期检查（切换后2天内不开新仓）
        regime_cooldown_days = 2  # 12根4H bar ≈ 2天
        in_cooldown = rm.is_in_cooldown(regime_cooldown_days, today_str=today)
        if in_cooldown:
            _log(f"[PhaseA+] 形态切换冷却中（距上次切换<{regime_cooldown_days}天），暂停开新仓")

        # 获取当前币种的方向控制（BTC风向标已对闸门位做过滤）
        # BTC风向标智能模式（§16）：BTC用自身MA128+DirectionGate，非BTC加密币用BTC风向标3日确认+short_only
        params = get_coin_strategy_params(coin, "LONG")
        if "error" in params:
            return {"short_enabled": False, "long_enabled": True, "regime": "unknown"}

        # 存量bug修复（用户批准 2026-08-16 选项3）：此3行原误缩进在上方 return
        # 之后成为死代码，daily_ma128/recent_closes 从未赋值 → UnboundLocalError
        # → 方向控制永远降级"只做多"，BTC风向标从未真正生效
        klines_1d = params.get("klines_1d", [])
        daily_ma128 = calc_daily_ma128(klines_1d)
        recent_closes = [float(k["c"]) for k in klines_1d[-5:] if "c" in k]

        sl = params["stop_loss"]
        gate = DirectionGate(allow_short=True)
        result = gate.evaluate(
            current_price=params["current_price"],
            daily_ma128=daily_ma128,
            weekly_ma200=sl.get("weekly_ma200"),
            recent_daily_closes=recent_closes,
            btc_short_enabled=btc_short_enabled,
        )
        ctx = result.to_dict()
        ctx["btc_short_enabled"] = btc_short_enabled
        ctx["btc_confirmed_regime"] = btc_confirmed_regime
        ctx["regime_in_cooldown"] = in_cooldown
        ctx["use_btc_windvane"] = False

        # Phase 4: TimingGate 波浪+斐波那契时机软调控
        # - gate_result 作为方向先验 → TimingGate 方向匹配评分 & 三浪结构 & fib回撤
        # - timing_score → timing_mult = score^V15_TIMING_SIZE_POWER 决定仓位缩放（核心软调控）
        # - soft_mode=True(推荐/BO最优): 不改变 long_enabled 闸门位，只靠 timing_mult 非线性缩仓位
        #   （避免硬门禁丢失交易机会，与回测完全同构）
        # - soft_mode=False(旧模式): long_timing_ok AND DirectionGate，强门禁+线性打折
        if V15_USE_TIMING_GATE:
            try:
                from timing_gate import TimingGate

                # TimingGate 需要更长日线序列（至少 30 条，优先 60 条）用于 swing 检测
                coin_recent_daily = [float(k["c"]) for k in klines_1d[-60:] if "c" in k]
                # 小时级（4H）收盘价序列，用于 swing_fusion_mode="or" 的日线/小时级融合
                coin_recent_4h = [
                    float(k["c"]) for k in params.get("klines_4h", [])[-60:] if "c" in k
                ]
                if len(coin_recent_daily) >= 20:
                    tg = TimingGate(
                        swing_window=V15_TIMING_SWING_WINDOW,
                        strict=V15_TIMING_STRICT,
                        threshold=V15_TIMING_THRESHOLD,
                        fib_retrace_lo=V15_TIMING_FIB_RETRACE_LO,
                        fib_retrace_hi=V15_TIMING_FIB_RETRACE_HI,
                        fib_ext_ratio=V15_TIMING_FIB_EXT_RATIO,
                        lenient_unclear=V15_TIMING_LENIENT_UNCLEAR,
                        strict_unclear_score=V15_TIMING_STRICT_UNCLEAR_SCORE,
                        retrace_mu=V15_TIMING_RETRACE_MU,
                        retrace_sigma=V15_TIMING_RETRACE_SIGMA,
                        unclear_retrace_ext=V15_TIMING_UNCLEAR_RETRACE_EXT,
                        swing_fusion_mode=V15_TIMING_SWING_FUSION_MODE,
                        intraday_swing_window=V15_TIMING_INTRADAY_SWING_WINDOW,
                    )
                    # 日线序列 + 小时级序列（用于 OR/AND 融合），与回测 L1747-L1755 参数同构
                    intraday_arg = coin_recent_4h if len(coin_recent_4h) >= 15 else None
                    tres = tg.evaluate(
                        result,
                        coin_recent_daily,
                        price_now=params["current_price"],
                        intraday_closes=intraday_arg,
                    )
                    if V15_TIMING_SOFT_MODE:
                        # ── 软调控模式（BO最优，与回测一致）──
                        # 保持 DirectionGate 的 long/short 闸门位不变，不在此处硬阻断
                        # 只把 timing_score 透传给 execute_open_position，用 score^power 非线性缩仓位
                        # （score极低时，mult < V15_TIMING_SKIP_MULT 由 execute_open_position 层跳过）
                        ctx.setdefault("timing_long_ok", bool(tres.long_timing_ok))
                        ctx.setdefault("timing_short_ok", bool(tres.short_timing_ok))
                    else:
                        # ── 硬门禁兼容模式（旧行为，双重惩罚）──
                        ctx["long_enabled"] = (
                            bool(ctx.get("long_enabled", True)) and tres.long_timing_ok
                        )
                        ctx["short_enabled"] = (
                            bool(ctx.get("short_enabled", False)) and tres.short_timing_ok
                        )
                    # 基础评分（线性，幂次在仓位层 compute_timing_mult 处统一应用）
                    ctx["timing_score"] = float(max(0.0, min(1.0, tres.timing_score)))

                    # ── Phase D: G-D3 放宽时机评分（AI 仅可"放宽基线"；收紧不允许） ──
                    _pd_gw2 = _get_phase_d_gateway()
                    if _pd_gw2 is not None:
                        try:
                            # 用 PatchTST 启发式 dd24h 估计作为"未来高波动 → 放宽入场评分"的信号
                            _pd_klines_1h = [
                                (
                                    float(k["c"])
                                    if isinstance(k, dict) and "c" in k
                                    else (
                                        float(k[4])
                                        if isinstance(k, (list, tuple)) and len(k) >= 5
                                        else None
                                    )
                                )
                                for k in params.get("klines_1h", [])
                            ]
                            _pd_klines_1h = [v for v in _pd_klines_1h if v is not None]
                            _pd_dd24h = _phase_d_heuristic_dd24h(_pd_klines_1h)
                            _pd_old_score = ctx["timing_score"]
                            _pd_regime = str(tres.structure.kind if tres.structure else "UNCLEAR")
                            # 注意：此阶段 _phase_d_p_bust 尚未计算（在开仓阶段 L1494 才赋值），
                            # 用 None 让 "or 0.0" 回退为 0.0，避免 NameError
                            _pd_ctx3 = {
                                "p_bust": locals().get("_phase_d_p_bust") or 0.0,
                                "p_dd": _pd_dd24h,
                                "klines_4h": params.get("klines_4h"),
                                "klines_1h": params.get("klines_1h"),
                                "timing_score": _pd_old_score,
                            }
                            _new_score, _new_power = _pd_gw2.apply_timing_relaxation(
                                coin, _pd_old_score, V15_TIMING_SIZE_POWER, _pd_regime, ctx=_pd_ctx3
                            )
                            if V15_AI_SHADOW:
                                if abs(_new_score - _pd_old_score) > 1e-6:
                                    _log(
                                        f"[Phase-D-SHADOW][{coin}] G-D3 timing_score {_pd_old_score:.3f}→{_new_score:.3f} power {V15_TIMING_SIZE_POWER:.2f}→{_new_power:.2f} (dd24h={_pd_dd24h:.3f} regime={_pd_regime}) 未生效"
                                    )
                            else:
                                ctx["timing_score"] = _new_score
                                if abs(_new_score - _pd_old_score) > 1e-6:
                                    _log(
                                        f"[Phase-D][{coin}] G-D3 放宽时机评分: {_pd_old_score:.3f}→{_new_score:.3f} power {V15_TIMING_SIZE_POWER:.2f}→{_new_power:.2f} (dd24h={_pd_dd24h:.3f} regime={_pd_regime})"
                                    )
                        except Exception as _pd_e2:
                            _log(f"[Phase-D][{coin}] G-D3 评分放宽异常(降级原评分): {_pd_e2}")

                    ctx["timing_zone"] = tres.fib_zone
                    ctx["timing_structure"] = tres.structure.kind if tres.structure else "UNCLEAR"
                    ctx["timing_reason"] = tres.reason
                    # breakdown 透传到 dashboard
                    ctx["timing_breakdown"] = (
                        dataclasses.asdict(tres.score_breakdown) if tres.score_breakdown else {}
                    )
                    # 透传 diagnostic（整包）
                    ctx["timing_diag"] = tres.to_diagnostic()
                    # 软调控 meta：执行层不必重复算，直接在这里给出 timing_mult（score^power）
                    _raw = max(0.0, min(1.0, ctx["timing_score"]))
                    timing_mult = (
                        (_raw ** float(V15_TIMING_SIZE_POWER))
                        if V15_TIMING_SIZE_POWER > 0 and _raw > 0
                        else 0.0
                    )
                    ctx["timing_mult"] = float(timing_mult)
                    ctx["timing_size_power"] = float(V15_TIMING_SIZE_POWER)
                    ctx["timing_soft_mode"] = bool(V15_TIMING_SOFT_MODE)
                    ctx["timing_skip_mult"] = float(V15_TIMING_SKIP_MULT)
                else:
                    ctx["timing_score"] = 1.0  # 日线太少，降级：不调控
                    ctx["timing_mult"] = 1.0
                    ctx["timing_size_power"] = float(V15_TIMING_SIZE_POWER)
                    ctx["timing_zone"] = "NONE"
                    ctx["timing_structure"] = "UNCLEAR"
                    ctx["timing_reason"] = "日线样本不足(<20)，跳过时机评估"
                    ctx["timing_soft_mode"] = bool(V15_TIMING_SOFT_MODE)
                    ctx["timing_skip_mult"] = float(V15_TIMING_SKIP_MULT)
            except Exception as e:
                _log(f"[{coin}] TimingGate 时机评估失败(降级放行): {e}")
                # 失败降级：放行（timing_score=1.0）保持原 ctx 不变，避免影响生产
                ctx.setdefault("timing_score", 1.0)
                ctx.setdefault("timing_mult", 1.0)
        else:
            ctx.setdefault("timing_score", 1.0)  # 关闭时 1.0 表示不调控
            ctx.setdefault("timing_mult", 1.0)

        # Phase2: 将BTC力学诊断透传到返回值，方便监控页面展示
        if V15_USE_MECHANISTIC_DIRECTION_GATE and btc_vi is not None:
            ctx["btc_mechanistic"] = {
                "velocity": btc_vi.velocity,
                "step_count": btc_vi.step_count,
                "last_zone": rm.last_zone,
            }

        # ── BTC风向标智能模式：非BTC加密币种覆盖方向控制（§16）──
        # 非BTC加密币种：使用BTC风向标3日确认 + short_only模式
        # 覆盖DirectionGate的结果，由BTC风向标状态决定多空方向
        if coin.upper() != "BTC" and _is_crypto_asset(coin):
            if btc_confirmed_regime == "SHORT_ALLOWED":
                ctx["short_enabled"] = True
                ctx["long_enabled"] = False  # short_only：SHORT_ALLOWED时只做空不做多
                ctx["regime"] = "SHORT_ALLOWED"
                ctx["use_btc_windvane"] = True
            elif btc_confirmed_regime == "LONG_ONLY_FORCE":
                ctx["short_enabled"] = False
                ctx["long_enabled"] = True  # 强制做多
                ctx["regime"] = "LONG_ONLY_FORCE"
                ctx["use_btc_windvane"] = True
            else:
                # LONG_PREFERRED：默认只做多
                ctx["short_enabled"] = False
                ctx["long_enabled"] = True
                ctx["regime"] = "LONG_PREFERRED"
                ctx["use_btc_windvane"] = True
            _log(
                f"[{coin}] BTC风向标模式: regime={btc_confirmed_regime}, 做多={ctx['long_enabled']}, 做空={ctx['short_enabled']}"
            )
        else:
            ctx["use_btc_windvane"] = False

        # 选项3硬闸（用户确认 2026-08-16）：保持做空关闭。
        # 风向标正常评估并影响做多质量（熊市形态→山寨观望 long_enabled=False），
        # 但 short_enabled 恒为 False → v15_signal 跳过全部 OPEN_BEAR 分支。
        # 未来恢复做空：删除此行并重新走提案审批。
        ctx["short_enabled"] = False

        return ctx
    except Exception as e:
        _log(f"[{coin}] 方向控制评估失败: {e}, 默认只做多")
        return {"short_enabled": False, "long_enabled": True, "regime": "error"}


# ── Phase B+: 子形态参数微调倍数表 ──────────────────────────────────────
# 宏观(BULL/BEAR) × 微观(Elder-ray 子形态) → tp_mult / holding_mult
# 设计原则：小幅微调(±15~20%)，不做整组参数硬覆盖，避免 Phase B 退化
# - STRONG: 趋势强劲 → 放宽TP+延长持仓，让利润跑
# - WEAK:   动能衰竭/逆转 → 收紧TP+缩短持仓，快速离场
# - NORMAL: 基准
_SUBREGIME_MULTS = {
    "BULL_STRONG": {"tp_mult": 1.10, "holding_mult": 1.20},
    "BULL_WEAK": {"tp_mult": 0.85, "holding_mult": 0.70},
    "BULL_NORMAL": {"tp_mult": 1.00, "holding_mult": 1.00},
    "BEAR_STRONG": {"tp_mult": 1.10, "holding_mult": 1.20},
    "BEAR_WEAK": {"tp_mult": 0.85, "holding_mult": 0.70},
    "BEAR_NORMAL": {"tp_mult": 1.00, "holding_mult": 1.00},
}


def _compute_subregime_live(elder_ray: dict, btc_short_enabled: bool):
    """实盘子形态计算（基于当前 Elder-ray 方向 + 宏观 BTC 形态）

    实盘不依赖历史序列平滑，直接用当前 Elder-ray 方向判定子形态。
    Elder-ray 本身已基于日线 EMA13 斜率 + Bull/Bear Power 计算，具备一定稳定性；
    宏观 BTC MA128 已经过 3 日确认 + sticky，切换频率低。

    Args:
        elder_ray: strategy_params.calc_elder_ray() 返回的 dict（含 direction 字段）
        btc_short_enabled: 宏观 BTC 做空闸门是否打开（True=BEAR 态）

    Returns:
        (subregime_label, tp_mult, holding_mult)
    """
    if elder_ray is None or not isinstance(elder_ray, dict):
        return ("NORMAL", 1.0, 1.0)

    d = elder_ray.get("direction", "SIDEWAYS")
    macro = "BEAR" if btc_short_enabled else "BULL"

    if macro == "BEAR":
        if d in ("STRONG_BEAR", "BEAR_TREND"):
            sub = "BEAR_STRONG"
        elif d == "BEAR_REVERSAL":
            sub = "BEAR_WEAK"
        else:
            sub = "BEAR_NORMAL"
    else:
        if d in ("STRONG_BULL", "BULL_TREND"):
            sub = "BULL_STRONG"
        elif d == "BULL_REVERSAL":
            sub = "BULL_WEAK"
        else:
            sub = "BULL_NORMAL"

    mults = _SUBREGIME_MULTS.get(sub, {"tp_mult": 1.0, "holding_mult": 1.0})
    return (sub, mults["tp_mult"], mults["holding_mult"])


# ── Phase C: 易经推理桥接（懒加载，首次使用时初始化）──────────────────────
_yiji_bridge = None
_yiji_bridge_initialized = False


def _get_yiji_bridge():
    """懒加载 YijingBridge（避免模块加载时初始化失败影响整体）"""
    global _yiji_bridge, _yiji_bridge_initialized
    if not _yiji_bridge_initialized:
        _yiji_bridge_initialized = True
        try:
            from yijing_bridge import YijingBridge

            _yiji_bridge = YijingBridge()
            if not _yiji_bridge.available:
                _log("Phase C: 易经桥接不可用（YijingEngine 加载失败），降级为仅子形态")
                _yiji_bridge = None
        except Exception as e:
            _log(f"Phase C: 易经桥接初始化失败: {e}，降级为仅子形态")
            _yiji_bridge = None
    return _yiji_bridge


def check_capital():
    """检查资金是否允许开新仓"""
    try:
        from capital_manager import calculate_capital_allocation

        alloc = calculate_capital_allocation()
        return alloc["recommendations"]["allow_open_new_position"], alloc
    except Exception as e:
        _log(f"资金检查失败: {e}")
        return False, {}


def _sl_display(sl_type, sl_price) -> str:
    """止损展示口径：非BTC加密币种 sl_price=None 是设计（由 BTC 风向标状态平仓），
    日志不能写成“仅止盈”，否则会被误读成完全没有风控。"""
    if sl_price:
        try:
            return f"${float(sl_price):.4f}"
        except (TypeError, ValueError):
            return str(sl_price)
    if str(sl_type or "").startswith("BTC_WINDVANE"):
        return "无(BTC风向标控盘)"
    return "无"


def _open_fill_summary(
    *,
    coin,
    resp,
    direction,
    sz,
    price,
    notional_usd,
    margin_usd,
    tp_pct,
    sl_type,
    sl_price,
    leverage,
) -> str:
    """开仓成交日志：必须带 ord_id/数量/名义/保证金/杠杆/TP/SL 证据字段。

    旧实现打印 ``r.get('data', {})``，而 place_order 从不返回 data 字段 →
    日志长期是 ``开仓成功: {}``，事后无法核对成交价与仓位规模。
    """
    oid = resp.get("ord_id") or "?"
    sl_txt = _sl_display(sl_type, sl_price)
    return (
        f"[{coin}] 开仓成功 ord_id={oid} {direction} sz={sz}张 成交参考价={price:.6g} "
        f"名义=${notional_usd:.2f} 保证金=${margin_usd:.2f} 杠杆={leverage}x "
        f"TP={tp_pct * 100:.2f}% SL={sl_type}@{sl_txt}"
    )


# ── 入场闸门辅助（2026-12-30）────────────────────────────────────────────
# 结构信号层：Fib 黄金区/浅区 + 布林等「多重确认」的 Tier1-4，允许 60 的较低门槛；
# 单指标层 Tier5-16 默认 72，但白名单 V15_SINGLE_TIER_ALLOW 内的层回到 60；
# tier=None 来自 IN_ZONE 震荡区均值回归，按用户口径维持 60。
_STRUCTURE_TIERS = frozenset({1, 2, 3, 4})


def _entry_conf_threshold(decision) -> int:
    """按信号层级返回最低置信度门槛。

    - Tier1-4（结构信号）与 tier=None（IN_ZONE 震荡区均值回归）：60
    - V15_SINGLE_TIER_ALLOW 白名单内的单指标层：60（回测选定的正/中性边际层）
    - 其余单指标层（Tier5-16）：72 —— 实盘 53% 的信号都是这一档，必须收紧
    """
    tier = decision.get("tier") if isinstance(decision, dict) else None
    try:
        tier = int(tier) if tier is not None else None
    except (TypeError, ValueError):
        tier = None
    if tier is None or tier in _STRUCTURE_TIERS or tier in V15_SINGLE_TIER_ALLOW:
        return V15_MIN_CONF_STRUCTURE
    return V15_MIN_CONF_SINGLE


def _entry_gate(state, coin, decision):
    """统一入场闸门：置信度分级门槛 → 信号新鲜度 → 重入冷却 → 急跌过滤。

    Returns:
        (allowed: bool, reason: str)
    """
    conf = decision.get("confidence", 0) or 0
    need = _entry_conf_threshold(decision)
    if conf < need:
        return False, f"置信度不足(conf={conf}<{need}, tier={decision.get('tier')})"

    # ① 信号新鲜度：同一根 4H K 线只开一次，避免每小时轮询在同一根未走完的K上重复入场
    bar_ts = decision.get("bar_ts")
    mark = (state.get("entry_marks") or {}).get(coin) or {}
    if bar_ts and mark.get("bar_ts") == bar_ts:
        return False, f"同一4H K线已开过仓(bar_ts={bar_ts})，等下一根"

    # ② 重入冷却：平仓后 N 小时内不再开同币，避免来回交手续费
    exit_ts = (state.get("exit_marks") or {}).get(coin)
    if exit_ts:
        since_hours = (time.time() - float(exit_ts)) / 3600.0
        if since_hours < V15_REENTRY_COOLDOWN_HOURS:
            return False, f"平仓冷却中({since_hours:.2f}h<{V15_REENTRY_COOLDOWN_HOURS:g}h)"

    # ③ 急跌过滤：不接飞刀（单根跌幅超 N×ATR，或 24h 跌幅超阈值）
    chg_1bar = decision.get("chg_1bar")
    atr_pct = decision.get("atr_pct")
    if chg_1bar is not None and atr_pct and chg_1bar <= -V15_DROP_FILTER_ATR_MULT * atr_pct:
        return False, (
            f"急跌过滤(单根{chg_1bar:.2f}% ≤ -{V15_DROP_FILTER_ATR_MULT:g}×ATR{atr_pct:.2f}%)"
        )
    chg_24h = decision.get("chg_24h")
    if chg_24h is not None and chg_24h <= -V15_DROP_FILTER_24H_PCT:
        return False, f"急跌过滤(24h {chg_24h:.2f}% ≤ -{V15_DROP_FILTER_24H_PCT:g}%)"

    return True, "ok"


def _mark_entry(state, coin, decision):
    """记录开仓所在的 K 线时间戳（同K防重复开仓），并清除该币的平仓冷却标记。"""
    bar_ts = decision.get("bar_ts") if isinstance(decision, dict) else None
    if bar_ts:
        state.setdefault("entry_marks", {})[coin] = {"bar_ts": bar_ts, "ts": int(time.time())}
    marks = state.get("exit_marks")
    if marks:
        marks.pop(coin, None)


def _mark_exit(state, coin):
    """记录平仓时刻，供重入冷却判定。"""
    state.setdefault("exit_marks", {})[coin] = int(time.time())


def _position_leverage(pos: dict | None) -> float:
    """读取仓位记录中的实际杠杆；历史仓位缺字段时回退全局配置。"""
    try:
        lev = float((pos or {}).get("leverage") or LEVERAGE)
        return lev if lev > 0 else float(LEVERAGE)
    except (TypeError, ValueError):
        return float(LEVERAGE)


def _resolve_effective_leverage(
    client: Any, inst_id: str, pos_side: str, desired_leverage: float | None = None
) -> float:
    """下单前同步杠杆并以交易所实际杠杆作为名义规模换算口径。

    ``set_leverage`` 在 long_short_mode 下必须带 ``posSide``；某些代币化股票
    最高仅 3x，配置的 5x 会被拒。此时不能继续按 5x 估算保证金，否则会低估
    1.67 倍并诱发 51008。查询失败时 FAIL-OPEN 回退配置杠杆。
    """
    desired = float(desired_leverage or LEVERAGE)
    side = pos_side if pos_side in ("long", "short") else None
    try:
        if hasattr(client, "set_leverage"):
            client.set_leverage(
                inst_id,
                leverage=desired,
                mgn_mode="isolated",
                pos_side=side,
            )
    except Exception as e:  # noqa: BLE001 - 杠杆同步失败不应阻断查询/下单
        _log(f"[{inst_id}] set_leverage({desired:g}x,{side}) 异常: {e}")

    try:
        if hasattr(client, "get_leverage_info"):
            info = client.get_leverage_info(inst_id, "isolated")
            rows = (info or {}).get("rows") or []
            row = next((r for r in rows if r.get("posSide") == side), None)
            if row is None and rows:
                row = rows[0]
            actual = float((row or {}).get("lever") or 0)
            if actual > 0:
                if abs(actual - desired) > 0.01:
                    _log(
                        f"[{inst_id}] 交易所实际杠杆={actual:g}x "
                        f"(策略目标={desired:g}x)，下单名义按 {actual:g}x 换算"
                    )
                return actual
    except Exception as e:  # noqa: BLE001 - 查询失败时回退本地口径
        _log(f"[{inst_id}] 查询实际杠杆失败，回退 {desired:g}x: {e}")

    return desired


def _available_margin(client: Any) -> float | None:
    """读取账户级可用保证金；查询/解析失败返回 None（调用方 FAIL-OPEN）。"""
    try:
        bal = client.get_balance()
    except Exception as e:  # noqa: BLE001
        _log(f"[资金预检] get_balance 异常，跳过预检: {e}")
        return None
    if not isinstance(bal, dict):
        return None
    raw = bal.get("avail_eq")
    if raw is None:
        raw = bal.get("avail_balance")
    try:
        value = float(raw)
        return value if value >= 0 else 0.0
    except (TypeError, ValueError):
        return None


def _total_layer_budget(alloc: dict) -> float:
    """alloc 中首单 + 全部加仓层的保证金预算合计。"""
    total = 0.0
    for key in ("base_usd", "addon1_usd", "addon2_usd", "addon3_usd", "addon4_usd"):
        try:
            total += max(0.0, float(alloc.get(key) or 0.0))
        except (TypeError, ValueError):
            continue
    return total


def _grid_budget_scale(pos: dict) -> float:
    """网格预算缩放：v2 envelope 已含信号强度，只保留风险降级；v1 沿用 vol_mult。"""
    release_mult = 1.0
    try:
        release_mult = max(0.0, min(1.0, float(pos.get("release_size_mult", 1.0) or 1.0)))
    except (TypeError, ValueError):
        release_mult = 1.0
    if pos.get("budget_schema") == MARGIN_ENVELOPE_SCHEMA:
        try:
            base_scale = max(0.0, float(pos.get("risk_mult", 1.0) or 1.0))
        except (TypeError, ValueError):
            base_scale = 1.0
    else:
        try:
            base_scale = max(0.0, float(pos.get("vol_mult", 1.0) or 1.0))
        except (TypeError, ValueError):
            base_scale = 1.0
    return base_scale * release_mult


def _margin_precheck_or_block(
    client: Any, coin: str, required_margin: float
) -> tuple[bool, str | None]:
    """下单前检查账户可用保证金是否覆盖首单+整组网格冻结（含缓冲）。"""
    available = _available_margin(client)
    if available is None:
        return True, None
    buffer_mult = max(1.0, float(V15_PRETRADE_MARGIN_BUFFER or 1.0))
    required = max(0.0, float(required_margin)) * buffer_mult
    if available + 1e-9 < required:
        msg = (
            f"blocked_insufficient_margin: 可用 ${available:.2f} < "
            f"满档所需 ${required:.2f}（含 {buffer_mult:.2f}x 缓冲）"
        )
        _log(f"[{coin}] 入场前资金预检拒绝: {msg}")
        return False, msg
    return True, None


def execute_open_position(client, coin, decision, state):
    """执行开仓 - 支持多空方向"""
    inst_id = to_swap(coin)
    conf = decision.get("confidence", 0)
    action = decision.get("action", "WAIT")

    # 判断多空方向
    is_short = action == "OPEN_BEAR"
    direction = "SHORT" if is_short else "LONG"

    _allowed_entry, _entry_reason = _entry_gate(state, coin, decision)
    if not _allowed_entry:
        _log(f"[{coin}] 入场闸门拒绝: {_entry_reason}")
        return False

    # ── Phase D: G-D1 跳过开仓闸门（铁律：默认关闭时整段跳过） ──
    # 这里必须保证 V15_AI_ENABLED=False 时，以下代码无任何副作用（状态文件不创建、变量值不变异）
    # V15_AI_SHADOW=True 时：只记录决策日志不实际跳过，便于上线前后对比 AI 判断
    _phase_d_gw = _get_phase_d_gateway()
    _phase_d_p_bust = None
    _phase_d_effective_max_addons = None
    if _phase_d_gw is not None:
        try:
            # 预取 dynamic params 里的 klines_4h / elder_ray 用于构造预估（不影响后续 params 取数）
            _pd_params = _get_dynamic_params(client, coin, direction)
            _phase_d_p_bust = _phase_d_heuristic_p_bust(
                _pd_params.get("klines_4h"), _pd_params, direction
            )
            _pd_dd24h = _phase_d_heuristic_dd24h(
                [
                    (
                        float(k["c"])
                        if isinstance(k, dict) and "c" in k
                        else (float(k[4]) if isinstance(k, (list, tuple)) and len(k) >= 5 else None)
                    )
                    for k in _pd_params.get("klines_1h", [])
                ]
            )
            # ctx dict 携带 heuristic 预估 + 原始特征（真实模型推理用；无权重时 gateway 走 heuristic）
            _pd_ctx = {
                "p_bust": _phase_d_p_bust,
                "p_dd": _pd_dd24h,
                "coin": coin,
                "klines_4h": _pd_params.get("klines_4h"),
                "klines_1h": _pd_params.get("klines_1h"),
                "level": 0,
                "pnl_pct": 0.0,  # 开仓时刻无持仓
                # AB 影子对比：基线已判定能开（conf>=60 通过），注入 baseline_can_open 让
                # should_skip_open_with_baseline 记录 paired decision（baseline=OPEN vs AI=OPEN/SKIP）
                "baseline_can_open": True,
                "symbol": coin,
            }
            # 注入 position_ref（供 AB 回填匹配）
            _prep_ctx_position_ref(_pd_ctx, coin)
            if V15_AI_SHADOW:
                _skip_shadow, _skip_reason = _phase_d_gw.should_skip_open_with_baseline(_pd_ctx)
                _log(
                    f"[Phase-D-SHADOW][{coin}] G-D1 bust_prob={_phase_d_p_bust:.3f} dd24h={_pd_dd24h:.3f} should_skip={_skip_shadow} reason={_skip_reason}（SHADOW 不生效）"
                )
            else:
                _skip_real, _skip_reason = _phase_d_gw.should_skip_open_with_baseline(_pd_ctx)
                if _skip_real:
                    _log(
                        f"[Phase-D][{coin}] G-D1 跳过开仓: {_skip_reason} (BiLSTM 爆仓概率={_phase_d_p_bust:.3f})"
                    )
                    return False
            # G-D2：effective_max_addons 保存起来，稍后在加仓预算/网格处使用
            _addon_budgets = {
                f"addon{k}_usd": 0 for k in [1, 2, 3, 4]
            }  # 占位，实际预算在 alloc 后填入
            _eff, _ = _phase_d_gw.compute_effective_max_addons(
                coin, _pd_ctx, MAX_ADDONS, _addon_budgets
            )
            _phase_d_effective_max_addons = int(_eff)
            if _phase_d_effective_max_addons != MAX_ADDONS:
                _log(
                    f"[Phase-D][{coin}] G-D2 加仓档数: 基线={MAX_ADDONS} → 实际={_phase_d_effective_max_addons} (bust_prob={_phase_d_p_bust:.3f}){' [SHADOW]' if V15_AI_SHADOW else ''}"
                )
        except Exception as _pd_e:
            _log(f"[Phase-D][{coin}] G-D1/G-D2 评估异常(降级基线): {_pd_e}")
            _phase_d_p_bust = None
            _phase_d_effective_max_addons = None

    # ── 通用事前风控检查（13-通用风控模块）──
    risk_engine = _get_risk_engine()
    if risk_engine:
        try:
            from core.context import Direction, RiskContext
            from core.context import Signal as RiskSignal

            direction_val = Direction.SHORT if is_short else Direction.LONG
            risk_signal = RiskSignal(
                coin=coin,
                direction=direction_val,
                confidence=conf / 100.0,
                strategy="v15_martin",
            )

            daily_pnl = state.get("daily_pnl", 0.0)
            total_equity = state.get("total_equity", TOTAL_BUDGET)
            consecutive_losses = state.get("consecutive_losses", 0)

            risk_ctx = RiskContext(
                total_equity=total_equity,
                available_balance=total_equity * 0.5,
                daily_pnl=daily_pnl,
                consecutive_losses=consecutive_losses,
                total_trades=state.get("total_trades", 0),
                total_wins=state.get("total_wins", 0),
            )

            risk_result = risk_engine.pre_trade_check(risk_signal, risk_ctx)

            mode = "门禁" if RISK_GATE_ENABLED else "影子"
            status = "PASS" if risk_result.passed else "BLOCK"
            _log(
                f"[风控-{mode}][{coin}] {status} "
                f"reason={risk_result.reason_code.value} "
                f"modifier={risk_result.position_modifier:.2f} "
                f"msg={risk_result.message}"
            )

            if RISK_GATE_ENABLED and not risk_result.passed:
                _gate_code = str(
                    getattr(risk_result.reason_code, "value", risk_result.reason_code)
                    or "LEGACY_RISK_GATE_BLOCKED"
                )
                _log(f"[风控-门禁][{coin}] 阻断开仓: {risk_result.message}")
                notify_risk_entry_blocked(
                    coin,
                    {
                        "allowed": False,
                        "mode": "enforce",
                        "gate_source": "legacy_risk_gate",
                        "reason_codes": [_gate_code],
                    },
                    None,
                    None,
                    extra_details={"risk_message": str(risk_result.message or "")[:500]},
                )
                return False

            if risk_result.position_modifier != 1.0:
                _log(f"[风控-{mode}][{coin}] 仓位调整系数: " f"{risk_result.position_modifier:.2f}")
        except Exception as e:
            _log(f"[风控] 检查异常，跳过风控: {e}")

    try:
        params = _get_dynamic_params(client, coin, direction)
        price = params["current_price"]
        if price <= 0:
            _log(f"[{coin}] 价格异常: {price}")
            return False

        effective_conf = conf
        if BOUNCE_FILTER_ENABLED and BOUNCE_MONITOR_ENABLED and not is_short:
            klines_4h = params.get("klines_4h")
            if klines_4h:
                bounce_signal = evaluate_signals(coin, klines_4h, lookback=60)
                if bounce_signal["valid"] and bounce_signal["n_triggered"] >= BOUNCE_MIN_SIGNALS:
                    triggers = ", ".join(bounce_signal["triggered_list"])
                    effective_conf = conf + bounce_signal["n_triggered"] * 10
                    _log(
                        f"[{coin}] 反弹信号加持({triggers}): n_triggered={bounce_signal['n_triggered']}, 置信度从{conf}%增强至{effective_conf}%"
                    )
                else:
                    _log(
                        f"[{coin}] 无反弹信号(n_triggered={bounce_signal.get('n_triggered', 0)})，保持原始置信度{conf}%"
                    )
            else:
                _log(f"[{coin}] 无4H K线数据，保持原始置信度{conf}%")
        else:
            _log(f"[{coin}] 反弹检测未启用或做空方向，保持原始置信度{conf}%")

        # 维度错配修复 v2（2026-07-31）：
        # stop_loss_triggered 用日/周 MA200 判断，而开仓信号用 4H SMA 判断
        # 马丁策略本就是逆势抄底，单均线触发时日/周 MA200 下方开多是正常场景
        # 但 BELOW_ALL_MA_CONFIRMED（所有均线确认跌破）= 强下跌趋势，开仓即触发止损
        # 逻辑矛盾：开仓允许 + 平仓立即止损 → 死循环（高频亏损根因）
        # 修复：BELOW_ALL_MA_CONFIRMED 时拒绝开仓；其他单均线触发时仓位减半
        #
        # BTC风向标智能模式（§16）：
        # - 非BTC加密币种已移除MA200止损（sl_type=BTC_WINDVANE），跳过此检查
        # - 非加密资产（如美股）保留MA200止损检查
        risk_mult = 1.0
        if params["stop_loss_triggered"] and params["stop_loss_type"] != "BTC_WINDVANE":
            sl_type = params["stop_loss_type"]
            if sl_type == "BELOW_ALL_MA_CONFIRMED":
                _log(
                    f"[{coin}] 拒绝开仓: {sl_type}触发(所有均线确认跌破,强下跌趋势), "
                    f"开仓即触发止损,避免死循环"
                )
                return False
            risk_mult = 0.5
            _log(
                f"[{coin}] 风控提示: {sl_type}触发(日/周MA200下方), "
                f"维度错配修复: 仓位倍数降至{risk_mult}x"
            )

        tp_pct = params["take_profit_pct"]
        addon_pct = params["addon_pct"]
        sl_price = params["stop_loss_price"]
        sl_type = params["stop_loss_type"]

        # ── 风险执行层：类别用量 + Fib/6T gate + profile 选择 ──
        # 注意：类别槽位/子池是独立强制策略；Fib/6T 在 shadow 下只记录 would_*。
        _v15_positions = state.get("positions", {})
        _risk_ctx = _build_entry_risk_context(
            coin, direction, params, _v15_positions, client=client
        )
        _risk_decision = _risk_ctx.get("decision") or {}
        _risk_params = _risk_ctx.get("risk_params")
        _asset_class = _risk_ctx.get("asset_class") or "crypto"
        _release_layer = _risk_ctx.get("release_layer") or {}
        _release_allocation = _release_layer.get("allocation")
        _release_eval = _release_layer.get("evaluation") or {}
        _release_execution = _release_layer.get("execution") or {}
        _release_mode = str(_release_execution.get("mode") or "joint")
        _release_enforce = bool(
            _release_layer.get("enforce")
            and _release_execution
            and _release_execution.get("active")
        )
        _release_size_mult = (
            float(_release_execution.get("size_mult") or 1.0) if _release_enforce else 1.0
        )
        _release_spacing_mult = (
            float(_release_execution.get("spacing_mult") or 1.0) if _release_enforce else 1.0
        )
        _release_max_addons = _release_execution.get("max_addons") if _release_enforce else None
        _release_profile_hint = _release_execution.get("profile_hint") if _release_enforce else None
        _release_audit = {
            "execution_mode": _release_layer.get("execution_mode"),
            "enforced": _release_enforce,
            "allocation": _release_allocation,
            "execution": _release_execution,
            "risk_params": _release_layer.get("risk_params") or {},
            "config": _release_eval.get("config"),
        }
        if _release_execution:
            _log(
                f"[{coin}][释放器] mode={_release_mode} "
                f"exec={_release_layer.get('execution_mode')} "
                f"active={bool(_release_execution.get('active'))} "
                f"size={_release_size_mult:.3f}x spacing={_release_spacing_mult:.3f}x "
                f"max_addons={_release_max_addons} profile={_release_profile_hint} "
                f"codes={','.join(_release_execution.get('reason_codes') or []) or '-'}"
            )

        if not bool(_risk_decision.get("allowed", True)):
            _block_codes = list(_risk_decision.get("reason_codes") or [])
            _block_reason = ",".join(_block_codes) or "RISK_GATE_BLOCKED"
            state.setdefault("entry_blocks", {})[coin] = {
                "reason": _block_reason,
                "reason_codes": _block_codes,
                "source": _risk_decision.get("gate_source", "risk_policy"),
                "mode": _risk_decision.get("mode"),
                "risk_band": _risk_decision.get("risk_band"),
                "risk_ratio": _risk_decision.get("risk_ratio"),
                "profile": _risk_decision.get("actual_profile"),
                "asset_class": _asset_class,
                "anchor_status": _risk_decision.get("anchor_status")
                or (_risk_params or {}).get("anchor_status"),
                "data_quality": _risk_decision.get("data_quality")
                or (_risk_params or {}).get("data_quality"),
                "range_position_120d": _risk_decision.get("range_position_120d")
                or (_risk_params or {}).get("range_position_120d"),
                "range_source": _risk_decision.get("range_source")
                or (_risk_params or {}).get("range_source"),
                "anchor_candle_source": _risk_decision.get("anchor_candle_source")
                or (_risk_params or {}).get("anchor_candle_source"),
                "quality_gate_enabled": _risk_decision.get("quality_gate_enabled"),
                "data_quality_reason_codes": _risk_decision.get("data_quality_reason_codes") or [],
                "release_layer": _release_audit,
                "release_mode_shadow": _release_allocation,
                "ts": int(time.time()),
            }
            _log(
                f"[{coin}] 风险执行层拒绝开仓 "
                f"source={_risk_decision.get('gate_source')} "
                f"mode={_risk_decision.get('mode')} "
                f"anchor={_risk_decision.get('anchor_status')} "
                f"quality={_risk_decision.get('data_quality')} "
                f"range120={_risk_decision.get('range_position_120d')} "
                f"range_source={_risk_decision.get('range_source')} "
                f"reasons={_block_reason}"
            )
            notify_risk_entry_blocked(coin, _risk_decision, _risk_params, _asset_class)
            return False

        # ── 槽位组硬门：全局 5 槽之外的组软/硬配额与溢出裁决 ──
        _slot_decision = _risk_ctx.get("slot_decision") or {}
        if (
            isinstance(_slot_decision, dict)
            and _slot_decision
            and not _slot_decision.get("allowed", True)
        ):
            _slot_codes = list(_slot_decision.get("reason_codes") or [])
            _slot_reason = ",".join(_slot_codes) or "SLOT_GROUP_BLOCKED"
            _slot_block = {
                "reason": _slot_reason,
                "reason_codes": _slot_codes,
                "source": "slot_group",
                "asset_class": _asset_class,
                "slot_group": _risk_ctx.get("slot_group"),
                "group_positions": _risk_ctx.get("group_positions"),
                "group_soft_quota": _risk_ctx.get("group_soft_quota"),
                "group_hard_cap": _risk_ctx.get("group_hard_cap"),
                "slot_overflow_allowed": _risk_ctx.get("slot_overflow_allowed"),
                "slot_donor_group": _risk_ctx.get("slot_donor_group"),
                "budget_weight": _risk_ctx.get("budget_weight"),
                "budget_slots_active": _risk_ctx.get("budget_slots_active"),
                "budget_slots": _risk_ctx.get("budget_slots_prospective"),
                "budget_slots_prospective": _risk_ctx.get("budget_slots_prospective"),
                "class_positions": _risk_ctx.get("class_positions"),
                "budget_tier": _risk_ctx.get("budget_tier"),
                "parameter_provider_status": (
                    (_risk_ctx.get("parameter_provider") or {}).get("status")
                ),
                "ts": int(time.time()),
            }
            state.setdefault("entry_blocks", {})[coin] = _slot_block
            _log(
                f"[{coin}] 槽位组拒绝开仓 group={_risk_ctx.get('slot_group')} "
                f"positions={_risk_ctx.get('group_positions')}/"
                f"{_risk_ctx.get('group_soft_quota')}"
                f"(hard{_risk_ctx.get('group_hard_cap')}) reasons={_slot_reason}"
            )
            notify_risk_entry_blocked(
                coin,
                {
                    "allowed": False,
                    "mode": "enforce",
                    "gate_source": "slot_group",
                    "reason_codes": _slot_codes,
                    "asset_class": _asset_class,
                },
                _risk_params,
                _asset_class,
                extra_details={
                    "group_positions": _risk_ctx.get("group_positions"),
                    "group_soft_quota": _risk_ctx.get("group_soft_quota"),
                    "group_hard_cap": _risk_ctx.get("group_hard_cap"),
                },
            )
            return False

        # 释放器只放宽/放宽网格间距（研究口径 clamp 到 [1,3]），在开仓时冻结到持仓。
        if _release_spacing_mult > 1.0:
            addon_pct = float(addon_pct) * _release_spacing_mult

        # ── 智能资金分配（使用增强置信度）──
        from capital_manager import (
            apply_phase_d_addon_trim,
            calculate_per_coin_allocation,
        )

        elder_ray = params.get("elder_ray")
        # FIX-C: 传入V15 state中实际持仓数，避免L4/polling_trader管理的BTC/ETH/SOL等外部仓位占满3名额
        _v15_active_pos = len(_v15_positions)
        # V15动态预算池(§2独立扣减): 从V15 state.positions的per_coin_budget累加已占用
        _v15_used_usd = sum(
            float(p.get("per_coin_budget", 0) or 0)
            for p in _v15_positions.values()
            if isinstance(p, dict)
        )
        alloc = calculate_per_coin_allocation(
            coin,
            effective_conf,
            elder_ray,
            pos_count_override=_v15_active_pos,
            v15_used_usd=_v15_used_usd,
            v15_state_positions=_v15_positions,
            # I6：周期类别 × 币种估值 × 整体高估收缩；mode=off 恒 1.0（字节等价）
            budget_multiplier=_select_budget_multiplier(coin),
            layer_profile=_release_profile_hint or _risk_decision.get("actual_profile"),
            risk_eval=_risk_params,
            risk_eval_applied=bool(_risk_decision.get("applied", False)),
            asset_class=_asset_class,
            class_used_margin=_risk_ctx.get("class_used_margin", 0.0),
            class_positions=_risk_ctx.get("class_positions", _v15_active_pos),
            budget_tier=_risk_ctx.get("budget_tier"),
            slot_decision=_risk_ctx.get("slot_decision"),
            budget_weight=_risk_ctx.get("budget_weight"),
            budget_slots_active=_risk_ctx.get("budget_slots_active"),
            budget_slots_prospective=_risk_ctx.get("budget_slots_prospective"),
            slot_group=_risk_ctx.get("slot_group"),
            group_positions=_risk_ctx.get("group_positions"),
            group_soft_quota=_risk_ctx.get("group_soft_quota"),
            group_hard_cap=_risk_ctx.get("group_hard_cap"),
            slot_overflow_allowed=_risk_ctx.get("slot_overflow_allowed"),
            slot_donor_group=_risk_ctx.get("slot_donor_group"),
        )

        # 日志：预算池来源gross/net/有效MIN（§1/§2/§3）
        _log(
            f"[{coin}] 预算池 gross=${alloc.get('budget_pool_gross'):.1f} "
            f"net=${alloc.get('budget_pool_net'):.1f} "
            f"eff_MIN=${alloc.get('effective_min_margin'):.1f} "
            f"(deducted=${alloc.get('v15_used_deducted'):.1f} "
            f"pool_size=${alloc.get('pool_size_usdt')})"
        )

        if not alloc.get("allowed"):
            _class_codes = list(alloc.get("class_gate_reason_codes") or [])
            _block_source = "class_budget" if _class_codes else "capital_manager"
            _entry_codes = _class_codes or ["FUNDING_ALLOCATION_BLOCKED"]
            state.setdefault("entry_blocks", {})[coin] = {
                "reason": alloc.get("reason", "资金不足"),
                "reason_codes": _entry_codes,
                "source": _block_source,
                "asset_class": alloc.get("asset_class") or _asset_class,
                "budget_tier": alloc.get("budget_tier") or _risk_ctx.get("budget_tier"),
                "class_slot_quota": alloc.get("class_slot_quota"),
                "class_positions": alloc.get("class_positions"),
                "class_budget_remaining_usd": alloc.get("class_budget_remaining_usd"),
                "slot_group": alloc.get("slot_group") or _risk_ctx.get("slot_group"),
                "group_positions": alloc.get("group_positions") or _risk_ctx.get("group_positions"),
                "group_soft_quota": alloc.get("group_soft_quota")
                or _risk_ctx.get("group_soft_quota"),
                "group_hard_cap": alloc.get("group_hard_cap") or _risk_ctx.get("group_hard_cap"),
                "slot_overflow_allowed": (
                    alloc.get("slot_overflow_allowed")
                    if alloc.get("slot_overflow_allowed") is not None
                    else _risk_ctx.get("slot_overflow_allowed")
                ),
                "slot_donor_group": alloc.get("slot_donor_group")
                or _risk_ctx.get("slot_donor_group"),
                "budget_weight": alloc.get("budget_weight") or _risk_ctx.get("budget_weight"),
                "budget_slots_active": (
                    alloc.get("budget_slots_active")
                    if alloc.get("budget_slots_active") is not None
                    else _risk_ctx.get("budget_slots_active")
                ),
                "budget_slots": (
                    alloc.get("budget_slots_prospective")
                    if alloc.get("budget_slots_prospective") is not None
                    else _risk_ctx.get("budget_slots_prospective")
                ),
                "budget_slots_prospective": (
                    alloc.get("budget_slots_prospective")
                    if alloc.get("budget_slots_prospective") is not None
                    else _risk_ctx.get("budget_slots_prospective")
                ),
                "parameter_provider_status": (
                    (_risk_ctx.get("parameter_provider") or {}).get("status")
                ),
                "ts": int(time.time()),
            }
            _log(f"[{coin}] 资金分配不允许({_block_source}): " f"{alloc.get('reason', '资金不足')}")
            notify_risk_entry_blocked(
                coin,
                {
                    "allowed": False,
                    "mode": "enforce",
                    "gate_source": _block_source,
                    "reason_codes": _entry_codes,
                    "asset_class": alloc.get("asset_class") or _asset_class,
                },
                _risk_params,
                alloc.get("asset_class") or _asset_class,
                extra_details={
                    "allocation_reason": alloc.get("reason", "资金不足"),
                    "budget_tier": alloc.get("budget_tier") or _risk_ctx.get("budget_tier"),
                    "class_slot_quota": alloc.get("class_slot_quota"),
                    "class_positions": alloc.get("class_positions"),
                    "class_budget_remaining_usd": alloc.get("class_budget_remaining_usd"),
                },
            )
            return False

        # T9: 上限钳制 / 总名义降级可见
        if alloc.get("degraded"):
            _log(
                f"[{coin}] 资金分配降级: {','.join(alloc['degraded'])} "
                f"base ${alloc.get('base_usd_before_cap', 0):.2f} → ${alloc.get('base_usd', 0):.2f} "
                f"max_position_usd={alloc.get('max_position_usd')} "
                f"max_total_notional_usd={alloc.get('max_total_notional_usd')}"
            )

        # ── Phase D: G-D2 缩减加仓档（裁剪多余 addon*_usd 预算） ──
        # V15_AI_SHADOW=True 时不修改预算值，仅打印日志。
        # release 层上限与 Phase-D 上限取 min；None 表示该层不额外限制。
        _combined_effective_addons = _position_effective_max_addons(
            {
                "ai_effective_max_addons": _phase_d_effective_max_addons,
                "release_max_addons": _release_max_addons,
            }
        )
        if _phase_d_effective_max_addons is None and _release_max_addons is None:
            _combined_effective_addons = None
        _pd_original_addons = {f"addon{k}_usd": alloc.get(f"addon{k}_usd", 0) for k in [1, 2, 3, 4]}
        alloc = apply_phase_d_addon_trim(
            alloc,
            effective_max_addons=_combined_effective_addons,
            baseline_max_addons=MAX_ADDONS,
            shadow=V15_AI_SHADOW,
        )

        # ── Phase E: PPO-LSTM 加仓金字塔动作（默认关闭=基线等价） ──
        _phase_e_gw = _get_phase_e_gateway()
        if _phase_e_gw is not None:
            try:
                _pe_s_state = _phase_e_build_s_state(coin, params)
                _pe_alloc_before = {
                    k: alloc.get(k, 0)
                    for k in [
                        "base_usd",
                        "addon1_usd",
                        "addon2_usd",
                        "addon3_usd",
                        "addon4_usd",
                        "total_usd",
                        "per_coin_budget",
                    ]
                }
                alloc = _phase_e_gw.apply_size_multipliers(alloc, _pe_s_state)
                _pe_alloc_after = {
                    k: alloc.get(k, 0)
                    for k in ["base_usd", "addon1_usd", "addon2_usd", "addon3_usd", "addon4_usd"]
                }
                _log(
                    f"[Phase-E][{coin}] PPO 动作: {_pe_alloc_before.get('total_usd', 0):.1f} → {alloc.get('total_usd', 0):.1f}  action={alloc.get('ai_action', {})}"
                )
            except Exception as _pe_e:
                _log(f"[Phase-E][{coin}] apply_size_multipliers 异常(降级基线): {_pe_e}")

        # ── Phase B+: 子形态参数微调（TP + 持仓时间，±15~20%）──
        dir_ctx = decision.get("direction_ctx") or {}
        btc_short_enabled = dir_ctx.get("btc_short_enabled", False)
        subregime, tp_mult, holding_mult = _compute_subregime_live(elder_ray, btc_short_enabled)

        # ── Phase C: 易经 risk/value 插值（在子形态基础上叠加）──
        # v15 最终形态：默认关闭（V15_YIJING_ENABLED=False），仅使用 Phase B+ 子形态
        yiji_risk = None
        yiji_value = None
        yiji_hex = ""
        bridge = _get_yiji_bridge() if V15_YIJING_ENABLED else None
        _yiji_klines = params.get("klines_4h")
        if bridge and _yiji_klines:
            try:
                yiji_result = bridge.infer_current(_yiji_klines)
                yiji_risk = yiji_result["risk_score"]
                yiji_value = yiji_result["value_score"]
                yiji_hex = yiji_result.get("hexagram", "")
                from yijing_param_interpolator import interpolate_params

                sr_mults = {"tp_mult": tp_mult, "holding_mult": holding_mult, "size_mult": 1.0}
                final_mults = interpolate_params(yiji_risk, yiji_value, subregime_mults=sr_mults)
                # 用最终倍数覆盖子形态倍数
                tp_mult = final_mults["tp_mult"]
                holding_mult = final_mults["holding_mult"]
            except Exception as e:
                _log(f"[{coin}] Phase C 易经插值失败: {e}，降级为仅子形态")

        # 资产级 TP profile 在开仓时冻结并随 state 持久化；旧仓缺 profile 时走 legacy。
        asset_tp_profile = _build_asset_tp_profile(coin)
        asset_class = _asset_class or asset_tp_profile["asset_class"]
        tp_pct = _initial_tp_pct_for_coin(coin, tp_pct, tp_mult, asset_tp_profile)
        if tp_mult != 1.0 or asset_class == "us_stock":
            log_parts = [f"PhaseB+ 子形态={subregime}"]
            if yiji_hex:
                log_parts.append(f"卦={yiji_hex} risk={yiji_risk:.2f} value={yiji_value:.2f}")
            log_parts.append(
                f"tp_mult={tp_mult:.2f} hold_mult={holding_mult:.2f} → "
                f"{asset_class} TP={tp_pct*100:.2f}% "
                f"(衰减下限 {float(asset_tp_profile['floor_pct'])*100:.1f}%)"
            )
            _log(f"[{coin}] {' '.join(log_parts)}")

        base_margin = alloc["base_usd"]
        budget_schema = alloc.get("budget_schema") or "ratio_scaled_v1"
        is_envelope_v2 = budget_schema == MARGIN_ENVELOPE_SCHEMA
        # 信号层 vol_mult/size_mult 仅用于审计：v2 envelope 已在资金分配器的强度带中
        # 统一决定规模，不能在下单层二次缩放。v1 旧仓保留历史连乘口径。
        signal_vol_mult = float(decision.get("vol_mult", 1.0) or 1.0)
        size_mult = float(decision.get("size_mult", 1.0) or 1.0)
        signal_scale = signal_vol_mult * size_mult
        base_sizing_mult = risk_mult * (1.0 if is_envelope_v2 else signal_scale)
        # release 热度收缩同时作用于首单和整组网格；网格缩放器单独读取
        # release_size_mult，因此 stored_vol_mult 不预乘 release，避免加仓双重缩放。
        sizing_mult = base_sizing_mult * _release_size_mult
        # v2 网格函数通过 budget_schema 分支读取 risk_mult；vol_mult=1.0 明确表示
        # 预算层已包含信号强度，不能再乘一次。v1 保留信号/risk 的实际连乘值。
        stored_vol_mult = 1.0 if is_envelope_v2 else base_sizing_mult
        # ── Phase 4: 波浪+fib 时机评分软调控（与回测 v15_backtest.py L1877-L1884 完全同构）──
        # 优先用上层已计算的 timing_mult（=score^V15_TIMING_SIZE_POWER），缺失时回退自算
        timing_score = float(dir_ctx.get("timing_score", 1.0) or 1.0)
        timing_score = max(0.0, min(1.0, timing_score))
        _ctx_mult = dir_ctx.get("timing_mult")
        if _ctx_mult is not None:
            timing_mult = float(_ctx_mult)
        else:
            # 降级：自算幂次，保持语义一致
            _pow = float(
                dir_ctx.get("timing_size_power", V15_TIMING_SIZE_POWER) or V15_TIMING_SIZE_POWER
            )
            timing_mult = (timing_score**_pow) if _pow > 0 and timing_score > 0 else 0.0
        timing_mult = max(0.0, min(1.0, timing_mult))
        soft_mode = bool(dir_ctx.get("timing_soft_mode", V15_TIMING_SOFT_MODE))
        skip_mult = float(
            dir_ctx.get("timing_skip_mult", V15_TIMING_SKIP_MULT) or V15_TIMING_SKIP_MULT
        )

        # 软调控模式下，非线性惩罚到极小仓位时直接跳过
        # （回测 v15_backtest.py L1883: if timing_mult < 0.02 → continue）
        if soft_mode and timing_mult < skip_mult:
            _log(
                f"[{coin}] TimingGate 软调控跳过: "
                f"score={timing_score:.3f} mult={timing_mult:.5f} (< skip={skip_mult})"
                f" 结构={dir_ctx.get('timing_structure','UNCLEAR')} zone={dir_ctx.get('timing_zone','NONE')}"
                f" | {dir_ctx.get('timing_reason', '')}"
            )
            return False

        leverage_side = "short" if is_short else "long"
        effective_leverage = _resolve_effective_leverage(client, inst_id, leverage_side)

        # ── 压力损失审计（只读；不参与 sizing/拦截）──
        stress_audit = None
        stress_aggregate = None
        try:
            from stress_loss_audit import (
                aggregate_audits,
                audit_position_layers,
                audit_state_position,
            )

            _stress_drop = float(get_config_float("V15_STRESS_DROP_PCT", 0.0) or 0.0)
            stress_audit = audit_position_layers(
                layer_margins=[
                    alloc.get("base_usd", 0.0),
                    alloc.get("addon1_usd", 0.0),
                    alloc.get("addon2_usd", 0.0),
                    alloc.get("addon3_usd", 0.0),
                    alloc.get("addon4_usd", 0.0),
                ],
                leverage=effective_leverage,
                grid_step_pct=addon_pct,
                direction=direction,
                scenario_drop_pct=(_stress_drop if _stress_drop > 0 else None),
                max_addons=MAX_ADDONS,
                asset_class=_asset_class,
                symbol=coin,
                as_of_ms=int(time.time() * 1000),
            )
            _portfolio_audits = []
            for _held_coin, _held_pos in _v15_positions.items():
                if _held_coin == coin or not isinstance(_held_pos, dict):
                    continue
                _portfolio_audits.append(audit_state_position(str(_held_coin), _held_pos))
            _portfolio_audits.append(stress_audit)
            stress_aggregate = aggregate_audits(
                _portfolio_audits,
                equity=alloc.get("account_equity_usd"),
            )
            _class_stress = stress_aggregate.get("by_class", {}).get(_asset_class, {})
            _log(
                f"[{coin}] 压力审计(只读): 情景"
                f"{stress_audit.get('scenario_drop_pct', 0) * 100:.1f}% "
                f"{stress_audit.get('filled_layers')}层 "
                f"浮亏≈${stress_audit.get('float_loss_usd', 0):.2f} "
                f"(envelope {stress_audit.get('loss_to_margin_pct') or 0:.1%}); "
                f"类别[{_asset_class}]合计≈${_class_stress.get('float_loss_usd', 0):.2f} "
                f"组合合计≈${stress_aggregate.get('total', {}).get('float_loss_usd', 0):.2f}"
            )
        except Exception as _stress_exc:
            _log(f"[{coin}] 压力损失审计异常(不影响交易): {_stress_exc}")

        # 资金预检：alloc 分层预算合计是整组网格的满档保证金；执行期 risk/timing 缩放后
        # 实际冻结会更小，故用 sizing_mult × timing_mult 估算当前计划占用。
        planned_total_margin = _total_layer_budget(alloc) * sizing_mult * timing_mult
        funding_ok, funding_reason = _margin_precheck_or_block(client, coin, planned_total_margin)
        if not funding_ok:
            state.setdefault("entry_blocks", {})[coin] = {
                "reason": funding_reason,
                "reason_codes": ["FUNDING_PRECHECK_FAILED"],
                "source": "funding_precheck",
                "mode": "enforce",
                "asset_class": _asset_class,
                "ts": int(time.time()),
            }
            _log(f"[{coin}] 资金预检阻断开仓: {funding_reason}")
            notify_risk_entry_blocked(
                coin,
                {
                    "allowed": False,
                    "mode": "enforce",
                    "gate_source": "funding_precheck",
                    "reason_codes": ["FUNDING_PRECHECK_FAILED"],
                    "asset_class": _asset_class,
                },
                _risk_params,
                _asset_class,
                extra_details={
                    "funding_reason": str(funding_reason or "")[:500],
                    "planned_total_margin_usd": planned_total_margin,
                },
            )
            return False

        order_margin = base_margin * sizing_mult * timing_mult
        order_notional = order_margin * effective_leverage

        # ── T9: 单笔名义硬闸（capital_manager 钳制后的第二道保险）──
        # vol_mult/timing_mult > 1 时可能把名义放大回上限之上，故此处按名义再钳一次。
        _max_position_usd = alloc.get("max_position_usd")
        if _max_position_usd and float(_max_position_usd) > 0:
            _max_position_usd = float(_max_position_usd)
            if order_notional > _max_position_usd:
                _log(
                    f"[{coin}] 单笔名义硬闸: 名义 ${order_notional:.2f} → ${_max_position_usd:.2f} "
                    f"(V15_MAX_POSITION_USD, capped_by_max_position)"
                )
                order_notional = _max_position_usd
                order_margin = order_notional / effective_leverage

        lot_sz, ct_val = get_contract_info(client, inst_id)
        sz = calc_lot_sz(order_notional, price, lot_sz, ct_val)
        if sz < lot_sz:
            # 钳制后可能低于交易所最小下单量：跳过，禁止放大到最小量
            _log(f"[{coin}] 下单数量({sz}张)小于最小单位({lot_sz}张), 跳过 below_min_notional")
            return False

        actual_notional = sz * ct_val * price
        actual_margin = actual_notional / effective_leverage

        adj = alloc.get("adjustments", {})
        sl_display = _sl_display(sl_type, sl_price)
        # 展示 timing_mult（真正乘到仓位的幂次后值）+ 原始线性score用于诊断
        if dir_ctx.get("timing_score") is not None:
            _pow_shown = dir_ctx.get("timing_size_power", V15_TIMING_SIZE_POWER)
            timing_display = (
                f" timing={timing_mult:.3f}x (score={timing_score:.2f}^pow={_pow_shown})"
                f" zone={dir_ctx.get('timing_zone','NONE')}"
                f" str={dir_ctx.get('timing_structure','UNCLEAR')}"
                + (" [SOFT]" if soft_mode else " [HARD]")
            )
        else:
            timing_display = ""
        _log(
            f"[{coin}] 开仓 {direction} sz={sz}张 price={price} 保证金=${actual_margin:.2f} 名义=${actual_notional:.2f} "
            f"TP={tp_pct*100:.2f}% SL={sl_type}@{sl_display} conf={conf}% "
            f"tier={decision.get('tier')} size={size_mult:g}x "
            f"资金分配: 趋势={adj.get('strength_mult', 1.0):.2f}x 置信={adj.get('conf_mult', 1.0):.2f}x "
            f"波动={adj.get('vol_adjust', 1.0):.2f}x 综合={adj.get('combined_mult', 1.0):.2f}x "
            f"EMA={adj.get('elder_ray_direction', 'N/A')} "
            f"Dir={adj.get('elder_ray_ema_trend', 'N/A')} "
            f"强度={adj.get('elder_ray_strength', 0):.1f}"
            f"{timing_display}"
        )

        if AUTO_EXECUTE:
            # 做空: side="sell", pos_side="short"; 做多: side="buy", pos_side="long"
            side = "sell" if is_short else "buy"
            pos_side = "short" if is_short else "long"
            r = _v15_place_order(
                client=client,
                order_reason="v15_open",
                source_coin=coin,
                inst_id=inst_id,
                side=side,
                sz=sz,
                td_mode="isolated",
                pos_side=pos_side,
            )
            if r.get("ok"):
                _log(
                    _open_fill_summary(
                        coin=coin,
                        resp=r,
                        direction=direction,
                        sz=sz,
                        price=price,
                        notional_usd=actual_notional,
                        margin_usd=actual_margin,
                        tp_pct=tp_pct,
                        sl_type=sl_type,
                        sl_price=sl_price,
                        leverage=effective_leverage,
                    )
                )
                state["positions"][coin] = {
                    "inst_id": inst_id,
                    "direction": direction,
                    "pos_side": pos_side,
                    "entry_price": price,
                    "open_price": price,
                    "sz": sz,
                    "ct_val": ct_val,
                    "notional_usd": actual_notional,
                    "leverage": effective_leverage,
                    "addons": 0,
                    "confidence": conf,
                    "open_time": datetime.now(timezone.utc).isoformat(),
                    "take_profit_pct": tp_pct,
                    "original_tp_pct": tp_pct,  # 开仓时原始止盈比例，作为超时放大的绝对上限基准
                    "asset_class": asset_class,
                    "tp_profile": asset_tp_profile,
                    "addon_pct": addon_pct,
                    "stop_loss_price": sl_price,
                    "stop_loss_type": sl_type,
                    "budget_schema": budget_schema,
                    "planned_margin_total": alloc.get("planned_margin_total"),
                    "layer_profile": alloc.get("layer_profile"),
                    "budget_tier": alloc.get("budget_tier") or _risk_ctx.get("budget_tier"),
                    "class_target_pct": alloc.get("class_target_pct"),
                    "class_target_margin_usd": alloc.get("class_target_margin_usd"),
                    "class_slot_quota": alloc.get("class_slot_quota"),
                    "class_positions_at_entry": alloc.get("class_positions"),
                    "class_budget_remaining_usd": alloc.get("class_budget_remaining_usd"),
                    "slot_group": alloc.get("slot_group") or _risk_ctx.get("slot_group"),
                    "group_positions_at_entry": alloc.get("group_positions"),
                    "group_soft_quota": alloc.get("group_soft_quota"),
                    "group_hard_cap": alloc.get("group_hard_cap"),
                    "slot_overflow_at_entry": alloc.get("slot_overflow_allowed"),
                    "slot_donor_group": alloc.get("slot_donor_group"),
                    "budget_weight_at_entry": alloc.get("budget_weight"),
                    "budget_slots_active_at_entry": alloc.get("budget_slots_active"),
                    "budget_slots_prospective_at_entry": alloc.get("budget_slots_prospective"),
                    "parameter_provider_status_at_entry": (
                        (_risk_ctx.get("parameter_provider") or {}).get("status")
                    ),
                    "class_used_source_at_entry": _risk_ctx.get("class_used_source"),
                    "leader_symbol": _risk_ctx.get("leader_symbol"),
                    "leader_risk_band": (
                        (_risk_ctx.get("leader_risk") or {}).get("risk_band")
                        if isinstance(_risk_ctx.get("leader_risk"), dict)
                        else None
                    ),
                    "budget_tier_source": _risk_ctx.get("budget_tier_source"),
                    "would_budget_tier": _risk_ctx.get("would_budget_tier"),
                    "risk_band": alloc.get("risk_band") or (_risk_params or {}).get("risk_band"),
                    "risk_type": (_risk_params or {}).get("risk_type"),
                    "depth_band": (_risk_params or {}).get("depth_band"),
                    "trend_state": (_risk_params or {}).get("trend_state"),
                    "risk_ratio": alloc.get("risk_ratio") or (_risk_params or {}).get("ratio"),
                    "risk_eval_applied": alloc.get("risk_eval_applied"),
                    "risk_eval_schema_version": alloc.get("risk_eval_schema_version"),
                    "risk_policy_decision": {
                        "schema": _risk_decision.get("schema"),
                        "mode": _risk_decision.get("mode"),
                        "applied": _risk_decision.get("applied"),
                        "gate_source": _risk_decision.get("gate_source"),
                        "cycle_gate_status": _risk_decision.get("cycle_gate_status"),
                        "cycle_gate_reason": _risk_decision.get("cycle_gate_reason"),
                        "actual_profile": _risk_decision.get("actual_profile"),
                        "would_profile": _risk_decision.get("would_profile"),
                        "would_allow_open": _risk_decision.get("would_allow_open"),
                        "would_block": _risk_decision.get("would_block"),
                        "budget_tier": _risk_decision.get("budget_tier"),
                        "would_budget_tier": _risk_decision.get("would_budget_tier"),
                        "budget_tier_source": _risk_decision.get("budget_tier_source"),
                        "reason_codes": _risk_decision.get("reason_codes") or [],
                        "would_block_reason_codes": (
                            _risk_decision.get("would_block_reason_codes") or []
                        ),
                        "anchor_status": _risk_decision.get("anchor_status"),
                        "data_quality": _risk_decision.get("data_quality"),
                        "range_position_120d": _risk_decision.get("range_position_120d"),
                        "range_source": _risk_decision.get("range_source"),
                        "anchor_candle_source": _risk_decision.get("anchor_candle_source"),
                        "quality_gate_enabled": _risk_decision.get("quality_gate_enabled"),
                        "data_quality_reason_codes": _risk_decision.get("data_quality_reason_codes")
                        or [],
                    },
                    "release_layer": _release_audit,
                    "release_mode_shadow": _release_allocation,
                    "release_mode": _release_mode,
                    "release_enforced": _release_enforce,
                    "release_size_mult": _release_size_mult,
                    "release_spacing_mult": _release_spacing_mult,
                    "release_max_addons": _release_max_addons,
                    "release_profile_hint": _release_profile_hint,
                    "stress_loss_audit": stress_audit,
                    "vol_mult": stored_vol_mult,
                    "signal_vol_mult": signal_vol_mult,
                    "signal_size_mult": size_mult,
                    "risk_mult": risk_mult,
                    "per_coin_budget": alloc.get("per_coin_budget", 0),
                    "base_usd": alloc.get("base_usd", 0),
                    "degraded": alloc.get("degraded", []),
                    "addon1_usd": alloc.get("addon1_usd", 0),
                    "addon2_usd": alloc.get("addon2_usd", 0),
                    "addon3_usd": alloc.get("addon3_usd", 0),
                    "addon4_usd": alloc.get("addon4_usd", 0),
                    # 移动止盈状态
                    "trailing_active": False,
                    "trailing_price": None,
                    "peak_price": price,
                    # Phase B+: 子形态微调记录（持仓超时检查时使用 holding_mult）
                    "subregime": subregime,
                    "tp_mult": tp_mult,
                    "holding_mult": holding_mult,
                    # Phase C: 易经推理记录（便于后续分析监控，None 表示桥接降级）
                    "yiji_risk": yiji_risk,
                    "yiji_value": yiji_value,
                    "yiji_hexagram": yiji_hex,
                    # Phase 4: TimingGate 时机评分（整仓保持，含加仓继承）
                    "timing_score": timing_score,
                    "timing_mult": timing_mult,
                    "timing_size_power": dir_ctx.get("timing_size_power", V15_TIMING_SIZE_POWER),
                    "timing_zone": dir_ctx.get("timing_zone", "NONE"),
                    "timing_structure": dir_ctx.get("timing_structure", "UNCLEAR"),
                    # Phase D: AI 决策记录（便于分析与跨轮询生效；None=未启用）
                    # 影子模式下 ai_effective_max_addons=None → execute_addon / grid 回退 MAX_ADDONS（基线）
                    "ai_p_bust": _phase_d_p_bust,
                    "ai_effective_max_addons": (
                        None if V15_AI_SHADOW else _phase_d_effective_max_addons
                    ),
                    # BTC风向标智能模式：记录开仓时的BTC风向标状态（供止损检查对比）
                    "btc_regime_at_open": dir_ctx.get("btc_confirmed_regime", "LONG_PREFERRED"),
                    "use_btc_windvane": dir_ctx.get("use_btc_windvane", False),
                }
                if isinstance(stress_aggregate, dict):
                    state["last_stress_loss_aggregate"] = stress_aggregate
                # 已成功写入持仓，清除该币此前的阻断块，避免 API 把旧阻断当本轮状态。
                state.setdefault("entry_blocks", {}).pop(coin, None)
                state["total_trades"] += 1
                _mark_entry(state, coin, decision)
                _sync_tp_sl_orders(
                    client,
                    coin,
                    state["positions"][coin],
                    price,
                    tp_pct,
                    sl_price,
                    current_price=price,
                )
                _place_addon_grid_orders(client, coin, state["positions"][coin])
                return True
            else:
                _log(f"[{coin}] 开仓失败: {r.get('error', r)}")
                return False
        else:
            _log(f"[{coin}] 模拟模式: 不执行实盘下单")
            return False
    except Exception as e:
        _log(f"[{coin}] 开仓异常: {e}")
        return False


def execute_addon(client, coin, pos, state):
    """执行加仓 - 使用持仓时分配的加仓预算（支持多空方向）

    做多：价格下跌到加仓间距时加仓（经典马丁）
    做空：价格上涨到加仓间距时加仓（反向马丁）
    """
    inst_id = pos["inst_id"]
    addons = pos.get("addons", 0)
    direction = pos.get("direction", "LONG")
    is_short = direction == "SHORT"

    # Phase-D/AI 与 release 层上限统一取 min（未启用时回退当前 MAX_ADDONS）。
    # 显式传全局值，避免函数默认参数在 import 时绑定后，测试 patch 模块常量不生效。
    eff_max = _position_effective_max_addons(pos, MAX_ADDONS)
    if addons >= eff_max:
        _log(f"[{coin}] 已达最大加仓次数(当前={addons} 上限={eff_max} 基线MAX={MAX_ADDONS})")
        return False

    try:
        from capital_manager import calculate_capital_allocation

        alloc = calculate_capital_allocation()
        if not alloc["recommendations"]["allow_addon"]:
            _log(f"[{coin}] 资金不足, 跳过加仓")
            return False

        params = _get_dynamic_params(client, coin, direction)
        # 开仓时 release spacing 已放大并冻结到 pos["addon_pct"]；旧仓无该字段时回退动态参数。
        addon_pct = pos.get("addon_pct") or params["addon_pct"]
        current_price = params["current_price"]
        if current_price <= 0:
            return False

        # 使用开仓时分配的加仓预算（同时继承入场时 timing_mult，保持整仓尺度一致，与回测同构）
        # 优先用开仓时已计算好的 timing_mult（=score^pow），否则退化自算（兼容老持仓）
        _saved_mult = pos.get("timing_mult")
        if _saved_mult is not None:
            timing_mult = float(_saved_mult)
        else:
            _raw_score = float(pos.get("timing_score", 1.0) or 1.0)
            _pow = float(
                pos.get("timing_size_power", V15_TIMING_SIZE_POWER) or V15_TIMING_SIZE_POWER
            )
            timing_mult = (max(0.0, min(1.0, _raw_score)) ** _pow) if _pow > 0 else 0.0
        timing_mult = max(0.0, min(1.0, timing_mult))
        addon_budgets = [
            pos.get("addon1_usd", 0),
            pos.get("addon2_usd", 0),
            pos.get("addon3_usd", 0),
            pos.get("addon4_usd", 0),
        ]
        addon_usd = addon_budgets[addons] if addons < len(addon_budgets) else 0
        if addon_usd <= 0:
            # 回退到旧比例逻辑（不在此处提前乘 scale，统一在下方乘一次）
            base_margin = alloc["single_position_cost"]["base_usd"]
            addon_usd = base_margin * (addon_pct * (addons + 1)) * timing_mult
        else:
            # 预算来自 alloc 未乘 timing，这里补乘 timing_mult
            addon_usd = addon_usd * timing_mult

        budget_scale = _grid_budget_scale(pos)
        addon_leverage = _position_leverage(pos)
        addon_margin = addon_usd * budget_scale
        addon_notional = addon_margin * addon_leverage

        open_price = pos.get("open_price", pos["entry_price"])
        target_pct = addon_pct * (addons + 1)
        if is_short:
            # 做空：价格上涨才加仓（反向马丁）
            move_pct = (current_price - open_price) / open_price
            if move_pct < target_pct:
                _log(
                    f"[{coin}] 涨幅不足({move_pct:.2%}<{target_pct:.2%}), 跳过加空 (第{addons+1}层)"
                )
                return False
        else:
            # 做多：价格下跌才加仓（经典马丁）
            move_pct = (open_price - current_price) / open_price
            if move_pct < target_pct:
                _log(
                    f"[{coin}] 跌幅不足({move_pct:.2%}<{target_pct:.2%}), 跳过加仓 (第{addons+1}层)"
                )
                return False

        lot_sz, ct_val = get_contract_info(client, inst_id)
        sz = calc_lot_sz(addon_notional, current_price, lot_sz, ct_val)
        if sz < lot_sz:
            _log(f"[{coin}] 加仓数量({sz}张)小于最小单位({lot_sz}张), 跳过")
            return False

        actual_notional = sz * ct_val * current_price
        actual_margin = actual_notional / addon_leverage
        move_label = "涨幅" if is_short else "跌幅"
        _log(
            f"[{coin}] 加仓#{addons+1} {direction} sz={sz}张 price={current_price} 保证金=${actual_margin:.2f} 名义=${actual_notional:.2f} "
            f"开仓价=${open_price:.2f} {move_label}={move_pct:.2%} 预算=${addon_usd:.2f}"
        )

        if AUTO_EXECUTE:
            # 做空加仓: side="sell", pos_side="short"; 做多加仓: side="buy", pos_side="long"
            side = "sell" if is_short else "buy"
            pos_side = "short" if is_short else "long"
            r = _v15_place_order(
                client=client,
                order_reason="v15_addon",
                source_coin=coin,
                inst_id=inst_id,
                side=side,
                sz=sz,
                td_mode="isolated",
                pos_side=pos_side,
            )
            if r.get("ok"):
                pos["addons"] = addons + 1
                pos["entry_price"] = (pos["entry_price"] * pos["sz"] + current_price * sz) / (
                    pos["sz"] + sz
                )
                pos["sz"] += sz
                pos["last_addon_time"] = datetime.now(timezone.utc).isoformat()
                # 名义敞口随加仓更新（净盈亏口径的分母）
                pos["notional_usd"] = (
                    pos["sz"] * float(pos.get("ct_val") or ct_val) * pos["entry_price"]
                )
                _NET_PNL_CACHE.pop(coin, None)
                _log(f"[{coin}] 加仓成功, 总仓位={pos['sz']} 均价=${pos['entry_price']:.2f}")
                tp_pct = pos.get("take_profit_pct", addon_pct)
                sl_price = pos.get("stop_loss_price", params.get("stop_loss_price"))
                _sync_tp_sl_orders(client, coin, pos, pos["entry_price"], tp_pct, sl_price)
                return True
            else:
                _log(f"[{coin}] 加仓失败: {r.get('error', r)}")
                return False
        return False
    except Exception as e:
        _log(f"[{coin}] 加仓异常: {e}")
        return False


def _get_dynamic_params(client, coin, direction="LONG", *, _apply_phase_e: bool = True):
    """获取币种的动态策略参数（止盈、加仓、止损）

    BTC风向标智能模式（§16）：
    - BTC：保留自身MA200/EMA200动态止损
    - 非BTC币种：移除自身MA200止损，止损由BTC风向标状态控制
      → BTC触发SHORT_ALLOWED时平掉非BTC多仓
      → BTC触发LONG_ONLY_FORCE时平掉非BTC空仓

    v2 Point4b: 若 PhaseEGateway 已启用 → 将 addon_pct / tp_pct 用 apply_param_multipliers 调整
                返回键向后兼容（take_profit_pct, addon_pct），新键 phase_e_action 存动作供归档。
    """
    from strategy_params import apply_param_multipliers, get_coin_strategy_params

    params = get_coin_strategy_params(coin, direction)
    if "error" in params:
        raise ValueError(params["error"])

    phase_e_action = None
    if _apply_phase_e:
        egw = _get_phase_e_gateway()
        if egw is not None:
            try:
                s_state = _phase_e_build_s_state(coin, params, pos=None)
                base_for_e = {
                    "addon_pct": float(params.get("addon_pct", 8.0)),
                    "tp_pct": float(params.get("take_profit_pct", params.get("tp_pct", 4.0))),
                }
                phase_e_action = egw.apply_param_multipliers(coin, base_for_e, s_state)
                params = apply_param_multipliers(params, phase_e_action, enforce_absolute=True)
            except Exception as _e:
                _log(f"[{coin}] Phase E apply_param_multipliers 失败(走基线): {_e}")
                phase_e_action = None

    sl = params["stop_loss"]
    vol = params["volatility"]

    # ── BTC风向标智能模式：加密资产非BTC币种移除自身MA200止损 ──
    # 非加密资产（如美股）保留旧版MA200止损
    if coin.upper() != "BTC" and _is_crypto_asset(coin):
        # 非BTC加密币种：不使用自身MA200止损，由BTC风向标状态控制平仓
        # 止损价格设为None，止损触发由check_take_profit中的BTC风向标状态检查处理
        return {
            "current_price": params["current_price"],
            "take_profit_pct": params["take_profit_pct"] / 100,
            "addon_pct": params["addon_pct"] / 100,
            "stop_loss_price": None,
            "stop_loss_pct": None,
            "stop_loss_type": "BTC_WINDVANE",
            "stop_loss_triggered": False,  # 由BTC风向标状态动态判断
            "daily_ma200": sl["daily_ma200"],
            "daily_ema200": sl["daily_ema200"],
            "weekly_ma200": sl["weekly_ma200"],
            "weekly_ema200": sl["weekly_ema200"],
            "above_daily_ma200": sl["above_daily_ma200_close"],
            "above_daily_ema200": sl["above_daily_ema200_close"],
            "above_weekly_ma200": sl["above_weekly_ma200_close"],
            "above_weekly_ema200": sl["above_weekly_ema200_close"],
            "last_daily_close": params.get("last_daily_close"),
            "last_weekly_close": params.get("last_weekly_close"),
            "volatility": vol,
            "elder_ray": params.get("elder_ray"),
            "klines_4h": params.get("klines_4h"),
        }

    # BTC：保留自身MA200/EMA200动态止损
    return {
        "current_price": params["current_price"],
        "take_profit_pct": params["take_profit_pct"] / 100,
        "addon_pct": params["addon_pct"] / 100,
        "stop_loss_price": sl["stop_loss_price"],
        "stop_loss_pct": sl["stop_loss_pct"],
        "stop_loss_type": sl["stop_type"],
        "stop_loss_triggered": sl["is_triggered"],
        "daily_ma200": sl["daily_ma200"],
        "daily_ema200": sl["daily_ema200"],
        "weekly_ma200": sl["weekly_ma200"],
        "weekly_ema200": sl["weekly_ema200"],
        "above_daily_ma200": sl["above_daily_ma200_close"],
        "above_daily_ema200": sl["above_daily_ema200_close"],
        "above_weekly_ma200": sl["above_weekly_ma200_close"],
        "above_weekly_ema200": sl["above_weekly_ema200_close"],
        "last_daily_close": params.get("last_daily_close"),
        "last_weekly_close": params.get("last_weekly_close"),
        "volatility": vol,
        "elder_ray": params.get("elder_ray"),
        "klines_4h": params.get("klines_4h"),
        "phase_e_action": phase_e_action,
    }


def _is_rate_limit_error(resp) -> bool:
    """判断 place_order 响应是否为限流类错误（OKX sCode=50011 / HTTP 429）。

    兼容两种返回结构：客户端把 sCode 放在 raw.data[0]，或直接放在 error 字段。
    """
    try:
        text = json.dumps(resp, default=str).lower()
    except Exception:
        text = str(resp).lower()
    return ("50011" in text) or ("rate limit" in text) or ("429" in text)


def _submit_addon_grid_order(client, coin, tier, *, inst_id, side, sz, px, pos_side):
    """提交单档加仓网格限价单（T8：仅 50011/429 退避重试，最多 2 次）。

    Returns:
        (place_order 响应, 已重试次数)
    """
    kwargs = {
        "inst_id": inst_id,
        "side": side,
        "ord_type": "limit",
        "sz": sz,
        "px": px,
        "td_mode": "isolated",
        "pos_side": pos_side,
        "tag": "v15addongrid",
        "reason": f"v15_martin_addon_grid_{tier}",
    }
    r = client.place_order(**kwargs)
    retries = 0
    while (
        not (r.get("ok") or r.get("ord_id"))
        and _is_rate_limit_error(r)
        and retries < len(V15_ADDON_GRID_RETRY_BACKOFF_S)
    ):
        backoff_s = V15_ADDON_GRID_RETRY_BACKOFF_S[retries]
        retries += 1
        _log(f"[{coin}] 加仓网格#{tier} 限流(sCode=50011), {backoff_s}s 后第 {retries} 次重试")
        time.sleep(backoff_s)
        r = client.place_order(**kwargs)
    return r, retries


def _place_addon_grid_orders(client, coin, pos):
    """开仓时预挂4档加仓限价单（马丁网格，1首单+4加仓=总5单）

    做多：在开仓价下方 -8%/-16%/-24%/-32% 挂买入限价单
    做空：在开仓价上方 +8%/+16%/+24%/+32% 挂卖出限价单

    每档加仓数量按金字塔资金分配（addon1_usd/addon2_usd/addon3_usd/addon4_usd）计算。
    挂单 ord_id 记录到 pos["addon_grid"] 供轮询时检查与调整。

    Args:
        client: OKX 客户端
        coin: 币种
        pos: 持仓信息 dict（含 open_price, direction, addon*_usd, inst_id）
    """
    if not AUTO_EXECUTE:
        return

    # 币种守卫：V15 与其它策略共用实盘账户，外部策略（如 11-易经 BCRM2.0）开的
    # 非 V15 币种持仓会被 capital_manager 误识别为自有持仓并挂加仓网格单，
    # 因此只允许 V15 币种池内的币种挂网格（大小写不敏感）。
    if coin.upper() not in {c.upper() for c in _RAW_COINS}:
        _log(f"[{coin}] 非 V15 币种池，跳过加仓网格挂单")
        return

    inst_id = pos["inst_id"]

    # 挂新单前，撤掉该币种遗留的加仓网格限价单（防止重复挂单）
    _existing_grid = pos.get("addon_grid", [])
    if _existing_grid:
        try:
            _cancel_addon_grid_orders(client, coin, pos)
            _log(f"[{coin}] 开仓挂单前清理旧加仓网格 ({len(_existing_grid)} 档)")
        except Exception as _e:
            _log(f"[{coin}] 开仓前清理旧挂单异常: {_e}")

    direction = pos.get("direction", "LONG")
    is_short = direction == "SHORT"
    open_price = pos.get("open_price", pos.get("entry_price", 0))
    if open_price <= 0:
        return

    addon_pct = pos.get("addon_pct", ADDON_PCT)
    addon_budgets = [
        pos.get("addon1_usd", 0),
        pos.get("addon2_usd", 0),
        pos.get("addon3_usd", 0),
        pos.get("addon4_usd", 0),
    ]
    budget_scale = _grid_budget_scale(pos)
    grid_leverage = _position_leverage(pos)
    # 继承入场时 timing_mult：整组加仓预算同比例缩放（与回测 v15_backtest.py L2214-L2220 同构）
    _saved_mult = pos.get("timing_mult")
    if _saved_mult is not None:
        timing_mult = float(_saved_mult)
    else:
        _raw_score = float(pos.get("timing_score", 1.0) or 1.0)
        _pow = float(pos.get("timing_size_power", V15_TIMING_SIZE_POWER) or V15_TIMING_SIZE_POWER)
        timing_mult = (max(0.0, min(1.0, _raw_score)) ** _pow) if _pow > 0 else 0.0
    timing_mult = max(0.0, min(1.0, timing_mult))

    lot_sz, ct_val = get_contract_info(client, inst_id)
    pos_side = "short" if is_short else "long"
    side = "buy" if not is_short else "sell"  # 做多加仓=买入, 做空加仓=卖出

    # Phase-D/AI 与 release 层上限统一取 min（未启用时回退当前 MAX_ADDONS）。
    # 显式传全局值，避免函数默认参数在 import 时绑定后，测试 patch 模块常量不生效。
    eff_max = _position_effective_max_addons(pos, MAX_ADDONS)

    grid_orders = []
    for i in range(eff_max):
        addon_usd_raw = addon_budgets[i] if i < len(addon_budgets) else 0
        if addon_usd_raw <= 0:
            continue
        # 补乘 timing_mult：capital_manager 给出的 addon*_usd 是基线预算，尚未考虑时机缩放
        addon_usd = addon_usd_raw * timing_mult
        addon_margin = addon_usd * budget_scale
        addon_notional = addon_margin * grid_leverage
        # 第 i 档触发价格：开仓价下跌 (i+1)*addon_pct（做多）/ 上涨（做空）
        trigger_pct = addon_pct * (i + 1)
        if is_short:
            grid_px = open_price * (1 + trigger_pct)
        else:
            grid_px = open_price * (1 - trigger_pct)
        if grid_px <= 0:
            continue
        sz = calc_lot_sz(addon_notional, grid_px, lot_sz, ct_val)
        if sz < lot_sz:
            _log(
                f"[{coin}] 加仓网格#{i+1} 数量({sz}张)<最小单位({lot_sz}张), 跳过挂单 (timing_mult={timing_mult:.3f})"
            )
            continue
        # T8: 档间节流（OKX 单合约下单频率上限约 10req/2s），首档不等待
        if i > 0:
            time.sleep(V15_ADDON_GRID_INTERVAL_MS / 1000.0)
        r, retries = _submit_addon_grid_order(
            client,
            coin,
            i + 1,
            inst_id=inst_id,
            side=side,
            sz=sz,
            px=grid_px,
            pos_side=pos_side,
        )
        if r.get("ok") or r.get("ord_id"):
            ord_id = r.get("ord_id") or (r.get("raw") or {}).get("data", [{}])[0].get("ordId")
            grid_orders.append(
                {
                    "tier": i + 1,
                    "ord_id": ord_id,
                    "px": grid_px,
                    "sz": sz,
                    "addon_usd": addon_usd,
                    "trigger_pct": trigger_pct,
                    "status": "pending",
                    "retries": retries,
                }
            )
            _log(
                f"[{coin}] 加仓网格#{i+1} 挂单成功 {direction} {side} "
                f"sz={sz}张 px=${grid_px:.4f} ({trigger_pct*100:.0f}%档) "
                f"预算=${addon_usd:.2f} ord_id={ord_id} 重试={retries}"
            )
        else:
            _log(
                f"[{coin}] 加仓网格#{i+1} 挂单失败(addon_grid_failed, 重试={retries}): "
                f"{r.get('error', r)}"
            )
            grid_orders.append(
                {
                    "tier": i + 1,
                    "ord_id": None,
                    "px": grid_px,
                    "sz": sz,
                    "addon_usd": addon_usd,
                    "trigger_pct": trigger_pct,
                    "status": "failed",
                    "retries": retries,
                    "event": "addon_grid_failed",
                    "error": str(r.get("error") or r.get("raw") or r),
                }
            )

    pos["addon_grid"] = grid_orders


def _check_addon_grid_status(client, coin, pos):
    """轮询时检查加仓网格挂单状态并动态调整

    1. 查询 OKX 未成交订单，对比 pos["addon_grid"] 每档状态
    2. 已成交档位 → 更新持仓（addons++, entry_price, sz），同步 TP/SL
    3. 未成交但价格偏离 → 撤旧单重挂（动态调整）
    4. 返回已成交的档位数（供 execute_addon 判断是否跳过）

    Returns:
        int: 本次轮询新成交的加仓档数
    """
    if not AUTO_EXECUTE:
        return 0

    grid = pos.get("addon_grid")
    if not grid:
        return 0

    inst_id = pos["inst_id"]
    direction = pos.get("direction", "LONG")
    is_short = direction == "SHORT"
    open_price = pos.get("open_price", pos.get("entry_price", 0))
    addon_pct = pos.get("addon_pct", ADDON_PCT)

    # 查询当前未成交订单
    pending_r = client.get_pending_orders(inst_id)
    pending_ord_ids = set()
    if pending_r.get("ok"):
        for o in pending_r.get("orders", []):
            pending_ord_ids.add(o.get("ord_id"))

    new_filled = 0
    for entry in grid:
        tier = entry["tier"]
        ord_id = entry.get("ord_id")
        status = entry.get("status", "pending")

        if status in ("filled", "cancelled", "failed"):
            continue

        # 判断挂单是否已成交：ord_id 不在未成交列表中 = 已成交或已撤销
        if ord_id and ord_id not in pending_ord_ids:
            # 查询订单最终状态
            ord_r = client.get_order(inst_id, ord_id)
            if ord_r.get("ok"):
                state_code = ord_r.get("state", "")
                filled_sz = ord_r.get("filled_sz", 0)
                avg_px = ord_r.get("avg_px", 0)
                if state_code == "filled" and filled_sz > 0:
                    # 已成交 → 更新持仓
                    old_sz = pos["sz"]
                    old_entry = pos["entry_price"]
                    pos["addons"] = pos.get("addons", 0) + 1
                    pos["entry_price"] = (old_entry * old_sz + avg_px * filled_sz) / (
                        old_sz + filled_sz
                    )
                    pos["sz"] += filled_sz
                    pos["last_addon_time"] = datetime.now(timezone.utc).isoformat()
                    pos["notional_usd"] = (
                        pos["sz"] * float(pos.get("ct_val") or 1.0) * pos["entry_price"]
                    )
                    _NET_PNL_CACHE.pop(coin, None)
                    entry["status"] = "filled"
                    entry["fill_px"] = avg_px
                    new_filled += 1
                    _log(
                        f"[{coin}] 加仓网格#{tier} 限价单已成交 "
                        f"sz={filled_sz}张 px=${avg_px:.4f} 总仓位={pos['sz']} 均价=${pos['entry_price']:.4f}"
                    )
                    # 同步 TP/SL（均价变化后需更新）
                    tp_pct = pos.get("take_profit_pct", addon_pct)
                    sl_price = pos.get("stop_loss_price", 0)
                    _sync_tp_sl_orders(
                        client,
                        coin,
                        pos,
                        pos["entry_price"],
                        tp_pct,
                        sl_price,
                        current_price=pos.get("entry_price"),
                    )
                    continue
                elif state_code in ("canceled", "cancelled"):
                    entry["status"] = "cancelled"
                    _log(f"[{coin}] 加仓网格#{tier} 挂单已撤销(交易所侧), 跳过")
                    continue

        # 未成交的挂单 → 检查是否需要动态调整价格
        # 调整条件：当前价格已越过挂单价格（应该已成交但未成交）或偏离过大
        if status == "pending" and ord_id:
            try:
                params = _get_dynamic_params(client, coin, direction)
                params["current_price"]
                grid_px = entry.get("px", 0)
                trigger_pct = entry.get("trigger_pct", addon_pct * tier)
                # 期望触发价（基于开仓价）
                if is_short:
                    expected_px = open_price * (1 + trigger_pct)
                else:
                    expected_px = open_price * (1 - trigger_pct)
                # 价格偏离超过 2% → 撤旧单重挂
                if grid_px > 0 and abs(grid_px - expected_px) / expected_px > 0.02:
                    cr = client.cancel_order(inst_id, ord_id)
                    if cr.get("ok"):
                        _log(
                            f"[{coin}] 加仓网格#{tier} 价格偏离, 撤单重挂 "
                            f"旧=${grid_px:.4f} 期望=${expected_px:.4f}"
                        )
                        # 重新计算数量并挂单（entry.addon_usd 已含 timing 缩放）
                        addon_usd = entry.get("addon_usd", 0)
                        budget_scale = _grid_budget_scale(pos)
                        grid_leverage = _position_leverage(pos)
                        lot_sz, ct_val = get_contract_info(client, inst_id)
                        addon_notional = addon_usd * budget_scale * grid_leverage
                        new_sz = calc_lot_sz(addon_notional, expected_px, lot_sz, ct_val)
                        if new_sz >= lot_sz:
                            side = "sell" if is_short else "buy"
                            pos_side = "short" if is_short else "long"
                            r = client.place_order(
                                inst_id=inst_id,
                                side=side,
                                ord_type="limit",
                                sz=new_sz,
                                px=expected_px,
                                td_mode="isolated",
                                pos_side=pos_side,
                                tag="v15_addon_grid",
                                reason=f"v15_martin_addon_grid_{tier}_adjust",
                            )
                            if r.get("ok") or r.get("ord_id"):
                                new_ord_id = r.get("ord_id") or r.get("data", {}).get("ordId")
                                entry["ord_id"] = new_ord_id
                                entry["px"] = expected_px
                                entry["sz"] = new_sz
                                _log(
                                    f"[{coin}] 加仓网格#{tier} 重挂成功 "
                                    f"sz={new_sz}张 px=${expected_px:.4f} ord_id={new_ord_id}"
                                )
                            else:
                                entry["status"] = "failed"
                                _log(f"[{coin}] 加仓网格#{tier} 重挂失败: {r.get('error', r)}")
                    else:
                        _log(f"[{coin}] 加仓网格#{tier} 撤单失败: {cr.get('error', cr)}")
            except Exception as e:
                _log(f"[{coin}] 加仓网格#{tier} 状态检查异常: {e}")

    return new_filled


def _cancel_addon_grid_orders(client, coin, pos):
    """平仓时撤销所有未成交的加仓网格限价单"""
    if not AUTO_EXECUTE:
        return
    grid = pos.get("addon_grid")
    if not grid:
        return
    inst_id = pos["inst_id"]
    for entry in grid:
        if entry.get("status") == "pending" and entry.get("ord_id"):
            try:
                cr = client.cancel_order(inst_id, entry["ord_id"])
                if cr.get("ok"):
                    entry["status"] = "cancelled"
                    _log(f"[{coin}] 加仓网格#{entry['tier']} 平仓撤单成功")
                else:
                    msg = str(cr.get("error", cr))
                    # 手动撤单/已成交/已撤销：订单不存在属终态，标记为已撤销而非持续 pending
                    if "does not exist" in msg.lower() or "already" in msg.lower():
                        entry["status"] = "cancelled"
                        _log(f"[{coin}] 加仓网格#{entry['tier']} 撤单跳过(订单已不存在): {msg}")
                    else:
                        _log(f"[{coin}] 加仓网格#{entry['tier']} 平仓撤单失败: {msg}")
            except Exception as e:
                _log(f"[{coin}] 加仓网格#{entry['tier']} 平仓撤单异常: {e}")


def _grid_gap_total(audit) -> int:
    """汇总网格缺口总数（缺失+孤儿+重复），供链路日志与监控消费。"""
    total = 0
    for v in (audit or {}).values():
        total += int(v.get("missing") or 0) + int(v.get("orphan") or 0) + int(v.get("dup") or 0)
    return total


def _grid_env_mismatch(client, pending_entries) -> bool:
    """state 记录的挂单通道与当前客户端通道是否不一致（paper ↔ 实盘）。

    本地 paper 进程与云端实盘进程共用同一份 state 时会互相覆盖：paper 客户端查不到
    实盘 ord_id，实盘客户端也查不到 ``paper_lmt_*``，此时逐档比对必然得出「全量缺失 +
    全量孤儿」的假缺口。判定不一致时巡检直接跳过，只记日志，不告警。
    """
    is_paper_client = "paper" in type(client).__name__.lower()
    for e in pending_entries:
        oid = str(e.get("ord_id") or "")
        if not oid:
            continue
        if is_paper_client != oid.startswith("paper_"):
            return True
    return False


def _audit_addon_grid(client, state, *, now=None) -> Dict[str, Dict[str, Any]]:
    """加仓网格挂单一致性巡检（P1-①）：应挂 vs 实挂、缺失、孤儿、重复。

    口径：
    - 范围（范围守卫）：只巡检当前交易池 ``COINS`` 内的币；白名单/币种池外的遗留仓
      （如已移出白名单的 SOL）不纳入巡检，其挂单/退出一律走正常退出管理
    - 通道（环境守卫）：state 里的 ord_id 体系与客户端不一致（paper ↔ 实盘）时跳过巡检，
      该场景无法得到可比对的实挂结果，比对只会产生假缺口
    - expected（应挂）：``pos["addon_grid"]`` 中 ``status=pending``、已有 ord_id 且
      ``tier <= 当前有效档数`` 的档数；有效档数 = min(``MAX_ADDONS``, ``ai_effective_max_addons``)
    - stale（残留）：超出当前有效档数的 pending 档（配置从 4 档改 3 档后的历史残留），
      不计入缺口；若这些单子仍挂在交易所，会以孤儿形式暴露（需撤单）
    - actual（实挂）：交易所 orders-pending 中该币加仓方向、加仓价位一侧的限价单数
    - missing（缺失）：应挂但交易所查不到该 ord_id（挂单被外部撤/丢单）
    - orphan（孤儿）：交易所挂着、本地网格里没有的加仓单（撤单失败/换仓残留）
    - dup（重复）：本地网格同一 ord_id 出现在多档

    只读巡检：不撤单、不改单、不动持仓；任何异常都吞掉并返回已得结果。
    """
    audit: Dict[str, Dict[str, Any]] = {}
    positions = state.get("positions") or {}
    if not positions:
        return audit
    now_ts = time.time() if now is None else now
    ttl = get_config_float("V15_GRID_AUDIT_ALERT_HOURS", 6.0) * 3600
    pool = {str(c).upper() for c in COINS}

    for coin, pos in positions.items():
        try:
            grid = pos.get("addon_grid") or []
            inst_id = pos.get("inst_id")
            if not inst_id:
                continue
            if str(coin).upper() not in pool:
                if coin not in _GRID_POOL_SKIP_LOGGED:
                    _GRID_POOL_SKIP_LOGGED.add(coin)
                    _log(f"[网格巡检][{coin}] 非当前交易池币种(白名单外遗留仓)，跳过巡检")
                continue

            pending_entries = [e for e in grid if e.get("status") == "pending" and e.get("ord_id")]
            if _grid_env_mismatch(client, pending_entries):
                if coin not in _GRID_ENV_SKIP_LOGGED:
                    _GRID_ENV_SKIP_LOGGED.add(coin)
                    _log(
                        f"[网格巡检][{coin}] state 挂单通道({type(client).__name__})与网格 ord_id 不同源，"
                        f"跳过巡检（paper/实盘混跑不做比对）"
                    )
                continue

            r = client.get_pending_orders(inst_id)
            if not r.get("ok"):
                continue

            is_short = str(pos.get("direction") or "LONG").upper() == "SHORT"
            addon_side = "sell" if is_short else "buy"
            pos_side = "short" if is_short else "long"
            open_price = float(pos.get("open_price") or pos.get("entry_price") or 0)
            addon_pct = float(pos.get("addon_pct") or ADDON_PCT)

            # 有效档数：AI/Phase-D 与 release 缩档上限取 min；配置缩档后更深档属历史残留。
            eff_max = _position_effective_max_addons(pos)
            in_scope = [e for e in pending_entries if int(e.get("tier") or 0) <= eff_max]
            stale = len(pending_entries) - len(in_scope)
            expected_ids = [str(e.get("ord_id")) for e in in_scope]
            failed = sum(1 for e in grid if e.get("status") == "failed")

            actual_ids = set()
            for o in r.get("orders") or []:
                if str(o.get("ord_type") or "").lower() != "limit":
                    continue
                if str(o.get("side") or "").lower() != addon_side:
                    continue
                if str(o.get("pos_side") or "net").lower() not in (pos_side, "net"):
                    continue
                px = float(o.get("px") or 0)
                tagged = "addon" in str(o.get("tag") or "").lower()
                price_in_grid = False
                if open_price > 0 and px > 0:
                    if is_short:
                        price_in_grid = px >= open_price * (1 + addon_pct * 0.5)
                    else:
                        price_in_grid = px <= open_price * (1 - addon_pct * 0.5)
                if not (tagged or price_in_grid):
                    continue
                actual_ids.add(str(o.get("ord_id")))

            expected_set = set(expected_ids)
            missing = [oid for oid in expected_ids if oid not in actual_ids]
            orphan = [oid for oid in actual_ids if oid not in expected_set]
            dup = len(expected_ids) - len(expected_set)
            if not grid and not actual_ids:
                continue  # 无网格记录且交易所无加仓单（旧持仓/网格全成交）：不记不告警

            audit[coin] = {
                "planned": len(grid),
                "expected": len(expected_ids),
                "actual": len(actual_ids),
                "failed": failed,
                "stale": stale,
                "missing": len(missing),
                "orphan": len(orphan),
                "dup": dup,
            }

            gap = len(missing) + len(orphan) + dup
            if gap <= 0:
                _GRID_ALERT_DEDUP.pop(coin, None)  # 缺口修复 → 允许下次重新告警
                continue
            sig = f"e{len(expected_ids)}a{len(actual_ids)}m{len(missing)}o{len(orphan)}d{dup}"
            prev = _GRID_ALERT_DEDUP.get(coin) or {}
            same_sig = prev.get("sig") == sig
            if same_sig and (now_ts - float(prev.get("ts") or 0)) < ttl:
                continue  # 同一缺口 TTL 内已告警过
            _GRID_ALERT_DEDUP[coin] = {"sig": sig, "ts": now_ts}
            details = {
                "应挂档数": len(expected_ids),
                "实挂档数": len(actual_ids),
                "缺失": len(missing),
                "孤儿单": len(orphan),
                "重复": dup,
                "挂单失败档": failed,
                "历史残留档": stale,
                "缺失ordId": ",".join(missing) or "-",
                "孤儿ordId": ",".join(orphan) or "-",
                "方向": "SHORT" if is_short else "LONG",
            }
            level = "critical" if (len(missing) + len(orphan)) >= 2 else "warning"
            _feishu_alert_v15(
                "monitor",
                level,
                f"⚠️ {coin} 加仓网格不一致：应挂{len(expected_ids)}/实挂{len(actual_ids)}，"
                f"缺失{len(missing)} 孤儿{len(orphan)} 重复{dup}",
                details,
            )
            _log(f"[网格巡检][{coin}] 不一致 {sig} 详情={details}")
        except Exception as e:
            _log(f"[网格巡检][{coin}] 跳过(异常): {e}")

    return audit


def _refresh_grid_audit(client, state) -> Dict[str, Dict[str, Any]]:
    """每轮刷新 ``_CYCLE_GRID_AUDIT``（供 _emit_chain_record 落盘），异常不影响交易。"""
    global _CYCLE_GRID_AUDIT
    try:
        _CYCLE_GRID_AUDIT = _audit_addon_grid(client, state) if AUTO_EXECUTE else {}
    except Exception as e:
        _CYCLE_GRID_AUDIT = {}
        _log(f"[网格巡检] 整体异常(忽略): {e}")
    return _CYCLE_GRID_AUDIT


def _sync_tp_sl_orders(client, coin, pos, entry_price, tp_pct, sl_price, current_price=None):
    """同步设置/更新 OCO 止盈止损条件单

    开仓后立即调用，加仓后再次调用（先取消旧单，再下新单）。
    挂单止盈止损 + 软件监控止盈止损双重保障。

    Args:
        client: OKX 客户端
        coin: 币种
        pos: 持仓信息 dict
        entry_price: 当前均价
        tp_pct: 止盈比例（小数，如 0.04 = 4%）
        sl_price: 止损价格（None 表示不设止损）
        current_price: 当前市场价（用于防止SL秒触发；
                       LONG时 sl_price >= current_price → 只挂TP不挂SL）
    """
    if not AUTO_EXECUTE:
        return

    inst_id = pos["inst_id"]
    direction = pos.get("direction", "LONG")
    is_short = direction == "SHORT"
    pos_side = "short" if is_short else "long"
    tp_profile = _resolve_pos_tp_profile(pos, coin)
    tp_pos = dict(pos)
    tp_pos.setdefault("take_profit_pct", tp_pct)

    try:
        # 止盈价：按该仓冻结的 profile 与持仓时长做衰减，和软件门控/回测同一函数。
        tp_price = _tp_target_price_for_pos(tp_pos, entry_price, tp_profile)
        effective_tp_pct = _effective_tp_pct(tp_pos, tp_profile)

        # 先取消旧的条件单，避免多单冲突
        client.cancel_algo_orders(inst_id)

        # 止损价校验：必须与方向一致，且不能在当前价上方（LONG）/下方（SHORT）
        valid_sl = sl_price is not None and sl_price > 0
        if valid_sl:
            if is_short and sl_price <= entry_price:
                valid_sl = False
            elif not is_short and sl_price >= entry_price:
                valid_sl = False

        # 防SL秒触发：SL在当前价上方（LONG）或下方（SHORT）时不挂SL
        if valid_sl and current_price is not None and current_price > 0:
            if not is_short and sl_price >= current_price:
                _log(
                    f"[{coin}] SL={sl_price:.4f} >= 当前价={current_price:.4f}，"
                    f"SL在当前价上方→跳过SL只挂TP（防止OCO秒触发）"
                )
                valid_sl = False
            elif is_short and sl_price <= current_price:
                _log(
                    f"[{coin}] SL={sl_price:.4f} <= 当前价={current_price:.4f}，"
                    f"SL在当前价下方→跳过SL只挂TP（防止OCO秒触发）"
                )
                valid_sl = False

        if valid_sl:
            r = client.place_stop_loss_take_profit(
                inst_id=inst_id,
                pos_side=pos_side,
                stop_loss_px=sl_price,
                take_profit_px=tp_price,
                sz=pos["sz"],
                reason=f"v15_{direction.lower()}_tp_sl_sync",
            )
            if r.get("ok"):
                _log(
                    f"[{coin}] {direction} OCO止盈止损挂单成功 "
                    f"TP=${tp_price:.4f}({effective_tp_pct:.2%}) "
                    f"SL=${sl_price:.4f} sz={pos['sz']}"
                )
            else:
                _log(f"[{coin}] {direction} OCO止盈止损挂单失败: {r.get('error', r)}")
        else:
            # 止损价无效时，只挂止盈单
            r = client.place_stop_loss_take_profit(
                inst_id=inst_id,
                pos_side=pos_side,
                take_profit_px=tp_price,
                sz=pos["sz"],
                reason=f"v15_{direction.lower()}_tp_only",
            )
            if r.get("ok"):
                _log(
                    f"[{coin}] {direction} 仅止盈挂单成功 "
                    f"TP=${tp_price:.4f}({effective_tp_pct:.2%}) sz={pos['sz']}"
                )
            else:
                _log(f"[{coin}] {direction} 仅止盈挂单失败: {r.get('error', r)}")
    except Exception as e:
        _log(f"[{coin}] 止盈止损挂单异常: {e}")


def _update_tp_sl_dynamic(client, coin, pos):
    """每次轮询动态检查并更新止盈止损挂单

    当止盈/止损价格发生显著变化时（如动态止损线移动），
    重新同步挂单，确保挂单与策略计算一致。

    变化阈值：止损价变动 > 0.5% 或止盈价变动 > 0.5% 时才更新，避免频繁撤单。
    """
    if not AUTO_EXECUTE:
        return

    direction = pos.get("direction", "LONG")
    try:
        params = _get_dynamic_params(client, coin, direction)
        current_price = params["current_price"]
        tp_profile = _resolve_pos_tp_profile(pos, coin)
        # 挂单 TP 与判定口径一致：该仓 profile 硬边界 + 时间衰减（只降不升）
        tp_pct = _effective_tp_pct(pos, tp_profile)
        sl_price = params["stop_loss_price"]
        # ── SL回退保护（2026-09-01补丁）：当params算不出SL（如MA200历史不足），
        #    但pos中已有有效非风向标SL（如手动设置的日MA128），则保留现有SL不撤销。─
        if sl_price is None:
            _pos_sl = pos.get("stop_loss_price")
            _pos_sl_type = pos.get("stop_loss_type")
            if (
                _pos_sl is not None
                and isinstance(_pos_sl, (int, float))
                and _pos_sl > 0
                and _pos_sl_type
                and _pos_sl_type not in ("BTC_WINDVANE",)
            ):
                _log(f"[{coin}] 动态SL计算为None，保留持仓中的手动SL {_pos_sl_type} @{_pos_sl}")
                sl_price = _pos_sl
        if current_price <= 0:
            return

        # BTC风向标智能模式：非BTC加密币种无MA200止损价格，跳过止损更新
        use_btc_windvane = pos.get("use_btc_windvane", False)
        if use_btc_windvane and sl_price is None:
            # 仅检查止盈价是否需要更新
            entry_price = pos["entry_price"]
            last_tp = pos.get("last_tp_price")
            current_tp = _tp_target_price_for_pos(pos, entry_price, tp_profile)
            if last_tp is None or (last_tp > 0 and abs(current_tp - last_tp) / last_tp > 0.005):
                _sync_tp_sl_orders(client, coin, pos, entry_price, tp_pct, None)
                pos["last_tp_price"] = current_tp
            return

        entry_price = pos["entry_price"]
        last_sl = pos.get("last_sl_price")
        last_tp = pos.get("last_tp_price")

        # 计算当前止盈价（同一 profile 衰减函数）
        current_tp = _tp_target_price_for_pos(pos, entry_price, tp_profile)

        # 判断是否需要更新
        need_update = False
        if last_sl is None or last_tp is None:
            need_update = True
        else:
            if sl_price and last_sl and last_sl > 0:
                sl_change = abs(sl_price - last_sl) / last_sl
                if sl_change > 0.005:
                    need_update = True
            elif (sl_price is None) != (last_sl is None):
                need_update = True
            if last_tp and last_tp > 0:
                tp_change = abs(current_tp - last_tp) / last_tp
                if tp_change > 0.005:
                    need_update = True

        if need_update:
            _sync_tp_sl_orders(
                client, coin, pos, entry_price, tp_pct, sl_price, current_price=current_price
            )
            pos["last_sl_price"] = sl_price
            pos["last_tp_price"] = current_tp
    except Exception as e:
        _log(f"[{coin}] 动态更新止盈止损异常: {e}")


# ══════════════════════════════════════════════════════════════════════════
# 资产级止盈 profile + 净盈利口径
#   1) 平仓门槛用净盈亏 USDT = upl + 已实现 + 手续费 + 资金费，不用名义涨幅
#   2) 加密：上限 8%、衰减下限 4%，24–72h 线性衰减
#      美股代币：初始/上限 5%、衰减下限 2%，24–72h 线性衰减（2026-12-31 用户确认）
#   3) 必须净盈利 > 0 才允许盈利类平仓（止盈/移动止盈/风向标/分层超时/FIX-B/13域钩子）
#   4) profile 在开仓时写入 state；缺 profile 的旧仓固定走 legacy 4%–8% 曲线，不批量改单
# ══════════════════════════════════════════════════════════════════════════
TP_CAP_PCT = get_config_float("TP_CAP_PCT", 0.08)
TP_FLOOR_PCT = get_config_float("TP_FLOOR_PCT", 0.04)
TP_DECAY_START_HOURS = get_config_float("TP_DECAY_START_HOURS", 24.0)
TP_DECAY_END_HOURS = get_config_float("TP_DECAY_END_HOURS", 72.0)

STOCK_TP_BASE_PCT = get_config_float("V15_STOCK_TP_BASE_PCT", 0.05)
STOCK_TP_CAP_PCT = get_config_float("V15_STOCK_TP_CAP_PCT", 0.05)
STOCK_TP_FLOOR_PCT = get_config_float("V15_STOCK_TP_FLOOR_PCT", 0.02)
STOCK_TP_DECAY_START_HOURS = get_config_float("V15_STOCK_TP_DECAY_START_HOURS", 24.0)
STOCK_TP_DECAY_END_HOURS = get_config_float("V15_STOCK_TP_DECAY_END_HOURS", 72.0)

ASSET_TP_PROFILE_SCHEMA = _PROVIDER_TP_PROFILE_SCHEMA
LEGACY_TP_PROFILE_SCHEMA = _PROVIDER_LEGACY_TP_PROFILE_SCHEMA
# 旧仓缺 profile 时使用不可变的历史口径；即使全局/资产配置后续调整也不追溯。
_LEGACY_TP_PROFILE = (
    _provider_legacy_tp_profile()
    if _provider_legacy_tp_profile is not None
    else {
        "profile_schema": LEGACY_TP_PROFILE_SCHEMA,
        "asset_class": "crypto",
        "initial_mode": "dynamic",
        "base_pct": 0.04,
        "floor_pct": 0.04,
        "cap_pct": 0.08,
        "decay_start_hours": 24.0,
        "decay_end_hours": 72.0,
    }
)

_TAKER_FEE_PCT = 0.0005  # 交易所无手续费字段时的估算值（双边各一次）
_FUNDING_PCT_PER_8H = 0.0001  # 资金费估算值（每 8h）
_NET_PNL_CACHE = {}


def _canonical_asset_class(coin_or_class: str | None) -> str:
    return _provider_canonical_asset_class(coin_or_class)


def _load_cycle_assessment_payload() -> Dict[str, Any] | None:
    """读取可选的 6-TRADING cycle_assessment.v1 JSON；任何异常均回退内置评估器。"""

    raw_path = str(
        get_config(
            "V15_CYCLE_ASSESSMENT_FILE",
            str(STATE_FILE.parent / "cycle_assessment.json"),
        )
        or ""
    ).strip()
    if not raw_path:
        return None
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    try:
        from cycle_assessment_client import load_cycle_assessment

        loaded = load_cycle_assessment(path)
        if loaded.get("read_error"):
            _log(
                "[风险执行层] 6T cycle_assessment 读取/解析失败，回退内置评估器: "
                f"{loaded.get('read_error')}"
            )
        payload = loaded.get("payload")
        return payload if isinstance(payload, dict) else None
    except Exception as exc:
        _log(f"[风险执行层] 6T cycle_assessment 读取失败，回退内置评估器: {exc}")
        return None


_CLASS_LEADER_RISK_CACHE: Dict[str, Dict[str, Any]] = {}


def _evaluate_single_leader_risk(
    client,
    asset_class: str,
    leader_symbol: str,
    *,
    ttl_sec: int | None = None,
    as_of_ms: int | None = None,
) -> Dict[str, Any] | None:
    """评估单个类别龙头风险带；带进程内 TTL 缓存。"""

    klass = str(asset_class or "").strip().lower()
    leader = str(leader_symbol or "").strip().upper()
    if not leader:
        return None

    now_ms = int(as_of_ms or time.time() * 1000)
    try:
        ttl = int(
            ttl_sec if ttl_sec is not None else get_config_int("V15_LEADER_RISK_TTL_SEC", 1800)
        )
    except Exception:
        ttl = 1800

    cache_key = f"{klass}:{leader}"
    cached = _CLASS_LEADER_RISK_CACHE.get(cache_key)
    if cached and ttl > 0 and now_ms - int(cached.get("cached_at_ms") or 0) <= ttl * 1000:
        return cached.get("risk")

    try:
        from martin_risk_evaluator import (
            evaluate_risk_bundle,
            load_risk_evaluator_config,
        )
        from okx_market_data import fetch_risk_index_candle_bundle
        from strategy_params import fetch_daily_klines, fetch_weekly_klines

        if client is None:
            return None
        inst_id = to_swap(leader)
        daily = fetch_daily_klines(client, inst_id, 251)
        weekly = fetch_weekly_klines(client, inst_id, 201)
        price = None
        if daily:
            try:
                price = float(daily[-1].get("c"))
            except (TypeError, ValueError):
                price = None
        eval_cfg = load_risk_evaluator_config()
        index_bundle = fetch_risk_index_candle_bundle(
            leader,
            swap_daily=daily or [],
            swap_weekly=weekly or [],
            range_window_bars=eval_cfg.range_window_bars,
            daily_lookback=eval_cfg.daily_lookback,
            min_weekly_bars=eval_cfg.min_weekly_bars,
        )
        risk = evaluate_risk_bundle(
            leader,
            daily_candles=daily,
            weekly_candles=weekly,
            index_daily_candles=index_bundle.get("index_daily_candles"),
            index_weekly_candles=index_bundle.get("index_weekly_candles"),
            as_of_price=price,
            as_of_ms=now_ms,
            config=eval_cfg,
        )
        entry = {"cached_at_ms": now_ms, "risk": risk}
        _CLASS_LEADER_RISK_CACHE[cache_key] = entry
        return risk
    except Exception as exc:
        _log(f"[风险执行层] 类别龙头 {leader} 评估失败: {exc}")
        return None


def _budget_leaders_map() -> Dict[str, str]:
    """内置龙头默认值为底，env 按类覆盖；不能整串替换导致 commodity 丢失。"""

    from asset_budget_policy import (
        DEFAULT_BUDGET_LEADERS,
        parse_class_value_map,
    )

    configured = parse_class_value_map(get_config("V15_BUDGET_LEADERS", ""))
    leaders = dict(DEFAULT_BUDGET_LEADERS)
    leaders.update({str(k).lower(): str(v) for k, v in configured.items() if v})
    return leaders


def _evaluate_class_leader_risk(
    client,
    asset_class: str,
    leaders_map: Dict[str, str],
    *,
    ttl_sec: int | None = None,
    as_of_ms: int | None = None,
) -> Dict[str, Any] | None:
    """评估类别龙头；支持 ``XAU|XCU`` 多龙头并取最保守预算档。"""

    from asset_budget_policy import aggregate_leader_risks

    spec = str((leaders_map or {}).get(str(asset_class).lower()) or "").strip()
    leaders = [item.strip().upper() for item in spec.split("|") if item.strip()]
    if not leaders:
        return None

    results: Dict[str, Dict[str, Any] | None] = {}
    for leader in leaders:
        results[leader] = _evaluate_single_leader_risk(
            client,
            asset_class,
            leader,
            ttl_sec=ttl_sec,
            as_of_ms=as_of_ms,
        )

    aggregated = aggregate_leader_risks(results)
    tier = aggregated.get("budget_tier")

    # 保持旧调用方读取 risk_band 的兼容字段；多龙头时回填最保守档对应 band。
    tier_to_band = {"risk_on": "low", "neutral": "middle", "defensive": "high"}
    return {
        "risk_band": tier_to_band.get(tier, "unknown") if tier else None,
        "budget_tier": tier,
        "leader_status": aggregated.get("leader_status"),
        "leader_risk_bands": aggregated.get("leader_risk_bands"),
        "leader_observations": aggregated.get("leader_observations") or {},
        "failed_leaders": aggregated.get("failed_leaders"),
        "valid_leaders": aggregated.get("valid_leaders"),
        "leader": spec,
    }


_PARAM_POLICY_CACHE: Dict[str, Any] = {"key": None, "ts": 0.0, "policy": None}
_PARAM_POLICY_CACHE_TTL_SEC = 30.0
_CLASS_POLICY_STARTUP_LOGGED = False


def _resolve_effective_class_policy() -> Dict[str, Any]:
    """静态 env → Provider 提案的唯一组配额/权重解析入口（短 TTL 缓存）。"""

    from asset_budget_policy import (
        DEFAULT_CLASS_BUDGET_WEIGHTS,
        DEFAULT_GROUP_HARD_CAPS,
        DEFAULT_SLOT_GROUP_MAP,
        DEFAULT_SLOT_OVERFLOW_MAX,
        DEFAULT_TOTAL_SLOTS,
        derive_budget_weights,
        derive_group_quotas,
        parse_group_hard_caps,
        parse_group_map,
    )
    from class_parameter_provider import (
        build_configured_provider,
        configured_mode,
        load_proposal,
        resolve_effective_policy,
        to_audit_dict,
    )

    total_slots = int(
        get_config_int("MAX_CONCURRENT_POSITIONS", DEFAULT_TOTAL_SLOTS) or DEFAULT_TOTAL_SLOTS
    )
    group_map = parse_group_map(get_config("V15_SLOT_GROUP_MAP", "") or DEFAULT_SLOT_GROUP_MAP)
    quotas, quota_source, quota_warnings = derive_group_quotas(
        explicit_group_quotas=get_config("V15_SLOT_GROUP_QUOTAS", "") or None,
        legacy_class_quotas=get_config("V15_CLASS_SLOT_QUOTAS", "") or None,
        group_map=group_map,
        total_slots=total_slots,
    )
    hard_caps, cap_warnings = parse_group_hard_caps(
        get_config("V15_SLOT_GROUP_HARD_CAPS", "") or None,
        group_quotas=quotas,
        total_slots=total_slots,
    )
    weights, weight_source, weight_warnings = derive_budget_weights(
        explicit_weights=get_config("V15_CLASS_BUDGET_WEIGHTS", "") or None,
        legacy_class_quotas=get_config("V15_CLASS_SLOT_QUOTAS", "") or None,
        defaults=DEFAULT_CLASS_BUDGET_WEIGHTS,
    )
    overflow_max = int(
        get_config_int("V15_SLOT_OVERFLOW_MAX", DEFAULT_SLOT_OVERFLOW_MAX)
        or DEFAULT_SLOT_OVERFLOW_MAX
    )

    provider_env = {
        "V15_CLASS_PARAM_PROVIDER": str(get_config("V15_CLASS_PARAM_PROVIDER", "none") or "none"),
        "V15_CLASS_PARAM_MODE": str(get_config("V15_CLASS_PARAM_MODE", "shadow") or "shadow"),
        "V15_CLASS_PARAM_PROPOSAL_PATH": str(get_config("V15_CLASS_PARAM_PROPOSAL_PATH", "") or ""),
        "V15_CLASS_PARAM_MAX_AGE_DAYS": str(
            get_config("V15_CLASS_PARAM_MAX_AGE_DAYS", "100") or "100"
        ),
    }
    mode = configured_mode(provider_env)
    cache_key = (
        provider_env["V15_CLASS_PARAM_PROVIDER"],
        mode,
        provider_env["V15_CLASS_PARAM_PROPOSAL_PATH"],
        provider_env["V15_CLASS_PARAM_MAX_AGE_DAYS"],
        str(quotas),
        str(weights),
    )
    now = time.time()
    if (
        _PARAM_POLICY_CACHE.get("key") == cache_key
        and now - float(_PARAM_POLICY_CACHE.get("ts") or 0.0) < _PARAM_POLICY_CACHE_TTL_SEC
        and isinstance(_PARAM_POLICY_CACHE.get("policy"), dict)
    ):
        return dict(_PARAM_POLICY_CACHE["policy"])

    provider, provider_warnings = build_configured_provider(provider_env)
    loaded = load_proposal(provider, mode=mode, now=now)
    overlap_active = bool(V15_SELECT_MODE == "on" and V15_CYCLE_ALLOC_ENABLED)
    allow_overlap = get_config_bool("V15_CLASS_PARAM_ALLOW_K_CLASS_OVERLAP", False)
    resolution = resolve_effective_policy(
        result=loaded,
        mode=mode,
        base_group_quotas=quotas,
        base_budget_weights=weights,
        group_hard_caps=hard_caps,
        static_quota_source=quota_source,
        total_slots=total_slots,
        k_class_overlap_active=overlap_active,
        allow_k_class_overlap=allow_overlap,
        now=now,
    )
    resolution["config_warnings"] = (
        list(quota_warnings) + list(cap_warnings) + list(weight_warnings) + list(provider_warnings)
    )
    audit = to_audit_dict(resolution)
    audit["warnings"] = list(dict.fromkeys(list(audit.get("warnings") or []) + provider_warnings))

    policy = {
        "total_slots": total_slots,
        "group_map": group_map,
        "group_quotas": resolution.get("group_quotas") or quotas,
        "static_group_quotas": quotas,
        "quota_source": resolution.get("quota_source") or quota_source,
        "static_quota_source": quota_source,
        "weight_source": weight_source,
        "group_hard_caps": hard_caps or DEFAULT_GROUP_HARD_CAPS,
        "budget_weights": resolution.get("budget_weights") or weights,
        "static_budget_weights": weights,
        "overflow_max": overflow_max,
        "config_warnings": resolution["config_warnings"],
        "parameter_provider": audit,
    }
    _PARAM_POLICY_CACHE.update({"key": cache_key, "ts": now, "policy": policy})
    return dict(policy)


def _build_slot_policy_view(
    positions: Dict[str, Dict[str, Any]] | None,
    *,
    coin: str | None = None,
    asset_class: str | None = None,
    overrides: Dict[str, str] | None = None,
) -> Dict[str, Any]:
    """汇总 state 用量并给出当前候选的组槽位/双态预算槽裁决。"""

    from asset_budget_policy import (
        budget_slots_for_class,
        evaluate_slot_group,
        resolve_asset_class,
        summarize_class_usage,
        summarize_group_usage,
    )

    policy = _resolve_effective_class_policy()
    resolved_class = str(asset_class or "").strip().lower()
    if not resolved_class and coin:
        resolved_class = resolve_asset_class(coin, overrides=overrides)

    usage = summarize_class_usage(positions or {}, asset_overrides=overrides)
    group_usage = summarize_group_usage(
        usage,
        policy["group_map"],
        group_quotas=policy["group_quotas"],
    )
    positions_by_group = {
        group: int(info.get("positions", 0) or 0)
        for group, info in group_usage.items()
        if isinstance(info, dict)
    }
    group_name = str(policy["group_map"].get(resolved_class) or "crypto")
    group_positions = positions_by_group.get(group_name, 0)
    total_positions = len(positions or {})
    quota_enforce = get_config_bool("V15_CLASS_QUOTA_ENFORCE", True)

    decision = evaluate_slot_group(
        asset_class=resolved_class,
        class_positions=int(usage.get(resolved_class, {}).get("positions", 0) or 0),
        group_positions=group_positions,
        group_positions_by_group=positions_by_group,
        total_positions=total_positions,
        group_map=policy["group_map"],
        group_quotas=policy["group_quotas"],
        group_hard_caps=policy["group_hard_caps"],
        overflow_max=policy["overflow_max"],
        quota_enforce=quota_enforce,
        total_slots=policy["total_slots"],
    )
    active_slots, prospective_slots = budget_slots_for_class(
        asset_class=resolved_class,
        class_positions=int(usage.get(resolved_class, {}).get("positions", 0) or 0),
        budget_weights=policy["budget_weights"],
        group_map=policy["group_map"],
        group_hard_caps=policy["group_hard_caps"],
        slot_allowed=bool(decision.get("allowed", True)),
    )

    return {
        "policy": policy,
        "class_usage_all": usage,
        "group_usage": group_usage,
        "positions_by_group": positions_by_group,
        "slot_decision": decision,
        "asset_class": resolved_class,
        "slot_group": decision.get("slot_group") or group_name,
        "group_positions": group_positions,
        "group_soft_quota": decision.get("group_soft_quota"),
        "group_hard_cap": decision.get("group_hard_cap"),
        "slot_overflow_allowed": decision.get("slot_overflow_allowed"),
        "slot_donor_group": decision.get("slot_donor_group"),
        "budget_weight": float(policy["budget_weights"].get(resolved_class, 1.0)),
        "budget_slots_active": active_slots,
        "budget_slots_prospective": prospective_slots,
        "parameter_provider": policy.get("parameter_provider"),
        "quota_source": policy.get("quota_source"),
        "config_warnings": policy.get("config_warnings") or [],
    }


def _refresh_class_policy_snapshot(state: Dict[str, Any], client) -> None:
    """每轮把类别 tier、组用量和 Provider 审计写入 state（API 不主动请求 K 线）。"""

    from asset_budget_policy import (
        build_policy_snapshot_payload,
        parse_class_value_map,
    )

    positions = state.get("positions", {}) if isinstance(state, dict) else {}
    overrides = parse_class_value_map(get_config("V15_ASSET_CLASS_OVERRIDES", ""))
    view = _build_slot_policy_view(positions, overrides=overrides)
    policy = view["policy"]
    leaders_map = _budget_leaders_map()
    mode = str(get_config("V15_RISK_EVALUATOR_MODE", "shadow") or "shadow").lower()
    tier_mode = str(get_config("V15_BUDGET_TIER_MODE", "leader") or "leader").lower()
    static_tier = str(get_config("V15_BUDGET_TIER_DEFAULT", "defensive") or "defensive").lower()

    class_states: Dict[str, Any] = {}
    for klass in ("crypto", "us_stock", "commodity"):
        class_usage = view["class_usage_all"].get(klass, {})
        leader_risk = None
        if mode != "off" and tier_mode in {"leader", "class_leader"}:
            leader_risk = _evaluate_class_leader_risk(client, klass, leaders_map)

        observed_tier = None
        leader_status = "static_fallback"
        risk_band = None
        failed_leaders: list[str] = []
        leader_observations: Dict[str, Any] = {}
        if isinstance(leader_risk, dict):
            observed_tier = leader_risk.get("budget_tier")
            risk_band = leader_risk.get("risk_band")
            leader_status = leader_risk.get("leader_status") or "ok"
            failed_leaders = list(leader_risk.get("failed_leaders") or [])
            obs = leader_risk.get("leader_observations")
            if isinstance(obs, dict):
                leader_observations = obs
        elif mode != "off" and tier_mode in {"leader", "class_leader"}:
            leader_status = "unavailable"

        effective_tier = static_tier
        tier_source = "static_default"
        if mode == "enforce":
            if observed_tier:
                effective_tier = observed_tier
                tier_source = "class_leader_risk"
            elif tier_mode in {"leader", "class_leader"}:
                tier_source = "static_after_leader_unavailable"

        class_states[klass] = {
            "budget_tier": effective_tier,
            "observed_budget_tier": observed_tier,
            "budget_tier_source": tier_source,
            "risk_band": risk_band,
            "leader": leaders_map.get(klass),
            "leader_status": leader_status,
            "leader_observations": leader_observations,
            "failed_leaders": failed_leaders,
            "positions": int(class_usage.get("positions", 0) or 0),
            "used_margin_usd": float(class_usage.get("used_margin", 0.0) or 0.0),
            "used_source": class_usage.get("used_source", "none"),
            "budget_weight": float(policy["budget_weights"].get(klass, 1.0)),
        }

    snapshot = build_policy_snapshot_payload(
        class_states=class_states,
        group_usage=view["group_usage"],
        group_quotas=policy["group_quotas"],
        group_hard_caps=policy["group_hard_caps"],
        budget_weights=policy["budget_weights"],
        quota_source=policy["quota_source"],
        config_warnings=policy["config_warnings"],
        parameter_provider=policy["parameter_provider"],
        evaluated_at_ms=int(time.time() * 1000),
    )
    state["class_policy_snapshot"] = snapshot

    global _CLASS_POLICY_STARTUP_LOGGED
    if not _CLASS_POLICY_STARTUP_LOGGED:
        tier_mode = str(get_config("V15_BUDGET_TIER_MODE", "leader") or "leader")
        provider_audit = policy.get("parameter_provider") or {}
        _log(
            "[类别策略] 生效配置 "
            f"slots={policy['total_slots']} "
            f"group_quotas={policy['group_quotas']} "
            f"hard_caps={policy['group_hard_caps']} "
            f"weights={policy['budget_weights']} "
            f"tier_mode={tier_mode} "
            f"quota_source={policy['quota_source']} "
            f"weight_source={policy.get('weight_source')} "
            f"provider={provider_audit.get('name')}/"
            f"{provider_audit.get('mode')}/{provider_audit.get('status')}"
        )
        _CLASS_POLICY_STARTUP_LOGGED = True


def _build_entry_risk_context(
    coin: str,
    direction: str,
    params: Dict[str, Any],
    positions: Dict[str, Dict[str, Any]] | None,
    client=None,
) -> Dict[str, Any]:
    """组装类别用量、风险参数与执行策略决策（不含下单）。"""

    fallback_class = (
        "us_stock" if any(x in coin.upper() for x in ("NVDA", "PANW", "SPY")) else "crypto"
    )
    context: Dict[str, Any] = {
        "asset_class": fallback_class,
        "risk_params": None,
        "decision": None,
        "class_usage": {},
        "class_used_margin": 0.0,
        "class_positions": len(positions or {}),
        "budget_tier": get_config("V15_BUDGET_TIER_DEFAULT", "defensive"),
        "budget_tier_source": "static_default",
        "cycle_assessment": None,
        "cycle_provider_covered": False,
        "slot_decision": None,
        "budget_slots_active": None,
        "budget_slots_prospective": None,
        "parameter_provider": None,
        "release_layer": None,
    }

    # 组槽位/预算口径先于行情评估计算；即使 K 线/风险评估初始化失败，API 与审计仍有槽位事实。
    try:
        from asset_budget_policy import parse_class_value_map as _parse_class_map

        _early_overrides = _parse_class_map(get_config("V15_ASSET_CLASS_OVERRIDES", ""))
        slot_view = _build_slot_policy_view(positions, coin=coin, overrides=_early_overrides)
        context.update(
            {
                "asset_class": slot_view.get("asset_class") or fallback_class,
                "slot_decision": slot_view.get("slot_decision"),
                "slot_group": slot_view.get("slot_group"),
                "group_positions": slot_view.get("group_positions"),
                "group_soft_quota": slot_view.get("group_soft_quota"),
                "group_hard_cap": slot_view.get("group_hard_cap"),
                "slot_overflow_allowed": slot_view.get("slot_overflow_allowed"),
                "slot_donor_group": slot_view.get("slot_donor_group"),
                "budget_weight": slot_view.get("budget_weight"),
                "budget_slots_active": slot_view.get("budget_slots_active"),
                "budget_slots_prospective": slot_view.get("budget_slots_prospective"),
                "parameter_provider": slot_view.get("parameter_provider"),
                "quota_source": slot_view.get("quota_source"),
                "policy_config_warnings": slot_view.get("config_warnings"),
                "class_usage_all": slot_view.get("class_usage_all"),
                "group_usage": slot_view.get("group_usage"),
            }
        )
        initial_usage = (slot_view.get("class_usage_all") or {}).get(context["asset_class"], {})
        context["class_usage"] = initial_usage
        context["class_used_margin"] = initial_usage.get("used_margin", 0.0)
        context["class_positions"] = initial_usage.get("positions", 0)
    except Exception as slot_exc:
        _log(f"[{coin}] 槽位组策略初始化异常(继续风险评估): {slot_exc}")

    try:
        from asset_budget_policy import (
            budget_tier_for_risk_band,
            parse_class_set,
            parse_class_value_map,
            resolve_asset_class,
            summarize_class_usage,
        )
        from martin_risk_evaluator import (
            evaluate_risk_bundle,
            load_risk_evaluator_config,
        )
        from martin_risk_policy import resolve_entry_policy
        from okx_market_data import fetch_risk_index_candle_bundle

        eval_cfg = load_risk_evaluator_config()
        swap_daily = params.get("klines_1d") or []
        swap_weekly = params.get("klines_1w") or []
        index_bundle = fetch_risk_index_candle_bundle(
            coin,
            swap_daily=swap_daily,
            swap_weekly=swap_weekly,
            range_window_bars=eval_cfg.range_window_bars,
            daily_lookback=eval_cfg.daily_lookback,
            min_weekly_bars=eval_cfg.min_weekly_bars,
        )

        overrides = parse_class_value_map(get_config("V15_ASSET_CLASS_OVERRIDES", ""))
        asset_class = resolve_asset_class(coin, overrides=overrides)

        # 应用 V15_ASSET_CLASS_OVERRIDES 后重算一次，覆盖函数开头的无 override 视图。
        slot_view = _build_slot_policy_view(
            positions,
            asset_class=asset_class,
            overrides=overrides,
        )
        context.update(
            {
                "slot_decision": slot_view.get("slot_decision"),
                "slot_group": slot_view.get("slot_group"),
                "group_positions": slot_view.get("group_positions"),
                "group_soft_quota": slot_view.get("group_soft_quota"),
                "group_hard_cap": slot_view.get("group_hard_cap"),
                "slot_overflow_allowed": slot_view.get("slot_overflow_allowed"),
                "slot_donor_group": slot_view.get("slot_donor_group"),
                "budget_weight": slot_view.get("budget_weight"),
                "budget_slots_active": slot_view.get("budget_slots_active"),
                "budget_slots_prospective": slot_view.get("budget_slots_prospective"),
                "parameter_provider": slot_view.get("parameter_provider"),
                "quota_source": slot_view.get("quota_source"),
                "policy_config_warnings": slot_view.get("config_warnings"),
                "class_usage_all": slot_view.get("class_usage_all"),
                "group_usage": slot_view.get("group_usage"),
            }
        )

        provider_classes = parse_class_set(get_config("V15_CYCLE_PROVIDER_CLASSES", "crypto"))
        cycle_payload = _load_cycle_assessment_payload()
        provider_covered = asset_class in provider_classes

        risk_params = evaluate_risk_bundle(
            coin,
            daily_candles=swap_daily,
            weekly_candles=swap_weekly,
            index_daily_candles=index_bundle.get("index_daily_candles"),
            index_weekly_candles=index_bundle.get("index_weekly_candles"),
            as_of_price=params.get("current_price"),
            as_of_ms=int(time.time() * 1000),
            config=eval_cfg,
        )

        usage = slot_view.get("class_usage_all") or summarize_class_usage(
            positions or {}, asset_overrides=overrides
        )
        class_usage = usage.get(asset_class, {})
        context.update(
            {
                "class_usage": class_usage,
                "class_used_margin": class_usage.get("used_margin", 0.0),
                "class_used_source": class_usage.get("used_source", "none"),
                "class_positions": class_usage.get("positions", 0),
            }
        )

        # 标的层热度/深度/时间释放器：与研究回测共用纯规则模块；只影响预算内收缩，
        # 不负责宏观类别开关、数据质量门或槽位裁决。
        try:
            context["release_layer"] = _build_release_layer(
                coin,
                direction,
                swap_daily,
                asset_class,
            )
        except Exception as release_exc:
            _log(f"[释放器][{coin}] 上下文构造失败(降级不执行): {release_exc}")
            context["release_layer"] = {
                "execution_mode": "off",
                "enforce": False,
                "allocation": None,
                "risk_params": {},
                "evaluation": None,
                "execution": None,
            }

        mode = str(get_config("V15_RISK_EVALUATOR_MODE", "shadow") or "shadow").lower()
        tier_mode = str(get_config("V15_BUDGET_TIER_MODE", "leader") or "leader").lower()
        static_tier = str(get_config("V15_BUDGET_TIER_DEFAULT", "defensive") or "defensive")
        leaders_map = _budget_leaders_map()
        leader_symbol = leaders_map.get(asset_class)
        leader_risk = None
        leader_tier = None
        leader_status = None
        tier_warning = None

        if mode != "off" and tier_mode in {"leader", "class_leader"}:
            leader_risk = _evaluate_class_leader_risk(client, asset_class, leaders_map)
            if isinstance(leader_risk, dict):
                leader_status = leader_risk.get("leader_status")
                leader_tier = leader_risk.get("budget_tier")
                if not leader_tier and leader_risk.get("risk_band"):
                    leader_tier = budget_tier_for_risk_band(
                        leader_risk.get("risk_band") or "unknown"
                    )
                if leader_status == "partial":
                    tier_warning = "CLASS_LEADER_PARTIAL_UNAVAILABLE"
            else:
                leader_status = "unavailable"
                tier_warning = "CLASS_LEADER_RISK_UNAVAILABLE_FALLBACK"

        budget_tier = static_tier
        tier_source = "static_default"
        if mode == "enforce":
            if tier_mode in {"leader", "class_leader"} and leader_tier:
                budget_tier = leader_tier
                tier_source = "class_leader_risk"
            elif tier_mode in {"risk", "coin_risk"}:
                budget_tier = budget_tier_for_risk_band(risk_params.get("risk_band") or "unknown")
                tier_source = "coin_risk_band_v1"
            elif tier_mode in {"leader", "class_leader"} and tier_warning:
                tier_source = "static_after_leader_unavailable"

        would_budget_tier = leader_tier or (
            budget_tier if tier_mode in {"risk", "coin_risk"} else static_tier
        )

        quality_block_raw = (
            str(get_config("V15_RISK_DATA_QUALITY_BLOCK", "true") or "true").strip().lower()
        )
        quality_block_enabled = quality_block_raw not in {"0", "false", "no", "off"}

        decision = resolve_entry_policy(
            direction=direction,
            mode=mode,
            configured_profile=get_config("V15_LAYER_PROFILE", "normalized"),
            risk_params=risk_params,
            asset_class=asset_class,
            cycle_assessment=cycle_payload,
            cycle_provider_covered=provider_covered,
            class_budget=None,  # 类别 target/remaining 由 capital_manager 用权益构造后裁决
            budget_tier=budget_tier,
            unknown_policy=get_config("V15_RISK_UNKNOWN_POLICY", "defensive"),
            error_policy=get_config("V15_RISK_ERROR_POLICY", "defensive"),
            min_drawdown_for_long=float(get_config_float("V15_MIN_DRAWDOWN_FOR_LONG", 0.0) or 0.0),
            data_quality_block=quality_block_enabled,
            as_of_ms=int(time.time() * 1000),
        )
        decision["budget_tier_source"] = tier_source
        decision["would_budget_tier"] = would_budget_tier
        if tier_warning and mode == "enforce":
            decision.setdefault("reason_codes", []).append(tier_warning)

        context.update(
            {
                "asset_class": asset_class,
                "risk_params": risk_params,
                "decision": decision,
                "class_usage": class_usage,
                "class_used_margin": class_usage.get("used_margin", 0.0),
                "class_used_source": class_usage.get("used_source", "none"),
                "class_positions": class_usage.get("positions", 0),
                "budget_tier": budget_tier,
                "budget_tier_source": tier_source,
                "leader_symbol": leader_symbol,
                "leader_status": leader_status or (leader_risk or {}).get("leader_status"),
                "leader_risk": leader_risk,
                "would_budget_tier": would_budget_tier,
                "cycle_assessment": cycle_payload,
                "cycle_provider_covered": provider_covered,
            }
        )
    except Exception as exc:
        mode = str(get_config("V15_RISK_EVALUATOR_MODE", "shadow") or "shadow").lower()
        quality_raw = (
            str(get_config("V15_RISK_DATA_QUALITY_BLOCK", "true") or "true").strip().lower()
        )
        quality_switch = quality_raw not in {"0", "false", "no", "off"}
        is_long_context = str(direction or "LONG").upper() != "SHORT"
        gate_armed = bool(is_long_context and mode != "off" and quality_switch)
        block_in_enforce = bool(gate_armed and mode == "enforce")
        init_code = "RISK_CONTEXT_INIT_ERROR"
        _log(f"[{coin}] 风险执行层初始化异常 " f"(mode={mode}, block={block_in_enforce}): {exc}")
        context["decision"] = {
            "schema": "martin_risk_policy_decision.v1",
            "allowed": not block_in_enforce,
            "applied": block_in_enforce,
            "mode": mode,
            "direction": str(direction or "LONG").upper(),
            "actual_profile": get_config("V15_LAYER_PROFILE", "normalized"),
            "recommended_profile": None,
            "gate_source": (
                "risk_context_error" if block_in_enforce else "initialization_error_fallback"
            ),
            "reason_codes": [init_code],
            "data_quality_reason_codes": [init_code] if is_long_context else [],
            "quality_gate_enabled": gate_armed,
            "would_allow_open": not gate_armed,
            "would_block": bool(gate_armed),
            "would_block_reason_codes": [init_code] if gate_armed else [],
            "anchor_status": "error",
            "data_quality": "error",
            "range_position_120d": None,
            "range_source": None,
            "anchor_candle_source": None,
        }

    return context


def _build_asset_tp_profile(coin_or_class: str | None) -> Dict[str, Any]:
    return _provider_build_asset_tp_profile(coin_or_class)


def _resolve_pos_tp_profile(pos: Dict[str, Any] | None, coin: str | None = None) -> Dict[str, Any]:
    return _provider_resolve_position_tp_profile(pos, coin)


def _clamp_tp_pct(tp_pct, profile: Dict[str, Any] | None = None):
    """止盈硬边界；未传 profile 时使用当前加密默认边界（新调用应传仓位 profile）。"""
    p = profile or _build_asset_tp_profile("crypto")
    if _tp_policy is not None:
        return _tp_policy.clamp_pct(tp_pct, p)
    try:
        return max(float(p["floor_pct"]), min(float(p["cap_pct"]), float(tp_pct)))
    except (TypeError, ValueError):
        return float(p["floor_pct"])


def _initial_tp_pct_for_coin(
    coin: str,
    raw_tp_pct: float,
    tp_mult: float = 1.0,
    profile: Dict[str, Any] | None = None,
) -> float:
    """开仓时确定初始 TP：美股锚定 profile.base；加密保留动态参数×子形态系数。"""
    p = profile or _build_asset_tp_profile(coin)
    if _tp_policy is not None:
        return _tp_policy.initial_tp_pct(raw_tp_pct, tp_mult, p)

    try:
        mult = float(tp_mult)
    except (TypeError, ValueError):
        mult = 1.0
    seed = float(p["base_pct"]) if p.get("initial_mode") == "anchored" else float(raw_tp_pct)
    return _clamp_tp_pct(seed * mult, p)


def _pos_hold_hours(pos):
    """持仓时长（小时）：有加仓从最后一次加仓计时，否则从开仓计时。"""
    key = "last_addon_time" if pos.get("last_addon_time") else "open_time"
    raw = pos.get(key)
    if not raw:
        return 0.0
    try:
        base = datetime.fromisoformat(raw)
        if base.tzinfo is None:
            base = base.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - base).total_seconds() / 3600.0)
    except Exception:
        return 0.0


def _tp_decay_pct(tp_pct, hold_hours, profile: Dict[str, Any] | None = None):
    """按 profile 时间衰减；缺省 profile 时保留历史 4%–8% 口径。"""
    p = profile or _LEGACY_TP_PROFILE
    if _tp_policy is not None:
        return _tp_policy.decay_tp_pct(tp_pct, hold_hours, p)
    base = _clamp_tp_pct(tp_pct, p)
    start = float(p["decay_start_hours"])
    end = float(p["decay_end_hours"])
    floor = float(p["floor_pct"])
    if hold_hours <= start:
        return base
    if hold_hours >= end or end <= start:
        return floor
    ratio = (hold_hours - start) / (end - start)
    return max(floor, base - (base - floor) * ratio)


def _effective_tp_pct(pos, profile: Dict[str, Any] | None = None):
    """持仓当前生效止盈门槛（含时间衰减与该仓冻结的资产 profile）。"""
    p = profile or _resolve_pos_tp_profile(pos)
    fallback = p.get("base_pct", TP_FLOOR_PCT)
    return _tp_decay_pct(
        pos.get("take_profit_pct", fallback),
        _pos_hold_hours(pos),
        p,
    )


def _tp_target_price_for_pos(
    pos: Dict[str, Any],
    entry_price: float | None = None,
    profile: Dict[str, Any] | None = None,
) -> float:
    """交易所 TP 单与软件判定共用的目标价（同一衰减纯函数）。"""
    p = profile or _resolve_pos_tp_profile(pos)
    base_pct = pos.get("take_profit_pct", p.get("base_pct", TP_FLOOR_PCT))
    price = float(entry_price if entry_price is not None else pos.get("entry_price") or 0.0)
    direction = pos.get("direction", "LONG")
    if _tp_policy is not None:
        return _tp_policy.target_price(
            price,
            direction,
            base_pct,
            _pos_hold_hours(pos),
            p,
        )
    effective = _tp_decay_pct(base_pct, _pos_hold_hours(pos), p)
    return price * ((1 - effective) if direction == "SHORT" else (1 + effective))


def _net_profit_allows_exit(net_usdt: float) -> bool:
    if _tp_policy is not None:
        return _tp_policy.net_profit_allows_exit(net_usdt)
    try:
        return float(net_usdt) > 0.0
    except (TypeError, ValueError):
        return False


def _fixed_tp_gate(net_usdt: float, net_pct: float, effective_tp_pct: float) -> bool:
    if _tp_policy is not None:
        return _tp_policy.fixed_take_profit_hit(net_usdt, net_pct, effective_tp_pct)
    return bool(net_usdt > 0 and net_pct >= effective_tp_pct)


def _net_pnl(client, coin, pos, current_price=None, use_cache=True):
    """净盈亏快照（USDT）。

    净额 = upl（浮盈）+ realizedPnl（已实现）+ fee（累计手续费，付出为负）
           + fundingFee（资金费，付出为负）。
    交易所字段取不到时（paper/dry-run）按「名义 × 价格涨幅 − 双边手续费 − 资金费」估算。
    """
    if use_cache and coin in _NET_PNL_CACHE:
        return _NET_PNL_CACHE[coin]

    # 缓存键含价格/仓位，避免跨轮次复用陈旧快照
    cache_key = (
        coin,
        round(float(pos.get("entry_price") or 0), 8),
        round(float(pos.get("sz") or 0), 8),
        round(float(current_price or 0), 8),
    )
    if use_cache and cache_key in _NET_PNL_CACHE:
        return _NET_PNL_CACHE[cache_key]

    entry_price = float(pos.get("entry_price") or 0)
    is_short = pos.get("direction", "LONG") == "SHORT"
    sz = float(pos.get("sz") or 0)
    ct_val = float(pos.get("ct_val") or 1.0)
    notional = float(pos.get("notional_usd") or 0) or entry_price * sz * ct_val
    snap = {
        "net_usdt": 0.0,
        "gross_usdt": 0.0,
        "fee_usdt": 0.0,
        "funding_usdt": 0.0,
        "notional_usd": notional,
        "source": "estimate",
    }

    try:
        r = client.get_positions(pos.get("inst_id"))
        if r.get("ok"):
            want_side = pos.get("pos_side") or ("short" if is_short else "long")
            for p in r.get("positions", []):
                if p.get("pos_side") != want_side or float(p.get("pos") or 0) <= 0:
                    continue
                notional = float(p.get("notional_usd") or notional)
                gross = float(p.get("upl") or 0)
                realized = float(p.get("realized_pnl") or 0)
                fee = float(p.get("fee") or 0)
                funding = float(p.get("funding_fee") or 0)
                snap.update(
                    {
                        "net_usdt": gross + realized + fee + funding,
                        "gross_usdt": gross + realized,
                        "fee_usdt": fee,
                        "funding_usdt": funding,
                        "notional_usd": notional,
                        "source": "exchange",
                    }
                )
                break
    except Exception as e:
        _log(f"[{coin}] 净盈亏取数失败(走估算): {e}")

    if snap["source"] != "exchange":
        price = float(current_price or pos.get("current_price") or entry_price)
        if entry_price > 0 and price > 0 and notional > 0:
            move = (entry_price - price) if is_short else (price - entry_price)
            gross = move / entry_price * notional
        else:
            gross = 0.0
        fee = notional * _TAKER_FEE_PCT * 2
        funding = notional * _FUNDING_PCT_PER_8H * max(1.0, math.ceil(_pos_hold_hours(pos) / 8))
        snap.update(
            {
                "net_usdt": gross - fee - funding,
                "gross_usdt": gross,
                "fee_usdt": -fee,
                "funding_usdt": -funding,
            }
        )

    if use_cache:
        _NET_PNL_CACHE[cache_key] = snap
    return snap


def _profit_only_gate(client, coin, pos, path, current_price=None):
    """「必须盈利才平仓」闸门：净盈亏 <= 0 时拦截本次平仓。

    返回 (allowed, snap)。
    """
    snap = _net_pnl(client, coin, pos, current_price)
    if _net_profit_allows_exit(snap["net_usdt"]):
        return True, snap
    _log(
        f"[{coin}] 盈利闸拦截({path}): 净盈亏={snap['net_usdt']:+.4f}USDT<=0 "
        f"(毛盈亏={snap['gross_usdt']:+.4f} 手续费={snap['fee_usdt']:+.4f} "
        f"资金费={snap['funding_usdt']:+.4f} 名义=${snap['notional_usd']:.2f}) → 继续持有"
    )
    return False, snap


def check_take_profit(client, coin, pos, state):
    """检查止盈（含移动止盈）和动态止损（支持多空方向）

    做多：价格上涨到止盈线盈利；止损线在价格下方
    做空：价格下跌到止盈线盈利；止损线在价格上方

    止盈优先级：
      1. 移动止盈（启用且激活时）：价格从峰值回撤 N×ATR → 止盈
      2. 固定止盈：profit_pct >= tp_pct（使用 pos 中 RAISE_TP 提高后的值）
    """
    inst_id = pos["inst_id"]
    direction = pos.get("direction", "LONG")
    is_short = direction == "SHORT"
    try:
        params = _get_dynamic_params(client, coin, direction)
        current_price = params["current_price"]
        if current_price <= 0:
            return False

        entry_price = pos["entry_price"]
        if is_short:
            profit_pct = (entry_price - current_price) / entry_price
        else:
            profit_pct = (current_price - entry_price) / entry_price

        # 净盈亏快照（USDT，扣双边手续费与资金费）——所有离场判定的唯一盈亏口径
        net = _net_pnl(client, coin, pos, current_price)
        pos["net_pnl_usdt"] = round(net["net_usdt"], 6)
        net_pct = net["net_usdt"] / net["notional_usd"] if net["notional_usd"] > 0 else profit_pct

        # ── 13 域离场评估：默认影子只记录；仅当实盘开关开启且无 kill 文件才执行平仓 ──
        _exit_res = _shadow_check_exit(coin, pos, current_price, state)
        if _apply_live_exit(client, coin, pos, state, current_price, _exit_res):
            return True

        # 使用 pos 中保存的 tp_pct（RAISE_TP 提高后的值），回退到动态计算值；
        # 边界与衰减曲线由开仓冻结的资产 profile 决定，旧仓缺 profile 时走 legacy。
        tp_profile = _resolve_pos_tp_profile(pos, coin)
        tp_pct = _clamp_tp_pct(pos.get("take_profit_pct", params["take_profit_pct"]), tp_profile)
        tp_eff = _effective_tp_pct(pos, tp_profile)  # 时间衰减后的生效门槛
        sl_price = params["stop_loss_price"]
        sl_type = params["stop_loss_type"]
        sl_triggered = params["stop_loss_triggered"]
        # ── SL回退保护（2026-09-01补丁）：params算不出SL时，用pos中已有的手动SL ─
        if sl_price is None:
            _pos_sl = pos.get("stop_loss_price")
            _pos_sl_type = pos.get("stop_loss_type")
            if (
                _pos_sl is not None
                and isinstance(_pos_sl, (int, float))
                and _pos_sl > 0
                and _pos_sl_type
                and _pos_sl_type not in ("BTC_WINDVANE",)
            ):
                sl_price = _pos_sl
                sl_type = _pos_sl_type
                # 手动SL的触发：价格有效跌破SL绝对价（不用MA200的收盘确认）
                if not is_short and current_price <= sl_price:
                    sl_triggered = True
                    _log(
                        f"[{coin}] 手动SL({sl_type})触发: 当前价={current_price:.4g} <= SL={sl_price}"
                    )
                elif is_short and current_price >= sl_price:
                    sl_triggered = True
                    _log(
                        f"[{coin}] 手动SL({sl_type})触发: 当前价={current_price:.4g} >= SL={sl_price}"
                    )

        # ── BTC风向标智能模式：加密资产非BTC币种由BTC风向标状态控制止损 ──
        # 非加密资产（如美股）使用旧版MA200止损，不进入此分支
        if coin.upper() != "BTC" and _is_crypto_asset(coin) and sl_type == "BTC_WINDVANE":
            # 获取当前BTC风向标状态
            btc_ctx = _get_direction_ctx("BTC")
            btc_regime = btc_ctx.get("btc_confirmed_regime", "LONG_PREFERRED")
            pos_regime = pos.get("btc_regime_at_open", "LONG_PREFERRED")

            # BTC风向标状态变化导致方向反转 → 触发平仓
            if not is_short and btc_regime == "SHORT_ALLOWED":
                # 持有多仓但BTC风向标转为SHORT_ALLOWED → 平多仓
                _log(
                    f"[{coin}] BTC风向标止损触发: 持有多仓但BTC regime={btc_regime} "
                    f"(开仓时={pos_regime})，平多仓"
                )
                sl_triggered = True
                sl_type = "BTC_WINDVANE_SHORT_ALLOWED"
            elif is_short and btc_regime == "LONG_ONLY_FORCE":
                # 持有空仓但BTC风向标转为LONG_ONLY_FORCE → 平空仓
                _log(
                    f"[{coin}] BTC风向标止损触发: 持有空仓但BTC regime={btc_regime} "
                    f"(开仓时={pos_regime})，平空仓"
                )
                sl_triggered = True
                sl_type = "BTC_WINDVANE_LONG_ONLY_FORCE"
            elif is_short and btc_regime == "LONG_PREFERRED":
                # 持有空仓但BTC风向标回到LONG_PREFERRED → 平空仓
                _log(
                    f"[{coin}] BTC风向标止损触发: 持有空仓但BTC regime={btc_regime} "
                    f"(开仓时={pos_regime})，平空仓"
                )
                sl_triggered = True
                sl_type = "BTC_WINDVANE_BACK_TO_LONG"

        # ── 移动止盈检查（在固定止盈之前）──
        # 2026-12-22：触发平仓必须净盈利 > 0（名义浮盈但扣费后亏 → 不平）
        if _TRAILING["enabled"] and profit_pct > 0 and _net_profit_allows_exit(net["net_usdt"]):
            klines_4h = params.get("klines_4h")
            atr_pct = None
            if klines_4h:
                try:
                    from strategy_params import calc_atr_pct

                    atr_pct = calc_atr_pct(klines_4h)
                except Exception:
                    pass

            if atr_pct and atr_pct > 0:
                atr_price = current_price * (atr_pct / 100)
                start_threshold = tp_pct * _TRAILING["start_ratio"]

                # 更新峰值价格
                if is_short:
                    peak = min(pos.get("peak_price", entry_price), current_price)
                else:
                    peak = max(pos.get("peak_price", entry_price), current_price)
                pos["peak_price"] = peak

                # 计算峰值浮盈
                if is_short:
                    peak_profit_pct = (entry_price - peak) / entry_price
                else:
                    peak_profit_pct = (peak - entry_price) / entry_price

                # 浮盈达到启动阈值 → 激活移动止盈
                if peak_profit_pct >= start_threshold:
                    if is_short:
                        new_trailing = peak + _TRAILING["atr_mult"] * atr_price
                        # 做空：移动止盈价只下移不上移
                        if (
                            pos.get("trailing_price") is None
                            or new_trailing < pos["trailing_price"]
                        ):
                            pos["trailing_price"] = new_trailing
                            _log(
                                f"[{coin}] 移动止盈激活 peak={peak:.4g} trailing={new_trailing:.4g} ATR={atr_pct:.2f}%"
                            )
                    else:
                        new_trailing = peak - _TRAILING["atr_mult"] * atr_price
                        # 做多：移动止盈价只上移不下移
                        if (
                            pos.get("trailing_price") is None
                            or new_trailing > pos["trailing_price"]
                        ):
                            pos["trailing_price"] = new_trailing
                            _log(
                                f"[{coin}] 移动止盈激活 peak={peak:.4g} trailing={new_trailing:.4g} ATR={atr_pct:.2f}%"
                            )
                    pos["trailing_active"] = True

                # 检查移动止盈触发
                trailing_price = pos.get("trailing_price")
                if pos.get("trailing_active") and trailing_price is not None:
                    if (not is_short and current_price <= trailing_price) or (
                        is_short and current_price >= trailing_price
                    ):
                        _log(
                            f"[{coin}] {direction} 移动止盈触发 price=${current_price:.4g} 回撤至 trailing=${trailing_price:.4g} "
                            f"(peak=${peak:.4g}, profit={profit_pct:.2%})"
                        )
                        if AUTO_EXECUTE:
                            _cancel_addon_grid_orders(client, coin, pos)
                            client.cancel_algo_orders(inst_id)
                            lot_sz, ct_val = get_contract_info(client, inst_id)
                            close_sz = math.floor(pos["sz"] / lot_sz) * lot_sz
                            decimals = len(str(lot_sz).split(".")[-1]) if "." in str(lot_sz) else 0
                            close_sz = round(close_sz, decimals)
                            side = "buy" if is_short else "sell"
                            pos_side = "short" if is_short else "long"
                            r = _v15_place_order(
                                client=client,
                                order_reason="v15_trailing_tp",
                                source_coin=coin,
                                inst_id=inst_id,
                                side=side,
                                sz=close_sz,
                                td_mode="isolated",
                                pos_side=pos_side,
                            )
                            if r.get("ok"):
                                _log(f"[{coin}] 移动止盈平仓成功")
                                state["total_wins"] += 1
                                state["consecutive_losses"] = 0
                                try:
                                    _save_trade_to_history(
                                        coin, pos, current_price, "trailing_tp", profit_pct
                                    )
                                except Exception:
                                    pass
                                _mark_exit(state, coin)
                                del state["positions"][coin]
                                return True
                            else:
                                _log(f"[{coin}] 移动止盈平仓失败: {r.get('error', r)}")
                        return False

        # ── 固定止盈检查（净盈利口径 + 该仓 profile 的时间衰减门槛）──
        if _fixed_tp_gate(net["net_usdt"], net_pct, tp_eff):
            _log(
                f"[{coin}] {direction} 止盈触发 净利={net_pct:.2%}({net['net_usdt']:+.4f}USDT) "
                f">= 门槛={tp_eff:.2%} (原始TP={tp_pct:.2%}, 持仓={_pos_hold_hours(pos):.1f}h, "
                f"手续费={net['fee_usdt']:+.4f} 资金费={net['funding_usdt']:+.4f})"
            )

            if AUTO_EXECUTE:
                _cancel_addon_grid_orders(client, coin, pos)
                client.cancel_algo_orders(inst_id)
                lot_sz, ct_val = get_contract_info(client, inst_id)
                close_sz = math.floor(pos["sz"] / lot_sz) * lot_sz
                decimals = len(str(lot_sz).split(".")[-1]) if "." in str(lot_sz) else 0
                close_sz = round(close_sz, decimals)
                # 做空平仓: side="buy", pos_side="short"; 做多平仓: side="sell", pos_side="long"
                side = "buy" if is_short else "sell"
                pos_side = "short" if is_short else "long"
                r = _v15_place_order(
                    client=client,
                    order_reason="v15_fixed_tp",
                    source_coin=coin,
                    inst_id=inst_id,
                    side=side,
                    sz=close_sz,
                    td_mode="isolated",
                    pos_side=pos_side,
                )
                if r.get("ok"):
                    _log(f"[{coin}] 止盈平仓成功")
                    state["total_wins"] += 1
                    state["consecutive_losses"] = 0
                    try:
                        _save_trade_to_history(coin, pos, current_price, "tp", profit_pct)
                    except Exception:
                        pass
                    _mark_exit(state, coin)
                    del state["positions"][coin]
                    return True
                else:
                    _log(f"[{coin}] 止盈平仓失败: {r.get('error', r)}")
            return False

        if sl_triggered:
            # 2026-12-22 用户硬约束：必须盈利才平仓 → 亏损的止损/风向标离场一律拦下
            _allowed, _snap = _profit_only_gate(
                client, coin, pos, f"止损离场({sl_type})", current_price
            )
            if not _allowed:
                return False
            if is_short:
                if sl_price is not None:
                    _log(
                        f"[{coin}] {direction} 动态止损触发({sl_type}) 价格=${current_price:.2f} >= 止损线=${sl_price:.2f}"
                    )
                else:
                    _log(
                        f"[{coin}] {direction} 动态止损触发({sl_type}) 价格涨破所有均线，无条件止损"
                    )
            else:
                if sl_price is not None:
                    _log(
                        f"[{coin}] {direction} 动态止损触发({sl_type}) 价格=${current_price:.2f} <= 止损线=${sl_price:.2f}"
                    )
                else:
                    _log(
                        f"[{coin}] {direction} 动态止损触发({sl_type}) 价格跌破所有均线，无条件止损"
                    )

            if AUTO_EXECUTE:
                _cancel_addon_grid_orders(client, coin, pos)
                client.cancel_algo_orders(inst_id)
                lot_sz, ct_val = get_contract_info(client, inst_id)
                close_sz = math.floor(pos["sz"] / lot_sz) * lot_sz
                decimals = len(str(lot_sz).split(".")[-1]) if "." in str(lot_sz) else 0
                close_sz = round(close_sz, decimals)
                side = "buy" if is_short else "sell"
                pos_side = "short" if is_short else "long"
                r = _v15_place_order(
                    client=client,
                    order_reason="v15_stop_loss",
                    source_coin=coin,
                    inst_id=inst_id,
                    side=side,
                    sz=close_sz,
                    td_mode="isolated",
                    pos_side=pos_side,
                )
                if r.get("ok"):
                    _log(f"[{coin}] 止损平仓 ({sl_type})")
                    _on_loss_trade(state, coin, reason=f"止损平仓({sl_type})")
                    try:
                        _save_trade_to_history(
                            coin, pos, current_price, f"sl_{sl_type}", profit_pct
                        )
                    except Exception:
                        pass
                    if coin in state["positions"]:
                        _mark_exit(state, coin)
                        del state["positions"][coin]
                    return True
                else:
                    err_str = str(r.get("error", r)) + str(r.get("raw", ""))
                    _log(f"[{coin}] 止损平仓失败: {r.get('error', r)}")
                    # 交易所已无持仓（sCode 51169）→ 视为已被外部止损平仓，按亏损清理
                    if "51169" in err_str or "don't have any positions" in err_str:
                        _log(f"[{coin}] 检测到交易所无持仓，按外部止损平仓处理")
                        _on_loss_trade(state, coin, reason=f"外部止损平仓({sl_type})")
                        try:
                            _save_trade_to_history(
                                coin, pos, current_price, f"external_sl_{sl_type}", profit_pct
                            )
                        except Exception:
                            pass
                        if coin in state["positions"]:
                            _mark_exit(state, coin)
                            del state["positions"][coin]
                        return True
            return False

        return False
    except Exception as e:
        _log(f"[{coin}] 止盈止损检查异常: {e}")
        return False


def _evaluate_signal_strength(elder_ray, direction="LONG"):
    """评估当前持仓方向的信号强度是否已弱化。

    基于 Elder-ray 趋势强度检测，判断持仓方向的信号是否仍然有效：
    - 多头持仓：STRONG_BULL / BULL_TREND → 信号仍强；BULL_REVERSAL / SIDEWAYS → 信号弱化
    - 空头持仓：STRONG_BEAR / BEAR_TREND → 信号仍强；BEAR_REVERSAL / SIDEWAYS → 信号弱化
    - 多空力量同时减弱（both_weakening）→ 信号弱化

    Args:
        elder_ray: calc_elder_ray() 返回的 dict（含 direction, strength, both_weakening 等）
        direction: 持仓方向 "LONG" 或 "SHORT"

    Returns:
        dict: {
            "signal_weak": bool,   # True 表示信号已弱化，建议止盈
            "score": float,        # 信号强度得分 0-100
            "reason": str,          # 弱化原因（用于日志）
        }
    """
    if not elder_ray or not isinstance(elder_ray, dict):
        return {"signal_weak": True, "score": 0, "reason": "elder_ray_data_missing"}

    er_direction = elder_ray.get("direction", "SIDEWAYS")
    strength = float(elder_ray.get("strength", 50))
    both_weakening = elder_ray.get("both_weakening", False)
    bull_out_of_control = elder_ray.get("bull_out_of_control", False)
    bear_out_of_control = elder_ray.get("bear_out_of_control", False)

    is_long = direction.upper() == "LONG"

    # ── 信号弱化判定 ──
    weak_reasons = []

    # 1. 方向逆转：持仓方向与 Elder-ray 方向不一致
    if is_long:
        strong_directions = ("STRONG_BULL", "BULL_TREND")
        weak_directions = ("BULL_REVERSAL", "STRONG_BEAR", "BEAR_TREND", "BEAR_REVERSAL")
        if er_direction in weak_directions:
            weak_reasons.append(f"方向逆转:{er_direction}")
        if bull_out_of_control:
            weak_reasons.append("多头失控:Bull转负")
    else:
        strong_directions = ("STRONG_BEAR", "BEAR_TREND")  # noqa: F841
        weak_directions = ("BEAR_REVERSAL", "STRONG_BULL", "BULL_TREND", "BULL_REVERSAL")
        if er_direction in weak_directions:
            weak_reasons.append(f"方向逆转:{er_direction}")
        if bear_out_of_control:
            weak_reasons.append("空头失控:Bear转正")

    # 2. 多空力量同时减弱 → 可能变盘
    if both_weakening:
        weak_reasons.append("多空同时减弱")

    # 3. 强度过低（仅在方向已不一致时作为额外弱化信号）
    if strength < 40 and weak_reasons:
        weak_reasons.append(f"强度过低:{strength:.0f}")

    signal_weak = len(weak_reasons) > 0
    reason = "; ".join(weak_reasons) if weak_reasons else "信号仍强"

    return {
        "signal_weak": signal_weak,
        "score": strength,
        "reason": reason,
    }


def check_time_exit(client, coin, pos, state):
    """
    分层超时离场评估（V15 自有逻辑 + 信号强度评估）。

    分层计时：
      - 有加仓：从最后一次加仓(last_addon_time)计时，先过黄金窗口再过超时阈值
      - 无加仓：从开仓(open_time)计时，过底仓超时阈值

    超时后决策（集成信号强度评估，类似易经推理 TimeoutProfitSwitchStrategy）：
      - 盈利 + 信号弱化 → 直接止盈平仓（不让利润回吐）
      - 盈利 + 信号仍强 → 提高止盈价（让利润奔跑，不超过原始止盈2倍）
      - 亏损未触发止损 → 继续持有（马丁策略允许较长持仓+较高波动）
      止损由 check_tp_sl 的动态止损线（日/周MA200）和 OCO 硬单保护
    """
    try:
        direction = pos.get("direction", "LONG")
        is_short = direction == "SHORT"
        params = _get_dynamic_params(client, coin, direction)
        current_price = params["current_price"]
        if current_price <= 0:
            return False

        now_utc = datetime.now(timezone.utc)
        addons = pos.get("addons", 0)

        # ── 分层计时 ──────────────────────────────────────────────
        if addons > 0 and pos.get("last_addon_time"):
            # 有加仓 → 从最后一次加仓计时
            base_time = datetime.fromisoformat(pos["last_addon_time"])
            max_hours = get_config_float("V15_MAX_POST_ADDON_HOURS", 24.0)
            golden_window = get_config_float("V15_GOLDEN_WINDOW_HOURS", 12.0)
        else:
            # 无加仓 → 从开仓计时
            open_time_str = pos.get("open_time")
            if not open_time_str:
                return False
            base_time = datetime.fromisoformat(open_time_str)
            max_hours = get_config_float("V15_MAX_BASE_HOLDING_HOURS", 48.0)
            golden_window = 0.0  # 底仓阶段无黄金窗口

        # Phase B+: 子形态持仓时间微调（±15~20%）
        holding_mult = pos.get("holding_mult", 1.0)
        if holding_mult != 1.0:
            max_hours *= holding_mult
            golden_window *= holding_mult

        if base_time.tzinfo is None:
            base_time = base_time.replace(tzinfo=timezone.utc)

        hold_hours = (now_utc - base_time).total_seconds() / 3600.0

        # 有加仓时：黄金窗口内不触发（让黑天鹅反弹充分发展）
        if golden_window > 0 and hold_hours < golden_window:
            return False

        # 未超时不触发
        if hold_hours < max_hours:
            return False

        # ── 超时决策 ──
        entry_price = pos["entry_price"]
        if is_short:
            profit_pct = (entry_price - current_price) / entry_price
        else:
            profit_pct = (current_price - entry_price) / entry_price

        _log(
            f"[{coin}] 持仓超时 {hold_hours:.1f}h (阈值={max_hours:.0f}h, 加仓={addons}), "
            f"盈亏={profit_pct:+.2%}"
        )

        # 净盈亏快照（USDT，扣手续费与资金费）——离场决策口径
        net = _net_pnl(client, coin, pos, current_price)
        pos["net_pnl_usdt"] = round(net["net_usdt"], 6)

        # ═══════════════════════════════════════════════════════════════
        # FIX-B: 两层超时硬闸——防止"僵尸仓"（SKHYNIX式11天+0.95%复现）
        # ═══════════════════════════════════════════════════════════════
        hard_gate_mult = get_config_float("V15_TIMEOUT_HARD_GATE_MULT", 3.0)  # 硬闸: max×3
        micro_profit_mult = get_config_float("V15_TIMEOUT_MICRO_GATE_MULT", 2.0)  # 微盈闸: max×2
        micro_profit_cap = get_config_float("V15_TIMEOUT_MICRO_PROFIT_CAP", 0.02)  # 微盈阈值 <2%

        # FIX-B 闸1：硬闸——持超max_hours×3（如36×3=108h=4.5天）不问盈亏强制止盈/止损
        # 2026-12-22 用户硬约束：必须净盈利 > 0 才平仓（亏损硬闸一律不平，继续持有等反弹）
        if hold_hours >= max_hours * hard_gate_mult:
            _allowed, _snap = _profit_only_gate(client, coin, pos, "FIX-B硬闸", current_price)
            if _allowed:
                _log(
                    f"[{coin}] FIX-B硬闸触发: hold={hold_hours:.0f}h>={max_hours*hard_gate_mult:.0f}h, "
                    f"净盈利{_snap['net_usdt']:+.4f}USDT, 不问信号强制止盈离场(释放名额)"
                )
                _execute_close_position(
                    client,
                    coin,
                    pos,
                    state,
                    reason=f"FIX-B_timeout_hard_gate_profit:{hold_hours:.0f}h",
                    exit_price=current_price,
                )
                return True
            else:
                _log(
                    f"[{coin}] FIX-B硬闸触发(亏损): hold={hold_hours:.0f}h>={max_hours*hard_gate_mult:.0f}h, "
                    f"净盈亏{_snap['net_usdt']:+.4f}USDT<=0 → 维持持仓(盈利才平仓)"
                )

        # FIX-B 闸2：微盈强止——持超max×2且名义微盈<2% → 仅当净盈利仍 > 0 才离场
        if 0 < profit_pct < micro_profit_cap and hold_hours >= max_hours * micro_profit_mult:
            _allowed, _snap = _profit_only_gate(client, coin, pos, "FIX-B微盈强止", current_price)
            if _allowed:
                elder_ray = params.get("elder_ray")
                signal = _evaluate_signal_strength(elder_ray, direction)
                _log(
                    f"[{coin}] FIX-B微盈强止触发: hold={hold_hours:.0f}h>={max_hours*micro_profit_mult:.0f}h, "
                    f"净盈利{_snap['net_usdt']:+.4f}USDT (名义{profit_pct:+.2%}), "
                    f"信号强度={signal['score']:.0f} → 止盈离场换强势币"
                )
                _execute_close_position(
                    client,
                    coin,
                    pos,
                    state,
                    reason=f"FIX-B_timeout_microprofit_gate:hold={hold_hours:.0f}h,pf={profit_pct*100:.2f}%",
                    exit_price=current_price,
                )
                return True

        if profit_pct > 0:
            # ── 盈利超时：先评估信号强度，再决定止盈还是提高 ──
            elder_ray = params.get("elder_ray")
            signal = _evaluate_signal_strength(elder_ray, direction)

            if signal["signal_weak"]:
                # 信号已弱化 → 仅在净盈利 > 0 时止盈平仓，否则继续持有
                _allowed, _snap = _profit_only_gate(
                    client, coin, pos, "超时盈利-信号弱化", current_price
                )
                if _allowed:
                    _log(
                        f"[{coin}] 超时盈利 净利{_snap['net_usdt']:+.4f}USDT (名义{profit_pct:+.2%}), "
                        f"信号弱化(强度={signal['score']:.0f}, 原因={signal['reason']}), 止盈平仓"
                    )
                    _execute_close_position(
                        client,
                        coin,
                        pos,
                        state,
                        reason=f"timeout_profit_signal_weak:{signal['reason']}",
                        exit_price=current_price,
                    )
                    return True
            else:
                # 信号仍强 → 提高止盈价让利润奔跑（上限 = 原始止盈 × 2.0，且不超过该仓 profile 硬顶）
                tp_profile = _resolve_pos_tp_profile(pos, coin)
                profile_cap = float(tp_profile["cap_pct"])
                original_tp = _clamp_tp_pct(
                    pos.get("original_tp_pct") or pos.get("take_profit_pct", BASE_TP_PCT),
                    tp_profile,
                )
                current_tp = _clamp_tp_pct(pos.get("take_profit_pct", original_tp), tp_profile)
                tp_hard_cap = min(original_tp * 2.0, profile_cap)
                new_tp = current_tp * 1.5
                capped_tp = min(new_tp, tp_hard_cap)
                if capped_tp > current_tp:
                    pos["take_profit_pct"] = capped_tp
                    sl_price = params.get("stop_loss_price")
                    _sync_tp_sl_orders(
                        client,
                        coin,
                        pos,
                        entry_price,
                        capped_tp,
                        sl_price,
                        current_price=current_price,
                    )
                    _log(
                        f"[{coin}] 超时盈利, 信号仍强(强度={signal['score']:.0f}), "
                        f"提高止盈 {current_tp:.2%} → {capped_tp:.2%}"
                        f" (原始={original_tp:.2%}, 硬顶={tp_hard_cap:.2%}), OCO挂单已同步"
                    )
                else:
                    pos["take_profit_pct"] = tp_hard_cap
                    _log(
                        f"[{coin}] 超时盈利, 信号仍强(强度={signal['score']:.0f}), "
                        f"止盈已达上限 {tp_hard_cap:.2%} (原始={original_tp:.2%}), 继续持有"
                    )
        else:
            # 亏损超时：未触发止损线则继续持有（马丁策略允许较长持仓等反弹）
            sl_price = params.get("stop_loss_price")
            sl_triggered = params.get("stop_loss_triggered", False)
            if sl_triggered:
                _log(f"[{coin}] 超时且已触发止损条件, 将由 check_tp_sl 处理平仓")
            else:
                _log(f"[{coin}] 超时亏损 {profit_pct:.2%}, 未触发止损线, 继续持有等反弹")

        return False

    except Exception as e:
        _log(f"[{coin}] 超时离场检查异常: {e}")
        return False


def _execute_close_position(client, coin, pos, state, reason="", exit_price=None, force=False):
    """平仓（支持多空方向）- 平仓前取消所有条件单 + 按实际PnL判定胜负

    2026-12-22 用户硬约束：默认必须净盈利 > 0 才允许平仓（force=True 仅限人工/异常清理）。
    """
    inst_id = pos["inst_id"]
    direction = pos.get("direction", "LONG")
    is_short = direction == "SHORT"
    try:
        entry_price = pos.get("entry_price", 0)
        final_exit_price = exit_price or pos.get("current_price", entry_price)

        if not force:
            allowed, _snap = _profit_only_gate(
                client, coin, pos, f"平仓({reason or 'unspecified'})", final_exit_price
            )
            if not allowed:
                return False

        # 计算盈亏百分比
        if entry_price > 0 and final_exit_price > 0:
            if is_short:
                profit_pct = (entry_price - final_exit_price) / entry_price
            else:
                profit_pct = (final_exit_price - entry_price) / entry_price
        else:
            profit_pct = pos.get("unrealized_pnl", 0) / max(1.0, pos.get("per_coin_budget", 1.0))

        if AUTO_EXECUTE:
            _cancel_addon_grid_orders(client, coin, pos)
            client.cancel_algo_orders(inst_id)

        lot_sz, ct_val = get_contract_info(client, inst_id)
        close_sz = math.floor(pos["sz"] / lot_sz) * lot_sz
        decimals = len(str(lot_sz).split(".")[-1]) if "." in str(lot_sz) else 0
        close_sz = round(close_sz, decimals)

        if AUTO_EXECUTE:
            # 做空平仓: side="buy", pos_side="short"; 做多平仓: side="sell", pos_side="long"
            side = "buy" if is_short else "sell"
            pos_side = "short" if is_short else "long"
            r = _v15_place_order(
                client=client,
                order_reason="v15_force_close",
                source_coin=coin,
                inst_id=inst_id,
                side=side,
                sz=close_sz,
                td_mode="isolated",
                pos_side=pos_side,
            )
            if r.get("ok"):
                is_profit = profit_pct >= 0
                pnl_label = f"盈利 {profit_pct:+.2%}" if is_profit else f"亏损 {profit_pct:+.2%}"
                _log(f"[{coin}] {direction} 平仓成功 ({reason}) | {pnl_label}")

                # 按实际盈亏判定胜场或败场
                if is_profit:
                    _on_win_trade(state, coin, reason=f"平仓({reason}) {pnl_label}")
                else:
                    _on_loss_trade(state, coin, reason=f"平仓({reason}) {pnl_label}")

                if coin in state["positions"]:
                    # 保存交易记录到 trade_history.json（供增量训练读取）
                    _save_trade_to_history(
                        coin=coin,
                        pos=pos,
                        exit_price=final_exit_price,
                        reason=reason,
                        profit_pct=profit_pct,
                    )
                    # 注册到 L4
                    _register_martin_trade_to_l4(
                        coin=coin,
                        pos=pos,
                        exit_price=final_exit_price,
                        exit_reason=reason,
                    )
                    _mark_exit(state, coin)
                    del state["positions"][coin]
                return True
            else:
                _log(f"[{coin}] 平仓失败: {r.get('error', r)}")
                return False
        return False
    except Exception as e:
        _log(f"[{coin}] 平仓异常: {e}")
        return False


def _execute_reduce_position(client, coin, pos, state, reduce_frac):
    """减仓（供 check_time_exit 调用，支持多空方向）"""
    inst_id = pos["inst_id"]
    direction = pos.get("direction", "LONG")
    is_short = direction == "SHORT"
    try:
        lot_sz, ct_val = get_contract_info(client, inst_id)
        reduce_sz = math.floor((pos["sz"] * reduce_frac) / lot_sz) * lot_sz
        decimals = len(str(lot_sz).split(".")[-1]) if "." in str(lot_sz) else 0
        reduce_sz = round(reduce_sz, decimals)

        if reduce_sz < lot_sz:
            _log(f"[{coin}] 减仓数量({reduce_sz})小于最小单位({lot_sz}), 跳过")
            return False

        if AUTO_EXECUTE:
            # 做空减仓: side="buy", pos_side="short"; 做多减仓: side="sell", pos_side="long"
            side = "buy" if is_short else "sell"
            pos_side = "short" if is_short else "long"
            r = _v15_place_order(
                client=client,
                order_reason="v15_reduce_position",
                source_coin=coin,
                inst_id=inst_id,
                side=side,
                sz=reduce_sz,
                td_mode="isolated",
                pos_side=pos_side,
            )
            if r.get("ok"):
                pos["sz"] -= reduce_sz
                _log(
                    f"[{coin}] {direction} 减仓成功 frac={reduce_frac:.0%} sz={reduce_sz} 剩余={pos['sz']}"
                )
                return True
            else:
                _log(f"[{coin}] 减仓失败: {r.get('error', r)}")
                return False
        return False
    except Exception as e:
        _log(f"[{coin}] 减仓异常: {e}")
        return False


ADDON_PCT_CHECK = ADDON_PCT  # 向后兼容别名

MAX_CONSECUTIVE_LOSSES_REBUILD = get_config_int("V15_MAX_CONSECUTIVE_LOSSES", 3)
_capital_rebuild_running = False


def _build_capital_rebuild_cmd(coins=None, mode: str = "weekly"):
    """构造策略参数寻优子进程命令；显式透传当前交易池以覆盖美股 profile。"""
    script = BASE_DIR / "run.py"
    action = "weekly" if str(mode).lower() in {"weekly", "optimize-weekly"} else "monthly"
    cmd = [sys.executable, str(script), "capital_engine", action]
    normalized = [str(c).strip() for c in (coins or []) if str(c).strip()]
    if normalized:
        cmd += ["--coins", ",".join(normalized)]
    return cmd


def _weekly_optimizer_timeout_sec() -> int:
    """周度寻优子进程超时；云端 21 币完整 BO+矩阵可能运行数小时。"""

    try:
        return max(1800, int(get_config_int("V15_WEEKLY_OPTIMIZER_TIMEOUT_SEC", 28800)))
    except (TypeError, ValueError):
        return 28800


def _notify_capital_rebuild_failure(reason: str, detail: str = ""):
    """月度报告子进程失败时通过监控接收器补一条通知（fail-open）。"""
    try:
        from capital_reporting import post_monitor_notification

        text = (
            "**V15 月度资金优化失败**\n"
            f"**原因**: {reason}\n"
            f"**时间**: {datetime.now(timezone.utc).isoformat()}\n"
            f"**详情**: {str(detail or '')[:800]}"
        )
        post_monitor_notification(text, level="P2")
    except Exception:
        pass


def trigger_capital_rebuild(state, reason=""):
    """异步触发资金管理引擎月度优化（不阻塞主循环）。

    当前子进程默认 report-only：只写报告并通过监控系统发飞书，不写 .env，
    因此也不重置连亏计数；风险评估器/分策略框架接入后再定义应用门禁。
    """
    global _capital_rebuild_running
    if _capital_rebuild_running:
        _log("[资金管理] 优化已在运行中，跳过")
        return

    def _run():
        global _capital_rebuild_running
        try:
            _capital_rebuild_running = True
            _log(f"[策略寻优] 触发周度寻优（门禁通过才发布），原因: {reason}")
            cmd = _build_capital_rebuild_cmd(COINS)
            timeout_sec = _weekly_optimizer_timeout_sec()
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                cwd=str(BASE_DIR),
                timeout=timeout_sec,
            )
            if result.returncode == 0:
                _log("[策略寻优] 周度报告/门禁裁决已生成（通过后版本化发布）")
                state["last_capital_rebuild"] = datetime.now(timezone.utc).isoformat()
                save_state(state)
            else:
                detail = result.stderr[-800:] or result.stdout[-800:]
                _log(f"[资金管理] 优化失败: {detail}")
                _notify_capital_rebuild_failure("子进程返回非零", detail)
        except subprocess.TimeoutExpired:
            hours = _weekly_optimizer_timeout_sec() / 3600
            _log(f"[资金管理] 优化超时（>{hours:.1f}小时）")
            _notify_capital_rebuild_failure(f"超时（>{hours:.1f}小时）")
        except Exception as e:
            _log(f"[资金管理] 优化异常: {e}")
            _notify_capital_rebuild_failure("运行异常", str(e))
        finally:
            _capital_rebuild_running = False

    threading.Thread(target=_run, daemon=True).start()


WEEKLY_OPTIMIZER_REPORT_FILE = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "capital_manager"
    / "latest_weekly_optimizer_report.json"
)


def _weekly_report_iso_key(report_path) -> tuple[int, int] | None:
    """读取周报 report_date 的 ISO 周年/周号；无法解析时返回 None。"""

    try:
        path = Path(report_path)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = str(data.get("report_date") or "").strip()
        if not raw:
            return None
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        iso = dt.isocalendar()
        return int(iso[0]), int(iso[1])
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def check_weekly_rebuild(state, now=None, report_path=WEEKLY_OPTIMIZER_REPORT_FILE):
    """检查是否需要运行周度策略参数寻优（UTC 周一；同 ISO 周已有周报则不重复）。"""

    try:
        from strategy_optimizer_governance import should_trigger_weekly

        current_time = now or datetime.now(timezone.utc)
        weekday = get_config_int("V15_OPTIMIZER_WEEKDAY", 0)
        should_run = should_trigger_weekly(
            current_time,
            state.get("last_capital_rebuild"),
            weekday=weekday,
        )
        if not should_run:
            return False

        report_iso = _weekly_report_iso_key(report_path)
        current_iso = current_time.isocalendar()
        if report_iso == (int(current_iso[0]), int(current_iso[1])):
            return False
        return True
    except Exception as exc:
        # 调度器异常不应影响交易主循环；失败时不主动触发重任务。
        _log(f"[策略寻优] 周度调度判断异常，跳过本轮: {exc}")
        return False


def check_monthly_rebuild(state):
    """已弃用：保留旧名称作为周度寻优调度入口的兼容别名。"""

    return check_weekly_rebuild(state)


_lot_size_cache = {}
_ct_val_cache = {}


def get_contract_info(client, inst_id):
    """获取合约信息（lotSz, ctVal）带缓存"""
    if inst_id in _lot_size_cache and inst_id in _ct_val_cache:
        return _lot_size_cache[inst_id], _ct_val_cache[inst_id]
    try:
        r = client._get(
            "/api/v5/public/instruments", {"instId": inst_id, "instType": "SWAP"}, auth=False
        )
        if r.get("code") == "0" and r.get("data"):
            lot_sz = float(r["data"][0].get("lotSz", 1))
            ct_val = float(r["data"][0].get("ctVal", 1))
            _lot_size_cache[inst_id] = lot_sz
            _ct_val_cache[inst_id] = ct_val
            return lot_sz, ct_val
    except Exception:
        pass
    _lot_size_cache[inst_id] = 0.01
    _ct_val_cache[inst_id] = 1.0
    return 0.01, 1.0


def calc_lot_sz(notional_usd, price, lot_sz, ct_val):
    """根据名义价值计算张数（OKX合约sz是张数，不是币数）"""
    if ct_val <= 0 or price <= 0:
        return 0
    sz_raw = notional_usd / (ct_val * price)
    sz_adj = math.floor(sz_raw / lot_sz) * lot_sz
    if sz_adj < lot_sz:
        return 0
    decimals = len(str(lot_sz).split(".")[-1]) if "." in str(lot_sz) else 0
    return round(sz_adj, decimals)


def reconcile_positions_with_exchange(client, state, tag="trader"):
    """把 state 持仓与交易所实际持仓对齐（2026-12-22 要求）。

    - state 有、交易所有 → 更新 mark/upl/净盈亏
    - state 有、交易所无 → 外部平仓（手动/强平/OCO/其它系统 reduceOnly）→ 清理残留仓、释放名额
    - 交易所有、state 无 → 外部开仓（仅记录，不接管）
    防误删：只有交易所返回 ok 且明确无该持仓时才判定外部平仓。

    返回 (externally_closed:set, externally_opened:set, api_ok:bool)
    """
    all_resp = client.get_all_positions()
    if not all_resp.get("ok"):
        _log(
            f"[对账-{tag}] ⚠️ 持仓查询失败: {all_resp.get('error', 'unknown')} — 保留 state 原状，不删除任何持仓"
        )
        return set(), set(), False

    exchange_positions = all_resp.get("positions", {}) or {}
    state_positions = set(state.get("positions", {}).keys())
    exchange_pos_keys = set(exchange_positions.keys())

    # 1. state 有、交易所无 → 外部平仓
    externally_closed = state_positions - exchange_pos_keys
    for coin in list(externally_closed):
        pos = state["positions"][coin]
        direction = pos.get("direction", "LONG")
        is_short = direction == "SHORT"
        entry_price = float(pos.get("entry_price") or 0)
        # current_price 可能是 None（对账前未刷新行情）→ 回退开仓价，避免 None > 0 抛错中断对账
        current_price = float(pos.get("current_price") or entry_price)

        if entry_price > 0 and current_price > 0:
            profit_pct = (
                (entry_price - current_price) / entry_price
                if is_short
                else (current_price - entry_price) / entry_price
            )
        else:
            profit_pct = 0.0

        is_profit = profit_pct >= 0
        pnl_label = f"盈利 {profit_pct:+.2%}" if is_profit else f"亏损 {profit_pct:+.2%}"
        _log(
            f"[{coin}] ⚠️ 检测到外部平仓(对账-{tag}): entry={entry_price:.4f} sz={pos.get('sz')} | {pnl_label}"
        )

        if is_profit:
            _on_win_trade(state, coin, reason=f"外部平仓(external_close) {pnl_label}")
        else:
            _on_loss_trade(state, coin, reason=f"外部平仓(external_close) {pnl_label}")

        _register_martin_trade_to_l4(
            coin=coin,
            pos=pos,
            exit_price=current_price,
            exit_reason="external_close",
        )
        try:
            _cancel_addon_grid_orders(client, coin, pos)
        except Exception as _e:
            _log(f"[{coin}] 外部平仓撤加仓网格单异常: {_e}")
        try:
            _save_trade_to_history(coin, pos, current_price, "external_close", profit_pct)
        except Exception:
            pass
        if coin in state["positions"]:
            _mark_exit(state, coin)
            del state["positions"][coin]

    # 2. 交易所中有但 state 中没有 → 外部开仓（策略不负责，仅记录）
    externally_opened = exchange_pos_keys - state_positions
    for coin in externally_opened:
        p = exchange_positions[coin]
        _log(
            f"[{coin}] ⚠️ 检测到外部开仓(对账-{tag}): avg_px={p['avg_px']:.4f} pos={p['pos']} upl={p['upl']:.2f}"
        )

    # 3. 两边都有 → 更新盈亏信息（含净盈亏口径）
    for coin in state_positions & exchange_pos_keys:
        p = exchange_positions[coin]
        pos = state["positions"][coin]
        # 持仓量/均价以交易所为准（外部平仓后遗留网格单成交会造成 state 与交易所漂移）
        ex_sz = float(p.get("pos") or 0)
        ex_avg = float(p.get("avg_px") or 0)
        st_sz = float(pos.get("sz") or 0)
        st_entry = float(pos.get("entry_price") or 0)
        sz_drift = abs(ex_sz - st_sz) > max(1e-9, st_sz * 1e-6)
        px_drift = st_entry > 0 and ex_avg > 0 and abs(ex_avg - st_entry) / st_entry > 0.001
        if sz_drift or px_drift:
            _log(
                f"[{coin}] 持仓修正(对账-{tag}): state sz={st_sz} entry={st_entry:.4f} → "
                f"交易所 sz={ex_sz} entry={ex_avg:.4f}"
            )
            pos["sz"] = ex_sz
            if ex_avg > 0:
                pos["entry_price"] = ex_avg
                pos["open_price"] = ex_avg
            pos["notional_usd"] = float(p.get("notional_usd") or 0) or (
                ex_sz * float(pos.get("ct_val") or 1.0) * ex_avg
            )
            _NET_PNL_CACHE.pop(coin, None)
        # 存量持仓按其冻结 profile（或缺省 legacy）收敛到对应硬边界。
        tp_profile = _resolve_pos_tp_profile(pos, coin)
        tp_floor = float(tp_profile["floor_pct"])
        tp_cap = float(tp_profile["cap_pct"])
        raw_tp = pos.get("take_profit_pct")
        if raw_tp is not None and float(raw_tp) != _clamp_tp_pct(raw_tp, tp_profile):
            fixed = _clamp_tp_pct(raw_tp, tp_profile)
            _log(
                f"[{coin}] 止盈修正(对账-{tag}): {float(raw_tp):.4f} → {fixed:.4f} "
                f"([{tp_floor:.0%},{tp_cap:.0%}] {tp_profile['profile_schema']})"
            )
            pos["take_profit_pct"] = fixed
        if pos.get("original_tp_pct") is not None:
            pos["original_tp_pct"] = _clamp_tp_pct(pos["original_tp_pct"], tp_profile)
        pos["current_price"] = p.get("mark_px", 0)
        pos["unrealized_pnl"] = p.get("upl", 0)
        pos["upl_ratio"] = p.get("upl_ratio", 0)
        pos["notional_usd"] = p.get("notional_usd", pos.get("notional_usd", 0))
        pos["net_pnl_usdt"] = round(
            float(p.get("upl", 0) or 0)
            + float(p.get("realized_pnl", 0) or 0)
            + float(p.get("fee", 0) or 0)
            + float(p.get("funding_fee", 0) or 0),
            6,
        )

        entry = pos.get("entry_price", 0)
        mark = p.get("mark_px", 0)
        if entry > 0 and mark > 0:
            direction = pos.get("direction", "LONG")
            pos["profit_pct"] = (
                (entry - mark) / entry if direction == "SHORT" else (mark - entry) / entry
            )

    if externally_closed:
        _log(
            f"[对账-{tag}] 清理残留仓位 {len(externally_closed)} 个: {sorted(externally_closed)} → "
            f"当前持仓 {len(state.get('positions', {}))}/{MAX_CONCURRENT_POSITIONS}"
        )
    return externally_closed, externally_opened, True


def run_light_poll_cycle():
    """轻量轮询：只同步持仓状态+盈亏，不做交易决策

    用途：
    - 每5分钟执行一次，同步交易所真实持仓到state
    - 检测外部平仓（手动操作等）
    - 更新持仓盈亏信息（current_price, unrealized_pnl, profit_pct）
    - 为1小时完整轮询提供准确的持仓状态，避免策略基于过期持仓做决策

    与完整轮询的区别：
    - 不做信号计算（不调用 get_v15_decision）
    - 不执行交易（不开仓、不加仓、不平仓）
    - 不挂OCO条件单
    - 只查仓+对比+更新state

    防误删保护：
    - API 调用失败（限流/网络）时，保留 state 中的持仓记录，不视为"外部平仓"
    - 只有 API 明确返回成功且持仓数为 0 时，才判定为外部平仓
    """
    state = load_state()
    client = _get_okx_client()

    if not client:
        _log("[轻量轮询] OKX客户端不可用, 跳过")
        return

    _log("=== 轻量轮询开始 ===")

    externally_closed, externally_opened, api_ok = reconcile_positions_with_exchange(
        client, state, tag="poll_light"
    )

    if not api_ok:
        # API 失败 — 保留 state 原状，只更新 last_poll
        state["last_poll"] = datetime.now(timezone.utc).isoformat()
        save_state(state)
        remaining = list(state.get("positions", {}).keys())
        _log(f"=== 轻量轮询完成(降级) | 持仓:{len(remaining)} (state 未变更) ===")
        for coin in remaining:
            pos = state["positions"][coin]
            pnl = pos.get("unrealized_pnl", 0)
            pnl_pct = pos.get("profit_pct", 0)
            _log(
                f"  [{coin}] mark=${pos.get('current_price', 0):.4f} pnl=${pnl:.2f} ({pnl_pct:+.2%}) [stale]"
            )
        return

    state["last_poll"] = datetime.now(timezone.utc).isoformat()
    save_state(state)

    # 输出监控摘要
    remaining = list(state.get("positions", {}).keys())
    _log(
        f"=== 轻量轮询完成 | 持仓:{len(remaining)} 外部平仓:{len(externally_closed)} 外部开仓:{len(externally_opened)} ==="
    )
    if remaining:
        for coin in remaining:
            pos = state["positions"][coin]
            pnl = pos.get("unrealized_pnl", 0)
            pnl_pct = pos.get("profit_pct", 0)
            _log(
                f"  [{coin}] mark=${pos.get('current_price', 0):.4f} pnl=${pnl:.2f} ({pnl_pct:+.2%})"
            )


def manage_all_positions(client):
    """持仓管理完整周期（不含信号计算和开仓）

    由 DreamOS V15Executor 薄包装层调用，封装以下逻辑：
    1. 冷却期检查（exit_cooldown_if_expired + is_in_cooldown）
    2. 月度重建检查（check_monthly_rebuild + trigger_capital_rebuild）
    3. 反弹监控（影子模式，仅输出不决策）
    4. 遍历持仓执行管理链路：
       check_take_profit → check_time_exit
       → _check_addon_grid_status → execute_addon
       → _update_tp_sl_dynamic
    5. 保存状态并返回结构化管理结果摘要

    Args:
        client: 交易客户端实例（由调用方注入，兼容 14-V15 接口）

    Returns:
        Dict: 管理结果摘要
        {
            "managed_count": int,      # 管理的持仓数量
            "closed_count": int,       # 本轮平仓数量
            "addon_count": int,        # 本轮加仓数量
            "cooldown_active": bool,   # 冷却期是否激活
            "details": [               # 逐币种管理详情
                {"coin": str, "action": str, "pnl": float}, ...
            ]
        }
    """
    state = load_state()

    if not client:
        _log("[manage_all_positions] 客户端不可用, 跳过本轮")
        save_state(state)
        return {
            "managed_count": 0,
            "closed_count": 0,
            "addon_count": 0,
            "cooldown_active": False,
            "details": [],
        }

    # ── 与交易所对账：清理已被外部平掉的幽灵仓，释放持仓名额（2026-12-22）──
    _NET_PNL_CACHE.clear()
    try:
        reconcile_positions_with_exchange(client, state, tag="manage")
        save_state(state)
    except Exception as _e:
        _log(f"[对账-manage] 异常(忽略，不阻断本轮): {_e}")

    # ── 冷却状态检查（每轮必检）──
    exit_cooldown_if_expired(state)
    in_cd, remain_hours, cd_reason = is_in_cooldown(state)
    if in_cd:
        _log(
            f"[风控-冷却] 交易暂停中，剩余 {remain_hours:.1f}h "
            f"(原因: {cd_reason})，跳过开仓，仅监控现有持仓"
        )

    # ── 周度策略参数寻优检查 ──
    if check_weekly_rebuild(state):
        trigger_capital_rebuild(state, reason="周度定时策略参数寻优（UTC 周一）")

    # ── 反弹监控（影子模式：只输出不决策）──
    if BOUNCE_MONITOR_ENABLED:
        _log("--- 反弹潜力监控（影子模式）---")
        try:
            signal_result = monitor_bounce_signals(COINS, lookback=60, min_signals=1)
            if signal_result["highlighted_count"] > 0:
                for r in signal_result["highlighted"]:
                    triggers = ", ".join(r["triggered_list"])
                    _log(f"[{r['coin']}] 信号触发({triggers}): n_triggered={r['n_triggered']}")
                highlighted_coins = ", ".join([r["coin"] for r in signal_result["highlighted"]])
                _log(f"潜在高价值币种({signal_result['highlighted_count']}个): {highlighted_coins}")
            else:
                _log("无信号触发币种")
        except Exception as e:
            _log(f"信号监控异常: {e}")
        _log("--- 监控结束 ---")

    # ── 持仓管理 ──
    managed_count = 0
    closed_count = 0
    addon_count = 0
    details = []

    _log(f"=== 持仓管理开始 ({len(COINS)}币种, 持仓{len(state['positions'])}个) ===")

    for coin in COINS:
        try:
            if coin in state["positions"]:
                pos = state["positions"][coin]
                managed_count += 1

                # 兼容旧持仓：补充移动止盈状态字段
                if "trailing_active" not in pos:
                    pos["trailing_active"] = False
                    pos["trailing_price"] = None
                    pos["peak_price"] = pos.get("entry_price", 0)

                action = "HOLD"
                pnl = 0.0

                if not check_take_profit(client, coin, pos, state):
                    if not check_time_exit(client, coin, pos, state):
                        # 先检查加仓网格挂单状态（已成交则更新持仓）
                        _check_addon_grid_status(client, coin, pos)
                        # execute_addon 作为兜底：网格未覆盖或挂单失败时市价加仓
                        added = execute_addon(client, coin, pos, state)
                        if added:
                            action = "ADDON"
                            addon_count += 1
                        else:
                            _update_tp_sl_dynamic(client, coin, pos)
                            action = "MANAGE"
                    else:
                        action = "TIME_EXIT"
                        closed_count += 1
                        pnl = pos.get("realized_pnl", 0)
                else:
                    action = "TP_HIT"
                    closed_count += 1
                    pnl = pos.get("realized_pnl", 0)

                details.append({"coin": coin, "action": action, "pnl": pnl})

            save_state(state)

        except Exception as e:
            _log(f"[{coin}] 持仓管理异常: {e}")
            details.append({"coin": coin, "action": "ERROR", "pnl": 0.0})

    _log(
        f"=== 持仓管理完成 | 管理:{managed_count} 平仓:{closed_count} 加仓:{addon_count} "
        f"冷却:{'是' if in_cd else '否'} ==="
    )
    save_state(state)

    return {
        "managed_count": managed_count,
        "closed_count": closed_count,
        "addon_count": addon_count,
        "cooldown_active": in_cd,
        "details": details,
    }


def run_poll_cycle():
    """执行一次完整轮询（信号计算+交易执行）"""
    state = load_state()
    _warn_select_config_once()
    _reset_select_context()
    client = _get_okx_client()

    if not client:
        _log("OKX客户端不可用, 跳过本轮")
        save_state(state)
        return

    # ── 与交易所对账：清理幽灵仓、释放名额，再进入决策（2026-12-22）──
    _NET_PNL_CACHE.clear()
    try:
        reconcile_positions_with_exchange(client, state, tag="trader")
        save_state(state)
    except Exception as _e:
        _log(f"[对账-trader] 异常(忽略，不阻断本轮): {_e}")

    # 8h 刷新公共代币池（对账后再刷新，幽灵仓不再占用币池保留名额）
    refresh_coin_pool(held_coins=list(state.get("positions", {}).keys()))

    # 类别风险档、槽位组用量与周期参数 Provider 审计：每轮写 snapshot 供只读 API 使用。
    try:
        _refresh_class_policy_snapshot(state, client)
    except Exception as _policy_exc:
        _log(f"[类别策略快照] 刷新失败(保留上一轮 snapshot，不阻断交易): {_policy_exc}")

    # ── 冷却状态检查（每轮必检）──
    exit_cooldown_if_expired(state)
    in_cd, remain_hours, cd_reason = is_in_cooldown(state)
    if in_cd:
        _log(
            f"[风控-冷却] 交易暂停中，剩余 {remain_hours:.1f}h "
            f"(原因: {cd_reason})，跳过开仓，仅监控现有持仓"
        )

    if check_weekly_rebuild(state):
        trigger_capital_rebuild(state, reason="周度定时策略参数寻优（UTC 周一）")

    _log(f"=== 开始轮询 ({len(COINS)}币种) ===")

    # 信号强度优先：开仓前预扫描全部未持仓币，按 conf 降序（优先币组置前）排定遍历顺序
    if V15_SIGNAL_PRIORITY_ENABLED:
        try:
            _prescan_signal_priority(state)
        except Exception as _e:
            _log(f"[信号优先] 预扫描失败，回退原顺序: {_e}")

    # 异常信号监控（影子模式：只输出不决策）
    if BOUNCE_MONITOR_ENABLED:
        _log("--- 反弹潜力监控（影子模式）---")
        try:
            signal_result = monitor_bounce_signals(COINS, lookback=60, min_signals=1)
            if signal_result["highlighted_count"] > 0:
                for r in signal_result["highlighted"]:
                    triggers = ", ".join(r["triggered_list"])
                    _log(f"[{r['coin']}] 信号触发({triggers}): n_triggered={r['n_triggered']}")
                highlighted_coins = ", ".join([r["coin"] for r in signal_result["highlighted"]])
                _log(f"潜在高价值币种({signal_result['highlighted_count']}个): {highlighted_coins}")
            else:
                _log("无信号触发币种")
        except Exception as e:
            _log(f"信号监控异常: {e}")
        _log("--- 监控结束 ---")

    for coin in _iterate_coins():
        try:
            if coin in state["positions"]:
                pos = state["positions"][coin]

                # 兼容旧持仓：补充移动止盈状态字段
                if "trailing_active" not in pos:
                    pos["trailing_active"] = False
                    pos["trailing_price"] = None
                    pos["peak_price"] = pos.get("entry_price", 0)

                if not check_take_profit(client, coin, pos, state):
                    if not check_time_exit(client, coin, pos, state):
                        # 先检查加仓网格挂单状态（已成交则更新持仓）
                        _check_addon_grid_status(client, coin, pos)
                        # execute_addon 作为兜底：网格未覆盖或挂单失败时市价加仓
                        added = execute_addon(client, coin, pos, state)
                        if not added:
                            _update_tp_sl_dynamic(client, coin, pos)
            else:
                # 复用预扫描结果（信号优先模式），避免重复拉 K 线
                decision = _poll_decisions.get(coin) or get_v15_decision(coin)
                _poll_decisions[coin] = decision
                action = decision.get("action", "WAIT")
                conf = decision.get("confidence", 0)

                # 支持多空开仓信号：OPEN_BULL（做多）和 OPEN_BEAR（做空）
                # 门槛按 tier 分级（结构信号 60 / 单指标 72），完整闸门在 execute_open_position
                if action in ("OPEN_BULL", "OPEN_BEAR") and conf >= _entry_conf_threshold(decision):
                    _log(f"[{coin}] 信号触发: {action} conf={conf}%")

                    # 门禁0: 形态切换冷却期禁止开新仓（Phase A+）
                    dir_ctx = decision.get("direction_ctx") or {}
                    if dir_ctx.get("regime_in_cooldown"):
                        # 死锁修复(2026-08-09): 冷却期只应阻止与形态切换方向一致的开仓
                        # 当V15_ALLOW_SHORT=false且形态切到SHORT_ALLOWED时，
                        # 做多开仓不应被阻止（因为系统本来就不做空，做多是逆势抄底）
                        regime = dir_ctx.get("regime", "")
                        is_short_signal = action == "OPEN_BEAR"
                        allow_short = V15_ALLOW_SHORT

                        # 场景1: 做空信号 + 冷却期 → 允许（因为做空被禁用，此分支不会执行到）
                        # 场景2: 做多信号 + 冷却期 + V15_ALLOW_SHORT=false + 形态SHORT_ALLOWED
                        #   → 放行：做多是逆势抄底，不受形态切换影响
                        if is_short_signal and not allow_short:
                            # 做空信号但做空被禁用，跳过
                            _log(f"[{coin}] 做空信号但V15_ALLOW_SHORT=false，跳过")
                            _mark_outcome(coin, "blocked_short_disabled")
                            continue

                        # 冷却期只在以下场景阻止开仓：
                        # 1. 做多信号 + 形态刚从LONG切到其他 → 不做逆势
                        # 2. 做空信号（已在上面处理）
                        # 如果形态是SHORT_ALLOWED但做空被禁用，做多信号放行
                        if regime == "short_allowed" and not allow_short and not is_short_signal:
                            _log(
                                f"[{coin}] 形态SHORT_ALLOWED但V15_ALLOW_SHORT=false，放行做多（逆势抄底）"
                            )
                            # 放行，继续后续检查
                        elif dir_ctx.get("regime_in_cooldown"):
                            _log(f"[{coin}] 形态切换冷却期，暂停开新仓")
                            _mark_outcome(coin, "blocked_regime_cooldown")
                            continue

                    # 门禁1: 冷却期禁止开新仓
                    if in_cd:
                        _log(f"[{coin}] 冷却期禁止开仓，" f"剩余 {remain_hours:.1f}h，跳过")
                        _mark_outcome(coin, "blocked_cooldown", f"剩余{remain_hours:.1f}h")
                    else:
                        # 门禁2: 单次轮询/全局最多3仓（MAX_CONCURRENT_POSITIONS）
                        pos_count = len(state.get("positions", {}))
                        if pos_count >= MAX_CONCURRENT_POSITIONS:
                            # 满仓是马丁运行的常态；写 entry_blocks 供 API 区分全局槽满，
                            # 但不发飞书，避免每轮每个候选重复噪音。
                            state.setdefault("entry_blocks", {})[coin] = {
                                "reason": "GLOBAL_SLOT_CAP_EXCEEDED",
                                "reason_codes": ["GLOBAL_SLOT_CAP_EXCEEDED"],
                                "source": "global_slots",
                                "global_positions": pos_count,
                                "global_cap": MAX_CONCURRENT_POSITIONS,
                                "ts": int(time.time()),
                            }
                            _log(
                                f"[风控-门禁][{coin}] 持仓数上限 ({pos_count}/"
                                f"{MAX_CONCURRENT_POSITIONS})，禁止开新仓"
                            )
                            _mark_outcome(
                                coin,
                                "blocked_max_positions",
                                f"{pos_count}/{MAX_CONCURRENT_POSITIONS}",
                            )
                        else:
                            _opened = execute_open_position(client, coin, decision, state)
                            _mark_outcome(coin, "opened" if _opened else "open_rejected")
                else:
                    _log(f"[{coin}] 等待: {action} conf={conf}%")
                    _mark_outcome(coin, "wait", action)

            save_state(state)

        except Exception as e:
            _log(f"[{coin}] 轮询异常: {e}")

    win_rate = (
        (state["total_wins"] / state["total_trades"] * 100) if state["total_trades"] > 0 else 0
    )
    _log(
        f"=== 轮询完成 | 持仓:{len(state['positions'])} 总交易:{state['total_trades']} 胜率:{win_rate:.1f}% ==="
    )
    save_state(state)

    # 影子日志：本轮技术决策已全部产生，此时落盘一次（SPEC §8 / I13）
    _emit_select_shadow_log()

    # 链路监控：常开一行结构化记录（信号/技评/排序/拦截结局/保证金利用率+超限告警）
    # P1-①：落盘前先做一次加仓网格一致性巡检（只读），缺口写进 grid/grid_gap 并告警
    _refresh_grid_audit(client, state)
    _emit_chain_record(state)

    # ── 增量在线学习：主循环末尾自动检查 ──
    if V15_INCREMENTAL_LEARNING:
        try:
            _check_incremental_retrain()
        except Exception as _e:
            _log(f"[增量学习] 检查异常: {_e}")


# ── 增量在线学习：后台线程单例，防止重复触发 ──
_INCREMENTAL_THREAD = None


def _check_incremental_retrain():
    """主循环末尾检查是否满足增量训练触发条件。

    触发条件：累积新交易数 >= V15_INCREMENTAL_MIN_TRADES（默认 5 笔）
    执行方式：后台线程异步执行重训，避免阻塞主循环
    重训完成后：双基线评估（静态 v15 + 动态最优版本），通过则热切换晋升
    """
    global _INCREMENTAL_THREAD
    # 已有重训线程在跑，跳过
    if _INCREMENTAL_THREAD is not None and _INCREMENTAL_THREAD.is_alive():
        _log("[增量学习] 上一轮重训仍在执行，跳过")
        return

    try:
        from ab_shadow_comparator import ABShadowComparator  # noqa: F401
        from incremental_trainer import TRIGGER_THRESHOLD, IncrementalTrainer

        _ab_comp = _get_ab_comparator()
        _trainer = IncrementalTrainer(
            model_base_dir=str(BASE_DIR / "data" / "phase_d_models"),
            state_file=str(BASE_DIR / "data" / "incremental_trainer_state.json"),
            ab_comparator=_ab_comp,
            min_new_trades=V15_INCREMENTAL_MIN_TRADES,
        )

        # 检查累积新交易数
        check = _trainer.check_new_trades()
        if not check.get("should_retrain", False):
            _log(
                f"[增量学习] 新交易 {check.get('new_trades', 0)}/{V15_INCREMENTAL_MIN_TRADES}，未达阈值，跳过"
            )
            return

        _log(f"[增量学习] 达到阈值（{check.get('new_trades', 0)} 笔新交易），启动后台重训")

        # 后台线程执行重训
        def _retrain_worker():
            global _INCREMENTAL_THREAD
            try:
                _log("[增量学习] 重训开始...")
                result = _trainer.run_retrain_cycle(trigger=TRIGGER_THRESHOLD)
                status = result.get("status", "unknown")
                if status == "skipped":
                    _log(f"[增量学习] 重训跳过: {result.get('reason', '')}")
                else:
                    _log("[增量学习] 重训完成，开始双基线评估...")
                    promote_result = _trainer.evaluate_and_promote()
                    action = promote_result.get("action", "unknown")
                    transition = promote_result.get("transition", "")
                    new_status = promote_result.get("new_status", "")
                    _log(
                        f"[增量学习] 评估完成: action={action} transition={transition} new_status={new_status}"
                    )
                    if action == "promoted":
                        _log("[增量学习] ✅ 新版本晋升 LIVE，已热切换模型")
                    elif action == "rejected":
                        _log("[增量学习] ❌ 新版本劣于基线，拒绝晋升，旧版本继续服务")
                    else:
                        _log(f"[增量学习] ⏸ 新版本待评估: {promote_result}")
            except Exception as e:
                _log(f"[增量学习] 重训异常: {e}")
                import traceback

                _log(traceback.format_exc())
            finally:
                _INCREMENTAL_THREAD = None

        _INCREMENTAL_THREAD = threading.Thread(
            target=_retrain_worker, name="incremental-retrain", daemon=True
        )
        _INCREMENTAL_THREAD.start()
    except ImportError as e:
        _log(f"[增量学习] 模块导入失败: {e}")
    except Exception as e:
        _log(f"[增量学习] 检查异常: {e}")


def main():
    _log("V15 经典马丁策略自动交易器启动")
    # 重启留痕：每次进程启动记录代码版本 + 追加审计行（判断“有变更/无变更”重启）
    _ver = _code_version_info()
    _append_restart_audit(_ver)
    _log(
        f"  版本: sha={_ver['sha']} branch={_ver['branch']} "
        f"工作区脏={_ver['dirty']} pid={os.getpid()}"
    )
    _log(f"  币种: {COINS}")
    _log(f"  轮询间隔: {POLL_INTERVAL}s")
    _log(f"  自动执行: {AUTO_EXECUTE}")
    _log(f"  最大加仓: {MAX_ADDONS}次")
    _log(f"  止盈: {BASE_TP_PCT:.0%}")
    _log(f"  允许做空: {V15_ALLOW_SHORT}")
    # ── 实盘风控配置（2026-07-31）──
    consec_threshold = get_config_int("V15_MAX_CONSECUTIVE_LOSSES", 6)
    cooldown_h = get_config_int("V15_COOLDOWN_HOURS", 48)
    gate_enabled = RISK_GATE_ENABLED
    max_pos = get_config_int("MAX_CONCURRENT_POSITIONS", 3)
    _log(
        f"  实盘风控: 连亏≥{consec_threshold}笔 → {cooldown_h}h冷却 | "
        f"最大持仓 {max_pos} 笔 | 门禁: {'开启' if gate_enabled else '影子模式'} "
        f"| 飞书告警: {'开启' if V15_FEISHU_ALERT_ENABLED else '关闭'}"
    )
    _log(
        f"  增量学习: {'开启' if V15_INCREMENTAL_LEARNING else '关闭'}"
        f" | 触发阈值: {V15_INCREMENTAL_MIN_TRADES} 笔新交易"
        f" | Timing: {'开启' if V15_USE_TIMING_GATE else '关闭'}"
    )
    # 启动飞书通知
    details = {
        "币种池": f"{len(COINS)}个",
        "轮询间隔": f"{POLL_INTERVAL}s",
        "最大持仓": f"{max_pos}笔",
        "连亏阈值": f"{consec_threshold}笔",
        "冷却时长": f"{cooldown_h}h",
        "自动执行": AUTO_EXECUTE,
        "门禁模式": "实盘阻断" if gate_enabled else "影子模式",
        "允许做空": V15_ALLOW_SHORT,
        "版本": f"{_ver['sha']}@{'dirty' if _ver['dirty'] else 'clean'}",
    }
    alert = _get_feishu_alert()
    if alert is not None:
        try:
            alert.notify_system_start(V15_SYSTEM_NAME, details)
        except Exception as e:
            _log(f"[飞书告警] 启动通知失败: {e}")
    _feishu_alert_v15("system", "info", "🚀 V15马丁策略交易器已启动", details)

    def handle_signal(signum, frame):
        _log("收到退出信号, 保存状态...")
        state = load_state()
        save_state(state)
        sys.exit(0)

    sig_module.signal(sig_module.SIGINT, handle_signal)
    sig_module.signal(sig_module.SIGTERM, handle_signal)

    while True:
        try:
            run_poll_cycle()
        except Exception as e:
            _log(f"轮询周期异常: {e}")

        _log(f"等待 {POLL_INTERVAL}s 后下一轮...")
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
