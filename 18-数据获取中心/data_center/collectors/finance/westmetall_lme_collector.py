"""LME 库存与现货/3M 价差采集（westmetall 免费公开表格）。

数据：LME Copper/Zinc/Nickel 每日仓库库存（吨）、Cash-Settlement、3-month 价格。
可推导 3M-Cash 价差（contango / backwardation），服务 40 系统工业金属（XCU 等）
的库存周期与期限结构判断。

来源为公开 HTML 表格（无需 API Key），fail-open：任何异常返回空列表。
"""

from __future__ import annotations

import re
import urllib.request
from datetime import datetime, timezone

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

_URL = "https://www.westmetall.com/en/markdaten.php?action=table&field={field}"

_METALS: dict[str, dict] = {
    "cu": {"field": "LME_Cu_stock", "asset": "XCU", "sub_category": "LME_COPPER_STOCK"},
    "zn": {"field": "LME_Zn_stock", "asset": "XZN", "sub_category": "LME_ZINC_STOCK"},
    "ni": {"field": "LME_Ni_stock", "asset": "XNI", "sub_category": "LME_NICKEL_STOCK"},
}

_TAG_RE = re.compile(r"<[^>]+>")


def _text(raw: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", raw)).strip()


def _num(raw: str) -> float | None:
    raw = raw.strip().replace(",", "").replace(" ", "")
    if not raw or raw in ("-", "—", "n/a", "N/A"):
        return None
    try:
        return float(raw)
    except ValueError:
        return None


class WestmetallLmeCollector(BaseCollector):
    """LME 金属库存 + Cash/3M（默认铜/锌/镍，可经 params.metals 指定）。"""

    source = "westmetall_lme"
    category = "finance"

    def is_available(self) -> bool:
        return True  # 免费公开表格

    def fetch(self, params: dict) -> list[DataRecord]:
        metals = params.get("metals") or list(_METALS)
        records: list[DataRecord] = []
        for key in metals:
            cfg = _METALS.get(str(key).lower())
            if not cfg:
                continue
            try:
                html = self._fetch_html(cfg["field"])
                if params.get("history"):
                    rows = self._parse_history(html)
                else:
                    row = self._parse_latest(html)
                    rows = [row] if row else []
            except Exception:  # noqa: BLE001  fail-open：单金属失败不影响其他
                continue
            for row in rows:
                if row:
                    records.append(self._build_record(cfg, row))
        return records

    @staticmethod
    def _fetch_html(field: str) -> str:
        req = urllib.request.Request(
            _URL.format(field=field),
            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read().decode("utf-8", errors="ignore")

    @staticmethod
    def _parse_history(html: str) -> list[dict]:
        """解析全部有效行（页面按日期倒序，可能中途重复表头）。"""
        rows: list[dict] = []
        seen: set[str] = set()
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
            cells = [_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
            if len(cells) < 4:
                continue
            date_str = cells[0]
            if not date_str or date_str.lower() == "date":
                continue
            try:
                date = datetime.strptime(date_str, "%d. %B %Y").date().isoformat()
            except ValueError:
                continue
            stock = _num(cells[1])
            cash = _num(cells[2])
            three_month = _num(cells[3])
            if stock is None or cash is None or three_month is None or date in seen:
                continue
            seen.add(date)
            rows.append(
                {
                    "date": date,
                    "stock": stock,
                    "cash_settlement": cash,
                    "three_month": three_month,
                }
            )
        return rows

    @classmethod
    def _parse_latest(cls, html: str) -> dict | None:
        """取表格首个有效数据行，保持每日调度只上报最新一期。"""
        rows = cls._parse_history(html)
        return rows[0] if rows else None

    @staticmethod
    def _build_record(cfg: dict, row: dict) -> DataRecord:
        ts = datetime.now(timezone.utc).astimezone().isoformat()
        metrics = {
            "asset": cfg["asset"],
            "date": row["date"],
            "stock": row["stock"],
            "cash_settlement": row["cash_settlement"],
            "three_month": row["three_month"],
            # >0 contango（远月升水），<0 backwardation（现货紧张）
            "spread_3m_cash": round(row["three_month"] - row["cash_settlement"], 4),
        }
        rec = DataRecord(
            source="westmetall_lme",
            category="finance",
            sub_category=cfg["sub_category"],
            timestamp=ts,
            metrics=metrics,
            events=[],
            timeseries=[],
            raw={"source": "westmetall.com", "field": cfg["field"], "latest": row},
        )
        validate_record(rec)
        return rec
