"""veto_reader — VetoState 只读消费（22 网关 / 50 run_live 共用）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §4.1 / §4.3 / §7.3

职责：
    1. 容错读取 29 落盘的 ``runtime/event_veto_state.json``（缺失/半截/损坏不抛异常）；
    2. 时效判定：300s 内为新鲜；超过 300s 但在 30 分钟保持窗内且曾 active → 继续生效（degraded）；
    3. ``mode == "live"`` 才生效（shadow 只算不拦，SPEC §7.2 S0）；
    4. 方向冲突判定：按资产类别定向，反向且强度 ≥ 阈值才拦。

设计约束：
    * 零第三方依赖、无相对 import —— 可被 22/50 以文件路径独立加载，不会触发
      ``event_driven/__init__`` 的整包重依赖；
    * FAIL-OPEN：任何异常/不可用 → 视为不拦（返回 None / enforce=False）。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "DEFAULT_STATE_PATH",
    "DEFAULT_FRESH_S",
    "DEFAULT_HOLD_S",
    "DEFAULT_THRESHOLD",
    "DEFAULT_SECTOR_THRESHOLD_ON",
    "load_veto_state",
    "check_veto",
    "check_open_block",
    "check_sector_veto",
    "evaluate_symbol_veto",
    "bucket_of",
]

DEFAULT_STATE_PATH = Path(__file__).resolve().parents[1] / "runtime" / "event_veto_state.json"
DEFAULT_FRESH_S = 300.0  # STATE_TTL：消费方最大容忍陈旧
DEFAULT_HOLD_S = 1800.0  # §7.3：超过 TTL 时维持最后 active 方向的保持窗
DEFAULT_THRESHOLD = 0.75  # D4：0.75 进入
DEFAULT_CLOSE_THRESHOLD = 0.85  # 分档：平逆向仓强度高于开仓拦截，先验待回放标定

_VALID_DIRS = ("long", "short")
_ENFORCE_STATES = ("active", "hold")
DEFAULT_SECTOR_THRESHOLD_ON = 0.65

_bucket_fn: Any = None
_sector_mod: Any = None


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def bucket_of(symbol: str) -> str | None:
    """标的 → 29 的 12 个敞口桶；复用上游标的分类（event_asset_matrix.bucket_of）。

    以文件路径加载同目录模块，避免触发 event_driven 包 __init__ 的重依赖；
    失败返回 None（调用方按无门禁放行）。
    """
    global _bucket_fn
    if _bucket_fn is None:
        try:
            path = Path(__file__).resolve().with_name("event_asset_matrix.py")
            spec = importlib.util.spec_from_file_location("_event_asset_matrix_veto", path)
            if spec is None or spec.loader is None:
                raise ImportError("event_asset_matrix spec unavailable")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _bucket_fn = module.bucket_of
        except Exception:  # noqa: BLE001 — 分类不可用 → 无门禁
            _bucket_fn = False
    if not _bucket_fn:
        return None
    try:
        return _bucket_fn(symbol)
    except Exception:  # noqa: BLE001
        return None


def _sector() -> Any:
    """懒加载 sector_map.py（与 bucket_of 同样的文件路径方式，避免包依赖）。"""
    global _sector_mod
    if _sector_mod is not None:
        return _sector_mod or None
    try:
        path = Path(__file__).resolve().with_name("sector_map.py")
        spec = importlib.util.spec_from_file_location("_event_sector_map_veto", path)
        if spec is None or spec.loader is None:
            raise ImportError("sector_map spec unavailable")
        module = importlib.util.module_from_spec(spec)
        # dataclass 需要模块在 sys.modules 中可解析（standalone 加载时必须注册）
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        _sector_mod = module
    except Exception:  # noqa: BLE001 — 赛道映射不可用 → 无赛道门禁
        _sector_mod = False
    return _sector_mod or None


def _target_not_expired(target: Any, moment: datetime) -> bool:
    """消费端校验 expires_at；缺失视为不过期（向后兼容）。"""
    if not isinstance(target, dict):
        return False
    expires = _parse_ts(target.get("expires_at"))
    return expires is None or expires > moment


def load_veto_state(
    path: str | Path | None = None,
    *,
    now: datetime | None = None,
    fresh_s: float = DEFAULT_FRESH_S,
    hold_s: float = DEFAULT_HOLD_S,
) -> dict:
    """容错读取 VetoState，返回统一视图（永不为 None）。

    视图字段：
        available  状态文件可解析且至少存在 updated_at
        enforce    是否允许用于拦截（available + mode=live + state∈{active,hold} + 时效内）
        fresh      是否在 TTL 内
        degraded   陈旧保持或原文件自带 degraded
        state / mode / targets / audit_id / threshold_on / age_s / reason
    """
    moment = now or datetime.now(timezone.utc)
    target = Path(path) if path else DEFAULT_STATE_PATH
    view: dict = {
        "available": False,
        "enforce": False,
        "fresh": False,
        "degraded": True,
        "mode": "",
        "state": "inactive",
        "targets": [],
        "symbol_targets": [],
        "sector_targets": [],
        "sub_sector_targets": [],
        "sub_sector_mode": "",
        "sub_sector_enforce": False,
        "sub_sector_conflict": False,
        "sub_sector_threshold_on": DEFAULT_THRESHOLD,
        "sector_threshold_on": DEFAULT_SECTOR_THRESHOLD_ON,
        "sector_conflict": False,
        "audit_id": "",
        "threshold_on": DEFAULT_THRESHOLD,
        "threshold_close": DEFAULT_CLOSE_THRESHOLD,
        "age_s": None,
        "reason": "",
        "open_block": {"mode": "none"},
        "execution_hint": {},
    }

    try:
        raw = target.read_text(encoding="utf-8")
    except OSError:
        view["reason"] = "state_unavailable"
        return view
    try:
        payload = json.loads(raw)
    except ValueError:
        view["reason"] = "state_corrupt"
        return view
    if not isinstance(payload, dict):
        view["reason"] = "state_corrupt"
        return view

    updated = _parse_ts(payload.get("updated_at"))
    if updated is None:
        view["reason"] = "state_no_updated_at"
        return view

    age_s = max(0.0, (moment - updated).total_seconds())
    state = str(payload.get("state") or "inactive")
    mode = str(payload.get("mode") or "shadow")
    targets = payload.get("targets") if isinstance(payload.get("targets"), list) else []

    threshold_on = DEFAULT_THRESHOLD
    thresholds = payload.get("thresholds")
    if isinstance(thresholds, dict):
        try:
            candidate = float(thresholds.get("on"))
            if 0.0 < candidate <= 1.0:
                threshold_on = candidate
        except (TypeError, ValueError):
            pass

    # 分档：close 为更高强度档；旧状态（1.1）无该字段时回退 threshold_on（保持旧行为）
    threshold_close = threshold_on
    if isinstance(thresholds, dict):
        try:
            candidate_close = float(thresholds.get("close"))
            if 0.0 < candidate_close <= 1.0:
                threshold_close = max(candidate_close, threshold_on)
        except (TypeError, ValueError):
            pass

    fresh = age_s <= fresh_s
    # §7.3：超过 TTL 但仍在 30min 保持窗内且曾 active/hold → 继续生效（degraded）
    holding = (not fresh) and age_s <= hold_s and state in _ENFORCE_STATES
    available = fresh or holding

    sector_targets = (
        payload.get("sector_targets") if isinstance(payload.get("sector_targets"), list) else []
    )
    symbol_targets = (
        payload.get("symbol_targets") if isinstance(payload.get("symbol_targets"), list) else []
    )
    sector_targets = [t for t in sector_targets if _target_not_expired(t, moment)]
    symbol_targets = [t for t in symbol_targets if _target_not_expired(t, moment)]
    sub_sector_targets = (
        payload.get("sub_sector_targets")
        if isinstance(payload.get("sub_sector_targets"), list)
        else []
    )
    sub_sector_targets = [t for t in sub_sector_targets if _target_not_expired(t, moment)]
    components = payload.get("components") if isinstance(payload.get("components"), dict) else {}
    sub_sector_component = (
        components.get("sub_sector") if isinstance(components.get("sub_sector"), dict) else {}
    )
    sub_sector_mode = str(sub_sector_component.get("mode") or "off").lower()
    sector_component = (
        components.get("sector") if isinstance(components.get("sector"), dict) else {}
    )
    sector_threshold_on = DEFAULT_SECTOR_THRESHOLD_ON
    sector_thresholds = sector_component.get("thresholds")
    if isinstance(sector_thresholds, dict):
        try:
            candidate = float(sector_thresholds.get("on"))
            if 0.0 < candidate <= 1.0:
                sector_threshold_on = candidate
        except (TypeError, ValueError):
            pass

    view.update(
        {
            "available": available,
            "fresh": fresh,
            "degraded": bool(payload.get("degraded")) or holding,
            "mode": mode,
            "state": state,
            "targets": targets,
            "symbol_targets": symbol_targets,
            "sector_targets": sector_targets,
            "sub_sector_targets": sub_sector_targets,
            "sub_sector_mode": sub_sector_mode,
            "sub_sector_conflict": bool(sub_sector_component.get("conflict")),
            "sub_sector_threshold_on": threshold_on,
            "sub_sector_enforce": bool(
                available
                and sub_sector_mode == "live"
                and state in _ENFORCE_STATES
                and not bool(sub_sector_component.get("conflict"))
            ),
            "sector_threshold_on": sector_threshold_on,
            "sector_conflict": bool(sector_component.get("conflict")),
            "audit_id": str(payload.get("audit_id") or ""),
            "threshold_on": threshold_on,
            "threshold_close": threshold_close,
            "age_s": round(age_s, 3),
            "reason": str(payload.get("reason") or ""),
            "open_block": (
                payload.get("open_block")
                if isinstance(payload.get("open_block"), dict)
                else {"mode": "none"}
            ),
            "execution_hint": (
                payload.get("execution_hint")
                if isinstance(payload.get("execution_hint"), dict)
                else {}
            ),
        }
    )
    view["enforce"] = bool(available and mode == "live" and state in _ENFORCE_STATES)
    return view


def check_veto(
    view: dict,
    asset_class: str | None,
    direction: str,
    *,
    threshold: float | None = None,
) -> dict | None:
    """方向冲突判定：命中返回门禁明细，否则 None。

    命中条件：enforce 生效 + 该类别存在 target + target 方向与下单方向相反 +
    target 强度 ≥ 阈值。
    """
    if not isinstance(view, dict) or not view.get("enforce"):
        return None
    if not asset_class:
        return None
    order_dir = str(direction or "").lower()
    if order_dir not in _VALID_DIRS:
        return None
    limit = float(view.get("threshold_on") or DEFAULT_THRESHOLD)
    if threshold is not None:
        limit = float(threshold)
    for target in view.get("targets") or []:
        if not isinstance(target, dict):
            continue
        if str(target.get("asset_class") or "") != str(asset_class):
            continue
        target_dir = str(target.get("direction") or "").lower()
        if target_dir not in _VALID_DIRS or target_dir == order_dir:
            continue
        # 宏观事前 hard_veto：窗口内不以 0.75 为门槛，直接拦"与预测方向相反"的开仓
        target_limit = 0.0 if bool(target.get("hard_veto")) else limit
        try:
            strength = float(target.get("strength") or 0.0)
        except (TypeError, ValueError):
            continue
        if strength < target_limit:
            continue
        return {
            "asset_class": str(asset_class),
            "direction": target_dir,
            "strength": round(strength, 4),
            "hard_veto": bool(target.get("hard_veto")),
            "chain_trace": list(target.get("chain_trace") or []),
            "event_ids": list(target.get("event_ids") or []),
            "audit_id": view.get("audit_id") or "",
            "state": view.get("state"),
            "degraded": bool(view.get("degraded")),
            "age_s": view.get("age_s"),
        }
    return None


def check_sector_veto(
    view: dict,
    symbol: str,
    direction: str,
    *,
    threshold: float | None = None,
) -> dict | None:
    """赛道/标的层冲突判定（SPEC-29 赛道层 §4.6）。

    命中顺序：symbol_targets > sector_targets；赛道层冲突时整层放行。
    """
    if not isinstance(view, dict) or not view.get("enforce"):
        return None
    if view.get("sector_conflict"):
        return None
    order_dir = str(direction or "").lower()
    if order_dir not in _VALID_DIRS:
        return None
    module = _sector()
    if module is None:
        return None
    try:
        base = module.base_symbol(symbol)
        limit = (
            float(threshold)
            if threshold is not None
            else float(view.get("sector_threshold_on") or DEFAULT_SECTOR_THRESHOLD_ON)
        )
    except Exception:  # noqa: BLE001
        return None

    for target in view.get("symbol_targets") or []:
        if not isinstance(target, dict):
            continue
        if module.base_symbol(str(target.get("symbol") or "")) != base:
            continue
        target_dir = str(target.get("direction") or "").lower()
        if target_dir not in _VALID_DIRS or target_dir == order_dir:
            continue
        try:
            strength = float(target.get("strength") or 0.0)
        except (TypeError, ValueError):
            continue
        if strength < limit:
            continue
        return {
            "layer": "symbol",
            "reason_code": "EVENT_SYMBOL_VETO_29",
            "symbol": base,
            "asset_class": bucket_of(symbol),
            "direction": target_dir,
            "strength": round(strength, 4),
            "event_ids": list(target.get("event_ids") or []),
            "audit_id": view.get("audit_id") or "",
            "state": view.get("state"),
            "degraded": bool(view.get("degraded")),
            "age_s": view.get("age_s"),
        }

    try:
        owned = set(module.sectors_of(symbol))
    except Exception:  # noqa: BLE001
        owned = set()
    for target in view.get("sector_targets") or []:
        if not isinstance(target, dict):
            continue
        if str(target.get("sector_id")) not in owned:
            continue
        target_dir = str(target.get("direction") or "").lower()
        if target_dir not in _VALID_DIRS or target_dir == order_dir:
            continue
        thresholds = target.get("thresholds") if isinstance(target.get("thresholds"), dict) else {}
        try:
            target_limit = float(thresholds.get("on", limit))
        except (TypeError, ValueError):
            target_limit = limit
        try:
            strength = float(target.get("strength") or 0.0)
        except (TypeError, ValueError):
            continue
        if strength < target_limit:
            continue
        return {
            "layer": "sector",
            "reason_code": "EVENT_SECTOR_VETO_29",
            "sector_id": str(target.get("sector_id")),
            "symbol": base,
            "asset_class": bucket_of(symbol),
            "direction": target_dir,
            "strength": round(strength, 4),
            "event_ids": list(target.get("event_ids") or []),
            "audit_id": view.get("audit_id") or "",
            "state": view.get("state"),
            "degraded": bool(view.get("degraded")),
            "age_s": view.get("age_s"),
        }
    return None


def check_sub_sector_veto(
    view: dict,
    symbol: str,
    direction: str,
    *,
    threshold: float | None = None,
) -> dict | None:
    """子板块层拦截（SPEC-29 美股子板块细分 §4.3）。

    只在 ``sub_sector_enforce`` 为真时生效（= 全局 live + 子板块 live + 时效内 + 无冲突）。
    未登记的板块不产生 target，因此天然不参与本层判定。
    """
    if not isinstance(view, dict) or not view.get("sub_sector_enforce"):
        return None
    if not view.get("enforce"):  # 全局未生效时任何层都不拦
        return None
    order_dir = str(direction or "").lower()
    if order_dir not in _VALID_DIRS:
        return None
    try:
        from .sub_sector_matrix import normalize_symbol

        base = normalize_symbol(symbol)
        limit = (
            float(threshold)
            if threshold is not None
            else float(view.get("sub_sector_threshold_on") or DEFAULT_THRESHOLD)
        )
    except Exception:  # noqa: BLE001
        return None
    if not base:
        return None

    for target in view.get("sub_sector_targets") or []:
        if not isinstance(target, dict):
            continue
        target_dir = str(target.get("direction") or "").lower()
        if target_dir not in _VALID_DIRS or target_dir == order_dir:
            continue
        if not any(normalize_symbol(str(s)) == base for s in (target.get("symbols") or [])):
            continue
        try:
            strength = float(target.get("strength") or 0.0)
        except (TypeError, ValueError):
            continue
        if strength < limit:
            continue
        return {
            "layer": "sub_sector",
            "reason_code": "EVENT_SUB_SECTOR_VETO_29",
            "sub_sector_id": str(target.get("sub_sector_id") or ""),
            "symbol": base,
            "asset_class": bucket_of(symbol),
            "direction": target_dir,
            "strength": round(strength, 4),
            "audit_id": view.get("audit_id") or "",
            "state": view.get("state"),
            "degraded": bool(view.get("degraded")),
            "age_s": view.get("age_s"),
        }
    return None


def check_open_block(
    view: dict,
    symbol: str,
    direction: str,
    *,
    asset_class: str | None = None,
) -> dict | None:
    """宏观开仓封锁：命中即拦，**永不触发平仓**。

    支持三种模式：
        * ``both``  双向禁开（低置信 / 无 consensus 且无 PM 兜底）
        * ``long``  只拦多头（PM 兜底：通胀类无数据 / 隐含高于 previous）
        * ``short`` 只拦空头（PM 兜底：隐含低于 previous / 预期降息）

    命中条件：enforce 生效 + 模式匹配 + 标的桶在封锁范围内
    （``buckets`` 为空表示不限制桶；``by_bucket`` 存在时按桶优先）。
    """
    if not isinstance(view, dict) or not view.get("enforce"):
        return None
    block = view.get("open_block") or {}
    bucket = asset_class or bucket_of(symbol)
    entry = None
    by_bucket = block.get("by_bucket")
    if isinstance(by_bucket, dict) and by_bucket:
        # 分桶裁决：未列出的桶视为不拦（禁止跨桶外溢）
        candidate = by_bucket.get(bucket) if bucket else None
        if not isinstance(candidate, dict):
            return None
        entry = candidate
        mode = str(entry.get("mode") or "none")
        buckets: list[str] = []
    else:
        mode = str(block.get("mode") or "none")
        buckets = [str(b) for b in (block.get("buckets") or [])]
    if mode not in ("both", "long", "short"):
        return None
    order_dir = str(direction or "").lower()
    if order_dir not in _VALID_DIRS:
        return None
    if mode in ("long", "short") and order_dir != mode:
        return None
    if buckets and bucket not in buckets:
        return None
    reason_code = {
        "both": "EVENT_MACRO_BLOCK_BOTH_29",
        "long": "EVENT_MACRO_BLOCK_LONG_29",
        "short": "EVENT_MACRO_BLOCK_SHORT_29",
    }[mode]
    source = entry if entry is not None else block
    return {
        "layer": "open_block",
        "reason_code": reason_code,
        "symbol": str(symbol or ""),
        "asset_class": bucket,
        "order_direction": order_dir,
        "reason": str(source.get("reason") or "low_confidence"),
        "confidence": source.get("confidence") if entry is not None else block.get("confidence"),
        "decision_id": str(source.get("decision_id") or ""),
        "arbiter_class": str(source.get("class") or ""),
        "arbiter_tier": str(source.get("tier") or ""),
        "expires_at": source.get("expires_at"),
        "audit_id": view.get("audit_id") or "",
        "state": view.get("state"),
        "close_allowed": False,  # 硬约束：只禁开，不平仓
    }


def evaluate_symbol_veto(
    symbol: str,
    direction: str,
    *,
    path: str | Path | None = None,
    now: datetime | None = None,
    threshold: float | None = None,
    fresh_s: float = DEFAULT_FRESH_S,
    hold_s: float = DEFAULT_HOLD_S,
) -> dict:
    """一步完成 标的→类别→读状态→冲突判定。

    返回 ``{"vetoed": bool, "asset_class": str|None, "match": dict|None, "view": dict}``。
    """
    asset_class = bucket_of(symbol)
    view = load_veto_state(path, now=now, fresh_s=fresh_s, hold_s=hold_s)
    match = check_open_block(view, symbol, direction, asset_class=asset_class)
    if match is None:
        match = check_sector_veto(view, symbol, direction, threshold=threshold)
    if match is None:
        # 子板块层（美股 AI 链 / 银行分化）；仅 live 且写入了 targets 时生效
        match = check_sub_sector_veto(view, symbol, direction, threshold=threshold)
    if match is None:
        class_match = check_veto(view, asset_class, direction, threshold=threshold)
        if class_match is not None:
            match = {**class_match, "layer": "class", "reason_code": "EVENT_VETO_29"}
    return {
        "vetoed": match is not None,
        "asset_class": asset_class,
        "match": match,
        "view": view,
    }
