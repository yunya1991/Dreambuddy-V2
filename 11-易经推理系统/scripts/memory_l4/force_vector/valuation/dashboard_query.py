# -*- coding: utf-8 -*-
"""资产估值 dashboard 只读查询层。

组装注册表、已有 BDSM 快照、coverage matrix 与离线审计报告。详情查询
可对快照未发射的已接入传统资产做只读按需试算；不运行回测、不访问网络、
不写任何文件。旧 ``valuation_percentile`` 不进入正式合成。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .coverage_matrix import DEFAULT_DAL, build_coverage_matrix
from .macro_sensitivity import (
    MAX_PREDICTORS,
    MIN_MONTHLY_OBSERVATIONS,
    MIN_QUARTERLY_OBSERVATIONS,
    NW_LAG,
    PRIOR_VARIANCE,
)
from .method_registry import METHOD_WEIGHTS
from .peer_groups import Registry, load_validated
from .types import FULL_HISTORY_WEEKS, SHORT_HISTORY_CONFIDENCE_FACTOR
from .uncertainty import (
    DEFAULT_BLOCK_SIZE,
    DEFAULT_CONFIDENCE,
    DEFAULT_ITERATIONS,
    MIN_COVERAGE_OBSERVATIONS,
    MIN_HISTORY,
)

SNAPSHOT_SCHEMA = "valuation_v2.snapshot.v1"
BACKTEST_SCHEMA = "valuation_v2.p1_backtest_report.v1"
INTERVAL_SCHEMA = "valuation_v2.interval_coverage.v1"
VERTICAL_REQUIRED_ASSET_CLASSES = frozenset({"crypto", "us_stock", "rates_credit"})
ADAPTER_AVAILABLE_ASSET_CLASSES = frozenset({"crypto", "precious_metal", "rates_credit"})
STATUSES = frozenset(
    {
        "all",
        "allowed",
        "not_allowed",
        "not_emitted",
        "method_not_configured",
        "computed_on_demand",
    }
)
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SNAPSHOT_RE = re.compile(r"^bdsm_snapshot_(\d{8})\.json$")


class DashboardQueryError(ValueError):
    """可映射为 BFF 4xx/5xx 的稳定查询错误。"""

    def __init__(self, code: str, message: str, http_status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = int(http_status)

    def as_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message}


def validate_symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    if not symbol or len(symbol) > 32 or not _SYMBOL_RE.fullmatch(symbol):
        raise DashboardQueryError("invalid_symbol", "symbol 缺失或格式非法", 400)
    return symbol


def _read_json(path: Path, *, code: str, status: int = 503) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise DashboardQueryError(code, "JSON 文件不可读或格式损坏", status) from exc


def _load_registry(path: Optional[str] = None) -> Registry:
    try:
        return load_validated(path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise DashboardQueryError("registry_invalid", "估值 peer 注册表不可用", 503) from exc


def _snapshot_sort_key(path: Path) -> Tuple[str, str, str]:
    # 文件名日期是选择“最新文件”的稳定主键；即使最新文件 JSON 损坏，也
    # 必须选中它并报错，而不是在排序时退回旧快照。
    match = _SNAPSHOT_RE.fullmatch(path.name)
    file_date = match.group(1) if match else ""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        payload = {}
    return (
        file_date,
        str(payload.get("generated_at") or payload.get("snapshot_date") or ""),
        path.name,
    )


def _load_latest_snapshot(directory: str) -> Tuple[Optional[Dict[str, Any]], Optional[Path]]:
    root = Path(directory)
    if not root.is_dir():
        return None, None
    files = [
        path for path in root.iterdir() if path.is_file() and _SNAPSHOT_RE.fullmatch(path.name)
    ]
    if not files:
        return None, None
    latest = max(files, key=_snapshot_sort_key)
    payload = _read_json(latest, code="latest_snapshot_invalid", status=503)
    if not isinstance(payload, dict) or not isinstance(payload.get("coins"), dict):
        raise DashboardQueryError("latest_snapshot_invalid", "最新快照缺少 coins 对象", 503)
    if not payload["coins"]:
        raise DashboardQueryError("latest_snapshot_invalid", "最新快照 coins 为空", 503)
    return payload, latest


def _coverage_index(matrix: Optional[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    index: Dict[str, Dict[str, Any]] = {}
    if not isinstance(matrix, Mapping):
        return index
    for group in matrix.get("groups") or []:
        if not isinstance(group, Mapping):
            continue
        for symbol, member in (group.get("members") or {}).items():
            if isinstance(member, Mapping):
                index[str(symbol).upper()] = dict(member)
    return index


def _member_coverage(member: Optional[Mapping[str, Any]], asset_class: str) -> Dict[str, Any]:
    vertical_required = asset_class in VERTICAL_REQUIRED_ASSET_CLASSES
    methods = member.get("methods") if isinstance(member, Mapping) else {}
    methods = methods if isinstance(methods, Mapping) else {}
    applicable: Dict[str, bool] = {}
    for name, value in methods.items():
        if name == "vertical" and not vertical_required:
            continue
        if isinstance(value, bool):
            applicable[str(name)] = value
    covered = sum(1 for value in applicable.values() if value)
    total = len(applicable)
    return {
        "available": member is not None,
        "vertical_required": vertical_required,
        "methods": applicable,
        "covered_methods": covered,
        "applicable_methods": total,
        "ratio": round(covered / total, 4) if total else None,
        "has_vertical": bool((member or {}).get("has_vertical", False)),
        "real_method_count": int((member or {}).get("real_method_count") or 0),
        "capabilities": dict((member or {}).get("capabilities") or {}),
    }


def _hypothesis_summary_status(report: Optional[Mapping[str, Any]]) -> str:
    if report is None:
        return "audit_not_generated"
    if report.get("status") == "protocol_not_approved" or report.get("protocol_approved") is False:
        return "protocol_not_approved"
    hypotheses = report.get("hypotheses")
    if isinstance(hypotheses, Mapping) and any(
        isinstance(item, Mapping) and item.get("status") == "evaluated"
        for item in hypotheses.values()
    ):
        return "evaluated"
    return "insufficient_data"


def _read_optional_report(
    path: Optional[str], *, expected_schema: str
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not path:
        return None, None
    file_path = Path(path)
    if not file_path.is_file():
        return None, None
    payload = _read_json(file_path, code="report_invalid", status=200)
    if not isinstance(payload, dict) or payload.get("schema") != expected_schema:
        raise DashboardQueryError("report_invalid", "审计报告结构或 schema 无效", 200)
    return payload, file_path.name


def build_hypotheses(
    *,
    report_path: Optional[str] = None,
    interval_report_path: Optional[str] = None,
) -> Dict[str, Any]:
    try:
        report, report_name = _read_optional_report(report_path, expected_schema=BACKTEST_SCHEMA)
        report_error = None
    except DashboardQueryError as exc:
        report, report_name, report_error = None, None, exc.code

    try:
        interval, interval_name = _read_optional_report(
            interval_report_path, expected_schema=INTERVAL_SCHEMA
        )
        interval_error = None
    except DashboardQueryError as exc:
        interval, interval_name, interval_error = None, None, exc.code

    if report_error:
        status = "report_invalid"
    else:
        status = _hypothesis_summary_status(report)

    h9_status = (
        "report_invalid"
        if interval_error
        else (
            "audit_not_generated"
            if interval is None
            else str(interval.get("status") or "evaluated")
        )
    )
    return {
        "schema": "valuation_v2.dashboard_hypotheses.v1",
        "status": status,
        "protocol_approved": bool(report and report.get("protocol_approved") is True),
        "confirmed": bool(report and report.get("confirmed") is True),
        "generated_at": (report or {}).get("generated_at"),
        "source": report_name,
        "report": report,
        "data_audit": (report or {}).get("data_audit"),
        "h9": {
            "status": h9_status,
            "generated_at": (interval or {}).get("generated_at"),
            "source": interval_name,
            "report": interval,
            "min_observations": MIN_COVERAGE_OBSERVATIONS,
            "target_range": [0.75, 0.85],
            "confidence": DEFAULT_CONFIDENCE,
        },
    }


def build_methods(*, registry_path: Optional[str] = None) -> Dict[str, Any]:
    registry = _load_registry(registry_path)
    groups = []
    for group in registry.peer_groups:
        groups.append(
            {
                "peer_group": group.name,
                "asset_class": group.asset_class,
                "leader": group.leader,
                "configured_weights": dict(METHOD_WEIGHTS.get(group.name) or {}),
                "member_count": group.member_count,
            }
        )
    return {
        "schema": "valuation_v2.dashboard_methods.v1",
        "registry_updated_at": registry.updated_at,
        "min_members": registry.min_members,
        "peer_groups": groups,
        "real_weight_min_ratio": 0.50,
        "imputed_weight_max_ratio": 0.30,
        "quality": {
            "full_gate": 1.0,
            "weak_gate": 0.7,
            "weak_threshold": 0.3,
            "missing_gate": 0.7,
        },
        "vertical_min_history": MIN_HISTORY,
        "macro": {
            "min_monthly_observations": MIN_MONTHLY_OBSERVATIONS,
            "min_quarterly_observations": MIN_QUARTERLY_OBSERVATIONS,
            "nw_lag": NW_LAG,
            "max_predictors": MAX_PREDICTORS,
            "prior_mean": 0.0,
            "prior_variance": PRIOR_VARIANCE,
            "zero_beta_abs_t_below": 1.5,
            "shrink_abs_t_below": 2.0,
            "shrink_factor": 0.5,
        },
        "bootstrap": {
            "min_history": MIN_HISTORY,
            "full_history": FULL_HISTORY_WEEKS,
            "short_history_confidence_factor": SHORT_HISTORY_CONFIDENCE_FACTOR,
            "iterations": DEFAULT_ITERATIONS,
            "block_size": DEFAULT_BLOCK_SIZE,
            "confidence": DEFAULT_CONFIDENCE,
            "method_independence_assumption": "independent_method_bootstrap",
        },
        "undervalued_score_formula": "clamp((1 - weighted_percentile / 50) * quality_gate, -1, 1)",
        "notice": "配置权重不代表方法已接入、数据已覆盖或假设已验证。",
    }


def _empty_composite() -> Dict[str, Any]:
    return {
        "weighted_percentile": None,
        "undervalued_score": None,
        "interval": None,
        "interval_basis": None,
        "real_weight_ratio": None,
        "post_cap_real_weight_ratio": None,
        "imputed_weight_ratio": None,
        "quality_score": None,
        "quality_gate": None,
        "evidence_confidence": None,
        "composite_allowed": False,
        "blockers": [],
        "degraded": [],
        "weights": {},
        "used_methods": [],
    }


def _classify_asset(
    symbol: str,
    asset_class: str,
    raw_coin: Any,
) -> Tuple[str, List[str], Optional[Dict[str, Any]], Optional[str]]:
    adapter_available = asset_class in ADAPTER_AVAILABLE_ASSET_CLASSES
    if not isinstance(raw_coin, Mapping):
        return (
            "not_emitted" if adapter_available else "method_not_configured",
            [] if adapter_available else ["asset_adapter_unavailable"],
            None,
            None,
        )
    payload = raw_coin.get("valuation_v2")
    if payload is None:
        return (
            "not_emitted" if adapter_available else "method_not_configured",
            [] if adapter_available else ["asset_adapter_unavailable"],
            None,
            None,
        )
    if not isinstance(payload, Mapping):
        return "not_allowed", ["invalid_v2_payload"], None, "invalid_v2_payload"
    blockers: List[str] = []
    if payload.get("schema") != SNAPSHOT_SCHEMA:
        blockers.append("schema_unsupported")
    if payload.get("status") != "shadow":
        blockers.append("v2_disabled")
    payload_symbol = str(payload.get("symbol") or "").upper()
    if payload_symbol and payload_symbol != symbol:
        blockers.append("symbol_mismatch")
    composite = payload.get("composite")
    if not isinstance(composite, Mapping):
        blockers.append("invalid_composite")
        composite = {}
    allowed = bool(
        not blockers
        and composite.get("composite_allowed") is True
        and isinstance(composite.get("weighted_percentile"), (int, float))
        and not isinstance(composite.get("weighted_percentile"), bool)
        and isinstance(composite.get("undervalued_score"), (int, float))
        and not isinstance(composite.get("undervalued_score"), bool)
    )
    if allowed:
        return "allowed", [], dict(payload), None
    blockers.extend(str(item) for item in composite.get("blockers") or [])
    if not blockers:
        blockers.append("composite_not_allowed")
    return (
        "not_allowed",
        list(dict.fromkeys(blockers)),
        dict(payload),
        list(dict.fromkeys(blockers))[0],
    )


def _build_items(
    registry: Registry,
    snapshot: Optional[Mapping[str, Any]],
    coverage: Optional[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    coverage_by_symbol = _coverage_index(coverage)
    coins = snapshot.get("coins") if isinstance(snapshot, Mapping) else None
    coins = coins if isinstance(coins, Mapping) else {}
    items: List[Dict[str, Any]] = []
    for group in registry.peer_groups:
        adapter_available = group.asset_class in ADAPTER_AVAILABLE_ASSET_CLASSES
        for symbol in group.members:
            raw_coin = coins.get(symbol)
            status, blockers, payload, primary = _classify_asset(
                symbol, group.asset_class, raw_coin
            )
            composite = (payload or {}).get("composite")
            composite = composite if isinstance(composite, Mapping) else {}
            allowed = status == "allowed"
            member_coverage = _member_coverage(coverage_by_symbol.get(symbol), group.asset_class)
            # 是否存在估值适配器由 asset class 决定；coverage methods 为空
            # 只说明没有可统计检查，不能覆盖“适配器存在但尚未产出”的事实。
            if not adapter_available and status == "not_emitted":
                status = "method_not_configured"
            items.append(
                {
                    "symbol": symbol,
                    "asset_class": group.asset_class,
                    "peer_group": group.name,
                    "leader": group.leader,
                    "status": status,
                    "primary_blocker": primary or (blockers[0] if blockers else None),
                    "blockers": blockers,
                    "data_quality": (payload or {}).get("data_quality"),
                    "as_of": (
                        (payload or {}).get("as_of") or snapshot.get("snapshot_date")
                        if isinstance(snapshot, Mapping)
                        else None
                    ),
                    "weighted_percentile": (
                        composite.get("weighted_percentile") if allowed else None
                    ),
                    "undervalued_score": composite.get("undervalued_score") if allowed else None,
                    "interval": composite.get("interval") if allowed else None,
                    "interval_basis": composite.get("interval_basis") if allowed else None,
                    "coverage": member_coverage,
                    "vertical_required": member_coverage["vertical_required"],
                    "has_vertical": member_coverage["has_vertical"],
                }
            )
    items.sort(key=lambda item: item["symbol"])
    return items


def _coverage_summary(
    items: Sequence[Mapping[str, Any]], coverage_available: bool
) -> Dict[str, Any]:
    if not coverage_available:
        return {"coverage": None, "pending_history_count": None}
    covered = sum(int(item["coverage"]["covered_methods"]) for item in items)
    applicable = sum(int(item["coverage"]["applicable_methods"]) for item in items)
    pending_history = sum(
        1 for item in items if item["vertical_required"] and not item["has_vertical"]
    )
    return {
        "coverage": {
            "covered_methods": covered,
            "applicable_methods": applicable,
            "ratio": round(covered / applicable, 4) if applicable else None,
        },
        "pending_history_count": pending_history,
    }


def build_overview(
    *,
    snapshot_dir: Optional[str] = None,
    registry_path: Optional[str] = None,
    dal_path: str = DEFAULT_DAL,
    coverage_loader: Optional[Callable[[str], Mapping[str, Any]]] = None,
    report_path: Optional[str] = None,
    asset_class: Optional[str] = None,
    peer_group: Optional[str] = None,
    status: Optional[str] = None,
    allowed_only: bool = False,
    q: Optional[str] = None,
) -> Dict[str, Any]:
    if status not in (None, "") and status not in STATUSES:
        raise DashboardQueryError("invalid_status", "status 筛选值非法", 400)
    for name, value, max_length in (
        ("asset_class", asset_class, 64),
        ("peer_group", peer_group, 128),
        ("q", q, 64),
    ):
        if value is not None and len(str(value)) > max_length:
            raise DashboardQueryError("invalid_query", f"{name} 参数过长", 400)
    if not isinstance(allowed_only, bool):
        raise DashboardQueryError("invalid_query", "allowed_only 必须为布尔值", 400)

    registry = _load_registry(registry_path)
    snapshot, snapshot_file = _load_latest_snapshot(snapshot_dir or _default_snapshot_dir())
    loader = coverage_loader or build_coverage_matrix
    coverage: Optional[Mapping[str, Any]] = None
    coverage_error: Optional[str] = None
    try:
        coverage = loader(dal_path)
    except Exception as exc:  # 覆盖子系统故障不得阻断榜单
        coverage_error = getattr(exc, "code", "coverage_unavailable")

    try:
        hypotheses = build_hypotheses(report_path=report_path)
        hypothesis_status = hypotheses["status"]
    except Exception:
        hypothesis_status = "report_invalid"

    all_items = _build_items(registry, snapshot, coverage)
    items = list(all_items)
    query = str(q or "").strip().upper()
    if asset_class:
        items = [item for item in items if item["asset_class"] == asset_class]
    if peer_group:
        items = [item for item in items if item["peer_group"] == peer_group]
    if status and status != "all":
        items = [item for item in items if item["status"] == status]
    if allowed_only:
        items = [item for item in items if item["status"] == "allowed"]
    if query:
        items = [item for item in items if query in item["symbol"]]
    summary = {
        "registered_asset_count": len(all_items),
        "allowed_count": sum(item["status"] == "allowed" for item in all_items),
        "visible_item_count": len(items),
        "hypothesis_status": hypothesis_status,
    }
    summary.update(_coverage_summary(all_items, coverage is not None))
    if coverage_error:
        summary["coverage_error"] = coverage_error

    return {
        "schema": "valuation_v2.dashboard_overview.v1",
        "source": {
            "snapshot_date": (snapshot or {}).get("snapshot_date"),
            "generated_at": (snapshot or {}).get("generated_at"),
            "snapshot_file": snapshot_file.name if snapshot_file else None,
            "coverage_generated_at": (coverage or {}).get("generated_at"),
            "coverage_available": coverage is not None,
        },
        "summary": summary,
        "items": items,
    }


def compute_on_demand_detail(
    symbol: str,
    *,
    asset_class: str,
    dal_path: str = DEFAULT_DAL,
    peer_group: Optional[str] = None,
    leader: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """为未进入周期快照的传统资产做一次只读 shadow 合成。"""
    from .shadow_adapter import build_shadow_methods

    try:
        from .orchestrator import build_macro_state, build_valuation_snapshot, compose_composite
    except ImportError:  # 轻量脚本直接执行
        from valuation.orchestrator import (  # type: ignore[no-redef]
            build_macro_state,
            build_valuation_snapshot,
            compose_composite,
        )

    methods, extras = build_shadow_methods(
        symbol, asset_class=asset_class, dal_path=dal_path, as_of=None
    )
    if not methods or not any(int(item.sample_size or 0) > 0 for item in methods):
        return None
    quality = extras.get("quality") if isinstance(extras, Mapping) else None
    if isinstance(quality, Mapping) and quality.get("score") is None:
        quality = None
    composite = compose_composite(
        peer_group or "",
        methods,
        quality=quality,
        evidence={},
        implied_growth=(
            (extras or {}).get("implied_growth") if isinstance(extras, Mapping) else None
        ),
        # 详情请求不跑 1000 次重采样；无区间是真实状态，不伪造固定区间。
        bootstrap_histories=None,
    )
    as_of = max((str(item.data_at) for item in methods if item.data_at), default=None)
    payload = build_valuation_snapshot(
        symbol=symbol,
        asset_class=asset_class,
        peer_group=peer_group,
        leader=leader,
        as_of=as_of,
        methods=methods,
        composite=composite,
        peer_center={
            "available": False,
            "degraded": ["on_demand_peer_center_not_computed"],
        },
        macro=build_macro_state(),
        enabled=True,
        registered_method_count=len(methods),
        extra_degraded=("computed_on_demand", "not_in_bdsm_snapshot"),
    )
    payload["computed_on_demand"] = True
    if composite.get("quality_score") is None and payload.get("data_quality") == "sufficient":
        # 方法覆盖高不等于输入质量已验证；缺少 quality evidence 时不得显示充分。
        payload["data_quality"] = "partial"
    return payload


def build_detail(
    symbol: str,
    *,
    snapshot_dir: Optional[str] = None,
    registry_path: Optional[str] = None,
    dal_path: str = DEFAULT_DAL,
    coverage_loader: Optional[Callable[[str], Mapping[str, Any]]] = None,
    on_demand_computer: Optional[
        Callable[..., Optional[Mapping[str, Any]]]
    ] = compute_on_demand_detail,
) -> Dict[str, Any]:
    normalized = validate_symbol(symbol)
    registry = _load_registry(registry_path)
    group = registry.group_for(normalized)
    if group is None:
        raise DashboardQueryError("symbol_not_registered", "symbol 未注册", 404)
    snapshot, snapshot_file = _load_latest_snapshot(snapshot_dir or _default_snapshot_dir())
    raw_coin = (snapshot or {}).get("coins", {}).get(normalized) if snapshot else None
    status, blockers, payload, primary = _classify_asset(normalized, group.asset_class, raw_coin)
    source_mode = "snapshot"
    on_demand_degraded: List[str] = []
    if (
        status == "not_emitted"
        and group.asset_class in {"precious_metal", "rates_credit"}
        and on_demand_computer is not None
    ):
        try:
            computed = on_demand_computer(
                normalized,
                asset_class=group.asset_class,
                dal_path=dal_path,
                peer_group=group.name,
                leader=group.leader,
            )
        except Exception:
            computed = None
            on_demand_degraded.append("on_demand_unavailable")
        if isinstance(computed, Mapping):
            payload = {**dict(computed), "computed_on_demand": True}
            source_mode = "on_demand"
            status = "computed_on_demand"
            blockers = [
                str(item) for item in (payload.get("composite") or {}).get("blockers") or []
            ]
            primary = blockers[0] if blockers else None
        elif not on_demand_degraded:
            on_demand_degraded.append("on_demand_unavailable")
    try:
        coverage = (coverage_loader or build_coverage_matrix)(dal_path)
    except Exception as exc:
        coverage = None
        coverage_error = getattr(exc, "code", "coverage_unavailable")
    else:
        coverage_error = None
    member = _coverage_index(coverage).get(normalized) if coverage else None
    member_coverage = _member_coverage(member, group.asset_class)

    if payload is None:
        composite = _empty_composite()
    else:
        composite = dict(payload.get("composite") or {})
    show_values = status == "allowed" or (
        status == "computed_on_demand" and composite.get("composite_allowed") is True
    )
    degraded = list((payload or {}).get("degraded") or [])
    degraded.extend(on_demand_degraded)
    return {
        "schema": "valuation_v2.dashboard_detail.v1",
        "symbol": normalized,
        "asset_class": group.asset_class,
        "peer_group": group.name,
        "leader": group.leader,
        "status": status,
        "primary_blocker": primary or (blockers[0] if blockers else None),
        "blockers": blockers,
        "data_quality": (payload or {}).get("data_quality"),
        "as_of": (payload or {}).get("as_of") or (snapshot or {}).get("snapshot_date"),
        "weighted_percentile": composite.get("weighted_percentile") if show_values else None,
        "undervalued_score": composite.get("undervalued_score") if show_values else None,
        "interval": composite.get("interval") if show_values else None,
        "interval_basis": composite.get("interval_basis") if show_values else None,
        "snapshot": payload,
        "composite": composite,
        "methods": (payload or {}).get("methods") or [],
        "macro": (payload or {}).get("macro") or {},
        "peer_center": (payload or {}).get("peer_center") or {},
        "degraded": list(dict.fromkeys(degraded)),
        "health": (payload or {}).get("health") or {},
        "coverage": member_coverage,
        "coverage_error": coverage_error,
        "source": {
            "mode": source_mode,
            "snapshot_date": (
                (snapshot or {}).get("snapshot_date") if source_mode == "snapshot" else None
            ),
            "generated_at": (
                (snapshot or {}).get("generated_at") if source_mode == "snapshot" else None
            ),
            "snapshot_file": (
                snapshot_file.name if snapshot_file and source_mode == "snapshot" else None
            ),
            "coverage_generated_at": (coverage or {}).get("generated_at"),
        },
    }


def build_coverage(
    *, registry_path: Optional[str] = None, dal_path: str = DEFAULT_DAL
) -> Dict[str, Any]:
    registry = _load_registry(registry_path)
    try:
        matrix = build_coverage_matrix(dal_path, registry=registry)
    except Exception as exc:
        raise DashboardQueryError(
            getattr(exc, "code", "coverage_unavailable"),
            "coverage matrix 读取失败",
            503,
        ) from exc
    output = {key: value for key, value in matrix.items() if key != "dal_db"}
    output["schema"] = "valuation_v2.dashboard_coverage.v1"
    output["pending"] = [
        {
            "peer_group": item.peer_group,
            "symbols": list(item.symbols),
            "reason": item.reason,
        }
        for item in registry.pending
    ]
    for group in output.get("groups") or []:
        asset_class = str(group.get("asset_class") or "")
        for member in (group.get("members") or {}).values():
            enriched = _member_coverage(member, asset_class)
            member.update(
                {
                    key: enriched[key]
                    for key in (
                        "vertical_required",
                        "applicable_methods",
                        "covered_methods",
                        "ratio",
                    )
                }
            )
    return output


def _default_snapshot_dir() -> str:
    return str(Path(__file__).resolve().parents[5] / "11-易经推理系统" / ".workbuddy" / "bdsm")


__all__ = [
    "DashboardQueryError",
    "ADAPTER_AVAILABLE_ASSET_CLASSES",
    "compute_on_demand_detail",
    "STATUSES",
    "VERTICAL_REQUIRED_ASSET_CLASSES",
    "build_coverage",
    "build_detail",
    "build_hypotheses",
    "build_methods",
    "build_overview",
    "validate_symbol",
]
