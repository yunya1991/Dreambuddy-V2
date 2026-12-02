"""event_scope_tier — 事件作用域分层与权重（传统金融事件分类 → 29 权重）。

RESEARCH: docs/RESEARCH-事件作用域分层与权重-v0.1.md §2-§4

用户口述框架（2026-12-02，逐条映射，不做改写）：

    宏观全局性   影响全球资产（美联储加息/降息、CPI 等衍生数据）         tier=4
    地缘/系统性  战争、中美博弈、中美宏观政策、系统性救市                 tier=5（最高）
    宏观局部     单一赛道政策（加密政策、AI、存储、USDT 供应量）          tier=3
    微观局部     资金流（BTC 现货 ETF、巨鲸、持仓变化）                   tier=2
    个别项目     公司财报、并购、回购、产品发布                           tier=1
    评价预测     分析师/创始人/交易员谈话，仅作情绪特征                   tier=0（权重 0）

消歧（用户示例“韩国救市”同时出现在最高与宏观局部）：
    * 跨资产、跨市场的系统性事件（银行挤兑/主权债务/全球流动性危机）→ tier=5；
    * 单一国家、单一市场的稳定措施（韩国救市、单一交易所救助）       → tier=3；
    * 判据是“是否跨资产系统性”，不是“是否出现‘救市’二字”。

硬边界：
    * 只输出作用域层级/权重/情绪标记，不改方向矩阵、不改门禁语义；
    * 规则缺失/无法识别 → tier=0（情绪档，权重 0），不臆造高分事件；
    * 权重是**事件影响半径**的先验，不是“看涨/看跌”概率。
"""

from __future__ import annotations

from dataclasses import dataclass

from .event_asset_matrix import canonical_event_type

__all__ = [
    "NEUTRAL_SCOPE_FEATURES",
    "SCOPE_FEATURE_NAMES",
    "TIER_NAMES",
    "TIER_WEIGHTS",
    "TIER4_WEIGHTS",
    "EventScope",
    "classify_event",
    "scope_features",
    "scope_weight",
]

# ── 层级与权重 ────────────────────────────────────────────────────

TIER_SENTIMENT = 0
TIER_IDIOSYNCRATIC = 1
TIER_FLOW = 2
TIER_SECTOR = 3
TIER_MACRO = 4
TIER_SYSTEMIC = 5

TIER_NAMES: dict[int, str] = {
    TIER_SENTIMENT: "sentiment_only",
    TIER_IDIOSYNCRATIC: "idiosyncratic",
    TIER_FLOW: "micro_flow",
    TIER_SECTOR: "sector_macro",
    TIER_MACRO: "macro_global",
    TIER_SYSTEMIC: "systemic_geopolitical",
}

# 先验权重（只表达影响半径）：情绪 0 → 地缘/系统性 1.0。
TIER_WEIGHTS: dict[int, float] = {
    TIER_SENTIMENT: 0.00,
    TIER_IDIOSYNCRATIC: 0.25,
    TIER_FLOW: 0.45,
    TIER_SECTOR: 0.65,
    TIER_MACRO: 0.85,
    TIER_SYSTEMIC: 1.00,
}

# tier=4 内部分层权重：同一“宏观全局”不能等价，央行/通胀 > 财政/大宗 > 选举。
TIER4_WEIGHTS: dict[str, float] = {
    "monetary_policy": 0.95,
    "macro_data": 0.88,
    "financial_stability": 0.90,
    "fiscal_policy": 0.85,
    "commodity_supply": 0.85,
    "sovereign_credit": 0.85,
    "market_structure": 0.80,
    "election_politics": 0.75,
}
_HIGH_IMPACT_MACRO_SUBTYPES = frozenset({"cpi_up", "cpi_down", "nfp_up", "nfp_down"})

