"""collect_consensus — 抓取未来宏观事件的**市场预期（consensus）**，写 macro_consensus.json。

用途（29 宏观预期门禁 M-A1）：方向预测的第一输入是 `actual − consensus`；
经济日历日程（BLS/Fed 官方）只给公布时刻、不含预期值，本脚本补齐。

数据源：Trading Economics `/calendar`（含未来行的 Forecast / Previous 列）。

纪律：
    * **解析不到就不写**：不用 previous 冒充 expected，不保留陈旧值"洗新"；
      文件每次重写，仅包含本次成功解析的事件 → 缺失事件在 29 侧进入低置信。
    * FAIL-OPEN：网络/解析失败退出码 0，不写文件，不影响其它采集任务。
    * 默认 dry-run 之外的唯一写目标是 18 ``events/macro_consensus.json``（本地文件，非生产 DB）。

用法：
    python collect_consensus.py            # 抓取并写文件
    python collect_consensus.py --dry-run  # 只打印
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR.parent))

CALENDAR_URL = "https://www.forexfactory.com/calendar"
TE_CALENDAR_URL = "https://tradingeconomics.com/calendar?c=united+states"
OUTPUT_PATH = BASE_DIR / "events" / "macro_consensus.json"

# ForexFactory 事件名 → canonical（与 29 macro_calendar_source 对齐）
FF_EVENT_NAMES = {
    "cpi y/y": "cpi",
    "cpi m/m": "cpi_mm",
    "core cpi m/m": "core_cpi",
    "non-farm employment change": "nfp",
    "ppi m/m": "ppi",
    "core pce price index m/m": "pce",
}

# TE 事件名 → canonical（与 29 macro_calendar_source 对齐）
EVENT_KEYWORDS = (
    ("inflation rate yoy", "cpi"),
    ("non farm payrolls", "nfp"),
    ("nonfarm payrolls", "nfp"),
    ("producer inflation", "ppi"),
    ("ppi", "ppi"),
    ("core pce", "pce"),
    ("pce price index", "pce"),
)


def _num(text: str) -> float | None:
    if not text:
        return None
    cleaned = text.strip().replace(",", "").replace("%", "").replace("K", "").replace("M", "")
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def parse_te_calendar(html: str) -> dict[str, dict]:
    """解析 TE 日历表：需要同时含 Forecast 与 Previous 列；只取美国行（若页面含国家列）。"""
    if not html:
        return {}
    from bs4 import BeautifulSoup

    root = BeautifulSoup(html, "html.parser")
    out: dict[str, dict] = {}
    for table in root.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        headers = [c.get_text(strip=True).lower() for c in rows[0].find_all(["td", "th"])]
        if "forecast" not in headers or "previous" not in headers:
            continue
        idx_forecast = headers.index("forecast")
        idx_previous = headers.index("previous")
        idx_country = headers.index("country") if "country" in headers else None
        idx_date = headers.index("date") if "date" in headers else 0
        for row in rows[1:]:
            cells = [td.get_text(strip=True) for td in row.find_all("td")]
            if len(cells) <= max(idx_forecast, idx_previous):
                continue
            if idx_country is not None and "united states" not in cells[idx_country].lower():
                continue
            text = " ".join(cells).lower()
            for keyword, canonical in EVENT_KEYWORDS:
                if keyword in text:
                    expected = _num(cells[idx_forecast])
                    previous = _num(cells[idx_previous])
                    if expected is None:
                        break  # 无预期值的事件不输出（低置信交给 29）
                    out[canonical] = {
                        "expected": expected,
                        "previous": previous,
                        "event": next((c for c in cells if keyword in c.lower()), keyword),
                        "date": cells[idx_date],
                    }
                    break
    return out


def parse_ff_calendar(html: str) -> dict[str, dict]:
    """解析 ForexFactory 周日历（含未来事件的 Forecast/Previous，USD 行）。

    结构：``table.calendar__table``；单元格以 ``calendar__currency/event/forecast/previous``
    class 标识；表头是 ``th`` 而非 td，故按 class 定位而不是列序号。
    """
    if not html:
        return {}
    from bs4 import BeautifulSoup

    root = BeautifulSoup(html, "html.parser")
    out: dict[str, dict] = {}
    for row in root.select("table.calendar__table tr"):
        currency = row.select_one("td.calendar__currency")
        event_cell = row.select_one("td.calendar__event")
        if not currency or not event_cell:
            continue
        if currency.get_text(strip=True).upper() != "USD":
            continue
        name = event_cell.get_text(strip=True)
        canonical = FF_EVENT_NAMES.get(name.lower())
        if canonical is None:
            continue
        forecast_cell = row.select_one("td.calendar__forecast")
        previous_cell = row.select_one("td.calendar__previous")
        expected = _num(forecast_cell.get_text(strip=True) if forecast_cell else "")
        if expected is None:
            continue  # 无预期值不输出，绝不用 previous 冒充
        out[canonical] = {
            "expected": expected,
            "previous": _num(previous_cell.get_text(strip=True) if previous_cell else ""),
            "event": name,
            "date": "",
        }
    return out


def apply_consensus_to_next(
    rows: list[dict], consensus: dict, now: datetime, type_by_subtype: dict[str, str]
) -> list[dict]:
    """只把 consensus 应用到**该类型最近一次未来事件**（就地修改并返回 rows）。

    历史行与更远期的日程不得携带本次预期值，否则会用错误的预期计算 surprise。
    """
    if not consensus:
        return rows

    def key_of(row: dict) -> str:
        key = str(row.get("type") or "")
        if key not in consensus:
            key = type_by_subtype.get(str(row.get("subtype") or ""), key)
        return key

    now_iso = now.isoformat().replace("+00:00", "Z")
    future = sorted(
        (row for row in rows if str(row.get("event_time") or "") >= now_iso),
        key=lambda row: str(row.get("event_time") or ""),
    )
    seen: set[str] = set()
    for row in future:
        key = key_of(row)
        if key in seen or key not in consensus:
            continue
        seen.add(key)
        entry = consensus[key]
        for field in ("expected", "previous"):
            value = entry.get(field)
            if isinstance(value, (int, float)):
                row[field] = float(value)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="宏观事件 consensus 采集（Trading Economics 日历）"
    )
    parser.add_argument("--output", default=str(OUTPUT_PATH))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--html-file", default=None, help="离线 HTML（测试/调试用，跳过网络）")
    args = parser.parse_args(argv)

    source = "offline"
    if args.html_file:
        html = Path(args.html_file).read_text(encoding="utf-8", errors="ignore")
        events = parse_ff_calendar(html) or parse_te_calendar(html)
    else:
        from data_center.collectors.macro.us_economic_calendar_collector import _engine

        events = {}
        for url, parser_fn in (
            (CALENDAR_URL, parse_ff_calendar),
            (TE_CALENDAR_URL, parse_te_calendar),
        ):
            try:
                html = _engine.fetch_html(url, mode="http", timeout=30)
            except Exception as exc:  # noqa: BLE001 — 单源失败换备用源
                print(f"[consensus] fetch failed {url}: {type(exc).__name__}: {exc}")
                continue
            events = parser_fn(html or "")
            if events:
                source = url
                break
    if not events:
        print("[consensus] 未解析到含预期值的事件；不写文件（保持现状，29 侧低置信）")
        return 0
    payload = {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "events": events,
    }
    print(f"[consensus] types={sorted(events)}")
    for name, item in events.items():
        print(
            f"  {name}: expected={item['expected']} previous={item['previous']} ({item['event']})"
        )
    if not args.dry_run:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  written: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
