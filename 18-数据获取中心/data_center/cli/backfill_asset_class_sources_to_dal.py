"""backfill_asset_class_sources_to_dal — 多资产类别 own 源历史幂等回填 → 19 DAL ``mm_metrics``。

用途（SPEC-20261216-八维多资产类别真实维度 §4 P0-A）：
  非加密类别的 C1/C3 维度源当前只有"最近 1~3 天/1 个季度"的落库量，无法点亮任何
  维度。本脚本对三类长历史公开源做**一次性全量回填**（复用 18 域既有采集器的解析
  逻辑，不重写解析）：

  ========== ================================================== ==============
  source     sub_category                                       覆盖维度
  ========== ================================================== ==============
  cot        GOLD/SILVER/COPPER_FUTURES_COMEX、WTI_CRUDE/        precious_metal /
             NAT_GAS_FUTURES_NYMEX  （周频持仓，1986 起）        industrial_metal /
                                                                energy 的 C1
  lme        LME_COPPER/ZINC/NICKEL_STOCK（日频库存，约 1 年）  industrial_metal 的 C1/C3/C6
  wgc        GOLD_SUPPLY_DEMAND（季频供需，2015 起）            precious_metal 的 C3
  eia        EIA_CRUDE_OIL_STOCKS / EIA_GASOLINE_STOCKS        energy 的 C3
             （周频库存，1982/1990 起）
  ========== ================================================== ==============

为什么 eia 而不是 FRED：原调度配置的 FRED ``WCESTUS1``/``WGTSTUS1`` 在 2026-12-17
实测 ``fredgraph.csv`` 返回 404（FRED 已下线该 EIA 序列），长期静默 0 行；改采 EIA
官方周表（免 Key）。FRED 长历史系列（DFII10/VIXCLS 等）仍走既有
``backfill_fred_series_to_dal.py``。

执行纪律（硬约束，同 ``backfill_fred_series_to_dal.py``）：
    * 回填一律在**云端**执行（43.160.201.117，DB 属主 luke）：
      ``cd /home/luke/dreambuddy/18-数据获取中心 && sudo -n -u luke -H \\
        python3 -m data_center.cli.backfill_asset_class_sources_to_dal --apply``
    * 写前自动 ``.backup`` 目标库到 19 ``data/backups/``（``--no-backup`` 仅限 dry-run/测试）。
    * **禁止**在本地对生产库 ``--apply``；本地只跑 dry-run 或临时库测试。
    * 幂等：``INSERT OR REPLACE``，主键 ``(source, sub_category, metric_name, timestamp)``，
      可重复执行。

timestamp / PIT 口径（低频源**不**前向填充）：
    * COT 周二持仓 → 周五 15:30 ET 发布：``timestamp = report_date + 3d 20:30Z``；
    * LME 当日库存 → 次日公布：``timestamp = data_date + 1d 12:00Z``；
    * WGC 季末数据 → 季后约 1 月发布：``timestamp = quarter_end + 30d 12:00Z``。
  面板层 ``available_at = timestamp``，故写入发布点而非数据点时 PIT 天然保守，
  满足 SPEC §3 验收 4/5（低频按真实发布点绘制、追加新数据不改历史前缀）。

边界（SPEC §1.2）：
    * 只回填非加密商品类别；**不含** BTC COT（crypto C1 已由既有 ``cftc`` 源覆盖，
      混源会破坏现有加密序列）；
    * WGC 使用**独立** sub_category ``GOLD_SUPPLY_DEMAND``（季频序列化在一列，
      避免 ``q{N}_{year}`` 每季一个 sub_category 无法成序列）；
    * 季频/周频序列禁止先日频前向填充再算 MA/BOLL（由 23 域 day_agg 注册保证）。

用法：
    # dry-run（只抓取 + 打印计划，不写库）
    python3 -m data_center.cli.backfill_asset_class_sources_to_dal
    # 只回填 COT
    python3 -m data_center.cli.backfill_asset_class_sources_to_dal --sources cot --apply
"""

from __future__ import annotations

import argparse
import calendar
import json
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DST = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"

