# -*- coding: utf-8 -*-
"""G0→G4 晋级状态机：信任累积、不可跳级、G2 起每级须人确认。

对应双层护栏 SPEC §5「晋级阶梯」与评审决策 D4：

* **不可跳级**：一次只允许推进到当前等级的下一级；跳级/回退方向用错属执行错误（rc=4）；
* **G2 起人确认**：进入影子（G2）、小资金（G3）、放量（G4）必须带 ``confirmed_by``，
  缺失即阻断（rc=2）——本地模型接入前不放开无人确认的实盘动作；
* **证据 fail-closed**：每级晋级须持对应门禁的 ``pass`` 证据，缺失/非法 → ``insufficient-evidence``
  （rc=3，提示补数据），``reject`` → 阻断（rc=2），任一非 pass 一律不晋级。

证据口径（与 45 既有门禁一一对应）：

===========  =====================================================
目标等级     必需证据（值域 pass / reject / insufficient-evidence）
===========  =====================================================
G1（沙箱）   proposal（G0 提案单）+ sandbox_fidelity（R2 逼真度）
G2（影子）   value_gate（GR-F3 增量价值）
G3（小资金） consistency（GR-F4 实盘一致性）
G4（放量）   consistency（GR-F4 实盘一致性）
===========  =====================================================

状态是不可变值对象：``advance`` / ``rollback`` 均返回新状态，入参不被修改。
台账 SSoT：61-工程护栏工程/GUARDRAIL_REGISTRY.md。
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from storage.repo import zulu

VERSION = "g0-g4-promotion-state.v1"
LEVELS: tuple[str, ...] = ("G0", "G1", "G2", "G3", "G4")
EVIDENCE_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "G1": ("proposal", "sandbox_fidelity"),
    "G2": ("value_gate",),
    "G3": ("consistency",),
    "G4": ("consistency",),
}
HUMAN_CONFIRMATION_FROM = "G2"
EVIDENCE_VERDICTS = ("pass", "reject", "insufficient-evidence")


class PromotionError(ValueError):
    """状态结构非法或晋级方向非法的执行错误（区别于三态阻断）。"""


def new_state(proposal_id: Any, *, now: Any = None) -> dict[str, Any]:
    """新建处于 G0 的晋级状态（提案单通过 G0 门禁后登记）。"""
    if not _nonempty(proposal_id):
        raise PromotionError("proposal_id 必须为非空字符串")
    at = _ts(now)
    return {
        "version": VERSION,
        "proposal_id": proposal_id.strip(),
        "level": "G0",
        "history": [{"action": "init", "to": "G0", "at": at}],
    }


def advance(
    state: Any,
    target: Any,
    *,
    evidence: Any = None,
    confirmed_by: Any = None,
    now: Any = None,
) -> dict[str, Any]:
    """推进一级（不可跳级）；返回含 ``verdict`` / ``blocking_class`` / ``state`` 的裁决。"""
    current = _load_state(state)
    if not isinstance(target, str) or target not in LEVELS:
        raise PromotionError(f"目标等级非法：{target!r}（可选 {', '.join(LEVELS)}）")
    evidence = {} if evidence is None else evidence
    if not isinstance(evidence, dict):
        raise PromotionError("evidence 必须是 JSON 对象（门禁名 → 裁决）")

    cur_idx = LEVELS.index(current["level"])
    tgt_idx = LEVELS.index(target)
    if tgt_idx <= cur_idx:
        raise PromotionError(
            f"不可后退或原地晋级：当前 {current['level']} → 目标 {target}（回退请用 rollback）"
        )
    if tgt_idx > cur_idx + 1:
        raise PromotionError(
            f"不可跳级：当前 {current['level']} → 目标 {target}（下一级为 {LEVELS[cur_idx + 1]}）"
        )

    at = _ts(now)
    reasons, blocking_class = _check_evidence(target, evidence)
    if blocking_class is None and tgt_idx >= LEVELS.index(HUMAN_CONFIRMATION_FROM):
        if not _nonempty(confirmed_by):
            reasons = ["human_confirmation_required"]
            blocking_class = "reject"

    if blocking_class is not None:
        blocked = copy.deepcopy(current)
        blocked["history"].append(
            {
                "action": "blocked",
                "from": current["level"],
                "to": target,
                "at": at,
                "reasons": list(reasons),
            }
        )
        return {
            "version": VERSION,
            "proposal_id": current["proposal_id"],
            "from": current["level"],
            "target": target,
            "verdict": "blocked",
            "blocking_class": blocking_class,
            "reasons": reasons,
            "confirmed_by": confirmed_by,
            "state": blocked,
        }

    promoted = copy.deepcopy(current)
    promoted["level"] = target
    promoted["history"].append(
        {
            "action": "advance",
            "from": current["level"],
            "to": target,
            "at": at,
            "confirmed_by": confirmed_by.strip() if _nonempty(confirmed_by) else None,
            "evidence": dict(evidence),
        }
    )
    return {
        "version": VERSION,
        "proposal_id": current["proposal_id"],
        "from": current["level"],
        "target": target,
        "verdict": "advanced",
        "blocking_class": None,
        "reasons": [],
        "confirmed_by": confirmed_by,
        "state": promoted,
    }


def rollback(
    state: Any,
    reason: Any,
    *,
    to: Any = None,
    confirmed_by: Any = None,
    now: Any = None,
) -> dict[str, Any]:
    """降级/回退（实盘偏离等异常自动回退）；必须留痕，目标只能更低。"""
    current = _load_state(state)
    if not _nonempty(reason):
        raise PromotionError("回退原因不能为空（回退必须留痕）")

    cur_idx = LEVELS.index(current["level"])
    if cur_idx == 0:
        raise PromotionError("已在 G0，无法回退")
    target = LEVELS[cur_idx - 1] if to is None else to
    if not isinstance(target, str) or target not in LEVELS:
        raise PromotionError(f"回退目标非法：{target!r}（可选 {', '.join(LEVELS)}）")
    if LEVELS.index(target) >= cur_idx:
        raise PromotionError(f"回退目标必须低于当前等级：当前 {current['level']} → 目标 {target}")

    rolled = copy.deepcopy(current)
    rolled["level"] = target
    rolled["history"].append(
        {
            "action": "rollback",
            "from": current["level"],
            "to": target,
            "at": _ts(now),
            "reason": reason.strip(),
            "confirmed_by": confirmed_by.strip() if _nonempty(confirmed_by) else None,
        }
    )
    return {
        "version": VERSION,
        "proposal_id": current["proposal_id"],
        "from": current["level"],
        "to": target,
        "verdict": "rolled_back",
        "reason": reason.strip(),
        "confirmed_by": confirmed_by,
        "state": rolled,
    }


def _load_state(state: Any) -> dict[str, Any]:
    if not isinstance(state, dict):
        raise PromotionError("state 必须是 JSON 对象")
    if state.get("version") != VERSION:
        raise PromotionError(f"state.version 必须为 {VERSION}")
    if not _nonempty(state.get("proposal_id")):
        raise PromotionError("state.proposal_id 必须为非空字符串")
    if state.get("level") not in LEVELS:
        raise PromotionError(f"state.level 非法：{state.get('level')!r}")
    if not isinstance(state.get("history"), list):
        raise PromotionError("state.history 必须是列表")
    return state


def _check_evidence(target: str, evidence: dict[str, Any]) -> tuple[list[str], Any]:
    """返回 (阻断原因, 阻断类别)：类别 None 表示证据齐备。"""
    reasons: list[str] = []
    has_reject = False
    has_gap = False
    for name in EVIDENCE_REQUIREMENTS[target]:
        if name not in evidence:
            reasons.append(f"evidence_missing:{name}")
            has_gap = True
            continue
        verdict = evidence[name]
        if verdict == "reject":
            reasons.append(f"evidence_reject:{name}")
            has_reject = True
        elif verdict == "insufficient-evidence":
            reasons.append(f"evidence_insufficient:{name}")
            has_gap = True
        elif verdict != "pass":
            reasons.append(f"evidence_malformed:{name}")
            has_gap = True
    if has_reject:
        return reasons, "reject"
    if has_gap:
        return reasons, "insufficient-evidence"
    return reasons, None


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _ts(now: Any = None) -> str:
    if now is None:
        return zulu(datetime.now(timezone.utc))
    if isinstance(now, datetime):
        return zulu(now)
    return str(now)
