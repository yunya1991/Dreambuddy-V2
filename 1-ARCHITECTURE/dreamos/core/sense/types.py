"""
DreamOS S层 — 类型定义

设计原则:
    - 类型是 S 层的公共语言，所有 recognizer/engine 共享
    - 类型简单、序列化友好，便于跨层传递
    - 与 6 种标准意图类型对齐

核心类型:
    - IntentType     意图类型枚举（6 种 + 可扩展）
    - IntentResult   意图识别结果（S 层最终输出）
    - IntentInput    意图识别输入（多源输入）
    - RecognizerResult  单个识别器的结果
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

# ============================================================
# 意图类型
# ============================================================


class IntentType(str, Enum):
    """标准意图类型

    分为两大类：
    1. 通用用户意图（用户交互层）— market_query/execute_trade/strategy_verify/scenario_sim/simple_qa
    2. 交易策略意图（A 层编排层）— trend_following/mean_reversion/fundamental_play/breakout/knowledge_match/deep_analysis

    通用意图由 L1 规则/L4 LLM 直接识别；策略意图由市场数据打分或通用意图的子分类得出。
    """

    # ── 通用用户意图 ──
    MARKET_QUERY = "MARKET_QUERY"  # 行情查询（价格/仓位/余额等数据点）
    EXECUTE_TRADE = "EXECUTE_TRADE"  # 执行交易（开仓/平仓/加减仓）
    STRATEGY_VERIFY = "STRATEGY_VERIFY"  # 策略验证（回测/有效性评估）
    SCENARIO_SIM = "SCENARIO_SIM"  # 情景推演（假设/压力测试）
    SIMPLE_QA = "SIMPLE_QA"  # 简单问答（闲聊/概念解释）
    # ── 交易策略意图 ──
    TREND_FOLLOWING = "TREND_FOLLOWING"  # 趋势跟随
    MEAN_REVERSION = "MEAN_REVERSION"  # 均值回归
    FUNDAMENTAL_PLAY = "FUNDAMENTAL_PLAY"  # 基本面驱动
    BREAKOUT = "BREAKOUT"  # 突破
    KNOWLEDGE_MATCH = "KNOWLEDGE_MATCH"  # 知识库匹配
    DEEP_ANALYSIS = "DEEP_ANALYSIS"  # A系列深度分析
    CLASSIC_PIPELINE = "CLASSIC_PIPELINE"  # 经典交易流水线 C0-C8
    EVOLUTION_PROMOTION = "EVOLUTION_PROMOTION"  # 进化提案晋级（治理环，G0→G4 门禁链）
    UNCERTAIN = "UNCERTAIN"  # 不确定/需要澄清

    @classmethod
    def all_types(cls) -> List[str]:
        return [t.value for t in cls if t != cls.UNCERTAIN]


# 可扩展的自定义意图类型注册表
_custom_intent_types: Dict[str, Dict[str, Any]] = {}


def register_intent_type(type_id: str, definition: Dict[str, Any]) -> bool:
    """注册自定义意图类型

    Args:
        type_id: 意图类型 ID（全大写）
        definition: 定义（name / description / chain / priority / keywords）

    Returns:
        是否注册成功
    """
    if not type_id or not definition:
        return False
    _custom_intent_types[type_id] = definition
    return True


def get_intent_definition(intent_type: str) -> Dict[str, Any]:
    """获取意图类型定义"""
    # 标准意图
    standard = {
        # ── 通用用户意图 ──
        "MARKET_QUERY": {
            "name": "行情查询",
            "description": "查询价格/仓位/余额等数据点，零编排直答",
            "chain": "S0",
            "priority": 1,
            "keywords": [
                "价格",
                "多少钱",
                "现价",
                "报价",
                "行情",
                "多少",
                "查询",
                "查一下",
                "看看",
                "现在",
                "当前",
                "实时",
                "最新",
                "仓位",
                "持仓",
                "余额",
                "保证金",
                "资金费率",
                "费率",
                "爆仓价",
                "强平价",
                "market",
                "price",
                "quote",
                "ticker",
            ],
        },
        "EXECUTE_TRADE": {
            "name": "执行交易",
            "description": "开仓/平仓/加减仓等交易操作",
            "chain": "S",
            "priority": 1,
            "keywords": [
                "开仓",
                "下单",
                "买入",
                "卖出",
                "做多",
                "做空",
                "加仓",
                "减仓",
                "平仓",
                "执行交易",
                "立即交易",
                "入场",
                "出场",
                "建仓",
                "补仓",
                "抄底",
                "逃顶",
                "buy",
                "sell",
                "execute",
                "place order",
            ],
        },
        "STRATEGY_VERIFY": {
            "name": "策略验证",
            "description": "回测/策略有效性评估/信号质量检验",
            "chain": "S",
            "priority": 2,
            "keywords": [
                "回测",
                "策略验证",
                "验证策略",
                "测试策略",
                "检验策略",
                "策略有效性",
                "策略质量",
                "信号质量",
                "信号验证",
                "策略评估",
                "评估策略",
                "backtest",
                "validate strategy",
                "strategy validation",
            ],
        },
        "SCENARIO_SIM": {
            "name": "情景推演",
            "description": "假设情景/压力测试/极端行情推演",
            "chain": "S",
            "priority": 2,
            "keywords": [
                "情景",
                "假设",
                "如果",
                "推演",
                "模拟",
                "极端行情",
                "压力测试",
                "最坏情况",
                "最好情况",
                "敏感性分析",
                "scenario",
                "hypothetical",
                "simulation",
            ],
        },
        "SIMPLE_QA": {
            "name": "简单问答",
            "description": "闲聊/概念解释/通用问答",
            "chain": "S0",
            "priority": 9,
            "keywords": [
                "是什么",
                "什么是",
                "怎么理解",
                "解释一下",
                "介绍",
                "聊聊",
                "你好",
                "谢谢",
                "help",
            ],
        },
        # ── 交易策略意图 ──
        "TREND_FOLLOWING": {
            "name": "趋势跟随",
            "description": "识别趋势行情，顺势操作",
            "chain": "A",
            "priority": 1,
            "keywords": [
                "趋势",
                "trend",
                "均线",
                "ma",
                "ema",
                "突破趋势",
                "顺势",
                "做多",
                "趋势跟随",
                "多头",
                "空头",
            ],
        },
        "MEAN_REVERSION": {
            "name": "均值回归",
            "description": "识别超买超卖，逆向操作",
            "chain": "A",
            "priority": 2,
            "keywords": [
                "均值回归",
                "超买超卖",
                "超买",
                "超卖",
                "回调",
                "反弹",
                "rsi",
                "布林",
                "boll",
                "逆向",
                "做空",
                "抄底",
            ],
        },
        "FUNDAMENTAL_PLAY": {
            "name": "基本面驱动",
            "description": "基于新闻/资金流/链上数据驱动",
            "chain": "F",
            "priority": 3,
            "keywords": ["新闻", "news", "资金", "funding", "链上", "onchain", "宏观"],
        },
        "BREAKOUT": {
            "name": "突破",
            "description": "识别关键位突破",
            "chain": "C",
            "priority": 2,
            "keywords": ["突破", "breakout", "阻力", "支撑", "新高", "新低"],
        },
        "KNOWLEDGE_MATCH": {
            "name": "知识库匹配",
            "description": "从历史模式/知识库中匹配",
            "chain": "A",
            "priority": 4,
            "keywords": ["模式", "历史", "教训", "lesson", "记忆"],
        },
        "DEEP_ANALYSIS": {
            "name": "深度分析(A系列)",
            "description": "A系列深度分析任务，委托 Hermes 大模型 SKILL 桥接执行（A0矛盾论/A1深度调研/A2第一性原理）",
            "chain": "A",
            "priority": 1,
            "keywords": [
                "深度分析",
                "深度调研",
                "深度报告",
                "调研报告",
                "战略分析",
                "战略研究",
                "a系列",
                "a链",
                "a0",
                "a1",
                "a2",
                "a3",
                "矛盾论",
                "矛盾分析",
                "主要矛盾",
                "第一性原理",
                "六因子",
            ],
        },
        "CLASSIC_PIPELINE": {
            "name": "经典交易流水线",
            "description": "C0-C8 八阶段经典交易流水线：环境扫描→品种筛选→信号识别→回测验证→风险评估→参数优化→计划生成→执行监控→绩效归因",
            "chain": "C_CLASSIC",
            "priority": 1,
            "keywords": [
                "经典流水线",
                "classic pipeline",
                "c0-c8",
                "c0c8",
                "八阶段流水线",
                "八阶段",
                "经典交易",
                "经典管线",
            ],
        },
        "EVOLUTION_PROMOTION": {
            "name": "进化提案晋级",
            "description": "进化提案 G0→G4 晋级门禁链：G3_promotion_gate 调 45 evalctl promotion（不可跳级、G2 起人确认）",
            "chain": "EVOLUTION_PROMOTION",
            "priority": 1,
            "keywords": [
                "晋级",
                "晋级申请",
                "晋级评估",
                "晋级提案",
                "提案晋级",
                "晋级门禁",
                "进化提案",
                "晋级到",
                "promotion gate",
            ],
        },
        "UNCERTAIN": {
            "name": "不确定",
            "description": "需要更多信息或澄清",
            "chain": "",
            "priority": 99,
            "keywords": [],
        },
    }

    if intent_type in standard:
        return standard[intent_type]
    if intent_type in _custom_intent_types:
        return _custom_intent_types[intent_type]
    return standard["UNCERTAIN"]


# ============================================================
# 意图识别输入
# ============================================================


@dataclass
class IntentInput:
    """意图识别输入 — 多源数据的统一封装

    所有识别器都接收 IntentInput，按需读取自己关心的字段。
    """

    # 自然语言输入（可选）
    user_message: Optional[str] = None

    # 市场数据
    market: Optional[Dict[str, Any]] = None

    # 外部信号
    signals: Optional[List[Dict[str, Any]]] = None

    # 记忆/历史
    memory: Optional[Dict[str, Any]] = None
    recent_decisions: Optional[List[Dict[str, Any]]] = None

    # 知识库命中
    knowledge_hits: Optional[List[Dict[str, Any]]] = None

    # 上下文
    context: Dict[str, Any] = field(default_factory=dict)

    # 标的信息
    symbol: str = "BTC-USDT"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "user_message": self.user_message,
            "market": self.market,
            "signals": self.signals,
            "memory": self.memory,
            "recent_decisions": self.recent_decisions,
            "knowledge_hits": self.knowledge_hits,
            "context": self.context,
            "symbol": self.symbol,
        }


# ============================================================
# 单个识别器的结果
# ============================================================


@dataclass
class RecognizerResult:
    """单个识别器的识别结果

    多个识别器的结果会被融合为最终 IntentResult。
    """

    recognizer: str  # 识别器名称
    intent_type: str  # 识别出的意图类型
    confidence: float = 0.0  # 0-1
    rationale: str = ""  # 理由
    base_chain: List[str] = field(default_factory=list)  # 推荐主链
    extend_nodes: List[str] = field(default_factory=list)  # 扩展节点
    context: Dict[str, Any] = field(default_factory=dict)  # 额外上下文
    latency_ms: float = 0.0
    tokens_used: int = 0
    level: str = "local"  # local / llm / hybrid


# ============================================================
# 最终意图结果（S 层输出）
# ============================================================


@dataclass
class IntentResult:
    """S 层最终输出 — 意图识别结果

    这是 S 层传给 A 层的核心数据结构。
    """

    intent_type: str = IntentType.UNCERTAIN.value
    confidence: float = 0.0

    # 链路建议
    recommended_chain: str = ""  # 推荐主链 (A/C/F)
    base_chain: List[str] = field(default_factory=list)
    extend_nodes: List[str] = field(default_factory=list)

    # 解释
    rationale: str = ""
    recognizers_used: List[str] = field(default_factory=list)

    # 上下文（传给下游层）
    context: Dict[str, Any] = field(default_factory=dict)

    # 统计
    total_tokens: int = 0
    total_latency_ms: float = 0.0
    level: str = "local"  # local / llm / hybrid / fallback

    # 澄清相关
    clarify_needed: bool = False
    clarify_question: Optional[str] = None
    clarify_options: Optional[List[Dict[str, Any]]] = None

    # 复杂度分级（PROP-20260829D Phase 1，零 Token 规则分类）
    # T0 简单查询 / T1 单域问题(默认) / T2 多域战略 / T3 深度研究
    complexity_tier: Optional[str] = None
    complexity_rationale: str = ""

    # 元信息
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "intent_type": self.intent_type,
            "confidence": self.confidence,
            "recommended_chain": self.recommended_chain,
            "base_chain": self.base_chain,
            "extend_nodes": self.extend_nodes,
            "rationale": self.rationale,
            "recognizers_used": self.recognizers_used,
            "context": self.context,
            "total_tokens": self.total_tokens,
            "total_latency_ms": self.total_latency_ms,
            "level": self.level,
            "clarify_needed": self.clarify_needed,
            "clarify_question": self.clarify_question,
            "clarify_options": self.clarify_options,
            "complexity_tier": self.complexity_tier,
            "complexity_rationale": self.complexity_rationale,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "IntentResult":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
