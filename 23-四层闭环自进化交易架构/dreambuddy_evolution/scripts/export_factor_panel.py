"""只读导出因子面板：把 19-DAL ``mm_metrics`` 中白名单 source 的指标导出为独立面板
sqlite，供训练/审计使用。**只读源库、绝不写生产库**，且可重复执行（幂等）。

背景（SPEC-DimensionMoE §1.4 / RESEARCH-20261203）：训练面板此前只导 36 因子清单，
漏掉云端已采集的 bgeometrics/deribit/mempool/defillama_stablecoins/coingecko/nasdaq/
yfinance/forexfactory/odaily_newsflash 等源。本脚本按「维度源白名单」整源导出。

用法：
    cd 23-四层闭环自进化交易架构
    python3 -m dreambuddy_evolution.scripts.export_factor_panel \\
        --db ../19-数据访问层/data/dreambuddy_core.db \\
        --out data/factor_panel_v1.db
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

# 维度源白名单：按 mm_metrics 的 **source** 字段整源导出（source 是采集器名，
# 不是 sub_category；如 FRED 数据的 source='fred'，sub_category 才是 CPIAUCSL 等）。
DEFAULT_SOURCE_WHITELIST: tuple[str, ...] = (
    # 价格 / 衍生品
    "binance",
    "binance_futures",
    "okx",
    "okx_derivatives",
    "long_short_ratio",
    "deribit",
    "ccxt",
    # ETF / 资金流 / 持仓
    "farside",
    "etf_flow",
    "coinglass",
    "cftc",
    "cftc_cot",
    # 情绪 / 社媒
    "fear_greed",
    "crypto_fear_greed",
    "fear_greed_enhanced",
    "social_volume",
    "news_aggregator",
    "feedparser",
    # 链上
    "btc_basics",
    "blockchain_info",
    "bgeometrics",
    "mempool",
    "utxo_age_distribution",
    "exchanges_whales",
    "derivatives_spot",
    "coinmetrics",
    "coinmetrics_backfill",
    "kote",
    "kote_backfill",
    # 宏观
    "fred",
    "forexfactory",
    "cme",
    # 非加密资产类别 own 源（SPEC-20261216 P0-A 回填；COT 商品/LME/WGC/EIA 库存）
    "westmetall_lme",
    "gold_supply_demand",
    "eia",
    # 市场广度 / 流动性
    "defillama",
    "defillama_stablecoins",
    "stablecoin_transparency",
    "coingecko",
    "coinmarketcap",
    "google_trends",
    "nasdaq",
    "yfinance",
    # 新闻 / 事件
    "odaily_newsflash",
    "panewslab",
    "panewslab_backfill",
    # web3
    "binance_web3_agg",
)


def export_factor_panel(
    db_path: str,
    out_path: str,
    sources: tuple[str, ...] | list[str] | None = None,
    start_ts: int | None = None,
    end_ts: int | None = None,
    mirror_vintages: bool = True,
) -> dict:
    """把白名单 source 的 ``mm_metrics`` 行导出到 ``out_path`` 的 ``mm_metrics`` 表。

    输出表 ``mm_metrics(timestamp, sub_category, metric_name, source, metric_value)``，
    表名与消费端 ``panel_source`` / A1 审计一致（均读 ``mm_metrics``）；
    主键 ``(timestamp, sub_category, metric_name, source)``；重复执行用
    ``INSERT OR REPLACE`` 幂等覆盖。源库以只读 URI 打开。

    ``mirror_vintages``（默认 True）：源库存在 ``mm_metric_vintages`` 时整表镜像到
    面板库（PIT 修订轨迹），与 ``mm_metric_release_calendar`` 一样整表重建、幂等；
    源库无该表或无行时面板库不建表（保留缺失语义，消费端据此降级）。

    Returns:
        {"inserted": 本次处理行数, "total": 面板总行数, "sources": 白名单源个数,
         "release_calendar": 镜像的发布日历行数（源库无该表时为 0）,
         "vintages": 镜像的 vintage 行数（源库无该表或未镜像时为 0）}
    """
    srcs = tuple(sources) if sources else DEFAULT_SOURCE_WHITELIST
    if not srcs:
        return {"inserted": 0, "total": 0, "sources": 0}

    src = Path(db_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"源数据库不存在: {src}")
    ro = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    ro.row_factory = sqlite3.Row

    out = Path(out_path).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(out))
    con.execute("""
        CREATE TABLE IF NOT EXISTS mm_metrics (
            timestamp INTEGER NOT NULL,
            sub_category TEXT NOT NULL,
            metric_name TEXT NOT NULL,
            source TEXT NOT NULL,
            metric_value REAL,
            PRIMARY KEY (timestamp, sub_category, metric_name, source)
        )
        """)

    placeholders = ",".join("?" * len(srcs))
    query = (
        "SELECT source, sub_category, metric_name, metric_value, timestamp "
        f"FROM mm_metrics WHERE source IN ({placeholders})"
    )
    params: list = list(srcs)
    if start_ts is not None:
        query += " AND timestamp >= ?"
        params.append(int(start_ts))
    if end_ts is not None:
        query += " AND timestamp < ?"
        params.append(int(end_ts))
    query += " ORDER BY timestamp"

    rows = ro.execute(query, params).fetchall()
    if start_ts is None and end_ts is None:
        # 全量导出是源库镜像：必须删除源端已清理/不再属于白名单的旧行。
        # 与后续插入处于同一事务，失败时回滚并保留上一版完整面板。
        con.execute("DELETE FROM mm_metrics")
    con.executemany(
        "INSERT OR REPLACE INTO mm_metrics "
        "(timestamp, sub_category, metric_name, source, metric_value) "
        "VALUES (?,?,?,?,?)",
        [
            (r["timestamp"], r["sub_category"], r["metric_name"], r["source"], r["metric_value"])
            for r in rows
        ],
    )
    con.commit()
    # 覆盖索引：含 source/metric_value，使按 (sub_category, metric_name) 的逐因子查询
    # 走 index-only scan（无需回表书签查找）。健康端点 35 因子查询冷启动从 ~2.3s 降至
    # ~0.15s；概览投影同等受益。先灌数据再建索引避免逐行维护开销。
    # 显式 DROP：旧版索引仅 3 列（非覆盖），CREATE IF NOT EXISTS 不会升级，故重建。
    con.execute("DROP INDEX IF EXISTS idx_mm_sub_metric_ts")
    con.execute(
        "CREATE INDEX idx_mm_sub_metric_ts "
        "ON mm_metrics(sub_category, metric_name, timestamp, source, metric_value)"
    )
    con.commit()

    # 发布日历（PIT release_ts + vintage）：源库有则整表镜像过来，供 panel_source /
    # 健康端点按 (sub_category, metric_name, timestamp) 左连接。整表重建保证快照一致；
    # 源库无该表（未回填）时不动面板库，消费端按缺表降级为 None（pit_unsafe）。
    calendar_rows = 0
    if ro.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mm_metric_release_calendar'"
    ).fetchone():
        calendar = ro.execute(
            "SELECT sub_category, metric_name, timestamp, release_ts, vintage, basis "
            "FROM mm_metric_release_calendar"
        ).fetchall()
        con.execute("DROP TABLE IF EXISTS mm_metric_release_calendar")
        con.execute("""
            CREATE TABLE mm_metric_release_calendar (
                sub_category TEXT NOT NULL,
                metric_name TEXT NOT NULL,
                timestamp INTEGER NOT NULL,
                release_ts INTEGER NOT NULL,
                vintage TEXT NOT NULL,
                basis TEXT NOT NULL,
                PRIMARY KEY (sub_category, metric_name, timestamp)
            ) WITHOUT ROWID
            """)
        con.executemany(
            "INSERT OR REPLACE INTO mm_metric_release_calendar "
            "(sub_category, metric_name, timestamp, release_ts, vintage, basis) "
            "VALUES (?,?,?,?,?,?)",
            [
                (
                    r["sub_category"],
                    r["metric_name"],
                    r["timestamp"],
                    r["release_ts"],
                    r["vintage"],
                    r["basis"],
                )
                for r in calendar
            ],
        )
        con.commit()
        calendar_rows = len(calendar)

    # 修订轨迹（PIT vintage）：源库有该表则整表镜像。表不存在/无行时面板库保持缺失，
    # 消费端据此降级（vintage_missing），禁止伪造。
    vintage_rows = 0
    if (
        mirror_vintages
        and ro.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mm_metric_vintages'"
        ).fetchone()
    ):
        vintages = ro.execute(
            "SELECT source, sub_category, metric_name, period_ts, observed_at, metric_value "
            "FROM mm_metric_vintages"
        ).fetchall()
        if vintages:
            con.execute("DROP TABLE IF EXISTS mm_metric_vintages")
            con.execute("""
                CREATE TABLE mm_metric_vintages (
                    source TEXT NOT NULL,
                    sub_category TEXT NOT NULL,
                    metric_name TEXT NOT NULL,
                    period_ts INTEGER NOT NULL,
                    observed_at INTEGER NOT NULL,
                    metric_value REAL,
                    PRIMARY KEY (source, sub_category, metric_name, period_ts, observed_at)
                ) WITHOUT ROWID
                """)
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_vintages_replay "
                "ON mm_metric_vintages(sub_category, metric_name, period_ts, observed_at)"
            )
            con.executemany(
                "INSERT OR REPLACE INTO mm_metric_vintages "
                "(source, sub_category, metric_name, period_ts, observed_at, metric_value) "
                "VALUES (?,?,?,?,?,?)",
                [
                    (
                        r["source"],
                        r["sub_category"],
                        r["metric_name"],
                        r["period_ts"],
                        r["observed_at"],
                        r["metric_value"],
                    )
                    for r in vintages
                ],
            )
            con.commit()
            vintage_rows = len(vintages)

    total = con.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0]
    con.close()
    ro.close()
    return {
        "inserted": len(rows),
        "total": int(total),
        "sources": len(srcs),
        "release_calendar": calendar_rows,
        "vintages": vintage_rows,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="只读导出因子面板（白名单 source，幂等）")
    p.add_argument("--db", required=True, help="19-DAL 源库（只读打开）")
    p.add_argument("--out", required=True, help="输出面板 sqlite 路径")
    p.add_argument("--start-ts", type=int, default=None, help="起始 unix 秒（含）")
    p.add_argument("--end-ts", type=int, default=None, help="结束 unix 秒（不含）")
    p.add_argument(
        "--skip-vintages",
        action="store_true",
        help="不镜像 mm_metric_vintages（面板库只保留主表与发布日历）",
    )
    args = p.parse_args()
    report = export_factor_panel(
        args.db,
        args.out,
        start_ts=args.start_ts,
        end_ts=args.end_ts,
        mirror_vintages=not args.skip_vintages,
    )
    print(f"[export_factor_panel] {report}")


if __name__ == "__main__":
    main()
