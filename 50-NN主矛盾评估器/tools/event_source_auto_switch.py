#!/usr/bin/env python3
"""event_source_auto_switch — P0/P1 门禁达标后自动原子切换事件源（SPEC-20261202 §P2+P3）。

原理：
    42 与 50 共用同一开关文件 ``29/runtime/event_source_switch.json``：
        * 42 ``run_bus`` 见到 ``event29`` → 白名单剔除 ``11-event-arbitrage``（停发）；
        * 50 ``mappings`` 见到 ``event29`` → ``29-event`` 变 external 并接管 0.15 目标权重。
    因为两端读同一文件，切换是"开关级原子"，不存在先停 42 或先改 50 的中间态。

判定（默认 20 个交易日滚动窗口）：
    P0：覆盖率 ≥0.90 / 方向一致率 ≥0.70 / presence ≥0.80 / 覆盖标的 ≥10；
    P1：schema 样本 ≥50 / 准入率 ≥99% / would_reverse=0 / direction_mismatch=0。

行为：
    * 达标且当前 legacy → 原子写开关（mode=event29），42/50 下一轮自动生效；
    * 未达标 → 不动；
    * 已 event29 但指标回落 → 默认**不自动回滚**（防抖动），仅标记 would_rollback；
    * ``--rollback`` 人工一键回 legacy；``EVENT_AUTO_SWITCH_DISABLE=1`` 全局禁用写。

用法：
    python3 tools/event_source_auto_switch.py             # 判定，达标即切
    python3 tools/event_source_auto_switch.py --dry-run   # 只判定不写
    python3 tools/event_source_auto_switch.py --snapshot   # 先跑一次 compare 再判定
    python3 tools/event_source_auto_switch.py --rollback   # 回滚到 legacy
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

_REPO_ROOT = Path(__file__).resolve().parents[2]
_50_ROOT = Path(__file__).resolve().parents[1]

SWITCH_PATH = _REPO_ROOT / "29-事件驱动策略系统" / "runtime" / "event_source_switch.json"
DEFAULT_COMPARE_PATH = _50_ROOT / "runtime" / "event_source_compare.jsonl"
DEFAULT_AUDIT_PATH = _50_ROOT / "runtime" / "event_source_switch_audit.jsonl"
DEFAULT_STATUS_PATH = _50_ROOT / "runtime" / "event_source_switch_status.json"

VALID_MODES = ("legacy", "event29")
DISABLED_VALUES = ("1", "true", "on", "yes")

THRESHOLDS: dict[str, float] = {
    "min_trading_days": 20,
    "min_coverage": 0.90,
    "min_direction": 0.70,
    "min_presence": 0.80,
    "min_symbols": 10,
    "min_samples": 50,
    "min_admission": 0.99,
    "max_would_reverse": 0,
    "max_direction_mismatch": 0,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def load_records(path: str | Path | None = None) -> list[dict]:
    """读 JSONL 快照；坏行跳过（fail-open）。"""
    target = Path(path) if path else DEFAULT_COMPARE_PATH
    records: list[dict] = []
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError:
        return records
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            records.append(item)
    return records


def _window_dates(records: list[dict], moment: datetime, days: int) -> set[str]:
    dates = {
        parsed.date().isoformat()
        for parsed in (_parse_ts(record.get("ts")) for record in records)
        if parsed is not None and parsed <= moment and parsed.weekday() < 5
    }
    return set(sorted(dates, reverse=True)[: max(0, int(days))])


def evaluate(
    records: list[dict],
    *,
    now: datetime | None = None,
    thresholds: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """聚合 20 个交易日窗口内的 P0/P1 指标并给出是否达标（纯函数）。"""
    moment = now or _now()
    limits = {**THRESHOLDS, **dict(thresholds or {})}
    dates = _window_dates(records, moment, int(limits["min_trading_days"]))
    window = [
        record
        for record in records
        if (parsed := _parse_ts(record.get("ts"))) is not None
        and parsed.date().isoformat() in dates
    ]

    total_11ea = sum(_as_float(record.get("weight_11ea_total")) for record in window)
    covered = sum(_as_float(record.get("weight_29_covered")) for record in window)
    coverage = covered / total_11ea if total_11ea > 0 else 0.0

    agree = sum(_as_int(record.get("direction_agree_count")) for record in window)
    overlap = sum(_as_int(record.get("direction_overlap_count")) for record in window)
    direction = agree / overlap if overlap > 0 else None

    presence_num = sum(_as_int(record.get("presence_overlap_count")) for record in window)
    presence_den = sum(_as_int(record.get("presence_11ea_count")) for record in window)
    presence = presence_num / presence_den if presence_den > 0 else 0.0

    symbols: set[str] = set()
    for record in window:
        for key in ("symbols_11ea", "symbols_29"):
            symbols.update(str(symbol) for symbol in record.get(key) or [])

    samples = sum(_as_int((record.get("schema") or {}).get("samples")) for record in window)
    admitted = sum(_as_int((record.get("schema") or {}).get("admitted")) for record in window)
    would_reverse = sum(
        _as_int((record.get("schema") or {}).get("would_reverse")) for record in window
    )
    direction_mismatch = sum(
        _as_int((record.get("schema") or {}).get("direction_mismatch")) for record in window
    )
    admission = admitted / samples if samples > 0 else 0.0

    gates = {
        "trading_days": len(dates) >= int(limits["min_trading_days"]),
        "coverage": coverage >= float(limits["min_coverage"]),
        "direction": direction is not None and direction >= float(limits["min_direction"]),
        "presence": presence >= float(limits["min_presence"]),
        "symbol_count": len(symbols) >= int(limits["min_symbols"]),
        "samples": samples >= int(limits["min_samples"]),
        "admission": samples > 0 and admission >= float(limits["min_admission"]),
        "would_reverse": would_reverse <= int(limits["max_would_reverse"]),
        "direction_mismatch": direction_mismatch <= int(limits["max_direction_mismatch"]),
    }
    return {
        "ts": moment.isoformat(),
        "window_records": len(window),
        "trading_days": len(dates),
        "coverage": round(coverage, 4),
        "direction": round(direction, 4) if direction is not None else None,
        "presence": round(presence, 4),
        "symbol_count": len(symbols),
        "p1": {
            "samples": samples,
            "admitted": admitted,
            "admission_rate": round(admission, 4),
            "would_reverse": would_reverse,
            "direction_mismatch": direction_mismatch,
        },
        "gates": gates,
        "eligible": all(gates.values()),
        "thresholds": limits,
    }


def read_switch(path: str | Path | None = None) -> dict:
    target = Path(path) if path else SWITCH_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def current_mode(path: str | Path | None = None) -> str:
    env = str(os.environ.get("EVENT_SOURCE_MODE") or "").strip().lower()
    if env in VALID_MODES:
        return env
    mode = str(read_switch(path).get("mode") or "").strip().lower()
    return mode if mode in VALID_MODES else "legacy"


def write_switch(
    mode: str,
    evidence: Mapping[str, Any],
    *,
    reason: str,
    switch_path: str | Path | None = None,
    audit_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict:
    """原子写开关文件并追加审计行。"""
    if mode not in VALID_MODES:
        raise ValueError(f"invalid mode: {mode}")
    moment = now or _now()
    target = Path(switch_path) if switch_path else SWITCH_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "mode": mode,
        "auto": True,
        "switched_at": moment.isoformat(),
        "reason": reason,
        "evidence": dict(evidence),
    }
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)

    audit = Path(audit_path) if audit_path else DEFAULT_AUDIT_PATH
    try:
        audit.parent.mkdir(parents=True, exist_ok=True)
        with audit.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return payload


def write_status(
    result: Mapping[str, Any],
    *,
    status_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict:
    """原子写最近一次判定状态，供 15 exporter 导出指标（不写审计）。"""
    moment = now or _now()
    target = Path(status_path) if status_path else DEFAULT_STATUS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {**dict(result), "ts": moment.isoformat()}
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return payload


def decide(
    records: list[dict],
    *,
    now: datetime | None = None,
    thresholds: Mapping[str, float] | None = None,
    mode: str = "legacy",
) -> dict:
    """返回判定结果与建议动作：switch / hold / no_op。"""
    result = evaluate(records, now=now, thresholds=thresholds)
    if result["eligible"] and mode != "event29":
        action = "switch"
    elif not result["eligible"] and mode == "event29":
        action = "hold"  # 已切换但指标回落：默认不自动回滚，需人工确认
    else:
        action = "no_op"
    return {**result, "current_mode": mode, "action": action, "would_rollback": action == "hold"}


def _disabled() -> bool:
    return str(os.environ.get("EVENT_AUTO_SWITCH_DISABLE", "")).strip().lower() in DISABLED_VALUES


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="事件源自动切换（P0/P1 门禁达标后）")
    parser.add_argument("--compare-path", default=str(DEFAULT_COMPARE_PATH))
    parser.add_argument("--switch-path", default=str(SWITCH_PATH))
    parser.add_argument("--audit-path", default=str(DEFAULT_AUDIT_PATH))
    parser.add_argument("--status-path", default=str(DEFAULT_STATUS_PATH))
    parser.add_argument("--now", default=None, help="ISO 时间（可复现判定）")
    parser.add_argument("--dry-run", action="store_true", help="只判定不写")
    parser.add_argument("--rollback", action="store_true", help="强制回滚到 legacy")
    parser.add_argument("--snapshot", action="store_true", help="判定前先跑一次覆盖对照")
    for key in THRESHOLDS:
        parser.add_argument(f"--{key.replace('_', '-')}", type=float, default=None)
    args = parser.parse_args(argv)

    moment = _parse_ts(args.now) or _now()

    if args.snapshot:
        try:
            from tools.compare_event_sources import main as compare_main

            compare_main([])
        except Exception as exc:  # noqa: BLE001 — 快照失败不阻断判定
            print(json.dumps({"snapshot_error": str(exc)}, ensure_ascii=False))

    overrides = {key: getattr(args, key) for key in THRESHOLDS if getattr(args, key) is not None}
    mode = current_mode(args.switch_path)

    if args.rollback:
        payload = write_switch(
            "legacy",
            {"manual": True, "previous_mode": mode},
            reason="manual_rollback",
            switch_path=args.switch_path,
            audit_path=args.audit_path,
            now=moment,
        )
        write_status(
            {
                "action": "rolled_back",
                "eligible": False,
                "would_rollback": False,
                "current_mode": "legacy",
            },
            status_path=args.status_path,
            now=moment,
        )
        print(
            json.dumps({"action": "rolled_back", "switch": payload}, ensure_ascii=False, indent=2)
        )
        return 0

    records = load_records(args.compare_path)
    result = decide(records, now=moment, thresholds=overrides, mode=mode)

    if args.dry_run or _disabled():
        result["action"] = "dry_run" if args.dry_run else "disabled"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if result["action"] == "switch":
        payload = write_switch(
            "event29",
            result,
            reason="p0_p1_thresholds_met",
            switch_path=args.switch_path,
            audit_path=args.audit_path,
            now=moment,
        )
        result["switch"] = payload
    write_status(result, status_path=args.status_path, now=moment)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
