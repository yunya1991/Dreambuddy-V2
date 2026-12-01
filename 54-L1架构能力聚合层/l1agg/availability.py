# -*- coding: utf-8 -*-
"""SPEC-54e §4.4：可用性门控（纯函数，禁止 I/O）。

门控只读调用方注入的**轻量元数据**（文件 fresh 时间、注册表存在性、min_n 校验结果），
绝不在此模块读时钟/文件/数据库/网络。时间与事实全部由执行器注入，
从而保证同一事实 + 同一 `now_ts` → 同一判定（字节级可复现，服务 G4）。

口径（与 SPEC §4.4 一一对应）：
  news        24h 内 ready / 36h 内 stale / 更久或空则 missing
  correlation 注册表存在且 status∈{stable,candidate} → ready；eval_at 超期 → stale
  price/compare/persistence  leader 可解析（resolved）且 min_n 达标 → ready
  series      相关性 Top1 指标可解析（resolved）→ ready
  fundamental/event  DAL 最新观测在 stale_days 内 → ready；否则 missing

FAIL-OPEN 纪律：任何异常/缺字段 → 该维度 missing（少推荐，不报错）。
"""

from __future__ import annotations

from typing import Any, Dict, Mapping

HOUR = 3600
DAY = 24 * HOUR

NEWS_READY_MAX = 24 * HOUR
NEWS_STALE_MAX = 36 * HOUR

# 深度文章（实体级）：30d 内 ready、30–90d stale、其余 missing
DEEP_ARTICLE_READY_MAX = 30 * DAY
DEEP_ARTICLE_STALE_MAX = 90 * DAY

# 输出固定包含 10 个维度（顺序与 suggest.py 维度定义一致）
DIMENSIONS = (
    "price",
    "compare",
    "correlation",
    "persistence",
    "news",
    "fundamental",
    "event",
    "series",
    "deep_article",
    "prediction_market",
)

_CORRELATION_OK_STATUS = {"stable", "candidate"}
_LEADER_DIMS = ("price", "compare", "persistence")


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _news(state: Mapping[str, Any], now_ts: float) -> str:
    if not state.get("non_empty"):
        return "missing"
    mtime = _as_float(state.get("mtime_ts"))
    if mtime is None:
        return "missing"
    age = now_ts - mtime
    if age <= NEWS_READY_MAX:
        return "ready"
    if age <= NEWS_STALE_MAX:
        return "stale"
    return "missing"


def _correlation(state: Mapping[str, Any], now_ts: float, stale_days: int) -> str:
    if not state.get("exists"):
        return "missing"
    status = state.get("status")
    if status is not None and str(status) not in _CORRELATION_OK_STATUS:
        return "missing"
    eval_at = _as_float(state.get("eval_at"))
    if eval_at is not None and now_ts - eval_at > stale_days * DAY:
        return "stale"
    return "ready"


def _resolved(state: Mapping[str, Any]) -> str:
    if not state.get("resolved"):
        return "missing"
    if state.get("min_n_ok") is False:
        return "missing"
    return "ready"


def _observed(state: Mapping[str, Any], now_ts: float, stale_days: int) -> str:
    mtime = _as_float(state.get("mtime_ts"))
    if mtime is None:
        return "missing"
    if now_ts - mtime > stale_days * DAY:
        return "missing"
    return "ready"


def _deep_article(state: Mapping[str, Any], now_ts: float) -> str:
    """实体级深度文章可用性：30d 内 ready、30–90d stale、其余 missing。

    只认注入事实 `has_recent_article`，不按文件 mtime 或 sector 外推；
    `degraded=True`（主库缺失/解析失败）一律 missing，避免「推荐了答不出」。
    """
    if state.get("degraded"):
        return "missing"
    if state.get("has_recent_article"):
        return "ready"
    newest = _as_float(state.get("newest_ts"))
    if newest is None:
        return "missing"
    if now_ts - newest <= DEEP_ARTICLE_STALE_MAX:
        return "stale"
    return "missing"


def _wilson_conf_ok(state: Mapping[str, Any]) -> bool:
    """AC17：低样本 ready 降级为 stale。

    `avail_conf = wilson_lower_bound(observations, expected)`，只作降级判据、
    不乘进名次分；未注入样本量时不降级（保持 ready）。
    """
    obs = _as_float(state.get("observations"))
    exp = _as_float(state.get("expected"))
    if obs is None or exp is None or exp <= 0:
        return True
    from .mers import wilson_lower_bound  # 懒加载：避免无样本量场景引入重依赖

    conf = wilson_lower_bound(int(obs), int(exp))
    return conf is None or conf >= 0.5


def evaluate(
    facts: Mapping[str, Mapping[str, object]],
    *,
    now_ts: int,
    stale_days: int = 7,
) -> Dict[str, str]:
    """把注入事实映射为 dimension → ready|stale|missing。纯函数，无 I/O。"""
    out: Dict[str, str] = dict.fromkeys(DIMENSIONS, "missing")
    now = _as_float(now_ts)
    if now is None:
        return out

    for dim in DIMENSIONS:
        raw = facts.get(dim) if isinstance(facts, Mapping) else None
        if not isinstance(raw, Mapping):
            continue
        state: Mapping[str, Any] = raw
        try:
            if dim == "news":
                out[dim] = _news(state, now)
            elif dim == "correlation":
                out[dim] = _correlation(state, now, stale_days)
            elif dim in _LEADER_DIMS or dim == "series":
                out[dim] = _resolved(state)
            elif dim in {"fundamental", "event"}:
                out[dim] = _observed(state, now, stale_days)
            elif dim == "deep_article":
                out[dim] = _deep_article(state, now)
            elif dim == "prediction_market":
                if not state.get("non_empty"):
                    out[dim] = "missing"
                else:
                    out[dim] = "stale" if state.get("degraded") else "ready"
            # AC17：Wilson 低样本只做 stale 降级，不参与名次分
            if out[dim] == "ready" and not _wilson_conf_ok(state):
                out[dim] = "stale"
        except Exception:
            out[dim] = "missing"
    return out
