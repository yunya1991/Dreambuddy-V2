"""只读审计外生因子的历史覆盖，用于判断训练数据是否足够。

用法（本地或云端均可，绝不写数据库）：
    cd 23-四层闭环自进化交易架构
    PYTHONPATH=. python3 -m dreambuddy_evolution.scripts.audit_factor_coverage \
        --db "../19-数据访问层/data/dreambuddy_core.db" --out /tmp/factor_coverage.json

云端建议口径（与生产一致）：
    EVO_FACTOR_REBIND_P0=1 sudo -u luke -H env PYTHONPATH=. python3 -m ...

判定规则：
- 维度内每个因子都必须有数据（缺失因子视为不足）；
- 每个因子覆盖天数 >= --min-days；
- 最新一条数据滞后 <= --max-lag-hours。
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


def _open_readonly(db_path: str) -> sqlite3.Connection:
    resolved = Path(db_path).expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"数据库不存在: {resolved}")
    return sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)


def _to_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    ts = float(value)
    if ts > 1e11:  # 毫秒
        ts /= 1000.0
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def audit_factor_metrics(
    db_path: str,
    factor_metrics: Iterable[tuple[str, str, str, str]],
    min_days: float = 180.0,
    max_lag_hours: float = 72.0,
    now: datetime | None = None,
    price_series_path: str | None = None,
) -> dict:
    """按因子与维度统计覆盖情况（只读）。factor_metrics: (sub, metric, name, dim)."""
    now = now or datetime.now(timezone.utc)
    factors: list[dict] = []
    with _open_readonly(db_path) as con:
        for sub, metric, name, dim in factor_metrics:
            row = con.execute(
                "SELECT COUNT(*), MIN(timestamp), MAX(timestamp) "
                "FROM mm_metrics WHERE sub_category=? AND metric_name=?",
                (sub, metric),
            ).fetchone()
            count = int(row[0] or 0)
            first, last = _to_utc(row[1]), _to_utc(row[2])
            coverage_days = (last - first).total_seconds() / 86400.0 if first and last else 0.0
            lag_hours = (now - last).total_seconds() / 3600.0 if last else None
            factors.append(
                {
                    "dimension": dim,
                    "name": name,
                    "sub_category": sub,
                    "metric_name": metric,
                    "count": count,
                    "first_ts": first.isoformat() if first else None,
                    "last_ts": last.isoformat() if last else None,
                    "coverage_days": round(coverage_days, 2),
                    "lag_hours": round(lag_hours, 2) if lag_hours is not None else None,
                    "has_data": count > 0,
                }
            )

    dimensions: list[dict] = []
    dims = sorted({f["dimension"] for f in factors})
    for dim in dims:
        items = [f for f in factors if f["dimension"] == dim]
        with_data = [f for f in items if f["has_data"]]
        coverages = [f["coverage_days"] for f in with_data]
        lags = [f["lag_hours"] for f in with_data if f["lag_hours"] is not None]
        earliest = min((f["first_ts"] for f in with_data), default=None)
        latest = max((f["last_ts"] for f in with_data), default=None)
        sufficient = (
            len(with_data) == len(items)
            and bool(coverages)
            and min(coverages) >= min_days
            and (max(lags) <= max_lag_hours if lags else True)
        )
        dimensions.append(
            {
                "dimension": dim,
                "metrics": len(items),
                "metrics_with_data": len(with_data),
                "coverage_days_min": round(min(coverages), 2) if coverages else 0.0,
                "coverage_days_median": (
                    round(statistics.median(coverages), 2) if coverages else 0.0
                ),
                "lag_hours_max": round(max(lags), 2) if lags else None,
                "earliest": earliest,
                "latest": latest,
                "sufficient": sufficient,
            }
        )

    price = None
    if price_series_path:
        path = Path(price_series_path)
        if path.exists():
            try:
                closes = json.loads(path.read_text())
                n = len(closes) if isinstance(closes, list) else 0
                price = {
                    "path": str(path),
                    "count": n,
                    "approx_days_hourly": round(n / 24.0, 1),
                }
            except Exception as exc:  # noqa: BLE001 — 审计脚本不影响主流程
                price = {"path": str(path), "error": str(exc)}

    return {
        "db": str(Path(db_path).expanduser().resolve()),
        "generated_at": now.isoformat(),
        "min_days": min_days,
        "max_lag_hours": max_lag_hours,
        "price_series": price,
        "dimensions": dimensions,
        "factors": factors,
    }


def _load_factor_metrics() -> list[tuple[str, str, str, str]]:
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        CROSS_ATTENTION_FACTOR_METRICS,
    )

    return list(CROSS_ATTENTION_FACTOR_METRICS)


def _default_db() -> str:
    env = os.environ.get("DAL_DB_PATH")
    if env:
        return env
    root = Path(__file__).resolve().parents[3]
    return str(root / "19-数据访问层" / "data" / "dreambuddy_core.db")


def _default_price() -> str:
    root = Path(__file__).resolve().parents[2]
    return str(root / "data" / "btc_closes_1h.json")


def _print_table(result: dict) -> None:
    print(f"db={result['db']}")
    print(
        f"generated_at={result['generated_at']} min_days={result['min_days']} "
        f"max_lag_hours={result['max_lag_hours']}"
    )
    if result.get("price_series"):
        print(f"price={result['price_series']}")
    print(
        f"{'dim':5} {'metrics':>8} {'with_data':>9} {'min_days':>9} "
        f"{'lag_h':>8} {'sufficient':>10}  earliest -> latest"
    )
    for d in result["dimensions"]:
        print(
            f"{d['dimension']:<5} {d['metrics']:>8} {d['metrics_with_data']:>9} "
            f"{d['coverage_days_min']:>9} {str(d['lag_hours_max']):>8} "
            f"{str(d['sufficient']):>10}  {d['earliest']} -> {d['latest']}"
        )
    print("\n缺失或不足的因子：")
    for f in result["factors"]:
        if not f["has_data"] or (f["coverage_days"] or 0) < result["min_days"]:
            print(
                f"  {f['dimension']:<4} {f['name']:<24} n={f['count']:<6} "
                f"days={f['coverage_days']:<8} {f['first_ts']} -> {f['last_ts']}"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读审计外生因子历史覆盖")
    parser.add_argument("--db", default=_default_db(), help="19-DAL sqlite 路径")
    parser.add_argument("--min-days", type=float, default=180.0)
    parser.add_argument("--max-lag-hours", type=float, default=72.0)
    parser.add_argument("--price-series", default=_default_price())
    parser.add_argument("--out", default=None, help="JSON 输出路径")
    args = parser.parse_args(argv)

    result = audit_factor_metrics(
        db_path=args.db,
        factor_metrics=_load_factor_metrics(),
        min_days=args.min_days,
        max_lag_hours=args.max_lag_hours,
        price_series_path=args.price_series,
    )
    result["p0_enabled"] = bool(
        os.environ.get("EVO_FACTOR_REBIND_P0", "").lower() in {"1", "true", "yes"}
    )
    _print_table(result)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(f"\njson -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
