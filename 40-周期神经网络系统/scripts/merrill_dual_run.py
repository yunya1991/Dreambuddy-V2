#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""merrill_dual_run — 29/40 美林口径双跑对照（P0-03a）。

只读 19-DAL；29 侧输出到临时目录，不覆盖生产 runtime；报告写到 40/runtime。
不安装定时器、不写 18/19 生产表。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
DOMAIN_DIR = SCRIPT_DIR.parent
REPO_ROOT = DOMAIN_DIR.parent
DEFAULT_DAL = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_OUT_DIR = DOMAIN_DIR / "runtime"
SCRIPT_29 = REPO_ROOT / "29-事件驱动策略系统" / "scripts" / "build_cycle_regime.py"

import p2_asset_rotation as p2  # noqa: E402  (同目录；复用 40 口径纯函数)


def load_fred_dal(sid: str, db_path: str) -> Dict[str, float]:
    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT timestamp, metric_value FROM mm_metrics "
            "WHERE sub_category = ? AND metric_name = 'value' "
            "ORDER BY timestamp ASC",
            (sid,),
        ).fetchall()
    finally:
        conn.close()
    series: Dict[str, float] = {}
    for ts, value in rows:
        if value is None:
            continue
        try:
            month = datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m")
            series[month] = float(value)
        except (TypeError, ValueError, OSError):
            continue
    return series


def compute_40(db_path: str) -> Dict[str, Any]:
    indpro = load_fred_dal("INDPRO", db_path)
    cpi = load_fred_dal("CPIAUCSL", db_path)
    month = p2.latest_common_month(indpro, cpi)
    if month is None:
        return {"ok": False, "error": "insufficient_fred_series", "month": None, "quadrant": None}
    growth = p2.yoy(indpro, month)
    inflation = p2.yoy(cpi, month)
    return {
        "ok": True,
        "month": month,
        "growth_yoy_pct": None if growth is None else round(growth, 2),
        "inflation_yoy_pct": None if inflation is None else round(inflation, 2),
        "quadrant": p2.clock_quadrant(growth, inflation),
        "thresholds": {"growth": p2.GROWTH_THRESHOLD, "inflation": p2.INFLATION_THRESHOLD},
        "coverage": {"indpro": len(indpro), "cpi": len(cpi)},
    }


