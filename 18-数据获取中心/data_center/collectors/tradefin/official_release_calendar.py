"""四家官方发布日历采集 — Census 零售 / BEA GDP / BOJ MPM / ECB GC 决议。

背景：mm_events 长期只有 fomc/cpi/nfp/macro_other(ppi)，29 域 retail_sales/gdp/
boj/ecb 场景缺少真实日历触发器（数值侧 mm_metrics 已齐全）。本模块抓取四家
官方发布日程，写独立 JSONL（不走 18 EventRecord 契约——§3.1 枚举禁止扩展，
日历行属"纯日程"而非交易事件）：

    data_center/events/official_release_calendar.jsonl
      → 19 scripts/backfill_events_history.py --history <该文件> → mm_events

sync_events_to_dal 的窗口 DELETE 对 source='official_calendar' 豁免，
本通道全权维护这些行（重跑幂等：event_id 稳定 + 19 INSERT OR REPLACE）。

口径纪律：
  * 决议时刻：Census/BEA 08:30 America/New_York；ECB 14:15 Europe/Berlin（决议
    惯例时刻）；BOJ 12:00 Asia/Tokyo（声明惯例正午前后，近似值已在 title 标注源）。
  * 不写 expected/previous/actual（无 consensus 不编造；29 域事后字段驱动）。
  * FAIL-OPEN：单源网络/解析失败记入 failed_sources，不阻断其他源；解析结果为空
    视为失败（防空页面静默清库——写 jsonl 是 append+event_id 去重，不会删历史）。
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import urllib.request
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from zoneinfo import ZoneInfo

from data_center.collectors.tradefin.macro_calendar_collector import SYMBOLS as MACRO_SYMBOLS

logger = logging.getLogger(__name__)

OUTPUT_PATH = Path(__file__).resolve().parents[2] / "events" / "official_release_calendar.jsonl"

ET = ZoneInfo("America/New_York")
CET = ZoneInfo("Europe/Berlin")
JST = ZoneInfo("Asia/Tokyo")

BEA_FULL_URL = "https://www.bea.gov/news/schedule/full"
BEA_NEXT_YEAR_URL = "https://www.bea.gov/news/schedule/next-year"
BOJ_URL = "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm"
ECB_URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
CENSUS_URL = "https://www.census.gov/economic-indicators/calendar-listview.html"

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1
    )
}
_MONTHS_FULL = {
    m: i
    for i, m in enumerate(
        [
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
        ],
        1,
    )
}


def fetch(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 — 官方只读页面
        return resp.read().decode("utf-8", errors="ignore")


def _text(html: str) -> str:
    """去脚本/样式/标签 → 归一空白文本（保留结构词序）。"""
    t = re.sub(r"<script[\s\S]*?</script>", " ", html)
    t = re.sub(r"<style[\s\S]*?</style>", " ", t)
    t = unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


def _event(event_id: str, ts: datetime, type_: str, subtype: str, title: str, url: str) -> dict:
    iso = ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "event_id": event_id,
        "event_time": iso,
        "available_at": iso,
        "type": type_,
        "subtype": subtype,
        "symbols": list(MACRO_SYMBOLS),
        "sector": "macro",
        "source": "official_calendar",
        "source_url": url,
        "title": title,
        "confidence": 1.0,
        "quality": "A",
    }


# ---------------------------------------------------------------- Census 零售
_CENSUS_RE = re.compile(
    r"Advance Monthly Sales for Retail and Food Services\s+"
    r"([A-Z][a-z]+ \d{1,2}, \d{4})\s+8:30 AM\s+([A-Z][a-z]+ \d{4})"
)


def parse_census_retail(html: str, url: str = CENSUS_URL) -> list[dict]:
    """Census listview：发布日（自带年份）+ 参考期。零售 = Advance Monthly Sales。"""
    events: list[dict] = []
    for m in _CENSUS_RE.finditer(_text(html)):
        try:
            day = datetime.strptime(m.group(1), "%B %d, %Y").date()
        except ValueError:
            continue
        ts = datetime(day.year, day.month, day.day, 8, 30, tzinfo=ET)
        events.append(
            _event(
                f"retail:{day.isoformat()}",
                ts,
                "retail",
                "advance_monthly",
                f"Advance Monthly Sales for Retail and Food Services（参考期 {m.group(2)}）",
                url,
            )
        )
    return events


# ---------------------------------------------------------------- BEA GDP
_BEA_TR_RE = re.compile(r"<tr[\s\S]*?</tr>")
_BEA_DATE_RE = re.compile(r'<div class="release-date">([A-Z][a-z]+ \d{1,2})</div>')
_BEA_GDP_RE = re.compile(r"GDP \((Advance|Second|Third) Estimate\)")


def parse_bea_gdp(html: str, year: int, url: str = BEA_FULL_URL) -> list[dict]:
    """BEA schedule（按 tr 行）：release-date 无年份 → 由调用方给定 tab 年份。

    只取标题含 GDP (Advance/Second/Third Estimate) 的行；轮次写 subtype。
    """
    events: list[dict] = []
    for tr in _BEA_TR_RE.findall(html):
        gdp = _BEA_GDP_RE.search(tr)
        date_m = _BEA_DATE_RE.search(tr)
        if not gdp or not date_m:
            continue
        try:
            day = datetime.strptime(f"{date_m.group(1)}, {year}", "%B %d, %Y").date()
        except ValueError:
            continue
        round_ = gdp.group(1).lower()
        ts = datetime(day.year, day.month, day.day, 8, 30, tzinfo=ET)
        events.append(
            _event(
                f"gdp:{day.isoformat()}:{round_}",
                ts,
                "gdp",
                round_,
                f"BEA GDP ({gdp.group(1)} Estimate) {year}",
                url,
            )
        )
    return events


# ---------------------------------------------------------------- BOJ MPM
# 月份写法不统一：Jan./Mar. 缩写带点、June/July 全写无点、Sept. 四字母；
# 单元格内有换行（"Mar. 17\n  (Wed.), 18 (Thurs.)"）→ 全部 \s+ 容忍。
_BOJ_MONTHS = {**_MONTHS, "Sept": 9, "June": 6, "July": 7}
_BOJ_DATE_RE = re.compile(r"([A-Z][a-z]{2,4})\.?\s+(\d{1,2})\s+\([^)]+\),\s*(\d{1,2})\s+\([^)]+\)")


def parse_boj_mpm(html: str, url: str = BOJ_URL) -> list[dict]:
    """BOJ MPM 表：按 id="pYYYY" 分段定年；每行第一列 'Jan. 22 (Thurs.), 23 (Fri.)'
    → 会议第二日为决议日；声明时刻按惯例 12:00 JST（近似，源页注明 release 原则）。
    """
    events: list[dict] = []
    # 按年份锚点切段（无锚点则全文按当前年处理——由 tr 上下文无法定年时跳过）
    sections = list(re.finditer(r'id="p(\d{4})"', html))
    for idx, sec in enumerate(sections):
        year = int(sec.group(1))
        end = sections[idx + 1].start() if idx + 1 < len(sections) else len(html)
        block = html[sec.start() : end]
        for tr in _BEA_TR_RE.findall(block):
            cells = re.findall(r"<td[\s\S]*?</td>", tr)
            if not cells:
                continue
            m = _BOJ_DATE_RE.search(cells[0])
            if not m:
                continue
            month = _BOJ_MONTHS.get(m.group(1))
            if month is None:
                continue
            try:
                day = datetime(year, month, int(m.group(3))).date()
            except ValueError:
                continue
            ts = datetime(day.year, day.month, day.day, 12, 0, tzinfo=JST)
            events.append(
                _event(
                    f"boj:{day.isoformat()}",
                    ts,
                    "boj",
                    "mpm",
                    f"BOJ Monetary Policy Meeting（决议日，声明惯例 12:00 JST）{year}",
                    url,
                )
            )
    return events


# ---------------------------------------------------------------- ECB GC
_ECB_RE = re.compile(
    r"(\d{2})/(\d{2})/(\d{4})\s+Governing Council of the ECB: "
    r"monetary policy meeting[^()]*\(Day 2\)"
)


def parse_ecb_gc(html: str, url: str = ECB_URL) -> list[dict]:
    """ECB 管委会日历：DD/MM/YYYY + monetary policy meeting (Day 2) → 决议日。
    决议 14:15 Europe/Berlin（随后 14:45 发布会）；non-monetary 行不取。
    """
    events: list[dict] = []
    for m in _ECB_RE.finditer(_text(html)):
        dd, mm, yyyy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            day = datetime(yyyy, mm, dd).date()
        except ValueError:
            continue
        ts = datetime(day.year, day.month, day.day, 14, 15, tzinfo=CET)
        events.append(
            _event(
                f"ecb:{day.isoformat()}",
                ts,
                "ecb",
                "gc_day2",
                "ECB Governing Council monetary policy decision（14:15 CET）",
                url,
            )
        )
    return events


# ---------------------------------------------------------------- 主流程
def collect(output_path: Path = OUTPUT_PATH, *, dry_run: bool = False) -> dict:
    """抓四源 → 事件列表 → 按 event_id 去重 append JSONL。单源失败不阻断。"""
    year = datetime.now(timezone.utc).year
    jobs = (
        ("census_retail", CENSUS_URL, lambda h: parse_census_retail(h)),
        ("bea_gdp_full", BEA_FULL_URL, lambda h: parse_bea_gdp(h, year)),
        ("bea_gdp_next", BEA_NEXT_YEAR_URL, lambda h: parse_bea_gdp(h, year + 1)),
        ("boj_mpm", BOJ_URL, parse_boj_mpm),
        ("ecb_gc", ECB_URL, parse_ecb_gc),
    )
    events: list[dict] = []
    failed: list[str] = []
    per_source: dict[str, int] = {}
    for name, url, parser in jobs:
        try:
            parsed = parser(fetch(url))
        except Exception as exc:  # noqa: BLE001 — FAIL-OPEN 单源隔离
            logger.warning("[official_calendar] %s 失败：%s", name, exc)
            failed.append(name)
            continue
        per_source[name] = len(parsed)
        if not parsed:
            failed.append(f"{name}:empty")
        events.extend(parsed)

    # event_id 去重（bea full/next-year 与 census 滚动页可能重叠）
    uniq = {ev["event_id"]: ev for ev in events}
    if dry_run:
        return {
            "ok": not failed,
            "dry_run": True,
            "candidates": len(uniq),
            "per_source": per_source,
            "failed_sources": failed,
        }

    written = 0
    if uniq:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        seen: set[str] = set()
        if output_path.is_file():
            with output_path.open("r", encoding="utf-8") as f:
                for line in f:
                    try:
                        seen.add(json.loads(line).get("event_id") or "")
                    except json.JSONDecodeError:
                        continue
        with output_path.open("a", encoding="utf-8") as f:
            for event_id, ev in uniq.items():
                if event_id in seen:
                    continue
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
                written += 1
    return {
        "ok": not failed,
        "written": written,
        "candidates": len(uniq),
        "per_source": per_source,
        "failed_sources": failed,
        "output_path": str(output_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Census/BEA/BOJ/ECB 官方发布日历采集")
    parser.add_argument("--output", default=str(OUTPUT_PATH))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    result = collect(Path(args.output), dry_run=args.dry_run)
    print(f"[official_release_calendar] {json.dumps(result, ensure_ascii=False)}")
    return 0 if result.get("candidates") else 1


if __name__ == "__main__":
    raise SystemExit(main())
