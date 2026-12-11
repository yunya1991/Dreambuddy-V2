"""回填 C3 链上三因子日覆盖（active_addresses / tx_count_24h / hashrate）。

背景：三因子历史段由旧采样器写库（约每 4 天才 1 点，2009–2024 每年仅 ~91 天），
``materializer`` 的 ``coverage_ratio = n_points / n_calendar_days`` 因此只有 ~0.29。
本脚本用 blockchain.info charts 全量日序列补齐缺失日，覆盖到 ≥0.90。

数据源（免费、无需 key、与既有 source 一致）：
  - ``api.blockchain.info/charts/{chart}?timespan=all&format=json&sampled=false``
  - ``n-unique-addresses`` → ``btc_basics/active_addresses``
  - ``n-transactions``     → ``btc_basics/tx_count_24h``
  - ``hash-rate``          → ``btc_basics/hashrate``（单位 TH/s，与采集器一致）

口径：
  - **只补缺失日**（TR-5.2）：当天（UTC）只要已有任意一条观测，整天跳过——不覆盖
    既有值、不追加同日第二点（``active_addresses`` 日聚合是 sum，同日多点会翻倍）。
  - 写入时间戳固定为缺失日的 00:00Z；日网格取当日 EOD 可见，语义与旧历史行一致。
  - 幂等（TR-5.3）：复跑读到补齐后的日集合 → 规划为空 → 0 增量。
  - 不插值、不伪造：源缺值（y 为 null）的日不写。

⚠️ 生产写入只在云端执行（DB 属主 luke，写前 ``sqlite3 .backup``）；``--dry-run`` 只读。

用法：
    python3 -m dreambuddy_evolution.scripts.backfill_c3_coverage --dry-run
    python3 -m dreambuddy_evolution.scripts.backfill_c3_coverage \\
        --dal-db ../19-数据访问层/data/dreambuddy_core.db
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

import requests

SOURCE = "blockchain_info"
CHARTS_URL = "https://api.blockchain.info/charts/{chart}"
DAY_SEC = 86400

_REPO_ROOT = Path(__file__).resolve().parents[3]  # .../dreambuddy-v2/
DEFAULT_DAL_DB = _REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"


@dataclass(frozen=True)
class C3Target:
    """一个回填目标：DAL 键 ←→ blockchain.info chart。"""

    sub_category: str
    metric_name: str
    chart: str
    factor_id: str  # 因子级 coverage 证据（materializer 口径）


TARGETS: tuple[C3Target, ...] = (
    C3Target(
        "btc_basics", "active_addresses", "n-unique-addresses", "C3_active_addresses_raw_ema20"
    ),
    C3Target("btc_basics", "tx_count_24h", "n-transactions", "C3_tx_count_24h_raw_ema20"),
    C3Target("btc_basics", "hashrate", "hash-rate", "C3_hashrate_raw_ema20"),
)


def day_start(ts: int) -> int:
    """unix 秒 → 所在 UTC 日 00:00:00Z。"""
    return (int(ts) // DAY_SEC) * DAY_SEC


def fetch_daily_series(
    chart: str,
    session: requests.Session | None = None,
    timeout: int = 90,
) -> dict[int, float]:
    """拉取 chart 的完整日序列 ``{day_start: value}``（``sampled=false`` 取原始点）。"""
    session = session or requests.Session()
    resp = session.get(
        CHARTS_URL.format(chart=chart),
        params={"timespan": "all", "format": "json", "sampled": "false"},
        timeout=timeout,
    )
    resp.raise_for_status()
    series: dict[int, float] = {}
    for point in resp.json().get("values", []):
        x, y = point.get("x"), point.get("y")
        if x is None or y is None:
            continue
        series[day_start(int(x))] = float(y)
    return series


def existing_day_starts(db_path: Path | str, sub_category: str, metric_name: str) -> set[int]:
    """该指标已覆盖的 UTC 日集合（只读，走 (sub_category, metric_name) 索引）。"""
    con = sqlite3.connect(f"file:{Path(db_path).expanduser().resolve()}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT (timestamp / ?) * ? FROM mm_metrics "
            "WHERE sub_category = ? AND metric_name = ?",
            (DAY_SEC, DAY_SEC, sub_category, metric_name),
        ).fetchall()
    finally:
        con.close()
    return {int(r[0]) for r in rows}


def plan_missing_days(
    existing: set[int],
    source: Mapping[int, float],
) -> list[tuple[int, float]]:
    """源序列减去已覆盖日，按日升序返回待补 ``(day_start, value)``。"""
    covered = {day_start(ts) for ts in existing}
    return sorted(
        (day_start(ts), float(value))
        for ts, value in source.items()
        if day_start(ts) not in covered
    )


def _load_dal_repo(db_path: Path):
    """延迟导入 DAL（``mm_metrics`` 写入唯一入口）：只有实写路径才需要。"""
    dal_root = str(_REPO_ROOT / "19-数据访问层")
    if dal_root not in sys.path:
        # 23 域脚本跨域调用 19-DAL 写入口（非安装依赖），与 Task 4 回填脚本同口径。
        sys.path.insert(0, dal_root)  # noqa: guard-sys-path
    from dreambuddy_dal.implementations.sqlite_unified.market_macro_impl import (  # noqa: E402
        SqliteMarketMacroRepository,
    )

    return SqliteMarketMacroRepository(str(db_path))


def run(
    db_path: Path | str,
    *,
    dry_run: bool = False,
    series_by_chart: Mapping[str, Mapping[int, float]] | None = None,
    session: requests.Session | None = None,
    targets: tuple[C3Target, ...] = TARGETS,
) -> dict[str, dict]:
    """按目标逐因子补齐缺失日；返回 ``{metric_name: report}``。

    ``series_by_chart`` 显式给出时不联网：只处理其中给出的 chart（测试注入）；
    缺省时逐个 chart 联网拉取。
    """
    db_path = Path(db_path).expanduser().resolve()
    report: dict[str, dict] = {}
    pending: dict[str, list[tuple[int, float]]] = {}
    for target in targets:
        if series_by_chart is not None:
            if target.chart not in series_by_chart:
                continue
            source = series_by_chart[target.chart]
        else:
            source = fetch_daily_series(target.chart, session=session)
        existing = existing_day_starts(db_path, target.sub_category, target.metric_name)
        plan = plan_missing_days(existing, source)
        pending[target.metric_name] = plan
        report[target.metric_name] = {
            "chart": target.chart,
            "existing_days": len(existing),
            "source_days": len({day_start(ts) for ts in source}),
            "to_insert": len(plan),
            "inserted": 0,
            "first_to_insert": plan[0][0] if plan else None,
            "last_to_insert": plan[-1][0] if plan else None,
        }

    if dry_run or not any(pending.values()):
        return report

    repo = _load_dal_repo(db_path)
    for target in targets:
        plan = pending.get(target.metric_name)
        if not plan:
            continue
        inserted = 0
        for day, value in plan:
            ok = repo.upsert_metric(
                SOURCE,
                target.sub_category,
                target.metric_name,
                value,
                datetime.fromtimestamp(day, tz=timezone.utc),
            )
            inserted += 1 if ok else 0
        report[target.metric_name]["inserted"] = inserted
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回填 C3 链上三因子日覆盖（幂等）")
    parser.add_argument("--dal-db", default=str(DEFAULT_DAL_DB), help="DAL 库路径")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写库")
    parser.add_argument(
        "--metrics",
        nargs="*",
        default=[t.metric_name for t in TARGETS],
        help="仅处理指定 metric_name",
    )
    args = parser.parse_args(argv)

    db_path = Path(args.dal_db).expanduser().resolve()
    if not db_path.exists():
        print(f"[ERR] DAL 库不存在: {db_path}")
        return 2
    targets = tuple(t for t in TARGETS if t.metric_name in set(args.metrics))
    if not targets:
        print("[ERR] --metrics 未匹配任何目标")
        return 2

    report = run(db_path, dry_run=args.dry_run, targets=targets)
    for metric, info in report.items():
        print(f"[INFO] {metric}: {info}")
    if args.dry_run:
        print(f"[DRY-RUN] 未写库；待写 {sum(r['to_insert'] for r in report.values())} 行")
    else:
        print(f"[WRITE] 合计写入 {sum(r['inserted'] for r in report.values())} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
