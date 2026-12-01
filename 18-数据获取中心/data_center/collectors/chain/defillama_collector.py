"""DeFiLlama chain/TVL/stablecoin collector — 无 Key 公共 API，为易经推理五维补链上 D7~D9。

API 端点（全部 HTTPS GET 无需 Key）：
  - GET https://api.llama.fi/v2/chains       → 所有链的 TVL（D8：总 TVL 汇总 + 分链明细）
  - GET https://api.llama.fi/v2/historicalChainTvl/{chain}  → 单链历史 TVL
  - GET https://api.llama.fi/summary/fees/{chain}?dataType=dailyFees  → 手续费（Gas proxy）

稳定币总市值（D7）：从 /v2/chains 返回的每条链 tvl 汇总，并在 raw 中保留链名→TVL 映射。
如需单独"稳定币市值 proxy"，取 Tron + Ethereum Tether/USDC 所在链的 TVL 份额已足够接近 proxy。
若将来 DeFiLlama 有单独 stablecoins endpoint，可新增路由追加 metrics。

fail-open：网络不通 / HTTP 非 200 → 返回空列表，不抛异常（除 429 抛 RateLimitError）。
"""

from __future__ import annotations

from datetime import datetime, timezone

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record
from data_center.core.errors import RateLimitError

_BASE = "https://api.llama.fi"


