#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BDSM 估值 P0-04 历史数据回填（云端执行，幂等写 mm_metrics）。

安全默认：
* 不带 ``--execute`` 只打印任务计划，不访问网络、不写库；
* ``--execute`` 也必须显式 ``--dst``，防止误写本地生产库；
* 生产执行：先 sqlite3 .backup，再 ``sudo -u luke``，代码必须来自 GitHub；
* 逐标的 fail-open，单个失败不影响其他标的；报告区分 ok/empty/error。

示例（仓库根目录）：
    PYTHONPATH=18-数据获取中心:19-数据访问层 \\
    python3 -m data_center.scripts.backfill_valuation_inputs \\
      --tasks fees,tvl,financials,cot,lme,gold --dry-run

    PYTHONPATH=18-数据获取中心:19-数据访问层 \\
    python3 -m data_center.scripts.backfill_valuation_inputs \\
      --tasks fees,tvl,financials,cot,lme,gold --execute \\
      --dst /tmp/valuation_backfill_test.db
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from dreambuddy_dal.valuation_backfill import expand_record, write_metric_rows

# .../dreambuddy-v2/18-数据获取中心/data_center/scripts/本文件
REPO_ROOT = Path(__file__).resolve().parents[3]
PEER_GROUPS_PATH = REPO_ROOT / "40-周期神经网络系统" / "config" / "peer_groups.json"
DEFAULT_REPORT_DIR = Path("/tmp")

