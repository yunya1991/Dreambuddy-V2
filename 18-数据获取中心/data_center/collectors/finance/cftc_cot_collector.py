"""CFTC Commitment of Traders (COT) 采集器 — Socrata 公共 API 方式。

v2 修复：原 fut.txt/com.txt 文件下载解析方式持续返回空（2026-10-19 起连续
EMPTY_RESULT，从未入库），改为 40 系统侧已验证的 Socrata API：
  https://publicreporting.cftc.gov/resource/6dca-aqww.json
查询方式：commodity_name=BITCOIN 精确过滤（like 模糊查询返回 0 行），
取 contract_market_name=="BITCOIN" 且 CHICAGO MERCANTILE 的主合约。

记录格式对齐 40 系统侧 p3_smart_money.py 直采：
  source=cftc, category=position, sub_category=BTC_FUTURES_CME
  metrics: noncomm_long/short/net, comm_long/short/net, open_interest, date
保证 40 系统侧读取与既有 12 条周度记录无缝衔接（dedupe_key 幂等）。

v3 修复（2026-10-27）：只上报最新报告期记录。历史记录已入库（dedupe_key
幂等），全量上报会因最老记录超过 Silver 门禁 48h 新鲜度阈值导致整批被
拦截（EMPTY_RESULT 告警，2026-10-26 22:24 实测拦截）。

v4（2026-12-05）：支持大宗商品 COT。`market` 参数从 bitcoin 扩展到
gold/silver/copper/wti/natgas，覆盖 40 资产池的 XAU/XAG/XCU/CL/NG。
v5（2026-12-17）：增加 platinum/palladium，覆盖 XPT/XPD 的 COT 方法。
各商品的主合约名/交易所/子类前缀见 `_MARKETS`（2026-12-05 实测
publicreporting Socrata 数据集最新报告期可取）。

v5（2026-12-17）：新增可选 ``params['contract_filter']``，把「商品名 + 主合约名」
下推到 Socrata ``$where`` 服务端过滤。历史回填时同一商品每周有多个合约（Micro/
Nano/其他交易所），不下推过滤要拉 2 万行才够 2019 年，下推后约 5s 拿全 1986 年起
主合约序列；同时把 HTTP 超时放宽到 60s。默认关闭，定时采集路径行为不变。

fail-open：网络/HTTP 异常返回空列表，不抛异常。
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

_CFTC_API = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"

# 商品 → CFTC 主合约配置。contract/exchange 用于从同 commodity 的多个合约中
# 精确挑出主合约（如 GOLD 排除 MICRO GOLD；天然气的 NYMEX 主合约为 NAT GAS NYME）。
_MARKETS: dict[str, dict] = {
    "bitcoin": {
        "commodity": "BITCOIN",
        "contract": "BITCOIN",
        "exchange": "CHICAGO MERCANTILE",
        "sub_category": "BTC_FUTURES_CME",
    },
    "gold": {
        "commodity": "GOLD",
        "contract": "GOLD",
        "exchange": "COMMODITY EXCHANGE",
        "sub_category": "GOLD_FUTURES_COMEX",
    },
    "silver": {
        "commodity": "SILVER",
        "contract": "SILVER",
        "exchange": "COMMODITY EXCHANGE",
        "sub_category": "SILVER_FUTURES_COMEX",
    },
    "platinum": {
        "commodity": "PLATINUM",
        "contract": "PLATINUM",
        "exchange": "NEW YORK MERCANTILE",
        "sub_category": "PLATINUM_FUTURES_NYMEX",
    },
    "palladium": {
        "commodity": "PALLADIUM",
        "contract": "PALLADIUM",
        "exchange": "NEW YORK MERCANTILE",
        "sub_category": "PALLADIUM_FUTURES_NYMEX",
    },
    "copper": {
        "commodity": "COPPER",
        "contract": "COPPER- #1",
        "exchange": "COMMODITY EXCHANGE",
        "sub_category": "COPPER_FUTURES_COMEX",
    },
    "wti": {
        "commodity": "CRUDE OIL",
        "contract": "WTI FINANCIAL CRUDE OIL",
        "exchange": "NEW YORK MERCANTILE",
        "sub_category": "WTI_CRUDE_FUTURES_NYMEX",
    },
    "natgas": {
        "commodity": "NATURAL GAS",
        "contract": "NAT GAS NYME",
        "exchange": "NEW YORK MERCANTILE",
        "sub_category": "NAT_GAS_FUTURES_NYMEX",
    },
    # 股指持仓：US500 的 C1 own 源（SPEC-20261216 P0-B；Socrata 实测 2005 起逐周）
    "sp500": {
        "commodity": "S&P BROAD BASED STOCK INDICES",
        "contract": "E-MINI S&P 500",
        "exchange": "CHICAGO MERCANTILE",
        "sub_category": "SP500_FUTURES_CME",
    },
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


class CftcCotCollector(BaseCollector):
    """CFTC COT 持仓报告采集器（Socrata API，BTC CME 主合约）。"""

    source = "cftc_cot"
    category = "finance"

    def is_available(self) -> bool:
        return True  # 公开数据

    def fetch(self, params: dict) -> list[DataRecord]:
        market = str(params.get("market", "bitcoin")).lower()
        cfg = _MARKETS.get(market)
        if cfg is None:
            return []
        limit = int(params.get("limit", 60))
        history = bool(params.get("history", False))
        server_filter = bool(params.get("contract_filter", False))
        if history:
            # 周频持仓：5 年约 260 期，覆盖 180 周纵向窗口即可；上限防拉全量。
            limit = max(limit, int(params.get("history_limit", 520)))
        rows: list[dict] = []
        for _ in range(2):  # 偶发空响应/限流时重试一次
            try:
                if server_filter:
                    rows = self._fetch_rows(limit, cfg["commodity"], cfg["contract"])
                else:
                    rows = self._fetch_rows(limit, cfg["commodity"])
            except Exception:
                rows = []  # fail-open
            if rows:
                break
        if not rows:
            return []
        return self._build_records(rows, market, cfg, latest_only=not history)

    @staticmethod
    def _fetch_rows(limit: int, commodity: str, contract: str | None = None) -> list[dict]:
        query: dict[str, object] = {
            "$limit": limit,
            "commodity_name": commodity,
            "$order": "report_date_as_yyyy_mm_dd DESC",
        }
        if contract:
            # 服务端下推主合约（历史回填用）：避免同商品多合约行挤占 limit 窗口
            # （不下推时天然气只能回溯到 2019 年）
            query["$where"] = f"commodity_name='{commodity}' AND contract_market_name='{contract}'"
        url = f"{_CFTC_API}?{urllib.parse.urlencode(query)}"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)

    @staticmethod
    def _build_records(
        rows: list[dict], market: str, cfg: dict, *, latest_only: bool = True
    ) -> list[DataRecord]:
        # 主合约：按交易所 + 合约名精确匹配（排除 Nano/Micro/其他交易所同类品种）
        exchange = str(cfg["exchange"]).upper()
        contract = str(cfg["contract"]).strip().upper()
        main_rows = [
            r
            for r in rows
            if exchange in (r.get("market_and_exchange_names") or "").upper()
            and (r.get("contract_market_name") or "").strip().upper() == contract
        ]
        # v3：只上报最新报告期记录，避免历史记录触发新鲜度门禁整批拦截
        dates = [
            d for d in ((r.get("report_date_as_yyyy_mm_dd") or "")[:10] for r in main_rows) if d
        ]
        if not dates:
            return []
        # 默认只上报最新报告期，避免历史记录触发新鲜度门禁整批拦截；
        # 显式 history=True（估值回填）时保留全部报告期，业务日期在 metrics.date。
        if latest_only:
            latest_date = max(dates)
            main_rows = [
                r
                for r in main_rows
                if (r.get("report_date_as_yyyy_mm_dd") or "")[:10] == latest_date
            ]
        recs: list[DataRecord] = []
        for r in main_rows:
            date_str = (r.get("report_date_as_yyyy_mm_dd") or "")[:10]
            if not date_str:
                continue
            # v3：timestamp 对齐 FRED 低频源模式用采集时刻（通过 Silver 门禁 48h
            # 新鲜度检查）；数据日期保留在 metrics.date 与 raw.date。
            # dedupe_key 由 sub_category+metrics.date 生成，不含 timestamp，
            # 同报告期记录 INSERT OR REPLACE 幂等覆盖，不会重复入库。
            ts_iso = _now_iso()
            noncomm_long = int(r.get("noncomm_positions_long_all", 0) or 0)
            noncomm_short = int(r.get("noncomm_positions_short_all", 0) or 0)
            comm_long = int(r.get("comm_positions_long_all", 0) or 0)
            comm_short = int(r.get("comm_positions_short_all", 0) or 0)
            oi = int(r.get("open_interest_all", 0) or 0)
            rec = DataRecord(
                source="cftc",
                category="finance",
                sub_category=cfg["sub_category"],
                timestamp=ts_iso,
                metrics={
                    "market": market,
                    "noncomm_long": noncomm_long,
                    "noncomm_short": noncomm_short,
                    "noncomm_net": noncomm_long - noncomm_short,
                    "comm_long": comm_long,
                    "comm_short": comm_short,
                    "comm_net": comm_long - comm_short,
                    "open_interest": oi,
                    "date": date_str,
                },
                events=[],
                timeseries=[],
                raw={
                    "source": "publicreporting.cftc.gov",
                    "market_and_exchange_names": r.get("market_and_exchange_names", ""),
                    "date": date_str,
                },
            )
            validate_record(rec)
            recs.append(rec)
        return recs
