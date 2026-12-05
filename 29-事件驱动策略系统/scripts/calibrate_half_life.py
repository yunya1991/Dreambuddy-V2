#!/usr/bin/env python3
"""calibrate_half_life — 用平仓留痕标定新闻半衰期（SPEC-29 P2 / G-12）。

输入：``runtime/event_gate_closes.jsonl``（22 EventVetoCloseExecutor 落盘）。
每条可用样本需含：
    veto_strength  门禁强度（0..1）
    elapsed_h      事件距平仓的小时数（可选，缺省 0）
    would_be_pnl   事后回填的平仓收益（>0 视为方向正确）

标定：网格搜索 half_life_h，最小化 Brier：
    p = clip(veto_strength × 0.5 ** (elapsed_h / half_life_h), 0, 1)
    y = 1 if would_be_pnl > 0 else 0
样本不足（< min_n）直接报错，不伪造数据。

用法：
    python scripts/calibrate_half_life.py \
        --closes runtime/event_gate_closes.jsonl \
        --out runtime/half_life_calibration.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_CLOSES = BASE_DIR / "runtime" / "event_gate_closes.jsonl"
DEFAULT_OUT = BASE_DIR / "runtime" / "half_life_calibration.json"
DEFAULT_GRID: tuple[float, ...] = (6.0, 12.0, 24.0, 48.0, 72.0, 120.0, 240.0)
DEFAULT_MIN_N = 30


def load_closes(path: str | Path) -> list[dict]:
    """读取 JSONL；空行/坏行跳过。"""
    rows: list[dict] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                payload = json.loads(text)
            except ValueError:
                continue
            if isinstance(payload, Mapping):
                rows.append(dict(payload))
    return rows


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _valid_rows(rows: Iterable[Mapping[str, Any]]) -> list[tuple[float, float, float]]:
    """→ [(strength, elapsed_h, pnl)]；缺关键字段的行跳过。"""
    out: list[tuple[float, float, float]] = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        strength = _to_float(row.get("veto_strength"))
        pnl = _to_float(row.get("would_be_pnl"))
        if strength is None or pnl is None:
            continue
        elapsed = _to_float(row.get("elapsed_h")) or 0.0
        out.append((max(0.0, min(1.0, strength)), max(0.0, elapsed), pnl))
    return out


def _brier(valid: Sequence[tuple[float, float, float]], half_life_h: float) -> float | None:
    if half_life_h <= 0 or not valid:
        return None
    total = 0.0
    for strength, elapsed, pnl in valid:
        probability = max(0.0, min(1.0, strength * (0.5 ** (elapsed / half_life_h))))
        outcome = 1.0 if pnl > 0 else 0.0
        total += (probability - outcome) ** 2
    return round(total / len(valid), 8)


def brier_for(rows: Iterable[Mapping[str, Any]], half_life_h: float) -> float | None:
    """给定半衰期计算 Brier；无有效样本 → None。"""
    return _brier(_valid_rows(rows), half_life_h)


def calibrate(
    rows: Iterable[Mapping[str, Any]],
    *,
    grid: Sequence[float] = DEFAULT_GRID,
    min_n: int = DEFAULT_MIN_N,
    source: str | None = None,
) -> dict:
    """网格标定；样本不足抛 ValueError（不伪造）。

    ``source``：``live`` 才可用于替换先验/准入；``shadow`` 仅作参考。
    ``None`` 时按行内 ``shadow`` 标记推断（任一 shadow=True → shadow）。
    """
    materialized = list(rows or [])
    valid = _valid_rows(materialized)
    if len(valid) < int(min_n):
        raise ValueError(f"insufficient_samples:{len(valid)}<{min_n}")
    resolved_source = _resolve_source(materialized, source)
    scored = []
    for half_life in grid:
        brier = _brier(valid, float(half_life))
        if brier is not None:
            scored.append({"half_life_h": float(half_life), "brier": brier})
    if not scored:
        raise ValueError("no_valid_grid")
    best = min(scored, key=lambda item: (item["brier"], item["half_life_h"]))
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "n": len(valid),
        "min_n": int(min_n),
        "source": resolved_source,
        "admission_eligible": resolved_source == "live",
        "best_half_life_h": best["half_life_h"],
        "best_brier": best["brier"],
        "grid": scored,
    }


def _resolve_source(rows: Sequence[Mapping[str, Any]], source: str | None) -> str:
    if source in ("live", "shadow"):
        return str(source)
    for row in rows:
        if isinstance(row, Mapping) and bool(row.get("shadow")):
            return "shadow"
    return "live"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 新闻半衰期标定")
    parser.add_argument("--closes", default=str(DEFAULT_CLOSES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--min-n", type=int, default=DEFAULT_MIN_N)
    parser.add_argument(
        "--source",
        choices=("auto", "live", "shadow"),
        default="auto",
        help="样本来源分档：live 可替换先验；shadow 仅参考",
    )
    args = parser.parse_args(argv)

    try:
        result = calibrate(
            load_closes(args.closes),
            min_n=args.min_n,
            source=None if args.source == "auto" else args.source,
        )
    except (OSError, ValueError) as exc:
        print(f"calibrate_half_life failed: {exc}", file=sys.stderr)
        return 2

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"source={result['source']} admission_eligible={result['admission_eligible']} "
        f"best_half_life_h={result['best_half_life_h']} "
        f"brier={result['best_brier']} n={result['n']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