# 只映射有明确协议收入/TVL 的资产；L1 链不得硬套 DeFi 协议收入。
# value_capture_ratio 暂不猜：优先采集真实 dailyHoldersRevenue。
PROTOCOL_SLUGS: Dict[str, str] = {
    "UNI": "uniswap",
    "AAVE": "aave",
    "ARB": "arbitrum",
    # OP 主网费用在该接口无稳定同名聚合 slug，保持缺口，不用 bridge 费替代。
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

# P0-B 长历史市值：写入独立子类 mcap_hist_<coin_id>，不动 chart_<coin_id>。
# SOL 在 Coin Metrics 社区 API 无权限（403），不登记、不用别的源顶替。
MCAP_HIST_COINS: Dict[str, str] = {
    "BTC": "bitcoin",
    "ETH": "ethereum",
    "UNI": "uniswap",
    "AAVE": "aave",
}

COT_MARKETS = ("gold", "silver", "platinum", "palladium", "copper", "wti", "natgas")
LME_METALS = ("cu", "ni", "zn")
# 贵金属实际利率锚 + 利率/信用方法所需的 FRED 序列（日频，全历史幂等展开）。
FRED_RATE_SERIES = ("DFII10", "T10Y2Y", "BAMLH0A0HYM2", "T10YIE", "DTWEXBGS")


def load_universe(path: Path = PEER_GROUPS_PATH) -> Dict[str, List[str]]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    stocks: List[str] = []
    crypto: List[str] = []
    for group in payload.get("peer_groups") or []:
        if group.get("asset_class") == "us_stock":
            target = stocks
        elif group.get("asset_class") == "crypto":
            target = crypto
        else:
            continue
        for symbol in group.get("members") or []:
            if symbol not in target:
                target.append(symbol)
    return {"us_stock": stocks, "crypto": crypto}


def build_plan(
    tasks: Sequence[str],
    *,
    protocols: Optional[Sequence[str]] = None,
    stocks: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    universe = load_universe()
    protocol_filter = {item.upper() for item in protocols or []}
    stock_filter = {item.upper() for item in stocks or []}
    plan: List[Dict[str, Any]] = []

    def add(task: str, target: str, params: Dict[str, Any]) -> None:
        if task in tasks:
            plan.append({"task": task, "target": target, "params": params})

    for coin, slug in PROTOCOL_SLUGS.items():
        if protocol_filter and coin not in protocol_filter and slug not in protocol_filter:
            continue
        add(
            "fees",
            coin,
            {"route": "protocol_fees", "protocol": slug, "include_holder_revenue": True},
        )
        add("tvl", coin, {"route": "protocol_tvl", "protocol": slug})

    for coin, coin_id in MCAP_HIST_COINS.items():
        if protocol_filter and coin not in protocol_filter and coin_id not in protocol_filter:
            continue
        add("mcap_hist", coin, {"route": "mcap_hist", "coin_id": coin_id})

    for symbol in universe["us_stock"]:
        if stock_filter and symbol not in stock_filter:
            continue
        add(
            "financials",
            symbol,
            {
                "route": "stock_financials",
                "symbol": symbol,
                "quarters": 8,
            },
        )
        add("stock_info", symbol, {"route": "stock_info", "symbol": symbol})

    for market in COT_MARKETS:
        add("cot", market, {"market": market, "history": True})
    for metal in LME_METALS:
        add("lme", metal, {"metal": metal, "history": True})
    for series in FRED_RATE_SERIES:
        add("fred", series, {"series": series, "historical": True})
    for offset in range(10):
        year = datetime.now(timezone.utc).year
        quarter = (datetime.now(timezone.utc).month - 1) // 3 + 1 - 1 - offset
        while quarter <= 0:
            quarter += 4
            year -= 1
        add("gold", f"{year}Q{quarter}", {"quarter": quarter, "year": year})
    return plan


def _collector_for(task: str):
    # 惰性导入：云端 luke 环境只装了 fees/tvl 需要的最小依赖，
    # 顶层导入 yfinance/gold/cftc/westmetall 会让 CLI 在纯的费用/TVL 回填时 ImportError。
    if task in {"fees", "tvl"}:
        from data_center.collectors.chain.defillama_collector import DeFiLlamaCollector

        return DeFiLlamaCollector()
    if task == "mcap_hist":
        from data_center.collectors.chain.coinmetrics_collector import CoinMetricsCollector

        return CoinMetricsCollector()
    if task in {"financials", "stock_info"}:
        from data_center.collectors.finance.yfinance_collector import YFinanceCollector

        return YFinanceCollector()
    if task == "cot":
        from data_center.collectors.finance.cftc_cot_collector import CftcCotCollector

        return CftcCotCollector()
    if task == "lme":
        from data_center.collectors.finance.westmetall_lme_collector import (
            WestmetallLmeCollector,
        )

        return WestmetallLmeCollector()
    if task == "fred":
        from data_center.collectors.macro.fred_collector import FredCollector

        return FredCollector()
    if task == "gold":
        from data_center.collectors.chain.gold_supply_demand_collector import (
            GoldSupplyDemandCollector,
        )

        return GoldSupplyDemandCollector()
    raise ValueError(f"unsupported task: {task}")


def run_backfill(
    plan: Sequence[Dict[str, Any]],
    *,
    dst: Path,
    execute: bool,
    sleep_seconds: float = 0.15,
    observed_at: Optional[int] = None,
) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        "schema": "valuation_backfill_report.v1",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "execute": execute,
        "dst": str(dst),
        "total": len(plan),
        "ok": 0,
        "empty": 0,
        "error": 0,
        "rows": 0,
        "by_task": {},
        "items": [],
    }
    if not execute:
        report["plan"] = list(plan)
        return report

    for item in plan:
        task, target, params = item["task"], item["target"], item["params"]
        started = time.monotonic()
        entry: Dict[str, Any] = {
            "task": task,
            "target": target,
            "status": "empty",
            "rows": 0,
        }
        try:
            records = _collector_for(task).fetch(params)
            rows = [row for record in records for row in expand_record(record)]
            if rows:
                result = write_metric_rows(str(dst), rows, observed_at=observed_at)
                entry.update(
                    status="ok", rows=len(rows), vintage_appended=result["vintage_appended"]
                )
                report["ok"] += 1
                report["rows"] += len(rows)
            else:
                report["empty"] += 1
        except Exception as exc:  # fail-open：记录并继续下一标的
            entry.update(status="error", error=f"{type(exc).__name__}: {exc}")
            report["error"] += 1
        entry["elapsed_ms"] = round((time.monotonic() - started) * 1000, 1)
        report["items"].append(entry)
        stats = report["by_task"].setdefault(task, {"ok": 0, "empty": 0, "error": 0, "rows": 0})
        stats[entry["status"]] += 1
        stats["rows"] += entry["rows"]
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tasks",
        default="fees,tvl,financials,cot,lme,fred,gold",
        help="逗号分隔：fees,tvl,mcap_hist,financials,stock_info,cot,lme,fred,gold",
    )
    parser.add_argument("--protocols", help="仅执行这些币种/slug，逗号分隔")
    parser.add_argument("--stocks", help="仅执行这些美股，逗号分隔")
    parser.add_argument("--dst", type=Path, help="目标 SQLite；--execute 时必填")
    parser.add_argument("--execute", action="store_true", help="真正访问网络并写库")
    parser.add_argument("--report", type=Path, help="JSON 报告路径")
    parser.add_argument("--sleep", type=float, default=0.15)
    args = parser.parse_args(argv)

    tasks = [item.strip() for item in args.tasks.split(",") if item.strip()]
    allowed = {
        "fees",
        "tvl",
        "mcap_hist",
        "financials",
        "stock_info",
        "cot",
        "lme",
        "fred",
        "gold",
    }
    unknown = sorted(set(tasks) - allowed)
    if unknown:
        parser.error(f"unknown tasks: {unknown}")
    if args.execute and args.dst is None:
        parser.error("--execute requires explicit --dst")

    plan = build_plan(
        tasks,
        protocols=args.protocols.split(",") if args.protocols else None,
        stocks=args.stocks.split(",") if args.stocks else None,
    )
    report = run_backfill(
        plan,
        dst=args.dst or Path("/tmp/unused.db"),
        execute=args.execute,
        sleep_seconds=args.sleep,
    )
    report_text = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report_text + "\n", encoding="utf-8")
    print(report_text)
    return 0 if report["error"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
