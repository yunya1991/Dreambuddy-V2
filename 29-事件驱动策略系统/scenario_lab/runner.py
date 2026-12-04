"""runner — 黄金断言 + 全局不变量校验，驱动生产 ``evaluate_macro``。

不变量（SPEC §5.3，所有场景强制，含 gap 场景）：
    I1 open_block=both ⇒ direction=neutral（低置信绝不产方向目标）
    I2 无 consensus 的事前判定 ⇒ direction=neutral（禁止 previous 冒充 expected）
    I3 事前场景（pre_event/hard_veto/none）ctx 不得带 actual/surprise_z（H8）
    I4 open_block=both ⇒ 不得有平仓语义：本层表现为 direction=neutral 且 tighten_only=False
    I5 degraded/tighten_only ⇒ direction=neutral 且 open_block=none（FAIL-OPEN）
    I6 任何输出必须有 chain_trace（无 trace 视为缺陷）
"""

from __future__ import annotations

from dataclasses import dataclass, field

from event_driven.rate_expectation_chain import MacroView, evaluate_macro

from .scenarios import CATEGORIES, SCENARIOS, Expectation, Scenario

__all__ = ["ScenarioResult", "run_scenario", "run_all", "check_invariants", "coverage"]

PRE_PHASES = ("none", "pre_event", "hard_veto")


@dataclass
class ScenarioResult:
    scenario: Scenario
    view: MacroView
    invariant_violations: list[str] = field(default_factory=list)
    golden_failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.invariant_violations and not self.golden_failures


def check_invariants(scn: Scenario, view: MacroView) -> list[str]:
    violations: list[str] = []
    ctx = scn.ctx
    if view.open_block == "both" and view.direction != "neutral":
        violations.append("I1: open_block=both 但 direction 非 neutral")
    if (
        ctx.get("phase") in PRE_PHASES
        and ctx.get("expected") is None
        and view.direction != "neutral"
    ):
        violations.append("I2: 无 consensus 却定向")
    if ctx.get("phase") in PRE_PHASES and (
        ctx.get("actual") is not None or ctx.get("surprise_z") is not None
    ):
        violations.append("I3: 事前场景混入 actual/surprise_z（H8 泄漏）")
    if view.open_block == "both" and (view.direction != "neutral" or view.tighten_only):
        violations.append("I4: open_block=both 不得带方向或平仓语义")
    if view.tighten_only and (view.direction != "neutral" or view.open_block != "none"):
        violations.append("I5: degraded 必须 neutral + open_block=none")
    if not view.chain_trace:
        violations.append("I6: 缺 chain_trace")
    return violations


def _check_golden(expect: Expectation, view: MacroView) -> list[str]:
    failures: list[str] = []
    if expect.direction is not None and view.direction != expect.direction:
        failures.append(f"direction: expect={expect.direction} actual={view.direction}")
    if expect.open_block is not None and view.open_block != expect.open_block:
        failures.append(f"open_block: expect={expect.open_block} actual={view.open_block}")
    if expect.tighten_only is not None and view.tighten_only != expect.tighten_only:
        failures.append(f"tighten_only: expect={expect.tighten_only} actual={view.tighten_only}")
    if expect.min_strength is not None and view.strength < expect.min_strength:
        failures.append(f"strength {view.strength} < min {expect.min_strength}")
    if expect.max_strength is not None and view.strength > expect.max_strength:
        failures.append(f"strength {view.strength} > max {expect.max_strength}")
    if expect.min_confidence is not None and view.confidence < expect.min_confidence:
        failures.append(f"confidence {view.confidence} < min {expect.min_confidence}")
    if expect.max_confidence is not None and view.confidence > expect.max_confidence:
        failures.append(f"confidence {view.confidence} > max {expect.max_confidence}")
    if expect.reason is not None and view.reason != expect.reason:
        failures.append(f"reason: expect={expect.reason} actual={view.reason}")
    joined = " ".join(view.chain_trace)
    for node in expect.trace_contains:
        if node not in joined:
            failures.append(f"chain_trace 缺节点: {node}")
    return failures


def run_scenario(scn: Scenario) -> ScenarioResult:
    view = evaluate_macro(scn.ctx)
    violations = check_invariants(scn, view)
    # gap 场景只强制不变量；golden 硬断言仅对 full 场景生效（未达标不伪装达标）
    failures = _check_golden(scn.expect, view) if scn.support == "full" else []
    return ScenarioResult(
        scenario=scn, view=view, invariant_violations=violations, golden_failures=failures
    )


def run_all() -> list[ScenarioResult]:
    return [run_scenario(scn) for scn in SCENARIOS]


def coverage() -> dict[str, dict[str, int]]:
    """每类：total / full / gap 计数，供 M-B0 出口检查与 known_gaps 报告。"""
    report: dict[str, dict[str, int]] = {}
    for category in CATEGORIES:
        items = [s for s in SCENARIOS if s.category == category]
        report[category] = {
            "total": len(items),
            "full": sum(1 for s in items if s.support == "full"),
            "gap": sum(1 for s in items if s.support == "gap"),
        }
    return report
