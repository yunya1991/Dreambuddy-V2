# -*- coding: utf-8 -*-
"""影子放行 P3 一致性门禁：黄金向量可重复校验。

背景：11 原位置战略层已删除，`docs/p3_shadow_compare.py` 无法再产出一致性报告；
旧报告既不在门禁读取路径、也超过 30 天有效期。若继续依赖外部报告，shadow 永久无法解除。

本模块把 P3 条件改为**每次判定现场可复算**的黄金向量一致性：
- 对 `tests/golden/vectors_40.json` 与 `tests/golden/vectors_23_regime.json`
  声明的全部函数/向量逐一执行，统计一致率；
- 向量文件自带 sha256，任何手工漂移直接判不通过（fail-open 保持 shadow）；
- 无时间衰减：与影子门禁“连续 7 天”条件组合即可，不再依赖历史报告存档。

只读、无副作用；供 `signal_publisher._shadow_gate_decision` 调用。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from strategic_extension.golden_vectors import DEFAULT_VECTORS_PATH, _approx_equal, load_golden
from strategic_extension.macro_algorithms import (
    classify_change,
    clock_quadrant,
    latest_common_month,
    pct_rank,
    run_state_machine,
    yoy,
)
from strategic_extension.regime_classifier import detect_regime

_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGIME_VECTORS_PATH = _REPO_ROOT / "tests" / "golden" / "vectors_23_regime.json"
DEFAULT_MIN_RATE = 0.95

_FORTY_FUNCTIONS: Dict[str, Callable[..., Any]] = {
    "classify_change": classify_change,
    "clock_quadrant": clock_quadrant,
    "latest_common_month": latest_common_month,
    "pct_rank": pct_rank,
    "run_state_machine": run_state_machine,
    "yoy": yoy,
}

_REGIME_FUNCTIONS: Dict[str, Callable[..., Any]] = {"detect_regime": detect_regime}


def _compare_file(
    path: Path,
    functions: Dict[str, Callable[..., Any]],
    mismatches: List[Dict[str, Any]],
) -> "tuple[int, int]":
    """执行一份向量文件；返回 (matches, total)。"""
    data = load_golden(path)
    matches = total = 0
    for name, entry in (data.get("functions") or {}).items():
        fn = functions.get(name)
        for vector in entry.get("vectors") or []:
            total += 1
            if fn is None:
                if len(mismatches) < 20:
                    mismatches.append({"function": name, "error": "no runtime function registered"})
                continue
            inputs = vector.get("inputs") or {}
            try:
                actual = fn(**inputs)
                ok = _approx_equal(
                    actual, vector.get("output"), float(vector.get("tolerance", 1e-9))
                )
            except Exception as exc:  # noqa: BLE001  单向量异常按不一致计
                actual = f"error:{type(exc).__name__}:{exc}"
                ok = False
            if ok:
                matches += 1
            elif len(mismatches) < 20:
                mismatches.append(
                    {
                        "function": name,
                        "inputs": inputs,
                        "expected": vector.get("output"),
                        "actual": actual,
                    }
                )
    return matches, total


def evaluate_golden(
    vectors_path: Optional[Path] = None,
    regime_vectors_path: Optional[Path] = None,
    min_rate: float = DEFAULT_MIN_RATE,
) -> Dict[str, Any]:
    """现场复算黄金向量一致率；任何加载失败向上抛，由调用方 fail-open。"""
    specs = (
        (Path(vectors_path or DEFAULT_VECTORS_PATH), _FORTY_FUNCTIONS),
        (Path(regime_vectors_path or DEFAULT_REGIME_VECTORS_PATH), _REGIME_FUNCTIONS),
    )
    matches = total = 0
    mismatches: List[Dict[str, Any]] = []
    for path, functions in specs:
        m, t = _compare_file(path, functions, mismatches)
        matches += m
        total += t

    rate = matches / total if total else 0.0
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "golden-vectors",
        "matches": matches,
        "total": total,
        "consistency_rate": round(rate, 4),
        "threshold": min_rate,
        "passed": bool(total and rate >= min_rate),
        "mismatches": mismatches,
    }
