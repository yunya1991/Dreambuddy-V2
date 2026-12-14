"""CoinMetrics 交易所流入/流出与供给日序列采集器。

数据源：CoinMetrics Community API v4 asset-metrics（免 key）。
输出统一 timeseries：每个原始指标/派生指标各占一个 entry，不把完整响应写入 raw。
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record
from data_center.core.errors import RateLimitError

logger = logging.getLogger(__name__)

_API_URL = "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics"
_DEFAULT_LOOKBACK_DAYS = 30
_DEFAULT_TIMEOUT_S = 20

METRIC_NAMES = (
    "FlowInExNtv",
    "FlowOutExNtv",
    "SplyExNtv",
    "FlowInExUSD",
    "FlowOutExUSD",
    "SplyExUSD",
    "SplyCur",
)

_FIELD_UNITS = {
    "FlowInExNtv": "BTC",
    "FlowOutExNtv": "BTC",
    "SplyExNtv": "BTC",
    "FlowInExUSD": "USD",
    "FlowOutExUSD": "USD",
    "SplyExUSD": "USD",
    "SplyCur": "BTC",
    "exchange_netflow_btc": "BTC",
    "exchange_netflow_usd": "USD",
}


def finite_float(value: Any) -> float | None:
    """把数字/数字字符串转为有限 float；None、布尔、NaN、Inf 和非法字符串返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def iso_utc(value: Any) -> str | None:
    """把 ISO8601/日期/datetime 统一为带 UTC 时区的 ISO 字符串。"""
    if isinstance(value, datetime):
        parsed = value
    elif value in (None, ""):
        return None
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _day_key(ts: str) -> str:
    return ts[:10]


def _resolve_window(params: dict) -> tuple[str, str, int]:
    """解析请求窗口；未显式给起点时以当前 UTC 时间回溯 lookback_days。"""
    now = datetime.now(timezone.utc)
    try:
        lookback_days = int(params.get("lookback_days", _DEFAULT_LOOKBACK_DAYS))
    except (TypeError, ValueError) as exc:
        raise ValueError("lookback_days 必须是整数") from exc
    if lookback_days < 0:
        raise ValueError("lookback_days 不能为负数")

    end_raw = params.get("end_time") or now
    end_dt = datetime.fromisoformat(iso_utc(end_raw))  # type: ignore[arg-type]
    start_raw = params.get("start_time")
    if start_raw:
        start_iso = iso_utc(start_raw)
        if start_iso is None:
            raise ValueError(f"非法 start_time: {start_raw!r}")
    else:
        start_iso = (end_dt - timedelta(days=lookback_days)).isoformat()
    # CoinMetrics 只接受无时区后缀的 UTC 时间（或 yyyy-MM-dd 等格式）。
    start_naive = datetime.fromisoformat(start_iso).replace(tzinfo=None).isoformat()
    end_naive = end_dt.replace(tzinfo=None).isoformat()
    return start_naive, end_naive, lookback_days


