#!/usr/bin/env python3
"""八维外生因子日频面板 JSON（携带 as_of/timestamps）+ sidecar 元数据（P0-C）。

背景（SPEC-20261225 §3.4 / 审计 P0 ``PANEL-NO-TIMESTAMP``）：
``data/exogenous_factors_36.json`` 是 6072×36 的**纯数值小时矩阵**——既无时间列、
也无生成器与时间基（``btc_closes_1h.json`` 同样只有收盘价、无时间戳，DAL 亦无
1h 收盘历史可回溯匹配）。因此**无法诚实地为该历史矩阵补时间列**：任何"猜一个起点"
都是伪造。

本脚本因此产出**新**的、可诚实绑定时间的日频面板：
  - ``data/exogenous_factors_36_daily.json``         —— 日频因子矩阵（rows×36，缺失为 null）
  - ``data/exogenous_factors_36_daily.meta.json``    —— sidecar：as_of / timestamps / factor_names

口径与 ``audit_eight_dim_coverage.py`` 一致（同一份 36 因子清单 + 同一 source_policy
选择 + 同一时间量级归一）。日频网格 = **UTC EOD（23:59:59）**，逐日取「当日在 as_of
前最后一条非空观测」（forward-fill / as-of 语义），当日无可用值即 ``null``——不插值、
不填 0、不猜未来。

只读源库（``mode=ro``），不写生产库。旧的小时训练矩阵 ``exogenous_factors_36.json``
保持不变（``real_market_features.py`` 训练用，形状/行数不变）。

用法：
    cd 23-四层闭环自进化交易架构
    python3 scripts/build_eight_dim_panel_json.py --dry-run
    python3 scripts/build_eight_dim_panel_json.py --db ../19-数据访问层/data/dreambuddy_core.db
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DB_PATH = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
BRIDGE_PATH = ROOT / "dreambuddy_evolution" / "core" / "exogenous_data_bridge.py"
SOURCE_POLICY_PATH = ROOT / "dreambuddy_evolution" / "feature_layer" / "source_policy.py"

OUT_MATRIX = ROOT / "data" / "exogenous_factors_36_daily.json"
OUT_META = ROOT / "data" / "exogenous_factors_36_daily.meta.json"

SCHEMA = "exogenous_factors_daily.v1"
GRID = "eod_utc_2359"


def literal_assignments(path: Path, names: set[str]) -> dict[str, Any]:
    """从源码 AST 读字面量常量，避免 import（torch 依赖）。与审计脚本同手法。"""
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
    """把 s/ms/us/ns 混用的时间戳归一为秒。"""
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


def load_series(con: sqlite3.Connection, sub: str, metric: str) -> list[tuple[str, float, float]]:
    out: list[tuple[str, float, float]] = []
    for source, value, raw_ts in con.execute(
        "SELECT source, metric_value, timestamp FROM mm_metrics "
        "WHERE sub_category = ? AND metric_name = ?",
        (sub, metric),
    ):
        ts = to_epoch_seconds(raw_ts)
        if ts is None:
            continue
        out.append((str(source), ts, value))
    return out


def build_panel(
    db_path: Path,
    as_of_epoch: int,
    days: int,
) -> tuple[list[list[Optional[float]]], list[dict[str, Any]], list[int]]:
    """返回 (matrix, columns, timestamps)。timestamps 为每日 EOD（23:59:59 UTC）epoch。

    逐日 forward-fill：某日取值 = 「timestamp <= 当日 23:59:59」的最后一条非空观测；
    早于首个观测或无可用值 → ``None``（不插值、不填 0）。
    """
    consts = literal_assignments(BRIDGE_PATH, {"CROSS_ATTENTION_FACTOR_METRICS_P0"})
    policy = literal_assignments(SOURCE_POLICY_PATH, {"FACTOR_SOURCE_POLICY"})[
        "FACTOR_SOURCE_POLICY"
    ]
    specs: list[tuple[str, str, str, str]] = consts["CROSS_ATTENTION_FACTOR_METRICS_P0"]

    # 日网格：从 as_of 往回 days 天（含当日），每日 EOD 23:59:59 UTC
    end_day = int(as_of_epoch // 86400) * 86400
    start_day = end_day - (days - 1) * 86400
    day_starts = list(range(start_day, end_day + 1, 86400))
    day_ends = [d + 86399 for d in day_starts]

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        columns: list[dict[str, Any]] = []
        per_factor_values: list[list[Optional[float]]] = []
        for sub, metric, factor_name, dimension in specs:
            raw = load_series(con, sub, metric)
            series = select_series(raw, policy.get((sub, metric)))
            series = [(ts, v) for ts, v in series if ts <= as_of_epoch]
            # forward-fill 到日网格
            col: list[Optional[float]] = []
            idx = 0
            last: Optional[float] = None
            for day_end in day_ends:
                while idx < len(series) and series[idx][0] <= day_end:
                    last = series[idx][1]
                    idx += 1
                col.append(None if last is None else float(last))
            per_factor_values.append(col)
            columns.append(
                {
                    "index": len(columns),
                    "factor_name": factor_name,
                    "dimension": dimension,
                    "sub_category": sub,
                    "metric_name": metric,
                    "source_policy": (policy.get((sub, metric)) or {}).get("mode", "none"),
                    "non_null_days": sum(1 for v in col if v is not None),
                }
            )
    finally:
        con.close()

    matrix: list[list[Optional[float]]] = [
        [per_factor_values[c][r] for c in range(len(specs))] for r in range(len(day_starts))
    ]
    return matrix, columns, day_ends


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def main() -> int:
    p = argparse.ArgumentParser(description="构建八维日频因子面板 JSON + sidecar（只读源库）")
    p.add_argument("--db", default=str(DB_PATH), help="19-DAL 源库（只读打开）")
    p.add_argument(
        "--as-of",
        default=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        help="截止日 YYYY-MM-DD（UTC），默认今天",
    )
    p.add_argument("--days", type=int, default=400, help="回看天数（含当日），默认 400")
    p.add_argument("--dry-run", action="store_true", help="只统计不写文件")
    args = p.parse_args()

    db_path = Path(args.db).expanduser().resolve()
    if not db_path.is_file():
        print(f"[ERR] 源库不存在: {db_path}")
        return 2
    if args.days < 1:
        print("[ERR] --days 必须 >= 1")
        return 2

    as_of_epoch = (
        datetime.strptime(args.as_of, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() + 86399
    )
    matrix, columns, timestamps = build_panel(db_path, int(as_of_epoch), args.days)

    null_cells = sum(1 for row in matrix for v in row if v is None)
    total_cells = len(matrix) * (len(matrix[0]) if matrix else 0)
    print(
        f"[INFO] rows={len(matrix)} cols={len(matrix[0]) if matrix else 0} "
        f"null_cells={null_cells}/{total_cells} as_of={args.as_of}"
    )
    for c in columns:
        print(f"  [{c['index']:02d}] {c['factor_name']:<22} non_null_days={c['non_null_days']}")

    if args.dry_run:
        print("[DRY-RUN] 未写文件")
        return 0

    OUT_MATRIX.parent.mkdir(parents=True, exist_ok=True)
    OUT_MATRIX.write_text(json.dumps(matrix), encoding="utf-8")
    meta = {
        "schema": SCHEMA,
        "as_of": args.as_of,
        "grid": GRID,
        "as_of_epoch": int(as_of_epoch),
        "start_utc": datetime.fromtimestamp(timestamps[0], timezone.utc).isoformat(),
        "end_utc": datetime.fromtimestamp(timestamps[-1], timezone.utc).isoformat(),
        "n_rows": len(matrix),
        "n_cols": len(columns),
        "factor_names": [c["factor_name"] for c in columns],
        "columns": columns,
        "timestamps": timestamps,
        "null_cells": null_cells,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generator": "23-四层闭环自进化交易架构/scripts/build_eight_dim_panel_json.py",
        "source_db": str(db_path),
        "matrix_file": OUT_MATRIX.name,
        "matrix_sha256": _sha256(OUT_MATRIX),
    }
    OUT_META.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[WRITE] {OUT_MATRIX}")
    print(f"[WRITE] {OUT_META}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
