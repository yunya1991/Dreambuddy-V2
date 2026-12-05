"""close_intent — 由 VetoState + 50-NN 持仓快照生成 reduce-only 平仓意图。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §4.4 / §6.0-§6.2

纯函数，只构造决策（不提交订单、不落账）；执行与留痕由 22
``event_veto_close.EventVetoCloseExecutor`` 负责。

约束：
    * 仅处理 50-NN 受管持仓（domain == "50"；domain 缺失时按 50 注册表
      标的清单回退并标 ``source_inferred``）；
    * 只平「该资产类别方向逆向」的持仓，同向一律保留（D7）；
    * 排序：``强度 × 名义敞口`` 降序，加密按 L4→L1；
    * 单轮限量：默认 ``max_batch``（SPEC §6.0：5）；可选按敞口比例动态限流
      （REVIEW P1-6：单轮名义 ≤ ``max_notional_ratio`` × 总敞口，硬上限 ``hard_cap``）。
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

__all__ = ["DEFAULT_CLOSE_ON", "DEFAULT_THRESHOLD", "POS_SIDES", "enumerate_close_intents"]

POS_SIDES = ("long", "short")
DEFAULT_MAX_BATCH = 5
DEFAULT_HARD_CAP = 10
DEFAULT_THRESHOLD = 0.75  # 开仓拦截档
DEFAULT_CLOSE_ON = 0.85  # 平逆向仓档（更高强度，先验待回放标定）
_CRYPTO_LAYER_ORDER = {"crypto_l3l4": 0, "crypto_l1l2": 1}

_bucket_fn: Any = None


def _bucket_of(symbol: str) -> str | None:
    """标的 → 29 敞口桶；复用上游标的分类（event_asset_matrix.bucket_of）。

    以文件路径加载，避免在 22 侧独立加载本模块时触发包内重依赖。
    """
    global _bucket_fn
    if _bucket_fn is None:
        try:
            path = Path(__file__).resolve().with_name("event_asset_matrix.py")
            spec = importlib.util.spec_from_file_location("_event_asset_matrix_close", path)
            if spec is None or spec.loader is None:
                raise ImportError("event_asset_matrix spec unavailable")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _bucket_fn = module.bucket_of
        except Exception:  # noqa: BLE001 — 分类不可用 → 不产单（FAIL-OPEN）
            _bucket_fn = False
    if not _bucket_fn:
        return None
    try:
        return _bucket_fn(symbol)
    except Exception:  # noqa: BLE001
        return None


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _notional(position: dict) -> float:
    qty = _as_float(position.get("qty"))
    px = _as_float(
        position.get("avg_entry") or position.get("avg_entry_px") or position.get("mark_px")
    )
    return qty * px if px > 0 else qty


def _adv_budget(
    intents: Iterable[dict],
    max_adv_ratio: float | None,
    adv_by_symbol: Mapping[str, float] | None,
) -> float | None:
    """单轮 ADV 预算 = max_adv_ratio × 候选标的 ADV 之和；缺数据 → None（FAIL-OPEN）。"""
    ratio = _optional_float(max_adv_ratio)
    if ratio is None or ratio <= 0:
        return None
    adv_map = adv_by_symbol or {}
    total = 0.0
    for item in intents:
        adv = _optional_float(adv_map.get(str(item.get("symbol"))))
        if adv is not None and adv > 0:
            total += adv
    if total <= 0:
        return None
    return min(1.0, ratio) * total


def enumerate_close_intents(
    view: dict,
    positions: Iterable[dict],
    *,
    now: datetime | None = None,
    max_batch: int = DEFAULT_MAX_BATCH,
    max_notional_ratio: float | None = None,
    hard_cap: int = DEFAULT_HARD_CAP,
    max_adv_ratio: float | None = None,
    adv_by_symbol: Mapping[str, float] | None = None,
    managed_domain: str = "50",
    managed_symbols: Iterable[str] | None = None,
    tranche: int = 1,
    allowed_keys: Iterable[str] | None = None,
) -> list[dict]:
    """返回待提交的平仓决策列表（已过滤、已排序、已限量）。

    命中条件：
        1. ``view["enforce"]`` 为真（fresh/hold + mode=live + active/hold）；
        2. 持仓属于 50-NN 受管域；
        3. 该类别存在 target 且方向与持仓相反、强度 ≥ ``threshold_close``（更高档）；
        4. target 未标记 ``tighten_only``（事件四维缺失/低可信度只收紧、不平仓）。
    """
    if not isinstance(view, dict) or not view.get("enforce"):
        return []
    targets = {
        str(item.get("asset_class")): item
        for item in (view.get("targets") or [])
        if isinstance(item, dict)
    }
    if not targets:
        return []

    moment = now or datetime.now(timezone.utc)
    block_threshold = _as_float(view.get("threshold_on"), DEFAULT_THRESHOLD) or DEFAULT_THRESHOLD
    close_threshold = _as_float(view.get("threshold_close"), block_threshold) or block_threshold
    # 分档：平仓强度必须不低于开仓拦截档（旧状态无 threshold_close 时回退 block 档）
    threshold = max(close_threshold, block_threshold)
    hint = view.get("execution_hint") if isinstance(view.get("execution_hint"), dict) else {}
    if max_notional_ratio is None and hint.get("cap_round") is not None:
        # G-05：未显式限流时，消费 gate 下发的单轮名义上限
        max_notional_ratio = _as_float(hint.get("cap_round"), 0.0) or None
    cap_round = hint.get("cap_round")
    managed = {str(symbol) for symbol in (managed_symbols or [])}
    # H4 白名单：None=不过滤（生产全量 50-NN）；set（含空集）= 只放行键 f"{inst_id}:{pos_side}"
    whitelist = set(allowed_keys) if allowed_keys is not None else None
    date_tag = moment.strftime("%Y%m%d")
    position_rows = [row for row in positions or [] if isinstance(row, dict)]
    intents: list[dict] = []
    seen: set[str] = set()

    for position in position_rows:
        if not isinstance(position, dict):
            continue
        inst_id = str(position.get("inst_id") or position.get("symbol") or "")
        pos_side = str(position.get("pos_side") or position.get("direction") or "").lower()
        qty = _as_float(position.get("qty"))
        if not inst_id or pos_side not in POS_SIDES or qty <= 0:
            continue
        if whitelist is not None and f"{inst_id}:{pos_side}" not in whitelist:
            continue

        domain = str(position.get("domain") or "").strip()
        source_inferred = False
        if domain:
            if domain != str(managed_domain):
                continue
        else:
            if inst_id not in managed:
                continue
            source_inferred = True

        asset_class = _bucket_of(inst_id)
        target = targets.get(str(asset_class or ""))
        if target is None:
            continue
        # G-01：事件四维不足（缺 actor / 低可信度）→ 只收紧、不放行平仓
        if bool(target.get("tighten_only")):
            continue
        target_dir = str(target.get("direction") or "").lower()
        if target_dir not in POS_SIDES or target_dir == pos_side:
            continue
        strength = _as_float(target.get("strength"))
        if strength < threshold:
            continue

        event_ids = [str(event_id) for event_id in (target.get("event_ids") or [])]
        event_id = event_ids[0] if event_ids else "noevent"
        decision_id = f"29veto|{inst_id}|{pos_side}|{event_id}|{date_tag}"
        if decision_id in seen:
            continue
        seen.add(decision_id)

        pulse = target.get("pulse") if isinstance(target.get("pulse"), dict) else {}
        elapsed_h = _optional_float(pulse.get("elapsed_h"))

        intents.append(
            {
                "signal_id": (f"29-event-gate|close|{inst_id}|{moment.strftime('%Y%m%dT%H%M%S')}"),
                "decision_id": decision_id,
                "source": "29-event-gate",
                "symbol": inst_id,
                "direction": pos_side,
                "confidence": round(strength, 4),
                "action": "close",
                "sz": qty,
                "pos_side": pos_side,
                "tranche": int(tranche),
                "reason": f"event_veto_close: 29 方向 {target_dir} 强度 {strength:.2f}",
                "payload": {
                    "veto_audit_id": str(view.get("audit_id") or ""),
                    "reduce_only": True,
                    "event_ids": event_ids,
                    "veto_strength": round(strength, 4),
                    "component": "news",
                    "asset_class": asset_class,
                    "source_inferred": source_inferred,
                    # G-12：半衰期标定留痕（事件距平仓小时数 + 事件时刻）
                    "elapsed_h": elapsed_h,
                    "half_life_h": _optional_float(pulse.get("half_life_h")),
                    # G-05：执行留痕字段（回放底座）
                    "cap_round": cap_round,
                    "tranche": int(tranche),
                    "vol_state_id": hint.get("vol_state_id"),
                    "linkage_id": hint.get("linkage_id"),
                    "beta": hint.get("beta"),
                    "rho": hint.get("rho"),
                    "position_before": {
                        "qty": qty,
                        "avg_entry": position.get("avg_entry"),
                        "domain": domain or None,
                    },
                },
                "_sort_key": (
                    -(strength * _notional(position)),
                    _CRYPTO_LAYER_ORDER.get(str(asset_class), 9),
                ),
                "_notional": _notional(position),
            }
        )

    intents.sort(key=lambda item: item["_sort_key"])
    for item in intents:
        item.pop("_sort_key", None)

    count_limit = max(0, int(max_batch))
    if max_notional_ratio is None and max_adv_ratio is None:
        for item in intents:
            item.pop("_notional", None)
        return intents[:count_limit]

    # REVIEW P1-6 + ADV：单轮名义 ≤ min(ratio × 总敞口, 5% × 候选 ADV 之和)
    budgets: list[float] = []
    if max_notional_ratio is not None:
        ratio = min(1.0, max(0.0, float(max_notional_ratio)))
        total_exposure = sum(abs(_notional(position)) for position in position_rows)
        budgets.append(ratio * total_exposure)
    adv_budget = _adv_budget(intents, max_adv_ratio, adv_by_symbol)
    if adv_budget is not None:
        budgets.append(adv_budget)
    budget = min(budgets) if budgets else None
    cap = min(count_limit, max(0, int(hard_cap)))

    selected: list[dict] = []
    used = 0.0
    for item in intents:
        if len(selected) >= cap:
            break
        notional = float(item.pop("_notional", 0.0))
        if budget is not None and budget > 0 and selected and used + notional > budget:
            break
        selected.append(item)
        used += notional
    return selected
