#!/usr/bin/env python3
"""融合门禁每日复盘：本地 Markdown/JSON 归档 + 可选飞书推送。

只读 29 runtime 产物，不写生产表。推送失败只降级为「未推送」，不阻塞归档。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_REPO = BASE_DIR.parent
DEFAULT_OUT_DIR = BASE_DIR / "logs" / "fusion-daily-review"
DEFAULT_CONFIG = BASE_DIR / "config/daily_insight.json"
_DISABLED = ("0", "off", "false", "no")


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return [row for row in rows if isinstance(row, dict)]


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _runtime(repo: Path) -> Path:
    return repo / "29-事件驱动策略系统" / "runtime"


def _blocked_side(direction: str) -> str | None:
    if direction == "long":
        return "short"
    if direction == "short":
        return "long"
    return None


def collect(repo: Path, report_date: str) -> dict[str, Any]:
    runtime = _runtime(repo)
    audits = [
        row
        for row in _load_jsonl(runtime / "event_fusion_gate_audit.jsonl")
        if str(row.get("as_of") or "").startswith(report_date)
    ]
    cases = _load_jsonl(runtime / "event_cases.jsonl")
    calibration = _load_json(runtime / "event_fusion_gate_calibration.json")

    reason_counts: Counter[str] = Counter()
    side_counts: Counter[str] = Counter()
    signals = 0
    projected = 0
    targets: list[dict[str, Any]] = []
    for row in audits:
        counts = row.get("counts") if isinstance(row.get("counts"), dict) else {}
        signals += int(counts.get("signals") or 0)
        projected += int(counts.get("projected") or 0)
        for rejection in row.get("rejections") or []:
            if isinstance(rejection, dict) and rejection.get("reason"):
                reason_counts[str(rejection["reason"])] += 1
        for target in row.get("targets") or []:
            if isinstance(target, dict):
                targets.append(target)
                if target.get("direction"):
                    side_counts[str(target["direction"])] += 1

    phase_decisions: dict[str, Counter[str]] = {}
    layer_reasons: Counter[str] = Counter()
    pm_degraded = 0
    semantic_fail = 0
    for row in audits:
        layers = row.get("layers") if isinstance(row.get("layers"), dict) else {}
        for decision in layers.get("decisions") or []:
            if not isinstance(decision, dict):
                continue
            phase = str(decision.get("phase") or "unknown")
            phase_decisions.setdefault(phase, Counter())[str(decision.get("decision"))] += 1
            quality = decision.get("quality") if isinstance(decision.get("quality"), dict) else {}
            if quality.get("grade") == "degraded":
                pm_degraded += 1
            if decision.get("semantic_check") == "fail":
                semantic_fail += 1
        for reason in (layers.get("rejected") or {}).values():
            if reason:
                layer_reasons[str(reason)] += 1

    promotion = _load_json(runtime / "event_fusion_promotion_verdict.json")

    car_by_case = {}
    for case in cases:
        outcome = case.get("outcome") if isinstance(case.get("outcome"), dict) else {}
        car = _number(outcome.get("car_20d"))
        if car is None:
            continue
        prediction = case.get("prediction") if isinstance(case.get("prediction"), dict) else {}
        for key in (prediction.get("forecast_id"), case.get("case_id")):
            if key:
                car_by_case[str(key)] = car

    post_hoc = []
    for target in targets:
        forecast_id = str(target.get("forecast_id") or "")
        car = car_by_case.get(forecast_id)
        blocked = _blocked_side(str(target.get("direction") or ""))
        if car is None or blocked is None:
            continue
        profitable = (car > 0) if blocked == "long" else (car < 0)
        post_hoc.append(
            {
                "forecast_id": forecast_id,
                "direction": target.get("direction"),
                "strength": target.get("strength"),
                "blocked_side": blocked,
                "car_20d": car,
                "blocked_side_profitable": profitable,
            }
        )

    scored = calibration.get("scores") if isinstance(calibration.get("scores"), dict) else {}

    health = _load_json(runtime / "event_cycle_health.json")
    consistency = _load_json(runtime / "event_fusion_consistency.json")
    history_rows: list[dict[str, Any]] = []
    history_dir = runtime / "event_history"
    if history_dir.is_dir():
        for path in sorted(history_dir.glob("*.jsonl")):
            history_rows.extend(_load_jsonl(path))
    latest_history: dict[str, dict[str, Any]] = {}
    for row in history_rows:
        event_id = str(row.get("event_id") or "")
        if not event_id:
            continue
        previous = latest_history.get(event_id)
        if previous is None or str(row.get("as_of_date") or "") >= str(
            previous.get("as_of_date") or ""
        ):
            latest_history[event_id] = row
    matured_history = sum(1 for row in latest_history.values() if row.get("status") == "matured")

    buckets: Counter[str] = Counter()
    combos = set()
    matured_combos = set()
    matured_cases = 0
    new_cases = 0
    for case in cases:
        bucket = str(case.get("bucket") or "")
        buckets[bucket] += 1
        combo = f"{case.get('event_type')}::{bucket}"
        combos.add(combo)
        if (case.get("outcome") or {}).get("label"):
            matured_cases += 1
            matured_combos.add(combo)
        if str(case.get("release_at") or "")[:10] == report_date:
            new_cases += 1

    return {
        "availability": "ok" if audits else "none",
        "report_date": report_date,
        "runs": len(audits),
        "signals": signals,
        "projected": projected,
        "rejected": sum(reason_counts.values()),
        "rejection_reasons": dict(sorted(reason_counts.items())),
        "blocked_sides": dict(sorted(side_counts.items())),
        "post_hoc": post_hoc,
        "phase_decisions": {
            phase: dict(counter) for phase, counter in sorted(phase_decisions.items())
        },
        "layer_reasons": dict(sorted(layer_reasons.items())),
        "quality": {"pm_degraded": pm_degraded, "semantic_fail": semantic_fail},
        "promotion": {
            "verdict": promotion.get("verdict"),
            "reasons": promotion.get("reasons") or [],
            "phases": promotion.get("phases") or {},
        },
        "calibration": {
            "mode": calibration.get("mode"),
            "n": calibration.get("n"),
            "coverage": calibration.get("coverage"),
            "scored": len(scored),
        },
        "health": {
            "ok": health.get("ok"),
            "as_of": health.get("as_of"),
            "nodes": health.get("nodes") or [],
            "anomalies": health.get("anomalies") or [],
        },
        "consistency": {
            "conflict": consistency.get("conflict"),
            "summary": consistency.get("summary") or {},
            "fomc_window": consistency.get("fomc_window") or {},
            "buckets": consistency.get("buckets") or [],
        },
        "history": {
            "rows": len(history_rows),
            "events": len(latest_history),
            "matured": matured_history,
            "pending": len(latest_history) - matured_history,
            "new_today": sum(
                1 for row in history_rows if str(row.get("as_of_date") or "") == report_date
            ),
            "months": sorted(
                {
                    str(row.get("as_of_date") or "")[:7]
                    for row in history_rows
                    if row.get("as_of_date")
                }
            ),
        },
        "case_cycle": {
            "cases": len(cases),
            "matured": matured_cases,
            "new_today": new_cases,
            "buckets": dict(sorted(buckets.items())),
            "gaps": sorted(combos - matured_combos),
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# 融合门禁每日复盘 {report['report_date']}",
        "",
        f"- 可用性：{report['availability']}",
        f"- 运行次数：{report['runs']}",
        f"- 信号数：{report['signals']}｜投影数：{report['projected']}｜拒绝数：{report['rejected']}",
    ]
    calibration = report.get("calibration") or {}
    lines.append(
        f"- 校准：mode={calibration.get('mode')} n={calibration.get('n')} "
        f"coverage={calibration.get('coverage')} scored={calibration.get('scored')}"
    )
    anomalies_top = (report.get("health") or {}).get("anomalies") or []
    if anomalies_top:
        codes = " / ".join(str(item.get("code")) for item in anomalies_top[:6])
        lines.append(f"- 异常摘要（{len(anomalies_top)}）：{codes}")
    lines += ["", "## 分段归因", ""]
    phases = report.get("phase_decisions") or {}
    if phases:
        for phase, counts in phases.items():
            detail = " / ".join(f"{name}={value}" for name, value in counts.items())
            lines.append(f"- {phase}: {detail}")
    else:
        lines.append("- 无分层判定记录")
    quality = report.get("quality") or {}
    lines.append(
        f"- PM 降级：{quality.get('pm_degraded', 0)}，语义不符：{quality.get('semantic_fail', 0)}"
    )
    layer_reasons = report.get("layer_reasons") or {}
    if layer_reasons:
        lines.append("- 分层放行原因：" + "；".join(f"{k}={v}" for k, v in layer_reasons.items()))

    promotion = report.get("promotion") or {}
    lines += ["", "## 准入进度", ""]
    lines.append(f"- 结论：{promotion.get('verdict') or '未生成'}")
    for reason in promotion.get("reasons") or []:
        lines.append(f"- 阻塞：{reason}")
    for phase, block in (promotion.get("phases") or {}).items():
        metric = (block or {}).get("metric") or {}
        lines.append(
            f"- {phase}: n={block.get('n')} mean={metric.get('mean')} ci_low={metric.get('ci_low')}"
        )

    lines += ["", "## 节点健康", ""]
    health = report.get("health") or {}
    nodes = health.get("nodes") or []
    if nodes:
        lines.append(f"- 总体：{'ok' if health.get('ok') else 'degraded'}")
        for node in nodes:
            lines.append(
                f"- {node.get('name')}: {node.get('status')} (exit={node.get('exit_code')})"
            )
    else:
        lines.append("- 无健康快照")
    for anomaly in health.get("anomalies") or []:
        lines.append(f"- [{anomaly.get('code')}] {anomaly.get('detail')}")

    lines += ["", "## 旧新一致性", ""]
    consistency = report.get("consistency") or {}
    summary = consistency.get("summary") or {}
    lines.append(
        f"- 冲突：{'是' if consistency.get('conflict') else '否'}"
        f"｜桶={summary.get('buckets', 0)}｜一致={summary.get('consistent', 0)}"
        f"｜仅旧={summary.get('old_only', 0)}｜仅新={summary.get('fusion_only', 0)}"
    )
    window = consistency.get("fomc_window") or {}
    if window.get("active"):
        lines.append(f"- 议息窗口：{str(window.get('release_at'))[:10]}（{window.get('days')} 天）")
    for row in (consistency.get("buckets") or [])[:8]:
        lines.append(
            f"- {row.get('bucket')}: old={'/'.join(row.get('old_blocked') or []) or '无'}"
            f" fusion={row.get('fusion_signal') or '无'}"
            f" target={row.get('fusion_target') or '无'} → {row.get('verdict')}"
        )

    lines += ["", "## 事件历史", ""]
    history = report.get("history") or {}
    months = history.get("months") or []
    span = months[0] if len(months) == 1 else (f"{months[0]}~{months[-1]}" if months else "无")
    lines.append(
        f"- 台账行={history.get('rows')}｜事件={history.get('events')}｜已成熟={history.get('matured')}"
        f"｜待成熟={history.get('pending')}｜今日新增={history.get('new_today')}"
        f"｜月份={len(months)}（{span}）"
    )

    lines += ["", "## 案例库循环", ""]
    cycle = report.get("case_cycle") or {}
    lines.append(
        f"- 案例={cycle.get('cases')}｜已成熟={cycle.get('matured')}｜今日新增={cycle.get('new_today')}"
        f"｜覆盖桶={len(cycle.get('buckets') or {})}"
    )
    gaps = cycle.get("gaps") or []
    lines.append(f"- 覆盖缺口：{len(gaps)} 个" + (f"（{', '.join(gaps[:5])}）" if gaps else ""))

    lines += ["", "## 拒绝原因", ""]
    reasons = report.get("rejection_reasons") or {}
    if reasons:
        lines += [f"- {name}: {count}" for name, count in reasons.items()]
    else:
        lines.append("- 无")
    lines += ["", "## 拦截方向", ""]
    sides = report.get("blocked_sides") or {}
    if sides:
        lines += [f"- {name}: {count}" for name, count in sides.items()]
    else:
        lines.append("- 无")
    lines += ["", "## 事后表现（car_20d）", ""]
    post_hoc = report.get("post_hoc") or []
    if post_hoc:
        for row in post_hoc:
            lines.append(
                f"- {row['forecast_id']}: 信号={row['direction']} 拦截侧={row['blocked_side']} "
                f"car_20d={row['car_20d']} 被拦方向本可获利={row['blocked_side_profitable']}"
            )
    else:
        lines.append("- 无可对齐的成熟结果")
    lines += ["", "## 异常", ""]
    anomalies = []
    if report["availability"] == "none":
        anomalies.append("当日无融合门禁运行记录")
    if calibration.get("n") in (None, 0):
        anomalies.append("校准样本缺失")
    if calibration.get("coverage") is not None and float(calibration["coverage"]) < 0.6:
        anomalies.append(f"校准覆盖率偏低：{calibration['coverage']}")
    lines += [f"- {item}" for item in anomalies] if anomalies else ["- 无"]
    return "\n".join(lines) + "\n"


def _push(text: str) -> tuple[bool, str]:
    """复用 15 日报的飞书通道；未配置/失败都返回 False，不抛异常。"""
    if str(os.getenv("FUSION_REVIEW_PUSH", "1")).lower() in _DISABLED:
        return False, "push_disabled"
    config = _load_json(DEFAULT_CONFIG)
    if not config.get("push", {}).get("enabled"):
        return False, "push_not_configured"
    try:
        spec = importlib.util.spec_from_file_location(
            "_daily_insight_push", BASE_DIR / "scripts" / "daily_insight.py"
        )
        if spec is None or spec.loader is None:
            return False, "daily_insight_unavailable"
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.push_report(config, text)
    except Exception as exc:  # noqa: BLE001 - 推送失败不影响归档
        return False, f"{type(exc).__name__}: {exc}"


def build(
    *,
    repo: str | Path = DEFAULT_REPO,
    report_date: str,
    out_dir: str | Path = DEFAULT_OUT_DIR,
    push: bool = False,
) -> dict[str, Any]:
    report = collect(Path(repo), report_date)
    markdown = render_markdown(report)
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    md_path = target_dir / f"{report_date}.md"
    json_path = target_dir / f"{report_date}.json"
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    pushed, push_detail = (False, "not_requested")
    if push:
        try:
            pushed, push_detail = _push(markdown[:3000])
        except Exception as exc:  # noqa: BLE001
            pushed, push_detail = False, f"{type(exc).__name__}: {exc}"
    return {
        "report_date": report_date,
        "availability": report["availability"],
        "runs": report["runs"],
        "md": str(md_path),
        "json": str(json_path),
        "written": True,
        "pushed": bool(pushed),
        "push_detail": push_detail,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="融合门禁每日复盘报告")
    parser.add_argument(
        "--repo-root", default=os.environ.get("DREAMBUDDY_REPO_ROOT", str(DEFAULT_REPO))
    )
    parser.add_argument("--date", required=True, help="报告日期 YYYY-MM-DD")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--push", action="store_true", help="推送飞书（未配置则跳过）")
    args = parser.parse_args(argv)
    try:
        result = build(
            repo=args.repo_root, report_date=args.date, out_dir=args.out_dir, push=args.push
        )
    except OSError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
