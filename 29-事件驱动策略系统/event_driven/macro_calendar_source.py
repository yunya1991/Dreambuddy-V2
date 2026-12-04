"""macro_calendar_source — 从 19 DAL ``mm_events`` 读取宏观事件日程（含未来公布时刻）。

SPEC: docs/SPEC-29宏观事件链路打通与三阶段验证-v0.1.md §4.1 A1
数据源：18 ``collect_calendar``（BLS/Fed 官方）→ ``calendar_schedule.jsonl``
       → 19 ``sync_events_to_dal.py`` → ``mm_events``（即前端「经济日历」同一份数据）。

纪律：
    * 只读（sqlite ``mode=ro``），29 不写 DAL；
    * **不编造 consensus**：日历条目无预期值时 ``expected=None``，由推理链转入低置信；
    * FAIL-OPEN：DB 缺失/表不存在/解析失败 → 空日程 + ``degraded=True``，不抛异常。
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

__all__ = [
    "MacroRelease",
    "MacroCalendarSource",
    "canonical_release_type",
    "hours_to_release",
    "default_dal_db_path",
]

# 日程 → canonical 事件类型（读取侧归一，兼容 BLS 采集器的 PPI 旧标法）
_TYPE_ALIASES = {
    "cpi": "cpi",
    "nfp": "nfp",
    "ppi": "ppi",
    "fomc": "fomc",
    "pce": "pce",
    "gdp": "gdp",
    "ism": "ism",
    "retail": "retail_sales",
    "claims": "jobless_claims",
    # 官方日历/派生日历新事件（无 consensus 体系，事后由注入字段驱动）
    "boj": "boj",
    "ecb": "ecb",
    "auction": "auction",
}
_SUBTYPE_ALIASES = {
    "cpi": "cpi",
    "employment_situation": "nfp",
    "nfp": "nfp",
    "ppi": "ppi",
    "fomc": "fomc",
    "pce": "pce",
    "core_pce": "pce",
}
_TITLE_KEYWORDS = (
    ("consumer price index", "cpi"),
    ("employment situation", "nfp"),
    ("nonfarm", "nfp"),
    ("producer price index", "ppi"),
    ("fomc", "fomc"),
    ("pce", "pce"),
)


def canonical_release_type(event_type: Any, subtype: Any, title: Any) -> str | None:
    """把 mm_events 的 (type, subtype, title) 归一为宏观事件类型；非宏观 → None。"""
    raw_type = str(event_type or "").strip().lower()
    raw_sub = str(subtype or "").strip().lower()
    if raw_type in _TYPE_ALIASES:
        return _TYPE_ALIASES[raw_type]
    if raw_sub in _SUBTYPE_ALIASES:
        return _SUBTYPE_ALIASES[raw_sub]
    text = str(title or "").strip().lower()
    for keyword, canonical in _TITLE_KEYWORDS:
        if keyword in text:
            return canonical
    return None


def _parse_ts(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def hours_to_release(release_at: datetime | None, now: datetime) -> float | None:
    if release_at is None:
        return None
    return (release_at - now).total_seconds() / 3600.0


@dataclass(frozen=True)
class MacroRelease:
    event_id: str
    event_type: str
    subtype: str
    release_at: datetime
    title: str = ""
    source: str = ""
    expected: float | None = None  # consensus；缺失即 None，禁止用 previous 冒充
    previous: float | None = None
    actual: float | None = None  # 公布值；仅发布后由 19 sync 回写（H8：事前不得消费）

    def hours_to(self, now: datetime) -> float | None:
        return hours_to_release(self.release_at, now)


def default_dal_db_path() -> Path:
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root / "19-数据访问层" / "data" / "dreambuddy_core.db"


class MacroCalendarSource:
    """宏观日程只读源。默认读 19 DAL；测试可注入 ``provider``。"""

    def __init__(
        self,
        provider: Callable[[], Iterable[Mapping[str, Any]]] | None = None,
        *,
        db_path: str | Path | None = None,
        back_days: int = 60,
    ) -> None:
        self._provider = provider
        self.db_path = (
            Path(db_path)
            if db_path
            else Path(os.environ.get("MACRO_CALENDAR_DB", "") or default_dal_db_path())
        )
        self.back_days = int(back_days)
        self.degraded = False
        self.degraded_reason = ""

    # ---------------------------------------------------------- 读取
    def _rows(self, now: datetime, ahead_days: int) -> list[Mapping[str, Any]]:
        if self._provider is not None:
            try:
                return list(self._provider() or [])
            except Exception as exc:  # noqa: BLE001 — FAIL-OPEN
                self.degraded = True
                self.degraded_reason = f"provider_error: {type(exc).__name__}"
                return []
        if not self.db_path.is_file():
            self.degraded = True
            self.degraded_reason = "dal_db_missing"
            return []
        lo = int((now - timedelta(days=self.back_days)).timestamp())
        hi = int((now + timedelta(days=ahead_days)).timestamp())
        try:
            uri = f"file:{self.db_path.as_posix()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
            try:
                base_sql = (
                    "SELECT event_id, event_time, event_type, subtype, source, title{extra} "
                    "FROM mm_events WHERE event_time BETWEEN ? AND ? ORDER BY event_time"
                )
                # 逐级回退：新库(actual) → 旧库(expected/previous) → 更旧库(无列)
                rows = []
                fallbacks = (
                    (", expected, previous, actual", 0),
                    (", expected, previous", 1),
                    ("", 3),
                )
                for extra, padding in fallbacks:
                    try:
                        cursor = conn.execute(base_sql.format(extra=extra), (lo, hi))
                        rows = [tuple(row) + (None,) * padding for row in cursor.fetchall()]
                        break
                    except sqlite3.Error:
                        continue
                return [
                    {
                        "event_id": row[0],
                        "event_time": row[1],
                        "event_type": row[2],
                        "subtype": row[3],
                        "source": row[4],
                        "title": row[5],
                        "expected": row[6],
                        "previous": row[7],
                        "actual": row[8],
                    }
                    for row in rows
                ]
            finally:
                conn.close()
        except sqlite3.Error as exc:
            self.degraded = True
            self.degraded_reason = f"dal_query_error: {exc}"
            return []

    def releases(self, now: datetime, *, ahead_days: int = 30) -> list[MacroRelease]:
        """窗口内全部可识别宏观日程（含历史，供事后 repricing 判定）。"""
        self.degraded = False
        self.degraded_reason = ""
        lo = now - timedelta(days=self.back_days)
        hi = now + timedelta(days=ahead_days)
        result: list[MacroRelease] = []
        for row in self._rows(now, ahead_days):
            if not isinstance(row, Mapping):
                continue
            release_at = _parse_ts(row.get("event_time") or row.get("release_at"))
            if release_at is None or not (lo <= release_at <= hi):
                continue
            canonical = canonical_release_type(
                row.get("event_type") or row.get("type"),
                row.get("subtype"),
                row.get("title"),
            )
            if canonical is None:
                continue
            result.append(
                MacroRelease(
                    event_id=str(row.get("event_id") or f"{canonical}:{release_at.isoformat()}"),
                    event_type=canonical,
                    subtype=str(row.get("subtype") or ""),
                    release_at=release_at,
                    title=str(row.get("title") or ""),
                    source=str(row.get("source") or ""),
                    expected=_as_float(row.get("expected")),
                    previous=_as_float(row.get("previous")),
                    actual=_as_float(row.get("actual")),
                )
            )
        result.sort(key=lambda item: item.release_at)
        return result

    def upcoming(self, now: datetime, *, ahead_days: int = 30) -> list[MacroRelease]:
        return [r for r in self.releases(now, ahead_days=ahead_days) if r.release_at > now]

    def next_release(
        self, event_type: str, now: datetime, *, ahead_days: int = 30
    ) -> MacroRelease | None:
        for item in self.upcoming(now, ahead_days=ahead_days):
            if item.event_type == event_type:
                return item
        return None

    def latest_release(self, event_type: str, now: datetime) -> MacroRelease | None:
        past = [
            r
            for r in self.releases(now, ahead_days=0)
            if r.event_type == event_type and r.release_at <= now
        ]
        return past[-1] if past else None


def _as_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None
