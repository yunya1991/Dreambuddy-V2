"""策略参数寻优器治理层（周度、白名单、分格证据、门禁与版本发布）。

本模块不发起行情/回测网络请求，也不直接修改交易仓位。它提供：

1. 白名单 universe 归一化与 universe/code/data hash；
2. ``risk_type × strategy_id × asset_class`` 分格与样本门槛；
3. Phase 3a 可优化参数边界、单周变化限制和安全字段禁改清单；
4. walk-forward / DSR / PBO / 参数高原 / 压力测试证据门禁；
5. ``strategy_params.v1`` 原子版本发布、备份、last-known-good 回滚与审计；
6. UTC 周度调度判断。

注意：当前 V15 实盘只消费一份全局 active params。分格证据用于审计和门禁；
在“按格参数路由”落地前，只有通过全部分格门禁的全局候选才允许发布到旧版
``active_params.json``，避免发布实盘无法正确路由的 cell overlay。
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import random
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

GOVERNANCE_SCHEMA = "strategy_optimizer_gate.v1"
PARAMS_SCHEMA = "strategy_params.v1"
REPORT_SCHEMA = "strategy_optimization_report.v2"
GOVERNANCE_VERSION = "strategy-optimizer-governance-1.0"

STRATEGY_DIR = Path(__file__).resolve().parent.parent
DEFAULT_RELEASE_DIR = STRATEGY_DIR / "data" / "strategy_params"
DEFAULT_LEGACY_ACTIVE_FILE = STRATEGY_DIR / "data" / "bayesian_opt" / "active_params.json"

DEFAULT_RISK_TYPES = (
    "shallow",
    "moderate_drawdown",
    "deep_drawdown",
    "extreme_drawdown",
    "unknown",
)
DEFAULT_STRATEGY_IDS = ("martin_grid_v1",)
DEFAULT_LAYER_PROFILES = ("normalized", "base22_equal", "base22_pyramid")

# Phase 3a：仅允许优化当前已接线的出场/时长/确认参数。
# addon_pct/base_position_pct/TP/杠杆/层数/预算/权重等属于 Phase 3b 或禁改。
CORE_PARAM_BOUNDS: dict[str, dict[str, Any]] = {
    "trailing_atr_mult": {"type": "float", "min": 0.5, "max": 3.0},
    "trailing_start_ratio": {"type": "float", "min": 0.3, "max": 1.0},
    "elder_ray_floor": {"type": "float", "min": 0.5, "max": 1.2},
    "elder_ray_ceil": {"type": "float", "min": 1.1, "max": 2.5},
    "btc_windvane_confirm_days": {"type": "int", "min": 1, "max": 7},
    "max_base_holding_hours": {"type": "float", "min": 12.0, "max": 168.0},
    "max_post_addon_hours": {"type": "float", "min": 6.0, "max": 96.0},
    "golden_window_hours": {"type": "float", "min": 2.0, "max": 48.0},
    "regime_cooldown_bars": {"type": "int", "min": 0, "max": 60},
}

# V15 两层风险：只允许优化标的层热度/释放响应参数。宏观与空间释放共用的
# Fibonacci 0.382/0.5/0.618 刻度不进入此表；杠杆、预算、槽位和全局层数仍禁改。
# config_field 供 risk_replay_policy 映射到 ReplayRuleConfig；优化器目标函数
# 必须真实消费这些键后才可加入 BayesianOptimizer.params_space。
RISK_LAYER_PARAM_SPECS: dict[str, dict[str, Any]] = {
    "risk_gain20_threshold": {
        "type": "float",
        "min": 0.40,
        "max": 1.20,
        "config_field": "gain20_threshold",
    },
    "risk_gain50_threshold": {
        "type": "float",
        "min": 0.50,
        "max": 1.50,
        "config_field": "gain50_threshold",
    },
    "risk_gain120_threshold": {
        "type": "float",
        "min": 0.60,
        "max": 2.00,
        "config_field": "gain120_threshold",
    },
    "risk_position_threshold": {
        "type": "float",
        "min": 0.60,
        "max": 0.95,
        "config_field": "position_threshold",
    },
    "risk_heat_size_mult": {
        "type": "float",
        "min": 0.40,
        "max": 0.90,
        "config_field": "heat_size_mult",
    },
    "risk_heat_spacing_mult": {
        "type": "float",
        "min": 1.00,
        "max": 1.50,
        "config_field": "heat_spacing_mult",
    },
    "risk_heat_max_addons": {"type": "int", "min": 0, "max": 4, "config_field": "heat_max_addons"},
    "risk_depth_strength_382": {
        "type": "float",
        "min": 0.00,
        "max": 0.60,
        "config_field": "depth_strength_382",
    },
    "risk_depth_strength_500": {
        "type": "float",
        "min": 0.10,
        "max": 0.80,
        "config_field": "depth_strength_500",
    },
    "risk_depth_strength_618": {
        "type": "float",
        "min": 0.50,
        "max": 1.00,
        "config_field": "depth_strength_618",
    },
    "risk_time_score_floor": {
        "type": "float",
        "min": 0.00,
        "max": 0.60,
        "config_field": "time_score_floor",
    },
    "risk_time_confirm_threshold": {
        "type": "float",
        "min": 0.35,
        "max": 0.80,
        "config_field": "time_confirm_threshold",
    },
    "risk_joint_full_release_threshold": {
        "type": "float",
        "min": 0.65,
        "max": 0.95,
        "config_field": "joint_full_release_threshold",
    },
    "risk_time_age_target_ratio": {
        "type": "float",
        "min": 0.25,
        "max": 0.75,
        "config_field": "time_age_target_ratio",
    },
    "risk_contraction_full_ratio": {
        "type": "float",
        "min": 0.50,
        "max": 0.85,
        "config_field": "contraction_full_ratio",
    },
    "risk_platform_target_bars": {
        "type": "int",
        "min": 8,
        "max": 30,
        "config_field": "platform_target_bars",
    },
    "risk_reclaim_confirm_bars": {
        "type": "int",
        "min": 1,
        "max": 5,
        "config_field": "reclaim_confirm_bars",
    },
    "risk_breakout_tolerance_pct": {
        "type": "float",
        "min": 0.00,
        "max": 0.03,
        "config_field": "breakout_tolerance_pct",
    },
}

PARAM_BOUNDS: dict[str, dict[str, Any]] = {
    **CORE_PARAM_BOUNDS,
    **RISK_LAYER_PARAM_SPECS,
}

FORBIDDEN_PARAMS = frozenset(
    {
        "base_position_pct",
        "addon_pct",
        "addon1_pct",
        "addon2_pct",
        "addon3_pct",
        "addon4_pct",
        "base_tp_pct",
        "take_profit_pct",
        "leverage",
        "max_addons",
        "max_concurrent_positions",
        "layer_weights",
        "layer_profile",
        "budget_target_pct",
        "class_slot_quotas",
        "coin_margin_cap_pct",
        "class_budget",
    }
)

DEFAULT_MIN_CYCLES = 30
DEFAULT_MIN_REGIMES = 2
DEFAULT_MIN_IMPROVE_PCT = 2.0
DEFAULT_MIN_DSR = 0.95
DEFAULT_MAX_PBO = 0.50
DEFAULT_MAX_WEEKLY_RELATIVE_CHANGE = 0.25
DEFAULT_MIN_PLATEAU_RATIO = 0.70


class GovernanceError(ValueError):
    """治理层输入或状态不合法。"""


class ReleaseError(RuntimeError):
    """版本发布/回滚失败。"""


def _canonical_hash(payload: Any) -> str:
    raw = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _norm_symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    if "-" in symbol:
        symbol = symbol.split("-", 1)[0]
    return symbol


def _normalize_symbol_list(values: Optional[Sequence[Any]]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        symbol = _norm_symbol(value)
        if symbol and symbol not in seen:
            seen.add(symbol)
            result.append(symbol)
    return sorted(result)


def resolve_optimizer_universe(
    *,
    requested_symbols: Optional[Sequence[Any]] = None,
    allowlist: Optional[Sequence[Any]] = None,
    tradable_symbols: Optional[Sequence[Any]] = None,
    code_hashes: Optional[Mapping[str, str]] = None,
    data_hashes: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """把寻优 universe 强制限制在显式白名单与可交易集合内。"""

    allow = _normalize_symbol_list(allowlist)
    requested = _normalize_symbol_list(
        requested_symbols if requested_symbols is not None else allow
    )
    tradable = (
        set(_normalize_symbol_list(tradable_symbols)) if tradable_symbols is not None else None
    )

    if not allow:
        return {
            "allowed": False,
            "universe": [],
            "allowlist": [],
            "requested": requested,
            "excluded": [
                {"symbol": symbol, "reason": "ALLOWLIST_REQUIRED"} for symbol in requested
            ],
            "reason_codes": ["ALLOWLIST_REQUIRED"],
            "allowlist_hash": None,
            "universe_hash": None,
            "code_hashes": dict(code_hashes or {}),
            "data_hashes": dict(data_hashes or {}),
        }

    allow_set = set(allow)
    universe: list[str] = []
    excluded: list[dict[str, str]] = []

    for symbol in requested:
        if symbol not in allow_set:
            excluded.append({"symbol": symbol, "reason": "NOT_IN_ALLOWLIST"})
        elif tradable is not None and symbol not in tradable:
            excluded.append({"symbol": symbol, "reason": "NOT_TRADABLE"})
        else:
            universe.append(symbol)

    universe = sorted(set(universe))
    reason_codes: list[str] = []
    if not universe:
        reason_codes.append("UNIVERSE_EMPTY_AFTER_FILTER")

    allowlist_hash = _canonical_hash(allow)
    universe_hash = _canonical_hash(
        {
            "universe": universe,
            "code_hashes": dict(sorted((code_hashes or {}).items())),
            "data_hashes": dict(sorted((data_hashes or {}).items())),
        }
    )

    return {
        "allowed": bool(universe),
        "universe": universe,
        "allowlist": allow,
        "requested": requested,
        "tradable_filter_applied": tradable is not None,
        "excluded": excluded,
        "reason_codes": reason_codes,
        "allowlist_hash": allowlist_hash,
        "universe_hash": universe_hash,
        "code_hashes": dict(sorted((code_hashes or {}).items())),
        "data_hashes": dict(sorted((data_hashes or {}).items())),
    }


def build_optimization_cells(
    universe: Sequence[str],
    asset_resolver: Callable[[str], str],
    risk_types: Sequence[str] = DEFAULT_RISK_TYPES,
    strategy_ids: Sequence[str] = DEFAULT_STRATEGY_IDS,
    profiles: Sequence[str] = DEFAULT_LAYER_PROFILES,
) -> list[dict[str, Any]]:
    """构造 risk_type × strategy_id × asset_class 分格及对应币种。"""

    grouped: dict[str, list[str]] = {}
    for symbol in _normalize_symbol_list(universe):
        asset_class = str(asset_resolver(symbol) or "unknown").strip().lower()
        grouped.setdefault(asset_class, []).append(symbol)

    cells: list[dict[str, Any]] = []
    for asset_class in sorted(grouped):
        symbols = sorted(grouped[asset_class])
        for risk_type in risk_types:
            risk_key = str(risk_type).strip().lower()
            for strategy_id in strategy_ids:
                strategy_key = str(strategy_id).strip()
                cells.append(
                    {
                        "cell_key": f"{risk_key}|{strategy_key}|{asset_class}",
                        "risk_type": risk_key,
                        "strategy_id": strategy_key,
                        "asset_class": asset_class,
                        "symbols": symbols,
                        "required_profiles": [str(p) for p in profiles],
                    }
                )
    return cells


def evaluate_sample_coverage(
    cells: Sequence[Mapping[str, Any]],
    cell_reports: Mapping[str, Mapping[str, Any]],
    *,
    min_cycles: int = DEFAULT_MIN_CYCLES,
    min_regimes: int = DEFAULT_MIN_REGIMES,
) -> dict[str, Any]:
    """检查每格完整交易周期数和市场状态覆盖；不足则该格保留 champion。"""

    eligible: list[str] = []
    insufficient: list[dict[str, Any]] = []

    for cell in cells:
        key = cell["cell_key"]
        report = cell_reports.get(key) if isinstance(cell_reports, Mapping) else None
        if not isinstance(report, Mapping):
            insufficient.append(
                {
                    "cell_key": key,
                    "completed_cycles": 0,
                    "regime_count": 0,
                    "reason_codes": ["CELL_REPORT_MISSING", "INSUFFICIENT_CYCLES"],
                }
            )
            continue

        cycles = int(report.get("completed_cycles") or 0)
        regimes = int(report.get("regime_count") or 0)
        reasons: list[str] = []
        if cycles < min_cycles:
            reasons.append("INSUFFICIENT_CYCLES")
        if regimes < min_regimes:
            reasons.append("INSUFFICIENT_REGIMES")

        if reasons:
            insufficient.append(
                {
                    "cell_key": key,
                    "completed_cycles": cycles,
                    "regime_count": regimes,
                    "reason_codes": reasons,
                }
            )
        else:
            eligible.append(key)

    return {
        "min_cycles": min_cycles,
        "min_regimes": min_regimes,
        "eligible_cell_keys": eligible,
        "insufficient_cells": insufficient,
        "all_cells_eligible": len(eligible) == len(cells) and bool(cells),
    }


def _coerce_number(value: Any, integer: bool = False) -> Optional[float | int]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        if not math.isfinite(number):
            return None
        return int(round(number)) if integer else number
    except (TypeError, ValueError):
        return None


def validate_candidate_params(
    candidate_params: Mapping[str, Any],
    champion_params: Optional[Mapping[str, Any]] = None,
    *,
    champion: Optional[Mapping[str, Any]] = None,
    max_weekly_relative_change: float = DEFAULT_MAX_WEEKLY_RELATIVE_CHANGE,
) -> dict[str, Any]:
    """校验优化器候选参数：禁改字段、边界、类型和单周变化幅度。"""

    candidate = dict(candidate_params or {})
    champion = dict(champion_params if champion_params is not None else champion or {})
    errors: list[str] = []
    warnings: list[str] = []

    for key in candidate:
        if key in FORBIDDEN_PARAMS:
            errors.append(f"FORBIDDEN_PARAM:{key}")
        elif key not in PARAM_BOUNDS:
            errors.append(f"UNKNOWN_OPTIMIZER_PARAM:{key}")

    for key, value in candidate.items():
        spec = PARAM_BOUNDS.get(key)
        if spec is None or key in FORBIDDEN_PARAMS:
            continue

        number = _coerce_number(value, integer=spec["type"] == "int")
        if number is None:
            errors.append(f"INVALID_TYPE:{key}")
            continue

        if number < spec["min"] or number > spec["max"]:
            errors.append(f"OUT_OF_BOUNDS:{key}")

        old = _coerce_number(champion.get(key), integer=spec["type"] == "int")
        if old is not None and key in candidate:
            if abs(old) <= 1e-12:
                if abs(float(number)) > 1e-12:
                    errors.append(f"WEEKLY_CHANGE_LIMIT:{key}")
            else:
                rel_change = abs(float(number) - float(old)) / abs(float(old))
                if rel_change > max_weekly_relative_change + 1e-12:
                    errors.append(f"WEEKLY_CHANGE_LIMIT:{key}")

    merged = copy.deepcopy(champion)
    merged.update(candidate)

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "merged_params": merged if not errors else None,
        "candidate_hash": _canonical_hash(candidate),
    }


def build_weekly_search_bounds(
    champion_params: Optional[Mapping[str, Any]] = None,
    *,
    existing_space: Optional[Mapping[str, Sequence[float]]] = None,
    max_relative_change: float = DEFAULT_MAX_WEEKLY_RELATIVE_CHANGE,
) -> dict[str, tuple[float | int, float | int]]:
    """把单周变化约束前置为优化器搜索空间。

    - 先与 ``PARAM_BOUNDS`` 全局边界相交；
    - 若提供优化器原有 ``existing_space``，再与其上下界相交，避免扩大历史搜索域；
    - 整数参数把连续包络收敛到真实可选取的整数边界，防止 Bayesian 采样后
      ``round`` 出界。
    """

    champion = dict(champion_params or {})
    existing = dict(existing_space or {})
    ratio = max(0.0, float(max_relative_change))
    bounds: dict[str, tuple[float | int, float | int]] = {}

    for key, spec in PARAM_BOUNDS.items():
        low = float(spec["min"])
        high = float(spec["max"])

        old = _coerce_number(champion.get(key), integer=spec["type"] == "int")
        if old is not None:
            old_abs = abs(float(old))
            low = max(low, old_abs * (1.0 - ratio))
            high = min(high, old_abs * (1.0 + ratio))

        if key in existing:
            try:
                ext_low, ext_high = existing[key]
                low = max(low, float(ext_low))
                high = min(high, float(ext_high))
            except (TypeError, ValueError):
                pass

        # 浮点误差可能让本应包含 champion 的区间轻微反向；champion 本身合法时
        # 以其为锚点收敛成单点，保证返回可用于优化器。
        if low > high + 1e-9 and old is not None:
            low = high = float(old)

        if spec["type"] == "int":
            int_low = math.ceil(low - 1e-9)
            int_high = math.floor(high + 1e-9)
            if int_low > int_high and old is not None:
                int_low = int_high = int(round(float(old)))
            int_low = max(int(spec["min"]), int_low)
            int_high = min(int(spec["max"]), int_high)
            bounds[key] = (int(int_low), int(int_high))
        else:
            bounds[key] = (round(low, 9), round(high, 9))

    return bounds


def _champion_diff(champion: Mapping[str, Any], candidate: Mapping[str, Any]) -> dict[str, Any]:
    changed: dict[str, dict[str, Any]] = {}
    added: dict[str, dict[str, Any]] = {}
    for key, new_value in candidate.items():
        if key in champion:
            old_value = champion[key]
            if old_value != new_value:
                changed[key] = {"old": old_value, "new": new_value}
        else:
            added[key] = {"old": None, "new": new_value}
    unchanged_keys = sorted(
        key for key in candidate if key in champion and champion[key] == candidate[key]
    )
    return {
        "changed": changed,
        "added": added,
        "unchanged_keys": unchanged_keys,
        "changed_keys": sorted(changed),
    }


def evaluate_promotion_gate(
    *,
    candidate_params: Mapping[str, Any],
    champion_params: Mapping[str, Any],
    universe_manifest: Mapping[str, Any],
    cells: Sequence[Mapping[str, Any]],
    cell_reports: Mapping[str, Mapping[str, Any]],
    report_hash: Optional[str],
    min_improve_pct: float = DEFAULT_MIN_IMPROVE_PCT,
    min_dsr: float = DEFAULT_MIN_DSR,
    max_pbo: float = DEFAULT_MAX_PBO,
    min_plateau_ratio: float = DEFAULT_MIN_PLATEAU_RATIO,
    max_weekly_relative_change: float = DEFAULT_MAX_WEEKLY_RELATIVE_CHANGE,
    min_cycles: int = DEFAULT_MIN_CYCLES,
    min_regimes: int = DEFAULT_MIN_REGIMES,
) -> dict[str, Any]:
    """汇总参数、样本、统计、过拟合、高原和压力证据，输出可审计晋升裁决。"""

    reason_codes: list[str] = []
    cell_decisions: dict[str, dict[str, Any]] = {}

    universe_ok = bool(universe_manifest.get("allowed")) and bool(
        universe_manifest.get("universe_hash")
    )
    if not universe_ok:
        reason_codes.append("UNIVERSE_MANIFEST_INVALID")

    if not report_hash:
        reason_codes.append("REPORT_HASH_MISSING")

    validation = validate_candidate_params(
        candidate_params,
        champion_params=champion_params,
        max_weekly_relative_change=max_weekly_relative_change,
    )
    if not validation["valid"]:
        reason_codes.extend(validation["errors"])

    coverage = evaluate_sample_coverage(
        cells,
        cell_reports,
        min_cycles=min_cycles,
        min_regimes=min_regimes,
    )
    if not coverage["all_cells_eligible"]:
        reason_codes.append("INSUFFICIENT_SAMPLES")

    for cell in cells:
        key = cell["cell_key"]
        report = cell_reports.get(key) if isinstance(cell_reports, Mapping) else None
        cell_reasons: list[str] = []
        if not isinstance(report, Mapping):
            cell_decisions[key] = {
                "approved": False,
                "reason_codes": ["CELL_REPORT_MISSING"],
            }
            continue

        if key not in coverage["eligible_cell_keys"]:
            # 样本原因已由 coverage 记录；证据不足时不再把缺失统计误报成统计失败。
            cell_decisions[key] = {
                "approved": False,
                "reason_codes": ["INSUFFICIENT_SAMPLE"],
            }
            continue

        improvement = _coerce_number(report.get("improvement_pct"))
        if improvement is None or improvement < min_improve_pct:
            cell_reasons.append("IMPROVEMENT_BELOW_THRESHOLD")

        wf = report.get("walk_forward")
        if not isinstance(wf, Mapping) or not bool(wf.get("passed")):
            cell_reasons.append("WALK_FORWARD_FAILED")
        else:
            folds = int(wf.get("folds") or 0)
            purge_bars = int(wf.get("purge_bars") or 0)
            embargo_bars = int(wf.get("embargo_bars") or 0)
            if folds < 3:
                cell_reasons.append("WALK_FORWARD_FOLDS_LOW")
            if purge_bars <= 0 or embargo_bars <= 0:
                cell_reasons.append("PURGE_EMBARGO_MISSING")

        dsr = report.get("dsr")
        if dsr is None:
            cell_reasons.append("DSR_MISSING")
        else:
            dsr_value = _coerce_number(dsr)
            if dsr_value is None or dsr_value < min_dsr:
                cell_reasons.append("DSR_BELOW_THRESHOLD")

        pbo = report.get("pbo")
        if pbo is None:
            cell_reasons.append("PBO_MISSING")
        else:
            pbo_value = _coerce_number(pbo)
            if pbo_value is None or pbo_value > max_pbo:
                cell_reasons.append("PBO_ABOVE_THRESHOLD")

        plateau = report.get("plateau")
        if not isinstance(plateau, Mapping) or not bool(plateau.get("passed")):
            cell_reasons.append("PARAMETER_PLATEAU_FAILED")
        else:
            ratio = _coerce_number(plateau.get("neighbor_positive_ratio"))
            if ratio is not None and ratio < min_plateau_ratio:
                cell_reasons.append("PARAMETER_PLATEAU_RATIO_LOW")

        stress = report.get("stress")
        if not isinstance(stress, Mapping) or not bool(stress.get("passed")):
            cell_reasons.append("STRESS_TEST_FAILED")

        required_profiles = cell.get("required_profiles") or []
        profile_results = report.get("profile_results")
        if not isinstance(profile_results, Mapping):
            cell_reasons.append("PROFILE_EVIDENCE_MISSING")
        else:
            missing_profiles = [
                profile for profile in required_profiles if profile not in profile_results
            ]
            if missing_profiles:
                cell_reasons.append("PROFILE_EVIDENCE_INCOMPLETE")

        cell_decisions[key] = {
            "approved": not cell_reasons,
            "reason_codes": cell_reasons,
            "completed_cycles": report.get("completed_cycles"),
            "regime_count": report.get("regime_count"),
            "improvement_pct": report.get("improvement_pct"),
            "dsr": report.get("dsr"),
            "pbo": report.get("pbo"),
        }
        reason_codes.extend(cell_reasons)

    # 全局去重并保持顺序。
    deduped_reasons = list(dict.fromkeys(reason_codes))
    candidate_hash = validation["candidate_hash"]
    diff = _champion_diff(champion_params, candidate_params)

    decision_without_hash = {
        "schema_version": GOVERNANCE_SCHEMA,
        "governance_version": GOVERNANCE_VERSION,
        "approved": not deduped_reasons,
        "reason_codes": deduped_reasons,
        "candidate_hash": candidate_hash,
        "universe_hash": universe_manifest.get("universe_hash"),
        "report_hash": report_hash,
        "thresholds": {
            "min_cycles": min_cycles,
            "min_regimes": min_regimes,
            "min_improve_pct": min_improve_pct,
            "min_dsr": min_dsr,
            "max_pbo": max_pbo,
            "min_plateau_ratio": min_plateau_ratio,
            "max_weekly_relative_change": max_weekly_relative_change,
        },
        "sample_coverage": coverage,
        "cell_decisions": cell_decisions,
        "champion_diff": diff,
        "validated_params": validation.get("merged_params"),
    }
    decision = {
        **decision_without_hash,
        "gate_hash": _canonical_hash(decision_without_hash),
    }
    return decision


class ParameterReleaseStore:
    """版本化参数发布与 last-known-good 回滚（原子写 + JSONL 审计）。"""

    def __init__(
        self,
        root_dir: Path | str = DEFAULT_RELEASE_DIR,
        *,
        legacy_active_file: Path | str = DEFAULT_LEGACY_ACTIVE_FILE,
    ) -> None:
        self.root_dir = Path(root_dir)
        self.versions_dir = self.root_dir / "versions"
        self.backups_dir = self.root_dir / "backups"
        self.active_file = self.root_dir / "active_strategy_params.json"
        self.lkg_file = self.root_dir / "last_known_good.json"
        self.audit_file = self.root_dir / "audit_log.jsonl"
        self.legacy_active_file = Path(legacy_active_file)

    def _ensure_dirs(self) -> None:
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            finally:
                raise

    def _append_audit(self, event: Mapping[str, Any]) -> None:
        self._ensure_dirs()
        record = {
            "at": datetime.now(timezone.utc).isoformat(),
            **dict(event),
        }
        with self.audit_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    def load_active_envelope(self) -> Optional[dict[str, Any]]:
        if not self.active_file.exists():
            return None
        try:
            data = json.loads(self.active_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def _write_legacy_active(self, envelope: Mapping[str, Any]) -> None:
        payload = {
            "params": envelope.get("params") or {},
            "source": envelope.get("source", "strategy_optimizer_governance"),
            "score": envelope.get("score", 0),
            "timestamp": envelope.get("published_at"),
            "version": envelope.get("version"),
            "gate_hash": (envelope.get("gate") or {}).get("gate_hash"),
            "universe_hash": envelope.get("universe_hash"),
        }
        self._atomic_write_json(self.legacy_active_file, payload)

    def publish(
        self,
        *,
        candidate_params: Mapping[str, Any],
        gate_decision: Mapping[str, Any],
        universe_manifest: Mapping[str, Any],
        report: Mapping[str, Any],
        source_report_path: Optional[Path | str] = None,
        published_at: Optional[str] = None,
        score: float = 0.0,
    ) -> dict[str, Any]:
        if not bool(gate_decision.get("approved")):
            raise ReleaseError("GATE_NOT_APPROVED")

        candidate_hash = _canonical_hash(candidate_params or {})
        if candidate_hash != gate_decision.get("candidate_hash"):
            raise ReleaseError("CANDIDATE_HASH_MISMATCH")
        if universe_manifest.get("universe_hash") != gate_decision.get("universe_hash"):
            raise ReleaseError("UNIVERSE_HASH_MISMATCH")

        self._ensure_dirs()
        now = published_at or datetime.now(timezone.utc).isoformat()
        version = f"{now.replace(':', '').replace('-', '')}-{candidate_hash[:10]}"

        previous = self.load_active_envelope()
        if previous is not None:
            prev_version = str(previous.get("version") or "unknown")
            backup_path = self.backups_dir / f"{prev_version}.json"
            self._atomic_write_json(backup_path, previous)
            # last-known-good 始终保存发布前 active；新版本经实盘/监控确认后可由
            # confirm_known_good 更新，但第一期回滚默认回到上一版。
            self._atomic_write_json(self.lkg_file, previous)

        params = gate_decision.get("validated_params")
        if not isinstance(params, Mapping):
            raise ReleaseError("VALIDATED_PARAMS_MISSING")

        envelope = {
            "schema_version": PARAMS_SCHEMA,
            "version": version,
            "published_at": now,
            "source": "strategy_parameter_optimizer",
            "score": score,
            "params": params,
            "params_by_cell": {},
            "universe": universe_manifest.get("universe"),
            "universe_hash": universe_manifest.get("universe_hash"),
            "code_hashes": universe_manifest.get("code_hashes"),
            "data_hashes": universe_manifest.get("data_hashes"),
            "report_schema": report.get("schema") if isinstance(report, Mapping) else None,
            "source_report_path": str(source_report_path) if source_report_path else None,
            "report_hash": gate_decision.get("report_hash"),
            "gate": {
                "gate_hash": gate_decision.get("gate_hash"),
                "approved": True,
                "thresholds": gate_decision.get("thresholds"),
                "sample_coverage": gate_decision.get("sample_coverage"),
                "champion_diff": gate_decision.get("champion_diff"),
            },
            "activation_mode": "restart_required_v1",
            "rollback": {
                "last_known_good_version": (previous or {}).get("version"),
                "rollback_to": "last_known_good",
            },
        }

        version_file = self.versions_dir / f"{version}.json"
        self._atomic_write_json(version_file, envelope)
        self._atomic_write_json(self.active_file, envelope)
        self._write_legacy_active(envelope)
        self._append_audit(
            {
                "event": "publish",
                "version": version,
                "candidate_hash": candidate_hash,
                "gate_hash": gate_decision.get("gate_hash"),
                "universe_hash": universe_manifest.get("universe_hash"),
                "source_report_path": str(source_report_path) if source_report_path else None,
            }
        )

        return {
            "version": version,
            "version_file": str(version_file),
            "active_file": str(self.active_file),
            "legacy_active_file": str(self.legacy_active_file),
            "previous_version": (previous or {}).get("version"),
            "activation_mode": envelope["activation_mode"],
        }

    def rollback(
        self,
        *,
        reason: str,
        version: Optional[str] = None,
        at: Optional[str] = None,
    ) -> dict[str, Any]:
        self._ensure_dirs()

        if version:
            source_file = self.versions_dir / f"{version}.json"
            if not source_file.exists():
                raise ReleaseError(f"VERSION_NOT_FOUND:{version}")
            target = json.loads(source_file.read_text(encoding="utf-8"))
        elif self.lkg_file.exists():
            target = json.loads(self.lkg_file.read_text(encoding="utf-8"))
        else:
            current = self.load_active_envelope()
            if current is None:
                raise ReleaseError("NO_ROLLBACK_TARGET")
            target = current

        target_version = str(target.get("version") or "unknown")
        now = at or datetime.now(timezone.utc).isoformat()
        rolled_envelope = copy.deepcopy(target)
        rolled_envelope["rolled_back_at"] = now
        rolled_envelope["rollback_reason"] = reason
        rolled_envelope["activation_mode"] = "restart_required_v1"

        self._atomic_write_json(self.active_file, rolled_envelope)
        self._write_legacy_active(rolled_envelope)
        self._append_audit(
            {
                "event": "rollback",
                "version": target_version,
                "reason": reason,
                "at": now,
            }
        )
        return {
            "active_version": target_version,
            "active_file": str(self.active_file),
            "legacy_active_file": str(self.legacy_active_file),
        }


def should_trigger_weekly(
    now: datetime,
    last_run_at: Optional[datetime | str],
    *,
    weekday: int = 0,
    force: bool = False,
) -> bool:
    """UTC 周度触发：默认每周一；同一 ISO 周不重复触发。"""

    if force:
        return True
    if now.weekday() != weekday:
        return False
    if last_run_at is None:
        return True

    if isinstance(last_run_at, str):
        raw = last_run_at.replace("Z", "+00:00")
        try:
            last_dt = datetime.fromisoformat(raw)
        except ValueError:
            return True
    else:
        last_dt = last_run_at

    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=timezone.utc)

    current_week = now.isocalendar()[:2]
    last_week = last_dt.isocalendar()[:2]
    return current_week != last_week


def bootstrap_mean_ci(
    values: Sequence[float],
    *,
    iterations: int = 1000,
    alpha: float = 0.05,
    seed: int = 7,
) -> tuple[Optional[float], Optional[float]]:
    """对均值做固定种子 bootstrap 百分位区间；空样本返回 (None, None)。"""

    sample = [float(x) for x in values if isinstance(x, (int, float)) and math.isfinite(float(x))]
    if not sample:
        return None, None

    rng = random.Random(seed)
    means: list[float] = []
    n = len(sample)
    for _ in range(max(1, int(iterations))):
        total = 0.0
        for _idx in range(n):
            total += sample[rng.randrange(n)]
        means.append(total / n)

    means.sort()
    lower_idx = int(math.floor(alpha / 2 * len(means)))
    upper_idx = min(len(means) - 1, int(math.ceil((1 - alpha / 2) * len(means))) - 1)
    return means[lower_idx], means[upper_idx]


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _inverse_normal_cdf(probability: float) -> float:
    """Acklam 正态分位数近似，足够 DSR 门禁使用。"""

    p = min(1.0 - 1e-12, max(1e-12, probability))
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]

    plow = 0.02425
    phigh = 1 - plow
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1
        )
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
            * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
        )
    q = math.sqrt(-2 * math.log(1 - p))
    return -(
        (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
        / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    )


def deflated_sharpe_ratio(
    *,
    sharpe: float,
    n_observations: int,
    n_trials: int,
    trial_sharpe_std: float,
    skewness: float = 0.0,
    kurtosis: float = 3.0,
) -> float:
    """计算 Deflated Sharpe Ratio（输入 Sharpe 须与观测频率一致）。"""

    sr = float(sharpe)
    t = max(1, int(n_observations))
    trials = max(1, int(n_trials))
    std = max(0.0, float(trial_sharpe_std))

    gamma = 0.5772156649015329
    z1 = _inverse_normal_cdf(1.0 - 1.0 / max(2, trials))
    z2 = _inverse_normal_cdf(1.0 - 1.0 / (max(2, trials) * math.e))
    expected_max_sr = std * ((1 - gamma) * z1 + gamma * z2)

    denominator = math.sqrt(
        max(
            1e-12,
            1.0 - float(skewness) * sr + ((float(kurtosis) - 3.0) / 4.0) * sr * sr,
        )
    )
    score = ((sr - expected_max_sr) * math.sqrt(t - 1)) / denominator
    return max(0.0, min(1.0, _normal_cdf(score)))
