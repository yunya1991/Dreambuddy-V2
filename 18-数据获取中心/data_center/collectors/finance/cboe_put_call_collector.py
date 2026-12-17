"""CBOE 市场级 Put/Call 比率采集器 — 公开 CSV + 每日统计页（免 Key）。

为什么需要（SPEC-20261216-八维多资产类别真实维度 P0-B）：
``us_index``（US500）的 C2 情绪维在首期没有任何 own 源（VIX 属 C8 公共风险因子，
禁止当作指数 C2）。CBOE 官方 put/call 比率是最贴近"指数期权情绪"的免费长历史
own 源，回填后可达 ≥250 交易日门槛。

两个互补端点（2026-12-17 实测）：
  * 历史 CSV ``cdn.cboe.com/resources/options/volume_and_call_put_ratios/{key}pc.csv``：
    2006-11-01 起，**止于 2019-10-04**（CBOE 已停止更新该文件，切勿当成最新源）；
  * 每日统计页 ``www.cboe.com/us/options/market_statistics/daily/?dt=YYYY-MM-DD``：
    服务端内嵌 JSON（TOTAL/INDEX/ETP/EQUITY PUT/CALL RATIO），用于增量采集与
    2019-10 之后缺口的逐日回填。

口径：
  * 比率为无量纲比值；CSV 另含 calls/puts/total 成交量（单位：张合约）；
  * ``metrics['date']`` = 交易日（美东收盘后统计）；
  * 默认 ``timestamp`` 用采集时刻（新鲜度门禁友好，对齐 COT/EIA 低频源约定），
    回填脚本按发布点重写（交易日 + 1d 12:00Z，PIT 保守）。

fail-open：网络/解析异常返回空列表，不抛异常。
"""

from __future__ import annotations

import csv
import io
import re
import urllib.request
from datetime import datetime, timezone

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

_CSV_URL = "https://cdn.cboe.com/resources/options/volume_and_call_put_ratios/{key}pc.csv"
_PAGE_URL = "https://www.cboe.com/us/options/market_statistics/daily/"

# key 同时是 CSV 文件名前缀与调度产品名
PRODUCTS: dict[str, dict] = {
    "total": {
        "sub_category": "CBOE_TOTAL_PUT_CALL",
        "page_name": "TOTAL PUT/CALL RATIO",
    },
    "index": {
        "sub_category": "CBOE_INDEX_PUT_CALL",
        "page_name": "INDEX PUT/CALL RATIO",
    },
    "equity": {
        "sub_category": "CBOE_EQUITY_PUT_CALL",
        "page_name": "EQUITY PUT/CALL RATIO",
    },
    "etp": {
        "sub_category": "CBOE_ETP_PUT_CALL",
        "page_name": "EXCHANGE TRADED PRODUCTS PUT/CALL RATIO",
    },
}

