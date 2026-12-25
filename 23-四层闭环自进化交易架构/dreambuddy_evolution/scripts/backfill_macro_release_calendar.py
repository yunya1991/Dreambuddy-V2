"""回填宏观发布日历（PIT release_ts + vintage）→ ``mm_metric_release_calendar``。

数据源：FRED ALFRED vintage 观测（``/fred/series/observations`` 带 realtime 窗口）。
对每个周期点取「该周期首次出现的 vintage 日期」作为 ``release_ts``（真实首次发布）：

  - 周期点（UTC 00:00）命中 ALFRED → ``basis=alfred_vintage``，release = 发布日 00:00Z；
  - 按 Asia/Shanghai 本地日存储的历史行 → ``basis=alfred_vintage_tz8``（+8h 回查命中）；
  - 采集器实时快照行（含整点/任意时刻）→ ``basis=observed_ingest``，release = 采集时刻；
  - 早于该序列首个 ALFRED vintage 的观测 → **不写日历**（无发布证据，消费端把严格
    序列裁到日历覆盖起点，缺失不伪造）。各序列 ALFRED 起点不同：CPIAUCSL 1972 /
    PPIACO·FEDFUNDS 1996 / DGS10 2005 / VIXCLS 2010 / DTWEXBGS 2019。

PIT 语义：release 只影响可见性、不改数值；恒有 ``release_ts >= timestamp``。
面板消费端（``panel_source`` / ``health_matrix``）按 (sub_category, metric_name,
timestamp) 左连接该表，**全有或全无**：缺一个点即整因子退回 ``pit_unsafe``。

⚠️ 生产写入只在云端执行（DB 属主 luke，写前 ``sqlite3 .backup``）；本脚本幂等
（只写新增/变更行，重复执行 0 增量），``--dry-run`` 只读不写。

用法：
    python3 -m dreambuddy_evolution.scripts.backfill_macro_release_calendar --dry-run
    python3 -m dreambuddy_evolution.scripts.backfill_macro_release_calendar \\
        --dal-db ../19-数据访问层/data/dreambuddy_core.db
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

# 宏观发布日历年历覆盖的 FRED series id（metric_name 统一 value）。
# P0 原有 6 键为 8 维 C4/C8 直接消费的宏观因子；
# P0-D 扩键：加入「有 ALFRED vintage（真实发布日）且被 23/29 宏观轨消费」的月/季度序列，
# 使 release_calendar 覆盖从 6 键扩到宏观主序列。日频行情序列（DCOIL/DFII10/SP500 等）
# 当日发布、无修订轨迹，不纳入（补它们只增加请求量、不提升 PIT 价值）。
SERIES: tuple[str, ...] = (
    # ── P0 原有（8 维 C4/C8 直接消费）──
    "CPIAUCSL",
    "PPIACO",
    "FEDFUNDS",
    "DGS10",
    "DTWEXBGS",
    "VIXCLS",
    # ── P0-D 扩键（宏观主序列，有 ALFRED 发布日）──
    "PAYEMS",  # 非农就业（29 宏观日历轨核心）
    "INDPRO",  # 工业生产
    "GDPC1",  # 实际 GDP（季度）
    "ICSA",  # 初请失业金（周频）
    "HOUST",  # 新屋开工
    "RSAFS",  # 零售销售
    "PCEC",  # 个人消费支出
    "CIVPART",  # 劳动参与率
    "JTSJOL",  # 职位空缺
    "M2SL",  # M2 货币供应
)
METRIC_NAME = "value"
ALFRED_URL = "https://api.stlouisfed.org/fred/series/observations"
VINTAGEDATES_URL = "https://api.stlouisfed.org/fred/series/vintagedates"

# FRED 单请求 vintage dates 上限 2000（JSON）；窗口按需自动减半，成功后逐步放大。
MAX_WINDOW_DAYS = 366 * 10
MIN_WINDOW_DAYS = 366

_REPO_ROOT = Path(__file__).resolve().parents[3]  # .../dreambuddy-v2/
DEFAULT_DAL_DB = _REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"


class TooManyVintages(RuntimeError):
    """FRED 返回「vintage dates 超上限」，调用方应缩小 realtime 窗口重试。"""


def _unix_of_date(value: str) -> int:
    """``YYYY-MM-DD`` → 该日 00:00Z unix 秒（可早于 1970，返回负值）。"""
    d = date.fromisoformat(value)
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


def _utc_day(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), timezone.utc).date().isoformat()


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), timezone.utc).isoformat()


def _api_key(explicit: str | None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("FRED_API_KEY", "").strip()
    if env:
        return env
    env_file = _REPO_ROOT / "18-数据获取中心" / "config" / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("FRED_API_KEY="):
                return line.split("=", 1)[1].strip().strip("'\"")
    return ""


def _fetch_window(
    session: requests.Session,
    series_id: str,
    api_key: str,
    start: date,
    end: date,
    today: date,
) -> list[dict]:
    """拉取 [start, end] 实时期内的全部 vintage 观测（按值变化压缩）。"""
    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "realtime_start": start.isoformat(),
        "realtime_end": "9999-12-31" if end >= today else end.isoformat(),
    }
    resp = session.get(ALFRED_URL, params=params, timeout=60)
    if resp.status_code == 400 and "vintage dates" in resp.text:
        raise TooManyVintages(resp.text)
    resp.raise_for_status()
    return resp.json().get("observations", [])


def fetch_first_vintage_date(
    series_id: str,
    api_key: str,
    session: requests.Session | None = None,
) -> date | None:
    """该序列在 ALFRED 的首个 vintage 日期（发布证据起点）。

    ALFRED 对各序列起点不同（CPIAUCSL 1972-07 / PPIACO·FEDFUNDS 1996 /
    DGS10 2005 / VIXCLS 2010 / DTWEXBGS 2019）；早于此日期的观测没有发布证据。
    """
    session = session or requests.Session()
    resp = session.get(
        VINTAGEDATES_URL,
        params={
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "limit": 10000,
        },
        timeout=60,
    )
    resp.raise_for_status()
    dates = resp.json().get("vintage_dates", [])
    return date.fromisoformat(dates[0]) if dates else None


def fetch_first_release(
    series_id: str,
    api_key: str,
    start_date: date,
    end_date: date,
    session: requests.Session | None = None,
) -> dict[str, str]:
    """``{period_date: first_vintage_date}``——每个周期首次可用的发布日期。"""
    session = session or requests.Session()
    first: dict[str, str] = {}
    span = MAX_WINDOW_DAYS
    cur = start_date
    while cur <= end_date:
        while True:
            win_end = min(cur + timedelta(days=span), end_date)
            try:
                rows = _fetch_window(session, series_id, api_key, cur, win_end, end_date)
                break
            except TooManyVintages:
                if span <= MIN_WINDOW_DAYS:
                    raise
                span = max(MIN_WINDOW_DAYS, span // 2)
        for row in rows:
            period = row.get("date")
            vintage = row.get("realtime_start")
            value = row.get("value")
            if not period or not vintage or value in (None, ".", ""):
                continue
            prev = first.get(period)
            if prev is None or vintage < prev:
                first[period] = vintage
        cur = win_end + timedelta(days=1)
        span = min(span * 2, MAX_WINDOW_DAYS)
    return first


def build_calendar_rows(
    observations,
    first_release: dict[str, str],
    sub_category: str,
    metric_name: str = METRIC_NAME,
    evidence_start: date | None = None,
    observed_at: dict[int, int] | None = None,
) -> list[tuple]:
    """把观测时间戳映射为日历行 ``(sub, metric, ts, release_ts, vintage, basis)``。

    纯函数（无 IO），便于用假 ALFRED 数据做单测。

    早于 ``evidence_start``（该序列首个 ALFRED vintage 日期）的观测**不写日历**：
    那段历史没有任何发布证据（如 CPIAUCSL 的 ALFRED 只回溯到 1972），写 entry 就
    等于伪造发布日。消费端据此把严格序列裁到发布日历覆盖起点
    （``truncate_to_release_floor``），不再让无证据历史混进 pit_safe 序列。
    ``evidence_start`` 缺省时退回「最早一条 release 日」作为保守起点。
    """
    if evidence_start is None:
        evidence_start = min((date.fromisoformat(d) for d in first_release.values()), default=None)
    rows: list[tuple] = []
    for ts in observations:
        ts = int(ts)
        day = _utc_day(ts)
        vintage_date = first_release.get(day)
        basis = "alfred_vintage"
        if vintage_date is None:
            # 部分历史行走的是 Asia/Shanghai 本地日（period 00:00+08 == 前一日 16:00Z），
            # 用 +8h 再查一次，命中则按该周期真实发布日填。
            shifted = _utc_day(ts + 8 * 3600)
            if shifted != day and shifted in first_release:
                vintage_date = first_release[shifted]
                day = shifted
                basis = "alfred_vintage_tz8"
        if evidence_start is not None and date.fromisoformat(day) < evidence_start:
            continue
        if vintage_date is not None:
            release = _unix_of_date(vintage_date)
            rows.append(
                (
                    sub_category,
                    metric_name,
                    ts,
                    max(release, ts),
                    f"{sub_category}@{vintage_date}",
                    basis,
                )
            )
        else:
            # 未命中 ALFRED 时，优先使用 vintage 中该周期的首次 observed_at。
            # 对修正后的真实月度点，timestamp=月初而首次采集在月中，不能把月初
            # 当成 release；没有 vintage 证据的旧快照才退回 timestamp 本身。
            first_seen = int((observed_at or {}).get(ts, ts))
            release = max(first_seen, ts)
            rows.append(
                (
                    sub_category,
                    metric_name,
                    ts,
                    release,
                    f"ingest@{_iso(release)}",
                    "observed_ingest",
                )
            )
    return rows


def summarize(rows: list[tuple]) -> dict:
    counts = Counter(r[5] for r in rows)
    return {
        "rows": len(rows),
        "alfred_vintage": counts.get("alfred_vintage", 0),
        "alfred_vintage_tz8": counts.get("alfred_vintage_tz8", 0),
        "observed_ingest": counts.get("observed_ingest", 0),
        # 整日（午夜）未命中 ALFRED 的快照数：真周期点缺发布证据时会在此出现，供复核。
        "midnight_unmatched": sum(
            1 for r in rows if r[5] == "observed_ingest" and r[2] % 86400 == 0
        ),
        "release_min": min((r[3] for r in rows), default=None),
        "release_max": max((r[3] for r in rows), default=None),
    }


def _read_observations(db_path: Path, series_id: str) -> list[int]:
    """只读取该序列的全部观测时间戳（fred 源）。"""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return [
            int(r[0])
            for r in con.execute(
                "SELECT timestamp FROM mm_metrics "
                "WHERE sub_category = ? AND metric_name = ? AND source = 'fred' "
                "ORDER BY timestamp",
                (series_id, METRIC_NAME),
            )
        ]
    finally:
        con.close()


def _read_first_observed_at(db_path: Path, series_id: str) -> dict[int, int]:
    """周期 → vintage 中最早可见时刻；无表/无记录时返回空映射。"""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mm_metric_vintages'"
        ).fetchone()
        if not exists:
            return {}
        return {
            int(period_ts): int(first_seen)
            for period_ts, first_seen in con.execute(
                "SELECT period_ts, MIN(observed_at) FROM mm_metric_vintages"
                " WHERE source='fred' AND sub_category=? AND metric_name=?"
                " GROUP BY period_ts",
                (series_id, METRIC_NAME),
            )
        }
    finally:
        con.close()


def _load_dal_writers():
    """延迟导入 DAL（DDL 唯一 owner）：只有实写路径才需要。"""
    dal_root = str(_REPO_ROOT / "19-数据访问层")
    if dal_root not in sys.path:
        sys.path.insert(0, dal_root)  # noqa: guard-sys-path
    from dreambuddy_dal.implementations.sqlite_unified.vintage import (  # noqa: E402
        ensure_release_calendar_table,
        upsert_release_calendar,
    )

    return ensure_release_calendar_table, upsert_release_calendar


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回填宏观发布日历（FRED ALFRED，幂等）")
    parser.add_argument("--dal-db", default=str(DEFAULT_DAL_DB), help="DAL 库路径")
    parser.add_argument("--api-key", default=None, help="FRED API key（缺省读环境/.env）")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写库")
    parser.add_argument("--series", nargs="*", default=list(SERIES), help="仅处理指定 series id")
    args = parser.parse_args(argv)

    db_path = Path(args.dal_db).expanduser().resolve()
    if not db_path.exists():
        print(f"[ERR] DAL 库不存在: {db_path}")
        return 2
    api_key = _api_key(args.api_key)
    if not api_key:
        print("[ERR] FRED_API_KEY 缺失（环境变量或 18-数据获取中心/config/.env）")
        return 2

    today = datetime.now(timezone.utc).date() - timedelta(days=1)  # 规避服务端时区
    session = requests.Session()

    pending: dict[str, list[tuple]] = {}
    for series_id in args.series:
        observations = _read_observations(db_path, series_id)
        if not observations:
            print(f"[WARN] {series_id}: 无观测，跳过")
            continue
        start = date.fromisoformat(_utc_day(min(observations)))
        evidence_start = fetch_first_vintage_date(series_id, api_key, session)
        fetch_from = max(start, evidence_start) if evidence_start else start
        first_release = fetch_first_release(series_id, api_key, fetch_from, today, session)
        observed_at = _read_first_observed_at(db_path, series_id)
        rows = build_calendar_rows(
            observations,
            first_release,
            series_id,
            evidence_start=evidence_start,
            observed_at=observed_at,
        )
        pending[series_id] = rows
        info = summarize(rows)
        info["pre_alfred_skipped"] = len(observations) - len(rows)
        print(f"[INFO] {series_id}: {info}")

    if args.dry_run:
        print(f"[DRY-RUN] 未写库；待写 {sum(len(v) for v in pending.values())} 行")
        return 0

    ensure_table, upsert = _load_dal_writers()
    con = sqlite3.connect(str(db_path))
    try:
        ensure_table(con)
        total = {"inserted": 0, "updated": 0, "unchanged": 0}
        for series_id, rows in pending.items():
            report = upsert(con, rows)
            con.commit()
            total = {k: total[k] + report[k] for k in total}
            print(f"[WRITE] {series_id}: {report}")
        print(f"[WRITE] 合计: {total}")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
