#!/usr/bin/env python3
"""回填美国 CPI/NFP/PPI 的 actual/forecast/surprise（365d）。

数据源：ForexFactory 周历（经 r.jina.ai 只读代理，规避 Cloudflare）。
纪律：
    * 只保留 actual 与 forecast **同时存在**的记录；缺 forecast 直接跳过，绝不用 previous 冒充；
    * surprise = actual - forecast（display 单位）；另存 surprise_pct（forecast≠0）；
    * available_at = 发布日 15:00 UTC（覆盖美国上午发布，保守 PIT）；不用于同日盘中前视；
    * 幂等写入 19 `mm_metrics`：source=forexfactory / sub_category=us_macro_calendar /
      metric_name=us_<indicator>_<field>；写前自动备份 DB；
    * 网络失败按周跳过并计数，不生成合成数据。

用法（云端）：
    sudo -n -u luke python3 18-数据获取中心/backfill/backfill_macro_surprise.py \
        --start 2025-12-02 --end 2026-12-02 \
        --jsonl 18-数据获取中心/backfill/macro_surprise_history.jsonl \
        --db 19-数据访问层/data/dreambuddy_core.db \
        --backup-dir 19-数据访问层/data/backups
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

PROXY = "https://r.jina.ai/https://www.forexfactory.com/calendar?week={week}"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/125.0 Safari/537.36"

INDICATORS: dict[str, str] = {
    "cpi_mm": "CPI m/m",
    "cpi_yy": "CPI y/y",
    "core_cpi_mm": "Core CPI m/m",
    "core_cpi_yy": "Core CPI y/y",
    "ppi_mm": "PPI m/m",
    "ppi_yy": "PPI y/y",
    "core_ppi_mm": "Core PPI m/m",
    "core_ppi_yy": "Core PPI y/y",
    "nfp": "Non-Farm Employment Change",
}
TITLES = {value: key for key, value in INDICATORS.items()}

# ForexFactory 被 Cloudflare 拦截（403）时的官方兜底：FRED fredgraph.csv 免 Key 端点。
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
FRED_SERIES = {"nfp": "PAYEMS", "cpi_yy": "CPIAUCSL", "ppi_yy": "PPIFIS"}

_DAY_RE = re.compile(r"^(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+)?([A-Z][a-z]{2})\s+(\d{1,2})$")
_IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MONTHS = {
    name: index
    for index, name in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        1,
    )
}
AVAILABLE_HOUR_UTC = 15


def _clean(cell: str) -> str:
    return _IMG_RE.sub("", cell or "").strip()


def _parse_value(cell: str) -> tuple[float | None, str | None]:
    text = _clean(cell)
    if not text or text in {"-", "—"}:
        return None, None
    unit = None
    if text.endswith("K"):
        unit, text = "K", text[:-1]
    elif text.endswith("M"):
        unit, text = "M", text[:-1]
    elif text.endswith("%"):
        unit, text = "%", text[:-1]
    text = text.replace(",", "").strip()
    if not text:
        return None, unit
    try:
        return float(text), unit
    except ValueError:
        return None, unit


def _week_starts(start: date, end: date) -> list[date]:
    cursor = start - timedelta(days=start.weekday())
    weeks: list[date] = []
    while cursor <= end:
        weeks.append(cursor)
        cursor += timedelta(days=7)
    return weeks


def _week_param(moment: date) -> str:
    return f"{moment.strftime('%b').lower()}{moment.day}.{moment.year}"


def _release_year(month: int, day: int, week_start: date) -> int:
    candidates = []
    for year in (week_start.year - 1, week_start.year, week_start.year + 1):
        try:
            delta = abs((date(year, month, day) - week_start).days)
        except ValueError:
            continue
        candidates.append((delta, year))
    return min(candidates)[1] if candidates else week_start.year


def _fetch(url: str, retries: int = 3, timeout: int = 90) -> str:
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": UA, "Accept": "text/plain"}
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last_error = error
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"fetch failed: {url}: {last_error}")


def parse_week(text: str, week_start: date) -> dict[tuple[str, str], dict]:
    rows: dict[tuple[str, str], dict] = {}
    current: date | None = None
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        parts = [part.strip() for part in line.strip().strip("|").split("|")]
        if not parts:
            continue
        day_match = _DAY_RE.match(parts[0])
        if day_match and day_match.group(1) in _MONTHS:
            month = _MONTHS[day_match.group(1)]
            day = int(day_match.group(2))
            current = date(_release_year(month, day, week_start), month, day)
            continue
        if "USD" not in parts or current is None:
            continue
        currency = parts.index("USD")
        if len(parts) <= currency + 2:
            continue
        title = _clean(parts[currency + 2])
        indicator = TITLES.get(title)
        if indicator is None:
            continue
        tail = parts[:-1] if parts[-1] and "chart" in parts[-1] else parts
        if len(tail) < 3:
            continue
        actual, unit_a = _parse_value(tail[-3])
        forecast, unit_f = _parse_value(tail[-2])
        previous, _ = _parse_value(tail[-1])
        if actual is None or forecast is None:
            continue
        unit = unit_a or unit_f or "%"
        surprise = actual - forecast
        rows[(indicator, current.isoformat())] = {
            "indicator": indicator,
            "title": title,
            "release_date": current.isoformat(),
            "actual": actual,
            "forecast": forecast,
            "previous": previous,
            "surprise": round(surprise, 6),
            "surprise_pct": round(surprise / abs(forecast), 6) if forecast else None,
            "unit": unit,
            "source": "forexfactory",
            "source_url": PROXY.format(week=_week_param(week_start)),
        }
    return rows


def _timestamp(release_date: str) -> int:
    moment = datetime.fromisoformat(release_date).replace(
        hour=AVAILABLE_HOUR_UTC, tzinfo=timezone.utc
    )
    return int(moment.timestamp())


def _enrich(row: dict) -> dict:
    """补齐 PIT 字段：available_at=发布日 15:00 UTC（覆盖美国上午发布）。"""
    row["available_at"] = (
        datetime.fromisoformat(row["release_date"])
        .replace(hour=AVAILABLE_HOUR_UTC, tzinfo=timezone.utc)
        .isoformat()
    )
    row["fetched_at"] = datetime.now(timezone.utc).isoformat()
    row["timestamp"] = _timestamp(row["release_date"])
    return row


def _fetch_fred(series_id: str, timeout: int = 30) -> list[tuple[date, float]]:
    """fredgraph.csv 免 Key 端点 → [(月份首日, 值)]；网络失败抛异常由调用方跳过。

    注意：不要带浏览器 UA——FRED CDN 会对伪装浏览器 UA 的请求挂起（读超时），
    默认 urllib UA 反而稳定。
    """
    with urllib.request.urlopen(FRED_CSV.format(series=series_id), timeout=timeout) as response:
        text = response.read().decode("utf-8", errors="replace")
    points: list[tuple[date, float]] = []
    for line in text.splitlines()[1:]:
        parts = line.split(",")
        if len(parts) != 2:
            continue
        raw_date, raw_value = parts[0].strip(), parts[1].strip()
        if not raw_date or raw_value in ("", "."):
            continue
        try:
            points.append((date.fromisoformat(raw_date), float(raw_value)))
        except ValueError:
            continue
    points.sort()
    return points


def _prev_month_start(today: date) -> date:
    return (today.replace(day=1) - timedelta(days=1)).replace(day=1)


def build_fred_rows(today: date) -> list[dict]:
    """FRED 兜底：只取「上月参考期」的数据，未更新到上月 → 跳过（绝不用旧月冒充）。"""
    expected_period = _prev_month_start(today)
    rows: list[dict] = []
    for indicator, series in FRED_SERIES.items():
        try:
            points = _fetch_fred(series)
        except Exception as error:  # noqa: BLE001 — 兜底源失败不影响主流程
            print(f"[WARN] fred {series}: {error}", file=sys.stderr, flush=True)
            continue
        if len(points) < 3 or points[-1][0] != expected_period:
            continue
        latest = points[-1][1]
        if indicator == "nfp":
            actual = latest - points[-2][1]
            previous = points[-2][1] - points[-3][1]
            unit = "K"
        else:
            if len(points) < 14:
                continue
            actual = (latest / points[-13][1] - 1.0) * 100.0
            previous = (points[-2][1] / points[-14][1] - 1.0) * 100.0
            unit = "%"
        rows.append(
            _enrich(
                {
                    "indicator": indicator,
                    "title": INDICATORS[indicator],
                    "release_date": today.isoformat(),
                    "actual": round(actual, 6),
                    "forecast": None,  # FRED 无市场预期；consensus 由 29 从 mm_events 取
                    "previous": round(previous, 6),
                    "surprise": None,
                    "surprise_pct": None,
                    "unit": unit,
                    "source": "fred",
                    "source_url": FRED_CSV.format(series=series),
                }
            )
        )
    return rows


def _resolve_window(
    start: str | None, end: str | None, recent_days: int | None, today: date
) -> tuple[date, date]:
    """--recent-days 优先（每日增量）；否则用显式 --start/--end。"""
    if recent_days is not None:
        return today - timedelta(days=max(1, int(recent_days))), today
    return date.fromisoformat(str(start)), date.fromisoformat(str(end))


def _merge_jsonl(path: Path, rows: list[dict]) -> int:
    """增量抓取不得截断历史 JSONL：按 (indicator, release_date) 合并后整体重写。"""
    existing: dict[tuple[str, str], dict] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            existing[(str(row.get("indicator") or ""), str(row.get("release_date") or ""))] = row
    for row in rows:
        existing[(str(row["indicator"]), str(row["release_date"]))] = row
    merged = sorted(
        existing.values(),
        key=lambda item: (str(item.get("release_date") or ""), str(item.get("indicator") or "")),
    )
    with path.open("w", encoding="utf-8") as handle:
        for row in merged:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(merged)


def build_rows(start: date, end: date, *, sleep_s: float, dry_run: bool) -> tuple[list[dict], int]:
    rows: dict[tuple[str, str], dict] = {}
    failures = 0
    weeks = _week_starts(start, end)
    for index, week_start in enumerate(weeks, 1):
        url = PROXY.format(week=_week_param(week_start))
        try:
            text = _fetch(url)
            parsed = parse_week(text, week_start)
            rows.update(parsed)
            print(
                f"[{index}/{len(weeks)}] {week_start} rows={len(parsed)} total={len(rows)}",
                file=sys.stderr,
                flush=True,
            )
        except Exception as error:  # noqa: BLE001
            failures += 1
            print(f"[WARN] {week_start}: {error}", file=sys.stderr, flush=True)
        if not dry_run:
            time.sleep(max(0.0, sleep_s))
    out = [
        _enrich(item)
        for item in sorted(rows.values(), key=lambda r: (r["release_date"], r["indicator"]))
    ]
    return out, failures


def _backup(db_path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"{db_path.name}.{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.bak"
    source = sqlite3.connect(str(db_path))
    destination = sqlite3.connect(str(target))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    return target


def _prune_backups(backup_dir: Path, keep: int = 1) -> int:
    """整库备份单份可达数十 GB：只保留最新 keep 份，防止每日增量把磁盘写满。

    keep 与中央 cleanup-cloud-backups.sh 的 KEEP_CORE_DUMPS(=1) 对齐：dal-backup
    每日已产 VACUUM 全量 dump，此处 .bak 仅作写前瞬时兜底，保留 1 份足够。"""
    if not backup_dir.is_dir():
        return 0
    files = sorted(
        backup_dir.glob("dreambuddy_core.db.*.bak"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    removed = 0
    for stale in files[max(1, keep) :]:
        try:
            stale.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def write_db(db_path: Path, rows: list[dict]) -> int:
    connection = sqlite3.connect(str(db_path))
    written = 0
    try:
        with connection:
            for row in rows:
                for field in ("actual", "forecast", "surprise", "surprise_pct", "previous"):
                    value = row.get(field)
                    if value is None:
                        continue
                    connection.execute(
                        "INSERT OR REPLACE INTO mm_metrics"
                        "(source, sub_category, metric_name, metric_value, timestamp) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            "forexfactory",
                            "us_macro_calendar",
                            f"us_{row['indicator']}_{field}",
                            float(value),
                            int(row["timestamp"]),
                        ),
                    )
                    written += 1
    finally:
        connection.close()
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回填美国宏观 actual/forecast/surprise")
    parser.add_argument("--start", default="2025-12-02")
    parser.add_argument("--end", default="2026-12-02")
    parser.add_argument(
        "--recent-days",
        type=int,
        default=None,
        help="只抓最近 N 天（每日增量；覆盖 --start/--end）",
    )
    parser.add_argument("--jsonl", default="18-数据获取中心/backfill/macro_surprise_history.jsonl")
    parser.add_argument("--db", default="19-数据访问层/data/dreambuddy_core.db")
    parser.add_argument("--backup-dir", default="19-数据访问层/data/backups")
    parser.add_argument("--sleep", type=float, default=2.0)
    parser.add_argument("--dry-run", action="store_true", help="只抓取并写 JSONL，不写 DB")
    args = parser.parse_args(argv)

    today = datetime.now(timezone.utc).date()
    start, end = _resolve_window(args.start, args.end, args.recent_days, today)
    rows, failures = build_rows(start, end, sleep_s=args.sleep, dry_run=args.dry_run)
    if not rows:
        # ForexFactory 被 Cloudflare 拦截（403）→ 官方 FRED 兜底（只补上月参考期）
        rows = build_fred_rows(today)
        print(f"[fallback] forexfactory_empty → fred rows={len(rows)}", file=sys.stderr, flush=True)
    jsonl = Path(args.jsonl)
    jsonl.parent.mkdir(parents=True, exist_ok=True)
    jsonl_total = _merge_jsonl(jsonl, rows)

    by_indicator: dict[str, int] = {}
    for row in rows:
        by_indicator[row["indicator"]] = by_indicator.get(row["indicator"], 0) + 1
    print(f"rows={len(rows)} weeks_failed={failures} jsonl={jsonl} jsonl_total={jsonl_total}")
    print(f"by_indicator={by_indicator}")
    if rows:
        print(f"range={rows[0]['release_date']}..{rows[-1]['release_date']}")

    if not args.dry_run and rows:
        db_path = Path(args.db)
        if not db_path.is_file():
            print(f"[ERROR] DB 不存在：{db_path}", file=sys.stderr)
            return 2
        backup = _backup(db_path, Path(args.backup_dir))
        written = write_db(db_path, rows)
        pruned = _prune_backups(Path(args.backup_dir))
        print(f"backup={backup} pruned={pruned} mm_metrics_rows_written={written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