_MONTHS = {
    m: i
    for i, m in enumerate(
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

# 每日页内嵌 RSC payload 形如：\"name\":\"TOTAL PUT/CALL RATIO\",\"value\":\"1.01\"
# （反斜杠是 HTML 里的字面转义，解析前统一把 \" 还原成 " 再匹配）
_RATIO_RE = re.compile(r'"name":"([^"]{1,80})","value":"(-?[0-9.]+)"')
_PAGE_DATE_RE = re.compile(r'value="(\d{1,2}) ([A-Z][a-z]+) (\d{4})"')

_HEADER = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _num(raw: str) -> float | None:
    text = str(raw).replace(",", "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


class CboePutCallCollector(BaseCollector):
    """CBOE put/call 比率（total/index/equity/etp），CSV 历史 + 每日页增量。"""

    source = "cboe"
    category = "finance"

    def is_available(self) -> bool:
        return True  # 公开端点，无需 Key

    def fetch(self, params: dict) -> list[DataRecord]:
        product = params.get("product")
        keys = [str(product).lower()] if product else list(PRODUCTS)
        keys = [k for k in keys if k in PRODUCTS]
        day = params.get("date")
        records: list[DataRecord] = []
        if params.get("history"):
            for key in keys:
                try:
                    rows = self._parse_csv(self._fetch_csv(key))
                except Exception:  # noqa: BLE001  fail-open：单产品失败不影响其他
                    continue
                for date_str, metrics in rows:
                    records.append(self._build_record(PRODUCTS[key], date_str, metrics))
            return records
        # 增量：四类比率在同一张每日统计页内，只抓一次页面
        try:
            page_date, ratios = self._parse_page(self._fetch_page(day))
        except Exception:  # noqa: BLE001  fail-open
            return []
        if page_date is None:
            return []
        for key in keys:
            cfg = PRODUCTS[key]
            if cfg["page_name"] in ratios:
                records.append(
                    self._build_record(cfg, page_date, {"pc_ratio": ratios[cfg["page_name"]]})
                )
        return records

    # ------------------------------------------------------------------
    # 端点
    # ------------------------------------------------------------------
    @staticmethod
    def _fetch_csv(key: str) -> str:
        req = urllib.request.Request(_CSV_URL.format(key=key), headers=_HEADER)
        with urllib.request.urlopen(req, timeout=45) as resp:
            return resp.read().decode("utf-8", errors="ignore")

    @staticmethod
    def _fetch_page(day: str | None) -> str:
        url = _PAGE_URL if not day else f"{_PAGE_URL}?dt={day}"
        req = urllib.request.Request(url, headers=_HEADER)
        with urllib.request.urlopen(req, timeout=45) as resp:
            return resp.read().decode("utf-8", errors="ignore")

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_csv(text: str) -> list[tuple[str, dict]]:
        """CSV 文本 → [(ISO 日期, {calls,puts,total_volume,pc_ratio})]，升序。

        前两行是免责声明，表头为 ``DATE,CALLS,PUTS,TOTAL,P/C Ratio``；
        列值可能带空格（后期行 ``10/04/2019, 2175006, ...``）。
        """
        out: dict[str, dict] = {}
        reader = csv.reader(io.StringIO(text))
        for row in reader:
            if not row or len(row) < 5:
                continue
            head = row[0].strip().upper()
            if head == "DATE":
                continue
            day = CboePutCallCollector._us_date(head)
            if day is None:
                continue
            calls = _num(row[1])
            puts = _num(row[2])
            total = _num(row[3])
            ratio = _num(row[4])
            metrics: dict = {}
            if calls is not None:
                metrics["calls"] = calls
            if puts is not None:
                metrics["puts"] = puts
            if total is not None:
                metrics["total_volume"] = total
            if ratio is not None:
                metrics["pc_ratio"] = ratio
            if metrics:
                out[day] = metrics
        return sorted(out.items())

    @staticmethod
    def _us_date(text: str) -> str | None:
        """``MM/DD/YYYY`` → ``YYYY-MM-DD``。"""
        parts = text.strip().split("/")
        if len(parts) != 3:
            return None
        try:
            month, day, year = (int(p) for p in parts)
            return f"{year:04d}-{month:02d}-{day:02d}"
        except ValueError:
            return None

    @staticmethod
    def _parse_page(html: str) -> tuple[str | None, dict[str, float]]:
        """每日统计页 → (ISO 日期, {page_name: ratio})。

        日期取自日期选择框 ``value="16 December 2026"``；比率取自内嵌 RSC payload。
        非交易日页面无比率（返回空 dict，调用方跳过）。
        """
        day = None
        match = _PAGE_DATE_RE.search(html)
        if match:
            month = _MONTHS.get(match.group(2))
            if month is not None:
                day = f"{int(match.group(3)):04d}-{month:02d}-{int(match.group(1)):02d}"
        ratios: dict[str, float] = {}
        for name, value in _RATIO_RE.findall(html.replace('\\"', '"')):
            val = _num(value)
            if val is not None:
                ratios[name] = val
        return day, ratios

    @staticmethod
    def _build_record(cfg: dict, date_str: str, metrics: dict) -> DataRecord:
        rec = DataRecord(
            source="cboe",
            category="finance",
            sub_category=cfg["sub_category"],
            timestamp=_now_iso(),
            metrics={"date": date_str, **metrics},
            events=[],
            timeseries=[],
            raw={"source": "cboe.com", "product": cfg["sub_category"], "date": date_str},
        )
        validate_record(rec)
        return rec
