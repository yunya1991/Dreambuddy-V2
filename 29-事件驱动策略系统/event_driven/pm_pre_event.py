"""pm_pre_event — 预测市场为宏观事前窗口提供方向性 open_block 兜底。

用户口径（2026-12-05 确认）：
    * PM 无数据时：通胀类（cpi/ppi/pce/fomc/inflation_expectations）只拦多头；
      增长类（nfp/gdp/retail_sales/jobless_claims/ism/...）只收紧、不拦；
    * PM 有数据时：以「市场隐含值 vs previous」定方向：
        - cpi：分桶加权均价（exact / below / above 桶）
        - fomc：互斥结果 E[bps]（cut 负 / hike 正 / hold 0）
        - nfp：区间/阈值加权均价（万 → 千，与 mm_events 对齐）
    * 只输出 ``open_block`` 方向（long/short），**不产生方向 targets**；
      这样在云端当前 open-block-only 武装下也能生效，且不会驱动平仓。

设计纪律：
    * 纯函数负责聚合与判定，DAL 只读且可注入（测试不依赖真库）；
    * 任何缺失/异常/期次不匹配 → 回退分类规则（FAIL-OPEN，不抛异常）；
    * 现有 PPI/PCE 命题解析尚未覆盖，等价于「PM 无数据」→ 通胀类只拦多头。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

__all__ = [
    "PRE_INFLATION_EVENTS",
    "PRE_GROWTH_EVENTS",
    "FOMC_BPS_TOL",
    "aggregate_groups",
    "select_group",
    "decide",
    "period_from_release",
    "make_pm_pre_event_provider",
]

# 分类（与 rate_expectation_chain 的 INFLATION_EVENTS / GROWTH_EVENTS 对齐）
PRE_INFLATION_EVENTS = frozenset({"cpi", "ppi", "pce", "fomc", "inflation_expectations"})
PRE_GROWTH_EVENTS = frozenset(
    {"nfp", "gdp", "retail_sales", "jobless_claims", "ism", "adp", "jolts", "durable_goods"}
)

FOMC_BPS_TOL = 5.0  # |E[bps]| 低于此视为观望
MOM_TOL = 0.05  # CPI/PPI/PCE 月率容忍带（百分点）
YOY_TOL = 0.20  # CPI/PPI/PCE 年率容忍带（百分点）
NFP_TOL_WAN = 0.5  # NFP（万）容忍带
NFP_TOL_K = 5.0  # NFP（千）容忍带
SUM_PRICE_MIN = 0.6  # 互斥结果概率和合理区间下沿
SUM_PRICE_MAX = 1.4  # 互斥结果概率和合理区间上沿

_VALID_MODES = ("off", "shadow", "enforce")
_FED_SIGN = {"cut": -1.0, "hike": 1.0, "hold": 0.0}
_EVENT_ENTITY = {"cpi": "cpi", "fomc": "fed_rate", "nfp": "nfp"}
_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


def _f(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 期次
def period_from_release(release: Any) -> str:
    """从 release.title 解析数据期次（YYYY-MM），失败回退 release_at 月份。"""
    text = str(getattr(release, "title", "") or "")
    lowered = text.lower()
    match = re.search(
        r"(january|february|march|april|may|june|july|august|september|october|november|december)"
        r"\s+(?:\d{1,2},\s*)?(\d{4})",
        lowered,
    )
    if match:
        return f"{int(match.group(2)):04d}-{_MONTHS[match.group(1)]:02d}"
    match = re.search(r"(20\d{2})-(\d{2})", text)
    if match:
        return f"{match.group(1)}-{match.group(2)}"
    release_at = getattr(release, "release_at", None)
    if isinstance(release_at, datetime):
        return release_at.strftime("%Y-%m")
    return ""


# ---------------------------------------------------------------- 聚合
def _representative(prop: Any) -> float:
    """分桶代表值：区间取中点，exact/below/above 取桶边界。"""
    value = float(prop.value)
    hi = _f(getattr(prop, "value_hi", None))
    if str(getattr(prop, "action", "")) == "between" and hi is not None:
        return (value + hi) / 2.0
    return value


def aggregate_groups(priced: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把 ``[{prop, price}]`` 聚成命题组，算出市场隐含值。

    fed_rate 用方向符号加权（cut 负 / hike 正 / hold 0）；
    cpi/nfp 用桶代表值加权。概率和越界（<0.6 或 >1.4）标记 degraded。
    """
    groups: dict[tuple, dict[str, Any]] = {}
    for item in priced or ():
        prop = item.get("prop")
        price = _f(item.get("price"))
        if prop is None or price is None or not 0.0 <= price <= 1.0:
            continue
        if prop.entity == "fed_rate":
            key = ("fed_rate", "", prop.period)
        else:
            key = (prop.entity, prop.kind, prop.period)
        group = groups.setdefault(
            key,
            {
                "entity": prop.entity,
                "kind": prop.kind,
                "period": prop.period,
                "rows": [],
            },
        )
        group["rows"].append((prop, price))

    out: list[dict[str, Any]] = []
    for group in groups.values():
        rows = group["rows"]
        total = sum(price for _, price in rows)
        if total <= 0:
            continue
        if group["entity"] == "fed_rate":
            numerator = sum(
                _FED_SIGN.get(str(prop.action), 0.0) * float(prop.value) * price
                for prop, price in rows
            )
        else:
            numerator = sum(_representative(prop) * price for prop, price in rows)
        out.append(
            {
                "entity": group["entity"],
                "kind": group["kind"],
                "period": group["period"],
                "implied": numerator / total,
                "n": len(rows),
                "price_sum": total,
                "degraded": not (SUM_PRICE_MIN <= total <= SUM_PRICE_MAX),
            }
        )
    return out


