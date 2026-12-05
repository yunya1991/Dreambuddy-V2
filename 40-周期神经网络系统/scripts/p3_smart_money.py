#!/usr/bin/env python3
"""P3 聪明钱采集（L4 维度三扩展，v0.7）：CFTC 持仓 + 稳定币供应。

CFTC：18 域 cftc_cot 是唯一写入口（每周入库 records），本脚本只读复用；
      仅当 18 域无数据时才直采 CFTC 公共 API（仍不回写，避免双写口径漂移）。
稳定币：DefiLlama USDT/USDC 流通量及日/周/月环比（日更，本脚本写入口）。
扩展 fund_flow.json 的 smart_money 字段。
"""

import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db_access  # 2026-11-10 修复：数据源跟随 DATA_CENTER_BACKEND（postgres|sqlite）

# R-42-04/P1-03：DREAMBUDDY_ROOT 环境变量统一模块根路径；未设置时按 __file__ 推导（仓库内模块同级布局）
_DREAMBUDDY_ROOT = os.environ.get("DREAMBUDDY_ROOT") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

# 2026-11-10 修复：移除 SQLite 旧库直连，写入统一走 db_access（跟随 DATA_CENTER_BACKEND）
FF = os.path.join(_DREAMBUDDY_ROOT, "40-周期神经网络系统", "fund_flow.json")

CFTC_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
LLAMA_URL = "https://stablecoins.llama.fi/stablecoins?includePrices=false"


def http_json(url, params=None, max_retries=3, base_delay=1.0):
    """HTTP GET JSON，网络错误自动重试（指数退避）。重试后仍失败则抛出。"""
    import http.client
    import urllib.error
    import urllib.parse
    import urllib.request

    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    last_exc = None
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except (
            urllib.error.URLError,
            http.client.IncompleteRead,
            TimeoutError,
            json.JSONDecodeError,
        ) as exc:
            last_exc = exc
            if attempt < max_retries - 1:
                delay = base_delay * (2**attempt)
                print(
                    f"  [retry] http_json attempt {attempt+1}/{max_retries} failed: {exc}; sleep {delay}s"
                )
                time.sleep(delay)
    raise last_exc


def upsert_record(conn, source, category, sub, ts_iso, metrics, raw):
    # 2026-11-10 修复：写入走 db_access（跟随 DATA_CENTER_BACKEND），conn 参数保留兼容签名
    dedupe_key = f"{source}|{category}|{sub}|{ts_iso}"
    return db_access.insert_record(
        dedupe_key=dedupe_key,
        source=source,
        category=category,
        sub_category=sub,
        timestamp=ts_iso,
        metrics=metrics,
        raw=raw,
    )


def fetch_cftc_btc(conn):
    """CME Bitcoin 期货持仓（主合约，周更）。fail-open：拉取失败返回 (None, 0, 0)。

    2026-12-05 P4：优先读取 18 域 cftc_cot 的入库记录（单一写入口）；
    18 域暂无数据时才直采 CFTC，且不回写 records，避免双写。
    """
    canonical = db_access.query_latest_cftc_metrics("BTC_FUTURES_CME")
    if canonical:
        print("[ok] CFTC COT 读取 18 域 cftc_cot（单一写入口，跳过直采）")
        return canonical, 0, 1

    try:
        rows = http_json(
            CFTC_URL,
            {
                "$limit": 60,
                "commodity_name": "BITCOIN",
                "$order": "report_date_as_yyyy_mm_dd DESC",
            },
        )
    except Exception as exc:  # noqa: BLE001  fail-open：CFTC 数据缺失不中止脚本
        print(f"[warn] CFTC fetch failed: {exc}")
        return None, 0, 0
    # 主合约：CHICAGO MERCANTILE EXCHANGE 的 BITCOIN（非 Nano/Micro）
    cme = [
        r
        for r in rows
        if "CHICAGO MERCANTILE" in r.get("market_and_exchange_names", "")
        and r.get("contract_market_name", "").strip() == "BITCOIN"
    ]
    latest = None
    for r in cme:
        date_str = r.get("report_date_as_yyyy_mm_dd", "")[:10]
        if not date_str:
            continue
        noncomm_long = int(r.get("noncomm_positions_long_all", 0))
        noncomm_short = int(r.get("noncomm_positions_short_all", 0))
        comm_long = int(r.get("comm_positions_long_all", 0))
        comm_short = int(r.get("comm_positions_short_all", 0))
        oi = int(r.get("open_interest_all", 0))
        metrics = {
            "noncomm_long": noncomm_long,
            "noncomm_short": noncomm_short,
            "noncomm_net": noncomm_long - noncomm_short,
            "comm_long": comm_long,
            "comm_short": comm_short,
            "comm_net": comm_long - comm_short,
            "open_interest": oi,
            "date": date_str,
        }
        if latest is None:
            latest = metrics
    return latest, 0, len(cme)


