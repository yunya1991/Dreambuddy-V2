"""SEC EDGAR companyfacts 采集器 — 美股季度财报基本面（免 Key，XBRL 官方口径）。

为什么需要（SPEC-20261216-八维多资产类别真实维度 P0-B）：
``us_stock``（NVDA 等）的 C3/C6 需要**公司财报基本面**（用户硬约束：美股 C3 不得
退化为纯技术指标）。18 域既有 ``yfinance stock_financials`` 只有 4~5 个季度且未
进调度；SEC EDGAR ``companyfacts`` 是官方 XBRL 数据，单文件含全部历史季度，
可回填 ≥8 季并作为长历史替代源。

端点（2026-12-17 实测，NVDA 约 300KB）：
  ``https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json``
  SEC 要求 User-Agent 带联系方式，且限流 10 req/s；本采集器逐个 symbol 串行请求。

口径：
  * 季度 = duration 80~100 天的 us-gaap 事实；10-K 的年度值（350~400 天）不直接
    当季度，**Q4 = 年度值 − 已披露 Q1~Q3 之和**（按日期区间包含关系配对）；
  * 同一季度多次披露（后续 10-Q 的比较期重述）→ 保留**最早** ``filed`` 的一条：
    PIT 快照为首次披露时点，且避免重述把旧季度时间戳搬到新申报日、与当期季度在
    ``mm_metrics`` 主键 (source, sub_category, metric, timestamp) 上互相覆盖；
  * ``metrics['date']`` = 季度结束日；``metrics['filed']`` = SEC 申报日；
  * 派生指标：net/gross/operating margin（%），供 C6 估值维直接消费；
  * 默认 ``timestamp`` 用采集时刻（新鲜度门禁友好）；回填脚本按申报点重写
    （filed + 1d 12:00Z，PIT 保守）。

fail-open：网络/解析异常返回空列表，不抛异常。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
_HEADERS = {
    # SEC 要求可识别的 UA（含联系方式），否则 403
    "User-Agent": "DreamBuddy-DataCenter research@dreambuddy.local",
    "Accept-Encoding": "gzip, deflate",
}

# 首批美股龙头（P0-C 类别矩阵 us_stock 类内标的）
_CIK: dict[str, str] = {
    "NVDA": "0001045810",
    "AAPL": "0000320193",
    "MSFT": "0000789019",
    "TSLA": "0001318605",
    "GOOGL": "0001652044",
    "META": "0001326801",
}

# 指标 → us-gaap 标签优先级（后者覆盖前者，兼容收入确认准则切换）
_TAGS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ),
    "net_income": ("NetIncomeLoss",),
    "eps_diluted": ("EarningsPerShareDiluted",),
    "gross_profit": ("GrossProfit",),
    "operating_income": ("OperatingIncomeLoss",),
}

_QUARTER_MIN_DAYS = 80
_QUARTER_MAX_DAYS = 100
_ANNUAL_MIN_DAYS = 350
_ANNUAL_MAX_DAYS = 400
# 52/53 周财年（如 NVDA）季度起点与年度起点会差几天，配对时留容差
_TOLERANCE = timedelta(days=7)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _parse_day(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return datetime.strptime(str(text)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


class SecEdgarCompanyfactsCollector(BaseCollector):
    """SEC companyfacts → 季度基本面（revenue/net_income/eps/margins）。"""

    source = "sec_edgar"
    category = "finance"

    def is_available(self) -> bool:
        return True  # 官方公开端点，无需 Key

    def fetch(self, params: dict) -> list[DataRecord]:
        symbol = str(params.get("symbol", "")).upper()
        if symbol not in _CIK:
            return []
        history = bool(params.get("history"))
        try:
            facts = self._fetch_facts(_CIK[symbol])
        except Exception:  # noqa: BLE001  fail-open
            return []
        quarters = self._quarter_metrics(facts)
        if not quarters:
            return []
        dates = sorted(quarters)
        if not history:
            dates = dates[-1:]
        return [self._build_record(symbol, day, quarters[day]) for day in dates]

    # ------------------------------------------------------------------
    # 端点
    # ------------------------------------------------------------------
    @staticmethod
    def _fetch_facts(cik: str) -> dict:
        resp = requests.get(_URL.format(cik=cik), headers=_HEADERS, timeout=90)
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------
    # 季度序列
    # ------------------------------------------------------------------
    def _quarter_metrics(self, facts: dict) -> dict[str, dict]:
        """companyfacts → {季度结束日: {metric: value}}（含 Q4 派生与边际率）。"""
        gaap = (facts.get("facts") or {}).get("us-gaap") or {}
        per_metric: dict[str, dict[str, dict]] = {}
        for metric, tags in _TAGS.items():
            merged: dict[str, dict] = {}
            # 优先级低的标签先写，高的后写覆盖同季度值
            for tag in reversed(tags):
                merged.update(self._metric_entries(gaap.get(tag)))
            per_metric[metric] = merged

        days = sorted({d for series in per_metric.values() for d in series})
        out: dict[str, dict] = {}
        for day in days:
            item: dict = {}
            for metric, series in per_metric.items():
                entry = series.get(day)
                if entry is None:
                    continue
                item[metric] = entry["value"]
                item["filed"] = max(item.get("filed", ""), entry["filed"])
                item["form"] = entry["form"]
                item["fp"] = entry["fp"]
            revenue = item.get("revenue")
            if revenue:
                for name, key in (
                    ("net_margin_pct", "net_income"),
                    ("gross_margin_pct", "gross_profit"),
                    ("operating_margin_pct", "operating_income"),
                ):
                    value = item.get(key)
                    if value is not None:
                        item[name] = round(float(value) / float(revenue) * 100.0, 4)
            out[day] = item
        return out

    @staticmethod
    def _metric_entries(tag_facts: dict | None) -> dict[str, dict]:
        """单标签 facts → {季度结束日: {value, filed, form, fp}}（季度 + Q4 派生）。

        - 季度事实：duration 80~100 天；同季度多披露保留 ``filed`` 最新；
        - Q4：10-K 年度值（350~400 天）减落在同一区间内的 Q1~Q3 之和。
        """
        if not tag_facts:
            return {}
        units = tag_facts.get("units") or {}
        rows = next(iter(units.values()), []) if units else []

        quarters: dict[str, dict] = {}
        annuals: list[dict] = []
        for row in rows:
            start = _parse_day(row.get("start"))
            end = _parse_day(row.get("end"))
            value = row.get("val")
            if start is None or end is None or value is None:
                continue
            span = (end - start).days
            entry = {
                "start": start,
                "end": end,
                "value": float(value),
                "filed": str(row.get("filed") or "")[:10],
                "form": str(row.get("form") or ""),
                "fp": str(row.get("fp") or ""),
            }
            if _QUARTER_MIN_DAYS <= span <= _QUARTER_MAX_DAYS:
                key = end.isoformat()
                prev = quarters.get(key)
                # 同季度多次出现（首次 10-Q + 后续 10-Q 的比较期重述）→ 保留**最早**
                # 申报：① PIT 快照为首次披露时点；② 避免重述把旧季度时间戳搬到新
                # 申报日，与当期季度同 ts 在 mm_metrics 主键上互相覆盖。
                if prev is None or entry["filed"] < prev["filed"]:
                    quarters[key] = entry
            elif _ANNUAL_MIN_DAYS <= span <= _ANNUAL_MAX_DAYS and entry["form"] == "10-K":
                annuals.append(entry)

        # Q4 派生：年度值 − 区间内三个季度值（52/53 周财年留 7 天容差）
        for annual in annuals:
            inner = [
                q
                for q in quarters.values()
                if q["start"] >= annual["start"] - _TOLERANCE and q["end"] < annual["end"]
            ]
            inner.sort(key=lambda q: q["end"])
            if len(inner) != 3:
                continue
            covered = sum(q["value"] for q in inner)
            key = annual["end"].isoformat()
            if key in quarters:
                continue
            quarters[key] = {
                "start": inner[-1]["end"],
                "end": annual["end"],
                "value": annual["value"] - covered,
                "filed": annual["filed"],
                "form": annual["form"],
                "fp": "Q4",
            }

        return {
            key: {
                "value": entry["value"],
                "filed": entry["filed"],
                "form": entry["form"],
                "fp": entry["fp"],
            }
            for key, entry in quarters.items()
        }

    # ------------------------------------------------------------------
    # 记录
    # ------------------------------------------------------------------
    @staticmethod
    def _build_record(symbol: str, day: str, item: dict) -> DataRecord:
        metrics: dict = {"date": day}
        for key, value in item.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                metrics[key] = float(value)
            elif isinstance(value, str):
                metrics[key] = value
        rec = DataRecord(
            source="sec_edgar",
            category="finance",
            sub_category=f"SEC_FUNDAMENTALS_{symbol}",
            timestamp=_now_iso(),
            metrics=metrics,
            events=[],
            timeseries=[],
            raw={"source": "data.sec.gov/companyfacts", "symbol": symbol, "date": day},
        )
        validate_record(rec)
        return rec