def _kind_score(kind: str, previous: float | None) -> tuple[int, int]:
    core = kind.startswith("core_")
    base = kind[5:] if core else kind
    want = "yoy" if (previous is not None and abs(previous) >= 1.5) else "mom"
    score = 2 if base == want else 0
    if not core:
        score += 1
    return score, 0


def select_group(
    groups: list[dict[str, Any]],
    event_type: str,
    previous: float | None,
    period: str = "",
) -> dict[str, Any] | None:
    """按事件类型 + 期次选出唯一命题组；期次不匹配直接放弃（禁止混用）。"""
    entity = _EVENT_ENTITY.get(event_type)
    if entity is None:
        return None
    candidates = [g for g in groups if g["entity"] == entity and not g["degraded"]]
    if period:
        candidates = [g for g in candidates if g["period"] == period]
    if not candidates:
        return None
    if event_type == "fomc":
        candidates = [g for g in candidates if g["kind"] == "bps"]
    elif event_type == "nfp":
        candidates = [g for g in candidates if g["kind"] == "wan"]
    if not candidates:
        return None
    if event_type in ("fomc", "nfp"):
        return max(candidates, key=lambda g: g["n"])
    return max(candidates, key=lambda g: (_kind_score(g["kind"], previous), g["n"]))


# ---------------------------------------------------------------- 判定
def _fallback(event_type: str, reason: str) -> dict[str, Any]:
    if event_type in PRE_INFLATION_EVENTS:
        return {"mode": "long", "reason": f"{reason}:inflation_block_long", "source": "fallback"}
    return {"mode": "tighten", "reason": f"{reason}:growth_tighten", "source": "fallback"}


def _default_tol(kind: str, event_type: str) -> float:
    if event_type in ("cpi", "ppi", "pce"):
        return YOY_TOL if kind.endswith("yoy") else MOM_TOL
    if event_type == "nfp":
        return NFP_TOL_WAN
    return MOM_TOL


def decide(
    event_type: str,
    previous: float | None,
    implied: float | None,
    *,
    kind: str = "",
    tol: float | None = None,
) -> dict[str, Any]:
    """市场隐含值 → 方向性 open_block 模式（long=拦多 / short=拦空 / tighten）。"""
    if implied is None or (event_type != "fomc" and previous is None):
        return _fallback(event_type, "no_pm_data")

    if event_type == "fomc":
        limit = FOMC_BPS_TOL if tol is None else tol
        delta = implied
        base = {"implied": round(implied, 4), "benchmark": 0.0, "source": "pm"}
        if delta > limit:
            return {**base, "mode": "long", "reason": "pm_hike_expected"}
        if delta < -limit:
            return {**base, "mode": "short", "reason": "pm_cut_expected"}
        return {**base, "mode": "tighten", "reason": "pm_hold_expected"}

    limit = _default_tol(kind, event_type) if tol is None else tol
    delta = implied - float(previous)
    base = {"implied": round(implied, 4), "benchmark": round(float(previous), 4), "source": "pm"}
    if delta > limit:
        return {**base, "mode": "long", "reason": "pm_above_previous"}
    if delta < -limit:
        return {**base, "mode": "short", "reason": "pm_below_previous"}
    return {**base, "mode": "tighten", "reason": "pm_in_line"}


