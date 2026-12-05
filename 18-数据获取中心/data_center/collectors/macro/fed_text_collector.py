"""Fed 官方 FOMC 声明、纪要及 Board/NYFed 讲话原文采集。

只保存原文快照与扁平元数据；发言人角色来自官网明确头衔，不推断鹰鸽或情绪。
缺少精确发布时间时使用来源日期的 America/New_York 午夜，并标记 date_precision=date。
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record
from data_center.events.body_store import append_bodies, body_ref, make_body_id

logger = logging.getLogger(__name__)

FOMC_CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
FOMC_HISTORICAL_TEMPLATE = "https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm"
BOARD_SPEECHES_TEMPLATE = "https://www.federalreserve.gov/newsevents/{year}-speeches.htm"
NYFED_SPEECHES_URL = "https://www.newyorkfed.org/newsevents/speeches"
USER_AGENT = "DreamBuddyDataCenter/1.0 (official public text collector)"
ET = ZoneInfo("America/New_York")

_STATEMENT_PATH = re.compile(
    r"^/newsevents/pressreleases/monetary(?P<stamp>\d{8})a\.htm$", re.IGNORECASE
)
_MINUTES_PATH = re.compile(r"^/monetarypolicy/fomcminutes(?P<stamp>\d{8})\.htm$", re.IGNORECASE)
_BOARD_SPEECH_PATH = re.compile(
    r"^/newsevents/speech/[^/]*?(?P<stamp>\d{8})[a-z]?\.htm$", re.IGNORECASE
)
_REGIONAL_SPEECH_PATH = re.compile(
    r"^/newsevents/speeches/(?P<year>\d{4})/[a-z0-9_-]*?(?P<stamp>\d{6})/?$",
    re.IGNORECASE,
)
_LONG_DATE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)"
    r"\s+\d{1,2},?\s+\d{4}\b",
    re.IGNORECASE,
)
_RELEASE_TIME = re.compile(
    r"\bfor\s+release\s+at\s+(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*"
    r"(?P<ampm>a\.?\s?m\.?|p\.?\s?m\.?)(?:\s*(?:ET|EST|EDT))?",
    re.IGNORECASE,
)


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _official_url(href: str, base_url: str, hosts: set[str]) -> str:
    url = urljoin(base_url, href)
    parsed = urlsplit(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in hosts:
        return ""
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _date_from_stamp(stamp: str, fmt: str = "%Y%m%d") -> str:
    try:
        return datetime.strptime(stamp, fmt).date().isoformat()
    except ValueError:
        return ""


def _parse_long_date(value: str) -> str:
    match = _LONG_DATE.search(_clean(value))
    if not match:
        return ""
    raw = match.group(0)
    for fmt in ("%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    # Sept 是官网偶见写法，strptime 的 %b 在部分平台不接受。
    match = re.search(r"Sept\s+(\d{1,2}),?\s+(\d{4})", raw, re.IGNORECASE)
    if match:
        return date(int(match.group(2)), 9, int(match.group(1))).isoformat()
    return ""


def _entry_container(anchor) -> object:
    node = anchor
    for _ in range(6):
        parent = node.parent
        if parent is None or parent.name in {"[document]", "html", "body"}:
            break
        node = parent
        if node.select_one(".news__speaker, .speaker"):
            return node
    return anchor.parent or anchor


def _chair_flag(speaker: str) -> int:
    # Vice Chair / Former Chair 不是现任主席；不能靠标题或讲话主题猜测。
    without_exclusions = re.sub(
        r"\b(?:Vice|Former)\s+Chair(?:man)?\b", "", speaker, flags=re.IGNORECASE
    )
    return int(bool(re.search(r"\bChair(?:man)?\b", without_exclusions, re.IGNORECASE)))


def _document_item(
    *,
    url: str,
    day: str,
    document_type: str,
    title: str,
    speaker: str = "",
    role: str = "fomc",
    is_chair: int = 0,
    is_regional: int = 0,
    is_jackson_hole: int = 0,
) -> dict:
    return {
        "url": url,
        "date": day,
        "document_type": document_type,
        "title": title,
        "speaker": speaker,
        "role": role,
        "is_chair": int(is_chair),
        "is_regional": int(is_regional),
        "is_jackson_hole": int(is_jackson_hole),
    }


def discover_fomc_documents(html: str, base_url: str = FOMC_CALENDAR_URL) -> list[dict]:
    """从 FOMC 年度/日历页发现声明与纪要 HTML，排除 PDF 和实施说明。"""
    soup = BeautifulSoup(html or "", "html.parser")
    found: dict[tuple[str, str], dict] = {}
    for anchor in soup.find_all("a", href=True):
        url = _official_url(
            anchor["href"], base_url, {"federalreserve.gov", "www.federalreserve.gov"}
        )
        if not url:
            continue
        path = urlsplit(url).path
        for document_type, pattern in (
            ("statement", _STATEMENT_PATH),
            ("minutes", _MINUTES_PATH),
        ):
            match = pattern.fullmatch(path)
            if not match:
                continue
            day = _date_from_stamp(match.group("stamp"))
            if not day:
                continue
            item = _document_item(
                url=url,
                day=day,
                document_type=document_type,
                title=_clean(anchor.get_text(" ", strip=True)),
            )
            if document_type == "minutes":
                container = anchor.find_parent("p") or anchor.parent
                context = _clean(container.get_text(" ", strip=True)) if container else ""
                released = re.search(r"\bReleased\s+(.+)", context, re.IGNORECASE)
                if released:
                    published_date = _parse_long_date(released.group(1))
                    if published_date:
                        item["published_date"] = published_date
            found[(document_type, url)] = item
    return sorted(found.values(), key=lambda item: (item["date"], item["url"]))


def discover_board_speeches(html: str, *, base_url: str) -> list[dict]:
    """解析 Board 讲话；speaker 仅取 news__speaker，地点不作日期推断。"""
    soup = BeautifulSoup(html or "", "html.parser")
    found: dict[str, dict] = {}
    for anchor in soup.find_all("a", href=True):
        url = _official_url(
            anchor["href"], base_url, {"federalreserve.gov", "www.federalreserve.gov"}
        )
        if not url:
            continue
        match = _BOARD_SPEECH_PATH.fullmatch(urlsplit(url).path)
        if not match:
            continue
        day = _date_from_stamp(match.group("stamp"))
        if not day:
            continue
        container = _entry_container(anchor)
        speaker_node = container.select_one(".news__speaker")
        speaker = _clean(speaker_node.get_text(" ", strip=True)) if speaker_node else ""
        entry_text = _clean(container.get_text(" ", strip=True))
        is_chair = _chair_flag(speaker)
        found[url] = _document_item(
            url=url,
            day=day,
            document_type="speech",
            title=_clean(anchor.get_text(" ", strip=True)),
            speaker=speaker,
            role="chair" if is_chair else "board",
            is_chair=is_chair,
            is_jackson_hole=int("jackson hole" in entry_text.lower()),
        )
    return sorted(found.values(), key=lambda item: (item["date"], item["url"]))


def discover_regional_speeches(html: str, base_url: str = NYFED_SPEECHES_URL) -> list[dict]:
    """解析 NYFed 地区联储讲话索引；角色统一为 regional，不泛称 President。"""
    soup = BeautifulSoup(html or "", "html.parser")
    found: dict[str, dict] = {}
    for anchor in soup.find_all("a", href=True):
        url = _official_url(anchor["href"], base_url, {"newyorkfed.org", "www.newyorkfed.org"})
        if not url:
            continue
        match = _REGIONAL_SPEECH_PATH.fullmatch(urlsplit(url).path)
        if not match:
            continue
        day = _date_from_stamp(match.group("stamp"), "%y%m%d")
        if not day or day[:4] != match.group("year"):
            continue
        container = _entry_container(anchor)
        speaker_node = container.select_one(
            ".speaker, .news__speaker, [class$='__speaker'], [class*='speaker-name']"
        )
        speaker = _clean(speaker_node.get_text(" ", strip=True)) if speaker_node else ""
        found[url] = _document_item(
            url=url,
            day=day,
            document_type="speech",
            title=_clean(anchor.get_text(" ", strip=True)),
            speaker=speaker,
            role="regional",
            is_regional=1,
        )
    return sorted(found.values(), key=lambda item: (item["date"], item["url"]))


def _source_date(soup: BeautifulSoup, text: str, fallback_date: str) -> tuple[str, bool]:
    release = re.search(r"Release\s+Date\s*:\s*([^\n<|]+)", text, re.IGNORECASE)
    if release:
        day = _parse_long_date(release.group(1))
        if day:
            return day, True
    for node in soup.select("time[datetime], meta[property='article:published_time'][content]"):
        value = node.get("datetime") or node.get("content") or ""
        try:
            day = datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
            return day, True
        except ValueError:
            continue
    for selector in (".article__time", ".release-date", ".news__date", ".date"):
        node = soup.select_one(selector)
        if node:
            day = _parse_long_date(node.get_text(" ", strip=True))
            if day:
                return day, True
    return fallback_date, False


def _published_at(day: str, text: str, *, allow_release_time: bool) -> tuple[str, str]:
    source_day = date.fromisoformat(day)
    match = _RELEASE_TIME.search(text) if allow_release_time else None
    precision = "date"
    release_time = time.min
    if match:
        hour = int(match.group("hour"))
        minute = int(match.group("minute") or 0)
        ampm = re.sub(r"[^a-z]", "", match.group("ampm").lower())
        if 1 <= hour <= 12 and 0 <= minute <= 59 and ampm in {"am", "pm"}:
            hour = hour % 12 + (12 if ampm == "pm" else 0)
            release_time = time(hour, minute)
            precision = "minute"
    local = datetime.combine(source_day, release_time, tzinfo=ET)
    return local.astimezone(timezone.utc).isoformat(), precision


def extract_document(
    html: str,
    *,
    url: str,
    fallback_date: str,
    fallback_date_is_source: bool = False,
) -> dict:
    """抽取标题与正文；只有官网明确 release time 才提升到分钟精度。"""
    del url  # URL 日期由调用方作为 fallback_date 显式传入，避免隐式推断。
    soup = BeautifulSoup(html or "", "html.parser")
    title_meta = soup.select_one("meta[property='og:title'][content]")
    title_node = soup.select_one("#article h3") or soup.find("h1") or soup.find("title")
    title = _clean(title_meta.get("content", "")) if title_meta else ""
    if not title and title_node:
        title = _clean(title_node.get_text(" ", strip=True))
    full_text = _clean(soup.get_text(" ", strip=True))
    day, has_source_date = _source_date(soup, full_text, fallback_date)
    if fallback_date_is_source and day == fallback_date:
        has_source_date = True
    published_at, precision = _published_at(day, full_text, allow_release_time=has_source_date)

    for node in soup(["script", "nav", "style", "noscript"]):
        node.decompose()
    root = soup.find("main") or soup.find("article") or soup.select_one("#article")
    root = root or soup.select_one("#content") or soup.body or soup
    lines = [_clean(line) for line in root.get_text("\n", strip=True).splitlines()]
    content_text = "\n".join(line for line in lines if line)
    return {
        "title": title,
        "content_text": content_text,
        "date": day,
        "published_at": published_at,
        "date_precision": precision,
        "date_from_source": has_source_date,
    }


def _get_html(session, url: str) -> str:
    response = session.get(url, timeout=30)
    response.raise_for_status()
    payload = getattr(response, "content", b"")
    if payload:
        # Fed 页面常未在 HTTP header 声明 charset，requests 会误回退 Latin-1。
        return payload.decode("utf-8", errors="replace")
    return response.text


def resolve_window_start(params: dict, today: date | None = None) -> str:
    """解析采集起点：显式 start_date 优先，其次 lookback_days，默认当年 1 月 1 日。

    常驻调度进程的内存参数不会随日期滚动，静态 start_date 会过期；
    调度任务应传 lookback_days，由每次 fetch 按运行日重算。
    """
    explicit = params.get("start_date")
    if explicit:
        return str(explicit)
    current = today or datetime.now(ET).date()
    lookback = params.get("lookback_days")
    if lookback not in (None, ""):
        return (current - timedelta(days=int(lookback))).isoformat()
    return current.replace(month=1, day=1).isoformat()


class FedTextCollector(BaseCollector):
    """采集 Fed 官方原文；单索引或单文档失败均不影响其余文档。"""

    source = "federalreserve"
    category = "macro"

    def fetch(self, params: dict) -> list[DataRecord]:
        today = datetime.now(ET).date()
        start = date.fromisoformat(resolve_window_start(params, today))
        end = date.fromisoformat(params.get("end_date") or today.isoformat())
        if end < start:
            raise ValueError("end_date 不能早于 start_date")
        requested_type = params.get("type", "all")
        if requested_type not in {"all", "fomc", "speeches", "regional"}:
            return []

        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
        pending: list[dict] = []
        if requested_type in {"all", "fomc"}:
            pending.extend(self._fomc_index(session, start, end))
        if requested_type in {"all", "speeches"}:
            pending.extend(self._board_indexes(session, start, end))
        if requested_type in {"all", "regional"}:
            pending.extend(self._regional_index(session, start, end))

        records: list[DataRecord] = []
        bodies: list[dict] = []
        fetched_at = datetime.now(timezone.utc).isoformat()
        for item in pending:
            try:
                html = _get_html(session, item["url"])
                doc = extract_document(
                    html,
                    url=item["url"],
                    fallback_date=item.get("published_date") or item["date"],
                    fallback_date_is_source=bool(item.get("published_date")),
                )
                if item["document_type"] == "minutes" and not doc["date_from_source"]:
                    logger.warning("FOMC 纪要缺少来源发布日期，跳过: %s", item["url"])
                    continue
                if not start.isoformat() <= doc["date"] <= end.isoformat():
                    continue
                if not doc["title"] or not doc["content_text"]:
                    continue
                record, body = self._record_and_body(item, doc, fetched_at)
                records.append(record)
                bodies.append(body)
            except Exception as exc:  # noqa: BLE001 — 单文档失败必须隔离
                logger.warning("Fed 原文文档抓取/解析失败 %s: %s", item["url"], exc)

        if bodies:
            body_path = params.get("body_path") or self.config.get("body_path")
            if body_path:
                append_bodies(bodies, path=body_path)
            else:
                append_bodies(bodies)
        records.sort(key=lambda rec: (rec.timestamp, rec.metrics["key"]))
        return records

    def _fomc_index(self, session, start: date, end: date) -> list[dict]:
        urls: list[str] = []
        for year in range(start.year, end.year + 1):
            url = FOMC_HISTORICAL_TEMPLATE.format(year=year) if year <= 2020 else FOMC_CALENDAR_URL
            if url not in urls:
                urls.append(url)
        items = []
        minutes_start = start - timedelta(days=31)
        for index_url in urls:
            try:
                html = _get_html(session, index_url)
            except Exception as exc:  # noqa: BLE001 — 单年度失败不影响其他来源
                logger.warning("FOMC 日历抓取失败 %s: %s", index_url, exc)
                continue
            for item in discover_fomc_documents(html, base_url=index_url):
                item["index_url"] = index_url
                item["origin"] = "federalreserve"
                published_date = item.get("published_date")
                day = date.fromisoformat(published_date or item["date"])
                lower = (
                    start if published_date or item["document_type"] != "minutes" else minutes_start
                )
                if lower <= day <= end:
                    items.append(item)
        return items

    def _board_indexes(self, session, start: date, end: date) -> list[dict]:
        items = []
        for year in range(start.year, end.year + 1):
            index_url = BOARD_SPEECHES_TEMPLATE.format(year=year)
            try:
                html = _get_html(session, index_url)
            except Exception as exc:  # noqa: BLE001 — 单年份失败隔离
                logger.warning("Fed Board 讲话索引抓取失败 %s: %s", index_url, exc)
                continue
            for item in discover_board_speeches(html, base_url=index_url):
                if start.isoformat() <= item["date"] <= end.isoformat():
                    item["index_url"] = index_url
                    item["origin"] = "federalreserve"
                    items.append(item)
        return items

    def _regional_index(self, session, start: date, end: date) -> list[dict]:
        try:
            html = _get_html(session, NYFED_SPEECHES_URL)
        except Exception as exc:  # noqa: BLE001
            logger.warning("NYFed 讲话索引抓取失败: %s", exc)
            return []
        items = []
        for item in discover_regional_speeches(html):
            if start.isoformat() <= item["date"] <= end.isoformat():
                item["index_url"] = NYFED_SPEECHES_URL
                item["origin"] = "newyorkfed"
                items.append(item)
        return items

    @staticmethod
    def _record_and_body(item: dict, doc: dict, fetched_at: str) -> tuple[DataRecord, dict]:
        source = item["origin"]
        published_at = doc["published_at"]
        title = doc["title"] or item["title"]
        body_id = make_body_id(source, item["url"], published_at)
        metrics = {
            "key": item["url"],
            "date": doc["date"],
            "document_type": item["document_type"],
            "title": title,
            "body_ref": body_ref(body_id),
            "role": item["role"],
            "speaker": item["speaker"],
            "is_chair": int(item["is_chair"]),
            "is_regional": int(item["is_regional"]),
            "is_jackson_hole": int(item["is_jackson_hole"]),
            "date_precision": doc["date_precision"],
        }
        record = DataRecord(
            source=source,
            category="macro",
            sub_category="fed_text",
            timestamp=published_at,
            metrics=metrics,
            events=[],
            timeseries=[],
            raw={
                "source_url": item["url"],
                "index_url": item["index_url"],
                "date_precision": doc["date_precision"],
            },
        )
        validate_record(record)
        body = {
            "id": body_id,
            "source": source,
            "url": item["url"],
            "title": title,
            "content_text": doc["content_text"],
            "date_published": published_at,
            "fetched_at": fetched_at,
            "fetch_ok": True,
            "lang": "en",
        }
        return record, body
