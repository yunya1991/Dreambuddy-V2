"""运行时 PM overlay provider 工厂（SPEC-29 PM 接入事件风控 v0.1 / 评审 G1）。

把 ``pm_conflict`` 纯计算挂到 ``EventGateRunner`` 的运行时链路上：
  * ``mode`` ∈ {off, shadow, enforce} 控制是否影响决策（off/shadow 只审计）；
  * ``allow_enforce`` 是 **enforce 硬门禁**：False 时即使 mode=enforce 也降为 shadow
    （当前门禁 G-PMV-1/2/3 未过，必须保持 False）；
  * 数据层 ``consensus_fetcher`` 可注入（测试用 fake），默认查 DAL；
  * 全程 FAIL-OPEN：缺 PM / 缺方向 / fetcher 异常 / 无 DAL 表 → hint none，不拦截。

默认 DAL fetcher 在本地无 ``pm_*`` 表时返回 None（写 insufficient 审计），
云端有表时才真算 ``p_mkt``（多场加权共识）——这是预期行为，不是缺陷。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from .pm_overlay import overlay_hint, pm_conflict

__all__ = ["make_pm_overlay_provider"]

_VALID_MODES = ("off", "shadow", "enforce")

# event_type → 命题粗匹配关键词（运行时无精确 period，先按事件类型筛）
_EVENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "cpi": ("cpi", "consumer price", "inflation"),
    "nfp": ("nfp", "nonfarm", "payroll", "jobs"),
    "fomc": ("fomc", "fed", "rate", "hike", "cut"),
    "fed": ("fomc", "fed", "rate", "hike", "cut"),
    "pce": ("pce", "inflation", "price index"),
    "gdp": ("gdp", "growth"),
}


def make_pm_overlay_provider(
    *,
    mode: str = "off",
    allow_enforce: bool = False,
    db_path: str | None = None,
    consensus_fetcher: Callable[[datetime, dict], dict | None] | None = None,
) -> Callable[[datetime, dict], dict]:
    """构造一个 ``provider(moment, macro_component) -> payload``。"""
    effective_mode = mode if mode in _VALID_MODES else "off"
    gate_blocked = effective_mode == "enforce" and not bool(allow_enforce)
    fetcher = consensus_fetcher

    def provider(moment: datetime, macro_component: dict) -> dict[str, Any]:
        comp: dict[str, Any] = {
            "available": False,
            "degraded": True,
            "state": effective_mode,
            "gate_blocked": gate_blocked,
            "reason": "init",
        }

        # 无 macro 方向 → 无 dir_sys 可比 → insufficient
        if not macro_component or not macro_component.get("direction"):
            comp["reason"] = "no_macro_direction"
            return _payload(effective_mode, comp, "none", "no_macro_direction", degraded=True)

        # 取共识数据（可注入；默认 DAL）
        fn = fetcher
        if fn is None:
            fn = _make_dal_fetcher(db_path)
        try:
            data = fn(moment, macro_component)
        except Exception:  # noqa: BLE001 — 数据层故障不得阻断门禁
            data = None

        if not isinstance(data, dict) or data.get("p_mkt") is None:
            comp["reason"] = "no_pm_data"
            return _payload(effective_mode, comp, "none", "no_pm_data", degraded=True)

        # 纯计算：冲突判定
        conflict = pm_conflict(
            data.get("p_mkt"),
            data.get("n_eff"),
            data.get("disp"),
            str(macro_component.get("direction") or ""),
            str(data.get("action") or ""),
            p_cons=data.get("p_cons"),
            quote_age_h=data.get("quote_age_h"),
        )

        # 门控：enforce 被门禁挡 → 实际按 shadow 算 hint（不生效）
        run_mode = "shadow" if gate_blocked else effective_mode
        degraded = conflict["state"] == "insufficient"
        hint = overlay_hint(conflict, mode=run_mode, degraded=degraded)

        comp = {
            "available": True,
            "degraded": degraded,
            "state": effective_mode,
            "gate_blocked": gate_blocked,
            "p_mkt": data.get("p_mkt"),
            "n_eff": data.get("n_eff"),
            "disp": data.get("disp"),
            "action": data.get("action"),
            "conflict": conflict,
        }
        return _payload(effective_mode, comp, hint["mode"], hint["reason"], degraded=degraded)

    return provider


def _payload(state, component, hint_mode, hint_reason, *, degraded):
    return {
        "state": state,
        "component": component,
        "veto_hint": {"mode": hint_mode, "reason": hint_reason},
        "degraded": degraded,
    }


# ── 默认 DAL fetcher（延迟导入，无 DAL 环境也能 import 本模块）──────


def _make_dal_fetcher(db_path):
    def fetcher(moment, macro_component):
        try:
            from .pm_dal_source import pm_tables_available
        except Exception:
            return None
        if not pm_tables_available(db_path):
            return None
        return _fetch_consensus_from_dal(moment, macro_component, db_path)

    return fetcher


def _fetch_consensus_from_dal(moment: datetime, macro_component: dict, db_path):
    """查 DAL：活跃市场 → 抽命题 → 按 event_type 粗匹配 → 取 T−24h 价 → 加权共识。

    任何步骤失败/无匹配 → 返回 None（FAIL-OPEN）。本地无 pm_* 表时上层已拦截。
    """
    try:
        from .pm_consensus_index import weighted_consensus
        from .pm_dal_source import load_active_market_dicts, load_hourly_prices
        from .pm_proposition import extract_market_proposition
    except Exception:
        return None

    event_type = str(macro_component.get("event_type") or "").lower()
    keywords = _EVENT_KEYWORDS.get(event_type)
    if not keywords:
        keywords = (event_type,) if event_type else ()

    groups: dict[tuple, dict] = {}
    for venue in ("polymarket", "kalshi"):
        try:
            markets, _meta = load_active_market_dicts(db_path, venue=venue, now=moment)
        except Exception:
            continue
        for mk in markets.values() if isinstance(markets, dict) else ():
            question = str(mk.get("question") or mk.get("title") or "")
            prop = None
            try:
                prop = extract_market_proposition(question, mk.get("end_date"))
            except Exception:
                prop = None
            if prop is None:
                continue
            haystack = (question + " " + (prop.entity or "") + " " + (prop.kind or "")).lower()
            if keywords and not any(k in haystack for k in keywords):
                continue
            market_uid = mk.get("market_uid") or mk.get("id")
            if not market_uid:
                continue
            try:
                hourly, _m = load_hourly_prices(
                    db_path,
                    market_uid=str(market_uid),
                    close_ts=moment,
                    venue=venue,
                    lookback_days=2,
                )
            except Exception:
                hourly = {}
            if not hourly:
                continue
            cutoff_hour = int(moment.timestamp()) // 3600 - 24
            past = {h: p for h, p in hourly.items() if h <= cutoff_hour}
            if not past:
                continue
            price = past[max(past)]
            if not (0.0 < price < 1.0):
                continue
            size = float(mk.get("volume") or mk.get("open_interest") or 0.0) or 0.0
            key = prop.key()
            g = groups.setdefault(key, {"prices": [], "sizes": [], "action": prop.action})
            g["prices"].append(price)
            g["sizes"].append(size)

    best = None
    for g in groups.values():
        try:
            res = weighted_consensus(g["prices"], g["sizes"])
        except Exception:
            continue
        if not isinstance(res, dict) or res.get("degraded"):
            continue
        if best is None or (res.get("n_eff") or 0) > (best[1].get("n_eff") or 0):
            best = (g, res)
    if best is None:
        return None
    g, res = best
    return {
        "p_mkt": res.get("p_mkt"),
        "n_eff": res.get("n_eff"),
        "disp": res.get("disp"),
        "action": g.get("action"),
        "quote_age_h": 24.0,
    }