INSERT_SQL = (
    "INSERT OR REPLACE INTO mm_metrics "
    "(source, sub_category, metric_name, metric_value, timestamp) VALUES (?,?,?,?,?)"
)

# --- COT（CFTC，周频）----------------------------------------------------
COT_SOURCE = "cftc_cot"
COT_MARKETS = ("gold", "silver", "copper", "wti", "natgas")
COT_METRICS = (
    "noncomm_long",
    "noncomm_short",
    "noncomm_net",
    "comm_long",
    "comm_short",
    "comm_net",
    "open_interest",
)
COT_DEFAULT_START_YEAR = 2015
COT_RELEASE_LAG_DAYS = 3  # 周二持仓 → 周五 CFTC 发布
COT_RELEASE_HOUR_UTC = 20  # 15:30 ET ≈ 20:30 UTC
COT_RELEASE_MINUTE_UTC = 30
COT_FETCH_LIMIT = 20000

# --- LME（westmetall，日频）---------------------------------------------
LME_SOURCE = "westmetall_lme"
LME_METALS = ("cu", "zn", "ni")
LME_METRICS = ("stock", "cash_settlement", "three_month", "spread_3m_cash")
LME_RELEASE_LAG_DAYS = 1
LME_RELEASE_HOUR_UTC = 12

# --- WGC（世界黄金协会，季频）-------------------------------------------
WGC_SOURCE = "gold_supply_demand"
WGC_SUB_CATEGORY = "GOLD_SUPPLY_DEMAND"
WGC_METRICS = (
    "total_supply",
    "mine_production",
    "recycled_gold",
    "net_producer_hedging",
    "jewellery",
    "bar_and_coin",
    "gold_etfs",
    "central_banks",
    "technology",
    "total_demand",
    "supply_demand_balance",
    "otc_and_other",
    "central_bank_yoy_pct",
    "mine_production_yoy_pct",
)
WGC_DEFAULT_START_YEAR = 2015
WGC_RELEASE_LAG_DAYS = 30

# --- EIA（周度石油库存，替代已下线的 FRED WCESTUS1/WGTSTUS1）------------
EIA_SOURCE = "eia"
EIA_SERIES = ("WCESTUS1", "WGTSTUS1")
EIA_METRICS = ("stocks_kbbl",)
EIA_RELEASE_LAG_DAYS = 5  # 周五截止 → 下周三 10:30 ET 发布
EIA_RELEASE_HOUR_UTC = 15
EIA_RELEASE_MINUTE_UTC = 30


def parse_data_date(value) -> date | None:
    """``metrics['date']`` → date；兼容 ``2026-12-08`` 与 ``2026-12-08T00:00:00.000``。"""
    if value is None:
        return None
    text = str(value).strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def release_ts(day: date, *, lag_days: int, hour_utc: int, minute_utc: int = 0) -> int:
    """数据日 + 发布滞后 → 发布时刻 unix 秒（UTC）。"""
    moment = datetime(
        day.year, day.month, day.day, hour_utc, minute_utc, tzinfo=timezone.utc
    ) + timedelta(days=int(lag_days))
    return int(moment.timestamp())


def _numeric(metrics: dict, names: tuple[str, ...]) -> list[tuple[str, float]]:
    """白名单内数值指标（字符串如 ``market``/``date``/``asset`` 天然被过滤）。"""
    return [
        (name, float(metrics[name]))
        for name in names
        if isinstance(metrics.get(name), (int, float)) and not isinstance(metrics.get(name), bool)
    ]


def cot_rows(
    records: list,
    *,
    start_year: int = COT_DEFAULT_START_YEAR,
    lag_days: int = COT_RELEASE_LAG_DAYS,
) -> list[tuple]:
    """COT DataRecord → mm_metrics 行（timestamp=发布点，跳过 market/date 等字符串）。"""
    rows: list[tuple] = []
    for rec in records:
        metrics = dict(getattr(rec, "metrics", None) or {})
        day = parse_data_date(metrics.get("date"))
        if day is None or day.year < start_year:
            continue
        ts = release_ts(
            day,
            lag_days=lag_days,
            hour_utc=COT_RELEASE_HOUR_UTC,
            minute_utc=COT_RELEASE_MINUTE_UTC,
        )
        for name, value in _numeric(metrics, COT_METRICS):
            rows.append((COT_SOURCE, rec.sub_category, name, value, ts))
    return rows