class DeFiLlamaCollector(BaseCollector):
    source = "defillama"
    category = "chain"

    def is_available(self) -> bool:
        # 公共 API 无需 Key → 默认可用，只要网络可达
        return True

    # ------------------------------------------------------------------
    # 统一入口
    # ------------------------------------------------------------------
    def fetch(self, params: dict) -> list[DataRecord]:
        route = params.get("route")
        try:
            if route == "chains":
                return self._fetch_chains()
            if route == "historicalChainTvl":
                return self._fetch_historical_chain_tvl(params.get("chain", "Ethereum"))
            if route == "fees":
                return self._fetch_fees(params.get("chain", "Ethereum"))
            # 🆕 Phase A1：per-protocol 路由（CoinFundamentalRanker 数据源）
            if route == "protocols":
                return self._fetch_protocols()
            if route == "protocol_fees":
                return self._fetch_protocol_fees(params.get("protocol", ""))
            # 🆕 P1：稳定币总供应量路由
            if route == "stablecoins":
                return self._fetch_stablecoins()
            # 未知路由：静默返回空，避免意外触发网络
            return []
        except RateLimitError:
            raise
        except Exception:
            # fail-open：其它任何异常 → 空列表
            return []

    # ------------------------------------------------------------------
    # HTTP helper
    # ------------------------------------------------------------------
    @staticmethod
    def _get(url: str, timeout: int = 20):
        resp = requests.get(url, timeout=timeout)
        if resp.status_code == 429:
            raise RateLimitError(f"DeFiLlama 429 限流: {url}")
        if not resp.ok:
            raise RuntimeError(f"DeFiLlama HTTP {resp.status_code}: {url}")
        return resp.json()

    # ------------------------------------------------------------------
    # routes
    # ------------------------------------------------------------------
    def _fetch_chains(self) -> list[DataRecord]:
        data = self._get(f"{_BASE}/v2/chains")
        chains = {}
        chain_sum = 0.0
        top_names = []
        for c in data or []:
            try:
                name = str(c.get("name") or c.get("gecko_id") or "unknown")
                tvl = float(c.get("tvl") or 0.0)
            except (TypeError, ValueError):
                continue
            tvl_bln = tvl / 1e9
            chains[name] = {
                "tvl": tvl,
                "tvl_bln": tvl_bln,
                "symbol": c.get("symbol"),
            }
            top_names.append((name, tvl_bln))
            chain_sum += tvl
        top_names.sort(key=lambda kv: kv[1], reverse=True)
        top10_names = [n for n, _ in top_names[:10]]

        # DeFi TVL 口径：官方首页/图表用的是 /charts 的 totalLiquidityUSD；
        # /v2/chains 求和会显著偏低（实测 73.9B vs 147.9B），仅作链级拆分参考。
        total_tvl = 0.0
        total_source = "/charts"
        try:
            history = self._get(f"{_BASE}/charts")
            if isinstance(history, list) and history:
                total_tvl = float(history[-1].get("totalLiquidityUSD") or 0.0)
        except Exception:
            total_tvl = 0.0
        if total_tvl <= 0:
            total_tvl = chain_sum
            total_source = "/v2/chains"

        now = datetime.now(timezone.utc).astimezone().isoformat()
        rec = DataRecord(
            source="defillama",
            category="chain",
            sub_category="chains_summary",
            timestamp=now,
            metrics={
                "total_tvl": total_tvl,
                "total_tvl_bln": round(total_tvl / 1e9, 4),
                "tvl_chain_sum": chain_sum,
                "chain_count": len(chains),
                "top1_chain": top10_names[0] if top10_names else "",
                "top2_chain": top10_names[1] if len(top10_names) > 1 else "",
                "top3_chain": top10_names[2] if len(top10_names) > 2 else "",
            },
            events=[],
            # 不再写 `tvl/tvl_bln`：多链同名指标会在 mm_metrics 互相覆盖成 0
            timeseries=[
                {"chain": name, "chain_tvl_usd": info["tvl"]} for name, info in chains.items()
            ],
            raw={
                "url": "/v2/chains",
                "total_source": total_source,
                "chain_count": len(data or []),
                "chain_sum_usd": chain_sum,
                "chains": chains,
                "top10_by_tvl": [(n, round(t, 4)) for n, t in top_names[:10]],
            },
        )
        validate_record(rec)
        return [rec]

    def _fetch_historical_chain_tvl(self, chain: str) -> list[DataRecord]:
        data = self._get(f"{_BASE}/v2/historicalChainTvl/{chain}")
        ts = []
        latest_tvl = 0.0
        latest_date = None
        for item in data or []:
            try:
                d = int(item["date"])
                tvl = float(item["tvl"])
            except (TypeError, KeyError, ValueError):
                continue
            dt = datetime.fromtimestamp(d, tz=timezone.utc).date().isoformat()
            latest_date = dt
            latest_tvl = tvl
            ts.append({"date": dt, "tvl": tvl, "tvl_bln": round(tvl / 1e9, 4)})
        now = datetime.now(timezone.utc).astimezone().isoformat()
        rec = DataRecord(
            source="defillama",
            category="chain",
            sub_category=f"historical_tvl_{chain}",
            timestamp=now,
            metrics={
                "chain": chain,
                "points": len(ts),
                "latest_tvl": latest_tvl,
                "latest_tvl_bln": round(latest_tvl / 1e9, 4),
                "latest_date": latest_date,
            },
            events=[],
            timeseries=ts,
            raw={"url": f"/v2/historicalChainTvl/{chain}"},
        )
        validate_record(rec)
        return [rec]

    def _fetch_fees(self, chain: str) -> list[DataRecord]:
        data = self._get(f"{_BASE}/summary/fees/{chain}?dataType=dailyFees")
        total_24h = float(data.get("total24h") or 0.0) if isinstance(data, dict) else 0.0
        ts = []
        raw_chart = data.get("totalDataChart") if isinstance(data, dict) else None
        for item in raw_chart or []:
            try:
                d_ts, val = item[0], item[1]
                dt = datetime.fromtimestamp(int(d_ts), tz=timezone.utc).date().isoformat()
                ts.append({"date": dt, "fees_usd": float(val)})
            except (TypeError, IndexError, ValueError):
                continue
        now = datetime.now(timezone.utc).astimezone().isoformat()
        rec = DataRecord(
            source="defillama",
            category="chain",
            sub_category=f"fees_{chain}",
            timestamp=now,
            metrics={
                "chain": chain,
                "fees_24h_usd": total_24h,
                "points": len(ts),
            },
            events=[],
            timeseries=ts,
            raw={"url": f"/summary/fees/{chain}"},
        )
        validate_record(rec)
        return [rec]

    # ------------------------------------------------------------------
    # 🆕 Phase A1：per-protocol 路由（CoinFundamentalRanker 数据源）
    # ------------------------------------------------------------------
    def _fetch_protocols(self) -> list[DataRecord]:
        """GET /protocols → per-protocol TVL 列表。

        用于 CoinFundamentalRanker 的 TVL Growth Momentum + Revenue Quality 信号。
        注意：DeFiLlama 已下线 `/v2/protocols`（301/404），改用 `/protocols`。
        """
        data = self._get(f"{_BASE}/protocols")
        protocols = []
        total_tvl = 0.0
        for p in data or []:
            try:
                name = str(p.get("name") or p.get("id") or "unknown")
                tvl = float(p.get("tvl") or 0.0)
            except (TypeError, ValueError):
                continue
            # slug 优先用官方 slug（/protocols 才有），否则退回 id
            slug = str(p.get("slug") or p.get("id") or name.lower().replace(" ", "-"))
            protocols.append(
                {
                    "name": name,
                    "slug": slug,
                    "tvl": tvl,
                    "tvl_bln": round(tvl / 1e9, 4),
                    "symbol": p.get("symbol"),
                    "mcap": float(p.get("mcap") or 0.0),
                    "gecko_id": p.get("gecko_id"),
                    "category": p.get("category"),
                }
            )
            total_tvl += tvl
        now = datetime.now(timezone.utc).astimezone().isoformat()
        rec = DataRecord(
            source="defillama",
            category="protocol",
            sub_category="all_protocols",
            timestamp=now,
            metrics={
                "protocol_count": len(protocols),
                "total_tvl": total_tvl,
                "total_tvl_bln": round(total_tvl / 1e9, 4),
            },
            events=[],
            timeseries=protocols,
            raw={"url": "/protocols", "protocol_count": len(data or [])},
        )
        validate_record(rec)
        return [rec]

    def _fetch_protocol_fees(self, protocol: str) -> list[DataRecord]:
        """GET /summary/fees/{protocol} → per-protocol 费用收入。

        用于 CoinFundamentalRanker 的 Revenue Stability + MC/Fees Mean Reversion 信号。
        """
        if not protocol:
            return []
        data = self._get(f"{_BASE}/summary/fees/{protocol}")
        if not isinstance(data, dict):
            return []
        total_24h = float(data.get("total24h") or 0.0)
        total_7d = float(data.get("total7d") or 0.0)
        total_30d = float(data.get("total30d") or 0.0)
        ts = []
        raw_chart = data.get("totalDataChart")
        for item in raw_chart or []:
            try:
                d_ts, val = item[0], item[1]
                dt = datetime.fromtimestamp(int(d_ts), tz=timezone.utc).date().isoformat()
                ts.append({"date": dt, "fees_usd": float(val)})
            except (TypeError, IndexError, ValueError):
                continue
        now = datetime.now(timezone.utc).astimezone().isoformat()
        rec = DataRecord(
            source="defillama",
            category="protocol",
            sub_category=f"fees_{protocol}",
            timestamp=now,
            metrics={
                "protocol": protocol,
                "fees_24h": total_24h,
                "fees_7d": total_7d,
                "fees_30d": total_30d,
                "points": len(ts),
            },
            events=[],
            timeseries=ts,
            raw={"url": f"/summary/fees/{protocol}"},
        )
        validate_record(rec)
        return [rec]

    # ------------------------------------------------------------------
    # 🆕 P1：稳定币总供应量路由
    # ------------------------------------------------------------------
    def _fetch_stablecoins(self) -> list[DataRecord]:
        """GET /stablecoins → 稳定币总市值 + 分币种供应量。

        用于五维设计 D7 稳定币市值 + AGI 蓝图 L1 流动性 proxy。
        端点：https://stablecoins.llama.fi/stablecoins?includePrices=true
        """
        data = self._get("https://stablecoins.lllama.fi/stablecoins?includePrices=true")
        if isinstance(data, dict):
            data = data.get("peggedAssets", data.get("coins", data.get("data", [])))
        if not isinstance(data, list):
            data = []

        coins: list[dict] = []
        total_supply = 0.0
        for item in data or []:
            try:
                name = str(item.get("name") or "")
                symbol = str(item.get("symbol") or "")
                # circulating 是 dict: {peggedUSD: 数值}
                circ = item.get("circulating", {})
                if isinstance(circ, dict):
                    supply = float(circ.get("peggedUSD", 0) or 0)
                elif isinstance(circ, (int, float, str)):
                    supply = float(circ)
                else:
                    supply = 0.0
            except (TypeError, ValueError, KeyError):
                continue
            coins.append({"name": name, "symbol": symbol, "supply": supply})
            total_supply += supply

        # 取 top 10 稳定币
        coins.sort(key=lambda c: c["supply"], reverse=True)
        top10 = coins[:10]

        now = datetime.now(timezone.utc).astimezone().isoformat()
        rec = DataRecord(
            source="defillama",
            category="chain",
            sub_category="stablecoins",
            timestamp=now,
            metrics={
                "total_supply": total_supply,
                "total_supply_bln": round(total_supply / 1e9, 4),
                "coin_count": len(coins),
                "top1_symbol": top10[0]["symbol"] if top10 else "",
                "top1_supply": top10[0]["supply"] if top10 else 0,
                "top2_symbol": top10[1]["symbol"] if len(top10) > 1 else "",
                "top2_supply": top10[1]["supply"] if len(top10) > 1 else 0,
            },
            events=[],
            timeseries=[
                {"symbol": c["symbol"], "name": c["name"], "supply": c["supply"]} for c in top10
            ],
            raw={"url": "/stablecoins", "coin_count": len(data or [])},
        )
        validate_record(rec)
        return [rec]