# ---------------------------------------------------------------- DAL
def resolve_benchmark(release: Any, calendar: Any = None) -> float | None:
    """previous 优先；缺失时用同事件类型最近一次非空 actual（禁止伪造）。"""
    previous = _f(getattr(release, "previous", None))
    if previous is not None:
        return previous
    if calendar is None:
        return None
    try:
        rows = calendar.releases(getattr(release, "release_at", None) or datetime.now(timezone.utc))
    except Exception:  # noqa: BLE001 — 日程不可用按无基准处理
        return None
    release_at = getattr(release, "release_at", None)
    event_type = str(getattr(release, "event_type", "") or "")
    prior = [
        row
        for row in rows
        if str(getattr(row, "event_type", "")) == event_type
        and (release_at is None or getattr(row, "release_at", None) < release_at)
        and _f(getattr(row, "actual", None)) is not None
    ]
    if not prior:
        return None
    prior.sort(key=lambda row: row.release_at)
    return _f(prior[-1].actual)


def _fetch_priced(event_type: str, now: datetime, db_path: Any) -> list[dict[str, Any]]:
    """读 DAL 最新 YES 报价并解析为命题；任何失败返回空（回退分类规则）。"""
    entity = _EVENT_ENTITY.get(event_type)
    if entity is None:
        return []
    try:
        from .pm_dal_source import load_yes_quotes  # noqa: PLC0415 — 延迟导入避免 DAL 依赖
        from .pm_proposition import extract_market_proposition  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return []
    try:
        quotes, _meta = load_yes_quotes(db_path, now=now, ahead_days=60)
    except Exception:  # noqa: BLE001
        return []
    priced: list[dict[str, Any]] = []
    for quote in quotes:
        try:
            props = extract_market_proposition(
                quote.get("question") or "", close_time=quote.get("close_time")
            )
        except Exception:  # noqa: BLE001
            continue
        for prop in props:
            if prop.entity != entity:
                continue
            priced.append({"prop": prop, "price": quote.get("price")})
    return priced


def _nfp_scale(previous: float | None) -> float:
    """mm_events NFP 以千为单位；若 previous 量级像万（<2.5）则不缩放。"""
    if previous is not None and 0 < abs(previous) < 2.5:
        return 1.0
    return 10.0


# ---------------------------------------------------------------- Provider
def make_pm_pre_event_provider(
    *,
    mode: str = "shadow",
    allow_enforce: bool = False,
    db_path: Any = None,
    calendar: Any = None,
    pricing_fetcher: Callable[[str, datetime], list[dict[str, Any]]] | None = None,
) -> Callable[[Any, str, datetime], dict[str, Any]]:
    """构造 ``provider(release, phase, now) -> dict``；mode=off 时直接返回空计划。"""
    effective = mode if mode in _VALID_MODES else "off"
    gate_blocked = effective == "enforce" and not bool(allow_enforce)

    def provider(release: Any, phase: str, now: datetime) -> dict[str, Any]:
        event_type = str(getattr(release, "event_type", "") or "").lower()
        previous = resolve_benchmark(release, calendar)
        period = period_from_release(release)
        if pricing_fetcher is not None:
            try:
                priced = pricing_fetcher(event_type, now)
            except Exception:  # noqa: BLE001
                priced = []
        else:
            priced = _fetch_priced(event_type, now, db_path)

        group = select_group(aggregate_groups(priced), event_type, previous, period)
        implied = _f(group.get("implied")) if group else None
        kind = str(group.get("kind") or "") if group else ""
        n_markets = int(group.get("n") or 0) if group else 0

        decision = decide(event_type, previous, implied)
        if event_type == "nfp" and implied is not None:
            scale = _nfp_scale(previous)
            implied = implied * scale
            limit = NFP_TOL_K if scale == 10.0 else NFP_TOL_WAN
            decision = decide(event_type, previous, implied, kind=kind, tol=limit)

        mode_out = str(decision.get("mode") or "tighten")
        apply = (
            effective == "enforce" and not gate_blocked and mode_out in ("long", "short", "both")
        )
        return {
            "state": effective,
            "gate_blocked": gate_blocked,
            "available": implied is not None,
            "degraded": implied is None and event_type in _EVENT_ENTITY,
            "mode": mode_out,
            "apply": apply,
            "reason": str(decision.get("reason") or ""),
            "source": str(decision.get("source") or "fallback"),
            "implied": decision.get("implied"),
            "benchmark": decision.get("benchmark", previous),
            "period": period,
            "n_markets": n_markets,
            "confidence": 0.6 if n_markets >= 3 else 0.5,
            "phase": phase,
        }

    if effective == "off":

        def _off(release: Any, phase: str, now: datetime) -> dict[str, Any]:
            return {}

        return _off
    return provider
