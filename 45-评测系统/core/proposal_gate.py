# -*- coding: utf-8 -*-
"""G0 提案单门禁：自主提案最小 schema 校验（缺项不进沙箱）。

对应双层护栏 SPEC §3「提案单最小 schema」与 §5 G0「提案单 schema 完整才进入沙箱」。
机器可判定、二值裁决：完整且可度量 → ``pass``（可进沙箱）；缺项或定性预期 → ``reject``。
本门禁是 G0→G4 晋级流水线的首个节点；G1 之后的沙箱/影子状态机仍待评审 R2。
"""

from __future__ import annotations

import math
from typing import Any

VERSION = "g0-proposal-gate.v1"
REQUIRED = ("provenance", "hypothesis", "baseline", "expected_gain", "eval_plan", "blast_radius")


class ProposalGateError(ValueError):
    """提案不是合法对象（执行错误，非 schema 缺项）。"""


def judge(proposal: Any) -> dict[str, Any]:
    """校验提案单最小 schema，返回二值裁决。"""
    if not isinstance(proposal, dict):
        raise ProposalGateError("提案必须是 JSON 对象")

    missing: list[str] = []
    errors: list[str] = []
    for key in REQUIRED:
        if _is_blank(proposal.get(key)):
            missing.append(key)

    if "provenance" not in missing:
        _check_provenance(proposal["provenance"], errors)
    if "hypothesis" not in missing:
        _check_hypothesis(proposal["hypothesis"], errors)
    if "baseline" not in missing:
        _check_baseline(proposal["baseline"], errors)
    if "expected_gain" not in missing:
        _check_expected_gain(proposal["expected_gain"], errors)
    if "eval_plan" not in missing:
        _check_eval_plan(proposal["eval_plan"], errors)
    if "blast_radius" not in missing:
        _check_blast_radius(proposal["blast_radius"], errors)

    ok = not missing and not errors
    return {
        "version": VERSION,
        "ok": ok,
        "verdict": "pass" if ok else "reject",
        "missing": missing,
        "errors": errors,
        "proposal": proposal,
    }


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or value in ([], {})


def _nonempty_str(value: Any, field: str, errors: list[str]) -> bool:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{field} 必须为非空字符串")
        return False
    return True


def _is_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _check_provenance(value: Any, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append("provenance 必须为对象（含 theory / practice）")
        return
    _nonempty_str(value.get("theory"), "provenance.theory（理论出处：书/论文/链接）", errors)
    _nonempty_str(value.get("practice"), "provenance.practice（实践锚点：域/链路/模块）", errors)


def _check_hypothesis(value: Any, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append("hypothesis 必须为对象（含 change / metric / expected_delta）")
        return
    _nonempty_str(value.get("change"), "hypothesis.change（改什么）", errors)
    _nonempty_str(value.get("metric"), "hypothesis.metric（预期改善的指标）", errors)
    if not _is_number(value.get("expected_delta")):
        errors.append("hypothesis.expected_delta 必须为数值（预期改善多少，可证伪）")


def _check_baseline(value: Any, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append("baseline 必须为对象（含 run_id）")
        return
    _nonempty_str(value.get("run_id"), "baseline.run_id（当前生产版本）", errors)


def _check_expected_gain(value: Any, errors: list[str]) -> None:
    if _is_number(value):
        return
    if isinstance(value, dict):
        if not _is_number(value.get("value")):
            errors.append("expected_gain.value 必须为数值")
        _nonempty_str(value.get("unit"), "expected_gain.unit", errors)
        return
    errors.append("expected_gain 必须为数值或 {value,unit}，不接受定性描述")


def _check_eval_plan(value: Any, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append("eval_plan 必须为对象（含 dataset / method / oos）")
        return
    _nonempty_str(value.get("dataset"), "eval_plan.dataset", errors)
    _nonempty_str(value.get("method"), "eval_plan.method（统计方法）", errors)
    _nonempty_str(value.get("oos"), "eval_plan.oos（样本外口径）", errors)


def _check_blast_radius(value: Any, errors: list[str]) -> None:
    if not isinstance(value, list) or not value:
        errors.append("blast_radius 必须为非空列表（触及的域/表/服务）")
        return
    if not all(isinstance(item, str) and item.strip() for item in value):
        errors.append("blast_radius 每项必须为非空字符串")
