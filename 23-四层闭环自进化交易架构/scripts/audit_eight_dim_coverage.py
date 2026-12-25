#!/usr/bin/env python3
"""八维真实覆盖只读审计（Phase 1 WP1.1 / WP1.2，部分 WP1.3）.

对应文档:
- SPEC-20261205-八维动态力学与最小阻力闭环-v0.2.md §3 / §6 / §10
- TECHNICAL_DESIGN.md §14 / §15
- PLAN-20261205-八维动态力学与最小阻力闭环-v0.2.md WP1.1 / WP1.2 / WP1.3

约束:
- 只读打开 SQLite（mode=ro），不写生产库、不训练、不部署。
- 不导入 torch；因子清单/来源策略通过 AST 从源码读取。
- 零值不视为已观测：observed = 非零且时间戳合法；零值单列留证。
- 面板为市场级口径，逐标的覆盖不在本脚本伪造。

用法:
    python3 scripts/audit_eight_dim_coverage.py --as-of 2026-12-05
"""

from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import json
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DB_PATH = ROOT / "data" / "factor_panel_v1.db"
BRIDGE_PATH = ROOT / "dreambuddy_evolution" / "core" / "exogenous_data_bridge.py"
# FACTOR_SOURCE_POLICY 已迁至 feature_layer/source_policy.py（torch-free）。
# 继续从 bridge 解析会因常量不在该文件而 RuntimeError（工具漂移）。
SOURCE_POLICY_PATH = ROOT / "dreambuddy_evolution" / "feature_layer" / "source_policy.py"
DIM_MAP_PATH = ROOT / "dreambuddy_evolution" / "core" / "dimension_mapping.py"
PANEL_JSON = ROOT / "data" / "exogenous_factors_36.json"

RELEASE_CALENDAR_TABLE = "mm_metric_release_calendar"
VINTAGES_TABLE = "mm_metric_vintages"
# 1900-01-01T00:00:00Z：早于此的负 epoch 视为不可信（现网最早为 PPIACO 1913）。
PRE_1900_EPOCH = -2208988800

MIN_USABLE_SAMPLES = 50

# fedwatch 三概率同属一组：和≈1 时单个概率为 0 是真实极值（如 100% 定价加息时 hold=0），
# 不能当作零占位；只有“和偏离 1”的零值才是无法解释的占位。
FEDWATCH_SUB_CATEGORY = "fedwatch"
FEDWATCH_PROB_KEYS = ("hike_prob", "cut_prob", "hold_prob")
PROB_SUM_TOL = 0.02


def sha256_file(path: Path, limit: Optional[int] = None) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            if limit is not None and fh.tell() >= limit:
                break
    return h.hexdigest()