def lme_rows(
    records: list,
    *,
    start_year: int = COT_DEFAULT_START_YEAR,
    lag_days: int = LME_RELEASE_LAG_DAYS,
) -> list[tuple]:
    """LME DataRecord → mm_metrics 行（asset 为字符串，跳过）。"""
    rows: list[tuple] = []
    for rec in records:
        metrics = dict(getattr(rec, "metrics", None) or {})
        day = parse_data_date(metrics.get("date"))
        if day is None or day.year < start_year:
            continue
        ts = release_ts(day, lag_days=lag_days, hour_utc=LME_RELEASE_HOUR_UTC)
        for name, value in _numeric(metrics, LME_METRICS):
            rows.append((LME_SOURCE, rec.sub_category, name, value, ts))
    return rows


def quarter_end(year: int, quarter: int) -> date:
    month = quarter * 3
    return date(year, month, calendar.monthrange(year, month)[1])


def wgc_rows(
    records: list,
    *,
    start_year: int = WGC_DEFAULT_START_YEAR,
    lag_days: int = WGC_RELEASE_LAG_DAYS,
) -> list[tuple]:
    """WGC 季频供需 → mm_metrics 行（统一 sub_category ``GOLD_SUPPLY_DEMAND``）。"""
    rows: list[tuple] = []
    for rec in records:
        metrics = dict(getattr(rec, "metrics", None) or {})
        day = parse_data_date(metrics.get("date"))
        if day is None or day.year < start_year:
            continue
        ts = release_ts(day, lag_days=lag_days, hour_utc=LME_RELEASE_HOUR_UTC)
        for name, value in _numeric(metrics, WGC_METRICS):
            rows.append((WGC_SOURCE, WGC_SUB_CATEGORY, name, value, ts))
    return rows


def eia_rows(
    records: list,
    *,
    start_year: int = COT_DEFAULT_START_YEAR,
    lag_days: int = EIA_RELEASE_LAG_DAYS,
) -> list[tuple]:
    """EIA 周度库存 → mm_metrics 行（timestamp=WPSR 发布点）。"""
    rows: list[tuple] = []
    for rec in records:
        metrics = dict(getattr(rec, "metrics", None) or {})
        day = parse_data_date(metrics.get("date"))
        if day is None or day.year < start_year:
            continue
        ts = release_ts(
            day,
            lag_days=lag_days,
            hour_utc=EIA_RELEASE_HOUR_UTC,
            minute_utc=EIA_RELEASE_MINUTE_UTC,
        )
        for name, value in _numeric(metrics, EIA_METRICS):
            rows.append((EIA_SOURCE, rec.sub_category, name, value, ts))
    return rows


def _dedupe(rows: list[tuple]) -> list[tuple]:
    """同主键后写优先（保持 INSERT OR REPLACE 语义，避免批内重复）。"""
    merged: dict[tuple, tuple] = {}
    for row in rows:
        merged[(row[0], row[1], row[2], row[4])] = row
    return [merged[k] for k in sorted(merged, key=lambda k: (k[3], k[0], k[1], k[2]))]