def fetch_stablecoins(conn):
    """DefiLlama 稳定币流通量（USDT/USDC，日更）。fail-open：拉取失败返回 ({}, 0)。"""
    try:
        d = http_json(LLAMA_URL)
    except Exception as exc:  # noqa: BLE001  fail-open：稳定币数据缺失不中止脚本
        print(f"[warn] DefiLlama fetch failed: {exc}")
        return {}, 0
    assets = {a["symbol"]: a for a in d.get("peggedAssets", [])}
    now = datetime.now(timezone.utc)
    ts_iso = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    results = {}
    inserted = 0
    for sym in ("USDT", "USDC"):
        a = assets.get(sym)
        if not a:
            continue
        circ = a.get("circulating", {}).get("peggedUSD")
        prev_day = a.get("circulatingPrevDay", {}).get("peggedUSD")
        prev_week = a.get("circulatingPrevWeek", {}).get("peggedUSD")
        prev_month = a.get("circulatingPrevMonth", {}).get("peggedUSD")
        metrics = {
            "circulating_usd": circ,
            "change_1d_pct": round((circ / prev_day - 1) * 100, 4) if prev_day else None,
            "change_7d_pct": round((circ / prev_week - 1) * 100, 4) if prev_week else None,
            "change_30d_pct": round((circ / prev_month - 1) * 100, 4) if prev_month else None,
            "date": ts_iso[:10],
        }
        if upsert_record(conn, "defillama", "stablecoin", sym, ts_iso, metrics, {"symbol": sym}):
            inserted += 1
        results[sym] = metrics
    return results, inserted


def main():
    now = datetime.now(timezone.utc).isoformat()
    conn = None  # 2026-11-10 修复：写入走 db_access，conn 仅作兼容占位

    cftc_latest, cftc_ins, cftc_n = fetch_cftc_btc(conn)
    stable, stable_ins = fetch_stablecoins(conn)
    # 2026-11-10 修复：commit/close 由 db_access.insert_record 内部处理

    print(f"CFTC BTC CME: rows={cftc_n} inserted={cftc_ins} latest={cftc_latest}")
    for sym, m in stable.items():
        print(
            f"{sym}: circ={m['circulating_usd']:.0f} 1d={m['change_1d_pct']}% 7d={m['change_7d_pct']}% 30d={m['change_30d_pct']}%"
        )

    # 扩展 fund_flow.json 的 smart_money 字段
    with open(FF) as f:
        ff = json.load(f)

    usdt = stable.get("USDT", {})
    smart_money = {
        "generated_at": now,
        "cftc_btc": {
            "date": cftc_latest["date"] if cftc_latest else None,
            "noncomm_net": cftc_latest["noncomm_net"] if cftc_latest else None,
            "noncomm_long": cftc_latest["noncomm_long"] if cftc_latest else None,
            "noncomm_short": cftc_latest["noncomm_short"] if cftc_latest else None,
            "open_interest": cftc_latest["open_interest"] if cftc_latest else None,
            "note": "非商业净头寸>0=投机资金净多；周更数据",
        },
        "stablecoin_supply": {
            "usdt": usdt,
            "note": "稳定币供应增长=加密资金流入代理；收缩=流出信号",
        },
        "note": "聪明钱观测：CFTC 投机头寸 + 稳定币供应变化",
    }
    ff["smart_money"] = smart_money

    with open(FF, "w") as f:
        json.dump(ff, f, ensure_ascii=False, indent=2)

    print(f"saved: {FF}")


if __name__ == "__main__":
    main()
