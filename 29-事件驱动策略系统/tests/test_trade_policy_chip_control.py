"""test_trade_policy_chip_control.py — P0 RED：芯片管制类新闻判定为 trade_policy

SPEC: docs/SPEC-29美股子板块细分与事件推演-v0.1.md §7.1 案例 C1
PLAN: docs/PLAN-29美股子板块细分与事件推演-v0.1.md P0-1 / P0-2

背景（真实缺陷）:
    标题「美国会通过芯片管制法案」不含原有关键词
    （关税/贸易战/出口管制/实体清单/反倾销/贸易协议），
    却含 ``product_tech`` 的「芯片」，于是被判成产品事件；
    ``infer_sub_type(product_tech)`` 无「发布/新品/供应」→ None
    → ``is_tighten_only=True`` → 全桶方向 0 → 前端显示「美股无影响」。

本文件为 RED 阶段：P0-1/P0-2 未修复时以下用例失败。

约束:
    - 只补「芯片管制 / 半导体管制 / 技术管制 / 管制法案 / 出口限制 / 技术封锁」
      这类**组合词**，禁止把「芯片」单字加入 ``trade_policy``，
      否则所有芯片产品新闻都会被误判为贸易政策；
    - 「取消/豁免/下调」等缓和词优先于「管制/限制」，不得把取消管制判成升级。
"""

from __future__ import annotations  # noqa: I001

import pytest


def _matrix():
    import event_driven.event_asset_matrix as m

    return m


# ================================================================
# A. canonical 归一：芯片管制类 → trade_policy
# ================================================================


@pytest.mark.parametrize(
    "title",
    [
        "美国会通过芯片管制法案",
        "美国众议院通过芯片管制法案，限制对华出口",
        "美方收紧半导体管制，多家企业被列入实体清单",
        "美国拟立法实施技术管制，波及AI芯片",
        "美国扩大芯片出口限制范围",
        "美商务部宣布对华技术封锁新规",
        "管制法案落地，半导体供应链承压",
    ],
)
def test_chip_control_news_maps_to_trade_policy(title):
    m = _matrix()
    assert m.canonical_event_type("macro_other", topic="other", title=title) == "trade_policy"


# ================================================================
# B. sub_type：管制类 → escalation；缓和类 → relief
# ================================================================


@pytest.mark.parametrize(
    "title",
    [
        "美国会通过芯片管制法案",
        "美国扩大芯片出口限制范围",
        "美方收紧半导体管制",
        "技术封锁新规落地",
    ],
)
def test_chip_control_sub_type_is_escalation(title):
    m = _matrix()
    assert m.canonical_event_type("macro_other", topic="other", title=title) == "trade_policy"
    assert m.infer_sub_type("trade_policy", title) == "escalation"


@pytest.mark.parametrize(
    "title",
    [
        "美国取消部分芯片出口限制",
        "美方豁免半导体管制",
        "美国下调芯片关税",
    ],
)
def test_chip_control_relief_takes_priority(title):
    m = _matrix()
    assert m.canonical_event_type("macro_other", topic="other", title=title) == "trade_policy"
    assert m.infer_sub_type("trade_policy", title) == "relief"


# ================================================================
# C. 回归：不得误伤纯产品/行情新闻
# ================================================================


@pytest.mark.parametrize(
    "title",
    [
        "英伟达发布新一代AI芯片",
        "AMD推出新款GPU芯片",
        "芯片股集体大涨，费城半导体指数创新高",
        "台积电3nm产能满载",
        "存储芯片涨价，美光上调指引",
        "美国得克萨斯州向特斯拉提供4000万美元半导体创新基金拨款",
        "晶圆代工产能利用率回升至九成",
        "芯片出口数据好于预期",
    ],
)
def test_non_policy_chip_news_not_misclassified(title):
    """P0 只保证「不被误判为贸易政策」，不改变其原有归类。"""
    m = _matrix()
    assert m.canonical_event_type("macro_other", topic="other", title=title) != "trade_policy"


@pytest.mark.parametrize(
    "title",
    [
        "英伟达发布新一代AI芯片",
        "AMD推出新款GPU芯片",
    ],
)
def test_pure_product_news_stays_product_tech(title):
    m = _matrix()
    assert m.canonical_event_type("macro_other", topic="other", title=title) == "product_tech"


# ================================================================
# D. 方向落地：trade_policy.escalation 对美股三桶为负
# ================================================================


def test_trade_escalation_directions_unchanged():
    m = _matrix()
    dirs = m.class_directions("trade_policy", "escalation")
    assert dirs["us_stock"] == -2
    assert dirs["us_index"] == -2
    assert dirs["us_etf"] == -1
    assert m.is_tighten_only("trade_policy", "escalation") is False


# ================================================================
# E. 覆盖上游 raw 误标（回放发现：raw 映射优先级高于标题关键词）
# ================================================================


@pytest.mark.parametrize(
    "raw,title",
    [
        ("product", "美国众议院通过芯片出口管制法案"),
        ("corporate.operations.product", "美国参议院一致通过芯片出口管制法案"),
        ("regulatory", "美参议院通过一项强有力的出口管制方案"),
        ("regulatory.enforcement", "美国将三家日本公司列入实体清单"),
        ("regulatory", "欧盟对华硅锰钢丝作出反倾销终裁"),
        ("product_tech", "白宫为关税方案留了后手"),
        # 2026-12-22 云端真实事件回归：《芯片安全法案》未枚举写法
        ("product", "美国参议员科顿：参议院已通过《芯片安全法案》"),
        ("asw", "美国参议员科顿：参议院已通过《芯片安全法案》"),
        ("product", "美参议院通过芯片法案，限制对华技术输出"),
    ],
)
def test_strong_trade_policy_title_overrides_raw(raw, title):
    m = _matrix()
    assert m.canonical_event_type(raw, topic="other", title=title) == "trade_policy"


def test_chip_safety_act_sub_type_is_escalation():
    m = _matrix()
    title = "美国参议员科顿：参议院已通过《芯片安全法案》"
    assert m.canonical_event_type("product", topic="other", title=title) == "trade_policy"
    assert m.infer_sub_type("trade_policy", title) == "escalation"


@pytest.mark.parametrize(
    "raw,title,expected",
    [
        ("product", "英伟达发布新一代AI芯片", "product_tech"),
        ("earnings", "存储芯片涨价，美光上调指引", "earnings"),
        ("regulatory", "英伟达遭欧盟反垄断调查", "regulation_enforcement"),
        ("macro_other", "调查显示关税对消费价格影响有限", "unclassified"),
    ],
)
def test_strong_override_does_not_overreach(raw, title, expected):
    m = _matrix()
    assert m.canonical_event_type(raw, topic="other", title=title) == expected


# ================================================================
# F. 回放补齐：反倾销/贸易协议停滞 → escalation（原先 sub_type=None → tighten_only）
# ================================================================


@pytest.mark.parametrize(
    "title",
    [
        "巴西对原产于中俄的盘条作出反倾销终裁",
        "欧盟对华硅锰钢丝作出反倾销终裁",
        "欧盟对涉华聚四亚甲基醚二醇发起反倾销调查",
        "欧盟对原产于中国的钢制风塔发起第一次反倾销日落复审调查",
        "英国与特朗普达成的贸易协议在多个关键领域已陷入停滞",
    ],
)
def test_antidumping_and_stalled_deal_are_escalation(title):
    m = _matrix()
    assert m.infer_sub_type("trade_policy", title) == "escalation"
