"""EVOLUTION_PROMOTION 意图类型自动路由测试

测试 S 层 IntentEngine 能自动识别"晋级申请/提案晋级/进化提案"等用户意图，
自动路由到 EVOLUTION_PROMOTION 链执行 G0→G4 晋级门禁（G3_promotion_gate 节点）。

对应 SPEC-DUAL-GUARDRAIL-AUTONOMOUS-EVOLUTION §5 G0「提案单 schema 完整才进入沙箱」
与 GUARDRAIL_REGISTRY GR-PIPE-001「待接：意图识别自动路由到该链」。
测试结构与 test_classic_pipeline_intent.py 同构（同族显式标记确定性短路模式）。

TDD RED 阶段：全部断言应失败（EVOLUTION_PROMOTION 意图尚未接线）
"""

import os
import sys

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
)  # noqa: guard-sys-path  # dreamos-tests 家族统一模式：中文编号目录非合法包名，保证任意 CWD 可收集（兄弟文件既有约定）


def test_promotion_in_intent_types():
    """1. 枚举注册：EVOLUTION_PROMOTION 在 all_types() 中"""
    from dreamos.core.sense import IntentType

    all_types = IntentType.all_types()
    assert "EVOLUTION_PROMOTION" in all_types, f"EVOLUTION_PROMOTION 不在 {all_types} 中"


def test_promotion_definition():
    """2. 意图定义：chain=EVOLUTION_PROMOTION, keywords 含晋级申请"""
    from dreamos.core.sense import get_intent_definition

    defn = get_intent_definition("EVOLUTION_PROMOTION")
    assert (
        defn["chain"] == "EVOLUTION_PROMOTION"
    ), f"chain={defn.get('chain')}, 期望 EVOLUTION_PROMOTION"
    assert "晋级申请" in defn.get("keywords", []), f"keywords={defn.get('keywords')}"
    assert defn.get("priority", 99) <= 2, f"priority={defn.get('priority')}, 期望 <=2"


def test_promotion_in_intent_chain_map():
    """3. INTENT_CHAIN_MAP 回退映射：EVOLUTION_PROMOTION → EVOLUTION_PROMOTION"""
    from dreamos.core.arrange.types import INTENT_CHAIN_MAP

    assert (
        INTENT_CHAIN_MAP.get("EVOLUTION_PROMOTION") == "EVOLUTION_PROMOTION"
    ), f"INTENT_CHAIN_MAP={INTENT_CHAIN_MAP.get('EVOLUTION_PROMOTION')}, 期望 EVOLUTION_PROMOTION"


def test_rule_based_recognizer_promotion_marker():
    """4. 规则识别器显式标记短路：零 Token 确定性路由到 G3_promotion_gate"""
    from dreamos.core.sense import RuleBasedRecognizer, IntentInput  # noqa: I001

    rec = RuleBasedRecognizer()
    test_cases = [
        "提交晋级申请",
        "把这个策略晋级到 G1 沙箱",
        "提案晋级评估",
        "进化提案走晋级门禁",
        "promotion gate check",
    ]
    for msg in test_cases:
        result = rec.recognize(IntentInput(user_message=msg))
        assert result is not None, f"识别器返回 None: {msg}"
        assert (
            result.intent_type == "EVOLUTION_PROMOTION"
        ), f"消息 '{msg}' 识别为 {result.intent_type}, 期望 EVOLUTION_PROMOTION"
        assert result.confidence >= 0.85, f"置信度 {result.confidence} < 0.85, 消息: {msg}"
        assert result.base_chain == [
            "G3_promotion_gate"
        ], f"base_chain={result.base_chain}, 期望 [G3_promotion_gate]"
        assert result.tokens_used == 0, f"tokens_used={result.tokens_used}, 期望 0（零 Token）"


def test_promotion_no_false_positive():
    """5. 误伤防护：行情/流水线/近似代号等不应触发 EVOLUTION_PROMOTION"""
    from dreamos.core.sense import RuleBasedRecognizer, IntentInput  # noqa: I001

    rec = RuleBasedRecognizer()
    for msg in [
        "比特币现在多少钱",
        "跑一遍经典流水线",
        "深度分析以太坊",
        "g007 bond",
        "a3 paper",
    ]:
        result = rec.recognize(IntentInput(user_message=msg))
        assert (
            result.intent_type != "EVOLUTION_PROMOTION"
        ), f"误伤：'{msg}' 被识别为 EVOLUTION_PROMOTION"


def test_intent_engine_to_plan_promotion():
    """6. 端到端：IntentEngine → GraphPlanner → 选出 G3_promotion_gate"""
    from dreamos.core.sense import IntentEngine  # noqa: I001
    from dreamos.core.arrange import GraphPlanner
    from dreamos.capabilities.trading.nodes import register_all
    from dreamos.registry import get_default_registry
    from dreamos.shared.state import State

    # 注册节点
    reg = get_default_registry()
    register_all(reg)

    # 意图识别
    engine = IntentEngine(budget_mode="lean", use_llm_based=False)
    result = engine.recognize(user_message="提交晋级申请，把这个提案晋级到 G1")
    assert (
        result.intent_type == "EVOLUTION_PROMOTION"
    ), f"识别为 {result.intent_type}, 期望 EVOLUTION_PROMOTION"
    assert (
        result.recommended_chain == "EVOLUTION_PROMOTION"
    ), f"recommended_chain={result.recommended_chain}, 期望 EVOLUTION_PROMOTION"

    # 图规划
    state = State()
    state.intent = (
        result.to_dict()
        if hasattr(result, "to_dict")
        else {
            "intent_type": result.intent_type,
            "recommended_chain": result.recommended_chain,
            "base_chain": result.base_chain,
            "confidence": result.confidence,
        }
    )
    planner = GraphPlanner(registry=reg)
    plan = planner.plan(state)
    assert (
        plan.planned_chain == "EVOLUTION_PROMOTION"
    ), f"planned_chain={plan.planned_chain}, 期望 EVOLUTION_PROMOTION"
    selected_ids = [m.node_id for m in plan.selected_nodes]
    assert (
        "G3_promotion_gate" in selected_ids
    ), f"计划缺少 G3_promotion_gate, selected={selected_ids}"


if __name__ == "__main__":
    """手动运行所有测试"""
    test_funcs = [
        test_promotion_in_intent_types,
        test_promotion_definition,
        test_promotion_in_intent_chain_map,
        test_rule_based_recognizer_promotion_marker,
        test_promotion_no_false_positive,
        test_intent_engine_to_plan_promotion,
    ]
    passed = 0
    failed = 0
    for tf in test_funcs:
        try:
            tf()
            print(f"  PASS {tf.__name__}")
            passed += 1
        except Exception as e:
            print(f"  FAIL {tf.__name__}: {e}")
            failed += 1
    print(f"\n结果: {passed} passed, {failed} failed (RED 阶段期望全 FAIL)")
