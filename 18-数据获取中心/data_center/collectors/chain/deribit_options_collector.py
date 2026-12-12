"""Deribit 期权数据采集器 — 免费 public REST API，无需 Key。

端点：
  GET /public/get_book_summary_by_currency?currency=BTC&kind=option
      — BTC/ETH 期权订单摘要（含标记价/标的价格/Greeks/未平仓量）
  GET /public/get_index_price?index_name=btc_usd
      — BTC 指数价格
  GET /public/get_volatility_index_data (route=dvol)
      — DVOL 隐含波动率指数日频历史（2021-03 起），用于 C2 情绪长历史回填

用于 AGI 蓝图 L1 感知层期权数据（Max Pain / DVOL / Put-Call Ratio）。
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

_BASE = "https://www.deribit.com/api/v2"
_DAY = 86400


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _eod_from_unix(ts_sec: float) -> int:
    """任意 unix 秒 → 所在 UTC 日的日末（23:59:59），与 23 域回填口径一致。"""
    d = datetime.fromtimestamp(float(ts_sec), tz=timezone.utc)
    base = int(d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    return base + _DAY - 1


def _iso_from_unix(ts_sec: int) -> str:
    return datetime.fromtimestamp(int(ts_sec), tz=timezone.utc).isoformat()


def _option_side(instrument_name: str) -> str:
    """从 instrument_name 末段取 C/P（如 BTC-28JUN26-75000-C）。

    不能用 ``"C" in name``：币种 BTC 本身含 C，会把所有合约误判为 call。
    """
    parts = str(instrument_name).split("-")
    suffix = parts[-1].strip().upper() if parts else ""
    return suffix if suffix in {"C", "P"} else ""


class DeribitOptionsCollector(BaseCollector):
    """Deribit BTC/ETH 期权数据采集器。"""

    source = "deribit"
    category = "chain"

    def is_available(self) -> bool:
        return True  # public API 无需 Key

    def fetch(self, params: dict) -> list[DataRecord]:
        if str(params.get("route", "options")) == "dvol":
            return self._fetch_dvol(params)

        currency = params.get("currency", "BTC")  # BTC / ETH
        kind = params.get("kind", "option")  # option / future

        try:
            summary = self._get_book_summary(currency, kind)
            index_price = self._get_index_price(currency)
        except Exception:
            return []  # fail-open

        if not summary:
            return []

        # 聚合统计
        total_oi = sum(float(s.get("open_interest", 0)) for s in summary)
        total_volume = sum(float(s.get("volume", 0)) for s in summary)
        call_count = sum(1 for s in summary if _option_side(s.get("instrument_name", "")) == "C")
        put_count = sum(1 for s in summary if _option_side(s.get("instrument_name", "")) == "P")
        pc_ratio = put_count / call_count if call_count > 0 else 0.0

        # OI 加权 PCR（FR-3）：按未平仓量而非合约张数，避免深虚合约数量噪声。
        call_oi = sum(
            float(s.get("open_interest", 0) or 0)
            for s in summary
            if _option_side(s.get("instrument_name", "")) == "C"
        )
        put_oi = sum(
            float(s.get("open_interest", 0) or 0)
            for s in summary
            if _option_side(s.get("instrument_name", "")) == "P"
        )

        # 找最大未平仓量对应行权价（Max Pain proxy）
        by_strike: dict[str, float] = {}
        for s in summary:
            name = s.get("instrument_name", "")
            # 解析行权价：BTC-28JUN26-75000-C
            parts = name.split("-")
            if len(parts) >= 3:
                strike = parts[-2]
                try:
                    by_strike[strike] = by_strike.get(strike, 0) + float(s.get("open_interest", 0))
                except (ValueError, TypeError):
                    pass

        max_strike = max(by_strike, key=by_strike.get) if by_strike else "0"
        max_pain_oi = by_strike.get(max_strike, 0)

        rec = DataRecord(
            source="deribit",
            category="chain",
            sub_category="options",
            timestamp=_now_iso(),
            metrics={
                "currency": currency,
                "index_price": float(index_price),
                "total_oi": total_oi,
                "total_volume": total_volume,
                "call_count": call_count,
                "put_count": put_count,
                # deprecated：按合约张数统计，仅保留一轮观察；因子候选改用下方 OI 加权口径。
                "put_call_ratio": round(pc_ratio, 4),
                **({"opt_put_call_oi_ratio": round(put_oi / call_oi, 6)} if call_oi > 0 else {}),
                "max_pain_strike": str(max_strike),
                "max_pain_oi": max_pain_oi,
                "instrument_count": len(summary),
            },
            events=[],
            timeseries=[
                {"strike": k, "oi": v}
                for k, v in sorted(
                    by_strike.items(),
                    key=lambda x: float(x[0]) if x[0].replace(".", "").isdigit() else 0,
                )
            ][:30],
            raw={
                "source": "deribit.com",
                "currency": currency,
                "index_price": index_price,
            },
        )
        validate_record(rec)
        return [rec]

    def _fetch_dvol(self, params: dict) -> list[DataRecord]:
        """route=dvol：每个已收盘 UTC 日一条记录（timestamp=EOD）。

        只写已收盘日（eod + 1d <= now），丢弃当日未完成 bar，避免把盘中值冒充收盘价。
        """
        currency = str(params.get("currency", "BTC"))
        resolution = str(params.get("resolution", "1D"))
        start_ts = params.get("start_timestamp")
        end_ts = params.get("end_timestamp")
        try:
            bars = self._get_dvol(currency, start_ts, end_ts, resolution)
        except Exception:
            return []  # fail-open
        if not bars:
            return []

        now = time.time()
        recs: list[DataRecord] = []
        for bar in bars:
            if not isinstance(bar, (list, tuple)) or len(bar) < 5:
                continue
            try:
                open_ = float(bar[1])
                high = float(bar[2])
                low = float(bar[3])
                close = float(bar[4])
                eod = _eod_from_unix(float(bar[0]) / 1000.0)
            except (TypeError, ValueError):
                continue
            if eod + 1 > now:
                continue  # 当日未收盘（eod 为 23:59:59，下一秒才跨日），丢弃
            rec = DataRecord(
                source="deribit",
                category="chain",
                sub_category="deribit_dvol",
                timestamp=_iso_from_unix(eod),
                metrics={
                    "currency": currency,
                    "close": close,
                    "open": open_,
                    "high": high,
                    "low": low,
                },
                events=[],
                timeseries=[],
                raw={
                    "source": "deribit.com",
                    "currency": currency,
                    "resolution": resolution,
                    "bar": list(bar),
                },
            )
            validate_record(rec)
            recs.append(rec)
        return recs

    def _get_dvol(
        self,
        currency: str,
        start_ts: float | None = None,
        end_ts: float | None = None,
        resolution: str = "1D",
    ) -> list:
        """GET /public/get_volatility_index_data；返回 [[ts_ms, open, high, low, close], ...]。"""
        query: dict = {"currency": currency, "resolution": resolution}
        if start_ts is not None:
            query["start_timestamp"] = int(float(start_ts) * 1000)
        if end_ts is not None:
            query["end_timestamp"] = int(float(end_ts) * 1000)
        resp = requests.get(
            f"{_BASE}/public/get_volatility_index_data",
            params=query,
            timeout=20,
        )
        resp.raise_for_status()
        result = resp.json().get("result", {})
        data = result.get("data") if isinstance(result, dict) else None
        return data if isinstance(data, list) else []

    def _get_book_summary(self, currency: str, kind: str) -> list[dict]:
        resp = requests.get(
            f"{_BASE}/public/get_book_summary_by_currency",
            params={"currency": currency, "kind": kind},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json().get("result", [])
        return data if isinstance(data, list) else []

    def _get_index_price(self, currency: str) -> float:
        index_name = f"{currency.lower()}_usd"
        resp = requests.get(
            f"{_BASE}/public/get_index_price",
            params={"index_name": index_name},
            timeout=15,
        )
        resp.raise_for_status()
        result = resp.json().get("result", {})
        return float(result.get("index_price", 0)) if isinstance(result, dict) else 0.0