def _backup(dst: Path, tag: str, scope: list[tuple[str, str]] | None = None) -> Path:
    """写前备份：落在**目标库同级** ``backups/``（跨 worktree 也正确）。

    ``scope`` 为空 → 整库 ``.backup``；给出受影响 (source, sub_category) 列表 →
    只备份这些切片。生产库约 19G 且磁盘余量不足时用切片模式（本脚本的写入只新增
    历史行，切片足够回滚）。
    """
    backup_dir = dst.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    suffix = "slice" if scope else "full"
    backup_path = backup_dir / f"dreambuddy_core-asset_class_backfill_{tag}.{suffix}.{stamp}.db"
    dst_conn = sqlite3.connect(backup_path, uri=True)
    try:
        dst_conn.execute("ATTACH ? AS src", (f"file:{dst.as_posix()}?mode=ro",))
        if not scope:
            dst_conn.execute("CREATE TABLE mm_metrics AS SELECT * FROM src.mm_metrics")
        else:
            dst_conn.execute("CREATE TABLE mm_metrics AS SELECT * FROM src.mm_metrics WHERE 0")
            for source, sub_category in scope:
                dst_conn.execute(
                    "INSERT INTO mm_metrics SELECT * FROM src.mm_metrics "
                    "WHERE source=? AND sub_category=?",
                    (source, sub_category),
                )
        dst_conn.commit()
    finally:
        dst_conn.close()
    return backup_path


def apply_rows(
    dst: Path,
    rows: list[tuple],
    *,
    backup: bool,
    tag: str,
    backup_slice: bool = False,
) -> dict:
    """幂等写入并按 sub_category 汇总 delta（写前 .backup，可切片）。"""
    rows = _dedupe(rows)
    subs = sorted({(r[0], r[1]) for r in rows})
    if backup:
        print(f"  backup -> {_backup(dst, tag, subs if backup_slice else None).name}", flush=True)
    conn = sqlite3.connect(dst)
    try:
        stats: dict = {}
        before = {
            sub: conn.execute(
                "SELECT COUNT(*) FROM mm_metrics WHERE source=? AND sub_category=?", sub
            ).fetchone()[0]
            for sub in subs
        }
        conn.executemany(INSERT_SQL, rows)
        conn.commit()
        for sub in subs:
            after = conn.execute(
                "SELECT COUNT(*) FROM mm_metrics WHERE source=? AND sub_category=?", sub
            ).fetchone()[0]
            span = conn.execute(
                "SELECT MIN(timestamp), MAX(timestamp) FROM mm_metrics "
                "WHERE source=? AND sub_category=?",
                sub,
            ).fetchone()
            stats[f"{sub[0]}:{sub[1]}"] = {
                "before": before[sub],
                "after": after,
                "min_ts": span[0],
                "max_ts": span[1],
            }
    finally:
        conn.close()
    return stats


def _grid_coverage(rows: list[tuple]) -> dict:
    """dry-run 摘要：每个 sub_category 的指标数/时间点数/时间区间。"""
    summary: dict = {}
    for source, sub, _name, _value, ts in rows:
        key = f"{source}:{sub}"
        item = summary.setdefault(
            key, {"metrics": set(), "points": set(), "min_ts": ts, "max_ts": ts}
        )
        item["metrics"].add(_name)
        item["points"].add(ts)
        item["min_ts"] = min(item["min_ts"], ts)
        item["max_ts"] = max(item["max_ts"], ts)
    return {
        key: {
            "n_metrics": len(v["metrics"]),
            "n_points": len(v["points"]),
            "min_ts": v["min_ts"],
            "max_ts": v["max_ts"],
        }
        for key, v in summary.items()
    }


def fetch_cot(markets: tuple[str, ...], limit: int) -> list:
    from data_center.collectors.finance.cftc_cot_collector import CftcCotCollector

    collector = CftcCotCollector()
    records: list = []
    for market in markets:
        fetched = collector.fetch(
            {
                "market": market,
                "limit": limit,
                "history": True,
                # 服务端下推主合约，否则多合约挤占 limit 窗口（天然气只能回溯到 2019）
                "contract_filter": True,
            }
        )
        print(f"[cot] {market}: fetched {len(fetched)} records", flush=True)
        records.extend(fetched)
    return records


def fetch_lme(metals: tuple[str, ...]) -> list:
    from data_center.collectors.finance.westmetall_lme_collector import WestmetallLmeCollector

    collector = WestmetallLmeCollector()
    records: list = []
    for metal in metals:
        fetched = collector.fetch({"metals": [metal], "history": True})
        print(f"[lme] {metal}: fetched {len(fetched)} records", flush=True)
        records.extend(fetched)
    return records


