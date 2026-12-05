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
import io
import json
import logging
import re
import urllib.request
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from data_center.collectors.macro.treasury_auction_collector import (
    TA_WS_UPCOMING_URL,
    upcoming_events,
)
from data_center.collectors.tradefin.macro_calendar_collector import SYMBOLS as MACRO_SYMBOLS

logger = logging.getLogger(__name__)

OUTPUT_PATH = Path(__file__).resolve().parents[2] / "events" / "official_release_calendar.jsonl"
HISTORY_OUTPUT_PATH = (
    Path(__file__).resolve().parents[2] / "events" / "official_release_calendar_history.jsonl"
)

ET = ZoneInfo("America/New_York")
CET = ZoneInfo("Europe/Berlin")
JST = ZoneInfo("Asia/Tokyo")

BEA_FULL_URL = "https://www.bea.gov/news/schedule/full"
BEA_NEXT_YEAR_URL = "https://www.bea.gov/news/schedule/next-year"
BOJ_URL = "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm"
ECB_URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
CENSUS_URL = "https://www.census.gov/economic-indicators/calendar-listview.html"
CENSUS_YEAR_URL = "https://www.census.gov/economic-indicators/calendar-listview-{year}.html"
BEA_ARCHIVE_URL = "https://www.bea.gov/news/archive"
BOJ_REFS_URL = "https://www.boj.or.jp/en/mopo/mpmsche_minu/m_ref/index.htm"
ECB_DECISION_YEAR_URL = (
    "https://www.ecb.europa.eu/press/govcdec/mopo/{year}/html/index_include.en.html"
)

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


def fetch_bytes(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 — 官方只读附件
        return resp.read()


def _text(html: str) -> str:
    """去脚本/样式/标签 → 归一空白文本（保留结构词序）。"""
    t = re.sub(r"<script[\s\S]*?</script>", " ", html)
    t = re.sub(r"<style[\s\S]*?</style>", " ", t)
    t = unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


def _event(
    event_id: str,
    ts: datetime,
    type_: str,
    subtype: str,
    title: str,
    url: str,
    *,
    status: str = "scheduled",
    time_precision: str = "minute",
) -> dict:
    iso = ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "event_id": event_id,
        "event_time": iso,
        "available_at": iso,
        "type": type_,
        "subtype": subtype,
        "status": status,
        "time_precision": time_precision,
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


def parse_census_retail(
    html: str, url: str = CENSUS_URL, *, status: str = "scheduled"
) -> list[dict]:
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
                status=status,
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


# ---------------------------------------------------------------- 历史档案
_BEA_ARCHIVE_DATE_RE = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+\d{1,2},\s+\d{4}"
)


def parse_bea_archive_filters(html: str) -> tuple[dict[int, str], str]:
    """BEA Drupal 表单的年份值会随当前年变化，必须每次从官网读取。"""
    soup = BeautifulSoup(html, "html.parser")
    years: dict[int, str] = {}
    year_select = soup.select_one('select[name="created_1"]')
    for option in year_select.select("option") if year_select else []:
        label = option.get_text(strip=True)
        if re.fullmatch(r"\d{4}", label) and option.get("value"):
            years[int(label)] = option["value"]
    product_select = soup.select_one('select[name="field_related_product_target_id"]')
    product = ""
    for option in product_select.select("option") if product_select else []:
        if option.get_text(strip=True) == "Gross Domestic Product":
            product = option.get("value") or ""
            break
    if not years or not product:
        raise ValueError("BEA archive 缺少年份或 GDP 产品过滤值")
    return years, product


def parse_bea_archive(html: str, archive_url: str) -> list[dict]:
    """BEA 官方 GDP 新闻档案：真实发布日期，状态为 archived，不代表原始预告。"""
    events: list[dict] = []
    soup = BeautifulSoup(html, "html.parser")
    for anchor in soup.select("a[href]"):
        title = anchor.get_text(" ", strip=True)
        if not title.lower().startswith("gross domestic product"):
            continue
        round_match = re.search(r"\((advance|second|third) estimate\)", title, re.I)
        if not round_match:
            continue
        container = anchor.find_parent("tr") or anchor.find_parent("div", class_="views-row")
        if container is None:
            container = anchor.parent.parent
        date_match = _BEA_ARCHIVE_DATE_RE.search(container.get_text(" ", strip=True))
        if not date_match:
            continue
        try:
            day = datetime.strptime(date_match.group(0), "%B %d, %Y").date()
        except ValueError:
            continue
        round_ = round_match.group(1).lower()
        ts = datetime(day.year, day.month, day.day, 8, 30, tzinfo=ET)
        release_url = urljoin("https://www.bea.gov", anchor["href"])
        event = _event(
            f"gdp:{day.isoformat()}:{round_}",
            ts,
            "gdp",
            round_,
            title,
            release_url,
            status="archived",
        )
        event["archive_url"] = archive_url
        events.append(event)
    events.sort(key=lambda event: event["event_time"])
    return events