def compute_29(db_path: str, as_of: str = "") -> Dict[str, Any]:
    if not SCRIPT_29.exists():
        return {"ok": False, "error": f"missing_script:{SCRIPT_29}"}
    with tempfile.TemporaryDirectory(prefix="merrill29_") as tmp:
        tmp_dir = Path(tmp)
        regime_out = tmp_dir / "cycle_regime.jsonl"
        summary_out = tmp_dir / "cycle_regime_summary.json"
        cases_out = tmp_dir / "cases.json"
        cmd = [
            sys.executable,
            str(SCRIPT_29),
            "--db",
            str(db_path),
            "--cases",
            str(cases_out),
            "--regime-out",
            str(regime_out),
            "--summary-out",
            str(summary_out),
            "--start",
            "2015-01-01",
        ]
        if as_of:
            cmd.extend(["--as-of", as_of])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            return {
                "ok": False,
                "error": "build_cycle_regime_failed",
                "returncode": proc.returncode,
                "stderr": (proc.stderr or "")[-800:],
            }
        if not regime_out.exists():
            return {"ok": False, "error": "regime_output_missing"}
        last_line = ""
        with regime_out.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    last_line = line
        if not last_line:
            return {"ok": False, "error": "regime_output_empty"}
        latest = json.loads(last_line)
        summary: Dict[str, Any] = {}
        if summary_out.exists():
            try:
                summary = json.loads(summary_out.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                summary = {}
        return {
            "ok": True,
            "trade_date": latest.get("trade_date"),
            "growth": latest.get("growth"),
            "inflation": latest.get("inflation"),
            "quadrant": latest.get("quadrant"),
            "growth_score": latest.get("growth_score"),
            "inflation_score": latest.get("inflation_score"),
            "prob": latest.get("prob"),
            "degraded": latest.get("degraded") or [],
            "summary": {
                "daily_rows": summary.get("daily_rows"),
                "regime_counts": summary.get("regime_counts"),
                "degraded": summary.get("degraded"),
            },
        }


def compare(report_29: Dict[str, Any], report_40: Dict[str, Any]) -> Dict[str, Any]:
    q29 = report_29.get("quadrant")
    q40 = report_40.get("quadrant")
    both_ok = bool(report_29.get("ok")) and bool(report_40.get("ok"))
    agree = bool(both_ok and q29 and q40 and q29 == q40)
    return {
        "agree": agree,
        "quadrant_29": q29,
        "quadrant_40": q40,
        "diff": {
            "quadrant": None if agree else {"29": q29, "40": q40},
            "growth": {
                "29": report_29.get("growth"),
                "40": report_40.get("growth_yoy_pct"),
            },
            "inflation": {
                "29": report_29.get("inflation"),
                "40": report_40.get("inflation_yoy_pct"),
            },
        },
    }


MIN_COMMON_SAMPLES = 60
MIN_OVERALL_AGREEMENT = 0.70
MIN_RECENT_20_AGREEMENT = 0.60


def summarize_reports(reports: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总逐日双跑报告；只统计两侧均 ok 且有象限的共同样本。

    达到门槛只代表“可进入切换评审”，不等于自动切换 SSoT。
    """
    by_date: Dict[str, Dict[str, Any]] = {}
    for report in reports:
        if not isinstance(report, dict):
            continue
        day = str(report.get("as_of") or report.get("generated_at") or "")[:10]
        r29 = report.get("r29") or {}
        r40 = report.get("r40") or {}
        q29 = r29.get("quadrant")
        q40 = r40.get("quadrant")
        if day and r29.get("ok") and r40.get("ok") and q29 and q40:
            by_date[day] = {"agree": q29 == q40, "q29": q29, "q40": q40}

    ordered = [by_date[day] for day in sorted(by_date)]
    total = len(ordered)
    agreements = sum(1 for item in ordered if item["agree"])
    recent = ordered[-20:]
    recent_agreements = sum(1 for item in recent if item["agree"])
    overall = round(agreements / total, 4) if total else None
    recent_ratio = round(recent_agreements / len(recent), 4) if recent else None

    blockers: List[str] = []
    if total < MIN_COMMON_SAMPLES:
        blockers.append("insufficient_samples")
    if overall is None or overall < MIN_OVERALL_AGREEMENT:
        blockers.append("overall_below_threshold")
    if len(recent) < 20 or recent_ratio is None or recent_ratio < MIN_RECENT_20_AGREEMENT:
        blockers.append("recent_20_below_threshold")

    return {
        "schema": "merrill_agreement_summary.v1",
        "common_samples": total,
        "agreements": agreements,
        "overall_agreement": overall,
        "recent_20_samples": len(recent),
        "recent_20_agreements": recent_agreements,
        "recent_20_agreement": recent_ratio,
        "thresholds": {
            "min_common_samples": MIN_COMMON_SAMPLES,
            "min_overall_agreement": MIN_OVERALL_AGREEMENT,
            "min_recent_20_agreement": MIN_RECENT_20_AGREEMENT,
        },
        "switch_review_eligible": not blockers,
        "ssot_switched": False,
        "blockers": blockers,
        "first_common_date": min(by_date) if by_date else None,
        "last_common_date": max(by_date) if by_date else None,
    }


def load_report_files(out_dir: Path = DEFAULT_OUT_DIR) -> List[Dict[str, Any]]:
    reports = []
    for path in sorted(out_dir.glob("merrill_dual_run_*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            reports.append(payload)
    return reports


def run(db_path: str = str(DEFAULT_DAL), as_of: str = "") -> Dict[str, Any]:
    r29 = compute_29(db_path, as_of=as_of)
    r40 = compute_40(db_path)
    report = {
        "schema": "merrill_dual_run.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": as_of or datetime.now(timezone.utc).date().isoformat(),
        "dal_db": str(db_path),
        "ok": bool(r29.get("ok")) and bool(r40.get("ok")),
        "r29": r29,
        "r40": r40,
        **compare(r29, r40),
    }
    return report


def write_report(report: Dict[str, Any], out_dir: Path = DEFAULT_OUT_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    day = str(report.get("as_of") or datetime.now(timezone.utc).date().isoformat()).replace("-", "")
    path = out_dir / f"merrill_dual_run_{day}.json"
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="29/40 美林口径双跑对照")
    parser.add_argument("--dal", default=str(DEFAULT_DAL))
    parser.add_argument("--as-of", default="")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--strict", action="store_true", help="不一致时返回非零（CI 用）")
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="不重算，只汇总 out-dir 中已有逐日报告",
    )
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    if args.summary_only:
        summary = summarize_reports(load_report_files(out_dir))
        summary_path = out_dir / "merrill_agreement_summary.json"
        summary_path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        print("saved:", summary_path)
        return 0

    report = run(args.dal, as_of=args.as_of)
    path = write_report(report, out_dir)
    report["agreement_summary"] = summarize_reports(load_report_files(out_dir))
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("saved:", path)
    if not report["ok"]:
        return 2
    if args.strict and not report["agree"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
