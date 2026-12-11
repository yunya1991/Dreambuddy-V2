"""回填 C1 资金面/衍生品日频历史（OKX rubik，免费无 key）。

背景：C1 五因子此前只有零星快照（panewslab 5-15min），``materializer`` 的
250 天日历门槛把序列整段判为 ``insufficient_calendar_days``，前端 C1 空白。
2026-12-11 用户裁决「今天积累就展示今天」：门槛降为有观测即展示（见
``materializer.MIN_CALENDAR_DAYS_OVERRIDES``），并用本脚本补足可回溯的历史。

数据源（OKX rubik，实测 180 天日频）：
  - ``/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy=BTC&period=1D``
    → ``[ts, ratio]`` 写入 ``long_short_ratio/long_short_ratio``（源 ``okx``，
    与既有 ``okx`` 历史同口径；``source_policy`` 以 concat 方式保留小时序列）。
  - ``/api/v5/rubik/stat/contracts/open-interest-volume?ccy=BTC&period=1D``
    → ``[ts, oi_usd, vol_usd]``；OI 仅写**独立 auxiliary 键**
    ``okx_derivatives/open_interest_usd``（OKX 单交易所约 2B，与 panewslab 全市场
    约 85B 量级不同，严禁写入面板因子键 ``derivatives_spot/fut_open_interest_usd``）。

口径：
  - **只补缺失日**：当天（UTC）只要任意 source 已有观测，整天跳过——不覆盖既有值、
    不追同日第二点（``long_short_ratio`` 日聚合是 mean，同日多点会改变均值）。
  - 写入时间戳固定为源返回的日界（00:00Z）；幂等：复跑规划为空。
  - 不插值、不伪造：源缺值的日不写。

⚠️ 生产写入只在云端执行（DB 属主 luke，写前 ``sqlite3 .backup``）；``--dry-run`` 只读。

用法：
    python3 -m dreambuddy_evolution.scripts.backfill_c1_derivatives --dry-run
    python3 -m dreambuddy_evolution.scripts.backfill_c1_derivatives \\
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

RUBIK_URL = "https://www.okx.com/api/v5/rubik/stat/contracts/{endpoint}"
DAY_SEC = 86400
CCY = "BTC"

_REPO_ROOT = Path(__file__).resolve().parents[3]  # .../dreambuddy-v2/
DEFAULT_DAL_DB = _REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"


@dataclass(frozen=True)
class C1Target:
    """一个回填目标：DAL 键 ←→ OKX rubik 接口字段。"""

    sub_category: str
    metric_name: str
    endpoint: str
    value_index: int  # data 行内取值下标（0 为 ts）
    source: str
    factor_id: str | None  # 面板因子级证据；auxiliary 指标为 None


TARGETS: tuple[C1Target, ...] = (
    C1Target(
        "long_short_ratio",
        "long_short_ratio",
        "long-short-account-ratio",
        1,
        "okx",
        "C1_long_short_ratio_raw_ema20",
    ),
    C1Target(
        "okx_derivatives",
        "open_interest_usd",
        "open-interest-volume",
        1,
        "okx_derivatives",
        None,
    ),
)


def day_start(ts: int) -> int:
    """unix 秒 → 所在 UTC 日 00:00:00Z。"""
    return (int(ts) // DAY_SEC) * DAY_SEC


def okx_ts_to_seconds(raw) -> int | None:
    """OKX rubik 时间戳归一化为 unix 秒（接口返回毫秒，手工传参可能是秒）。"""
    try:
        ts = int(raw)
    except (TypeError, ValueError):
        return None
    return ts // 1000 if ts > 10_000_000_000 else ts


def fetch_daily_series(
    endpoint: str,
    value_index: int,
    session: requests.Session | None = None,
    timeout: int = 30,
) -> dict[int, float]:
    """拉取 OKX rubik 日频序列 ``{day_start: value}``（period=1D，实测 180 天）。"""
    session = session or requests.Session()
    resp = session.get(
        RUBIK_URL.format(endpoint=endpoint),
        params={"ccy": CCY, "period": "1D"},
        timeout=timeout,
    )
    resp.raise_for_status()
    body = resp.json()
    if str(body.get("code")) != "0":
        raise RuntimeError(f"okx rubik error: {body.get('code')} {body.get('msg')}")
    series: dict[int, float] = {}
    for row in body.get("data") or []:
        if not isinstance(row, list) or len(row) <= value_index:
            continue
        ts = okx_ts_to_seconds(row[0])
        try:
            value = float(row[value_index])
        except (TypeError, ValueError):
            continue
        if ts is None:
            continue
        series[day_start(ts)] = value
    return series


def existing_day_starts(db_path: Path | str, sub_category: str, metric_name: str) -> set[int]:
    """该指标已覆盖的 UTC 日集合（不限 source：同日任意观测即视为已覆盖）。"""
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
        # 23 域脚本跨域调用 19-DAL 写入口（非安装依赖），与 C3 回填脚本同口径。
        sys.path.insert(0, dal_root)  # noqa: guard-sys-path
    from dreambuddy_dal.implementations.sqlite_unified.market_macro_impl import (  # noqa: E402
        SqliteMarketMacroRepository,
    )

    return SqliteMarketMacroRepository(str(db_path))


def run(
    db_path: Path | str,
    *,
    dry_run: bool = False,
    series_by_endpoint: Mapping[str, Mapping[int, float]] | None = None,
    session: requests.Session | None = None,
    targets: tuple[C1Target, ...] = TARGETS,
) -> dict[str, dict]:
    """按目标逐因子补齐缺失日；返回 ``{(sub, metric): report}``。

    ``series_by_endpoint`` 显式给出时不联网：只处理其中给出的 endpoint（测试注入）；
    缺省时逐个 endpoint 联网拉取。
    """
    db_path = Path(db_path).expanduser().resolve()
    report: dict[str, dict] = {}
    pending: dict[str, list[tuple[int, float]]] = {}
    for target in targets:
        key = f"{target.sub_category}/{target.metric_name}"
        if series_by_endpoint is not None:
            if target.endpoint not in series_by_endpoint:
                continue
            source = series_by_endpoint[target.endpoint]
        else:
            source = fetch_daily_series(target.endpoint, target.value_index, session=session)
        existing = existing_day_starts(db_path, target.sub_category, target.metric_name)
        plan = plan_missing_days(existing, source)
        pending[key] = plan
        report[key] = {
            "endpoint": target.endpoint,
            "source": target.source,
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
        key = f"{target.sub_category}/{target.metric_name}"
        plan = pending.get(key)
        if not plan:
            continue
        inserted = 0
        for day, value in plan:
            ok = repo.upsert_metric(
                target.source,
                target.sub_category,
                target.metric_name,
                value,
                datetime.fromtimestamp(day, tz=timezone.utc),
            )
            inserted += 1 if ok else 0
        report[key]["inserted"] = inserted
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回填 C1 衍生品日频历史（OKX rubik，幂等）")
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
    wanted = set(args.metrics)
    targets = tuple(t for t in TARGETS if t.metric_name in wanted)
    if not targets:
        print("[ERR] --metrics 未匹配任何目标")
        return 2

    report = run(db_path, dry_run=args.dry_run, targets=targets)
    for key, info in report.items():
        print(f"[INFO] {key}: {info}")
    if args.dry_run:
        print(f"[DRY-RUN] 未写库；待写 {sum(r['to_insert'] for r in report.values())} 行")
    else:
        print(f"[WRITE] 合计写入 {sum(r['inserted'] for r in report.values())} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