def fetch_wgc(start_year: int, end_year: int, sleep_sec: float) -> list:
    from data_center.collectors.chain.gold_supply_demand_collector import (
        GoldSupplyDemandCollector,
    )

    collector = GoldSupplyDemandCollector()
    now = datetime.now(timezone.utc).date()
    records: list = []
    for year in range(start_year, end_year + 1):
        for quarter in (1, 2, 3, 4):
            # 发布滞后约 1 个月：季末 + 45 天仍未过的季度不请求（尚未发布）
            if quarter_end(year, quarter) + timedelta(days=45) > now:
                continue
            fetched = collector.fetch({"quarter": quarter, "year": year})
            if fetched:
                records.extend(fetched)
        print(f"[wgc] {year}: cumulative {len(records)} records", flush=True)
        time.sleep(sleep_sec)
    return records


def fetch_eia(series: tuple[str, ...]) -> list:
    from data_center.collectors.finance.eia_weekly_stocks_collector import (
        EiaWeeklyStocksCollector,
    )

    collector = EiaWeeklyStocksCollector()
    records: list = []
    for key in series:
        fetched = collector.fetch({"series": key, "history": True})
        print(f"[eia] {key}: fetched {len(fetched)} records", flush=True)
        records.extend(fetched)
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="多资产类别 own 源历史幂等回填 → 19 DAL mm_metrics（P0-A）"
    )
    parser.add_argument("--sources", nargs="+", default=["cot", "lme", "wgc", "eia"])
    parser.add_argument("--dst", default=str(DEFAULT_DST))
    parser.add_argument("--apply", action="store_true", help="实际写入（默认 dry-run）")
    parser.add_argument("--no-backup", action="store_true", help="跳过 .backup（仅限测试）")
    parser.add_argument(
        "--backup-slice",
        action="store_true",
        help="只备份受影响的 (source, sub_category) 切片（生产库大/磁盘余量不足时用）",
    )
    parser.add_argument("--start-year", type=int, default=COT_DEFAULT_START_YEAR)
    parser.add_argument("--cot-markets", nargs="+", default=list(COT_MARKETS))
    parser.add_argument("--cot-limit", type=int, default=COT_FETCH_LIMIT)
    parser.add_argument("--lme-metals", nargs="+", default=list(LME_METALS))
    parser.add_argument("--wgc-start-year", type=int, default=WGC_DEFAULT_START_YEAR)
    parser.add_argument("--wgc-sleep", type=float, default=0.3)
    parser.add_argument("--eia-series", nargs="+", default=list(EIA_SERIES))
    args = parser.parse_args(argv)

    dst = Path(args.dst)
    end_year = datetime.now(timezone.utc).year
    rows: list[tuple] = []

    if "cot" in args.sources:
        rows += cot_rows(
            fetch_cot(tuple(args.cot_markets), args.cot_limit), start_year=args.start_year
        )
    if "lme" in args.sources:
        rows += lme_rows(fetch_lme(tuple(args.lme_metals)), start_year=args.start_year)
    if "wgc" in args.sources:
        rows += wgc_rows(
            fetch_wgc(args.wgc_start_year, end_year, args.wgc_sleep),
            start_year=args.wgc_start_year,
        )
    if "eia" in args.sources:
        rows += eia_rows(fetch_eia(tuple(args.eia_series)), start_year=args.start_year)

    print(
        f"[asset_class_backfill] rows={len(rows)} apply={args.apply} dst={dst}",
        flush=True,
    )
    if not rows:
        print("  无可用记录（上游端点未返回数据）")
        return 0
    summary = _grid_coverage(rows)
    print(f"  coverage: {json.dumps(summary, ensure_ascii=False)}", flush=True)
    if not args.apply:
        print("  dry-run：未写库；确认后加 --apply（云端执行，先 .backup）")
        return 0
    stats = apply_rows(
        dst,
        rows,
        backup=not args.no_backup,
        tag="-".join(args.sources),
        backup_slice=args.backup_slice,
    )
    print(f"  写入完成：{json.dumps(stats, ensure_ascii=False)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
