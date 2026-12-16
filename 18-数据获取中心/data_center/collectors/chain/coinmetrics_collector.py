"""Coin Metrics 社区 API 市值采集 — 为估值 v2 补长历史市值（P0-B）。

背景：DAL 的 ``chart_<coin_id>`` 只有近一百多天（15 分钟粒度）行情，导致
``vertical_mc`` / ``mc_tvl`` 的纵向分位只有十几个周点（``short_history``）。
Coin Metrics 提供日频 ``CapMrktCurUSD``（流通市值），可回溯到资产上线日期。

硬规则：
* 写入独立子类 ``mcap_hist_<coin_id>``（source=coinmetrics），**不得**写
  ``chart_<coin_id>``，否则会改旧 ``valuation_percentile`` 与 BTC 面板；
* 只采市值，不采成交量（不得用交易所成交量冒充链上转移额）；
* 社区 API 权限受限：SOL 返回 403，因此映射表不登记它，也不降级到其他源。

fail-open：网络/HTTP 异常统一返回空列表（429 抛 RateLimitError 由上层决定）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record
from data_center.core.errors import RateLimitError

_BASE = "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics"
_PAGE_SIZE = 10000
_MAX_PAGES = 5
_DEFAULT_START = "2009-01-01"

# coin_id（对齐 chart_<coin_id> 的 CoinGecko id）→ Coin Metrics asset。
# SOL 在社区 API 返回 403，缺失即视为无权限，不用其他源顶替。
ASSET_BY_COIN_ID: Dict[str, str] = {
    "bitcoin": "btc",
    "ethereum": "eth",
    "uniswap": "uni",
    "aave": "aave",
}


class CoinMetricsCollector(BaseCollector):
    source = "coinmetrics"
    category = "coin"

    def is_available(self) -> bool:
        return True

    def fetch(self, params: dict) -> List[DataRecord]:
        if params.get("route") != "mcap_hist":
            return []
        coin_id = str(params.get("coin_id") or "").strip().lower()
        try:
            return self._fetch_mcap_history(
                coin_id,
                start_time=params.get("start_time"),
                end_time=params.get("end_time"),
            )
        except RateLimitError:
            raise
        except Exception:
            return []

    @staticmethod
    def _get(url: str, timeout: int = 30) -> Any:
        resp = requests.get(url, timeout=timeout)
        if resp.status_code == 429:
            raise RateLimitError(f"Coin Metrics 429 限流: {url}")
        if not resp.ok:
            raise RuntimeError(f"Coin Metrics HTTP {resp.status_code}: {url}")
        return resp.json()

    @staticmethod
    def _day(value: Any) -> Optional[str]:
        text = str(value or "").strip()
        if len(text) < 10 or text[4] != "-":
            return None
        return text[:10]

    @staticmethod
    def _number(value: Any) -> Optional[float]:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if number != number or number in (float("inf"), float("-inf")) or number <= 0:
            return None
        return number

    def _fetch_mcap_history(
        self,
        coin_id: str,
        *,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> List[DataRecord]:
        asset = ASSET_BY_COIN_ID.get(coin_id)
        if not asset:
            return []
        url = (
            f"{_BASE}?assets={asset}&metrics=CapMrktCurUSD&frequency=1d"
            f"&page_size={_PAGE_SIZE}&start_time={start_time or _DEFAULT_START}"
        )
        if end_time:
            url += f"&end_time={end_time}"

        by_day: Dict[str, float] = {}
        for _ in range(_MAX_PAGES):
            payload = self._get(url)
            if not isinstance(payload, dict):
                break
            for row in payload.get("data") or []:
                if not isinstance(row, dict):
                    continue
                day = self._day(row.get("time"))
                value = self._number(row.get("CapMrktCurUSD"))
                if day is None or value is None:
                    continue
                by_day[day] = value
            next_url = payload.get("next_page_url")
            if not next_url:
                break
            url = str(next_url)

        points = [{"date": day, "market_cap": by_day[day]} for day in sorted(by_day)]
        if not points:
            return []
        now = datetime.now(timezone.utc).astimezone().isoformat()
        record = DataRecord(
            source="coinmetrics",
            category="coin",
            sub_category=f"mcap_hist_{coin_id}",
            timestamp=now,
            metrics={
                "coin_id": coin_id,
                "asset": asset,
                "points": len(points),
            },
            events=[],
            timeseries=points,
            raw={"url": _BASE, "metric": "CapMrktCurUSD", "frequency": "1d"},
        )
        validate_record(record)
        return [record]