def parse_ecb_decision_archive(html: str, archive_url: str) -> list[dict]:
    """ECB 年度决议 include 只有日期精度；不能用现行 14:15 反填历史时刻。"""
    events: list[dict] = []
    soup = BeautifulSoup(html, "html.parser")
    for dt_node in soup.select("dt[isoDate]"):
        iso_date = dt_node.get("isodate") or dt_node.get("isoDate") or ""
        try:
            day = datetime.strptime(iso_date, "%Y-%m-%d").date()
        except ValueError:
            continue
        dd = dt_node.find_next_sibling("dd")
        anchor = dd.select_one(".title a[href]") if dd else None
        release_url = (
            urljoin("https://www.ecb.europa.eu", anchor["href"]) if anchor else archive_url
        )
        ts = datetime(day.year, day.month, day.day, 0, 0, tzinfo=CET)
        event = _event(
            f"ecb:{day.isoformat()}",
            ts,
            "ecb",
            "decision_archive",
            f"ECB monetary policy decisions {day.isoformat()}（历史档案，日期精度）",
            release_url,
            status="archived",
            time_precision="date",
        )
        event["archive_url"] = archive_url
        events.append(event)
    events.sort(key=lambda event: event["event_time"])
    return events


_BOJ_SECTION_RE = re.compile(
    r"Scheduled Dates of Monetary Policy Meetings in\s+" r"(?:[A-Za-z]+(?:-[A-Za-z]+)?\s+)?(\d{4})"
)
_BOJ_ROW_RE = re.compile(
    r"^\s*(?:([A-Z][a-z]{2,4})\.?\s+(?:(\d{4})\s+)?)?"
    r"(\d{1,2})\s+\([^)]+\)"
    r"(?:\s*,\s*(?:([A-Z][a-z]{2,4})\.?\s+)?(\d{1,2})\s+\([^)]+\))?"
)


def boj_events_from_text(text: str, url: str) -> list[dict]:
    """BOJ 预告 PDF 文本：取会议最后一日，支持一日会议、跨月与2015部分年度。"""
    sections = list(_BOJ_SECTION_RE.finditer(text))
    events: dict[str, dict] = {}
    for index, section in enumerate(sections):
        year = int(section.group(1))
        end = sections[index + 1].start() if index + 1 < len(sections) else len(text)
        block = text[section.end() : end]
        current_month: int | None = None
        for line in block.splitlines():
            if re.match(r"^\s*Notes?:", line):
                break
            match = _BOJ_ROW_RE.match(line)
            if not match:
                continue
            first_month, _, first_day, second_month, second_day = match.groups()
            if first_month:
                current_month = _BOJ_MONTHS.get(first_month)
            if current_month is None:
                continue
            decision_month = current_month
            decision_day = int(first_day)
            if second_day:
                decision_day = int(second_day)
                if second_month:
                    decision_month = _BOJ_MONTHS.get(second_month, current_month)
                    current_month = decision_month
            try:
                day = datetime(year, decision_month, decision_day).date()
            except ValueError:
                continue
            ts = datetime(day.year, day.month, day.day, 0, 0, tzinfo=JST)
            events[day.isoformat()] = _event(
                f"boj:{day.isoformat()}",
                ts,
                "boj",
                "mpm_schedule_archive",
                f"BOJ Monetary Policy Meeting {day.isoformat()}（历史预告，日期精度）",
                url,
                status="archived",
                time_precision="date",
            )
    return [events[key] for key in sorted(events)]


