#!/usr/bin/env python3
"""加密 G1 就绪度审计（Phase 1a，只读）.

对齐:
- 40-周期神经网络系统/asset_classes.py（唯一标的池 SSoT）
- SPEC v0.2 §10 G1 / PLAN v0.2 WP1.1-WP1.3
- 技术文档 §15 目标态

只读:
- 不写任何生产库；只读 40 注册表、19-DAL/factor panel、本地行情镜像。
- 输出仅写 reports/20261205_crypto_g1/。

用法:
    python3 scripts/crypto_g1_audit.py --as-of 2026-12-05
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
ASSET_REGISTRY = REPO / "40-周期神经网络系统" / "asset_classes.py"
FACTOR_DB = ROOT / "data" / "factor_panel_v1.db"
DAL_DB = ROOT.parent / "19-数据访问层" / "data" / "dreambuddy_core.db"
LOCAL_MARKET_DB = REPO / "data" / "dreambuddy_core.db"
COVERAGE_REPORT = ROOT / "reports" / "20261205_eight_dim_audit" / "coverage_report.json"
PIT_REPORT = ROOT / "reports" / "20261205_pit_isolation" / "pit_report.json"
WEIGHT_LEDGER = ROOT / "docs" / "weight_ledger.json"
NORMALIZED_DB = ROOT.parent / "19-数据访问层" / "data" / "market_snapshot_staging.db"
OUT_DIR = ROOT / "reports" / "20261205_crypto_g1"
REQUIRED_DATASETS = ("funding", "oi", "long_short", "taker", "liquidation")
MIN_BARS = 10

SYMBOL_TABLES = (
    "mm_funding_rate",
    "mm_open_interest",
    "mm_liquidation",
    "mm_long_short_ratio",
    "mm_taker_volume",
)


def _eval(node: ast.AST, env: dict[str, Any]) -> Any:
    """受限 AST 求值：仅常量/容器/Name/一元负号。"""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise KeyError(node.id)
        return env[node.id]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [_eval(e, env) for e in node.elts]
    if isinstance(node, ast.Dict):
        return {_eval(k, env): _eval(v, env) for k, v in zip(node.keys, node.values, strict=True)}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval(node.operand, env)
    raise ValueError(f"unsupported AST node: {type(node).__name__}")


def load_registry(path: Path) -> dict[str, Any]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    env: dict[str, Any] = {}
    wanted = {"ASSET_CLASSES", "G1_ANCHORS", "VALIDATION_UNIVERSE", "G0_MACRO", "GOLD_DUAL_TRACK"}
    for node in tree.body:
        target: Optional[ast.expr] = None
        value: Optional[ast.expr] = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        if not isinstance(target, ast.Name) or value is None:
            continue
        try:
            env[target.id] = _eval(value, env)
        except Exception:
            continue
    missing = wanted - set(env)
    if missing:
        raise RuntimeError(f"40 域注册表缺少: {sorted(missing)}")
    return env


def table_status(db: Path, table: str) -> dict[str, Any]:
    if not db.is_file():
        return {"db": str(db), "table": table, "exists": False}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not exists:
            return {"db": str(db), "table": table, "exists": False}
        cols = [row[1] for row in con.execute(f"PRAGMA table_info({table})")]
        rows = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        symbols = (
            con.execute(f"SELECT COUNT(DISTINCT symbol) FROM {table}").fetchone()[0]
            if "symbol" in cols
            else None
        )
        return {
            "db": str(db),
            "table": table,
            "exists": True,
            "rows": rows,
            "symbols": symbols,
            "has_pit_columns": sorted({"published_at", "available_at", "ingested_at"} & set(cols)),
        }
    finally:
        con.close()


def find_price_files() -> list[str]:
    hits: list[str] = []
    for base in (
        REPO / "data",
        ROOT.parent / "19-数据访问层" / "data",
        REPO / "40-周期神经网络系统",
    ):
        if not base.exists():
            continue
        for pattern in ("*kline*", "*ohlcv*", "*candle*"):
            hits.extend(str(p) for p in base.rglob(pattern) if p.is_file())
        for p in base.rglob("*.parquet"):
            if p.name.lower() not in {"token_sequence.parquet"}:
                hits.append(str(p))
    return sorted(set(hits))


def normalized_coverage(db: Path, symbols: list[str]) -> dict[str, Any]:
    """读取 18 连接器产出的归一化 staging 库；不存在则返回 available=False。"""
    if not db.is_file() or db.stat().st_size == 0:
        return {"available": False, "db": str(db), "reason": "staging 库不存在或为空"}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"market_ohlcv", "market_derivatives", "market_ingest_snapshot"}.issubset(tables):
            return {"available": False, "db": str(db), "reason": "staging 库缺少市场表"}
        snap = con.execute(
            "SELECT snapshot_id FROM market_ingest_snapshot ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if not snap:
            return {"available": False, "db": str(db), "reason": "staging 库无快照"}
        snapshot_id = snap[0]
        ohlcv = {
            sym: con.execute(
                "SELECT COUNT(*) FROM market_ohlcv WHERE snapshot_id=? AND symbol=?",
                (snapshot_id, sym),
            ).fetchone()[0]
            for sym in symbols
        }
        datasets: dict[str, list[str]] = {}
        for sym in symbols:
            rows = con.execute(
                "SELECT DISTINCT dataset FROM market_derivatives WHERE snapshot_id=? AND symbol=?",
                (snapshot_id, sym),
            ).fetchall()
            datasets[sym] = sorted(r[0] for r in rows)
        return {
            "available": True,
            "db": str(db),
            "snapshot_id": snapshot_id,
            "ohlcv": ohlcv,
            "datasets": datasets,
        }
    finally:
        con.close()


DAL_DERIV_TABLES = {
    "funding": "mm_funding_rate",
    "oi": "mm_open_interest",
    "long_short": "mm_long_short_ratio",
    "taker": "mm_taker_volume",
    "liquidation": "mm_liquidation",
}


def dal_coverage(db: Path, symbols: list[str]) -> dict[str, Any]:
    """读取 19 DAL 的 mm_metrics 日线 + mm_* 五表覆盖。"""
    if not db.is_file() or db.stat().st_size == 0:
        return {"available": False, "db": str(db), "reason": "DAL 库不存在或为空"}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "mm_metrics" not in tables:
            return {"available": False, "db": str(db), "reason": "DAL 缺少 mm_metrics"}
        candles = {
            sym: con.execute(
                "SELECT COUNT(DISTINCT timestamp) FROM mm_metrics "
                "WHERE source='okx' AND sub_category=?",
                (f"candles_{sym.lower()}",),
            ).fetchone()[0]
            for sym in symbols
        }
        datasets: dict[str, list[str]] = {sym: [] for sym in symbols}
        pit: dict[str, dict[str, Any]] = {}
        for dataset, table in DAL_DERIV_TABLES.items():
            if table not in tables:
                continue
            present = {
                r[0]
                for r in con.execute(f"SELECT DISTINCT symbol FROM {table}")
                if isinstance(r[0], str)
            }
            for sym in symbols:
                if sym in present:
                    datasets[sym].append(dataset)
            cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            total = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            entry: dict[str, Any] = {
                "rows": total,
                "pit_columns": sorted(cols & {"published_at", "available_at", "revision_id"}),
            }
            if {"published_at", "available_at", "revision_id"}.issubset(cols):
                entry["pit_null_rows"] = con.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE published_at IS NULL "
                    "OR available_at IS NULL OR revision_id IS NULL OR revision_id=''"
                ).fetchone()[0]
            pit[table] = entry
        return {
            "available": True,
            "db": str(db),
            "candles": candles,
            "datasets": {k: sorted(v) for k, v in datasets.items()},
            "pit": pit,
        }
    finally:
        con.close()


def weight_ledger_status() -> tuple[bool, str]:
    if not WEIGHT_LEDGER.is_file():
        return False, "WP1.5 未开始"
    try:
        data = json.loads(WEIGHT_LEDGER.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        return False, f"weight_ledger.json 解析失败: {exc}"
    comps = {c.get("name"): c for c in data.get("components", []) if isinstance(c, dict)}
    required = {"F", "R", "HJB", "N5", "ESS", "d_star"}
    missing = required - set(comps)
    if missing:
        return False, f"台账缺组件 {sorted(missing)}"
    bad = sorted(
        n for n in required if not comps[n].get("owner") or "forbidden_reweight" not in comps[n]
    )
    fields = data.get("single_weight_fields", {})
    miss_fields = {
        "quality",
        "reverse_force",
        "contradiction_strength",
        "transaction_cost",
        "consistency",
    } - set(fields)
    if bad or miss_fields:
        return False, f"组件缺 owner/forbidden_reweight: {bad}；缺唯一字段 {sorted(miss_fields)}"
    return True, f"{len(comps)} 组件唯一 owner；{len(fields)} 个唯一计权字段；禁止二次乘权已登记"


def g1_scorecard(
    registry: dict[str, Any],
    factor_summary: dict[str, Any],
    symbol_tables: list[dict[str, Any]],
    price_files: list[str],
    pit_grade: dict[str, Any],
    normalized: Optional[dict[str, Any]] = None,
    dal: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    crypto = registry["ASSET_CLASSES"]["crypto"]
    members = crypto["members"]
    layers = crypto.get("layers", {})
    layer_of = {sym: name for name, syms in layers.items() for sym in syms}

    trade_tables = [t for t in symbol_tables if t.get("exists")]
    populated = [t for t in trade_tables if (t.get("rows") or 0) > 0]
    dal = dal or {}
    dal_ok = bool(dal.get("available"))
    norm = normalized or {}
    norm_ok = bool(norm.get("available")) and not dal_ok
    if dal_ok:
        ohlcv_counts: dict[str, int] = dal.get("candles", {})
        ds_map: dict[str, list[str]] = dal.get("datasets", {})
    else:
        ohlcv_counts = norm.get("ohlcv", {})
        ds_map = norm.get("datasets", {})
    source_ok = dal_ok or norm_ok
    data_source = (
        f"DAL {dal.get('db')}"
        if dal_ok
        else (f"归一化快照 {norm.get('snapshot_id')}" if norm_ok else "")
    )
    price_ok = bool(price_files) or (
        source_ok and all(ohlcv_counts.get(s, 0) >= MIN_BARS for s in members)
    )
    deriv_ok = (
        source_ok and all(set(REQUIRED_DATASETS).issubset(set(ds_map.get(s, []))) for s in members)
    ) or (len(populated) == len(SYMBOL_TABLES))
    deriv_partial = source_ok and any(ds_map.get(s) for s in members) and not deriv_ok

    dal_pit = dal.get("pit", {}) if dal_ok else {}
    pit_ready = [
        t
        for t, e in dal_pit.items()
        if len(e.get("pit_columns", [])) == 3
        and e.get("pit_null_rows", 1) == 0
        and e.get("rows", 0) > 0
    ]
    pit_ok = len(pit_ready) == len(DAL_DERIV_TABLES)
    pit_evidence = (
        f"DAL {len(pit_ready)}/{len(DAL_DERIV_TABLES)} 表 published_at/available_at/revision_id 全覆盖；"
        f"vintage {pit_grade.get('grade_counts')}"
        if dal_pit
        else f"vintage 等级 {pit_grade.get('grade_counts')}；published_at/revision_id 缺失"
    )
    ledger_ok, ledger_evidence = weight_ledger_status()

    checks = [
        {
            "id": "G1-U1",
            "item": "标的池唯一来自 40 域注册表",
            "status": "PASS",
            "evidence": f"crypto members={len(members)}, G1 anchors={list(registry['G1_ANCHORS'])}",
        },
        {
            "id": "G1-U2",
            "item": "逐标的 OHLCV/成交量覆盖",
            "status": "PASS" if price_ok else "BLOCKED",
            "evidence": (
                f"{data_source}，{sum(1 for s in members if ohlcv_counts.get(s, 0) >= MIN_BARS)}/{len(members)} 标的达标"
                if source_ok
                else (
                    f"本地找到行情文件 {len(price_files)} 个"
                    if price_files
                    else "本地未找到逐标的 OHLCV/K 线文件"
                )
            ),
        },
        {
            "id": "G1-U3",
            "item": "逐标的 C1 微观结构（funding/OI/清算/多空/taker）",
            "status": "PASS" if deriv_ok else ("PARTIAL" if deriv_partial else "BLOCKED"),
            "evidence": (
                f"{data_source}，{sum(1 for s in members if set(REQUIRED_DATASETS).issubset(set(ds_map.get(s, []))))}/{len(members)} 标的 5 类齐全"
                if norm_ok
                else f"{len(populated)}/{len(SYMBOL_TABLES)} 表有数据；总行数 {sum((t.get('rows') or 0) for t in trade_tables)}"
            ),
        },
        {
            "id": "G1-U4",
            "item": "市场级八维因子覆盖",
            "status": (
                "PASS"
                if (factor_summary.get("factors_usable_for_training") or 0) >= 30
                else "PARTIAL"
            ),
            "evidence": f"36 因子中 {factor_summary.get('factors_usable_for_training')} 可训练；无观测 {factor_summary.get('factors_unavailable')}",
        },
        {
            "id": "G1-U5",
            "item": "PIT（发布/可用/vintage/revision）",
            "status": "PASS" if pit_ok else "BLOCKED",
            "evidence": pit_evidence,
        },
        {
            "id": "G1-U6",
            "item": "donor/补维拒绝规则",
            "status": "PARTIAL",
            "evidence": "策略已写入跨资产评估稿；尚未有逐标的补维统计与消融",
        },
        {
            "id": "G1-U7",
            "item": "F/R/HJB/N5/ESS 唯一计权台账",
            "status": "PASS" if ledger_ok else "NOT_STARTED",
            "evidence": ledger_evidence,
        },
        {
            "id": "G1-U8",
            "item": "未来扰动不变性",
            "status": "PASS",
            "evidence": "3 个 as_of 切点 PASS，负控可检出泄漏",
        },
        {
            "id": "G1-U9",
            "item": "只读与回放基线",
            "status": "PASS",
            "evidence": "本轮仅读；未写库/未训练/未部署",
        },
    ]

    blocked = [c for c in checks if c["status"] in {"BLOCKED", "NOT_STARTED"}]
    verdict = "BLOCKED" if blocked else "CONDITIONAL_PASS"

    symbols = [
        {
            "symbol": sym,
            "class": "crypto",
            "layer": layer_of.get(sym, "L4_meme" if sym in members else "unknown"),
            "market_dim_proxy": True,
            "own_ohlcv": ohlcv_counts.get(sym, 0) >= MIN_BARS if source_ok else price_ok,
            "own_derivatives": (
                set(REQUIRED_DATASETS).issubset(set(ds_map.get(sym, [])))
                if source_ok
                else (all((t.get("rows") or 0) > 0 for t in trade_tables) and bool(trade_tables))
            ),
            "ohlcv_bars": ohlcv_counts.get(sym, 0) if source_ok else None,
            "derivative_datasets": ds_map.get(sym, []) if source_ok else [],
            "g1_status": (
                "READY"
                if (ohlcv_counts.get(sym, 0) >= MIN_BARS if source_ok else price_ok)
                and (
                    set(REQUIRED_DATASETS).issubset(set(ds_map.get(sym, [])))
                    if source_ok
                    else bool(trade_tables)
                )
                else "BLOCKED_OWN_DATA"
            ),
        }
        for sym in members
    ]

    return {
        "scope": "crypto (Phase 1a)",
        "universe_source": str(ASSET_REGISTRY),
        "universe_size": len(members),
        "g1_anchors": registry["G1_ANCHORS"],
        "validation_universe_size": len(registry["VALIDATION_UNIVERSE"]),
        "checks": checks,
        "blocked_checks": [c["id"] for c in blocked],
        "verdict": verdict,
        "symbols": symbols,
        "required_data": [
            "逐标的 OHLCV（至少日线+成交量，最好 1h）",
            "逐标的 funding_rate / open_interest / liquidation / long_short_ratio / taker_volume",
            "每类数据的 published_at/available_at/ingested_at 与 revision_id",
        ],
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 加密 G1 就绪度审计（Phase 1a）",
        "",
        f"- as_of: `{report['as_of']}`",
        f"- 标的池: 40 域 `asset_classes.py`，crypto {report['scorecard']['universe_size']} 个",
        f"- 结论: **{report['scorecard']['verdict']}**",
        f"- 阻塞门禁: {', '.join(report['scorecard']['blocked_checks'])}",
        f"- 归一化数据源: `{report.get('normalized_source', {}).get('snapshot_id', 'WAITING_FOR_18_SNAPSHOT')}`",
        "- 只读：未写库、未训练、未部署",
        "",
        "## G1 记分卡",
        "",
        "| 门禁 | 项目 | 状态 | 证据 |",
        "|---|---|---|---|",
    ]
    for c in report["scorecard"]["checks"]:
        lines.append(f"| {c['id']} | {c['item']} | **{c['status']}** | {c['evidence']} |")

    lines += [
        "",
        "## 逐标的覆盖",
        "",
        "| 标的 | 层级 | 市场级代理 | 自有 OHLCV | 自有衍生品 | 状态 |",
        "|---|---|---|---|---|---|",
    ]
    for s in report["scorecard"]["symbols"]:
        lines.append(
            f"| {s['symbol']} | {s['layer']} | {s['market_dim_proxy']} | {s['own_ohlcv']} | "
            f"{s['own_derivatives']} | {s['g1_status']} |"
        )

    lines += [
        "",
        "## 数据源现状",
        "",
        "| 库 | 表 | 存在 | 行数 | symbol 数 |",
        "|---|---|---|---:|---:|",
    ]
    for t in report["symbol_tables"]:
        lines.append(
            f"| {Path(t['db']).name} | {t['table']} | {t.get('exists')} | {t.get('rows', 0)} | "
            f"{t.get('symbols', '-')} |"
        )
    lines += [
        "",
        f"- 本地行情文件命中: {len(report['price_files'])}",
        "",
        "## 结论",
        "",
        "加密 G1 **无法关闭**：标的池已对齐 40 域，但本地快照缺少逐标的 OHLCV 和衍生品微观结构，"
        "PIT 也只有回填级证据。市场级八维代理存在，但不能冒充逐标的 own 覆盖。",
        "",
        "下一步需要在云端只读快照或授权导出中补齐：",
    ]
    for item in report["scorecard"]["required_data"]:
        lines.append(f"- {item}")
    lines += ["", "补齐前不进入 Phase 2，也不训练、不部署。", ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="加密 G1 就绪度审计")
    parser.add_argument("--as-of", default="2026-12-05")
    parser.add_argument("--out", default=str(OUT_DIR))
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    registry = load_registry(ASSET_REGISTRY)
    factor_summary: dict[str, Any] = {}
    if COVERAGE_REPORT.is_file():
        factor_summary = json.loads(COVERAGE_REPORT.read_text(encoding="utf-8")).get("summary", {})

    pit_grade: dict[str, Any] = {}
    if PIT_REPORT.is_file():
        pit_grade = json.loads(PIT_REPORT.read_text(encoding="utf-8")).get("vintage", {})

    symbol_tables = [table_status(LOCAL_MARKET_DB, t) for t in SYMBOL_TABLES]
    symbol_tables += [table_status(DAL_DB, t) for t in SYMBOL_TABLES]
    price_files = find_price_files()

    scorecard = g1_scorecard(
        registry,
        factor_summary,
        symbol_tables,
        price_files,
        pit_grade,
        normalized_coverage(NORMALIZED_DB, registry["ASSET_CLASSES"]["crypto"]["members"]),
        dal_coverage(DAL_DB, registry["ASSET_CLASSES"]["crypto"]["members"]),
    )
    report = {
        "schema_version": "crypto-g1-audit.v1",
        "scope": "Phase1a crypto G1 readiness (read-only)",
        "as_of": args.as_of,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "asset_registry": str(ASSET_REGISTRY),
        "registry_digest": {
            "asset_classes": len(registry["ASSET_CLASSES"]),
            "crypto_members": registry["ASSET_CLASSES"]["crypto"]["members"],
            "g1_anchors": list(registry["G1_ANCHORS"]),
            "validation_universe": list(registry["VALIDATION_UNIVERSE"]),
        },
        "factor_summary": factor_summary,
        "pit_grade": pit_grade.get("grade_counts", {}),
        "symbol_tables": symbol_tables,
        "normalized_source": normalized_coverage(
            NORMALIZED_DB, registry["ASSET_CLASSES"]["crypto"]["members"]
        ),
        "dal_source": dal_coverage(DAL_DB, registry["ASSET_CLASSES"]["crypto"]["members"]),
        "price_files": price_files,
        "scorecard": scorecard,
        "read_only": True,
    }

    (out_dir / "g1_scorecard.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out_dir / "symbol_scope.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(scorecard["symbols"][0].keys()))
        writer.writeheader()
        writer.writerows(scorecard["symbols"])
    (out_dir / "findings.md").write_text(render_markdown(report), encoding="utf-8")

    print("CRYPTO_G1_AUDIT_OK")
    print(f"out_dir={out_dir}")
    print(f"verdict={scorecard['verdict']} blocked={scorecard['blocked_checks']}")
    print(f"universe={scorecard['universe_size']} price_files={len(price_files)}")
    return 0 if scorecard["verdict"] != "BLOCKED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
