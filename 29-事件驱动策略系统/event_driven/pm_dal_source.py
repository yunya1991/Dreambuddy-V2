"""29 域读取 18 域已采集的预测市场数据（19 DAL ``pm_*``）。

背景：18 域已把 Polymarket/Kalshi 的目录、快照、报价、K 线、结算写入
19 DAL（``pm_market_versions`` / ``pm_market_snapshots`` / ``pm_outcomes`` /
``pm_outcome_quotes`` / ``pm_candles``）。29 不再自己维护一套市场缓存，
优先读 DAL；DAL 不可用（如本地只读快照无 ``pm_*`` 表）时由调用方回退 gamma。

纪律：
    * 只读；不写 DAL、不写 18；
    * PIT：``MarketViewQuery(as_of=...)`` 由 DAL 按 ``available_at <= as_of`` 截断，
      禁止用当前快照回填更早事件；
    * 所有字段缺失返回 None/空，不伪造。
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

# 与 dal_features._default_repo 同口径：29 从自身目录运行时，把 19-DAL 根目录
# 加入 sys.path，否则云端 venv 未安装 dreambuddy_dal 会 ModuleNotFoundError，
# 导致 PM 事前兜底永远 no_pm_data（2026-12-07 云端实测）。
_DAL_ROOT = Path(__file__).resolve().parents[2] / "19-数据访问层"
if _DAL_ROOT.is_dir() and str(_DAL_ROOT) not in sys.path:
    sys.path.insert(0, str(_DAL_ROOT))

__all__ = [
    "default_dal_db_path",
    "pm_tables_available",
    "get_repo",
    "load_active_market_dicts",
    "load_yes_quotes",
    "load_snapshot_fields",
    "load_hourly_prices",
    "select_size_from_fields",
]

_PM_TABLES = ("pm_markets", "pm_market_versions", "pm_outcomes", "pm_market_snapshots")
SIZE_PRIORITY = (
    ("volume_24h", "volume24hr"),
    ("open_interest", "openInterest"),
    ("volume_total", "volumeNum"),
    ("volume_total", "volume"),
    ("liquidity", "liquidityNum"),
    ("liquidity", "liquidity"),
)


def default_dal_db_path() -> Path:
    return Path(__file__).resolve().parents[2] / "19-数据访问层/data/dreambuddy_core.db"


def _as_path(db_path: str | Path | None) -> Path:
    return Path(db_path) if db_path else default_dal_db_path()


def pm_tables_available(db_path: str | Path | None = None) -> bool:
    """只读探测 ``pm_*`` 表是否存在；不存在返回 False，不建表。"""
    path = _as_path(db_path)
    if not path.is_file():
        return False
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'pm_%'"
                )
            }
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return all(name in names for name in _PM_TABLES)


def get_repo(db_path: str | Path | None = None):
    """延迟导入 DAL repo，避免 29 在无 DAL 环境启动即失败。"""
    from dreambuddy_dal import get_prediction_market_repo

    return get_prediction_market_repo(db_path=str(_as_path(db_path)))


def _num(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _iso(value: datetime | None) -> str:
    return value.isoformat() if value else ""


def load_active_market_dicts(
    db_path: str | Path | None = None,
    *,
    now: datetime,
    ahead_days: int = 90,
    venue: str = "polymarket",
    repo=None,
) -> tuple[list[dict], dict]:
    """读 DAL 未到期市场，转成 P1 兼容的 gamma-like 市场对象。

    返回 ``(markets, meta)``；DAL 不可用时 ``markets=[]`` 且 meta 说明原因，
    由调用方决定是否回退 gamma。
    """
    if repo is None and not pm_tables_available(db_path):
        return [], {"available": False, "reason": "pm_tables_missing"}
    try:
        repo = repo or get_repo(db_path)
        from dreambuddy_dal.models.prediction_market import MarketViewQuery

        query = MarketViewQuery(
            as_of=now,
            venues=(venue,),
            close_after=now,
            close_before=now + timedelta(days=ahead_days),
        )
        views = list(repo.load_market_view(query).items)
    except Exception as exc:  # DAL 不可用/查询失败：显式降级，不伪造
        return [], {"available": False, "reason": f"dal_error:{type(exc).__name__}:{exc}"}

    markets = [
        {
            "id": view.source_market_id,
            "question": view.question,
            "groupItemTitle": "",
            "endDate": _iso(view.close_time),
            "closed": False,
            "events": [{"title": view.event_title}] if view.event_title else [],
        }
        for view in views
        if view.close_time is not None
    ]
    return markets, {"available": True, "views": len(views), "markets": len(markets)}


def load_yes_quotes(
    db_path: str | Path | None = None,
    *,
    now: datetime,
    ahead_days: int = 60,
    venues: tuple[str, ...] = ("polymarket", "kalshi"),
    repo=None,
) -> tuple[list[dict], dict]:
    """读未到期市场的 YES 最新报价（PIT：``as_of=now``）。

    返回 ``([{market_uid, question, event_title, close_time, price, source_ts}], meta)``。
    价格优先 mid，其次 last，最后 bid/ask 中值；缺失/非法 → 跳过（不伪造）。
    """
    if repo is None and not pm_tables_available(db_path):
        return [], {"available": False, "reason": "pm_tables_missing"}
    try:
        repo = repo or get_repo(db_path)
        from dreambuddy_dal.models.prediction_market import MarketViewQuery, QuoteQuery

        views = list(
            repo.load_market_view(
                MarketViewQuery(
                    as_of=now,
                    venues=tuple(venues),
                    close_after=now,
                    close_before=now + timedelta(days=ahead_days),
                )
            ).items
        )
        outcomes = {}
        for view in views:
            outcome = _yes_outcome(view)
            if outcome is not None:
                outcomes[view.market_uid] = (view, outcome)
        if not outcomes:
            return [], {"available": True, "views": len(views), "quotes": 0}
        quotes = repo.load_outcome_quotes(
            QuoteQuery(
                outcome_uids=tuple(item[1].outcome_uid for item in outcomes.values()), as_of=now
            )
        )
    except Exception as exc:  # DAL 不可用/查询失败：显式降级，不伪造
        return [], {"available": False, "reason": f"dal_error:{type(exc).__name__}:{exc}"}

    quote_by_outcome = {quote.outcome_uid: quote for quote in quotes}
    out: list[dict] = []
    for market_uid, (view, outcome) in outcomes.items():
        quote = quote_by_outcome.get(outcome.outcome_uid)
        if quote is None:
            continue
        price = _num(quote.mid)
        if price is None:
            price = _num(quote.last)
        if price is None:
            bid, ask = _num(quote.bid), _num(quote.ask)
            if bid is not None and ask is not None:
                price = (bid + ask) / 2.0
        if price is None or not 0.0 <= price <= 1.0:
            continue
        out.append(
            {
                "market_uid": market_uid,
                "question": view.question,
                "event_title": view.event_title,
                "close_time": view.close_time,
                "price": price,
                "source_ts": _iso(quote.source_ts),
                "available_at": _iso(quote.available_at),
            }
        )
    return out, {"available": True, "views": len(views), "quotes": len(out)}


def snapshot_size_fields(snapshot) -> dict:
    """DAL ``MarketSnapshot`` → 与 gamma 同名的规模字段，交给 select_size 选优先级。"""
    return {
        "volume24hr": _num(snapshot.volume_24h),
        "openInterest": _num(snapshot.open_interest),
        "volumeNum": _num(snapshot.volume_total),
        "liquidity": _num(snapshot.liquidity),
    }


def select_size_from_fields(fields: dict) -> dict | None:
    """按预注册优先级选规模：24h 量 > 未平仓 > 总成交量 > 流动性。"""
    for source, field in SIZE_PRIORITY:
        value = _num(fields.get(field))
        if value is not None and value > 0:
            return {"size": value, "source": source}
    return None


def load_snapshot_fields(
    db_path: str | Path | None = None,
    *,
    uids: list[str],
    as_of: datetime,
    venue: str = "polymarket",
    repo=None,
) -> tuple[dict[str, dict], dict]:
    """按 ``as_of`` 取每个 market_uid 的 PIT 快照规模字段。

    返回 ``({uid: {"fields": {...}, "status": ..., "source_ts": ...}}, meta)``。
    """
    if repo is None and not pm_tables_available(db_path):
        return {}, {"available": False, "reason": "pm_tables_missing"}
    if not uids:
        return {}, {"available": True, "views": 0, "with_snapshot": 0}
    try:
        repo = repo or get_repo(db_path)
        from dreambuddy_dal.models.prediction_market import MarketViewQuery

        query = MarketViewQuery(
            as_of=as_of,
            venues=(venue,),
            market_uids=tuple(uids),
        )
        views = list(repo.load_market_view(query).items)
    except Exception as exc:
        return {}, {"available": False, "reason": f"dal_error:{type(exc).__name__}:{exc}"}

    out: dict[str, dict] = {}
    for view in views:
        snapshot = view.snapshot
        if snapshot is None:
            continue
        out[view.market_uid] = {
            "fields": snapshot_size_fields(snapshot),
            "status": snapshot.status,
            "is_tradeable": snapshot.is_tradeable,
            "source_ts": _iso(snapshot.source_ts),
            "available_at": _iso(snapshot.available_at),
        }
    return out, {"available": True, "views": len(views), "with_snapshot": len(out)}


def _yes_outcome(view) -> Any:
    for outcome in view.outcomes or ():
        if str(outcome.label or "").strip().lower() in {"yes", "true"}:
            return outcome
    outcomes = tuple(view.outcomes or ())
    return outcomes[0] if outcomes else None


def load_hourly_prices(
    db_path: str | Path | None = None,
    *,
    market_uid: str,
    close_ts: datetime,
    lookback_days: int = 30,
    venue: str = "polymarket",
    repo=None,
) -> tuple[dict[int, float], dict]:
    """读 DAL 1h 历史价（PIT：``as_of=close_ts``），返回 ``{hour_epoch: price}``。"""
    if repo is None and not pm_tables_available(db_path):
        return {}, {"available": False, "reason": "pm_tables_missing"}
    try:
        repo = repo or get_repo(db_path)
        from dreambuddy_dal.models.prediction_market import (
            MarketViewQuery,
            OutcomeHistoryQuery,
        )

        views = list(
            repo.load_market_view(
                MarketViewQuery(as_of=close_ts, venues=(venue,), market_uids=(market_uid,))
            ).items
        )
        if not views:
            return {}, {"available": True, "reason": "market_not_found"}
        outcome = _yes_outcome(views[0])
        if outcome is None:
            return {}, {"available": True, "reason": "yes_outcome_missing"}
        points = repo.load_outcome_history(
            OutcomeHistoryQuery(
                outcome_uid=outcome.outcome_uid,
                start=close_ts - timedelta(days=lookback_days),
                end=close_ts,
                as_of=close_ts,
                interval="1h",
            )
        )
    except Exception as exc:
        return {}, {"available": False, "reason": f"dal_error:{type(exc).__name__}:{exc}"}

    hourly: dict[int, float] = {}
    for point in points:
        price = _num(point.mid if point.mid is not None else point.close)
        if price is None or price <= 0:
            continue
        hourly[int(point.source_ts.timestamp()) // 3600] = price
    return hourly, {"available": True, "points": len(points), "hours": len(hourly)}