class CoinMetricsExchangeCollector(BaseCollector):
    """采集 CoinMetrics 交易所流量、交易所供给与当前供给。"""

    source = "coinmetrics"
    category = "chain"

    def __init__(
        self,
        config: dict | None = None,
        *,
        session: Any = None,
        get_json: Callable[[str, dict], Any] | None = None,
    ):
        super().__init__(config)
        self.session = session
        self._get_json_override = get_json
        try:
            self.timeout = float(self.config.get("request_timeout_s", _DEFAULT_TIMEOUT_S))
        except (TypeError, ValueError):
            self.timeout = _DEFAULT_TIMEOUT_S

    def is_available(self) -> bool:
        return True

    def fetch(self, params: dict) -> list[DataRecord]:
        params = params or {}
        try:
            start_time, end_time, lookback_days = _resolve_window(params)
            metric_names = self._requested_metrics(params.get("metrics"))
            rows, page_count = self._fetch_rows(start_time, end_time, metric_names)
            entries = self._build_timeseries(rows, metric_names)
            if not entries:
                return []

            record = DataRecord(
                source=self.source,
                category=self.category,
                sub_category="coinmetrics_exchange",
                timestamp=_utc_now_iso(),
                metrics={},
                events=[],
                timeseries=entries,
                raw={
                    "source": "coinmetrics",
                    "attribution": "Coin Metrics Community API",
                    "request": {
                        "endpoint": _API_URL,
                        "assets": "btc",
                        "frequency": "1d",
                        "start_time": start_time,
                        "end_time": end_time,
                        "lookback_days": lookback_days,
                        "metrics": list(metric_names),
                        "page_size": 10000,
                        "page_count": page_count,
                    },
                    "units": {name: _FIELD_UNITS[name] for name in _FIELD_UNITS},
                    "derivations": {
                        "exchange_netflow_btc": "FlowInExNtv - FlowOutExNtv, same UTC day",
                        "exchange_netflow_usd": "FlowInExUSD - FlowOutExUSD, same UTC day",
                    },
                    "backfill_rule": "latest event timestamp per metric=False; earlier=True",
                },
            )
            validate_record(record)
            return [record]
        except RateLimitError:
            raise
        except Exception as exc:
            # 上游结构变化、网络错误、参数错误均 fail-open，但必须保留可诊断证据。
            logger.warning("CoinMetrics fetch failed: %s", exc)
            return []

    def _requested_metrics(self, requested: Any) -> tuple[str, ...]:
        if requested is None:
            return METRIC_NAMES
        if isinstance(requested, str):
            items = [part.strip() for part in requested.split(",") if part.strip()]
        elif isinstance(requested, (list, tuple, set)):
            items = [str(part).strip() for part in requested if str(part).strip()]
        else:
            return METRIC_NAMES
        filtered = tuple(name for name in METRIC_NAMES if name in set(items))
        return filtered or METRIC_NAMES

    def _fetch_rows(
        self, start_time: str, end_time: str, metric_names: tuple[str, ...]
    ) -> tuple[list[dict], int]:
        query = {
            "assets": "btc",
            "frequency": "1d",
            "metrics": ",".join(metric_names),
            "page_size": 10000,
            "start_time": start_time,
            "end_time": end_time,
        }
        rows: list[dict] = []
        seen_tokens: set[str] = set()
        page_count = 0
        while True:
            payload = self._get_json(_API_URL, query)
            page_count += 1
            if not isinstance(payload, dict):
                raise ValueError("CoinMetrics 响应不是 JSON object")
            page_rows = payload.get("data") or []
            if not isinstance(page_rows, list):
                raise ValueError("CoinMetrics data 不是 list")
            rows.extend(row for row in page_rows if isinstance(row, dict))

            token = payload.get("next_page_token")
            if not token:
                break
            token = str(token)
            if token in seen_tokens:
                raise ValueError("CoinMetrics next_page_token 重复")
            seen_tokens.add(token)
            query = {**query, "next_page_token": token}
        return rows, page_count

    def _get_json(self, url: str, params: dict) -> Any:
        if self._get_json_override is not None:
            return self._get_json_override(url, params)
        requester = self.session.get if self.session is not None else requests.get
        response = requester(url, params=params, timeout=self.timeout)
        if getattr(response, "status_code", 200) == 429:
            raise RateLimitError("CoinMetrics 429 rate limited")
        response.raise_for_status()
        return response.json()

    def _build_timeseries(self, rows: list[dict], metric_names: tuple[str, ...]) -> list[dict]:
        # metric -> UTC timestamp -> value；重复时间点以后出现的页面/行覆盖。
        observed: dict[str, dict[str, float]] = {name: {} for name in metric_names}
        for row in rows:
            ts = iso_utc(row.get("time"))
            if ts is None:
                continue
            for name in metric_names:
                value = finite_float(row.get(name))
                if value is not None:
                    observed[name][ts] = value

        derived_btc = self._derive_same_day(
            observed.get("FlowInExNtv", {}), observed.get("FlowOutExNtv", {})
        )
        derived_usd = self._derive_same_day(
            observed.get("FlowInExUSD", {}), observed.get("FlowOutExUSD", {})
        )

        entries: list[dict] = []
        for name in metric_names:
            entry = self._make_entry(name, observed[name])
            if entry is not None:
                entries.append(entry)
        for name, values in (
            ("exchange_netflow_btc", derived_btc),
            ("exchange_netflow_usd", derived_usd),
        ):
            entry = self._make_entry(name, values)
            if entry is not None:
                entries.append(entry)
        return entries

    @staticmethod
    def _derive_same_day(inflow: dict[str, float], outflow: dict[str, float]) -> dict[str, float]:
        """按 UTC 日期对齐流入/流出；只有同日两值均有效才生成净流入。"""
        in_by_day = {_day_key(ts): (ts, value) for ts, value in inflow.items()}
        out_by_day = {_day_key(ts): value for ts, value in outflow.items()}
        derived: dict[str, float] = {}
        for day, (ts, in_value) in in_by_day.items():
            out_value = out_by_day.get(day)
            if out_value is not None:
                netflow = finite_float(in_value - out_value)
                if netflow is not None:
                    derived[ts] = netflow
        return derived

    @staticmethod
    def _make_entry(name: str, values: dict[str, float]) -> dict | None:
        if not values:
            return None
        ordered = sorted(values.items(), key=lambda item: datetime.fromisoformat(item[0]))
        latest_ts = ordered[-1][0]
        return {
            "name": name,
            "series": [
                {"ts": ts, "v": value, "backfill": ts != latest_ts} for ts, value in ordered
            ],
        }


def fetch_sply_cur_daily(
    params: dict | None = None,
    *,
    session: Any = None,
    get_json: Callable[[str, dict], Any] | None = None,
) -> dict[str, float]:
    """获取 SplyCur 并按 UTC 日期返回 {YYYY-MM-DD: BTC}，供 Kote 计算 STH 占比。

    网络/解析失败时由 collector.fetch fail-open 返回空映射；429 仍可能抛 RateLimitError。
    """
    query = dict(params or {})
    query["metrics"] = ["SplyCur"]
    collector = CoinMetricsExchangeCollector(session=session, get_json=get_json)
    records = collector.fetch(query)
    if not records:
        return {}
    for entry in records[0].timeseries:
        if entry.get("name") != "SplyCur":
            continue
        return {point["ts"][:10]: float(point["v"]) for point in entry.get("series", [])}
    return {}


__all__ = [
    "METRIC_NAMES",
    "CoinMetricsExchangeCollector",
    "fetch_sply_cur_daily",
    "finite_float",
    "iso_utc",
]
