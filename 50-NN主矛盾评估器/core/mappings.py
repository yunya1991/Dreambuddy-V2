"""50 自有的 source 映射表（禁止复用 23 的键，否则 11-* 源退化为 C3/0.05）。"""

from __future__ import annotations

import json
import os
from pathlib import Path

VALID_DIMENSIONS = {"D1", "D2", "D3", "D4", "C6", "C7", "C8", "NEWS"}
VALID_HORIZONS = {"minutes", "hours", "days", "weeks"}
VALID_INTENTS = {"trend", "reversal", "event_shock"}

# N3（SPEC-M1 M4）：角色四分。
# macro_force 源产 D1/days 维度的 path，参与宏观力量裁决；
# macro_factor 为 43 逐币宏观因子（P2 独立角色，产 D1/days path）；
# constraint 源不产 path（40 全局约束，仅裁决后收紧）；
# self_mirror 源不产 path（自环反馈，不重复投票）；
# external 源产微观路径。
MACRO_FORCE_SOURCES = {"40-cycle", "40-divergence", "40-resonance"}
MACRO_FACTOR_SOURCES = {"43-strategic"}
CONSTRAINT_SOURCES = {"40-macro-constraint"}
SELF_MIRROR_SOURCES = {"29-event", "23-contradiction"}
EXTERNAL_SOURCES = {
    "11-bcrm",
    "11-bdsm",
    "11-washout",
    "11-event-arbitrage",
    "11-bcrm-tactical",
}

# EXTERNAL_SOURCES 的 legacy 权重之和必须为 1.0；融合研究通道单独登记，不改旧权重集合。
SOURCE_WEIGHT_MAP = {
    "11-bcrm": 0.15,
    "11-bdsm": 0.20,
    "11-washout": 0.15,
    "11-event-arbitrage": 0.15,
    "11-bcrm-tactical": 0.35,
    "29-event": 0.0,
    # shadow 研究初始 raw weight；不得直接进入 live（run_live 仅接受 gate_mode=live）。
    "29-event-fusion": 0.15,
    # N3（SPEC-M1 M4）：macro_force 权重表已注册，R0 未完成前保持 0（G1 红线）。
    # 解禁后目标值：40-cycle=0.15 / 43-strategic=0.10 / 40-divergence=0.05 / 40-resonance=0.05，micro 等比缩放。
    "40-cycle": 0.0,
    # 2026-12-02 用户显式放行：43 初始权重 0.10（P2-5 增量门禁未过，属显式风险决策；
    # 回滚方式：把该值改回 0.0 即恢复 43 不投票）。
    "43-strategic": 0.10,
    "40-divergence": 0.0,
    "40-resonance": 0.0,
    "40-macro-constraint": 0.0,
    "23-contradiction": 0.0,
}

# P2-2：家族内目标权重（用于计算分母，保证 40-family 空出的份额不被单一源吃满）。
# 40-family 目标合计 0.35；11-family 目标合计 1.0（再由家族份额 0.65 缩放）。
SOURCE_TARGET_WEIGHT_MAP = {
    "43-strategic": 0.10,
    "40-cycle": 0.15,
    "40-divergence": 0.05,
    "40-resonance": 0.05,
    "11-bcrm": 0.15,
    "11-bdsm": 0.20,
    "11-washout": 0.15,
    "11-event-arbitrage": 0.15,
    "11-bcrm-tactical": 0.35,
}

SOURCE_DIM_MAP = {
    "11-bcrm": "D3",
    "11-bdsm": "C6",
    "11-washout": "D3",
    "11-event-arbitrage": "C7",
    "11-bcrm-tactical": "D3",
    "29-event": "C7",
    "29-event-fusion": "C7",
    "40-cycle": "D1",
    "43-strategic": "D1",
    "40-divergence": "D1",
    "40-resonance": "D1",
    "40-macro-constraint": "D1",
    "23-contradiction": "C7",
}

SOURCE_TF_MAP = {
    "11-bcrm": "days",
    "11-bdsm": "days",
    "11-washout": "hours",
    "11-event-arbitrage": "hours",
    "11-bcrm-tactical": "hours",
    "29-event": "hours",
    "29-event-fusion": "days",
    "40-cycle": "days",
    "43-strategic": "days",
    "40-divergence": "days",
    "40-resonance": "days",
    "40-macro-constraint": "days",
    "23-contradiction": "hours",
}

SOURCE_INTENT_MAP = {
    "11-washout": "reversal",
    "11-event-arbitrage": "event_shock",
    "29-event": "event_shock",
    "29-event-fusion": "event_shock",
}

