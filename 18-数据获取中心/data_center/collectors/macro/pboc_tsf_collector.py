"""中国人民银行社会融资规模官方表采集（增量/存量）。

只保存官方表中的 aggregate 值与存量增速，不把流量和存量混算。旧年页面可能同时
提供 HTM/XLS/XLSX/PDF，优先 HTM；XLS 需要 xlrd，缺失时明确报错。附件没有独立
发布日期时 release_date=None，timestamp 仅表示参考期起点，不冒充发布日期。
"""

from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from bs4 import BeautifulSoup

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

PBOC_TSF_INDEX = "https://www.pbc.gov.cn/diaochatongjisi/116219/116319/2026ntjsj/shrzgm/index.html"
RAW_DIR = Path(__file__).resolve().parents[2] / "raw" / "pboc_tsf"
_PERIOD_RE = re.compile(r"^(20\d{2})\.(\d{1,2})$")
_CST = ZoneInfo("Asia/Shanghai")


def _text(value) -> str:
    if value is None or pd.isna(value):
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _number(value) -> float | None:
    text = _text(value).replace(",", "")
    if not text or text in {"-", "—", "--"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _period(value) -> str | None:
    match = _PERIOD_RE.fullmatch(_text(value))
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return None
    return f"{year:04d}-{month:02d}-01"


def _official_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {"pbc.gov.cn", "www.pbc.gov.cn"}:
        raise ValueError("社融表必须使用 PBOC 官方 HTTPS 地址")
    return url


def discover_table_urls(index_html: str | bytes, index_url: str) -> list[str]:
    """从年度社融页发现增量/存量附件，按 htm > xlsx > xls 选择。"""
    soup = BeautifulSoup(index_html, "html.parser")
    groups: dict[str, list[tuple[int, str]]] = {}
    priority = {".htm": 0, ".xlsx": 1, ".xls": 2}
    for anchor in soup.select("a[href]"):
        url = urljoin(index_url, anchor["href"])
        suffix = Path(urlsplit(url).path).suffix.lower()
        if suffix not in priority or urlsplit(url).hostname not in {"pbc.gov.cn", "www.pbc.gov.cn"}:
            continue
        context = anchor.parent
        title = ""
        for _ in range(4):
            if context is None:
                break
            text = context.get_text(" ", strip=True)
            if "社会融资规模增量" in text:
                title = "flow"
                break
            if "社会融资规模存量" in text:
                title = "stock"
                break
            context = context.parent
        if title:
            groups.setdefault(title, []).append((priority[suffix], url))
    return [min(candidates)[1] for _, candidates in groups.items()]


def _table_note(table: pd.DataFrame) -> str:
    notes: list[str] = []
    started = False
    for value in table.iloc[:, 0]:
        text = _text(value)
        if text.startswith("注：") or text.startswith("注:"):
            started = True
        if started and text and text not in notes:
            notes.append(text)
    return "\n".join(notes)


def _record(
    *,
    series: str,
    value: float,
    period: str,
    unit: str,
    growth: float | None,
    source_url: str,
    payload_hash: str,
    note: str,
    release_date: str | None,
    orientation: str,
) -> DataRecord:
    methodology = hashlib.sha256(note.encode("utf-8")).hexdigest()[:12]
    timestamp = datetime.fromisoformat(period).replace(tzinfo=_CST).isoformat()
    metrics = {
        "value": value,
        "actual": value,
        "series": series,
        "date": period,
        "key": series,
        "reference_period": period,
        "unit": unit,
        "methodology_version": methodology,
    }
    if growth is not None:
        metrics["growth_yoy_pct"] = growth
    if release_date:
        metrics["release_date"] = release_date
    record = DataRecord(
        source="pboc",
        category="macro",
        sub_category="china_tsf",
        timestamp=timestamp,
        metrics=metrics,
        events=[],
        timeseries=[],
        raw={
            "source_url": source_url,
            "raw_sha256": payload_hash,
            "table_note": note,
            "methodology_version": methodology,
            "release_date": release_date,
            "timestamp_basis": "reference_period_start_not_release_date",
            "orientation": orientation,
        },
    )
    validate_record(record)
    return record


def _records_from_table(
    table: pd.DataFrame,
    *,
    source_url: str,
    payload_hash: str,
    release_date: str | None,
) -> list[DataRecord]:
    table_text = " ".join(_text(value) for value in table.to_numpy().flat)
    if "社会融资规模增量" in table_text:
        series, aggregate = "actual_flow", "社会融资规模增量"
    elif "社会融资规模存量" in table_text:
        series, aggregate = "actual_stock", "社会融资规模存量"
    else:
        return []
    unit = "cny_trillion" if "单位：万亿元人民币" in table_text else "cny_100m"
    note = _table_note(table)

    month_cells: list[tuple[int, int, str]] = []
    for row in range(table.shape[0]):
        period = _period(table.iat[row, 0])
        if period:
            month_cells.append((row, 0, period))
    if month_cells:
        first_data_row = min(row for row, _, _ in month_cells)
        aggregate_columns: list[int] = []
        for row in range(first_data_row):
            for col in range(1, table.shape[1]):
                cell = _text(table.iat[row, col])
                if aggregate in cell and "统计表" not in cell:
                    aggregate_columns.append(col)
        if not aggregate_columns:
            raise ValueError("PBOC 行向表缺少 aggregate 列")
        value_col = aggregate_columns[-1]
        records = []
        for row, _, period in month_cells:
            value = _number(table.iat[row, value_col])
            if value is None:
                continue
            records.append(
                _record(
                    series=series,
                    value=value,
                    period=period,
                    unit=unit,
                    growth=None,
                    source_url=source_url,
                    payload_hash=payload_hash,
                    note=note,
                    release_date=release_date,
                    orientation="rows",
                )
            )
        return records

    aggregate_row = None
    for row in range(table.shape[0]):
        if aggregate not in _text(table.iat[row, 0]):
            continue
        if any(_number(table.iat[row, col]) is not None for col in range(1, table.shape[1])):
            aggregate_row = row
            break
    if aggregate_row is None:
        raise ValueError("PBOC 列向表缺少 aggregate 行")
    header_row = None
    header_periods: dict[int, str] = {}
    for row in range(aggregate_row):
        periods = {
            col: period
            for col in range(1, table.shape[1])
            if (period := _period(table.iat[row, col]))
        }
        if len(periods) > len(header_periods):
            header_row, header_periods = row, periods
    if header_row is None:
        raise ValueError("PBOC 列向表缺少月份表头")

    records: dict[str, DataRecord] = {}
    growth_values: dict[str, float] = {}
    for col, period in header_periods.items():
        value = _number(table.iat[aggregate_row, col])
        if period in records:
            if (
                col < table.shape[1]
                and "增速" in _text(table.iat[header_row + 1, col])
                and value is not None
            ):
                growth_values[period] = value
            continue
        if value is None:
            continue
        records[period] = _record(
            series=series,
            value=value,
            period=period,
            unit=unit,
            growth=None,
            source_url=source_url,
            payload_hash=payload_hash,
            note=note,
            release_date=release_date,
            orientation="columns",
        )
    for period, growth in growth_values.items():
        records[period].metrics["growth_yoy_pct"] = growth
    return list(records.values())


def _records_from_tables(
    tables: list[pd.DataFrame],
    *,
    source_url: str,
    payload_hash: str,
    release_date: str | None,
) -> list[DataRecord]:
    records: list[DataRecord] = []
    for table in tables:
        records.extend(
            _records_from_table(
                table,
                source_url=source_url,
                payload_hash=payload_hash,
                release_date=release_date,
            )
        )
    if not records:
        raise ValueError("PBOC 附件未解析到社融 aggregate 数据")
    records.sort(key=lambda record: (record.metrics["reference_period"], record.metrics["series"]))
    return records


def records_from_html(
    payload: bytes | str, *, source_url: str, release_date: str | None = None
) -> list[DataRecord]:
    raw = payload.encode("utf-8") if isinstance(payload, str) else payload
    source = io.BytesIO(raw) if isinstance(payload, bytes) else io.StringIO(payload)
    tables = pd.read_html(source, header=None)
    return _records_from_tables(
        tables,
        source_url=_official_url(source_url),
        payload_hash=hashlib.sha256(raw).hexdigest(),
        release_date=release_date,
    )


def records_from_excel(
    payload: bytes, *, source_url: str, release_date: str | None = None
) -> list[DataRecord]:
    try:
        sheets = pd.read_excel(io.BytesIO(payload), sheet_name=None, header=None)
    except ImportError as exc:
        raise ValueError("旧 XLS 解析需要 xlrd，或改用同一官方表的 HTM") from exc
    return _records_from_tables(
        list(sheets.values()),
        source_url=_official_url(source_url),
        payload_hash=hashlib.sha256(payload).hexdigest(),
        release_date=release_date,
    )


class PbocTsfCollector(BaseCollector):
    source = "pboc"
    category = "macro"

    def is_available(self) -> bool:
        return True

    def fetch(self, params: dict) -> list[DataRecord]:
        table_urls = list(params.get("table_urls") or [])
        if not table_urls:
            index_urls = params.get("index_urls") or [PBOC_TSF_INDEX]
            session = requests.Session()
            session.headers.update({"User-Agent": "Mozilla/5.0"})
            for index_url in index_urls:
                response = session.get(_official_url(index_url), timeout=60)
                response.raise_for_status()
                table_urls.extend(discover_table_urls(response.content, index_url))
        else:
            session = requests.Session()
            session.headers.update({"User-Agent": "Mozilla/5.0"})
        if not table_urls:
            raise ValueError("PBOC 页面未发现社融 HTM/XLS/XLSX 附件")

        archive_dir = Path(params.get("archive_dir") or self.config.get("archive_dir") or RAW_DIR)
        archive_dir.mkdir(parents=True, exist_ok=True)
        release_dates = params.get("release_dates") or {}
        records: list[DataRecord] = []
        for url in dict.fromkeys(table_urls):
            _official_url(url)
            response = session.get(url, timeout=60)
            response.raise_for_status()
            payload = response.content
            digest = hashlib.sha256(payload).hexdigest()
            suffix = Path(urlsplit(url).path).suffix.lower() or ".bin"
            target = archive_dir / f"{digest}{suffix}"
            if not target.exists():
                target.write_bytes(payload)
            release_date = release_dates.get(url)
            if release_date:
                datetime.strptime(release_date, "%Y-%m-%d")
            if suffix in {".htm", ".html"}:
                parsed = records_from_html(payload, source_url=url, release_date=release_date)
            elif suffix in {".xls", ".xlsx"}:
                parsed = records_from_excel(payload, source_url=url, release_date=release_date)
            else:
                raise ValueError(f"不支持的 PBOC 附件格式：{suffix}")
            records.extend(parsed)
        start_date = params.get("start_date")
        end_date = params.get("end_date")
        return [
            record
            for record in records
            if (not start_date or record.metrics["reference_period"] >= start_date)
            and (not end_date or record.metrics["reference_period"] <= end_date)
        ]
