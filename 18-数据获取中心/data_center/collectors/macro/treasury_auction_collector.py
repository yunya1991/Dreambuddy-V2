"""Treasury auction collector — TreasuryDirect TA_WS securities/search（免 Key JSON）。

为 29 域流动性通道提供拍卖尾差与投标倍数：
    * tail_bp = (high − median) × 100（bp），Note/Bond 用 highYield/medianYield，
      Bill 用 highRate/medianRate，TIPS/FRN 用 highDiscountMargin/medianDiscountMargin；
    * bid_to_cover = 投标倍数；
    * long_supply_bn = 发行规模（十亿美元）。

sub_category=treasury_auction，metrics 数值键经 DalSink 通用路由各落一行 mm_metrics
（metric_name=tail_bp / bid_to_cover / long_supply_bn），29 域 MacroDalContext 直接读。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

_TA_WS_URL = "https://www.treasurydirect.gov/TA_WS/securities/search"
# 尾差候选字段对：按证券类型取首个非空对
_TAIL_PAIRS = (
    ("highYield", "medianYield"),
    ("highRate", "medianRate"),
    ("highDiscountMargin", "medianDiscountMargin"),
)


class TreasuryAuctionCollector(BaseCollector):
    source = "treasury"
    category = "macro"

    def is_available(self) -> bool:
        return True  # TA_WS 免 Key 端点始终可用

    def fetch(self, params: dict) -> list[DataRecord]:
        """采集近期拍卖结果。

        params:
            historical: True 拉全量历史（回填用，无日期过滤）；
                        False 默认最近 90 天（调度器日常轻量采集）。
            start_date / end_date: 可选 YYYY-MM-DD 覆盖默认窗口。
        """
        historical = bool(params.get("historical", False))
        start_date = params.get("start_date")
        end_date = params.get("end_date")
        if not historical and (start_date is None or end_date is None):
            end = datetime.now(timezone.utc).date()
            start_date = (end - timedelta(days=90)).isoformat()
            end_date = end.isoformat()

        items = self._search(start_date, end_date)
        # 按拍卖日升序：同日多拍卖时后者 upsert 覆盖前者（最新胜出，幂等）
        items.sort(key=lambda x: x.get("competitiveAuctionCloseDate") or "")
        records: list[DataRecord] = []
        for it in items:
            rec = self._to_record(it)
            if rec is not None:
                records.append(rec)
        return records

    def _search(self, start_date, end_date) -> list[dict]:
        params: dict = {"format": "json"}
        if start_date:
            params["startDate"] = start_date
        if end_date:
            params["endDate"] = end_date
        resp = requests.get(_TA_WS_URL, params=params, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []

    @staticmethod
    def _to_record(item: dict) -> DataRecord | None:
        close_date = (item.get("competitiveAuctionCloseDate") or "").strip()
        if not close_date:
            return None
        btc_str = (item.get("bidToCoverRatio") or "").strip()
        if not btc_str:
            return None
        # 取首个可用尾差字段对
        high = median = None
        for hi_key, med_key in _TAIL_PAIRS:
            h = (item.get(hi_key) or "").strip()
            m = (item.get(med_key) or "").strip()
            if h and m:
                try:
                    high, median = float(h), float(m)
                    break
                except ValueError:
                    high = median = None
        if high is None or median is None:
            return None
        try:
            close_dt = datetime.fromisoformat(close_date.replace("Z", "+00:00")).replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            return None
        tail_bp = round((high - median) * 100.0, 4)
        try:
            bid_to_cover = round(float(btc_str), 4)
        except ValueError:
            return None
        cusip = (item.get("cusip") or "").strip()
        metrics = {
            "tail_bp": tail_bp,
            "bid_to_cover": bid_to_cover,
            "date": close_dt.date().isoformat(),
            # key=cusip：stable_id 消歧（同日多场拍卖 dedupe_key 唯一），
            # DalSink 通用路由会跳过非数值的 key/date/security_term，不污染 mm_metrics
            "key": cusip,
        }
        offering = (item.get("offeringAmount") or "").strip()
        if offering:
            try:
                metrics["long_supply_bn"] = round(float(offering) / 1e9, 4)
            except ValueError:
                pass
        term = (item.get("securityTerm") or "").strip()
        if term:
            metrics["security_term"] = term  # 字符串：DalSink 通用路由自动跳过，仅留痕
        rec = DataRecord(
            source="treasury",
            category="macro",
            sub_category="treasury_auction",
            timestamp=close_dt.isoformat(),
            metrics=metrics,
            events=[],
            timeseries=[],
            raw={
                "cusip": item.get("cusip"),
                "security_type": item.get("securityType"),
                "security_term": term,
                "close_date": close_date,
                "high": high,
                "median": median,
                "bid_to_cover": bid_to_cover,
                "via": "ta_ws",
            },
        )
        validate_record(rec)
        return rec
