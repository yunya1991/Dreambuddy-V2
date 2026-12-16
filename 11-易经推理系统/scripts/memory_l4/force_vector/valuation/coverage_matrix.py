# -*- coding: utf-8 -*-
"""coverage_matrix — 估值数据覆盖可行性矩阵（P0-07）。

只读 19-DAL，按 peer_group 统计每个成员可用的真实估值方法；
G1 关闭标准：组内 ≥60% 成员拥有 ≥2 个真实方法且 ≥1 个纵向分位。
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .peer_groups import Registry, load_validated
from .types import FULL_HISTORY_WEEKS, configured_min_history_weeks

DEFAULT_DAL = os.path.normpath(
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..",
        "..",
        "..",
        "..",
        "..",
        "19-数据访问层",
        "data",
        "dreambuddy_core.db",
    )
)

_COINGECKO = {
    "BTC": "bitcoin",
    "ETH": "ethereum",
    "SOL": "solana",
    "BNB": "binancecoin",
    "ADA": "cardano",
    "AVAX": "avalanche-2",
    "NEAR": "near",
    "XRP": "ripple",
    "SUI": "sui",
    "APT": "aptos",
    "DOT": "polkadot",
    "ATOM": "cosmos",
    "LTC": "litecoin",
    "LINK": "chainlink",
    "ARB": "arbitrum",
    "OP": "optimism",
    "UNI": "uniswap",
    "AAVE": "aave",
    "DOGE": "dogecoin",
    "PEPE": "pepe",
    "WIF": "dogwifhat",
    "HYPE": "hyperliquid",
}

_FEE_SLUG = {
    "UNI": "uniswap",
    "AAVE": "aave",
    "ARB": "arbitrum",
    "CRV": "curve-dex",
    "LINK": "chainlink",
    "MKR": "makerdao",
    "LDO": "lido",
    "CAKE": "pancakeswap",
    "COMP": "compound-v3",
    "SUSHI": "sushiswap",
    "1INCH": "1inch",
    "GMX": "gmx",
    "GNS": "gains-network",
    "DYDX": "dydx",
    "HYPE": "hyperliquid",
    "PUMP": "pump-fun",
}

_COT_SUBCATEGORY = {
    "XAU": "GOLD_FUTURES_COMEX",
    "XAG": "SILVER_FUTURES_COMEX",
    "XPT": "PLATINUM_FUTURES_NYMEX",
    "XPD": "PALLADIUM_FUTURES_NYMEX",
    "XCU": "COPPER_FUTURES_COMEX",
    "CU": "COPPER_FUTURES_COMEX",
    "CL": "WTI_CRUDE_FUTURES_NYMEX",
    "NG": "NAT_GAS_FUTURES_NYMEX",
}

_LME_SUBCATEGORY = {
    "XCU": "LME_COPPER_STOCK",
    "CU": "LME_COPPER_STOCK",
    "NI": "LME_NICKEL_STOCK",
    "ZN": "LME_ZINC_STOCK",
}

_ETF_FLOW_SUBCATEGORY = {
    "IBIT": "etf_flow_IBIT",
    "ETH": "etf_flow_ETH",
}

_FRED_SERIES = {
    "real_rate": "DFII10",
    "inflation_expectation": "T10YIE",
    "term_spread": "T10Y2Y",
    "credit_spread": "BAMLH0A0HYM2",
    "dollar": "DTWEXBGS",
}

_PRICE_SUBCATEGORY = {
    "US500": "^GSPC",
    "US100": "^NDX",
    "DXY": "DTWEXBGS",
}


def _connect(dal_path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(dal_path).as_posix()}?mode=ro", uri=True)


def _count(conn: sqlite3.Connection, sub_category: str, metric: Optional[str] = None) -> int:
    if metric:
        row = conn.execute(
            "SELECT COUNT(*) FROM mm_metrics WHERE sub_category=? AND metric_name=?",
            (sub_category, metric),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) FROM mm_metrics WHERE sub_category=?", (sub_category,)
        ).fetchone()
    return int(row[0] or 0)


def _has(conn, sub_category: str, metric: Optional[str] = None, minimum: int = 1) -> bool:
    return _count(conn, sub_category, metric) >= minimum


def _has_weeks(
    conn: sqlite3.Connection,
    sub_category: str,
    metric: str,
    minimum_weeks: int,
    *,
    source: str = "",
) -> bool:
    """按 UTC 周去重计数，避免同周多行伪装成长期历史。"""
    source_filter = " AND source=?" if source else ""
    params = (sub_category, metric, source) if source else (sub_category, metric)
    row = conn.execute(
        f"""
        SELECT COUNT(DISTINCT strftime('%Y-%W', timestamp, 'unixepoch'))
        FROM mm_metrics
        WHERE sub_category=? AND metric_name=?{source_filter}
        """,
        params,
    ).fetchone()
    return int(row[0] or 0) >= minimum_weeks


def _paired_weeks(
    conn: sqlite3.Connection,
    left: tuple[str, str],
    right: tuple[str, str],
) -> int:
    """两序列按 ISO 年/周配对后的周数，避免各自有数据却无法对齐。"""
    rows = conn.execute(
        """
        WITH left_weeks AS (
            SELECT DISTINCT strftime('%Y-%W', timestamp, 'unixepoch') AS week
            FROM mm_metrics WHERE sub_category=? AND metric_name=?
        ), right_weeks AS (
            SELECT DISTINCT strftime('%Y-%W', timestamp, 'unixepoch') AS week
            FROM mm_metrics WHERE sub_category=? AND metric_name=?
        )
        SELECT COUNT(*) FROM left_weeks JOIN right_weeks USING (week)
        """,
        (left[0], left[1], right[0], right[1]),
    ).fetchone()
    return int(rows[0] or 0)


def _capabilities(conn, symbol: str, asset_class: str) -> Dict[str, Any]:
    symbol = symbol.upper()
    caps: Dict[str, bool] = {}
    if asset_class == "crypto":
        coin_id = _COINGECKO.get(symbol)
        slug = _FEE_SLUG.get(symbol) or (coin_id or "").lower()
        caps["market_cap"] = bool(coin_id) and _has(conn, "chart_" + coin_id, "market_cap", 30)
        caps["fees"] = _has(conn, "fees_" + slug, "fees_usd", 60)
        caps["holder_revenue"] = _has(conn, "fees_" + slug, "holder_revenue_usd", 60)
        caps["tvl"] = _has(conn, "protocol_tvl_" + slug, "tvl_usd", 60) or _has(
            conn, "historical_tvl_" + slug, "tvl_usd", 60
        )
        caps["nvt"] = bool(coin_id) and _has(conn, "l1_" + coin_id, "nvt_ratio", 90)
        min_weeks = configured_min_history_weeks()
        caps["vertical_mc"] = bool(coin_id) and _has_weeks(
            conn, "chart_" + coin_id, "market_cap", min_weeks
        )
        caps["nvt_vertical"] = bool(coin_id) and _has_weeks(
            conn, "l1_" + coin_id, "nvt_ratio", min_weeks
        )
        caps["pf_vertical"] = _has_weeks(conn, "fees_" + slug, "holder_revenue_usd", min_weeks)
        caps["tvl_vertical"] = _has_weeks(conn, "protocol_tvl_" + slug, "tvl_usd", min_weeks)
        caps["short_history"] = (
            bool(coin_id)
            and _has_weeks(conn, "chart_" + coin_id, "market_cap", min_weeks)
            and not (
                bool(coin_id)
                and _has_weeks(conn, "chart_" + coin_id, "market_cap", FULL_HISTORY_WEEKS)
            )
        )
    elif asset_class == "us_stock":
        info = "stock_info_" + symbol
        caps["pe"] = _has(conn, info, "trailingPE") or _has(conn, info, "forwardPE")
        caps["revenue_growth"] = _has(conn, info, "revenueGrowth")
        caps["quality"] = _has(conn, info, "returnOnEquity") and (
            _has(conn, info, "operatingMargins")
            or _has(conn, "stock_financials_" + symbol, "net_income")
        )
        caps["financials"] = (
            _has(conn, "stock_financials_" + symbol, "ebitda", 1)
            and _has(conn, info, "enterpriseValue", 1)
            and _has(conn, "stock_financials_" + symbol, "ebitda", 8)
        )
        caps["pe_vertical"] = _has_weeks(conn, info, "trailingPE", 180) or _has_weeks(
            conn, info, "forwardPE", 180
        )
        caps["price"] = _has(conn, symbol, minimum=30)
    elif asset_class == "us_etf":
        caps["price"] = _has(conn, symbol, minimum=30)
        flow_key = _ETF_FLOW_SUBCATEGORY.get(symbol, f"etf_flow_{symbol}")
        caps["flow"] = _has(conn, flow_key, "net_flow_usd") or _has(conn, flow_key, "flow_usd")
    elif asset_class in ("us_index", "apac_index", "cn_equity"):
        key = _PRICE_SUBCATEGORY.get(symbol, symbol)
        caps["price"] = _has(conn, key, minimum=30)
    elif asset_class in ("energy", "industrial_metal"):
        key = "CL=F" if symbol == "CL" else symbol
        caps["price"] = _has(conn, key, minimum=30)
        cot_key = _COT_SUBCATEGORY.get(symbol)
        # 没有本品种持仓映射时保持 no_source，禁止把 WTI 持仓借给 BZ。
        caps["cot"] = bool(cot_key) and _has_weeks(conn, cot_key, "noncomm_net", 52, source="cftc")
        lme_key = _LME_SUBCATEGORY.get(symbol)
        caps["inventory"] = bool(lme_key) and _has_weeks(conn, lme_key, "stock", 52)
    elif asset_class == "precious_metal":
        caps["price"] = _has(conn, symbol, "close_usd", minimum=30) or _has(
            conn, symbol, "close", minimum=30
        )
        caps["real_rate"] = _has(conn, _FRED_SERIES["real_rate"])
        cot_key = _COT_SUBCATEGORY.get(symbol, f"{symbol}_FUTURES_COMEX")
        caps["cot"] = _has_weeks(conn, cot_key, "noncomm_net", 52, source="cftc")
        # 52 周训练后至少再产生 12 个偏离样本，才满足实际利率锚的分位门槛。
        caps["real_rate_anchor"] = (
            _paired_weeks(conn, (symbol, "close_usd"), ("DFII10", "value")) >= 63
            or _paired_weeks(conn, (symbol, "close"), ("DFII10", "value")) >= 63
        )
        caps["ratio"] = (
            symbol in ("XAU", "XAG")
            and _paired_weeks(conn, ("XAU", "close_usd"), ("XAG", "close_usd")) >= 12
        )
    elif asset_class == "rates_credit":
        caps["real_rate"] = _has(conn, _FRED_SERIES["real_rate"])
        caps["real_rate_vertical"] = _has_weeks(conn, _FRED_SERIES["real_rate"], "value", 180)
        caps["term_spread"] = _has(conn, _FRED_SERIES["term_spread"])
        caps["credit_spread"] = _has(conn, _FRED_SERIES["credit_spread"])
        caps["price"] = _has(conn, symbol, minimum=30)
    elif asset_class == "fx":
        caps["dollar"] = _has(conn, _FRED_SERIES["dollar"])
    return caps


def _methods(caps: Dict[str, bool], asset_class: str) -> Dict[str, bool]:
    if asset_class == "crypto":
        return {
            "token_holder_p_f": (
                caps.get("market_cap") and caps.get("fees") and caps.get("holder_revenue")
            ),
            "mc_tvl": caps.get("market_cap") and caps.get("tvl"),
            "nvt": caps.get("nvt"),
            # 12 周起可计算并标记 short_history；180 周才视为完整历史。
            "vertical": (
                caps.get("vertical_mc")
                or caps.get("nvt_vertical")
                or caps.get("pf_vertical")
                or caps.get("tvl_vertical")
            ),
        }
    if asset_class == "us_stock":
        return {
            "pe": caps.get("pe"),
            "revenue_growth": caps.get("revenue_growth"),
            "quality": caps.get("quality"),
            "ev_ebitda": caps.get("financials"),
            "vertical": caps.get("pe_vertical"),
        }
    if asset_class == "us_etf":
        return {
            "flow": caps.get("flow"),
            "index_earnings_yield": False,
            # ETF 无指数 PE/成分时没有可计算的基本面估值纵向分位。
            "vertical": False,
        }
    if asset_class in ("us_index", "apac_index", "cn_equity"):
        return {"vertical": False}
    if asset_class in ("energy", "industrial_metal"):
        return {
            "carry_inventory": caps.get("price") and caps.get("inventory"),
            "cot_z": caps.get("cot"),
            "cost_curve": caps.get("inventory"),
        }
    if asset_class == "precious_metal":
        return {
            "real_rate_anchor": caps.get("real_rate_anchor"),
            "gold_silver_ratio": caps.get("ratio"),
            "cot_z": caps.get("cot"),
            "vertical": bool(caps.get("real_rate_anchor") or caps.get("ratio") or caps.get("cot")),
        }
    if asset_class == "rates_credit":
        return {
            "real_rate": caps.get("real_rate"),
            "term_spread": caps.get("term_spread"),
            "credit_spread": caps.get("credit_spread"),
            "vertical": caps.get("real_rate_vertical"),
        }
    if asset_class == "fx":
        # DTWEXBGS 是美元指数/价格序列，不是 PPP 或 REER；无真源前不得计为估值。
        return {"ppp_reer": False}
    return {}


def build_coverage_matrix(
    dal_path: str = DEFAULT_DAL,
    registry: Optional[Registry] = None,
    close_ratio: float = 0.6,
) -> Dict[str, Any]:
    registry = registry or load_validated()
    conn = _connect(dal_path)
    groups_out: List[Dict[str, Any]] = []
    try:
        for group in registry.peer_groups:
            members_out: Dict[str, Any] = {}
            closed_members = 0
            vertical_members = 0
            for symbol in group.members:
                caps = _capabilities(conn, symbol, group.asset_class)
                methods = _methods(caps, group.asset_class)
                real = [name for name, ok in methods.items() if ok]
                has_vertical = bool(methods.get("vertical"))
                closed_members += len(real) >= 2 and has_vertical
                vertical_members += has_vertical
                members_out[symbol] = {
                    "capabilities": caps,
                    "methods": methods,
                    "real_method_count": len(real),
                    "has_vertical": has_vertical,
                }
            total = max(1, len(group.members))
            closure = closed_members / total
            min_members_ok = group.member_count >= registry.min_members
            closed = (
                min_members_ok
                and closure >= float(close_ratio)
                and (vertical_members / total) >= float(close_ratio)
            )
            any_real = any(item["real_method_count"] > 0 for item in members_out.values())
            if not min_members_ok:
                status = "insufficient_members"
            elif closed:
                status = "closed"
            elif any_real:
                status = "partial"
            else:
                status = "no_source"
            groups_out.append(
                {
                    "peer_group": group.name,
                    "asset_class": group.asset_class,
                    "leader": group.leader,
                    "member_count": len(group.members),
                    "min_members_ok": min_members_ok,
                    "members": members_out,
                    "closure_ratio": round(closure, 4),
                    "vertical_ratio": round(vertical_members / total, 4),
                    "closed": closed,
                    "status": status,
                }
            )
    finally:
        conn.close()

    closed_groups = sum(1 for item in groups_out if item["closed"])
    return {
        "schema": "coverage_matrix.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dal_db": str(dal_path),
        "min_members": registry.min_members,
        "g1_close_ratio": close_ratio,
        "groups": groups_out,
        "summary": {
            "total_groups": len(groups_out),
            "closed_groups": closed_groups,
            "partial_groups": sum(1 for item in groups_out if item["status"] == "partial"),
            "no_source_groups": sum(1 for item in groups_out if item["status"] == "no_source"),
            "insufficient_member_groups": sum(
                1 for item in groups_out if item["status"] == "insufficient_members"
            ),
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="BDSM 估值覆盖可行性矩阵")
    parser.add_argument("--dal", default=DEFAULT_DAL)
    parser.add_argument("--out", default="")
    parser.add_argument("--close-ratio", type=float, default=0.6)
    args = parser.parse_args(argv)

    matrix = build_coverage_matrix(args.dal, close_ratio=args.close_ratio)
    text = json.dumps(matrix, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print("saved:", args.out)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
