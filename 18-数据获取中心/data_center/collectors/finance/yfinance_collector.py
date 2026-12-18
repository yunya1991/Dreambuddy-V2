"""YFinance collector — 迁移自 flow_collector.fetch_yahoo_symbol。

用 yfinance 库薄封装替代手写 Yahoo Finance HTTP，产出统一 DataRecord。
覆盖 flow_collector 中 DXY（DX-Y.NYB）、美债收益率（^TNX）等 yahoo 标的。

🆕 Phase A3：新增 stock_info / stock_financials 路由，为 CoinFundamentalRanker
   提供美股基本面数据（PE 比率、利润率、营收增长、ROE 等）。

fail-open：任何异常 → 返回空列表，不阻塞调度器。
"""

from __future__ import annotations

from datetime import datetime, timezone

import yfinance as yf

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record


class YFinanceCollector(BaseCollector):
    source = "yfinance"
    category = "finance"

    def fetch(self, params: dict) -> list[DataRecord]:
        route = params.get("route")
        try:
            if route == "stock_info":
                return self._fetch_stock_info(params.get("symbol", ""))
            if route == "stock_financials":
                return self._fetch_stock_financials(
                    params.get("symbol", ""),
                    quarters=int(params.get("quarters") or 8),
                )
            # 默认：原有价格获取逻辑（向后兼容，无 route 参数时）
            return self._fetch_price(params)
        except Exception:
            # fail-open：任何异常 → 空列表
            return []

    # ------------------------------------------------------------------
    # 原有路由：价格获取（向后兼容）
    # ------------------------------------------------------------------
    def _fetch_price(self, params: dict) -> list[DataRecord]:
        symbol = params["symbol"]
        tkr = yf.Ticker(symbol)
        hist = tkr.history(period="5d")
        if hist is None or hist.empty:
            return []

        close = float(hist["Close"].dropna().iloc[-1])
        last_idx = hist.index[-1]
        date = str(last_idx.date() if hasattr(last_idx, "date") else last_idx)
        currency = str(hist.attrs.get("currency", "")) if hasattr(hist, "attrs") else ""

        rec = DataRecord(
            source="yfinance",
            category="finance",
            sub_category=symbol,
            timestamp=datetime.now(timezone.utc).astimezone().isoformat(),
            metrics={"symbol": symbol, "price": close, "currency": currency, "date": date},
            events=[],
            timeseries=[{"date": date, "close": close}],
            raw={"symbol": symbol, "period": "5d"},
        )
        validate_record(rec)
        return [rec]

    # ------------------------------------------------------------------
    # 🆕 Phase A3：stock_info 路由
    # ------------------------------------------------------------------
    def _fetch_stock_info(self, symbol: str) -> list[DataRecord]:
        """yf.Ticker(symbol).info → PE / margins / ROE / marketCap / revenueGrowth。

        用于 CoinFundamentalRanker 的 Earnings Stability + PE Mean Reversion +
        Revenue Growth + Profitability Quality 信号。
        """
        if not symbol:
            return []
        tkr = yf.Ticker(symbol)
        info = tkr.info
        if not isinstance(info, dict) or not info:
            return []

        def _num(key: str):
            v = info.get(key)
            if v is None:
                return None
            try:
                number = float(v)
            except (TypeError, ValueError):
                return None
            return number if number == number and abs(number) != float("inf") else None

        def _str(key: str) -> str:
            v = info.get(key)
            return str(v) if v is not None else ""

        metrics = {
            "symbol": symbol,
            "longName": _str("longName"),
            "currency": _str("currency"),
        }
        for source_key in (
            "trailingPE",
            "forwardPE",
            "operatingMargins",
            "returnOnEquity",
            "marketCap",
            "revenueGrowth",
            "priceToBook",
            "enterpriseValue",
            "totalRevenue",
            "ebitda",
            "netIncomeToCommon",
            "sharesOutstanding",
        ):
            value = _num(source_key)
            if value is not None:
                metrics[source_key] = value

        now = datetime.now(timezone.utc).astimezone().isoformat()
        rec = DataRecord(
            source="yfinance",
            category="finance",
            sub_category=f"stock_info_{symbol}",
            timestamp=now,
            metrics=metrics,
            events=[],
            timeseries=[],
            raw={"route": "stock_info", "symbol": symbol},
        )
        validate_record(rec)
        return [rec]

    # ------------------------------------------------------------------
    # 🆕 Phase A3：stock_financials 路由
    # ------------------------------------------------------------------
    def _fetch_stock_financials(self, symbol: str, *, quarters: int = 8) -> list[DataRecord]:
        """yf.Ticker(symbol).quarterly_financials → 最近 N 个报告期。

        缺失行/NaN 一律省略，不伪造成真实零值。
        """
        if not symbol:
            return []
        tkr = yf.Ticker(symbol)
        financials = tkr.quarterly_financials
        if financials is None or financials.empty:
            return []

        row_names = {
            "revenue": "Total Revenue",
            "net_income": "Net Income",
            "ebitda": "EBITDA",
            "diluted_eps": "Diluted EPS",
            "basic_eps": "Basic EPS",
            "operating_cash_flow": "Operating Cash Flow",
            "free_cash_flow": "Free Cash Flow",
            "total_assets": "Total Assets",
            "total_debt": "Total Debt",
            "stockholders_equity": "Stockholders Equity",
        }
        rows = {
            metric: financials.loc[yf_name]
            for metric, yf_name in row_names.items()
            if yf_name in financials.index
        }

        ts = []
        for col in list(financials.columns)[: max(1, quarters)]:
            try:
                date_str = str(col.date()) if hasattr(col, "date") else str(col)[:10]
            except Exception:
                date_str = str(col)[:10]
            entry = {"date": date_str}
            for metric, row in rows.items():
                try:
                    value = float(row[col])
                except (TypeError, ValueError):
                    continue
                if value == value and abs(value) != float("inf"):  # 排除 NaN/Inf
                    entry[metric] = value
            if len(entry) > 1:
                ts.append(entry)

        ts.sort(key=lambda point: point["date"])
        if not ts:
            return []
        latest = ts[-1]

        metrics = {
            "symbol": symbol,
            "quarters": len(ts),
            "latest_period": latest["date"],
        }
        for key in ("latest_revenue", "latest_net_income"):
            source_key = key.removeprefix("latest_")
            if latest.get(source_key) is not None:
                metrics[key] = latest[source_key]

        now = datetime.now(timezone.utc).astimezone().isoformat()
        rec = DataRecord(
            source="yfinance",
            category="finance",
            sub_category=f"stock_financials_{symbol}",
            timestamp=now,
            metrics=metrics,
            events=[],
            timeseries=ts,
            raw={
                "route": "stock_financials",
                "statement": "quarterly_financials",
                "symbol": symbol,
            },
        )
        validate_record(rec)
        return [rec]
