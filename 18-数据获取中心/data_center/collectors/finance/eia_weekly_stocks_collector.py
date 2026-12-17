"""EIA 周度石油库存采集器 — EIA 官方公开 HTML 表格（免 API Key）。

为什么需要（SPEC-20261216-八维多资产类别真实维度 P0-A 核验结论）：
18 域原以 FRED ``WCESTUS1`` / ``WGTSTUS1`` 两个周频序列做能源 C3（原油/汽油库存），
但 2026-12-17 实测 ``fredgraph.csv`` 对这两个 id 返回 404（FRED 已下线该 EIA 序列），
调度任务长期静默产出 0 行。改用 EIA 官方 ``LeafHandler.ashx`` 周度表格（1989 年起）。

口径：
  * 单位：千桶（thousand barrels），原样保留不换算；
  * ``metrics['date']`` = 表格周度截止日（周五），幂等去重键仍靠它；
  * 默认 ``timestamp`` 用采集时刻（新鲜度门禁友好，对齐 FRED 低频源约定）；
  * ``history=True`` 返回全量历史（回填用），timestamp 仍为采集时刻，实际落库
    时间戳由 19 回填脚本按发布点重写（PIT 保守）。

fail-open：网络/解析异常返回空列表，不抛异常。
"""

from __future__ import annotations

import re
import urllib.request
from datetime import datetime, timezone

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

_URL = "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s={series}&f=W"

_SERIES: dict[str, dict] = {
    "WCESTUS1": {
        "sub_category": "EIA_CRUDE_OIL_STOCKS",
        "label": "Weekly U.S. Ending Stocks excluding SPR of Crude Oil",
    },
    "WGTSTUS1": {
        "sub_category": "EIA_GASOLINE_STOCKS",
        "label": "Weekly U.S. Ending Stocks of Total Gasoline",
    },
}

_TAG_RE = re.compile(r"<[^>]+>")
_MONTH_RE = re.compile(r"(\d{4})-([A-Za-z]{3})")
_MONTHS = {
    m: i
    for i, m in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        start=1,
    )
}


def _text(raw: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", raw).replace("&nbsp;", " ")).strip()


def _num(raw: str) -> float | None:
    text = raw.replace(",", "").strip()
    if not text or text in ("-", "--"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


class EiaWeeklyStocksCollector(BaseCollector):
    """EIA 周度库存（原油不含战略储备 / 汽油总量），params.series 选择序列。"""

    source = "eia"
    category = "finance"

    def is_available(self) -> bool:
        return True  # 公开表格，无需 Key

    def fetch(self, params: dict) -> list[DataRecord]:
        series = params.get("series")
        keys = [str(series).upper()] if series else list(_SERIES)
        history = bool(params.get("history"))
        records: list[DataRecord] = []
        for key in keys:
            cfg = _SERIES.get(key)
            if cfg is None:
                continue
            try:
                html = self._fetch_html(key)
                rows = self._parse_weekly(html)
            except Exception:  # noqa: BLE001  fail-open：单序列失败不影响其他
                continue
            if not rows:
                continue
            if not history:
                rows = rows[-1:]
            for date_str, value in rows:
                records.append(self._build_record(cfg, date_str, value))
        return records

    @staticmethod
    def _fetch_html(series: str) -> str:
        req = urllib.request.Request(
            _URL.format(series=series),
            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"},
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            return resp.read().decode("utf-8", errors="ignore")

    @staticmethod
    def _parse_weekly(html: str) -> list[tuple[str, float]]:
        """HTML 周表 → [(ISO 日期, 千桶)]，升序。

        行结构：``<td>1989-Oct</td><td>10/06</td><td>318,394</td>...``，
        同一行内是同月的若干 (MM/DD, 值) 对；空单元格跳过。
        """
        out: dict[str, float] = {}
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
            cells = [_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
            if len(cells) < 3:
                continue
            match = _MONTH_RE.search(cells[0])
            if not match:
                continue
            year, month = int(match.group(1)), _MONTHS.get(match.group(2).title())
            if month is None:
                continue
            for i in range(1, len(cells) - 1, 2):
                day_txt, value_txt = cells[i], cells[i + 1]
                day_match = re.match(r"(\d{2})/(\d{2})", day_txt)
                if not day_match:
                    continue
                value = _num(value_txt)
                if value is None:
                    continue
                date_str = f"{year:04d}-{int(day_match.group(1)):02d}-{int(day_match.group(2)):02d}"
                out[date_str] = value
        return sorted(out.items())

    @staticmethod
    def _build_record(cfg: dict, date_str: str, value: float) -> DataRecord:
        rec = DataRecord(
            source="eia",
            category="finance",
            sub_category=cfg["sub_category"],
            timestamp=datetime.now(timezone.utc).astimezone().isoformat(),
            metrics={"stocks_kbbl": value, "date": date_str},
            events=[],
            timeseries=[],
            raw={"source": "eia.gov", "series": cfg["label"], "date": date_str},
        )
        validate_record(rec)
        return rec