# 事件类型 → 默认层级；标题关键词只做**向上/向下单级**修正。
_BASE_TIER: dict[str, int] = {
    "geopolitical_conflict": TIER_SYSTEMIC,
    "trade_policy": TIER_SYSTEMIC,
    "sanctions": TIER_SYSTEMIC,
    "monetary_policy": TIER_MACRO,
    "macro_data": TIER_MACRO,
    "fiscal_policy": TIER_MACRO,
    "financial_stability": TIER_MACRO,
    "regulation_enforcement": TIER_SECTOR,
    "crypto_specific": TIER_SECTOR,
    "policy_support": TIER_SECTOR,
    "policy_tightening": TIER_SECTOR,
    "earnings": TIER_IDIOSYNCRATIC,
    "capital_action": TIER_IDIOSYNCRATIC,
    "product_tech": TIER_IDIOSYNCRATIC,
    # v0.5 新增 canonical
    "commodity_supply": TIER_MACRO,
    "sovereign_credit": TIER_MACRO,
    "election_politics": TIER_MACRO,
    "market_structure": TIER_SECTOR,
    "fund_flow": TIER_FLOW,
    "unclassified": TIER_SENTIMENT,
}

# 资金流：ETF 申赎、巨鲸、稳定币供应、持仓变化。先于情绪判断，避免被“预测”误降。
_FLOW_KEYWORDS: tuple[str, ...] = (
    "etf 流入",
    "etf 流出",
    "etf流入",
    "etf流出",
    "净流入",
    "净流出",
    "资金流入",
    "资金流出",
    "资金流",
    "巨鲸",
    "whale",
    "持仓",
    "增持",
    "减持",
    "usdt 供应",
    "usdt供应",
    "稳定币供应",
    "现货 etf",
    "现货etf",
)

# 评价/预测/谈话：只影响情绪，不进入方向/权重。必须先于资金流判断：
# “分析师：ETF 净流入预示上涨”仍是谈话，不是可观测的资金流数据。
_OPINION_STRONG_KEYWORDS: tuple[str, ...] = (
    "分析师",
    "策略师",
    "交易员",
    "创始人",
    "代理人",
    "喊单",
    "喊话",
    "预测",
    "观点",
    "看法",
    "评论",
    "点评",
    "研报",
    "访谈",
    "分析：",
    "分析:",
    "分析称",
    "目标价",
)
# 弱表述词只用于个股/赛道；地缘/制裁保留“政府表示将制裁”这类事实陈述。
_OPINION_SOFT_KEYWORDS: tuple[str, ...] = ("表示", "认为", "预计将")

# 系统性升级词：把宏观/金融稳定抬到 tier=5。
_SYSTEMIC_KEYWORDS: tuple[str, ...] = (
    "系统性",
    "银行挤兑",
    "挤兑",
    "银行倒闭",
    "主权债务",
    "全球流动性",
    "流动性危机",
    "金融危机",
    "雷曼",
    "传染",
    "全面战争",
    "世界大战",
    "核",
)

# 局部/单市场降级词：把金融稳定压到 tier=3（韩国救市等）。
_LOCAL_STABILITY_KEYWORDS: tuple[str, ...] = (
    "韩国",
    "救市",
    "平准基金",
    "国家队",
    "单一市场",
    "本地",
    "地方",
)

_GLOBAL_TRADE_KEYWORDS: tuple[str, ...] = (
    "中美",
    "全球",
    "全面",
    "贸易战",
    "世贸",
    "wto",
    "关税战",
)
_SECTOR_POLICY_KEYWORDS: tuple[str, ...] = (
    "加密",
    "crypto",
    "ai",
    "人工智能",
    "存储",
    "半导体",
    "芯片",
    "行业",
    "赛道",
    "监管框架",
    "法案",
    "牌照",
    "立法",
)
_COMPANY_ACTION_KEYWORDS: tuple[str, ...] = (
    "起诉",
    "罚款",
    "调查",
    "判决",
    "和解",
    "处罚",
    "整改",
)


SCOPE_FEATURE_NAMES: tuple[str, ...] = (
    "event_scope_tier",
    "event_scope_weight",
    "event_scope_sentiment_only",
    "event_scope_effective_strength",
)

# 缺失/无法识别时的中性值：tier=0、weight=0、非情绪标记=0、有效强度=0。
NEUTRAL_SCOPE_FEATURES: dict[str, float] = {
    "event_scope_tier": 0.0,
    "event_scope_weight": 0.0,
    "event_scope_sentiment_only": 0.0,
    "event_scope_effective_strength": 0.0,
}


