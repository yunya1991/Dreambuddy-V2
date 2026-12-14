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
    LAYER_COMPONENT_WEIGHTS,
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


def _washout_pool_stats(washout_verdicts: dict) -> dict[str, Any]:
    """40 全资产池的 R0 口径；error/缺失不进入 label 分母但单独计数。"""
    verdicts = washout_verdicts.get("verdicts") or {}
    if not isinstance(verdicts, dict):
        verdicts = {}
    labeled = covered = unknown = errors = insufficient = 0
    by_class: dict[str, dict[str, int]] = {}
    for v in verdicts.values():
        if not isinstance(v, dict):
            continue
        cls = str(v.get("asset_class") or "unknown")
        bucket = by_class.setdefault(
            cls,
            {
                "symbols": 0,
                "labeled": 0,
                "covered": 0,
                "unknown": 0,
                "unavailable": 0,
                "errors": 0,
                "insufficient_ohlcv": 0,
            },
        )
        bucket["symbols"] += 1
        has_label = "label" in v and str(v.get("label") or "").strip() != ""
        if not has_label:
            error = str(v.get("error") or "").strip()
            if error:
                errors += 1
                bucket["errors"] += 1
                if error == "insufficient_ohlcv":
                    insufficient += 1
                    bucket["insufficient_ohlcv"] += 1
            bucket["unavailable"] += 1
            continue
        labeled += 1
        bucket["labeled"] += 1
        label = str(v.get("label") or "").lower()
        if label == "unknown":
            unknown += 1
            bucket["unknown"] += 1
        else:
            covered += 1
            bucket["covered"] += 1
    return {
        "symbols": len(verdicts),
        "labeled": labeled,
        "covered": covered,
        "unknown": unknown,
        "errors": errors,
        "insufficient_ohlcv": insufficient,
        "unavailable": len(verdicts) - labeled,
        "by_class": by_class,
    }


def _washout_decision_stats(layer_symbols: set[str], verdicts_by_symbol: dict) -> dict[str, Any]:
    """实际进入 washout 宏观力的层内标的；unknown 与 error/缺失严格分开。"""
    labeled = covered = unknown = unavailable = errors = absent = insufficient = 0
    for sym in sorted(layer_symbols):
        v = verdicts_by_symbol.get(sym) or {}
        if not isinstance(v, dict):
            v = {}
        has_label = "label" in v and str(v.get("label") or "").strip() != ""
        if has_label:
            labeled += 1
            if str(v.get("label") or "").lower() == "unknown":
                unknown += 1
            else:
                covered += 1
            continue
        unavailable += 1
        error = str(v.get("error") or "").strip()
        if error:
            errors += 1
            if error == "insufficient_ohlcv":
                insufficient += 1
        else:
            absent += 1
    total = len(layer_symbols)
    return {
        "symbols": total,
        "labeled": labeled,
        "covered": covered,
        "unknown": unknown,
        "unavailable": unavailable,
        "errors": errors,
        "absent": absent,
        "insufficient_ohlcv": insufficient,
        "coverage": round(covered / labeled, 4) if labeled else 0.0,
        "data_coverage": round(labeled / total, 4) if total else 0.0,
        "unavailable_ratio": round(unavailable / total, 4) if total else 0.0,
    }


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
    pool = _washout_pool_stats(washout)
    pool_verdicts = washout.get("verdicts") if isinstance(washout.get("verdicts"), dict) else {}
    pool_by_symbol = {
        normalize_symbol(raw): v for raw, v in pool_verdicts.items() if isinstance(v, dict)
    }
    # washout 分量只作用于 sector_transmission 的 L1-L4 层内标的；
    # 跨类 G1 龙头不读取该分量，不能混入决策池分母。
    layer_symbols = {
        normalize_symbol(raw)
        for layer_name, syms in (sector.get("layers") or {}).items()
        if layer_name in LAYER_COMPONENT_WEIGHTS and isinstance(syms, list)
        for raw in syms
    }
    decision = _washout_decision_stats(layer_symbols, pool_by_symbol)

    by_asset_class: dict[str, dict[str, Any]] = {}
    for cls, syms in per_class_syms.items():
        cls_pool = pool["by_class"].get(cls, {})
        evaluated = cls_pool.get("labeled", 0)
        covered = cls_pool.get("covered", 0)
        decision_symbols = {s for s in syms if s in layer_symbols}
        by_asset_class[cls] = {
            "symbols": len(syms),
            "conflict_rate": (
                round(sum(1 for s in syms if s in conflicted) / len(syms), 4) if syms else 0.0
            ),
            # 兼容旧字段：全池非 unknown / 有 label。
            "washout_coverage": round(covered / evaluated, 4) if evaluated else 0.0,
            "washout_evaluated": evaluated,
            "washout_covered": covered,
            "washout_pool_symbols": cls_pool.get("symbols", 0),
            "washout_pool_unavailable": cls_pool.get("unavailable", 0),
            "washout_decision_symbols": len(decision_symbols),
        }

    return {
        "generated_at": run_ts,
        "window": {"type": "snapshot", "ts": run_ts},
        "decisions": decisions,
        "dimension_count_hist": {str(k): v for k, v in sorted(dim_hist.items())},
        "conflict_rate": round(len(conflicted) / decisions, 4) if decisions else 0.0,
        "conflicts": len(conflicts),
        # 全池 R0 激活/趋势观察口径，不直接用于持续 P2。
        "washout_coverage": round(pool["covered"] / pool["labeled"], 4) if pool["labeled"] else 0.0,
        "washout_pool_symbols": pool["symbols"],
        "washout_pool_labeled": pool["labeled"],
        "washout_pool_covered": pool["covered"],
        "washout_pool_unknown": pool["unknown"],
        "washout_pool_unavailable": pool["unavailable"],
        "washout_errors": pool["errors"],
        "washout_insufficient_ohlcv": pool["insufficient_ohlcv"],
        # 实际层内决策范围：coverage 只看有 label，data_coverage/unavailable 看缺失。
        "washout_decision_symbols": decision["symbols"],
        "washout_decision_labeled": decision["labeled"],
        "washout_decision_covered": decision["covered"],
        "washout_decision_unknown": decision["unknown"],
        "washout_decision_coverage": decision["coverage"],
        "washout_decision_data_coverage": decision["data_coverage"],
        "washout_decision_unavailable": decision["unavailable"],
        "washout_decision_unavailable_ratio": decision["unavailable_ratio"],
        "washout_decision_errors": decision["errors"],
        "washout_decision_absent": decision["absent"],
        "washout_decision_insufficient_ohlcv": decision["insufficient_ohlcv"],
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
