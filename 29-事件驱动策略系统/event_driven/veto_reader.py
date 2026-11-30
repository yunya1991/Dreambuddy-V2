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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "DEFAULT_STATE_PATH",
    "DEFAULT_FRESH_S",
    "DEFAULT_HOLD_S",
    "DEFAULT_THRESHOLD",
    "load_veto_state",
    "check_veto",
    "evaluate_symbol_veto",
    "bucket_of",
]

DEFAULT_STATE_PATH = Path(__file__).resolve().parents[1] / "runtime" / "event_veto_state.json"
DEFAULT_FRESH_S = 300.0  # STATE_TTL：消费方最大容忍陈旧
DEFAULT_HOLD_S = 1800.0  # §7.3：超过 TTL 时维持最后 active 方向的保持窗
DEFAULT_THRESHOLD = 0.75  # D4：0.75 进入

_VALID_DIRS = ("long", "short")
_ENFORCE_STATES = ("active", "hold")

_bucket_fn: Any = None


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
    """标的 → 11 敞口桶；复用 40 域分类（event_asset_matrix.bucket_of）。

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
        "audit_id": "",
        "threshold_on": DEFAULT_THRESHOLD,
        "age_s": None,
        "reason": "",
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

    fresh = age_s <= fresh_s
    # §7.3：超过 TTL 但仍在 30min 保持窗内且曾 active/hold → 继续生效（degraded）
    holding = (not fresh) and age_s <= hold_s and state in _ENFORCE_STATES
    available = fresh or holding

    view.update(
        {
            "available": available,
            "fresh": fresh,
            "degraded": bool(payload.get("degraded")) or holding,
            "mode": mode,
            "state": state,
            "targets": targets,
            "audit_id": str(payload.get("audit_id") or ""),
            "threshold_on": threshold_on,
            "age_s": round(age_s, 3),
            "reason": str(payload.get("reason") or ""),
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
        try:
            strength = float(target.get("strength") or 0.0)
        except (TypeError, ValueError):
            continue
        if strength < limit:
            continue
        return {
            "asset_class": str(asset_class),
            "direction": target_dir,
            "strength": round(strength, 4),
            "event_ids": list(target.get("event_ids") or []),
            "audit_id": view.get("audit_id") or "",
            "state": view.get("state"),
            "degraded": bool(view.get("degraded")),
            "age_s": view.get("age_s"),
        }
    return None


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
    match = check_veto(view, asset_class, direction, threshold=threshold)
    return {
        "vetoed": match is not None,
        "asset_class": asset_class,
        "match": match,
        "view": view,
    }
