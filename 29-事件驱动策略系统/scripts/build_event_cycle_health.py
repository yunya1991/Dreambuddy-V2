#!/usr/bin/env python3
"""build_event_cycle_health — 29 事件周期关键节点健康快照。

夜间链路末尾执行，读 nightly 报告 / 归档索引 / 融合审计 / 台账 / 案例库，
输出 ``runtime/event_cycle_health.json`` 供 15 每日汇总与告警消费。

设计约束：本脚本永不因业务异常返回非零，避免阻断已完成的 nightly 产物。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_RUNTIME = BASE_DIR / "runtime"
DEFAULT_OUT = DEFAULT_RUNTIME / "event_cycle_health.json"
SCHEMA_VERSION = "event_cycle_health.v1"
STUCK_DAYS = 3
MATURED_GRACE_DAYS = 30


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _day(value: Any) -> str:
    return str(value or "")[:10]


def _nodes(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    nodes = []
    for step in report.get("steps") or []:
        if not isinstance(step, Mapping):
            continue
        exit_code = step.get("exit_code")
        nodes.append(
            {
                "name": str(step.get("name") or ""),
                "status": "ok" if exit_code == 0 else "failed",
                "exit_code": exit_code,
            }
        )
    return nodes


def _audit_days(audits: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in audits:
        day = _day(row.get("as_of"))
        if not day:
            continue
        if day not in latest or str(row.get("as_of")) >= str(latest[day].get("as_of")):
            latest[day] = row
    return latest


def _history_rows(runtime: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    history_dir = runtime / "event_history"
    if history_dir.is_dir():
        for path in sorted(history_dir.glob("*.jsonl")):
            rows.extend(_load_jsonl(path))
    return rows


def build(
    *,
    runtime_dir: str | Path = DEFAULT_RUNTIME,
    as_of: datetime | None = None,
    out_path: str | Path | None = None,
) -> dict[str, Any]:
    runtime = Path(runtime_dir)
    moment = as_of or datetime.now(timezone.utc)
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    today = moment.astimezone(timezone.utc).date().isoformat()

    report = _load_json(runtime / "event_cycle_nightly_last_run.json")
    audits = _load_jsonl(runtime / "event_fusion_gate_audit.jsonl")
    evidence = _load_json(runtime / "event_scenario_evidence.json")
    promotion = _load_json(runtime / "event_fusion_promotion_verdict.json")
    cases = _load_jsonl(runtime / "event_cases.jsonl")
    history_rows = _history_rows(runtime)
    regulator_rows = _load_jsonl(runtime / "history_regulator_log.jsonl")

    nodes = _nodes(report)
    by_day = _audit_days(audits)
    audit_day_list = sorted(by_day)

    history_dir = runtime / "history"
    archive_days = (
        sorted(path.name for path in history_dir.iterdir() if path.is_dir())
        if history_dir.is_dir()
        else []
    )
    history_events = {str(row.get("event_id")) for row in history_rows if row.get("event_id")}
    matured_cases = [
        case
        for case in cases
        if (case.get("outcome") or {}).get("label") in ("up", "down", "neutral")
    ]

    anomalies: list[dict[str, Any]] = []

    def add(code: str, severity: str, detail: str, **extra: Any) -> None:
        anomalies.append({"code": code, "severity": severity, "detail": detail, **extra})

    if not report:
        add("nightly_report_missing", "warn", "未找到 event_cycle_nightly_last_run.json")
    else:
        report_day = _day(report.get("as_of"))
        if report_day:
            try:
                reported = datetime.fromisoformat(f"{report_day}T00:00:00+00:00")
            except ValueError:
                reported = None
            if reported is not None and (moment - reported).days > 1:
                add(
                    "nightly_stale",
                    "high",
                    f"nightly 报告日期 {report_day} 早于 {today}，上一轮可能未完成",
                )
        failed = report.get("failed_step") or next(
            (node["name"] for node in nodes if node["status"] == "failed"), None
        )
        if failed:
            add("failed_step", "high", f"nightly 失败节点：{failed}", step=failed)

    if not (history_dir / today).is_dir():
        add("archive_missing_today", "warn", f"当日归档缺失：{today}")

    latest_audit = by_day[audit_day_list[-1]] if audit_day_list else {}
    latest_counts = (
        latest_audit.get("counts") if isinstance(latest_audit.get("counts"), Mapping) else {}
    )
    if int(latest_counts.get("signals") or 0) > 0 and not (evidence.get("evidence") or []):
        add("targets_without_evidence", "high", "最新审计有信号但证据包为空")

    recent = [by_day[day] for day in audit_day_list[-STUCK_DAYS:]]
    if len(recent) >= STUCK_DAYS:
        stuck = True
        for row in recent:
            counts = row.get("counts") if isinstance(row.get("counts"), Mapping) else {}
            reasons = {
                str(item.get("reason"))
                for item in row.get("rejections") or []
                if isinstance(item, Mapping)
            }
            if int(counts.get("projected") or 0) != 0 or reasons != {"gate_score_missing"}:
                stuck = False
                break
        if stuck:
            add(
                "projection_stuck_zero",
                "warn",
                f"连续 {STUCK_DAYS} 日投影为 0 且全部 gate_score_missing",
            )

    if promotion.get("n_rows") == 0 and archive_days:
        earliest = datetime.fromisoformat(f"{archive_days[0]}T00:00:00+00:00")
        span = (moment - earliest).days
        if span >= MATURED_GRACE_DAYS:
            add(
                "no_matured_samples_30d",
                "warn",
                f"归档已 {span} 天仍无成熟对齐样本",
            )

    missing = [
        str(case.get("case_id"))
        for case in matured_cases
        if str(case.get("case_id")) not in history_events
    ]
    if missing:
        add(
            "history_gap",
            "warn",
            f"{len(missing)} 个成熟案例缺台账记录",
            count=len(missing),
            sample=missing[:5],
        )

    if regulator_rows:
        recent = regulator_rows[-20:]
        if all(bool(row.get("degraded")) for row in recent):
            add(
                "history_regulator_all_degraded",
                "warn",
                f"最近 {len(recent)} 次历史调节器全部降级（未实际生效）",
            )
        multipliers = {round(float(row.get("multiplier", 1.0) or 1.0), 6) for row in recent}
        if multipliers == {1.0}:
            add(
                "history_regulator_multiplier_stuck",
                "warn",
                f"最近 {len(recent)} 次调节器乘数恒为 1.0（疑似未生效）",
            )
        failopen_recent = sum(
            1
            for row in recent
            if bool(row.get("degraded")) or str(row.get("reason") or "") == "analog_none"
        )
        if recent and failopen_recent / len(recent) > 0.8:
            add(
                "history_regulator_failopen_ratio_high",
                "warn",
                f"最近 {len(recent)} 次调节器 FAIL-OPEN/降级 {failopen_recent} 次，占比 >80%",
                ratio=round(failopen_recent / len(recent), 4),
            )
        ts_values = [str(row.get("ts") or "") for row in regulator_rows if row.get("ts")]
        if ts_values:
            last_day = _day(max(ts_values))
            if last_day:
                try:
                    lag = (moment - datetime.fromisoformat(f"{last_day}T00:00:00+00:00")).days
                except ValueError:
                    lag = 0
                if lag > 2:
                    add(
                        "history_regulator_log_stale",
                        "warn",
                        f"调节器案例台账最后一条为 {last_day}，已 {lag} 天无更新",
                    )

    state = _load_json(runtime / "event_veto_state.json")
    regulator_comp = (state.get("components") or {}).get("history_regulator") or {}
    if bool(regulator_comp.get("enabled")) and not regulator_rows:
        add(
            "history_regulator_no_data",
            "warn",
            "调节器已在 VetoState 标记启用，但案例台账无任何数据",
        )

    health = {
        "schema_version": SCHEMA_VERSION,
        "as_of": moment.astimezone(timezone.utc).isoformat(),
        "ok": not anomalies,
        "nodes": nodes,
        "counts": {
            "cases": len(cases),
            "matured_cases": len(matured_cases),
            "history_rows": len(history_rows),
            "history_events": len(history_events),
            "history_regulator_rows": len(regulator_rows),
            "history_regulator_degraded": sum(
                1 for row in regulator_rows if bool(row.get("degraded"))
            ),
            "history_regulator_failopen": sum(
                1 for row in regulator_rows if str(row.get("reason") or "") == "analog_none"
            ),
            "archived_days": len(archive_days),
            "audit_days": len(audit_day_list),
            "latest_projected": int(latest_counts.get("projected") or 0),
        },
        "anomalies": anomalies,
    }

    target = Path(out_path) if out_path else runtime / "event_cycle_health.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(health, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    health["path"] = str(target)
    return health


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 事件周期关键节点健康快照")
    parser.add_argument("--runtime", default=str(DEFAULT_RUNTIME))
    parser.add_argument("--as-of", default="")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    as_of = datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of else None
    health = build(
        runtime_dir=args.runtime,
        as_of=as_of,
        out_path=args.out or None,
    )
    print(
        json.dumps(
            {
                "ok": health["ok"],
                "nodes": len(health["nodes"]),
                "anomalies": [row["code"] for row in health["anomalies"]],
                "path": health["path"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