SOURCE_ALIASES = {
    "bcrm": "11-bcrm",
    "bdsm": "11-bdsm",
    "washout": "11-washout",
    "event-arbitrage": "11-event-arbitrage",
    "event_arbitrage": "11-event-arbitrage",
    "bcrm-tactical": "11-bcrm-tactical",
    "bcrm_tactical": "11-bcrm-tactical",
    "cycle": "40-cycle",
    "strategic": "43-strategic",
    "40-macro-constraint": "40-macro-constraint",
    "macro-constraint": "40-macro-constraint",
    "macro_constraint": "40-macro-constraint",
    # F1（SPEC-M1 M1）：42 双写过渡期的旧名容错，双写结束后旧名进审计告警
    "strategic_extension": "43-strategic",
    "43-strategic-extension": "43-strategic",
    "event": "29-event",
    "contradiction": "23-contradiction",
}

# F2（SPEC-M1 M3）：C3 非 VALID_DIMENSIONS 成员（硬 bug），统一默认到 C7（隐性/未分类）
DEFAULT_DIMENSION = "C7"
DEFAULT_WEIGHT = 0.05
DEFAULT_HORIZON = "hours"

# F3（SPEC-M1 M8）：源数据年龄 TTL（小时）；源年龄超 2×TTL → evidence 丢弃 + degraded=source_stale
SOURCE_TTL_HOURS = {
    "40-cycle": 168.0,
    "40-divergence": 168.0,
    "40-resonance": 168.0,
    "43-strategic": 72.0,
    "11-bcrm": 24.0,
    "11-bdsm": 24.0,
    "11-washout": 24.0,
    "11-event-arbitrage": 24.0,
    "11-bcrm-tactical": 24.0,
    "23-contradiction": 24.0,
    "29-event": 24.0,
    "29-event-fusion": 24.0,
}
DEFAULT_TTL_HOURS = 24.0


# P2-1（SPEC §4.4）：显式角色/家族注册。
SOURCE_ROLE = {
    "40-macro-constraint": "constraint",
    "43-strategic": "macro_factor",
    "40-cycle": "macro_force",
    "40-divergence": "macro_force",
    "40-resonance": "macro_force",
    "11-bcrm": "external",
    "11-bdsm": "external",
    "11-washout": "external",
    "11-event-arbitrage": "external",
    "11-bcrm-tactical": "external",
    "29-event": "self_mirror",
    "29-event-fusion": "external",
    "23-contradiction": "self_mirror",
}

SOURCE_FAMILY = {
    "40-macro-constraint": "40-family",
    "43-strategic": "40-family",
    "40-cycle": "40-family",
    "40-divergence": "40-family",
    "40-resonance": "40-family",
    "11-bcrm": "11-family",
    "11-bdsm": "11-family",
    "11-washout": "11-family",
    "11-event-arbitrage": "11-family",
    "11-bcrm-tactical": "11-family",
    "29-event-fusion": "11-family",
}

# 冻结份额（PREREG/SPEC §4.4，禁止为凑信号放宽）
SOURCE_FAMILY_SHARE = {"40-family": 0.35, "11-family": 0.65}
SOURCE_SINGLE_CAP = 0.20

# ══════════════════════════════════════════════════════════════════
# 事件源切换开关（SPEC-20261202 §P2+P3 原子切换）
# legacy：11-event-arbitrage 投票、29-event 为 self_mirror（现状）
# event29：29-event 接管 0.15 目标权重（外部票），11EA 停发/失效
# 唯一真源：29/runtime/event_source_switch.json（由 auto_switch 原子写入）
# ══════════════════════════════════════════════════════════════════
_SWITCH_PATH = (
    Path(__file__).resolve().parents[2]
    / "29-事件驱动策略系统"
    / "runtime"
    / "event_source_switch.json"
)
_VALID_MODES = ("legacy", "event29")
_MODE_CACHE: dict[str, object] = {"mtime": None, "mode": "legacy"}
_EVENT29_WEIGHT_OVERRIDES = {"29-event": 0.15, "11-event-arbitrage": 0.0}


