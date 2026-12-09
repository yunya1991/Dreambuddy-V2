#!/usr/bin/env python3
"""build_event_cases — M1 种子案例库构建（事件结果 × 资产桶 × as-of 特征）。

输入：
    * ``runtime/event_results_backfill.jsonl``（M0 actual 回填，仅取 status=ok）
    * 19 DAL ``mm_metrics``（只读：价格日线 + 宏观日频）

输出：``runtime/event_cases.jsonl``（schema v1.0，幂等 upsert）

口径：
    * 特征严格 as-of（``case_features`` 的 ts+1d 闭合规则），``meta.features_as_of < release_at``；
    * regime / outcome / prediction 在 M1 尚未生成，保持 None 并记 degraded；
    * us_etf / us_stock 按用户决策用 us_index 代理（标 ``proxy_us_index``）；
    * 无源桶（industrial_metal / rates_credit / apac_index / cn_equity）跳过并计入 skipped；
    * 价格源滞后超过 ``MAX_PRICE_STALENESS_DAYS`` 的桶跳过（stale_source），不注入陈旧特征。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE_DIR.parent
sys.path.insert(0, str(BASE_DIR))

from event_driven import event_case_store as store  # noqa: E402
from event_driven.case_features import DailySeries, PriceFeatureComputer  # noqa: E402

DEFAULT_DB = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_RESULTS = BASE_DIR / "runtime" / "event_results_backfill.jsonl"
DEFAULT_OUT = store.DEFAULT_PATH

# 桶 → mm_metrics (sub_category, metric_name)；us_etf/us_stock 为 us_index 代理
BUCKET_SOURCES: dict[str, tuple[str, str]] = {
    "crypto_l1l2": ("BTC/USDT", "close_1d"),
    "crypto_l3l4": ("DOGE/USDT", "close_1d"),
    "us_index": ("NASDAQCOM", "value"),
    "us_etf": ("NASDAQCOM", "value"),
    "us_stock": ("NASDAQCOM", "value"),
    "energy": ("DCOILWTICO", "value"),
    "fx": ("DTWEXBGS", "value"),
    "precious_metal": ("XAU", "close_usd"),
}
PROXY_BUCKETS = {"us_etf", "us_stock"}
SKIPPED_BUCKETS = {
    "industrial_metal": "pcoppusdm_not_in_dal",
    "rates_credit": "rates_not_a_price_bucket",
}

# 价格源新鲜度上限：超过则该桶跳过（计 stale_source），避免用陈旧特征
MAX_PRICE_STALENESS_DAYS = 7
# 仅对新增桶启用严格新鲜度校验，避免改变既有桶的当前行为
STRICT_FRESHNESS_BUCKETS = {"precious_metal"}


def price_stale_days(features_as_of: Any, ref: datetime) -> int | None:
    """特征数据相对参考时点的滞后天数；无法解析时返回 None。"""
    if not features_as_of:
        return None
    try:
        stamp = datetime.fromisoformat(str(features_as_of).replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return (ref.astimezone(timezone.utc).date() - stamp.astimezone(timezone.utc).date()).days


MACRO_SOURCES = {
    "yield_curve_10y2y": "T10Y2Y",
    "real_yield_10y": "DFII10",
    "vix": "VIXCLS",
}


def _load_module(name: str) -> Any:
    path = BASE_DIR / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_db_rows(conn: sqlite3.Connection, sub: str, metric: str) -> list[tuple[datetime, float]]:
    rows = conn.execute(
        "SELECT timestamp, metric_value FROM mm_metrics "
        "WHERE sub_category=? AND metric_name=? AND metric_value IS NOT NULL ORDER BY timestamp",
        (sub, metric),
    ).fetchall()
    series: list[tuple[datetime, float]] = []
    for ts, value in rows:
        try:
            sec = float(ts)
            sec = sec / 1000.0 if sec > 1e11 else sec
            moment = datetime.fromtimestamp(sec, tz=timezone.utc)
            series.append((moment, float(value)))
        except (TypeError, ValueError, OSError, OverflowError):
            continue
    return series


def build(
    *,
    db_path: str | Path = DEFAULT_DB,
    results_path: str | Path = DEFAULT_RESULTS,
    out_path: str | Path = DEFAULT_OUT,
    as_of: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    moment = as_of or datetime.now(timezone.utc)
    backfill = _load_module("backfill_event_results")
    records = [
        record
        for record in backfill.read_jsonl(results_path)
        if record.get("status") == "ok" and record.get("actual") is not None
    ]

    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        computers: dict[str, PriceFeatureComputer] = {}
        series_cache: dict[tuple[str, str], list] = {}
        for bucket, (sub, metric) in BUCKET_SOURCES.items():
            key = (sub, metric)
            if key not in series_cache:
                series_cache[key] = _load_db_rows(conn, sub, metric)
            computers[bucket] = PriceFeatureComputer(series_cache[key])
        macro = {
            field: DailySeries(_load_db_rows(conn, sub, "value"))
            for field, sub in MACRO_SOURCES.items()
        }
    finally:
        conn.close()

    as_of_text = moment.astimezone(timezone.utc).isoformat()
    incoming: list[dict[str, Any]] = []
    degraded_counter: Counter[str] = Counter()
    for record in records:
        release_at = datetime.fromisoformat(str(record["release_at"]).replace("Z", "+00:00"))
        for bucket, computer in computers.items():
            snap = computer.snapshot(release_at)
            if snap["price_days"] == 0:
                degraded_counter[f"{bucket}:no_data"] += 1
                continue
            stale = price_stale_days(snap.get("features_as_of"), release_at)
            if stale is not None and stale > MAX_PRICE_STALENESS_DAYS:
                degraded_counter[f"{bucket}:stale_source"] += 1
                continue
            features = dict(snap["features"])
            macro_missing = 0
            for field, series in macro.items():
                value = series.value_asof(release_at)
                features[field] = value
                if value is None:
                    macro_missing += 1
            features["nfci"] = None
            features["corr_cluster"] = None
            features["valuation_pct"] = None

            degraded = list(snap["degraded"])
            degraded.append("nfci_missing")
            degraded.append("regime_pending_m2")
            degraded.append("outcome_pending")
            if macro_missing == len(macro):
                degraded.append("macro_missing")
            if bucket in PROXY_BUCKETS:
                degraded.append("proxy_us_index")
            degraded_counter.update(degraded)

            incoming.append(
                store.new_case(
                    event_type=str(record["event_type"]),
                    event_subtype=record.get("decision"),
                    release_at=str(record["release_at"]),
                    available_at=str(record.get("available_at") or record["release_at"]),
                    bucket=bucket,
                    actual=record.get("actual"),
                    consensus=record.get("consensus"),
                    surprise=record.get("surprise"),
                    pm_implied_bps=record.get("pm_implied_bps"),
                    features=features,
                    as_of=as_of_text,
                    revised=bool(record.get("revised")),
                    price_days=snap["price_days"],
                    features_as_of=snap["features_as_of"],
                    degraded=degraded,
                )
            )

    existing = store.load_cases(out_path)
    merged = store.upsert_cases(existing, incoming)
    violations = store.check_no_future(merged)
    invalid = [case["case_id"] for case in merged if store.validate_case(case)]
    if not dry_run and not violations and not invalid:
        store.write_cases(out_path, merged)

    by_bucket = Counter(case["bucket"] for case in merged)
    return {
        "as_of": as_of_text,
        "out": str(out_path),
        "dry_run": bool(dry_run),
        "events_with_actual": len(records),
        "cases_built": len(incoming),
        "cases_total": len(merged),
        "by_bucket": dict(sorted(by_bucket.items())),
        "skipped_buckets": SKIPPED_BUCKETS,
        "future_violations": violations,
        "invalid_cases": invalid[:5],
        "degraded_top": degraded_counter.most_common(8),
        "written": 0 if dry_run or violations or invalid else len(merged),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M1 种子案例库构建（as-of 特征快照）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--results", default=str(DEFAULT_RESULTS))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--as-of", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    as_of = (
        datetime.fromisoformat(args.as_of.replace("Z", "+00:00"))
        if args.as_of
        else datetime.now(timezone.utc)
    )
    stats = build(
        db_path=args.db,
        results_path=args.results,
        out_path=args.out,
        as_of=as_of,
        dry_run=args.dry_run,
    )
    print(
        json.dumps(
            {"ok": not stats["future_violations"] and not stats["invalid_cases"], **stats},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if not stats["future_violations"] and not stats["invalid_cases"] else 1


if __name__ == "__main__":
    sys.exit(main())
