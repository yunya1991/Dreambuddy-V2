#!/usr/bin/env python3
"""backfill_event_results — 29 历史案例库 M0：事件结果（actual）本地影子回填。

P0 范围（2026-12-07 用户确认）：
    * 事件：cpi / nfp / fomc；
    * consensus：actual-only；CPI/NFP 标 ``consensus_missing``，FOMC 预留 PM 隐含概率位
      （拿不到即 ``pm_missing``）；
    * 不写 18/19 生产表，只产出 ``runtime/event_results_backfill.jsonl``。

口径：
    * CPI actual = 发布月前一月的 CPI-U NSA 同比（%），BLS ``CUUR0000SA0``，FRED ``CPIAUCSL`` 兜底；
    * NFP actual = 发布月前一月的非农就业月增（千人），BLS ``CES0000000001``，FRED ``PAYEMS`` 兜底；
    * FOMC actual = 决议后目标区间上限（%），美联储官网 openmarket 表（权威），FRED ``DFEDTARU`` 兜底；
    * ``reference_period`` 优先解析 ``mm_events.title`` 的 ``for <Month Year>``，缺失按发布月减 1；
    * ``available_at`` = 发布时刻（``mm_events.event_time``），``surprise`` 恒为 null（无 consensus）；
    * 幂等：按 ``event_id`` 合并，新结果不得用 missing 覆盖已有 ok；缺失不伪造。
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

try:  # 事件发布日按美东日期对齐（CPI/NFP 8:30 ET，FOMC 14:00 ET）
    from zoneinfo import ZoneInfo

    EASTERN = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - 极旧 Python 兜底
    EASTERN = timezone(timedelta(hours=-5), "ET")

BASE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE_DIR.parent
DEFAULT_DB = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_OUT = BASE_DIR / "runtime" / "event_results_backfill.jsonl"
DEFAULT_CACHE = BASE_DIR / "runtime" / "cache"
SCHEMA_VERSION = "1.0"
P0_TYPES: tuple[str, ...] = ("cpi", "nfp", "fomc")

try:  # 只读宏观证据加载（consensus / fedwatch），来自 19 mm_metrics
    from event_driven import macro_evidence
except ImportError:  # pragma: no cover - 脚本直跑时父目录未入 path
    sys.path.insert(0, str(BASE_DIR))
    from event_driven import macro_evidence

BLS_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/{series}?startyear={y0}&endyear={y1}"
BLS_SERIES = {"cpi": "CUUR0000SA0", "nfp": "CES0000000001"}
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start}&coed={end}"
FRED_SERIES = {"cpi": "CPIAUCSL", "nfp": "PAYEMS"}
FED_HISTORY_URL = "https://www.federalreserve.gov/monetarypolicy/openmarket.htm"

_MONTHS = {
    name.lower(): idx
    for idx, name in enumerate(
        (
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ),
        start=1,
    )
}
_TITLE_PERIOD_RE = re.compile(r"\bfor\s+([A-Za-z]+)\s+(\d{4})\b")
_MONTH_DAY_RE = re.compile(r"^([A-Za-z]+)\s+(\d{1,2})\b")  # 容忍脚注 "*"、"†" 等尾缀

Fetcher = Callable[[str], str]


# --------------------------------------------------------------------------- 基础工具
def _parse_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def reference_period(title: Any, release_at: datetime) -> tuple[int, int]:
    """发布标题里的参考期（"for November 2026"）；缺失按发布月减 1。"""
    match = _TITLE_PERIOD_RE.search(str(title or ""))
    if match:
        month = _MONTHS.get(match.group(1).lower())
        if month:
            return int(match.group(2)), month
    local = release_at.astimezone(EASTERN)
    return shift_month(local.year, local.month, -1)


def default_fetcher(url: str) -> str:
    """带重试的只读 HTTP 文本抓取（项目 curl/libcurl 在 sandbox 内不可用，统一走 urllib）。"""
    last: Exception | None = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0 (dreambuddy-29 backfill)"}
            )
            with urllib.request.urlopen(request, timeout=45) as response:
                return response.read().decode("utf-8", "ignore")
        except Exception as exc:  # noqa: BLE001 - 统一重试
            last = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"fetch_failed:{url}:{type(last).__name__}")


def _cached_text(url: str, cache_path: Path | None, fetcher: Fetcher) -> str:
    if cache_path is not None and cache_path.is_file():
        return cache_path.read_text(encoding="utf-8")
    text = fetcher(url)
    if cache_path is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(text, encoding="utf-8")
    return text


# --------------------------------------------------------------------------- 事件日历
def load_dal_events(
    db_path: str | Path | None = None,
    *,
    event_types: Iterable[str] = P0_TYPES,
    start: str = "2015-01-01T00:00:00+00:00",
    as_of: datetime | None = None,
) -> list[dict[str, Any]]:
    """只读读取 19 DAL ``mm_events`` 中 P0 事件（仅已发布，``event_time <= as_of``）。"""
    path = Path(db_path or DEFAULT_DB)
    if not path.is_file():
        raise FileNotFoundError(f"dal_db_missing: {path}")
    types = tuple(event_types)
    lo = int(_parse_dt(start).timestamp())  # type: ignore[union-attr]
    hi = int((as_of or datetime.now(timezone.utc)).timestamp())
    placeholders = ",".join("?" for _ in types)
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        sql = (
            "SELECT event_id, event_time, event_type, subtype, title, source, expected, actual "
            f"FROM mm_events WHERE event_type IN ({placeholders}) "
            "AND event_time BETWEEN ? AND ? ORDER BY event_time"
        )
        rows = conn.execute(sql, (*types, lo, hi)).fetchall()
    finally:
        conn.close()
    events: list[dict[str, Any]] = []
    for event_id, event_time, event_type, subtype, title, source, expected, actual in rows:
        release_at = datetime.fromtimestamp(int(event_time), tz=timezone.utc)
        events.append(
            {
                "event_id": str(event_id),
                "event_time": int(event_time),
                "event_type": str(event_type),
                "subtype": str(subtype or ""),
                "title": str(title or ""),
                "source": str(source or ""),
                "expected": _as_float(expected),
                "actual": _as_float(actual),
                "release_at": release_at,
            }
        )
    return events


def _as_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- BLS / FRED
def _year_windows(start_year: int, end_year: int, span: int = 10) -> list[tuple[int, int]]:
    windows: list[tuple[int, int]] = []
    lo = start_year
    while lo <= end_year:
        hi = min(lo + span - 1, end_year)
        windows.append((lo, hi))
        lo = hi + 1
    return windows


def fetch_bls_monthly(
    series_id: str,
    start_year: int,
    end_year: int,
    *,
    fetcher: Fetcher | None = None,
    cache_dir: str | Path | None = None,
) -> dict[tuple[int, int], float]:
    """BLS v2 单序列月度值，按 10 年窗口分段抓取（API 单次上限）。"""
    fetch = fetcher or default_fetcher
    cache_root = Path(cache_dir) if cache_dir else None
    series: dict[tuple[int, int], float] = {}
    for y0, y1 in _year_windows(start_year, end_year):
        url = BLS_URL.format(series=series_id, y0=y0, y1=y1)
        cache_path = cache_root / f"bls_{series_id}_{y0}_{y1}.json" if cache_root else None
        payload = json.loads(_cached_text(url, cache_path, fetch))
        if payload.get("status") != "REQUEST_SUCCEEDED":
            raise RuntimeError(f"bls_status:{payload.get('status')}:{series_id}:{y0}-{y1}")
        for series_entry in payload.get("Results", {}).get("series", []):
            for item in series_entry.get("data", []):
                period = str(item.get("period") or "")
                if not period.startswith("M") or period == "M13":
                    continue
                value = _as_float(item.get("value"))
                if value is None:
                    continue
                series[(int(item["year"]), int(period[1:]))] = value
    return series


def fetch_fred_monthly(
    series_id: str,
    start: str,
    end: str,
    *,
    fetcher: Fetcher | None = None,
    cache_dir: str | Path | None = None,
) -> dict[tuple[int, int], float]:
    """FRED CSV 月度序列（``observation_date,value``）。"""
    fetch = fetcher or default_fetcher
    url = FRED_URL.format(series=series_id, start=start, end=end)
    cache_root = Path(cache_dir) if cache_dir else None
    cache_path = cache_root / f"fred_{series_id}_{start}_{end}.csv" if cache_root else None
    text = _cached_text(url, cache_path, fetch)
    series: dict[tuple[int, int], float] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("observation_date") or "," not in line:
            continue
        day_text, value_text = line.split(",", 1)
        value = _as_float(value_text)
        if value is None or len(day_text) < 7:
            continue
        series[(int(day_text[:4]), int(day_text[5:7]))] = value
    return series


def cpi_yoy(series: Mapping[tuple[int, int], float], year: int, month: int) -> float | None:
    current = series.get((year, month))
    base = series.get((year - 1, month))
    if current is None or base is None or base == 0:
        return None
    return round((current / base - 1.0) * 100.0, 2)


def cpi_missing_reason(
    series: Mapping[tuple[int, int], float] | None, year: int, month: int
) -> str | None:
    if series is None:
        return "source_unavailable"
    if series.get((year, month)) is None:
        return f"value_missing:{year}-{month:02d}"
    if series.get((year - 1, month)) is None:
        return f"yoy_base_missing:{year - 1}-{month:02d}"
    return None


def nfp_change(series: Mapping[tuple[int, int], float], year: int, month: int) -> float | None:
    previous_year, previous_month = shift_month(year, month, -1)
    current = series.get((year, month))
    previous = series.get((previous_year, previous_month))
    if current is None or previous is None:
        return None
    return round(current - previous, 1)


def nfp_missing_reason(
    series: Mapping[tuple[int, int], float] | None, year: int, month: int
) -> str | None:
    if series is None:
        return "source_unavailable"
    if series.get((year, month)) is None:
        return f"value_missing:{year}-{month:02d}"
    previous_year, previous_month = shift_month(year, month, -1)
    if series.get((previous_year, previous_month)) is None:
        return f"prev_value_missing:{previous_year}-{previous_month:02d}"
    return None


def _load_series(
    kind: str, *, fetcher: Fetcher | None, cache_dir: str | Path | None
) -> tuple[Mapping[tuple[int, int], float] | None, str]:
    """先 BLS，失败回落 FRED；都失败返回 (None, 'unavailable')。"""
    errors: list[str] = []
    try:
        start_year = 2013 if kind == "cpi" else 2014
        return (
            fetch_bls_monthly(
                BLS_SERIES[kind],
                start_year,
                2026,
                fetcher=fetcher,
                cache_dir=cache_dir,
            ),
            f"bls.{BLS_SERIES[kind]}",
        )
    except Exception as exc:  # noqa: BLE001 - FAIL-OPEN，转兜底
        errors.append(f"bls:{type(exc).__name__}")
    try:
        return (
            fetch_fred_monthly(
                FRED_SERIES[kind],
                "2013-01-01",
                "2026-12-31",
                fetcher=fetcher,
                cache_dir=cache_dir,
            ),
            f"fred.{FRED_SERIES[kind]}",
        )
    except Exception as exc:  # noqa: BLE001
        errors.append(f"fred:{type(exc).__name__}")
    return None, "unavailable(" + ",".join(errors) + ")"


# --------------------------------------------------------------------------- FOMC
class _FedTableParser(HTMLParser):
    """解析美联储 openmarket.htm：按年份表格抽取 [日期, 加息bp, 降息bp, 目标区间]。"""

    def __init__(self) -> None:
        super().__init__()
        self.actions: list[dict[str, Any]] = []
        self._year: int | None = None
        self._in_h4 = False
        self._h4 = ""
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "h4":
            self._in_h4 = True
            self._h4 = ""
        elif tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._in_h4:
            self._h4 += data
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "h4":
            text = self._h4.strip()
            self._year = int(text) if text.isdigit() and len(text) == 4 else self._year
            self._in_h4 = False
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self._emit_row()
            self._row = None

    def _emit_row(self) -> None:
        if self._year is None or not self._row or len(self._row) < 4:
            return
        match = _MONTH_DAY_RE.match(self._row[0])
        level = re.search(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", self._row[3])
        if not match or not level:
            return
        month = _MONTHS.get(match.group(1).lower())
        if not month:
            return
        self.actions.append(
            {
                "date": date(self._year, month, int(match.group(2))),
                "increase": _as_float(self._row[1]) or 0.0,
                "decrease": _as_float(self._row[2]) or 0.0,
                "lower": float(level.group(1)),
                "upper": float(level.group(2)),
            }
        )


def parse_fed_policy_actions(html_text: str) -> list[dict[str, Any]]:
    parser = _FedTableParser()
    parser.feed(html_text)
    return sorted(parser.actions, key=lambda item: item["date"])


def fomc_decision(actions: list[dict[str, Any]], on_date: date) -> tuple[float | None, str | None]:
    """返回 (决议后目标上限%, hike/cut/hold)；无历史动作时 (None, None)。

    美联储 openmarket 表按**生效日**列示（决议次日），故用 [on_date, on_date+3]
    窗口匹配本次决议；窗口内无动作即视为 hold，取最近一次生效的水平。
    """
    prior = [item for item in actions if item["date"] <= on_date]
    effective = [item for item in actions if on_date <= item["date"] <= on_date + timedelta(days=3)]
    if effective:
        action = min(effective, key=lambda item: item["date"])
        decision = (
            "hike" if action["increase"] > 0 else ("cut" if action["decrease"] > 0 else "hold")
        )
        return action["upper"], decision
    if not prior:
        return None, None
    return max(prior, key=lambda item: item["date"])["upper"], "hold"


def build_fomc_results(
    events: Iterable[dict[str, Any]],
    *,
    fetcher: Fetcher | None = None,
    cache_dir: str | Path | None = None,
) -> tuple[list[dict[str, Any]], str]:
    fetch = fetcher or default_fetcher
    cache_root = Path(cache_dir) if cache_dir else None
    cache_path = cache_root / "fed_openmarket.htm" if cache_root else None
    actions: list[dict[str, Any]] = []
    source = "fed.openmarket"
    try:
        actions = parse_fed_policy_actions(_cached_text(FED_HISTORY_URL, cache_path, fetch))
    except Exception:  # noqa: BLE001 - 转 FRED 兜底
        actions = []
        source = "fred.DFEDTARU"
    results: list[dict[str, Any]] = []
    for event in events:
        on_date = event["release_at"].astimezone(EASTERN).date()
        upper: float | None = None
        decision: str | None = None
        if actions:
            upper, decision = fomc_decision(actions, on_date)
        else:
            upper, decision = _fomc_from_fred(on_date, fetcher=fetch, cache_dir=cache_root)
        results.append(
            {
                "event": event,
                "actual": upper,
                "unit": "pct_upper_bound",
                "decision": decision,
                "source": source if upper is not None else "unavailable",
            }
        )
    return results, source


def _fomc_from_fred(
    on_date: date, *, fetcher: Fetcher, cache_dir: Path | None
) -> tuple[float | None, str | None]:
    """DFEDTARU 日频兜底：比较决议日与前一日的目标上限。"""
    try:
        url = FRED_URL.format(series="DFEDTARU", start="2015-01-01", end="2026-12-31")
        cache_path = cache_dir / "fred_DFEDTARU_2015-01-01_2026-12-31.csv" if cache_dir else None
        text = _cached_text(url, cache_path, fetcher)
    except Exception:  # noqa: BLE001
        return None, None
    series: list[tuple[date, float]] = []
    for line in text.splitlines():
        if not line or line.startswith("observation_date") or "," not in line:
            continue
        day_text, value_text = line.split(",", 1)
        value = _as_float(value_text)
        if value is None:
            continue
        try:
            series.append((date.fromisoformat(day_text.strip()), value))
        except ValueError:
            continue
    series.sort()
    current = [item for item in series if item[0] <= on_date]
    if not current:
        return None, None
    upper = current[-1][1]
    previous = [item for item in current if item[0] < current[-1][0]]
    if not previous or previous[-1][1] == upper:
        return upper, "hold"
    return upper, "hike" if upper > previous[-1][1] else "cut"


# --------------------------------------------------------------------------- 记录与落盘
def enrich_macro_fields(
    conn: sqlite3.Connection,
    event_type: str,
    release_at: datetime,
    actual: float | None,
) -> tuple[float | None, float | None, bool, float | None, str]:
    """从 19 mm_metrics 只读加载 (consensus, surprise, consensus_missing, pm_implied_bps, pm_status)。

    P2 #1（2026-12-09）：解锁真实 shadow 输入。consensus 仅取与 actual 同量纲的
    forexfactory forecast（cpi→yy, nfp→千）；FOMC 无 forecast，pm_implied_bps 来自
    fedwatch = (hike_prob - cut_prob)*25。缺数据保持 None / missing，不伪造。
    """
    consensus: float | None = None
    consensus_missing = True
    pm_implied_bps: float | None = None
    pm_status = "pm_missing"
    if event_type in ("cpi", "nfp"):
        consensus, _metric, _ts = macro_evidence.load_consensus(conn, event_type, release_at)
        if consensus is not None:
            consensus_missing = False
    elif event_type == "fomc":
        fedwatch = macro_evidence.load_fedwatch(conn, release_at)
        if fedwatch:
            hike = float(fedwatch.get("hike_prob") or 0.0)
            cut = float(fedwatch.get("cut_prob") or 0.0)
            pm_implied_bps = round((hike - cut) * 25.0, 2)
            pm_status = "pm_ok"
    surprise: float | None = None
    if consensus is not None and actual is not None:
        surprise = round(actual - consensus, 6)
    return consensus, surprise, consensus_missing, pm_implied_bps, pm_status


def build_record(
    event: Mapping[str, Any],
    *,
    actual: float | None,
    unit: str,
    source: str,
    decision: str | None = None,
    consensus: float | None = None,
    surprise: float | None = None,
    consensus_missing: bool | None = None,
    pm_implied_bps: float | None = None,
    pm_status: str = "pm_missing",
    revised: bool = True,
    missing_reason: str | None = None,
) -> dict[str, Any]:
    event_type = str(event["event_type"])
    release_at = event["release_at"]
    period = (
        reference_period(event.get("title"), release_at) if event_type in ("cpi", "nfp") else None
    )
    if consensus is not None and actual is not None and surprise is None:
        surprise = round(actual - consensus, 6)
    if consensus_missing is None:
        consensus_missing = consensus is None
    return {
        "event_id": str(event["event_id"]),
        "event_type": event_type,
        "release_at": _iso(release_at),
        "reference_period": f"{period[0]:04d}-{period[1]:02d}" if period else None,
        "actual": actual,
        "actual_unit": unit,
        "decision": decision,
        "consensus": consensus,
        "surprise": surprise,
        "consensus_missing": consensus_missing,
        "pm_implied_bps": pm_implied_bps,
        "pm_status": pm_status,
        "available_at": _iso(release_at),
        "source": source,
        "schema_version": SCHEMA_VERSION,
        "vintage": False,
        "revised": bool(revised) if actual is not None else False,
        "missing_reason": None if actual is not None else (missing_reason or "unavailable"),
        "status": "ok" if actual is not None else "missing",
    }


def merge_records(
    existing: Iterable[dict[str, Any]], incoming: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    """按 event_id 合并；missing 不得覆盖已有 ok（幂等且不回退）。"""
    by_id: dict[str, dict[str, Any]] = {
        str(item["event_id"]): item for item in existing if item.get("event_id")
    }
    for record in incoming:
        event_id = str(record["event_id"])
        previous = by_id.get(event_id)
        if previous and previous.get("status") == "ok" and record.get("status") != "ok":
            continue
        by_id[event_id] = record
    return sorted(by_id.values(), key=lambda item: (item.get("release_at") or "", item["event_id"]))


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    file_path = Path(path)
    if not file_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in file_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def write_jsonl(path: str | Path, records: Iterable[dict[str, Any]]) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = file_path.with_suffix(file_path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    tmp.replace(file_path)


def backfill(
    *,
    db_path: str | Path | None = None,
    out_path: str | Path | None = None,
    as_of: datetime | None = None,
    fetcher: Fetcher | None = None,
    cache_dir: str | Path | None = DEFAULT_CACHE,
    dry_run: bool = False,
) -> dict[str, Any]:
    """执行回填并返回统计；``dry_run`` 只算不落盘。"""
    moment = as_of or datetime.now(timezone.utc)
    events = load_dal_events(db_path, as_of=moment)
    grouped: dict[str, list[dict[str, Any]]] = {kind: [] for kind in P0_TYPES}
    for event in events:
        grouped.setdefault(event["event_type"], []).append(event)

    incoming: list[dict[str, Any]] = []
    sources: dict[str, str] = {}
    db_file = Path(db_path or DEFAULT_DB)
    macro_conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)

    cpi_series, cpi_source = _load_series("cpi", fetcher=fetcher, cache_dir=cache_dir)
    sources["cpi"] = cpi_source
    for event in grouped.get("cpi", []):
        year, month = reference_period(event.get("title"), event["release_at"])
        value = cpi_yoy(cpi_series, year, month) if cpi_series else None
        consensus, surprise, consensus_missing, pm, pm_status = enrich_macro_fields(
            macro_conn, "cpi", event["release_at"], value
        )
        incoming.append(
            build_record(
                event,
                actual=value,
                unit="pct_yoy",
                source=cpi_source,
                revised=True,
                consensus=consensus,
                surprise=surprise,
                consensus_missing=consensus_missing,
                pm_implied_bps=pm,
                pm_status=pm_status,
                missing_reason=cpi_missing_reason(cpi_series, year, month),
            )
        )

    nfp_series, nfp_source = _load_series("nfp", fetcher=fetcher, cache_dir=cache_dir)
    sources["nfp"] = nfp_source
    for event in grouped.get("nfp", []):
        year, month = reference_period(event.get("title"), event["release_at"])
        value = nfp_change(nfp_series, year, month) if nfp_series else None
        consensus, surprise, consensus_missing, pm, pm_status = enrich_macro_fields(
            macro_conn, "nfp", event["release_at"], value
        )
        incoming.append(
            build_record(
                event,
                actual=value,
                unit="thousand_change",
                source=nfp_source,
                revised=True,
                consensus=consensus,
                surprise=surprise,
                consensus_missing=consensus_missing,
                pm_implied_bps=pm,
                pm_status=pm_status,
                missing_reason=nfp_missing_reason(nfp_series, year, month),
            )
        )

    fomc_rows, fomc_source = build_fomc_results(
        grouped.get("fomc", []), fetcher=fetcher, cache_dir=cache_dir
    )
    sources["fomc"] = fomc_source
    for row in fomc_rows:
        consensus, surprise, consensus_missing, pm, pm_status = enrich_macro_fields(
            macro_conn, "fomc", row["event"]["release_at"], row["actual"]
        )
        incoming.append(
            build_record(
                row["event"],
                actual=row["actual"],
                unit=row["unit"],
                source=row["source"],
                decision=row["decision"],
                revised=False,
                consensus=consensus,
                surprise=surprise,
                consensus_missing=consensus_missing,
                pm_implied_bps=pm,
                pm_status=pm_status,
                missing_reason="fomc_level_unavailable",
            )
        )
    macro_conn.close()

    output_path = Path(out_path or DEFAULT_OUT)
    merged = merge_records(read_jsonl(output_path), incoming)
    if not dry_run:
        write_jsonl(output_path, merged)

    stats = {
        "as_of": _iso(moment),
        "db": str(Path(db_path or DEFAULT_DB)),
        "out": str(output_path),
        "schema_version": SCHEMA_VERSION,
        "dry_run": bool(dry_run),
        "sources": sources,
        "events": len(events),
        "by_type": {},
        "written": 0 if dry_run else len(merged),
    }
    for kind in P0_TYPES:
        rows = [record for record in merged if record.get("event_type") == kind]
        stats["by_type"][kind] = {
            "n": len(rows),
            "actual_ok": sum(1 for record in rows if record.get("status") == "ok"),
        }
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="29 事件结果（actual）本地影子回填（P0: cpi/nfp/fomc）"
    )
    parser.add_argument("--db", default=str(DEFAULT_DB), help="19 DAL SQLite 路径（只读）")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出 JSONL")
    parser.add_argument("--cache-dir", default=str(DEFAULT_CACHE), help="网络响应缓存目录")
    parser.add_argument("--as-of", default="", help="ISO 时间；默认 now")
    parser.add_argument("--dry-run", action="store_true", help="只计算不落盘")
    args = parser.parse_args(argv)

    as_of = _parse_dt(args.as_of) if args.as_of else datetime.now(timezone.utc)
    try:
        stats = backfill(
            db_path=args.db,
            out_path=args.out,
            as_of=as_of,
            cache_dir=args.cache_dir,
            dry_run=args.dry_run,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 友好失败
        print(
            json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
        )
        return 1
    print(json.dumps({"ok": True, **stats}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
