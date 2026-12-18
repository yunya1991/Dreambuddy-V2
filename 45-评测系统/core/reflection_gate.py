# -*- coding: utf-8 -*-
"""GR-F5 反思准入门禁：错误金融经验不得入库（越攒越多）。

裁决为统计三态 ``pass`` / ``reject`` / ``insufficient-evidence``。门禁对一条待入库的
金融经验/案例做两件事：

1. **认知四禁入**（硬拒）：基座可现推 / SSoT 已承载 / 检索过程轨迹 / 可现场逆向 ——
   命中任一即不得入库（对应 CLAUDE.md 记忆准入四禁入）。
2. **4 维价值评估**（默认阈值，可按域覆盖）：
   - 正确性 correctness ≥ 0.60（错误金融经验首要拦截项）
   - 可复用性 reusability ≥ 0.60
   - 增量 incremental ≥ 0.60（相对已有知识/案例的不可再推导增量）
   - 成本 cost ≥ 0.50（存储/检索成本可接受，越高越省）

维度证据缺失判 ``insufficient-evidence``（补证据，不放行）；低于阈值判 ``reject``。
只有 ``pass`` 才允许写入案例/认知库。台账 SSoT：61-工程护栏工程/GUARDRAIL_REGISTRY.md。
"""

from __future__ import annotations

import math
from typing import Any

VERSION = "gr-f5-reflection-gate.v1"

DIMENSIONS = ("correctness", "reusability", "incremental", "cost")
DEFAULT_MIN = {"correctness": 0.60, "reusability": 0.60, "incremental": 0.60, "cost": 0.50}
FORBIDDEN = {
    "base_model_reproducible": "①基座模型可现推",
    "ssot_covered": "②仓库/文档 SSoT 已承载",
    "process_trace": "③检索/工具调用过程轨迹",
    "reverse_engineerable": "④可现场逆向解析",
}


class ReflectionGateError(ValueError):
    """记录结构非法（执行错误，非三态语义拒绝）。"""


def judge(record: Any) -> dict[str, Any]:
    """对一条待入库金融经验做反思准入三态裁决。"""
    if not isinstance(record, dict):
        raise ReflectionGateError("记录必须是 JSON 对象")
    case_id = record.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        raise ReflectionGateError("case_id 必须为非空字符串")

    thresholds = _resolve_thresholds(record.get("min_scores"))
    checks: dict[str, str] = {}
    reasons: list[str] = []

    # 1) 认知四禁入（硬拒）
    forbidden = record.get("forbidden")
    if not isinstance(forbidden, dict):
        for key in FORBIDDEN:
            checks[f"forbidden.{key}"] = "insufficient-evidence"
        reasons.append("f5_forbidden_undeclared")
    else:
        for key in FORBIDDEN:
            value = forbidden.get(key)
            if value is True:
                checks[f"forbidden.{key}"] = "reject"
                reasons.append(f"f5_forbidden:{key}")
            elif value is False:
                checks[f"forbidden.{key}"] = "pass"
            else:
                checks[f"forbidden.{key}"] = "insufficient-evidence"
                reasons.append(f"f5_forbidden_undeclared:{key}")

    # 2) 4 维价值评估
    dimensions = record.get("dimensions")
    scores: dict[str, float] = {}
    if not isinstance(dimensions, dict):
        for dim in DIMENSIONS:
            checks[f"dim.{dim}"] = "insufficient-evidence"
        reasons.append("f5_dimensions_missing")
    else:
        for dim in DIMENSIONS:
            entry = dimensions.get(dim)
            score = _read_score(entry)
            if score is None:
                checks[f"dim.{dim}"] = "insufficient-evidence"
                reasons.append(f"f5_dim_evidence_missing:{dim}")
                continue
            scores[dim] = score
            if score < thresholds[dim]:
                checks[f"dim.{dim}"] = "reject"
                reasons.append(f"f5_dim_below_threshold:{dim}={score:g}<{thresholds[dim]:g}")
            else:
                checks[f"dim.{dim}"] = "pass"

    values = set(checks.values())
    if "reject" in values:
        verdict = "reject"
    elif "insufficient-evidence" in values:
        verdict = "insufficient-evidence"
    else:
        verdict = "pass"

    return {
        "version": VERSION,
        "case_id": case_id.strip(),
        "verdict": verdict,
        "allowed": verdict == "pass",
        "reasons": reasons,
        "checks": checks,
        "scores": scores,
        "thresholds": thresholds,
        "input": record,
    }


def _resolve_thresholds(overrides: Any) -> dict[str, float]:
    thresholds = dict(DEFAULT_MIN)
    if overrides is None:
        return thresholds
    if not isinstance(overrides, dict):
        raise ReflectionGateError("min_scores 必须是对象")
    for dim, raw in overrides.items():
        if dim not in DIMENSIONS:
            raise ReflectionGateError(f"min_scores 含未知维度：{dim}")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            raise ReflectionGateError(f"min_scores.{dim} 必须是数值")
        thresholds[dim] = float(raw)
    return thresholds


def _read_score(entry: Any) -> float | None:
    if not isinstance(entry, dict):
        return None
    evidence = entry.get("evidence")
    if not isinstance(evidence, str) or not evidence.strip():
        return None
    score = entry.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
        return None
    if not 0.0 <= float(score) <= 1.0:
        return None
    return float(score)
