#!/usr/bin/env python3
"""P0：29-event 与 11-event-arbitrage 的只读覆盖对照（SPEC-20261202 §P0）。

输入（只读，不改任何生产状态）：
    * 42 ``runtime/bus_state.json``（两源信号共处同一总线）；
    * 42 ``runtime/metrics.json``（可选，记录 source_counts）；
    * 29 ``runtime/event_veto_state.json``（bus 缺 29 时回退取标的）。

输出：追加一行 JSONL 到 ``50-NN主矛盾评估器/runtime/event_source_compare.jsonl``（可 --out 覆盖）。

只做度量，不做判定：覆盖率/方向一致率/presence/标的数 + 门禁是否达标。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

_REPO_ROOT = Path(__file__).resolve().parents[2]
_50_ROOT = Path(__file__).resolve().parents[1]
if str(_50_ROOT) not in sys.path:
    sys.path.insert(0, str(_50_ROOT))

from adapters.bus_reader import gate_event_signal  # noqa: E402
from core.mappings import normalize_source  # noqa: E402

SOURCE_11EA = "11-event-arbitrage"
SOURCE_29 = "29-event"

DEFAULT_BUS_PATH = _REPO_ROOT / "42-神经网络交易协调层" / "runtime" / "bus_state.json"
DEFAULT_METRICS_PATH = _REPO_ROOT / "42-神经网络交易协调层" / "runtime" / "metrics.json"
DEFAULT_VETO_PATH = _REPO_ROOT / "29-事件驱动策略系统" / "runtime" / "event_veto_state.json"
DEFAULT_OUT_PATH = _50_ROOT / "runtime" / "event_source_compare.jsonl"

# SPEC §P0 门禁（20 个交易日滚动；本脚本只输出单次快照指标）。
GATES = {
    "coverage_weighted": 0.90,
    "direction_agreement": 0.70,
    "presence": 0.80,
    "symbol_count": 10,
}

_DIR_SIGN = {"long": 1, "short": -1}


def _load_json(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _bus_symbols(bus_state: Mapping[str, Any], source: str) -> dict[str, dict]:
    """从总线抽某源的有效标的：``{symbol: {direction, confidence}}``（同标的取更强者）。"""
    chosen: dict[str, dict] = {}
    for signal in bus_state.get("signals") or []:
        if not isinstance(signal, dict):
            continue
        if normalize_source(signal.get("source")) != source:
            continue
        symbol = str(signal.get("symbol") or "").strip()
        direction = str(signal.get("direction") or "").strip().lower()
        if not symbol or direction not in _DIR_SIGN:
            continue
        confidence = max(0.0, min(1.0, _as_float(signal.get("confidence"))))
        previous = chosen.get(symbol)
        if previous is None or confidence > previous["confidence"]:
            chosen[symbol] = {"direction": direction, "confidence": confidence}
    return chosen


def _veto_symbols(veto_state: Mapping[str, Any]) -> dict[str, dict]:
    """从 VetoState 展开有效标的（symbol > sector > class，先到先得）。"""
    chosen: dict[str, dict] = {}

    def _add(symbol: str, row: Mapping[str, Any]) -> None:
        symbol = str(symbol or "").strip()
        direction = str(row.get("direction") or "").strip().lower()
        if not symbol or direction not in _DIR_SIGN or symbol in chosen:
            return
        strength = max(0.0, min(1.0, _as_float(row.get("strength"))))
        if strength <= 0:
            return
        chosen[symbol] = {"direction": direction, "confidence": strength}

    for target in veto_state.get("symbol_targets") or []:
        if isinstance(target, dict):
            _add(target.get("symbol"), target)
    for target in veto_state.get("sector_targets") or []:
        if isinstance(target, dict):
            for symbol in target.get("symbols") or []:
                _add(symbol, target)
    for target in veto_state.get("targets") or []:
        if isinstance(target, dict):
            for symbol in target.get("symbols") or []:
                _add(symbol, target)
    return chosen


def compare(
    bus_state: Mapping[str, Any] | None,
    veto_state: Mapping[str, Any] | None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """纯函数：返回单次对照快照（无 IO）。"""
    bus = bus_state if isinstance(bus_state, Mapping) else {}
    veto = veto_state if isinstance(veto_state, Mapping) else {}
    moment = now or datetime.now(timezone.utc)

    symbols_11ea = _bus_symbols(bus, SOURCE_11EA)
    symbols_29_bus = _bus_symbols(bus, SOURCE_29)
    if symbols_29_bus:
        symbols_29 = symbols_29_bus
        origin = "bus"
    else:
        symbols_29 = _veto_symbols(veto)
        origin = "veto_state" if symbols_29 else "none"

    overlap = sorted(set(symbols_11ea) & set(symbols_29))
    total_11ea = sum(item["confidence"] for item in symbols_11ea.values())
    covered_11ea = sum(symbols_29[symbol]["confidence"] for symbol in overlap)
    coverage = covered_11ea / total_11ea if total_11ea > 0 else 0.0

    agree = sum(
        1
        for symbol in overlap
        if _DIR_SIGN[symbols_11ea[symbol]["direction"]]
        == _DIR_SIGN[symbols_29[symbol]["direction"]]
    )
    direction_agreement: float | None = round(agree / len(overlap), 4) if overlap else None

    presence = len(overlap) / len(symbols_11ea) if symbols_11ea else 0.0
    symbol_count = len(set(symbols_11ea) | set(symbols_29))

    gates = {
        "coverage": coverage >= GATES["coverage_weighted"],
        "direction": direction_agreement is not None
        and direction_agreement >= GATES["direction_agreement"],
        "presence": presence >= GATES["presence"],
        "symbol_count": symbol_count >= GATES["symbol_count"],
    }
    gates["all"] = all(value for key, value in gates.items() if key != "all")

    return {
        "ts": moment.isoformat(),
        "bus_generated_at": bus.get("generated_at"),
        "veto_updated_at": veto.get("updated_at"),
        "source_29_origin": origin,
        "symbols_11ea": sorted(symbols_11ea),
        "symbols_29": sorted(symbols_29),
        "overlap": overlap,
        "coverage_weighted": round(coverage, 4),
        "direction_agreement": direction_agreement,
        "presence": round(presence, 4),
        "symbol_count": symbol_count,
        # 聚合用原始计数（auto_switch 跨记录累计，避免对均值再均值）。
        "weight_11ea_total": round(total_11ea, 6),
        "weight_29_covered": round(covered_11ea, 6),
        "direction_agree_count": agree,
        "direction_overlap_count": len(overlap),
        "presence_overlap_count": len(overlap),
        "presence_11ea_count": len(symbols_11ea),
        "schema": _schema_stats(bus, moment),
        "gates": gates,
        "gate_thresholds": GATES,
    }


def _schema_stats(bus: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """P1：对总线上的 29-event 信号跑 50 准入校验，累积 schema 指标。"""
    samples = admitted = would_reverse = direction_mismatch = 0
    reasons: dict[str, int] = {}
    for signal in bus.get("signals") or []:
        if not isinstance(signal, dict):
            continue
        if normalize_source(signal.get("source")) != SOURCE_29:
            continue
        gate = gate_event_signal(signal, now=now)
        samples += 1
        if gate.get("admitted"):
            admitted += 1
        reason = str(gate.get("reason") or "unknown")
        reasons[reason] = reasons.get(reason, 0) + 1
        if reason == "would_reverse":
            would_reverse += 1
        if reason == "direction_mismatch":
            direction_mismatch += 1
    return {
        "samples": samples,
        "admitted": admitted,
        "admission_rate": round(admitted / samples, 4) if samples else 0.0,
        "would_reverse": would_reverse,
        "direction_mismatch": direction_mismatch,
        "reasons": reasons,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P0：29 vs 11EA 覆盖对照（只读）")
    parser.add_argument("--bus", default=str(DEFAULT_BUS_PATH), help="42 bus_state.json 路径")
    parser.add_argument("--metrics", default=str(DEFAULT_METRICS_PATH), help="42 metrics.json 路径")
    parser.add_argument(
        "--veto", default=str(DEFAULT_VETO_PATH), help="29 event_veto_state.json 路径"
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT_PATH), help="输出 JSONL 路径")
    parser.add_argument("--print-only", action="store_true", help="只打印，不落盘")
    args = parser.parse_args(argv)

    bus_state = _load_json(Path(args.bus))
    veto_state = _load_json(Path(args.veto))
    metrics = _load_json(Path(args.metrics))

    record = compare(bus_state, veto_state)
    if metrics.get("source_counts"):
        record["metrics_source_counts"] = metrics["source_counts"]

    if not args.print_only:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
