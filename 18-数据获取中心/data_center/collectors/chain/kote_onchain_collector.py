"""Kote Charts BTC 链上指标采集器。

有 Key 时走 REST: /api/v1/public/charts/{chart_id}，X-API-Key；
无 Key 时走官方匿名 MCP: POST /api/v1/mcp 的 get_chart（每 IP 60 次/分钟）。
Key 来源: params.api_key / config.api_key / KOTE_API_KEY。

UTXO 年龄口径为 Kote 自有实现：<155d 为 STH、>=155d 为 LTH，
不是 Glassnode entity cohort。STH 占比的分母只使用 CoinMetrics SplyCur
同日有效值，禁止用 STH+LTH 或其他分母替代。
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import requests

from data_center.collectors._base import BaseCollector
from data_center.collectors.chain.coinmetrics_exchange_collector import (
    finite_float,
    iso_utc,
)
from data_center.core.contract import DataRecord, validate_record
from data_center.core.errors import RateLimitError

logger = logging.getLogger(__name__)

_API_BASE = "https://kotecharts.com/api/v1/public/charts"
_MCP_URL = "https://kotecharts.com/api/v1/mcp"
_DEFAULT_LOOKBACK_DAYS = 30
_DEFAULT_TIMEOUT_S = 20
_REQUEST_INTERVAL_S = 0.4

DEFAULT_CHART_IDS = (
    "lth-supply",
    "sth-mvrv",
    "sth-nupl",
    "exchange-inflow-cdd",
    "binary-cdd",
    "sell-side-risk-ratio",
    "sopr",
    "stxo-og-5y",
)

# chart_id -> ((输出 metric 名, Kote 原始字段名), ...)
CHART_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    "lth-supply": (
        ("sth_supply_btc", "sthSupplyBtc"),
        ("lth_supply_btc", "lthSupplyBtc"),
    ),
    "sth-mvrv": (
        ("sth_realized_price_usd", "sthRealizedPriceUsd"),
        ("sth_mvrv", "sthMvrv"),
    ),
    "sth-nupl": (("sth_nupl", "sthNupl"),),
    "exchange-inflow-cdd": (("exchange_inflow_cdd_btc_days", "exInCddDays"),),
    "binary-cdd": (
        ("binary_cdd", "binaryCdd"),
        ("supply_adjusted_cdd", "saCdd"),
        ("supply_adjusted_cdd_avg", "saCddAvg"),
    ),
    "sell-side-risk-ratio": (
        ("sell_side_risk_pct", "sellSideRiskPct"),
        ("sell_side_risk_sma7_pct", "sellSideRiskSma7Pct"),
        ("sell_side_risk_sma30_pct", "sellSideRiskSma30Pct"),
        ("sth_sell_side_risk_sma30_pct", "sthSellSideRiskSma30Pct"),
        ("lth_sell_side_risk_sma30_pct", "lthSellSideRiskSma30Pct"),
    ),
    "sopr": (("sopr", "sopr"),),
    "stxo-og-5y": (("stxo_og_5y_btc", "stxoOgBtc"),),
}

_METHODOLOGY = "UTXO age <155d / >=155d; not Glassnode entity cohort"
_ATTRIBUTION = "Kote Charts (https://kotecharts.com/)"
_LICENSE_NOTE = "Kote Charts non-commercial with attribution; commercial use requires permission"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _date_string(value: Any) -> str | None:
    """把 from/to 参数统一成 YYYY-MM-DD（UTC）。"""
    ts = iso_utc(value)
    return ts[:10] if ts else None


def _resolve_window(params: dict) -> tuple[str, str, int]:
    now = datetime.now(timezone.utc)
    try:
        lookback_days = int(params.get("lookback_days", _DEFAULT_LOOKBACK_DAYS))
    except (TypeError, ValueError) as exc:
        raise ValueError("lookback_days 必须是整数") from exc
    if lookback_days < 0:
        raise ValueError("lookback_days 不能为负数")

    to_value = params.get("to") or params.get("end_time") or now
    to_date = _date_string(to_value)
    if to_date is None:
        raise ValueError(f"非法 to/end_time: {to_value!r}")

    from_value = params.get("from") or params.get("start_time")
    if from_value:
        from_date = _date_string(from_value)
        if from_date is None:
            raise ValueError(f"非法 from/start_time: {from_value!r}")
    else:
        to_dt = datetime.fromisoformat(f"{to_date}T00:00:00+00:00")
        from_date = (to_dt - timedelta(days=lookback_days)).date().isoformat()
    return from_date, to_date, lookback_days


def _selected_charts(value: Any) -> list[str]:
    if value is None:
        return list(DEFAULT_CHART_IDS)
    if isinstance(value, str):
        requested = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple, set)):
        requested = [str(part).strip() for part in value if str(part).strip()]
    else:
        requested = list(DEFAULT_CHART_IDS)
    return [chart_id for chart_id in requested if chart_id in CHART_FIELDS]


def fetch_sply_cur_daily(
    params: dict | None = None,
    *,
    session: Any = None,
    get_json: Callable[[str, dict], Any] | None = None,
) -> dict[str, float]:
    """同域复用 CoinMetrics SplyCur 日序列，返回 {YYYY-MM-DD: BTC}。"""
    from data_center.collectors.chain import coinmetrics_exchange_collector as _cm

    return _cm.fetch_sply_cur_daily(params, session=session, get_json=get_json)


class KoteOnchainCollector(BaseCollector):
    """Kote Charts 多图表链上指标采集器。"""

    source = "kote"
    category = "chain"

    def __init__(
        self,
        config: dict | None = None,
        *,
        session: Any = None,
        get_json: Callable[[str, dict, dict], Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        super().__init__(config)
        self.session = session
        self._get_json_override = get_json
        self._sleep = sleep_fn or time.sleep
        try:
            self.timeout = float(self.config.get("request_timeout_s", _DEFAULT_TIMEOUT_S))
        except (TypeError, ValueError):
            self.timeout = _DEFAULT_TIMEOUT_S

    def _api_key(self, params: dict | None = None) -> str:
        params = params or {}
        return str(
            params.get("api_key")
            or self.config.get("api_key")
            or self.config.get("kote_api_key")
            or os.environ.get("KOTE_API_KEY", "")
        ).strip()

    def is_available(self, params: dict | None = None) -> bool:
        # REST Key 可提高限额；没有 Key 仍可使用官方匿名 MCP。
        return True

    def fetch(self, params: dict) -> list[DataRecord]:
        params = params or {}
        api_key = self._api_key(params)
        transport = "rest_api_key" if api_key else "mcp_anonymous"

        try:
            from_date, to_date, lookback_days = _resolve_window(params)
            chart_ids = _selected_charts(params.get("chart_ids"))
            if not chart_ids:
                return []

            observed: dict[str, dict[str, float]] = {}
            for index, chart_id in enumerate(chart_ids):
                try:
                    if api_key:
                        payload = self._fetch_chart(chart_id, from_date, to_date, api_key)
                    else:
                        payload = self._fetch_chart_mcp(chart_id, from_date, to_date)
                    self._parse_chart(chart_id, payload, observed)
                except RateLimitError:
                    raise
                except Exception as exc:  # noqa: BLE001 — 单图失败不拖垮其他图
                    logger.debug("Kote chart %s failed: %s", chart_id, exc)
                if index < len(chart_ids) - 1:
                    self._sleep(_REQUEST_INTERVAL_S)

            if not observed:
                return []

            entries = self._build_entries(observed)
            if "lth-supply" in chart_ids and observed.get("sth_supply_btc"):
                sply_cur = self._fetch_sply_denominator(from_date, to_date)
                pct_values = self._derive_sth_supply_pct(observed["sth_supply_btc"], sply_cur)
                pct_entry = self._make_entry("short_term_holder_supply_pct", pct_values)
                if pct_entry is not None:
                    pct_entry["target_sub_category"] = "utxo_age_distribution"
                    entries.append(pct_entry)

            if not entries:
                return []

            record = DataRecord(
                source=self.source,
                category=self.category,
                sub_category="kote_onchain",
                timestamp=_utc_now_iso(),
                metrics={},
                events=[],
                timeseries=entries,
                raw={
                    "source": "kote",
                    "attribution": _ATTRIBUTION,
                    "methodology": _METHODOLOGY,
                    "license_note": _LICENSE_NOTE,
                    "request": {
                        "endpoint": (f"{_API_BASE}/{{chart_id}}" if api_key else _MCP_URL),
                        "transport": transport,
                        "granularity": "day",
                        "from": from_date,
                        "to": to_date,
                        "lookback_days": lookback_days,
                        "includePartial": False,
                        "chart_ids": chart_ids,
                    },
                    "field_mapping": {
                        metric: source_field
                        for chart_id in chart_ids
                        for metric, source_field in CHART_FIELDS[chart_id]
                    },
                    "derivations": {
                        "short_term_holder_supply_pct": (
                            "100 * sthSupplyBtc / same-UTC-day CoinMetrics SplyCur; "
                            "missing/non-finite/non-positive denominator skipped"
                        )
                    },
                    "backfill_rule": "latest event timestamp per metric=False; earlier=True",
                },
            )
            validate_record(record)
            return [record]
        except RateLimitError:
            raise
        except Exception as exc:  # noqa: BLE001 — 采集器 fail-open
            logger.debug("KoteOnchainCollector FAIL-OPEN: %s", exc)
            return []

    def _fetch_chart(self, chart_id: str, from_date: str, to_date: str, api_key: str) -> Any:
        url = f"{_API_BASE}/{chart_id}"
        query = {
            "granularity": "day",
            "from": from_date,
            "to": to_date,
            "includePartial": "false",
        }
        headers = {"X-API-Key": api_key, "Accept": "application/json"}
        return self._get_json(url, query, headers)

    def _fetch_chart_mcp(self, chart_id: str, from_date: str, to_date: str) -> Any:
        arguments = {
            "id": chart_id,
            "from": from_date,
            "to": to_date,
            "granularity": "day",
            "includePartial": False,
            "maxPoints": 2000,
        }
        rpc = {
            "jsonrpc": "2.0",
            "id": f"kote-{chart_id}",
            "method": "tools/call",
            "params": {"name": "get_chart", "arguments": arguments},
        }
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        response = self._post_json(_MCP_URL, rpc, headers)
        if not isinstance(response, dict):
            raise ValueError("Kote MCP response 不是 object")
        if response.get("error"):
            raise ValueError(f"Kote MCP error: {response['error']}")
        result = response.get("result")
        if not isinstance(result, dict):
            raise ValueError("Kote MCP result 缺失")
        if result.get("isError") is True:
            raise ValueError("Kote MCP tool returned isError=true")

        texts = [
            item.get("text")
            for item in result.get("content", [])
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        if not texts:
            raise ValueError("Kote MCP content 没有 text")
        data = json.loads("".join(texts))
        # 统一成 REST envelope，复用同一字段解析与校验。
        return {"success": True, "data": data}

    def _get_json(self, url: str, params: dict, headers: dict) -> Any:
        if self._get_json_override is not None:
            return self._get_json_override(url, params, headers)
        requester = self.session.get if self.session is not None else requests.get
        response = requester(url, params=params, headers=headers, timeout=self.timeout)
        if getattr(response, "status_code", 200) == 429:
            raise RateLimitError("Kote Charts 429 rate limited")
        response.raise_for_status()
        return response.json()

    def _post_json(self, url: str, payload: dict, headers: dict) -> Any:
        if self._get_json_override is not None:
            # 测试注入的函数签名固定为 (url, params, headers)，RPC body 放在 params。
            return self._get_json_override(url, payload, headers)
        if self.session is not None:
            response = self.session.post(url, json=payload, headers=headers, timeout=self.timeout)
        else:
            response = requests.post(url, json=payload, headers=headers, timeout=self.timeout)
        if getattr(response, "status_code", 200) == 429:
            raise RateLimitError("Kote MCP 429 rate limited")
        response.raise_for_status()
        content_type = str(response.headers.get("content-type", ""))
        if "text/event-stream" in content_type:
            return self._parse_sse_json(response.text)
        return response.json()

    @staticmethod
    def _parse_sse_json(text: str) -> Any:
        messages: list[dict] = []
        data_lines: list[str] = []
        for line in text.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[5:].strip())
            elif not line.strip() and data_lines:
                messages.append(json.loads("\n".join(data_lines)))
                data_lines = []
        if data_lines:
            messages.append(json.loads("\n".join(data_lines)))
        for message in reversed(messages):
            if isinstance(message, dict) and ("result" in message or "error" in message):
                return message
        raise ValueError("Kote MCP SSE 没有 JSON-RPC response")

    @staticmethod
    def _parse_chart(chart_id: str, payload: Any, observed: dict[str, dict[str, float]]) -> None:
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise ValueError("Kote envelope success != true")
        data = payload.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("series"), list):
            raise ValueError("Kote data.series 不是 list")

        fields = CHART_FIELDS[chart_id]
        for row in data["series"]:
            if not isinstance(row, dict):
                continue
            ts = iso_utc(row.get("t"))
            if ts is None:
                continue
            for metric_name, source_field in fields:
                value = finite_float(row.get(source_field))
                if value is None:
                    continue
                observed.setdefault(metric_name, {})[ts] = value

    @staticmethod
    def _fetch_sply_denominator(from_date: str, to_date: str) -> dict[str, float]:
        try:
            return fetch_sply_cur_daily(
                {
                    "from": from_date,
                    "to": to_date,
                    "start_time": from_date,
                    "end_time": to_date,
                }
            )
        except Exception as exc:  # noqa: BLE001 — 分母是可选增强，不能丢掉 Kote 原序列
            logger.debug("CoinMetrics SplyCur denominator unavailable: %s", exc)
            return {}

    @staticmethod
    def _derive_sth_supply_pct(
        sth_values: dict[str, float], sply_cur: dict[str, float]
    ) -> dict[str, float]:
        pct: dict[str, float] = {}
        for ts, sth_supply in sth_values.items():
            denominator = finite_float(sply_cur.get(ts[:10]))
            if denominator is None or denominator <= 0:
                continue
            pct_value = finite_float(100.0 * sth_supply / denominator)
            if pct_value is not None:
                pct[ts] = pct_value
        return pct

    def _build_entries(self, observed: dict[str, dict[str, float]]) -> list[dict]:
        entries: list[dict] = []
        for metric_name in observed:
            entry = self._make_entry(metric_name, observed[metric_name])
            if entry is not None:
                entries.append(entry)
        return entries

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


__all__ = [
    "CHART_FIELDS",
    "DEFAULT_CHART_IDS",
    "KoteOnchainCollector",
    "fetch_sply_cur_daily",
]
