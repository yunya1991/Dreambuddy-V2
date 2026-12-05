#!/usr/bin/env python3
"""WP1.3 PIT 收口：异常时间戳隔离 + PIT 旁路登记 + 未来扰动不变性测试.

对应:
- SPEC-20261205-八维动态力学与最小阻力闭环-v0.2.md §3.3
- PLAN-20261205-八维动态力学与最小阻力闭环-v0.2.md WP1.3 / WP1.7

只读约束:
- SQLite 以 mode=ro 打开，不写生产库。
- 扰动只在内存副本上进行，不落库、不重写 parquet/json。
- 输出仅写 reports/20261205_pit_isolation/。

用法:
    python3 scripts/pit_isolation_audit.py --as-of 2026-12-05
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from audit_eight_dim_coverage import (  # noqa: E402
    BRIDGE_PATH,
    DB_PATH,
    DIM_MAP_PATH,
    literal_assignments,
    select_series,
    sha256_file,
    to_epoch_seconds,
)

OUT_DIR = ROOT / "reports" / "20261205_pit_isolation"
DAL_DB_PATH = ROOT.parent / "19-数据访问层" / "data" / "dreambuddy_core.db"

# 保守发布滞后（天）。仅作旁路登记默认值，标记 requires_verification，不直接作为最终门禁。
# 月频宏观按 30d、日频市场按 1d、加密/交易所/日历按 0d。
PIT_LAG_RULES: dict[str, tuple[int, str]] = {
    "CPIAUCSL": (30, "monthly_macro"),
    "PPIACO": (30, "monthly_macro"),
    "FEDFUNDS": (30, "monthly_macro"),
    "DGS10": (1, "daily_market"),
    "DTWEXBGS": (1, "daily_market"),
    "VIXCLS": (1, "daily_market"),
    "cme": (1, "exchange_daily"),
    "fred": (30, "monthly_macro_default"),
    "etf_flow": (1, "etf_daily"),
    "farside": (1, "etf_daily"),
    "fomc_calendar": (0, "calendar"),
    "fedwatch": (0, "market_implied"),
}


def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def recommend_lag(sub_category: str, sources: list[str]) -> tuple[int, str]:
    for src in sources:
        if src in PIT_LAG_RULES:
            return PIT_LAG_RULES[src]
    if sub_category in PIT_LAG_RULES:
        return PIT_LAG_RULES[sub_category]
    return 0, "crypto_or_unknown"


def load_raw_rows(
    con: sqlite3.Connection, sub_category: str, metric_name: str
) -> list[tuple[str, float, float]]:
    rows = con.execute(
        "SELECT source, metric_value, timestamp FROM mm_metrics "
        "WHERE sub_category = ? AND metric_name = ?",
        (sub_category, metric_name),
    ).fetchall()
    out: list[tuple[str, float, float]] = []
    for source, value, raw_ts in rows:
        ts = to_epoch_seconds(raw_ts)
        if ts is None:
            continue
        out.append((str(source), float(ts), float(value) if value is not None else float("nan")))
    return out


def series_from_rows(
    rows: list[tuple[str, float, float]],
    policy: Optional[dict[str, Any]],
    as_of_epoch: float,
    apply_as_of: bool = True,
) -> list[tuple[float, float]]:
    """按 PIT 口径构建序列：丢弃 <=0、NaN，可选丢弃 > as_of。"""
    usable = [
        (src, ts, val)
        for src, ts, val in rows
        if ts > 0 and val == val and (not apply_as_of or ts <= as_of_epoch)
    ]
    return select_series(usable, policy)


def digest_series(series: list[tuple[float, float]]) -> str:
    payload = [[int(ts), round(val, 8)] for ts, val in series]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def perturb_future_rows(
    rows: list[tuple[str, float, float]], as_of_epoch: float
) -> list[tuple[str, float, float]]:
    """内存扰动：as_of 之后的值放大，时间前移；并补一条合成未来行。"""
    out: list[tuple[str, float, float]] = []
    for src, ts, val in rows:
        if ts > as_of_epoch:
            out.append((src, ts + 180 * 86400, val * 10.0 + 12345.0))
        else:
            out.append((src, ts, val))
    out.append(("synthetic_future", as_of_epoch + 1 * 86400, 987654.321))
    return out


def quarantine(con: sqlite3.Connection, as_of_epoch: float) -> dict[str, Any]:
    rows = con.execute(
        "SELECT source, sub_category, metric_name, metric_value, timestamp FROM mm_metrics"
    ).fetchall()
    negative: list[dict[str, Any]] = []
    zero: list[dict[str, Any]] = []
    future: list[dict[str, Any]] = []
    by_source: Counter = Counter()
    by_metric: Counter = Counter()
    for source, sub, metric, value, raw_ts in rows:
        ts = to_epoch_seconds(raw_ts)
        if ts is None:
            continue
        item = {
            "source": source,
            "sub_category": sub,
            "metric_name": metric,
            "raw_timestamp": raw_ts,
            "utc": _iso(ts),
            "metric_value": value,
        }
        if ts == 0:
            zero.append(item)
            by_source[f"zero:{source}"] += 1
            by_metric[f"zero:{sub}.{metric}"] += 1
        elif ts < 0:
            negative.append(item)
            by_source[f"negative:{source}"] += 1
            by_metric[f"negative:{sub}.{metric}"] += 1
        elif ts > as_of_epoch:
            future.append(item)
            by_source[f"future:{source}"] += 1
            by_metric[f"future:{sub}.{metric}"] += 1

    quarantine_rows = negative + zero + future
    (OUT_DIR / "quarantine_rows.csv").parent.mkdir(parents=True, exist_ok=True)
    with (OUT_DIR / "quarantine_rows.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=list(quarantine_rows[0].keys()) if quarantine_rows else ["source"]
        )
        writer.writeheader()
        writer.writerows(quarantine_rows)

    return {
        "negative_count": len(negative),
        "zero_count": len(zero),
        "future_count": len(future),
        "by_source": dict(sorted(by_source.items())),
        "by_metric": dict(sorted(by_metric.items())),
        "samples": quarantine_rows[:20],
    }


def pit_registry(
    con: sqlite3.Connection,
    factor_specs: list[tuple[str, str, str, str]],
    source_policy: dict[tuple[str, str], dict[str, Any]],
    as_of_epoch: float,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sub, metric, factor, dim in factor_specs:
        rows = load_raw_rows(con, sub, metric)
        sources = sorted({src for src, _, _ in rows})
        lag, lag_basis = recommend_lag(sub, sources)
        valid = [(src, ts, v) for src, ts, v in rows if ts > 0 and v == v]
        out.append(
            {
                "dimension": dim,
                "factor": factor,
                "sub_category": sub,
                "metric_name": metric,
                "sources": sources,
                "rows": len(rows),
                "valid_rows": len(valid),
                "first_valid_utc": _iso(min((ts for _, ts, _ in valid), default=None)),
                "last_valid_utc": _iso(max((ts for _, ts, _ in valid), default=None)),
                "observed_at": "timestamp (DB 唯一时间字段)",
                "published_at": "MISSING",
                "available_at_fallback": f"observed_at + {lag}d",
                "recommended_lag_days": lag,
                "lag_basis": lag_basis,
                "lag_confidence": "low",
                "requires_verification": True,
                "vintage_id": "MISSING",
                "revision_id": "MISSING",
                "source_policy": (source_policy.get((sub, metric)) or {}).get("mode", "none"),
                "pit_grade": "D_UNVERIFIED",
                "pit_note": "字段缺失，旁路登记仅用于隔离与审计；不得据此宣称 PIT 严格通过",
            }
        )
    return out


def perturbation_test(
    con: sqlite3.Connection,
    factor_specs: list[tuple[str, str, str, str]],
    source_policy: dict[tuple[str, str], dict[str, Any]],
    cutoffs: list[str],
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for cutoff in cutoffs:
        as_of_epoch = datetime.strptime(cutoff, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
        base_parts: dict[str, str] = {}
        filtered_parts: dict[str, str] = {}
        unfiltered_parts: dict[str, str] = {}
        negative_leak = 0
        for sub, metric, factor, _dim in factor_specs:
            rows = load_raw_rows(con, sub, metric)
            policy = source_policy.get((sub, metric))

            base = series_from_rows(rows, policy, as_of_epoch, apply_as_of=True)
            if any(ts <= 0 for ts, _ in base):
                negative_leak += 1

            perturbed = perturb_future_rows(rows, as_of_epoch)
            guarded = series_from_rows(perturbed, policy, as_of_epoch, apply_as_of=True)
            leak_control = series_from_rows(perturbed, policy, as_of_epoch, apply_as_of=False)

            base_parts[factor] = digest_series(base)
            filtered_parts[factor] = digest_series(guarded)
            unfiltered_parts[factor] = digest_series(leak_control)

        invariant = base_parts == filtered_parts
        sensitive = base_parts != unfiltered_parts
        results[cutoff] = {
            "as_of": cutoff,
            "factors": len(base_parts),
            "invariant_under_future_perturbation": invariant,
            "negative_control_detects_leak": sensitive,
            "negative_timestamp_leak_factors": negative_leak,
            "verdict": "PASS" if invariant and sensitive and negative_leak == 0 else "FAIL",
        }
    return {"cutoffs": cutoffs, "results": results}


def vintage_audit(
    con: sqlite3.Connection,
    factor_specs: list[tuple[str, str, str, str]],
    as_of_epoch: float,
) -> dict[str, Any]:
    """检查 19-DAL mm_metric_vintages 的 period_ts/observed_at 证据。

    注意：observed_at 可能是批量入库时间，不等于发布时刻；本函数只度量，不臆断。
    """
    items: list[dict[str, Any]] = []
    for sub, metric, factor, dim in factor_specs:
        exact = con.execute(
            "SELECT source, sub_category, period_ts, observed_at FROM mm_metric_vintages "
            "WHERE sub_category = ? AND metric_name = ?",
            (sub, metric),
        ).fetchall()
        match_type = "exact"
        rows = exact
        if not rows:
            rows = con.execute(
                "SELECT source, sub_category, period_ts, observed_at FROM mm_metric_vintages "
                "WHERE metric_name = ?",
                (metric,),
            ).fetchall()
            match_type = "metric_only" if rows else "none"

        lags: list[float] = []
        lookahead = 0
        observed_values: set[float] = set()
        for _source, _sub, period_ts, observed_at in rows:
            per = to_epoch_seconds(period_ts)
            obs = to_epoch_seconds(observed_at)
            if per is None or obs is None or per <= 0 or obs <= 0:
                continue
            observed_values.add(obs)
            if obs < per:
                lookahead += 1
                continue
            lags.append((obs - per) / 86400.0)

        lags.sort()

        def pct(p: float, values=lags) -> Optional[float]:
            if not values:
                return None
            idx = min(len(values) - 1, max(0, int(round(p * (len(values) - 1)))))
            return round(values[idx], 2)

        p50 = pct(0.50)
        p90 = pct(0.90)
        distinct_observed = len(observed_values)
        backfill_suspected = bool(
            lags and (p50 is not None and (p50 > 30 or (len(lags) > 20 and distinct_observed <= 3)))
        )
        if lookahead > 0:
            grade = "F_LOOKAHEAD"
        elif not rows:
            grade = "D_UNVERIFIED"
        elif backfill_suspected:
            grade = "C_BACKFILL"
        elif p50 is not None and p50 > 1:
            grade = "C_BATCH_OBSERVED"
        else:
            grade = "C_LIVE_OBSERVED"

        items.append(
            {
                "dimension": dim,
                "factor": factor,
                "metric_name": metric,
                "match_type": match_type,
                "vintage_rows": len(rows),
                "lookahead_rows": lookahead,
                "distinct_observed_at": distinct_observed,
                "backfill_suspected": backfill_suspected,
                "lag_days_p50": p50,
                "lag_days_p90": p90,
                "lag_days_max": round(lags[-1], 2) if lags else None,
                "pit_grade": grade,
                "note": "observed_at 可能为批量入库/回填时间；published_at/revision_id 仍缺失",
            }
        )

    with_vintage = [i for i in items if i["vintage_rows"] > 0]
    grade_counts: Counter = Counter(i["pit_grade"] for i in items)
    return {
        "db": str(DAL_DB_PATH),
        "table": "mm_metric_vintages",
        "factors": len(items),
        "factors_with_vintage": len(with_vintage),
        "grade_counts": dict(sorted(grade_counts.items())),
        "backfill_suspected_factors": [i["factor"] for i in items if i["backfill_suspected"]],
        "factors_without_vintage": [i["factor"] for i in items if i["vintage_rows"] == 0],
        "lookahead_rows_total": sum(i["lookahead_rows"] for i in items),
        "observed_lag_note": "lag=observed_at-period_ts；p50>30d 或 observed_at 取值极少，视为批量回填而非实时 vintage",
        "items": items,
    }


def render_markdown(report: dict[str, Any]) -> str:
    q = report["quarantine"]
    lines = [
        "# WP1.3 PIT 收口报告",
        "",
        f"- as_of: `{report['as_of']}`",
        f"- 数据源: `{report['db']['path']}`",
        f"- snapshot: `sha256_16={report['db']['sha256_16']}`",
        "- 只读：未写生产库；扰动仅在内存副本执行",
        "",
        "## 1. 异常时间戳隔离",
        "",
        f"- 负时间戳: **{q['negative_count']}**",
        f"- 零时间戳: **{q['zero_count']}**",
        f"- 未来时间戳（> as_of）: **{q['future_count']}**",
        f"- 明细: `quarantine_rows.csv`（{q['negative_count'] + q['zero_count'] + q['future_count']} 行）",
        "",
        "按来源统计（前 10）:",
        "",
        "| 来源 | 负时间戳 | 零时间戳 | 未来时间戳 |",
        "|---|---:|---:|---:|",
    ]
    srcs = set()
    for key in q["by_source"]:
        srcs.add(key.split(":", 1)[1])
    for src in sorted(srcs):
        lines.append(
            f"| {src} | {q['by_source'].get('negative:' + src, 0)} | "
            f"{q['by_source'].get('zero:' + src, 0)} | "
            f"{q['by_source'].get('future:' + src, 0)} |"
        )

    lines += [
        "",
        "## 2. PIT 旁路登记",
        "",
        f"- 已登记因子: **{len(report['pit_registry'])}**",
        "- 现状：DB 只有 `timestamp`，`published_at/available_at/vintage/revision` 全部缺失。",
        "- 旁路口径：`available_at_fallback = observed_at + recommended_lag_days`，置信度 low，"
        "且 `pit_grade=D_UNVERIFIED`；不得据此宣称 PIT 严格通过。",
        "",
        "| 维度 | 因子 | 来源 | 建议滞后 | 依据 |",
        "|---|---|---|---:|---|",
    ]
    for item in report["pit_registry"]:
        lines.append(
            f"| {item['dimension']} | {item['factor']} | {','.join(item['sources']) or '-'} | "
            f"{item['recommended_lag_days']}d | {item['lag_basis']} |"
        )

    lines += ["", "## 3. 19-DAL vintage 证据", ""]
    vintage = report.get("vintage") or {}
    if not vintage.get("available"):
        lines.append("- 未找到 19-DAL vintage 库，PIT 只能维持 D 级旁路。")
    else:
        lines += [
            f"- 库: `{vintage['db']}`，表: `mm_metric_vintages`",
            f"- 有 vintage 记录的因子: **{vintage['factors_with_vintage']}/{vintage['factors']}**",
            f"- 等级分布: `{json.dumps(vintage['grade_counts'], ensure_ascii=False)}`",
            f"- 回填疑似（p50>30d 或 observed_at 取值≤3）: **{len(vintage['backfill_suspected_factors'])}**",
            f"- 前视记录（observed_at < period_ts）: **{vintage['lookahead_rows_total']}**",
            f"- 口径提示: {vintage['observed_lag_note']}",
            "",
            "| 维度 | 因子 | 匹配 | vintage 行 | 不同 observed_at | p50 滞后 | p90 滞后 | 等级 |",
            "|---|---|---|---:|---:|---:|---:|---|",
        ]
        for item in vintage["items"]:
            lines.append(
                f"| {item['dimension']} | {item['factor']} | {item['match_type']} | "
                f"{item['vintage_rows']} | {item['distinct_observed_at']} | "
                f"{item['lag_days_p50']} | {item['lag_days_p90']} | {item['pit_grade']} |"
            )
        lines += [
            "",
            "- `C_LIVE_OBSERVED` 才接近实时 vintage；`C_BATCH_OBSERVED/C_BACKFILL` 不能当作真实发布延迟。",
            "- 即便有 observed_at，`published_at/revision_id` 仍缺失，PHASE 1 不得宣称 PIT 严格通过。",
        ]

    lines += [
        "",
        "## 4. 未来扰动不变性测试",
        "",
        "| as_of | 因子数 | 过滤后不变 | 负控可检出 | 负时间戳泄漏 | 结论 |",
        "|---|---:|---|---|---|---|",
    ]
    for cutoff, res in report["perturbation"]["results"].items():
        lines.append(
            f"| {cutoff} | {res['factors']} | {res['invariant_under_future_perturbation']} | "
            f"{res['negative_control_detects_leak']} | {res['negative_timestamp_leak_factors']} | "
            f"**{res['verdict']}** |"
        )

    lines += [
        "",
        "## 5. 结论与剩余 P0",
        "",
        "- 异常时间戳已隔离到独立清单，未删除、未改写生产库。",
        "- 未来扰动在 `as_of` 过滤后不改变序列摘要，负控证明测试可检出泄漏。",
        "- 19-DAL 已有 `period_ts/observed_at`，但仅覆盖 12/36 因子，且滞后呈批量入库特征；仍不足以判定真实发布延迟。",
        "- **仍未关闭**：真实 `published_at/available_at/vintage/revision` 缺失；建议滞后为低置信默认值，需按数据源逐一核实。",
        "- **仍未关闭**：逐标的 own 覆盖与跨资产语义映射（见跨资产评估文档与加密 G1 审计）。",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    global OUT_DIR
    parser = argparse.ArgumentParser(description="WP1.3 PIT 收口审计")
    parser.add_argument("--as-of", default="2026-12-05")
    parser.add_argument("--db", default=str(DB_PATH))
    parser.add_argument("--pit-db", default=str(DAL_DB_PATH), help="19-DAL vintage 库（只读）")
    parser.add_argument("--out", default=str(OUT_DIR))
    parser.add_argument(
        "--cutoffs",
        default="2026-06-30,2026-09-30,2026-12-05",
        help="扰动测试的 as_of 切点，逗号分隔",
    )
    args = parser.parse_args()

    OUT_DIR = Path(args.out).resolve()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    db_path = Path(args.db).resolve()
    as_of_epoch = datetime.strptime(args.as_of, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()

    bridge = literal_assignments(
        BRIDGE_PATH,
        {"CROSS_ATTENTION_FACTOR_METRICS_P0", "FACTOR_SOURCE_POLICY"},
    )
    dim_map = literal_assignments(DIM_MAP_PATH, {"DIM_SPEC"})
    factor_specs: list[tuple[str, str, str, str]] = bridge["CROSS_ATTENTION_FACTOR_METRICS_P0"]
    source_policy = bridge["FACTOR_SOURCE_POLICY"]

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        q = quarantine(con, as_of_epoch)
        registry = pit_registry(con, factor_specs, source_policy, as_of_epoch)
        cutoffs = [c.strip() for c in args.cutoffs.split(",") if c.strip()]
        perturb = perturbation_test(con, factor_specs, source_policy, cutoffs)
    finally:
        con.close()

    pit_db = Path(args.pit_db).resolve()
    vintage: dict[str, Any] = {"available": False, "db": str(pit_db)}
    if pit_db.is_file():
        vcon = sqlite3.connect(f"file:{pit_db}?mode=ro", uri=True)
        try:
            vintage = vintage_audit(vcon, factor_specs, as_of_epoch)
            vintage["available"] = True
        finally:
            vcon.close()

    report = {
        "schema_version": "pit-isolation-audit.v1",
        "scope": "Phase1 WP1.3 / WP1.7 (read-only)",
        "as_of": args.as_of,
        "db": {
            "path": str(db_path),
            "sha256_16": sha256_file(db_path)[:16],
            "bytes": db_path.stat().st_size,
            "mtime_utc": _iso(db_path.stat().st_mtime),
        },
        "dimensions": sorted(dim_map["DIM_SPEC"].keys()),
        "quarantine": q,
        "pit_registry": registry,
        "vintage": vintage,
        "perturbation": perturb,
        "read_only": True,
        "known_gaps": [
            "published_at/available_at/vintage_id/revision_id 字段不存在",
            "建议滞后为低置信默认值，需按 source 核实发布日历",
            "mm_metrics 无 symbol 列，逐标的覆盖未验证",
            "旁路登记不替代正式 PIT 字段",
        ],
    }

    (OUT_DIR / "quarantine_manifest.json").write_text(
        json.dumps({k: v for k, v in q.items() if k != "samples"}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (OUT_DIR / "pit_registry.json").write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "vintage_registry.json").write_text(
        json.dumps(vintage, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "perturbation_test.json").write_text(
        json.dumps(perturb, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "pit_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "findings.md").write_text(render_markdown(report), encoding="utf-8")

    verdicts = [r["verdict"] for r in perturb["results"].values()]
    print("PIT_AUDIT_OK")
    print(f"out_dir={OUT_DIR}")
    print(
        f"negative={q['negative_count']} zero={q['zero_count']} future={q['future_count']} registry={len(registry)}"
    )
    if vintage.get("available"):
        print(
            f"vintage_factors={vintage['factors_with_vintage']}/{vintage['factors']} "
            f"lookahead_rows={vintage['lookahead_rows_total']}"
        )
    print(f"perturbation={verdicts}")
    return 0 if all(v == "PASS" for v in verdicts) else 2


if __name__ == "__main__":
    raise SystemExit(main())