def event_source_mode() -> str:
    """解析当前事件源模式：env ``EVENT_SOURCE_MODE`` 优先，其次共享开关文件。"""
    env = str(os.environ.get("EVENT_SOURCE_MODE") or "").strip().lower()
    if env in _VALID_MODES:
        return env
    try:
        stat = _SWITCH_PATH.stat()
    except OSError:
        return "legacy"
    if _MODE_CACHE["mtime"] != stat.st_mtime_ns:
        mode = "legacy"
        try:
            data = json.loads(_SWITCH_PATH.read_text(encoding="utf-8"))
            candidate = str((data or {}).get("mode") or "").strip().lower()
            if candidate in _VALID_MODES:
                mode = candidate
        except (OSError, ValueError):
            mode = "legacy"
        _MODE_CACHE["mtime"] = stat.st_mtime_ns
        _MODE_CACHE["mode"] = mode
    return str(_MODE_CACHE["mode"])


def event29_enabled() -> bool:
    return event_source_mode() == "event29"


def effective_source_weight(source: object) -> float:
    name = normalize_source(source)
    if event29_enabled() and name in _EVENT29_WEIGHT_OVERRIDES:
        return float(_EVENT29_WEIGHT_OVERRIDES[name])
    return float(SOURCE_WEIGHT_MAP.get(name, DEFAULT_WEIGHT))


def effective_target_weights() -> dict[str, float]:
    weights = dict(SOURCE_TARGET_WEIGHT_MAP)
    if event29_enabled():
        weights["11-event-arbitrage"] = 0.0
        weights["29-event"] = float(_EVENT29_WEIGHT_OVERRIDES["29-event"])
    return weights


def effective_external_sources() -> set[str]:
    sources = set(EXTERNAL_SOURCES)
    if event29_enabled():
        sources.discard("11-event-arbitrage")
        sources.add("29-event")
    return sources


def effective_self_mirror_sources() -> set[str]:
    sources = set(SELF_MIRROR_SOURCES)
    if event29_enabled():
        sources.discard("29-event")
    return sources


def normalize_source(source: object) -> str:
    value = str(source or "").strip().lower()
    return SOURCE_ALIASES.get(value, value)


def role_of(source: object) -> str:
    name = normalize_source(source)
    if event29_enabled():
        if name == "29-event":
            return "external"
        if name == "11-event-arbitrage":
            return "unknown"
    explicit = SOURCE_ROLE.get(name)
    if explicit:
        return explicit
    if name in MACRO_FORCE_SOURCES:
        return "macro_force"
    if name in MACRO_FACTOR_SOURCES:
        return "macro_factor"
    if name in CONSTRAINT_SOURCES:
        return "constraint"
    if name in effective_self_mirror_sources():
        return "self_mirror"
    if name in effective_external_sources():
        return "external"
    return "unknown"


def family_of(source: object) -> str:
    name = normalize_source(source)
    if event29_enabled():
        if name == "29-event":
            return "11-family"
        if name == "11-event-arbitrage":
            return "unknown"
    return SOURCE_FAMILY.get(name, "unknown")


def intent_of(source: object, hint: object) -> str:
    name = normalize_source(source)
    value = str(hint or "").strip().lower()
    if value in VALID_INTENTS:
        return value
    return SOURCE_INTENT_MAP.get(name, "trend")


def normalize_horizon(value: object) -> str:
    horizon = str(value or "").strip().lower()
    if horizon in VALID_HORIZONS:
        return horizon
    if horizon in ("minute", "m"):
        return "minutes"
    if horizon in ("hour", "h"):
        return "hours"
    if horizon in ("day", "d"):
        return "days"
    if horizon in ("week", "w"):
        return "weeks"
    return DEFAULT_HORIZON


# ══════════════════════════════════════════════════════════════════
# M4-5: trigger → weight_profile 三档（SPEC-M3 §2.1/§2.2）
# ══════════════════════════════════════════════════════════════════

VALID_TRIGGERS = {"macro_led", "micro_led"}

# 预注册权重 profile（宏观权重 / 微观权重）。
# G1 红线期间 macro_force 源权重仍为 0，profile 仅记录目标分档，解禁后按此分配。
WEIGHT_PROFILES: dict[str, dict[str, float]] = {
    "default": {"macro_weight": 0.30, "micro_weight": 0.70},
    "macro_led": {"macro_weight": 0.50, "micro_weight": 0.50},
    "micro_led": {"macro_weight": 0.40, "micro_weight": 0.60},
}

DEFAULT_PROFILE = "default"


def profile_for_trigger(trigger: object) -> dict[str, float]:
    """根据 trigger 返回权重 profile。未知/None → default。"""
    name = str(trigger or "").strip().lower()
    return WEIGHT_PROFILES.get(name, WEIGHT_PROFILES[DEFAULT_PROFILE])
