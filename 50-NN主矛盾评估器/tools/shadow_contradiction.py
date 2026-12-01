#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SPEC-M5 A3：50 矛盾影子统计（默认关闭，FAIL-OPEN）。

对当前宏观快照（40 产出物）+ 42 总线微观力逐标的计算矛盾，
产出 runtime/shadow/contradiction_stats.json，供 A-Gate 看板使用。

硬约束：
- 开关 50_CONTRADICTION_SHADOW=1 才运行（默认 0，不落盘）。
- 只读 40/42，不写 live/outbox，不改变任何方向/仓位。
- 异常 FAIL-OPEN：写 degraded 统计后正常退出，绝不抛给调度器。

用法：
  python3 tools/shadow_contradiction.py [--data-dir DIR] [--bus-state PATH]
                                        [--out PATH]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_50_ROOT = _REPO_ROOT / "50-NN主矛盾评估器"
_42_ROOT = _REPO_ROOT / "42-神经网络交易协调层"
_40_ROOT = _REPO_ROOT / "40-周期神经网络系统"
for _p in (str(_50_ROOT), str(_42_ROOT), str(_40_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.bus_reader import load_evidences  # noqa: E402
from core.contradiction import detect_all_conflicts  # noqa: E402
from core.macro_force import (  # noqa: E402
    CONFLICT_THRESHOLD,
    compute_cross_class_forces,
    compute_macro_forces,
    normalize_symbol,
)

ENV_FLAG = "50_CONTRADICTION_SHADOW"

DEFAULT_DATA_DIR = _40_ROOT
DEFAULT_BUS_STATE = _42_ROOT / "runtime" / "bus_state.json"
DEFAULT_OUT = _50_ROOT / "runtime" / "shadow" / "contradiction_stats.json"

_ARTIFACTS = {
    "resonance_matrix": "resonance_matrix.json",
    "cycle_state": "cycle_state.json",
    "sector_transmission": "sector_transmission.json",
    "washout_verdicts": "washout_verdicts.json",
    "cross_asset_matrix": "cross_asset_matrix.json",
    "meme_platform": "meme_platform.json",
}

_DIMENSIONS = ("D1", "D2", "D4", "washout")
_MICRO_DIMENSIONS = {"D1": "D1", "D2": "D2", "D4": "D4", "WASHOUT": "washout"}


def is_shadow_enabled() -> bool:
    return str(os.environ.get(ENV_FLAG, "0")).strip() == "1"


def _load_json(path: Path) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _symbol_class_map(washout_verdicts: dict) -> dict[str, str]:
    """标的 → G1 大类：优先 washout verdict 自带 asset_class，其次 40 注册表。"""
    mapping: dict[str, str] = {}
    try:
        from asset_classes import SYMBOL_CLASS  # type: ignore

        mapping.update({str(k): str(v) for k, v in SYMBOL_CLASS.items()})
    except Exception:  # noqa: BLE001 - 注册表缺失不阻塞
        pass
    verdicts = washout_verdicts.get("verdicts") or {}
    if isinstance(verdicts, dict):
        for raw, v in verdicts.items():
            if isinstance(v, dict) and v.get("asset_class"):
                mapping[normalize_symbol(raw)] = str(v["asset_class"])
    return mapping


def _micro_forces(evidences: list[dict]) -> dict[str, dict[str, float]]:
    """42 总线 → {symbol: {dimension: signed_force}}（confidence 作为权重近似）。"""
    buckets: dict[str, dict[str, float]] = {}
    for ev in evidences:
        direction = str(ev.get("direction") or "").strip().lower()
        if direction not in ("long", "short"):
            continue
        try:
            conf = float(ev.get("confidence") or 0.0)
        except (TypeError, ValueError):
            continue
        if conf <= 0:
            continue
        dim = _MICRO_DIMENSIONS.get(str(ev.get("dimension_hint") or "").strip().upper())
        if dim is None:
            continue
        sym = normalize_symbol(str(ev.get("symbol") or ""))
        if not sym:
            continue
        signed = conf if direction == "long" else -conf
        per_sym = buckets.setdefault(sym, {})
        per_sym[dim] = max(-1.0, min(1.0, per_sym.get(dim, 0.0) + signed))
    return buckets


def _washout_coverage(washout_verdicts: dict) -> tuple[float, dict[str, tuple[int, int]]]:
    """非 unknown 覆盖率（整体 + 按资产类：covered/evaluated）。"""
    verdicts = washout_verdicts.get("verdicts") or {}
    if not isinstance(verdicts, dict):
        return 0.0, {}
    covered = evaluated = 0
    by_class: dict[str, list[int]] = {}
    for v in verdicts.values():
        if not isinstance(v, dict) or "label" not in v:
            continue
        evaluated += 1
        hit = str(v.get("label") or "").lower() not in ("", "unknown")
        covered += 1 if hit else 0
        cls = str(v.get("asset_class") or "unknown")
        bucket = by_class.setdefault(cls, [0, 0])
        bucket[1] += 1
        bucket[0] += 1 if hit else 0
    coverage = covered / evaluated if evaluated else 0.0
    return coverage, {k: (v[0], v[1]) for k, v in by_class.items()}


def build_stats(
    data_dir: Path,
    bus_state: Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """计算一份影子矛盾统计（纯读 + 算术）。"""
    now = now or datetime.now(timezone.utc)
    run_ts = now.isoformat().replace("+00:00", "Z")

    artifacts = {key: _load_json(Path(data_dir) / name) for key, name in _ARTIFACTS.items()}
    cycle_state = artifacts["cycle_state"]
    sector = artifacts["sector_transmission"]
    washout = artifacts["washout_verdicts"]

    forces = compute_cross_class_forces(artifacts["cross_asset_matrix"], cycle_state)
    forces.update(
        compute_macro_forces(
            cycle_state,
            artifacts["resonance_matrix"],
            sector,
            washout,
            artifacts["meme_platform"],
        )
    )

    micro = _micro_forces(load_evidences(str(bus_state)))
    conflicts = detect_all_conflicts(forces, micro)
    conflicted = {c.get("symbol") for c in conflicts if c.get("symbol")}

    dim_hist: Counter[int] = Counter()
    degraded: set[str] = set()
    per_class_syms: dict[str, list[str]] = {}
    class_map = _symbol_class_map(washout)
    for sym, mf in forces.items():
        dim_hist[sum(1 for d in _DIMENSIONS if abs(mf.component(d)) >= CONFLICT_THRESHOLD)] += 1
        degraded.update(str(x) for x in mf.degraded)
        per_class_syms.setdefault(class_map.get(sym, "unknown"), []).append(sym)

    decisions = len(forces)
    washout_coverage, cov_by_class = _washout_coverage(washout)
    # 数据缺口（P0-3 选项1）：washout verdicts 中无 label 的 error 条目
    # （如 insufficient_ohlcv）被 _washout_coverage 剔除出 evaluated，不计入
    # unknown 占比 → 单列可观测，避免"coverage 达标"掩盖标的覆盖缺口。
    _wv = washout.get("verdicts") if isinstance(washout.get("verdicts"), dict) else {}
    washout_insufficient_ohlcv = sum(
        1 for _v in _wv.values() if isinstance(_v, dict) and "label" not in _v and _v.get("error")
    )

    by_asset_class: dict[str, dict[str, Any]] = {}
    for cls, syms in per_class_syms.items():
        covered, evaluated = cov_by_class.get(cls, (0, 0))
        by_asset_class[cls] = {
            "symbols": len(syms),
            "conflict_rate": (
                round(sum(1 for s in syms if s in conflicted) / len(syms), 4) if syms else 0.0
            ),
            "washout_coverage": round(covered / evaluated, 4) if evaluated else 0.0,
        }

    return {
        "generated_at": run_ts,
        "window": {"type": "snapshot", "ts": run_ts},
        "decisions": decisions,
        "dimension_count_hist": {str(k): v for k, v in sorted(dim_hist.items())},
        "conflict_rate": round(len(conflicted) / decisions, 4) if decisions else 0.0,
        "conflicts": len(conflicts),
        "washout_coverage": round(washout_coverage, 4),
        "washout_insufficient_ohlcv": washout_insufficient_ohlcv,
        "by_asset_class": by_asset_class,
        "degraded": sorted(degraded),
    }


def run(
    data_dir: Path = DEFAULT_DATA_DIR,
    bus_state: Path = DEFAULT_BUS_STATE,
    out_path: Path = DEFAULT_OUT,
) -> dict[str, Any]:
    """影子统计入口。开关关闭 → 不落盘；异常 → FAIL-OPEN 写 degraded。"""
    if not is_shadow_enabled():
        return {"status": "skipped", "reason": f"{ENV_FLAG} != 1（影子统计关闭）"}
    try:
        stats = build_stats(Path(data_dir), Path(bus_state))
        _atomic_write_json(Path(out_path), stats)
        return {"status": "ok", "out": str(out_path), **stats}
    except Exception as exc:  # noqa: BLE001 - FAIL-OPEN 铁律
        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "status": "degraded",
            "error": f"{type(exc).__name__}: {exc}",
            "decisions": 0,
            "dimension_count_hist": {},
            "conflict_rate": 0.0,
            "washout_coverage": 0.0,
            "by_asset_class": {},
            "degraded": ["shadow_contradiction_error"],
        }
        try:
            _atomic_write_json(Path(out_path), payload)
        except Exception:  # noqa: BLE001
            pass
        return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="50 矛盾影子统计（SPEC-M5 A3）")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), help="40 产出物目录")
    parser.add_argument("--bus-state", default=str(DEFAULT_BUS_STATE), help="42 bus_state.json")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="统计输出路径")
    args = parser.parse_args()

    result = run(Path(args.data_dir), Path(args.bus_state), Path(args.out))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