def _hit(text: str, keywords: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(keyword.lower() in lowered for keyword in keywords)


@dataclass(frozen=True)
class EventScope:
    """单条事件的作用域标签（只表达影响半径）。"""

    event_type: str
    tier: int
    tier_name: str
    weight: float
    reason: str
    sentiment_only: bool
    classified: bool = True
    profile: str = "tier_default"

    def as_features(self, importance: float | None = None) -> dict[str, float]:
        """转特征：tier 归一化到 [0,1]；有效强度 = 权重 × 归档重要度。"""
        tier_norm = round(self.tier / TIER_SYSTEMIC, 6)
        strength = self.weight
        if importance is not None:
            try:
                strength = self.weight * max(0.0, min(1.0, float(importance) / 100.0))
            except (TypeError, ValueError):
                strength = self.weight
        return {
            "event_scope_tier": tier_norm,
            "event_scope_weight": round(self.weight, 6),
            "event_scope_sentiment_only": 1.0 if self.sentiment_only else 0.0,
            "event_scope_effective_strength": round(strength, 6),
        }


def _make(
    event_type: str,
    tier: int,
    reason: str,
    *,
    classified: bool = True,
    weight: float | None = None,
    profile: str = "tier_default",
) -> EventScope:
    tier = max(TIER_SENTIMENT, min(TIER_SYSTEMIC, int(tier)))
    return EventScope(
        event_type=event_type,
        tier=tier,
        tier_name=TIER_NAMES[tier],
        weight=TIER_WEIGHTS[tier] if weight is None else max(0.0, min(1.0, float(weight))),
        reason=reason,
        sentiment_only=tier == TIER_SENTIMENT,
        classified=classified,
        profile=profile,
    )


def classify_event(
    event_type: str,
    sub_type: str | None = None,
    *,
    title: str | None = None,
) -> EventScope:
    """事件类型 + 标题 → 作用域层级/权重（确定性规则，不读外部数据）。

    参数 ``sub_type`` 预留：当前规则不使用，避免把方向子类型误当影响半径。
    """
    raw = str(event_type or "").strip()
    text = str(title or "")
    canonical = canonical_event_type(raw, title=text or None) if raw else "unclassified"

    # 0) 明确无法识别 → 情绪档（权重 0），不臆造。
    if canonical == "unclassified":
        return _make("unclassified", TIER_SENTIMENT, "unknown_event_type", classified=False)

    # 1) 评价/预测/谈话：只在非央行/宏观事件上降为情绪档，避免把央行讲话误杀。
    if canonical not in {"monetary_policy", "macro_data"}:
        weak_allowed = canonical not in {"geopolitical_conflict", "sanctions"}
        if _hit(text, _OPINION_STRONG_KEYWORDS) or (
            weak_allowed and _hit(text, _OPINION_SOFT_KEYWORDS)
        ):
            return _make(canonical, TIER_SENTIMENT, "opinion_keyword")

    # 2) 资金流：ETF/巨鲸/持仓变化，跨事件类型统一降为 tier=2。
    if _hit(text, _FLOW_KEYWORDS):
        return _make(canonical, TIER_FLOW, "flow_keyword")

    base = _BASE_TIER.get(canonical, TIER_SENTIMENT)

    # 3) 地缘/贸易/制裁：全球性维持 tier=5；局部单点降为 tier=3。
    if canonical in {"geopolitical_conflict", "trade_policy", "sanctions"}:
        if canonical == "trade_policy" and not _hit(text, _GLOBAL_TRADE_KEYWORDS):
            return _make(canonical, TIER_SECTOR, "local_trade_policy")
        if canonical == "sanctions" and not _hit(
            text, ("全面", "swift", "主要经济体", "中美", "全球")
        ):
            return _make(canonical, TIER_SECTOR, "targeted_sanctions")
        return _make(canonical, base, "systemic_geopolitical")

    # 4) 货币/宏观数据：紧急/非常规事件升到 tier=5。
    if canonical in {"monetary_policy", "macro_data"}:
        if _hit(text, ("紧急", "非常规", "临时性", "危机", "意外降息", "意外加息")):
            return _make(canonical, TIER_SYSTEMIC, "emergency_macro", profile="emergency_macro")
        if canonical == "monetary_policy":
            return _make(
                canonical,
                TIER_MACRO,
                "global_macro",
                weight=TIER4_WEIGHTS["monetary_policy"],
                profile="central_bank",
            )
        bump = 0.05 if str(sub_type or "") in _HIGH_IMPACT_MACRO_SUBTYPES else 0.0
        return _make(
            canonical,
            TIER_MACRO,
            "global_macro",
            weight=TIER4_WEIGHTS["macro_data"] + bump,
            profile="macro_data",
        )

    # 5) 财政：全国/联邦级 tier=4；地方/专项 tier=3。
    if canonical == "fiscal_policy":
        if _hit(text, ("美国", "联邦", "中国", "中央", "全国", "财政刺激", "预算")):
            return _make(
                canonical,
                TIER_MACRO,
                "national_fiscal",
                weight=TIER4_WEIGHTS["fiscal_policy"],
                profile="national_fiscal",
            )
        return _make(canonical, TIER_SECTOR, "local_fiscal")

    # 6) 金融稳定：系统性 → 5；单一市场救市 → 3（用户“韩国救市”消歧点）。
    if canonical == "financial_stability":
        if _hit(text, _SYSTEMIC_KEYWORDS):
            return _make(canonical, TIER_SYSTEMIC, "systemic_stability")
        if _hit(text, _LOCAL_STABILITY_KEYWORDS):
            return _make(canonical, TIER_SECTOR, "local_stability")
        return _make(
            canonical,
            TIER_MACRO,
            "stability_unclassified",
            weight=TIER4_WEIGHTS["financial_stability"],
            profile="financial_stability",
        )

    # 6.5) v0.5 新增类型：按影响半径细化（不改变旧 15 类规则）。
    if canonical == "commodity_supply":
        if _hit(text, ("opec", "欧佩克", "全球", "供应中断")):
            return _make(
                canonical,
                TIER_MACRO,
                "global_commodity_supply",
                weight=TIER4_WEIGHTS["commodity_supply"],
                profile="global_commodity",
            )
        return _make(canonical, TIER_SECTOR, "local_commodity_supply")

    if canonical == "sovereign_credit":
        if _hit(text, ("主权违约", "违约", "全球", "系统性", "债务危机")):
            return _make(canonical, TIER_SYSTEMIC, "systemic_sovereign_credit")
        return _make(
            canonical,
            TIER_MACRO,
            "sovereign_credit",
            weight=TIER4_WEIGHTS["sovereign_credit"],
            profile="sovereign_credit",
        )

    if canonical == "election_politics":
        if _hit(text, ("美国", "联邦", "全国", "大选")):
            return _make(
                canonical,
                TIER_MACRO,
                "national_election",
                weight=TIER4_WEIGHTS["election_politics"],
                profile="national_election",
            )
        return _make(canonical, TIER_SECTOR, "local_election")

    if canonical == "market_structure":
        if _hit(text, ("熔断", "全市场", "停市", "系统性")):
            return _make(
                canonical,
                TIER_MACRO,
                "market_wide_disruption",
                weight=TIER4_WEIGHTS["market_structure"],
                profile="market_wide",
            )
        return _make(canonical, TIER_SECTOR, "market_structure")

    if canonical == "fund_flow":
        return _make(canonical, TIER_FLOW, "flow_event")

    # 7) 监管：赛道级政策 tier=3；单一公司执法 tier=1。
    if canonical == "regulation_enforcement":
        if _hit(text, _SECTOR_POLICY_KEYWORDS):
            return _make(canonical, TIER_SECTOR, "sector_regulation")
        if _hit(text, _COMPANY_ACTION_KEYWORDS):
            return _make(canonical, TIER_IDIOSYNCRATIC, "company_enforcement")
        return _make(canonical, TIER_SECTOR, "regulation_default")

    # 8) 加密/政策支持/收紧：赛道级 tier=3。
    if canonical in {"crypto_specific", "policy_support", "policy_tightening"}:
        return _make(canonical, TIER_SECTOR, "sector_policy")

    # 9) 财报/资本动作/产品：个别公司 tier=1。
    return _make(canonical, base, "idiosyncratic")


def scope_weight(
    event_type: str,
    sub_type: str | None = None,
    *,
    title: str | None = None,
) -> float:
    """便捷入口：只取权重。"""
    return classify_event(event_type, sub_type, title=title).weight


def scope_features(
    event_type: str,
    sub_type: str | None = None,
    *,
    title: str | None = None,
    importance: float | None = None,
) -> dict[str, float]:
    """便捷入口：直接得到特征字典（缺失字段由规则兜底为中性值）。"""
    scope = classify_event(event_type, sub_type, title=title)
    features = dict(NEUTRAL_SCOPE_FEATURES)
    features.update(scope.as_features(importance=importance))
    return features