def git_head() -> str:
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def literal_assignments(path: Path, names: set[str]) -> dict[str, Any]:
    """从源码 AST 读取字面量常量，避免导入 torch。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: dict[str, Any] = {}
    for node in tree.body:
        target: Optional[ast.expr] = None
        value: Optional[ast.expr] = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        if not isinstance(target, ast.Name) or target.id not in names:
            continue
        try:
            found[target.id] = ast.literal_eval(value)
        except Exception:
            continue
    missing = names - set(found)
    if missing:
        raise RuntimeError(f"未能从 {path} 解析: {sorted(missing)}")
    return found


def to_epoch_seconds(raw: Any) -> Optional[float]:
    """把可能混用 s/ms/us/ns 的时间戳归一为秒。"""
    try:
        ts = float(raw)
    except (TypeError, ValueError):
        return None
    mag = abs(ts)
    if mag >= 1e17:
        return ts / 1e9
    if mag >= 1e14:
        return ts / 1e6
    if mag >= 1e11:
        return ts / 1e3
    return ts


def select_series(
    rows: list[tuple[str, float, float]],
    policy: Optional[dict[str, Any]],
) -> list[tuple[float, float]]:
    """复刻 select_source_series 的 single / concat_dedupe 口径。"""
    valid = [(src, ts, val) for src, ts, val in rows if val is not None]
    if not policy:
        return sorted(((ts, val) for _, ts, val in valid), key=lambda x: x[0])

    order: list[str] = list(policy["sources"])
    mode = str(policy["mode"])
    by_source: dict[str, list[tuple[float, float]]] = {src: [] for src in order}
    for src, ts, val in valid:
        if src in by_source:
            by_source[src].append((ts, val))

    if mode == "single":
        for src in order:
            if by_source[src]:
                return sorted(by_source[src], key=lambda x: x[0])
        return []

    if mode == "concat_dedupe":
        merged: dict[float, float] = {}
        for src in reversed(order):
            for ts, val in by_source[src]:
                merged[ts] = val
        return sorted(merged.items(), key=lambda x: x[0])

    return sorted(((ts, val) for _, ts, val in valid), key=lambda x: x[0])


def audit_factor(
    con: sqlite3.Connection,
    sub_category: str,
    metric_name: str,
    factor_name: str,
    dimension: str,
    policy: Optional[dict[str, Any]],
    as_of_epoch: float,
) -> dict[str, Any]:
    rows = con.execute(
        "SELECT source, metric_value, timestamp FROM mm_metrics "
        "WHERE sub_category = ? AND metric_name = ?",
        (sub_category, metric_name),
    ).fetchall()

    parsed: list[tuple[str, float, float]] = []
    invalid_ts = 0  # 真异常：< 1900 或 非日历未来行
    pre1970_rows = 0  # 1970 前合法历史（与 v1 一致，不计入观测，不改覆盖数值）
    zero_epoch_rows = 0  # timestamp == 0（1970-01-01），与 v1 一致排除
    future_calendar_rows = 0
    future_metric_rows = 0
    null_values = 0
    is_calendar = "calendar" in sub_category.lower()
    for source, value, raw_ts in rows:
        ts = to_epoch_seconds(raw_ts)
        if ts is None or ts < PRE_1900_EPOCH:
            invalid_ts += 1
            continue
        if ts < 0:
            pre1970_rows += 1
            continue
        if ts == 0:
            zero_epoch_rows += 1
            continue
        if ts > as_of_epoch:
            if is_calendar:
                future_calendar_rows += 1
            else:
                future_metric_rows += 1
            continue
        if value is None:
            null_values += 1
            continue
        parsed.append((str(source), ts, float(value)))

    series = select_series(parsed, policy)
    zeros = sum(1 for _, v in series if v == 0.0)
    observed = [(ts, v) for ts, v in series if v != 0.0]

    zero_justified = 0
    zero_unexplained = 0
    if sub_category == FEDWATCH_SUB_CATEGORY and metric_name in FEDWATCH_PROB_KEYS:
        groups: dict[int, dict[str, Optional[float]]] = {}
        for ts, name, val in con.execute(
            "SELECT timestamp, metric_name, metric_value FROM mm_metrics "
            "WHERE sub_category = ? AND metric_name IN (?,?,?)",
            (FEDWATCH_SUB_CATEGORY, *FEDWATCH_PROB_KEYS),
        ):
            groups.setdefault(int(ts), {})[str(name)] = val
        for ts, v in series:
            if v != 0.0:
                continue
            trio = groups.get(int(ts), {})
            values = [trio.get(k) for k in FEDWATCH_PROB_KEYS]
            if (
                all(x is not None for x in values)
                and abs(sum(float(x) for x in values if x is not None) - 1.0) <= PROB_SUM_TOL
            ):
                zero_justified += 1
            else:
                zero_unexplained += 1

    observed_days = sorted({int(ts // 86400) for ts, _ in observed})

    first_ts = observed[0][0] if observed else None
    last_ts = observed[-1][0] if observed else None
    span_days = (last_ts - first_ts) / 86400.0 if observed else 0.0
    coverage = (len(observed_days) / (span_days + 1.0)) if observed else 0.0
    max_gap = 0.0
    for left, right in zip(observed_days, observed_days[1:], strict=False):
        max_gap = max(max_gap, float(right - left - 1))

    sources = sorted({src for src, _, _ in parsed})
    nonzero = len(observed)
    effective_zeros = max(zeros - zero_justified, 0)
    zero_ratio = (
        effective_zeros / (effective_zeros + nonzero) if (effective_zeros + nonzero) else 0.0
    )

    return {
        "dimension": dimension,
        "factor": factor_name,
        "sub_category": sub_category,
        "metric_name": metric_name,
        "db_rows": len(rows),
        "invalid_timestamp_rows": invalid_ts,
        "pre1970_history_rows": pre1970_rows,
        "zero_epoch_rows": zero_epoch_rows,
        "future_calendar_rows": future_calendar_rows,
        "future_metric_rows": future_metric_rows,
        "null_value_rows": null_values,
        "sources": sources,
        "source_policy": (policy or {}).get("mode", "none"),
        "selected_rows": len(series),
        "zeros": zeros,
        "zero_justified_rows": zero_justified,
        "zero_unexplained_rows": zero_unexplained,
        "nonzero_observed": nonzero,
        "zero_ratio": round(zero_ratio, 4),
        "first_observed_utc": _iso(first_ts),
        "last_observed_utc": _iso(last_ts),
        "lag_days": round((as_of_epoch - last_ts) / 86400.0, 1) if last_ts else None,
        "span_days": round(span_days, 2),
        "observed_days": len(observed_days),
        "coverage_ratio": round(coverage, 4),
        "max_gap_days": max_gap,
        "usable_for_training": nonzero >= MIN_USABLE_SAMPLES,
        "zero_placeholder_risk": zero_ratio >= 0.5 and nonzero > 0,
        "scope": "market_proxy",
    }


def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def audit_dimensions(factors: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    by_dim: dict[str, list[dict[str, Any]]] = {}
    for item in factors:
        by_dim.setdefault(item["dimension"], []).append(item)

    for dim in sorted(by_dim):
        items = by_dim[dim]
        usable = [i for i in items if i["usable_for_training"]]
        covered = [i for i in items if i["nonzero_observed"] > 0]
        best = min(items, key=lambda i: -i["coverage_ratio"]) if items else None
        worst = min(items, key=lambda i: i["coverage_ratio"]) if items else None
        out[dim] = {
            "factors": len(items),
            "factors_with_observation": len(covered),
            "factors_usable_for_training": len(usable),
            "unavailable_factors": [i["factor"] for i in items if i["nonzero_observed"] == 0],
            "zero_placeholder_risk_factors": [
                i["factor"] for i in items if i["zero_placeholder_risk"]
            ],
            "invalid_timestamp_rows": sum(i["invalid_timestamp_rows"] for i in items),
            "best_coverage": (
                {
                    "factor": best["factor"],
                    "coverage_ratio": best["coverage_ratio"],
                }
                if best
                else None
            ),
            "worst_coverage": (
                {
                    "factor": worst["factor"],
                    "coverage_ratio": worst["coverage_ratio"],
                }
                if worst
                else None
            ),
            "scope": "market_proxy",
            "symbol_specific_verified": False,
        }
    return out


def _table_stats(con: sqlite3.Connection, table: str) -> dict[str, Any]:
    """旁表存在性与规模（表名为常量，无注入面）。"""
    try:
        exists = (
            con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            is not None
        )
    except sqlite3.Error:
        return {"exists": False, "rows": 0, "keys": 0}
    if not exists:
        return {"exists": False, "rows": 0, "keys": 0}
    rows = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    keys = con.execute(
        f"SELECT COUNT(DISTINCT sub_category || '/' || metric_name) FROM {table}"
    ).fetchone()[0]
    return {"exists": True, "rows": int(rows), "keys": int(keys)}


def db_level_findings(con: sqlite3.Connection, as_of_epoch: float) -> dict[str, Any]:
    total = con.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0]
    negative = con.execute("SELECT COUNT(*) FROM mm_metrics WHERE timestamp < 0").fetchone()[0]
    # 负 epoch 分两类：1970 前为 FRED/股票长序列真实历史；1900 前视为不可信。
    negative_pre1900 = con.execute(
        "SELECT COUNT(*) FROM mm_metrics WHERE timestamp < ?", (PRE_1900_EPOCH,)
    ).fetchone()[0]
    future = con.execute(
        "SELECT COUNT(*) FROM mm_metrics WHERE timestamp > ?", (as_of_epoch,)
    ).fetchone()[0]
    # 未来行分两类：日历类（fomc_calendar 等）是合法前瞻；非日历未来行才是真前瞻噪音。
    future_calendar = con.execute(
        "SELECT COUNT(*) FROM mm_metrics WHERE timestamp > ? AND sub_category LIKE ?",
        (as_of_epoch, "%calendar%"),
    ).fetchone()[0]
    negative_top = [
        {"sub_category": row[0], "rows": int(row[1])}
        for row in con.execute(
            "SELECT sub_category, COUNT(*) FROM mm_metrics WHERE timestamp < 0 "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
        )
    ]
    columns = [row[1] for row in con.execute("PRAGMA table_info(mm_metrics)")]
    pit_fields = {
        "event_time",
        "observed_at",
        "published_at",
        "ingested_at",
        "available_at",
        "vintage_id",
        "revision_id",
    }
    return {
        "table": "mm_metrics",
        "columns": columns,
        "total_rows": total,
        "negative_timestamp_rows": negative,
        "negative_pre1900_rows": negative_pre1900,
        "negative_top_subcategories": negative_top,
        "future_timestamp_rows": future,
        "future_calendar_rows": future_calendar,
        "future_metric_rows": future - future_calendar,
        "has_pit_fields": sorted(pit_fields & set(columns)),
        "missing_pit_fields": sorted(pit_fields - set(columns)),
        "pit_side_tables": {
            "release_calendar": _table_stats(con, RELEASE_CALENDAR_TABLE),
            "vintages": _table_stats(con, VINTAGES_TABLE),
        },
    }


def panel_json_finding(path: Path) -> dict[str, Any]:
    """面板产物时间口径审计。

    优先级（P0-C）：
      1. **日频面板 + sidecar**（``exogenous_factors_36_daily.json`` +
         ``.meta.json``）——携带 ``as_of`` 与逐行 ``timestamps``，可诚实绑定时间；
      2. 退回到旧的纯数值小时矩阵（``exogenous_factors_36.json``）——无时间列。

    ``has_timestamp_column`` 只有在 sidecar 存在、且 ``timestamps`` 行数与矩阵一致时
    才为 True；否则如实报 False（不把"有个空 sidecar"当成已解决）。
    """
    if not path.is_file():
        return {"exists": False}

    # ── 优先：日频面板 + sidecar ──
    daily_path = path.with_name(path.stem + "_daily.json")
    meta_path = path.with_name(path.stem + "_daily.meta.json")
    if daily_path.is_file() and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            matrix = json.loads(daily_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - 审计需容错，坏文件如实报
            return {
                "exists": True,
                "format": "daily",
                "has_timestamp_column": False,
                "error": f"日频面板/sidecar 解析失败: {exc}",
            }
        ts = meta.get("timestamps") or []
        n_rows = len(matrix) if isinstance(matrix, list) else 0
        bound = bool(ts) and len(ts) == n_rows
        as_of = meta.get("as_of")
        age_days = None
        if as_of:
            try:
                as_of_dt = datetime.strptime(as_of, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                age_days = round((time.time() - as_of_dt.timestamp()) / 86400.0, 1)
            except Exception:
                age_days = None
        return {
            "exists": True,
            "format": "daily",
            "rows": n_rows,
            "columns_per_row": len(matrix[0]) if n_rows and isinstance(matrix[0], list) else None,
            "has_timestamp_column": bound,
            "timestamps": len(ts),
            "as_of": as_of,
            "grid": meta.get("grid"),
            "start_utc": meta.get("start_utc"),
            "end_utc": meta.get("end_utc"),
            "age_days": age_days,
            "null_cells": meta.get("null_cells"),
            "generated_at": meta.get("generated_at"),
            "matrix_sha256": meta.get("matrix_sha256"),
            "note": "日频 EOD 面板，携带 as_of/timestamps，可按 as_of 绑定回放",
        }

    # ── 回退：旧纯数值小时矩阵（无时间列） ──
    data = json.loads(path.read_text(encoding="utf-8"))
    first = data[0] if data else None
    stat = path.stat()
    return {
        "exists": True,
        "format": "legacy_matrix",
        "rows": len(data) if isinstance(data, list) else None,
        "columns_per_row": len(first) if isinstance(first, list) else None,
        "has_timestamp_column": False,
        "mtime_utc": _iso(stat.st_mtime),
        "age_days": round((time.time() - stat.st_mtime) / 86400.0, 1),
        "note": "无 sidecar 的旧数值矩阵：无时间列/列名，无法绑定 as_of/snapshot",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="八维真实覆盖只读审计")
    parser.add_argument(
        "--as-of",
        default=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        help="审计截止日 YYYY-MM-DD (UTC)，默认今天",
    )
    parser.add_argument("--db", default=str(DB_PATH), help="只读 SQLite 路径")
    parser.add_argument(
        "--out", default=None, help="输出目录，默认 reports/<as_of>_eight_dim_audit"
    )
    args = parser.parse_args()

    # 日频口径：as_of 取当日 23:59:59 UTC（与 SPEC-20261225 §3.4 T1 一致）。
    # 若取当日 00:00，当天已采集的行会被整体误判为“未来行”，制造假异常。
    as_of_epoch = (
        datetime.strptime(args.as_of, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() + 86399
    )
    db_path = Path(args.db).resolve()
    out_dir = (
        Path(args.out).resolve()
        if args.out
        else ROOT / "reports" / f"{args.as_of.replace('-', '')}_eight_dim_audit"
    )
    if not db_path.is_file():
        raise SystemExit(f"数据库不存在: {db_path}")
    if not BRIDGE_PATH.is_file() or not DIM_MAP_PATH.is_file():
        raise SystemExit("未能找到 dreambuddy_evolution 因子清单/维度映射源码")

    bridge_consts = literal_assignments(
        BRIDGE_PATH,
        {"CROSS_ATTENTION_FACTOR_METRICS_P0", "PRICE_DERIVED_OVERRIDES"},
    )
    # FACTOR_SOURCE_POLICY 的 SSoT 已迁至 feature_layer/source_policy.py（torch-free），
    # bridge 只是再导出（import 形式），AST 字面量解析拿不到，必须读新文件。
    bridge_consts["FACTOR_SOURCE_POLICY"] = literal_assignments(
        SOURCE_POLICY_PATH, {"FACTOR_SOURCE_POLICY"}
    )["FACTOR_SOURCE_POLICY"]
    dim_consts = literal_assignments(DIM_MAP_PATH, {"DIM_SPEC"})

    factor_specs: list[tuple[str, str, str, str]] = bridge_consts[
        "CROSS_ATTENTION_FACTOR_METRICS_P0"
    ]
    source_policy: dict[tuple[str, str], dict[str, Any]] = bridge_consts["FACTOR_SOURCE_POLICY"]
    dim_spec: dict[str, dict[str, Any]] = dim_consts["DIM_SPEC"]

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        findings = db_level_findings(con, as_of_epoch)
        factors = [
            audit_factor(
                con,
                sub,
                metric,
                factor_name,
                dimension,
                source_policy.get((sub, metric)),
                as_of_epoch,
            )
            for sub, metric, factor_name, dimension in factor_specs
        ]
    finally:
        con.close()

    dimensions = audit_dimensions(factors)
    for dim in dim_spec:
        dimensions.setdefault(dim, {"factors": 0, "note": "DIM_SPEC 中登记但因子清单无对应列"})

    panel = panel_json_finding(PANEL_JSON)
    unavailable = [f["factor"] for f in factors if f["nonzero_observed"] == 0]
    zero_risk = [f["factor"] for f in factors if f["zero_placeholder_risk"]]
    # 陈旧 ≠ 无观测：把“有历史但 N 天没新点”单列，避免把采集停摆误报成 no_source。
    stale = [f["factor"] for f in factors if f["lag_days"] is not None and f["lag_days"] > 7]
    usable = [f["factor"] for f in factors if f["usable_for_training"]]
    zero_justified_total = sum(f["zero_justified_rows"] for f in factors)

    report = {
        "schema_version": "eight-dim-coverage-audit.v2",
        "scope": "Phase1 WP1.1/WP1.2 (read-only)",
        "as_of": args.as_of,
        "symbol_scope": "market_proxy (mm_metrics 无 symbol 列，逐标的覆盖未验证)",
        "source": {
            "db_path": str(db_path),
            "db_sha256_16": sha256_file(db_path)[:16],
            "db_bytes": db_path.stat().st_size,
            "db_mtime_utc": _iso(db_path.stat().st_mtime),
            "code_git_head": git_head(),
            "bridge_source": str(BRIDGE_PATH),
            "bridge_sha256_16": sha256_file(BRIDGE_PATH)[:16],
            "source_policy_source": str(SOURCE_POLICY_PATH),
            "source_policy_sha256_16": sha256_file(SOURCE_POLICY_PATH)[:16],
            "script": str(Path(__file__).resolve()),
        },
        "contract": {
            "observed_definition": "时间戳合法且数值非零",
            "zero_policy": "零值不视为观测，单列 zeros 留证",
            "availability_timing": "先于归一化判定（本审计只读原始值）",
            "timestamp_policy": (
                "负 epoch(<0) 为 1970 前真实历史（FRED/股票长序列），单列 pre1970_history_rows；"
                "日历类未来行（sub_category 含 calendar）为合法前瞻，单列 future_calendar_rows；"
                "只有 <1900 或 非日历未来行 判为异常（invalid_timestamp_rows）"
            ),
            "pre1970_observation_policy": (
                "excluded_from_observation（与 v1 一致，不改 coverage 数值）"
            ),
            "read_only": True,
            "forbidden": ["写生产库", "训练", "部署", "替换 ckpt", "自动 promote"],
        },
        "db_findings": findings,
        "panel_json": panel,
        "summary": {
            "dimensions": len(dim_spec),
            "factors": len(factors),
            "factors_usable_for_training": len(usable),
            "factors_unavailable": unavailable,
            "zero_placeholder_risk_factors": zero_risk,
            "zero_justified_rows_total": zero_justified_total,
            "stale_factors": stale,
            "invalid_timestamp_rows_total": sum(f["invalid_timestamp_rows"] for f in factors),
            "pre1970_history_rows_total": sum(f["pre1970_history_rows"] for f in factors),
            "future_calendar_rows_total": sum(f["future_calendar_rows"] for f in factors),
            "future_metric_rows_total": sum(f["future_metric_rows"] for f in factors),
        },
        "dimensions": dimensions,
        "factors": factors,
        "p0_findings": _p0_findings(
            findings, panel, unavailable, zero_risk, stale, zero_justified_total
        ),
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "audit_id": f"eight-dim-{args.as_of.replace('-', '')}-{report['source']['db_sha256_16']}",
                "as_of": args.as_of,
                "read_only": True,
                "db": report["source"],
                "summary": report["summary"],
                "db_findings": findings,
                "panel_json": panel,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (out_dir / "coverage_by_dimension.json").write_text(
        json.dumps(dimensions, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "coverage_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    with (out_dir / "coverage_by_factor.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(factors[0].keys()))
        writer.writeheader()
        for item in factors:
            row = dict(item)
            row["sources"] = "|".join(row["sources"])
            writer.writerow(row)

    (out_dir / "findings.md").write_text(_render_markdown(report), encoding="utf-8")

    print("AUDIT_OK")
    print(f"out_dir={out_dir}")
    print(f"factors={len(factors)} usable={len(usable)} unavailable={len(unavailable)}")
    print(
        f"db_ts_neg={findings['negative_timestamp_rows']} "
        f"neg_pre1900={findings['negative_pre1900_rows']} "
        f"future={findings['future_timestamp_rows']} "
        f"future_non_calendar={findings['future_metric_rows']} "
        f"missing_pit_fields={len(findings['missing_pit_fields'])} "
        f"pit_calendar_keys={findings['pit_side_tables']['release_calendar']['keys']} "
        f"vintages={'yes' if findings['pit_side_tables']['vintages']['exists'] else 'no'}"
    )
    return 0


def _p0_findings(
    db_findings: dict[str, Any],
    panel: dict[str, Any],
    unavailable: list[str],
    zero_risk: list[str],
    stale: list[str],
    zero_justified_total: int = 0,
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    # 只有「1900 前的负 epoch」与「非日历未来行」才算时间戳异常。
    # 负 epoch 的 1970 前部分属 FRED/股票长序列真实历史；日历类未来行属合法前瞻。
    ts_anomaly_rows = db_findings.get("negative_pre1900_rows", 0) + db_findings.get(
        "future_metric_rows", 0
    )
    if ts_anomaly_rows:
        items.append(
            {
                "id": "PIT-TS-ANOMALY",
                "level": "P0",
                "finding": (
                    f"真异常时间戳 {ts_anomaly_rows} 行（1900 前 "
                    f"{db_findings.get('negative_pre1900_rows', 0)} / 非日历未来 "
                    f"{db_findings.get('future_metric_rows', 0)}）；"
                    f"负 epoch 其余 {db_findings.get('negative_timestamp_rows', 0)} 行为 1970 前真实历史，"
                    f"日历未来 {db_findings.get('future_calendar_rows', 0)} 行为合法前瞻"
                ),
                "action": "按 sub_category 追溯真异常行来源并隔离；合法历史/日历不得当脏数据删除",
            }
        )
    if not db_findings["has_pit_fields"]:
        side = db_findings.get("pit_side_tables", {})
        cal = side.get("release_calendar", {})
        vin = side.get("vintages", {})
        # SPEC-20261225 §3.2/§3.4 既定：PIT 以旁表为唯一来源，mm_metrics 不回写 PIT 列。
        # 因此 mm_metrics 无原生列本身不是 P0；只有旁表也缺失/为空时才报 P0。
        side_ok = (
            bool(cal.get("exists"))
            and cal.get("keys", 0) > 0
            and bool(vin.get("exists"))
            and vin.get("rows", 0) > 0
        )
        vintages_txt = (
            f"{vin.get('rows', 0)} 行/{vin.get('keys', 0)} 键" if vin.get("exists") else "缺失"
        )
        items.append(
            {
                "id": "PIT-FIELDS-MISSING",
                "level": "P1" if side_ok else "P0",
                "finding": (
                    "mm_metrics 无 release_ts/vintage 原生列（SPEC 既定，不回写）；"
                    f"PIT 旁表 release_calendar {cal.get('keys', 0)} 键/{cal.get('rows', 0)} 行，"
                    f"vintages {vintages_txt}" + ("——旁表已承载 PIT" if side_ok else "——旁表亦缺失")
                ),
                "action": (
                    "消费端按旁表左连接（release_ts + vintage 双要件）；"
                    "扩日历覆盖另立项（18 域采集），mm_metrics 不回写 PIT 列"
                    if side_ok
                    else "补 release_calendar 键覆盖 + 面板库 vintages 表；mm_metrics 不回写 PIT 列"
                ),
            }
        )
    if panel.get("exists") and panel.get("has_timestamp_column") is False:
        items.append(
            {
                "id": "PANEL-NO-TIMESTAMP",
                "level": "P0",
                "finding": (
                    "exogenous_factors_36.json 是纯数值矩阵，无 as_of/timestamps，"
                    "无法绑定快照回放"
                    + (
                        f"（旧矩阵已 {panel.get('age_days', 0)} 天未更新）"
                        if panel.get("format") != "daily"
                        else "（日频 sidecar 缺失或 timestamps 与行数不一致）"
                    )
                ),
                "action": (
                    "运行 scripts/build_eight_dim_panel_json.py 生成日频面板 + sidecar"
                    "（exogenous_factors_36_daily.json / .meta.json），图表与回放改读该产物"
                ),
            }
        )
    if (
        panel.get("format") == "daily"
        and panel.get("has_timestamp_column")
        and (panel.get("age_days") or 0) > 2
    ):
        items.append(
            {
                "id": "PANEL-STALE",
                "level": "P1",
                "finding": f"日频面板 as_of 已 {panel.get('age_days')} 天未刷新（每日刷新任务停摆）",
                "action": "查云端日频面板刷新定时任务是否停摆；下游按 as_of 判定新鲜度，禁止当当日快照",
            }
        )
    if unavailable:
        items.append(
            {
                "id": "DIM-UNAVAILABLE",
                "level": "P0",
                "finding": f"以下因子在 as_of 前没有任何非零观测：{', '.join(unavailable)}",
                "action": "对应维度标记 unavailable/Shared 回退，禁止用 0 冒充观测",
            }
        )
    if zero_risk:
        items.append(
            {
                "id": "ZERO-PLACEHOLDER",
                "level": "P0",
                "finding": (
                    f"以下因子零值占比≥50%，无法区分真实零与占位零：{', '.join(zero_risk)}"
                    + (
                        f"（已扣除 {zero_justified_total} 行三概率和≈1 的可自洽零值）"
                        if zero_justified_total
                        else ""
                    )
                ),
                "action": "WP1.2 需数据源提供 observed 标记；在此之前不得作为有效覆盖",
            }
        )
    if stale:
        items.append(
            {
                "id": "STALE-COVERAGE",
                "level": "P1",
                "finding": (
                    "以下因子有历史观测但距 as_of 已超 7 天无新点（陈旧，非无观测）："
                    f"{', '.join(stale[:8])}" + (f" 等共 {len(stale)} 个" if len(stale) > 8 else "")
                ),
                "action": "查 18 域对应采集任务是否停摆并回补；陈旧因子按 partial 处理，不得当作 available",
            }
        )
    items.append(
        {
            "id": "SYMBOL-SCOPE",
            "level": "P0",
            "finding": "mm_metrics 无 symbol 列，只有市场级口径；BTC/ETH/SOL 逐标的覆盖未被证明",
            "action": "WP1.2 需逐标的 own/peer/leader/global 台账；C3/C6 不得由市场值代填",
        }
    )
    return items


def _render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    db = report["db_findings"]
    lines = [
        "# 八维真实覆盖只读审计（WP1.1 / WP1.2，部分 WP1.3）",
        "",
        f"- as_of: `{report['as_of']}`",
        f"- 数据源: `{report['source']['db_path']}`",
        f"- snapshot: `db_sha256_16={report['source']['db_sha256_16']}`，code_HEAD=`{report['source']['code_git_head'][:12]}`",
        f"- 口径: {report['symbol_scope']}",
        "- 只读: 是；禁止写库/训练/部署/替换 ckpt/promote",
        "",
        "## 汇总",
        "",
        f"- 维度 {s['dimensions']}，因子 {s['factors']}",
        f"- 可用于训练（非零观测 ≥ {MIN_USABLE_SAMPLES}）: {s['factors_usable_for_training']}",
        f"- 无任何观测: {len(s['factors_unavailable'])}",
        f"- 零占位风险因子: {len(s['zero_placeholder_risk_factors'])}",
        f"- 陈旧因子（lag>7 天，非无观测）: {len(s['stale_factors'])}",
        f"- 时间戳分类（全库）: 负 {db['negative_timestamp_rows']}"
        f"（1900 前异常 {db['negative_pre1900_rows']}）/ 未来 {db['future_timestamp_rows']}"
        f"（日历 {db['future_calendar_rows']} / 非日历 {db['future_metric_rows']}）",
        f"- 因子级真异常合计: {s['invalid_timestamp_rows_total']}"
        f"（1970 前历史单列 {s['pre1970_history_rows_total']}，不计入观测）",
        f"- PIT 旁表: release_calendar {db['pit_side_tables']['release_calendar']['keys']} 键"
        f" / vintages {'存在' if db['pit_side_tables']['vintages']['exists'] else '缺失'}",
        "",
        "## 维度覆盖",
        "",
        "| 维度 | 因子数 | 有观测 | 可训练 | 最差覆盖 |",
        "|---|---:|---:|---:|---|",
    ]
    for dim, item in sorted(report["dimensions"].items()):
        worst = item.get("worst_coverage") or {}
        lines.append(
            f"| {dim} | {item.get('factors', 0)} | {item.get('factors_with_observation', 0)} | "
            f"{item.get('factors_usable_for_training', 0)} | "
            f"{worst.get('factor', '-')} {worst.get('coverage_ratio', '-')} |"
        )

    lines += ["", "## P0 发现（未关闭）", ""]
    for item in report["p0_findings"]:
        lines.append(f"- **[{item['id']}]** {item['finding']}")
        lines.append(f"  - 处理: {item['action']}")

    lines += [
        "",
        "## 结论",
        "",
        "本审计只证明市场级面板在 as_of 前的原始观测与异常分布；不证明逐标的覆盖、PIT 版本或可交易性。",
        "P0 收紧项未关闭前，不进入 Phase 2 力场/路径诊断，也不得据此训练或接入生产。",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