def boj_pdf_text(payload: bytes) -> str:
    """提取官方 PDF 文本；缺 pypdf 时明确失败，不回退猜日期。"""
    try:
        import pypdf
    except ImportError as exc:
        raise RuntimeError("BOJ 历史 PDF 解析需要 pypdf") from exc
    reader = pypdf.PdfReader(io.BytesIO(payload))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


# ---------------------------------------------------------------- 主流程
def _append_events(events: dict[str, dict], output_path: Path) -> int:
    """按 event_id 幂等追加；返回实际新增行数。"""
    if not events:
        return 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    if output_path.is_file():
        with output_path.open("r", encoding="utf-8") as f:
            for line in f:
                try:
                    seen.add(json.loads(line).get("event_id") or "")
                except json.JSONDecodeError:
                    continue
    written = 0
    with output_path.open("a", encoding="utf-8") as f:
        for event_id, event in events.items():
            if event_id in seen:
                continue
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
            seen.add(event_id)
            written += 1
    return written


def collect(output_path: Path = OUTPUT_PATH, *, dry_run: bool = False) -> dict:
    """抓四源 → 事件列表 → 按 event_id 去重 append JSONL。单源失败不阻断。"""
    year = datetime.now(timezone.utc).year
    jobs = (
        ("census_retail", CENSUS_URL, lambda h: parse_census_retail(h)),
        ("bea_gdp_full", BEA_FULL_URL, lambda h: parse_bea_gdp(h, year)),
        ("bea_gdp_next", BEA_NEXT_YEAR_URL, lambda h: parse_bea_gdp(h, year + 1)),
        ("boj_mpm", BOJ_URL, parse_boj_mpm),
        ("ecb_gc", ECB_URL, parse_ecb_gc),
        (
            "treasury_upcoming",
            TA_WS_UPCOMING_URL,
            lambda payload: upcoming_events(json.loads(payload)),
        ),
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

    written = _append_events(uniq, output_path)
    return {
        "ok": not failed,
        "written": written,
        "candidates": len(uniq),
        "per_source": per_source,
        "failed_sources": failed,
        "output_path": str(output_path),
    }


def collect_history(
    start_year: int = 2015,
    end_year: int | None = None,
    *,
    sources: tuple[str, ...] = ("census", "bea", "boj", "ecb"),
    output_path: Path = HISTORY_OUTPUT_PATH,
    dry_run: bool = False,
) -> dict:
    """按官方历史页回填；scheduled/actual 不互填，缺失年份只登记 coverage_gaps。"""
    end_year = end_year or datetime.now(timezone.utc).year
    if start_year > end_year:
        raise ValueError("start_year 不能晚于 end_year")
    years = range(start_year, end_year + 1)
    events: list[dict] = []
    failed: list[str] = []
    per_source: dict[str, int] = {}
    gaps: list[dict] = []

    if "census" in sources:
        for year in years:
            if year < 2020:
                gaps.append(
                    {
                        "source": "census",
                        "year": year,
                        "reason": "official_year_page_unavailable_pre2020",
                    }
                )
                continue
            name = f"census_retail:{year}"
            url = CENSUS_YEAR_URL.format(year=year)
            try:
                parsed = parse_census_retail(fetch(url), url, status="archived")
                if not parsed:
                    raise ValueError("Census 年表无零售发布行")
            except Exception as exc:  # noqa: BLE001 — 单年失败隔离
                logger.warning("[official_calendar_history] %s 失败：%s", name, exc)
                failed.append(name)
                gaps.append({"source": "census", "year": year, "reason": "fetch_or_parse_failed"})
                continue
            per_source[name] = len(parsed)
            events.extend(parsed)

    if "bea" in sources:
        try:
            year_values, product = parse_bea_archive_filters(fetch(BEA_ARCHIVE_URL))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[official_calendar_history] BEA filters 失败：%s", exc)
            failed.append("bea_archive_filters")
            gaps.extend(
                {"source": "bea", "year": year, "reason": "archive_filters_unavailable"}
                for year in years
            )
        else:
            for year in years:
                name = f"bea_gdp:{year}"
                if year not in year_values:
                    gaps.append(
                        {"source": "bea", "year": year, "reason": "archive_year_unavailable"}
                    )
                    continue
                url = (
                    f"{BEA_ARCHIVE_URL}?field_related_product_target_id={product}"
                    f"&created_1={year_values[year]}"
                )
                try:
                    parsed = parse_bea_archive(fetch(url), url)
                    if not parsed:
                        raise ValueError("BEA 年档案无 GDP 发布行")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[official_calendar_history] %s 失败：%s", name, exc)
                    failed.append(name)
                    gaps.append({"source": "bea", "year": year, "reason": "fetch_or_parse_failed"})
                    continue
                per_source[name] = len(parsed)
                events.extend(parsed)

    if "boj" in sources:
        boj_events: list[dict] = []
        try:
            index_html = fetch(BOJ_REFS_URL)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[official_calendar_history] BOJ index 失败：%s", exc)
            failed.append("boj_schedule_index")
            gaps.extend(
                {"source": "boj", "year": year, "reason": "schedule_index_unavailable"}
                for year in years
            )
        else:
            soup = BeautifulSoup(index_html, "html.parser")
            for anchor in soup.select("a[href]"):
                title = anchor.get_text(" ", strip=True)
                if not title.startswith("Scheduled Dates of Monetary Policy Meetings in"):
                    continue
                covered = {int(value) for value in re.findall(r"\d{4}", title)}
                if not covered or not any(year in covered for year in years):
                    continue
                url = urljoin(BOJ_REFS_URL, anchor["href"])
                if not url.lower().endswith(".pdf"):
                    continue
                try:
                    parsed = boj_events_from_text(boj_pdf_text(fetch_bytes(url)), url)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[official_calendar_history] BOJ PDF 失败：%s", exc)
                    failed.append(f"boj_schedule_pdf:{url.rsplit('/', 1)[-1]}")
                    continue
                boj_events.extend(parsed)
            for year in years:
                name = f"boj_mpm:{year}"
                parsed_year = [
                    event for event in boj_events if event["event_id"].startswith(f"boj:{year}-")
                ]
                if parsed_year:
                    per_source[name] = len(parsed_year)
                    events.extend(parsed_year)
                    if year == 2015:
                        gaps.append(
                            {
                                "source": "boj",
                                "year": 2015,
                                "reason": "official_schedule_starts_2015_09",
                            }
                        )
                else:
                    gaps.append(
                        {"source": "boj", "year": year, "reason": "schedule_pdf_unavailable"}
                    )

    if "ecb" in sources:
        for year in years:
            name = f"ecb_decision:{year}"
            url = ECB_DECISION_YEAR_URL.format(year=year)
            try:
                parsed = parse_ecb_decision_archive(fetch(url), url)
                if not parsed:
                    raise ValueError("ECB 年度决议 include 为空")
            except Exception as exc:  # noqa: BLE001
                logger.warning("[official_calendar_history] %s 失败：%s", name, exc)
                failed.append(name)
                gaps.append({"source": "ecb", "year": year, "reason": "fetch_or_parse_failed"})
                continue
            per_source[name] = len(parsed)
            events.extend(parsed)

    events.sort(key=lambda event: event["event_time"])
    uniq = {event["event_id"]: event for event in events}
    result = {
        "ok": not failed,
        "candidates": len(uniq),
        "per_source": per_source,
        "failed_sources": failed,
        "coverage_gaps": gaps,
    }
    if dry_run:
        result["dry_run"] = True
        return result
    result["written"] = _append_events(uniq, output_path)
    result["output_path"] = str(output_path)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Census/BEA/BOJ/ECB 官方发布日历采集")
    parser.add_argument("--output")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--history", action="store_true", help="回填 2015 起官方历史档案")
    parser.add_argument("--start-year", type=int, default=2015)
    parser.add_argument("--end-year", type=int)
    parser.add_argument("--sources", default="census,bea,boj,ecb")
    args = parser.parse_args()
    if args.history:
        result = collect_history(
            args.start_year,
            args.end_year,
            sources=tuple(value.strip() for value in args.sources.split(",") if value.strip()),
            output_path=Path(args.output) if args.output else HISTORY_OUTPUT_PATH,
            dry_run=args.dry_run,
        )
    else:
        result = collect(
            Path(args.output) if args.output else OUTPUT_PATH,
            dry_run=args.dry_run,
        )
    print(f"[official_release_calendar] {json.dumps(result, ensure_ascii=False)}")
    return 0 if result.get("candidates") else 1


if __name__ == "__main__":
    raise SystemExit(main())
