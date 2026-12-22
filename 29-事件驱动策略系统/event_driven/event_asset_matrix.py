"""event_asset_matrix — 事件类型 × 资产类别敞口桶矩阵（29 二层门禁）。

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.0
RESEARCH: docs/RESEARCH-事件类型与资产类别映射-v0.1.md §3-§8

职责：
    1. 把 39/29 的原始事件类型归一化为 canonical；
    2. 用关键词推断 sub_type（缺失返回 None → 触发"只收紧"降级）；
    3. 提供 ``sign(event_type, sub_type, bucket)`` 与 ``class_directions``；
    4. 解析作用域：``scope=macro`` 广播，``scope=single`` 只作用命中 symbol；
    5. ``bucket_of(symbol)`` 把上游标的池映射到 29 的 12 个敞口桶；40 仅作为上游分类来源之一。

硬边界：矩阵只表达方向（-2..+2），不表达仓位/价格；不含任何开仓语义。
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "CANONICAL_EVENT_TYPES",
    "EXPOSURE_BUCKETS",
    "EVENT_ASSET_MATRIX",
    "canonical_event_type",
    "infer_sub_type",
    "is_cryptography_risk",
    "cryptography_risk_severity",
    "sign",
    "class_directions",
    "is_tighten_only",
    "is_idiosyncratic",
    "resolve_targets",
    "bucket_of",
]

# ── 常量 ──────────────────────────────────────────────────────────

CANONICAL_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "geopolitical_conflict",
        "trade_policy",
        "sanctions",
        "monetary_policy",
        "macro_data",
        "fiscal_policy",
        "earnings",
        "regulation_enforcement",
        "financial_stability",
        "crypto_specific",
        "capital_action",
        "product_tech",
        "policy_support",
        "policy_tightening",
        # v0.5 新增：传统金融分类补全
        "commodity_supply",
        "sovereign_credit",
        "election_politics",
        "market_structure",
        "fund_flow",
        "unclassified",
    }
)

# 29 的 12 个敞口桶：新增 cn_equity（A 股）；crypto 按弹性拆两层（L1/L2 与 L3/L4）
EXPOSURE_BUCKETS: tuple[str, ...] = (
    "us_index",
    "us_stock",
    "us_etf",
    "rates_credit",
    "fx",
    "precious_metal",
    "energy",
    "industrial_metal",
    "crypto_l1l2",
    "crypto_l3l4",
    "apac_index",
    "cn_equity",
)

_IDIOSYNCRATIC_EVENT_TYPES = frozenset({"earnings", "capital_action", "product_tech"})

# 39/29 旧类型 → canonical
_LEGACY_EVENT_TYPES: dict[str, str] = {
    "rate_decision": "monetary_policy",
    "fomc": "monetary_policy",
    "fed_speech": "monetary_policy",
    "cpi": "macro_data",
    "nfp": "macro_data",
    "ppi": "macro_data",
    "earnings": "earnings",
    "guidance": "earnings",
    "regulatory": "regulation_enforcement",
    "legal": "regulation_enforcement",
    "sec_deadline": "regulation_enforcement",
    "congressional_hearing": "regulation_enforcement",
    "mna": "capital_action",
    "buyback": "capital_action",
    "dividend": "capital_action",
    "product": "product_tech",
    "tech_upgrade": "product_tech",
    "policy_support": "policy_support",
    "policy_tightening": "policy_tightening",
    # v0.5 新增 canonical 的旧标签归一化
    "opec": "commodity_supply",
    "eia": "commodity_supply",
    "commodity": "commodity_supply",
    "sovereign": "sovereign_credit",
    "credit_rating": "sovereign_credit",
    "election": "election_politics",
    "politics": "election_politics",
    "index_rebalance": "market_structure",
    "market_structure": "market_structure",
    "trading_halt": "market_structure",
    "etf_flow": "fund_flow",
    "fund_flow": "fund_flow",
    "whale": "fund_flow",
}

# 39 新标签的二级/三级前缀（如 macro.monetary.rate_decision）→ canonical
_DOTTED_EVENT_TYPES: dict[str, str] = {
    "macro.monetary": "monetary_policy",
    "macro.rates": "monetary_policy",
    "macro.inflation": "macro_data",
    "macro.labor": "macro_data",
    "macro.growth": "macro_data",
    "macro.policy": "fiscal_policy",
    "macro.fiscal": "fiscal_policy",
    "macro.financial_stability": "financial_stability",
    "geo.trade": "trade_policy",
    "geo.conflict": "geopolitical_conflict",
    "geo.politics": "geopolitical_conflict",
    "geo.sanctions": "sanctions",
    "geo.election": "election_politics",
    "commodity.supply": "commodity_supply",
    "commodity.energy": "commodity_supply",
    "macro.sovereign": "sovereign_credit",
    "macro.credit": "sovereign_credit",
    "market.structure": "market_structure",
    "market.rebalance": "market_structure",
    "flow.etf": "fund_flow",
    "flow.fund": "fund_flow",
    "flow.whale": "fund_flow",
    "corporate.earnings": "earnings",
    "corporate.capital": "capital_action",
    "corporate.analyst": "capital_action",
    "corporate.operations": "product_tech",
    "regulatory.policy": "regulation_enforcement",
    "regulatory.enforcement": "regulation_enforcement",
    "crypto.regulation": "crypto_specific",
    "crypto.security": "crypto_specific",
    "tech.semiconductor": "product_tech",
    "tech.ai": "product_tech",
    "policy.support": "policy_support",
    "policy.stabilize": "policy_support",
    "policy.relief": "policy_support",
    "policy.tightening": "policy_tightening",
    "policy.crackdown": "policy_tightening",
}

# 贸易政策强术语：标题命中即判 trade_policy，并**覆盖**上游 raw 的误标
# （回放 2026-12-22：raw 映射优先级高于标题关键词，导致「众议院通过芯片出口管制法案」
#  被 raw=product/regulatory 定型为产品/监管事件 → sub_type=None → tighten_only → 全桶 0）
_TRADE_POLICY_TERMS: tuple[str, ...] = (
    "关税",
    "贸易战",
    "出口管制",
    "实体清单",
    "反倾销",
    "贸易协议",
    "芯片管制",
    "半导体管制",
    "技术管制",
    "管制法案",
    "出口限制",
    "技术封锁",
    "芯片禁令",
    "芯片安全法案",
    "芯片法案",
    "半导体法案",
)

# 组合判定：芯片类主语 + 政策动作（覆盖《芯片安全法案》等未枚举写法）。
# 刻意不含「出口」「审查」单字，避免「芯片出口数据」「芯片并购审查」被误判为贸易政策。
_CHIP_SUBJECTS: tuple[str, ...] = ("芯片", "半导体", "晶圆", "光刻")
_POLICY_ACTIONS: tuple[str, ...] = ("法案", "管制", "禁令", "封锁", "反倾销", "反补贴")

# 关键词兜底（顺序即优先级：政策 > 制裁 > 贸易 > 地缘 > 财政 > 金融稳定 > 加密 > 货币 > 数据 > 财报 > 监管 > 资本 > 产品）
_KEYWORD_EVENT_TYPES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "policy_tightening",
        ("监管收紧", "政策收紧", "去杠杆", "两融", "保证金比例", "专项整顿", "crackdown"),
    ),
    (
        "policy_support",
        (
            "国常会",
            "国务院常务会议",
            "稳市场",
            "稳市",
            "国家队",
            "平准基金",
            "汇金",
            "政策底",
            "政策支持",
            "维稳",
            "policy support",
            "plunge protection",
        ),
    ),
    ("sanctions", ("制裁", "禁运", "swift", "资产冻结", "冻结资产")),
    ("trade_policy", _TRADE_POLICY_TERMS),
    (
        "geopolitical_conflict",
        ("战争", "军事冲突", "空袭", "导弹", "入侵", "封锁", "停火", "袭击", "地缘"),
    ),
    (
        "market_structure",
        (
            "指数再平衡",
            "再平衡",
            "期权到期",
            "期权交割",
            "期权结算",
            "停牌",
            "停市",
            "熔断",
            "交易规则",
            "涨跌停",
            "逼空",
            "轧空",
        ),
    ),
    (
        "fund_flow",
        (
            "etf 流入",
            "etf 流出",
            "etf流入",
            "etf流出",
            "etf 申赎",
            "etf申赎",
            "净流入",
            "净流出",
            "资金流入",
            "资金流出",
            "巨鲸",
            "whale",
            "持仓变化",
        ),
    ),
    (
        "commodity_supply",
        ("opec", "欧佩克", "eia", "原油库存", "库存超预期", "减产", "增产", "供应中断"),
    ),
    (
        "sovereign_credit",
        ("主权评级", "信用评级", "主权违约", "主权债务", "主权利差", "cds"),
    ),
    ("election_politics", ("选举", "大选", "组阁", "领导人更替", "政局")),
    ("fiscal_policy", ("财政刺激", "财政", "预算", "债务上限", "减税", "基建", "刺激法案")),
    (
        "financial_stability",
        ("挤兑", "银行倒闭", "违约", "流动性危机", "救助", "救市", "暴雷", "系统性风险"),
    ),
    ("crypto_specific", ("加密货币", "比特币", "稳定币", "链上", "现货etf", "加密")),
    (
        "monetary_policy",
        ("降息", "加息", "美联储", "央行", "利率决议", "点阵图", "缩表", "量化宽松"),
    ),
    ("macro_data", ("cpi", "ppi", "非农", "失业率", "gdp", "pmi", "通胀", "社融")),
    ("earnings", ("财报", "业绩", "指引", "eps", "营收")),
    ("regulation_enforcement", ("sec", "起诉", "调查", "罚款", "监管", "牌照", "判决")),
    ("capital_action", ("收购", "并购", "回购", "分红", "减持", "评级")),
    ("product_tech", ("发布", "新品", "芯片", "算力", "模型")),
)


# ── 密码学安全（2026-12-03 案例，SPEC-29密码学安全事件与摄取健康-v0.1 §3）──
# 强术语：命中即视为密码学安全候选
_CRYPTOGRAPHY_TERMS: tuple[str, ...] = (
    "密码学",
    "格密码",
    "后量子",
    "抗量子",
    "pqc",
    "ml-kem",
    "ml-dsa",
    "加密算法",
    "密码技术",
    "加密技术",
    "cryptographic",
    # 英文（B1 英文 RSS 源 coindesk/decrypt/theblock/bitcoinmag 覆盖）：
    # 名词 cryptography 不包含形容词 cryptographic，须显式列出
    "cryptography",
    "post-quantum",
    "postquantum",
    "quantum-safe",
    "quantum-resistant",
    "encryption standard",
)
# 组合术语：单独「量子」不算，必须同时出现密码/加密/安全语境
_CRYPTOGRAPHY_CONTEXT_TERMS: tuple[str, ...] = ("密码", "加密", "安全")
# 英文「quantum + 密码/加密/安全」语境（与中文「量子」分支对称）
_CRYPTOGRAPHY_EN_CONTEXT_TERMS: tuple[str, ...] = (
    "crypt",
    "encrypt",
    "security",
    "safe",
    "ecc",
    "rsa",
    "pqc",
)
# 升级标记：官方/多机构背书 → 系统性叙事
_CRYPTOGRAPHY_ESCALATION_TERMS: tuple[str, ...] = (
    "联合声明",
    "政府",
    "白宫",
    "官方",
    "监管机构",
    "多国",
    "八家",
    "科技巨头",
    "紧急声明",
    "bsi",
    "nist",
    "国安",
    "财政部",
    "欧盟委员会",
    # 英文官方/多机构背书（仅在已判定为密码学风险的标题内触发，不会误伤普通新闻）
    "nsa",
    "joint statement",
    "federal",
    "security agency",
    "urged",
    "white house",
    "treasury",
    "eu commission",
    "central bank",
    "tech giants",
    "technology giants",
    "consortium",
)


def is_cryptography_risk(title: str | None) -> bool:
    """标题是否指向密码学/量子安全风险。

    强术语（中英）直接命中；或「量子 + 密码/加密/安全语境」（中文 quantum / 英文 quantum 对称）。
    """
    text = str(title or "").lower()
    if not text:
        return False
    if any(term in text for term in _CRYPTOGRAPHY_TERMS):
        return True
    if "量子" in text and any(term in text for term in _CRYPTOGRAPHY_CONTEXT_TERMS):
        return True
    if "quantum" in text and any(term in text for term in _CRYPTOGRAPHY_EN_CONTEXT_TERMS):
        return True
    return False


def cryptography_risk_severity(title: str | None) -> str:
    """密码学事件的标题级基线：有官方/多机构标记 → systemic，否则 narrative。"""
    text = str(title or "").lower()
    if any(term in text for term in _CRYPTOGRAPHY_ESCALATION_TERMS):
        return "systemic"
    return "narrative"


def _row(**values: int) -> dict[str, int]:
    """补齐全部 12 个桶，未显式给出的桶取 0。"""
    return {bucket: int(values.get(bucket, 0)) for bucket in EXPOSURE_BUCKETS}


# ── 矩阵（RESEARCH §4）────────────────────────────────────────────

EVENT_ASSET_MATRIX: dict[str, dict[str, dict[str, int]]] = {
    "geopolitical_conflict": {
        "escalation": _row(
            us_index=-1,
            us_stock=-1,
            us_etf=-1,
            rates_credit=2,
            fx=1,
            precious_metal=2,
            energy=2,
            industrial_metal=-1,
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            apac_index=-1,
            cn_equity=-1,
        ),
        "de_escalation": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            rates_credit=-1,
            fx=-1,
            precious_metal=-1,
            energy=-1,
            industrial_metal=1,
            crypto_l1l2=2,
            crypto_l3l4=2,
            apac_index=1,
            cn_equity=1,
        ),
    },
    "trade_policy": {
        "escalation": _row(
            us_index=-2,
            us_stock=-2,
            us_etf=-1,
            rates_credit=-1,
            fx=1,
            precious_metal=2,
            energy=-1,
            industrial_metal=-2,
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            apac_index=-2,
            cn_equity=-2,
        ),
        "relief": _row(
            us_index=2,
            us_stock=2,
            us_etf=1,
            rates_credit=1,
            fx=-1,
            precious_metal=-1,
            energy=1,
            industrial_metal=2,
            crypto_l1l2=2,
            crypto_l3l4=2,
            apac_index=2,
            cn_equity=2,
        ),
    },
    "sanctions": {
        "new": _row(
            rates_credit=1,
            fx=1,
            precious_metal=1,
            energy=2,
            industrial_metal=-1,
            crypto_l3l4=-1,
            apac_index=-1,
            cn_equity=-1,
        ),
        "relief": _row(
            rates_credit=-1,
            fx=-1,
            precious_metal=-1,
            energy=-2,
            industrial_metal=1,
            crypto_l3l4=1,
            apac_index=1,
            cn_equity=1,
        ),
    },
    "monetary_policy": {
        "easing": _row(
            us_index=2,
            us_stock=2,
            us_etf=2,
            rates_credit=2,
            fx=-1,
            precious_metal=2,
            energy=1,
            industrial_metal=1,
            crypto_l1l2=2,
            crypto_l3l4=2,
            apac_index=2,
            cn_equity=2,
        ),
        "tightening": _row(
            us_index=-2,
            us_stock=-2,
            us_etf=-2,
            rates_credit=-2,
            fx=1,
            # 2026-12-07 用户确认：加息对贵金属利空提升到强档（-1→-2），
            # 使 29 门禁可在方向模式下真正拦多（强度×敏感度≥on）
            precious_metal=-2,
            industrial_metal=-1,
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            apac_index=-2,
            cn_equity=-2,
        ),
        "hike_growth": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            rates_credit=-1,
            fx=1,
            precious_metal=-1,
            energy=1,
            industrial_metal=1,
            apac_index=1,
            cn_equity=1,
        ),
    },
    "macro_data": {
        "cpi_up": _row(
            us_index=-1,
            us_stock=-2,
            us_etf=-1,
            rates_credit=-2,
            fx=1,
            precious_metal=-1,
            industrial_metal=-1,
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            apac_index=-1,
        ),
        "cpi_down": _row(
            us_index=1,
            us_stock=2,
            us_etf=1,
            rates_credit=2,
            fx=-1,
            precious_metal=1,
            industrial_metal=1,
            crypto_l1l2=2,
            crypto_l3l4=2,
            apac_index=1,
        ),
        "nfp_strong": _row(
            us_index=-1,
            us_stock=-1,
            us_etf=-1,
            rates_credit=-2,
            fx=1,
            precious_metal=-1,
            energy=1,
            crypto_l1l2=-1,
            crypto_l3l4=-2,
            apac_index=-1,
        ),
        "nfp_weak": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            rates_credit=2,
            fx=-1,
            precious_metal=1,
            energy=-1,
            crypto_l1l2=1,
            crypto_l3l4=2,
            apac_index=1,
        ),
        # v0.5：macro_data 拆 growth / activity，避免与非农/CPI 共用方向
        "growth_strong": _row(
            us_index=-1,
            us_stock=-1,
            us_etf=-1,
            rates_credit=-2,
            fx=1,
            precious_metal=-1,
            energy=1,
            crypto_l1l2=-1,
            crypto_l3l4=-2,
            apac_index=-1,
        ),
        "growth_weak": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            rates_credit=2,
            fx=-1,
            precious_metal=1,
            energy=-1,
            crypto_l1l2=1,
            crypto_l3l4=2,
            apac_index=1,
        ),
        "activity_strong": _row(
            us_index=-1,
            us_stock=-1,
            us_etf=-1,
            rates_credit=-2,
            fx=1,
            precious_metal=-1,
            energy=1,
            crypto_l1l2=-1,
            crypto_l3l4=-2,
            apac_index=-1,
        ),
        "activity_weak": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            rates_credit=2,
            fx=-1,
            precious_metal=1,
            energy=-1,
            crypto_l1l2=1,
            crypto_l3l4=2,
            apac_index=1,
        ),
    },
    "fiscal_policy": {
        "expansion": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            rates_credit=-2,
            fx=-1,
            precious_metal=1,
            energy=1,
            industrial_metal=1,
            crypto_l1l2=1,
            crypto_l3l4=1,
        ),
        "austerity": _row(
            us_index=-1,
            us_stock=-1,
            us_etf=-1,
            rates_credit=1,
            fx=1,
            precious_metal=-1,
            energy=-1,
            industrial_metal=-1,
            crypto_l1l2=-1,
            crypto_l3l4=-1,
        ),
        "debt_ceiling": _row(
            us_index=-2,
            us_stock=-2,
            us_etf=-2,
            rates_credit=-1,
            precious_metal=2,
            industrial_metal=-1,
            crypto_l1l2=-1,
            crypto_l3l4=-2,
            apac_index=-1,
        ),
    },
    "earnings": {
        "beat": _row(us_stock=2, us_etf=1),
        "miss": _row(us_index=-1, us_stock=-2, us_etf=-1),
        "guidance_cut": _row(us_index=-1, us_stock=-2, us_etf=-1),
    },
    "regulation_enforcement": {
        "restrictive": _row(us_index=-1, us_stock=-1, us_etf=-1, crypto_l1l2=-1, crypto_l3l4=-2),
        "legitimizing": _row(us_stock=1, us_etf=1, precious_metal=-1, crypto_l1l2=2, crypto_l3l4=1),
    },
    "financial_stability": {
        "distress": _row(
            us_index=-2,
            us_stock=-2,
            us_etf=-2,
            rates_credit=2,
            fx=-1,
            precious_metal=2,
            energy=-1,
            industrial_metal=-1,
            # crypto 方向不稳（2022 同跌 vs 2023 反向），按"方向不稳不下注"取 0（2026-11-30 审计）
            apac_index=-1,
            cn_equity=-2,
        ),
        "rescue": _row(
            us_index=2,
            us_stock=2,
            us_etf=2,
            rates_credit=-1,
            precious_metal=-1,
            energy=1,
            industrial_metal=1,
            crypto_l1l2=2,
            crypto_l3l4=2,
            apac_index=2,
            cn_equity=2,
        ),
    },
    "crypto_specific": {
        "etf_approval": _row(us_stock=1, precious_metal=-1, crypto_l1l2=2, crypto_l3l4=1),
        "breach": _row(crypto_l1l2=-2, crypto_l3l4=-2),
        "upgrade": _row(crypto_l1l2=2, crypto_l3l4=2),
        "exchange_distress": _row(crypto_l1l2=-2, crypto_l3l4=-2),
        # 密码学安全：叙事档（单源/学术）只冲击加密；系统档（官方+多机构）加避险先验
        "cryptographic_risk": _row(crypto_l1l2=-1, crypto_l3l4=-2),
        "cryptographic_risk_systemic": _row(
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            precious_metal=1,
        ),
    },
    "capital_action": {
        "mna": _row(us_stock=1),
        "buyback": _row(us_stock=1),
        "dividend": _row(us_stock=1),
        "rating_up": _row(us_stock=1),
        "rating_down": _row(us_stock=-1),
    },
    "product_tech": {
        "launch": _row(us_stock=1, us_etf=1),
        "supply": _row(us_stock=1),
    },
    "policy_support": {
        "emergency": _row(
            us_index=2,
            us_stock=2,
            us_etf=2,
            rates_credit=1,
            fx=-1,
            precious_metal=-1,
            energy=1,
            industrial_metal=1,
            crypto_l1l2=2,
            crypto_l3l4=2,
            apac_index=1,
            cn_equity=2,
        ),
        "stimulus": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            rates_credit=-1,
            fx=-1,
            precious_metal=1,
            energy=1,
            industrial_metal=2,
            crypto_l1l2=1,
            crypto_l3l4=1,
            apac_index=1,
            cn_equity=2,
        ),
        "regulatory_relief": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            crypto_l1l2=1,
            crypto_l3l4=2,
            apac_index=1,
            cn_equity=2,
        ),
    },
    "policy_tightening": {
        "regulatory": _row(
            us_index=-1,
            us_stock=-2,
            us_etf=-1,
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            apac_index=-1,
            cn_equity=-2,
        ),
        "liquidity": _row(
            us_index=-2,
            us_stock=-2,
            us_etf=-2,
            rates_credit=-1,
            fx=1,
            precious_metal=-1,
            industrial_metal=-1,
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            apac_index=-2,
            cn_equity=-2,
        ),
    },
    "commodity_supply": {
        "supply_cut": _row(
            us_index=-1,
            us_stock=-1,
            us_etf=-1,
            rates_credit=-1,
            precious_metal=1,
            energy=2,
            industrial_metal=1,
            crypto_l1l2=-1,
            crypto_l3l4=-1,
            apac_index=-1,
            cn_equity=-1,
        ),
        "supply_increase": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            rates_credit=1,
            precious_metal=-1,
            energy=-2,
            industrial_metal=-1,
            crypto_l1l2=1,
            crypto_l3l4=1,
            apac_index=1,
            cn_equity=1,
        ),
    },
    "sovereign_credit": {
        "downgrade": _row(
            us_index=-2,
            us_stock=-2,
            us_etf=-2,
            rates_credit=-2,
            fx=1,
            precious_metal=2,
            energy=-1,
            industrial_metal=-2,
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            apac_index=-2,
            cn_equity=-2,
        ),
        "upgrade": _row(
            us_index=2,
            us_stock=2,
            us_etf=2,
            rates_credit=2,
            fx=-1,
            precious_metal=-1,
            energy=1,
            industrial_metal=2,
            crypto_l1l2=2,
            crypto_l3l4=2,
            apac_index=2,
            cn_equity=2,
        ),
    },
    "election_politics": {
        "uncertainty": _row(
            us_index=-1,
            us_stock=-1,
            us_etf=-1,
            rates_credit=1,
            fx=1,
            precious_metal=1,
            industrial_metal=-1,
            crypto_l1l2=-1,
            crypto_l3l4=-1,
            apac_index=-1,
            cn_equity=-1,
        ),
        "resolution": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            rates_credit=-1,
            fx=-1,
            precious_metal=-1,
            industrial_metal=1,
            crypto_l1l2=1,
            crypto_l3l4=1,
            apac_index=1,
            cn_equity=1,
        ),
    },
    "market_structure": {
        "disruption": _row(
            us_index=-2,
            us_stock=-2,
            us_etf=-2,
            rates_credit=1,
            fx=1,
            precious_metal=1,
            energy=-1,
            industrial_metal=-1,
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            apac_index=-2,
            cn_equity=-2,
        ),
        "rebalance": _row(
            us_index=-1,
            us_stock=-1,
            us_etf=-1,
            crypto_l1l2=-1,
            crypto_l3l4=-1,
            apac_index=-1,
            cn_equity=-1,
        ),
    },
    "fund_flow": {
        "inflow": _row(
            us_index=1,
            us_stock=1,
            us_etf=1,
            fx=-1,
            precious_metal=1,
            crypto_l1l2=2,
            crypto_l3l4=2,
            apac_index=1,
            cn_equity=1,
        ),
        "outflow": _row(
            us_index=-1,
            us_stock=-1,
            us_etf=-1,
            fx=1,
            precious_metal=-1,
            crypto_l1l2=-2,
            crypto_l3l4=-2,
            apac_index=-1,
            cn_equity=-1,
        ),
    },
    "unclassified": {
        "none": _row(),
    },
}


# ── canonical 映射 ────────────────────────────────────────────────


def _keyword_event_type(title: str, topic: str | None) -> str | None:
    # 先剔除"调查显示/路透调查/景气调查"等问卷语境，避免把 survey 误判为监管调查
    text = _strip_survey(str(title or "").lower())
    if text:
        for event_type, keywords in _KEYWORD_EVENT_TYPES:
            if any(kw in text for kw in keywords):
                return event_type
    if topic in {"geopolitics", "crypto_reg"}:
        return "geopolitical_conflict" if topic == "geopolitics" else "crypto_specific"
    return None


def canonical_event_type(raw: str, *, topic: str | None = None, title: str | None = None) -> str:
    """把 39/29 原始 event_type 归一化为 canonical；无法判定时返回 unclassified。"""
    # 密码学安全优先于上游原始类型：39 常把它标成 other.other / corporate.operations.product
    if is_cryptography_risk(title):
        return "crypto_specific"
    # 贸易政策强术语优先于上游原始类型（2026-12-22 P0）：
    # raw 常把「芯片出口管制法案」标成 product/regulatory，若先走 raw 映射会永久丢失贸易政策语义
    if _is_trade_policy_strong(title):
        return "trade_policy"
    key = str(raw or "").strip().lower()
    if key:
        # 监管政策类 news 需按标题区分"放宽/收紧"，不能一律当监管执法
        if key.startswith("regulatory.policy"):
            if _is_liquidity_relief(title):
                return "policy_support"
            if _is_liquidity_tightening(title):
                return "policy_tightening"

        resolved: str | None = None
        if key in CANONICAL_EVENT_TYPES:
            resolved = key
        elif key in _LEGACY_EVENT_TYPES:
            resolved = _LEGACY_EVENT_TYPES[key]
        else:
            parts = key.split(".")
            for end in range(len(parts), 0, -1):
                prefix = ".".join(parts[:end])
                if prefix in _DOTTED_EVENT_TYPES:
                    resolved = _DOTTED_EVENT_TYPES[prefix]
                    break

        if resolved:
            # 39 会把问卷/调查类新闻误标为 regulatory.enforcement.investigation，
            # 此处用标题语境纠偏为 unclassified（只收紧、不产方向），避免假信号
            if resolved == "regulation_enforcement" and _is_survey_news(title):
                return "unclassified"
            return resolved

    # 问卷/调查类标题在 raw 无法归一化时不产方向（SPEC v0.4 §2 sentiment_only 拒绝）
    if _is_survey_news(title):
        return "unclassified"
    keyword_hit = _keyword_event_type(str(title or ""), topic)
    return keyword_hit or "unclassified"


def _contains(text: str, words: tuple[str, ...]) -> bool:
    return any(word in text for word in words)


# 问卷/调查类语境（"调查"在这些短语中不是监管调查，不能触发 regulation_enforcement）
_SURVEY_PHRASES: tuple[str, ...] = (
    "调查显示",
    "调查结果",
    "调查：",
    "调查:",
    "调查问卷",
    "景气调查",
    "景气展望调查",
    "民意调查",
    "调查负责人",
    "路透调查",
    "路透社调查",
    "据调查",
    "地质调查局",
)

# 杠杆/交易成本类政策词，用于识别"两融保证金/费率"这类宽松或收紧
_LEVERAGE_TERMS: tuple[str, ...] = (
    "保证金",
    "两融",
    "融资余额",
    "融资",
    "费率",
    "印花税",
    "过户费",
    "杠杆率",
)
_POLICY_RELIEF_WORDS: tuple[str, ...] = ("下调", "降低", "降至", "放宽", "放松", "取消", "减免")
_POLICY_TIGHTEN_WORDS: tuple[str, ...] = ("上调", "提高", "收紧", "加征", "恢复")


def _strip_survey(text: str) -> str:
    """移除问卷类短语，保留真实监管调查（如"美联储监察机构调查理事"）。"""
    cleaned = text
    for phrase in _SURVEY_PHRASES:
        cleaned = cleaned.replace(phrase, "")
    return cleaned


def _is_survey_news(title: str | None) -> bool:
    text = str(title or "").lower()
    return any(phrase in text for phrase in _SURVEY_PHRASES)


def _is_trade_policy_strong(title: str | None) -> bool:
    """标题命中贸易政策强术语且非问卷语境 → trade_policy（覆盖上游 raw 误标）。"""
    if _is_survey_news(title):
        return False
    text = _strip_survey(str(title or "").lower())
    if not text:
        return False
    if any(term in text for term in _TRADE_POLICY_TERMS):
        return True
    # 组合判定：芯片类主语 + 政策动作（如《芯片安全法案》）
    return any(s in text for s in _CHIP_SUBJECTS) and any(a in text for a in _POLICY_ACTIONS)


def _is_liquidity_relief(title: str | None) -> bool:
    text = str(title or "").lower()
    return _contains(text, _LEVERAGE_TERMS) and _contains(text, _POLICY_RELIEF_WORDS)


def _is_liquidity_tightening(title: str | None) -> bool:
    text = str(title or "").lower()
    return _contains(text, _LEVERAGE_TERMS) and _contains(text, _POLICY_TIGHTEN_WORDS)


def infer_sub_type(event_type: str, title: str) -> str | None:
    """按关键词推断 sub_type；未命中返回 None（调用方应进入"只收紧"模式）。"""
    text = _strip_survey(str(title or "").lower())
    if not text:
        return None

    if event_type == "policy_support":
        if _contains(
            text, ("国家队", "汇金", "平准基金", "稳市", "稳市场", "救市资金", "入场买入")
        ):
            return "emergency"
        # 两融保证金/交易费率下调 = 监管宽松型支持（如 100%→80% 放杠杆）
        if _contains(text, _LEVERAGE_TERMS) and _contains(text, _POLICY_RELIEF_WORDS):
            return "regulatory_relief"
        if _contains(text, ("减税", "补贴", "产业政策", "专项债", "基建", "刺激")):
            return "stimulus"
        if _contains(text, ("放宽", "放松监管", "牌照", "合规豁免")):
            return "regulatory_relief"
        return None

    if event_type == "policy_tightening":
        if _contains(text, ("两融", "保证金", "去杠杆", "融资余额", "杠杆率")):
            return "liquidity"
        if _contains(text, ("收紧", "整顿", "打击", "处罚", "限制", "禁止")):
            return "regulatory"
        return None

    if event_type == "geopolitical_conflict":
        if _contains(text, ("停火", "和谈", "撤军", "缓和", "降级")):
            return "de_escalation"
        if _contains(text, ("战争", "袭击", "空袭", "升级", "入侵", "冲突")):
            return "escalation"
        return None

    if event_type == "trade_policy":
        if _contains(text, ("取消", "下调", "豁免", "达成协议", "缓和", "休战")):
            return "relief"
        # 2026-12-22 P0：管制/限制/禁令/封锁类 → 升级（「芯片管制法案」等）
        # 反倾销/终裁/贸易协议停滞同样属升级（回放 5806 条中 6 类原为 None → tighten_only）
        if _contains(
            text,
            (
                "关税",
                "贸易战",
                "出口管制",
                "实体清单",
                "管制",
                "限制",
                "禁令",
                "封锁",
                "反倾销",
                "反补贴",
                "终裁",
                "日落复审",
                "停滞",
                "破裂",
                "法案",
            ),
        ):
            return "escalation"
        return None

    if event_type == "sanctions":
        if _contains(text, ("解除", "豁免", "取消制裁")):
            return "relief"
        if _contains(text, ("制裁", "冻结", "禁运", "列入")):
            return "new"
        return None

    if event_type == "monetary_policy":
        if _contains(text, ("降息", "宽松", "降准", "量化宽松", "qe")):
            return "easing"
        if _contains(text, ("加息",)):
            if _contains(text, ("增长", "强劲", "经济过热")):
                return "hike_growth"
            return "tightening"
        if _contains(text, ("紧缩", "缩表", "鹰派")):
            return "tightening"
        return None

    if event_type == "macro_data":
        if _contains(text, ("cpi", "通胀", "pce")):
            if _contains(text, ("低于预期", "回落", "放缓", "下降")):
                return "cpi_down"
            return "cpi_up"
        if "非农" in text:
            if _contains(text, ("超预期", "强劲", "增加", "高于预期")):
                return "nfp_strong"
            return "nfp_weak"
        if _contains(text, ("gdp", "国内生产总值", "经济增速")):
            if _contains(text, ("低于预期", "放缓", "萎缩", "下降", "不及预期")):
                return "growth_weak"
            return "growth_strong"
        if _contains(text, ("pmi", "景气", "工业增加值", "零售销售", "经济活动")):
            if _contains(text, ("低于预期", "回落", "收缩", "放缓", "下降")):
                return "activity_weak"
            return "activity_strong"
        return None

    if event_type == "fiscal_policy":
        if "债务上限" in text:
            return "debt_ceiling"
        if _contains(text, ("刺激", "减税", "基建", "扩张", "增加支出")):
            return "expansion"
        if _contains(text, ("紧缩", "削减", "紧缩财政")):
            return "austerity"
        return None

    if event_type == "earnings":
        if _contains(text, ("下调指引", "预警", "指引下调")):
            return "guidance_cut"
        if _contains(text, ("超预期", "好于预期", "高于预期")):
            return "beat"
        if _contains(text, ("不及预期", "低于预期", "暴雷")):
            return "miss"
        return None

    if event_type == "regulation_enforcement":
        if _contains(text, ("批准", "牌照", "合法", "通过法案", "合规")):
            return "legitimizing"
        if _contains(text, ("起诉", "调查", "罚款", "禁令", "处罚", "判决")):
            return "restrictive"
        return None

    if event_type == "financial_stability":
        if _contains(text, ("救助", "救市", "注资", "兜底")):
            return "rescue"
        if _contains(text, ("挤兑", "违约", "暴雷", "破产", "流动性危机")):
            return "distress"
        return None

    if event_type == "crypto_specific":
        if is_cryptography_risk(title):
            baseline = cryptography_risk_severity(title)
            return "cryptographic_risk_systemic" if baseline == "systemic" else "cryptographic_risk"
        if "etf" in text and _contains(text, ("批准", "通过")):
            return "etf_approval"
        if _contains(text, ("黑客", "被盗", "攻击", "漏洞")):
            return "breach"
        if _contains(text, ("破产", "挤兑", "暂停提现")):
            return "exchange_distress"
        if _contains(text, ("升级", "硬分叉")):
            return "upgrade"
        return None

    if event_type == "capital_action":
        if _contains(text, ("收购", "并购", "合并")):
            return "mna"
        if "回购" in text:
            return "buyback"
        if _contains(text, ("分红", "派息")):
            return "dividend"
        if "上调评级" in text:
            return "rating_up"
        if "下调评级" in text:
            return "rating_down"
        return None

    if event_type == "product_tech":
        if _contains(text, ("发布", "推出", "新品")):
            return "launch"
        if _contains(text, ("供应", "产能", "缺货")):
            return "supply"
        return None

    if event_type == "commodity_supply":
        if _contains(text, ("增产", "库存超预期", "库存增加", "供应恢复", "复产")):
            return "supply_increase"
        if _contains(text, ("减产", "供应中断", "库存下降", "库存减少", "停产")):
            return "supply_cut"
        return None

    if event_type == "sovereign_credit":
        if _contains(text, ("上调", "升级", "展望正面", "展望稳定")):
            return "upgrade"
        if _contains(text, ("下调", "降级", "违约", "利差跳升", "cds 上升", "cds上升")):
            return "downgrade"
        return None

    if event_type == "election_politics":
        if _contains(text, ("胜选", "当选", "赢得", "获胜", "组阁成功", "连任", "尘埃落定")):
            return "resolution"
        if _contains(text, ("选举", "大选", "组阁", "僵局", "不确定性", "政局")):
            return "uncertainty"
        return None

    if event_type == "market_structure":
        if _contains(text, ("熔断", "停牌", "停市", "暂停交易", "交易规则", "涨跌停")):
            return "disruption"
        if _contains(text, ("指数再平衡", "再平衡", "期权到期", "期权交割", "结算", "调仓")):
            return "rebalance"
        return None

    if event_type == "fund_flow":
        if _contains(text, ("流入", "净申购", "申购", "增持", "买入")):
            return "inflow"
        if _contains(text, ("流出", "赎回", "减持", "卖出")):
            return "outflow"
        return None

    return None


# ── 方向查询 ──────────────────────────────────────────────────────


def sign(event_type: str, sub_type: str | None, bucket: str) -> int:
    """查矩阵方向，值域 {-2..+2}；未知输入返回 0（中性）。"""
    rows = EVENT_ASSET_MATRIX.get(str(event_type or ""))
    if not rows or sub_type is None:
        return 0
    cells = rows.get(str(sub_type))
    if not cells:
        return 0
    return int(cells.get(bucket, 0))


def class_directions(
    event_type: str,
    sub_type: str | None,
    *,
    regime_context: dict[str, Any] | None = None,
) -> dict[str, int]:
    """返回全部 12 个桶的方向；unclassified / sub_type 缺失时全 0。

    ``regime_context`` 非空时委托 ``regime_matrix`` 做相位覆盖（P1-8）；
    为空时保持静态矩阵（默认行为不变）。
    """
    if regime_context is not None:
        from .regime_matrix import regime_class_directions  # 延迟导入避免环

        return regime_class_directions(event_type, sub_type, regime_context)
    if is_tighten_only(event_type, sub_type):
        return dict.fromkeys(EXPOSURE_BUCKETS, 0)
    cells = EVENT_ASSET_MATRIX[str(event_type)][str(sub_type)]
    return {bucket: int(cells.get(bucket, 0)) for bucket in EXPOSURE_BUCKETS}


# 整族「只收紧不产方向」：事件语义不足以确定资产方向，硬给方向即制造噪声。
# geopolitical_conflict 依据 2026-12-22 回放：1581 样本，全部桶超额收益均值 |mean| <= 0.0006，
# 命中率 34.8%-65.3% 剧烈摆动（scripts/recompute_excess_labels.py 可复现）。
_TIGHTEN_ONLY_EVENT_TYPES: frozenset[str] = frozenset({"geopolitical_conflict"})


def is_tighten_only(event_type: str, sub_type: str | None) -> bool:
    """只收紧、不平仓：整族无方向、unclassified、sub_type 缺失或未登记。"""
    if str(event_type or "") in _TIGHTEN_ONLY_EVENT_TYPES:
        return True
    if str(event_type or "") == "unclassified":
        return True
    rows = EVENT_ASSET_MATRIX.get(str(event_type or ""))
    if not rows or sub_type is None:
        return True
    return str(sub_type) not in rows


def is_idiosyncratic(event_type: str) -> bool:
    """个股级事件：只作用命中的 symbol，不外溢到资产类别。"""
    return str(event_type or "") in _IDIOSYNCRATIC_EVENT_TYPES


# ── 标的 → 敞口桶 ─────────────────────────────────────────────────

_BUCKET_BY_CLASS = {
    "us_index": "us_index",
    "us_stock": "us_stock",
    "us_etf": "us_etf",
    "rates_credit": "rates_credit",
    "fx": "fx",
    "precious_metal": "precious_metal",
    "energy": "energy",
    "industrial_metal": "industrial_metal",
    "apac_index": "apac_index",
    "cn_equity": "cn_equity",
}

_FALLBACK_BUCKETS = {
    "BTC": "crypto_l1l2",
    "ETH": "crypto_l1l2",
    "SOL": "crypto_l1l2",
    "DOGE": "crypto_l3l4",
    "PEPE": "crypto_l3l4",
    "WIF": "crypto_l3l4",
    "XAU": "precious_metal",
    "XAG": "precious_metal",
    "XPT": "precious_metal",
    "XPD": "precious_metal",
    "XCU": "industrial_metal",
    "CL": "energy",
    "BZ": "energy",
    "NG": "energy",
    "USO": "energy",
    "US500": "us_index",
    "US100": "us_index",
    "SPX": "us_index",
    "SPY": "us_etf",
    "QQQ": "us_etf",
    "IWM": "us_etf",
    "SMH": "us_etf",
    "XLE": "us_etf",
    "XLV": "us_etf",
    "XBI": "us_etf",
    "URNM": "us_etf",
    "TLT": "rates_credit",
    "JP225": "apac_index",
    "KR200": "apac_index",
    "CSI300": "cn_equity",
    "STAR50": "cn_equity",
    "CHINEXT": "cn_equity",
    "000300.SS": "cn_equity",
    "000688.SS": "cn_equity",
    "399006.SZ": "cn_equity",
    "NVDA": "us_stock",
    "AMD": "us_stock",
    "AVGO": "us_stock",
    "TSM": "us_stock",
    "ASML": "us_stock",
    "MU": "us_stock",
    "ARM": "us_stock",
    "AAPL": "us_stock",
    "MSFT": "us_stock",
    "GOOGL": "us_stock",
}

_A40: Any = None

_SUFFIXES = ("-USDT-SWAP", "/USDT:USDT", "/USDT", "-USDT", "-SWAP")


def _normalize_symbol(symbol: str) -> str:
    s = str(symbol or "")
    for suffix in _SUFFIXES:
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return s


def _load_asset_classes_40() -> Any:
    """懒加载 40 域资产分类；失败返回 False 并走本地兜底表。"""
    global _A40
    if _A40 is not None:
        return _A40
    try:
        import importlib.util
        from pathlib import Path

        path = Path(__file__).resolve().parents[2] / "40-周期神经网络系统" / "asset_classes.py"
        spec = importlib.util.spec_from_file_location("_db40_asset_classes", path)
        if spec is None or spec.loader is None:
            raise ImportError("asset_classes spec unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _A40 = module
    except Exception:  # noqa: BLE001 — 40 域不可用时降级到本地表
        _A40 = False
    return _A40


def bucket_of(symbol: str) -> str | None:
    """标的 → 12 个敞口桶之一；未知标的返回 None。"""
    norm = _normalize_symbol(symbol)
    if not norm:
        return None

    module = _load_asset_classes_40()
    if module:
        try:
            cls = module.class_of(norm)
            if cls == "crypto":
                layers = module.ASSET_CLASSES["crypto"]["layers"]
                if norm in layers.get("L1_anchor", ()) or norm in layers.get("L2_major", ()):
                    return "crypto_l1l2"
                return "crypto_l3l4"
            if cls in _BUCKET_BY_CLASS:
                return _BUCKET_BY_CLASS[cls]
            return None
        except Exception:  # noqa: BLE001 — 分类异常时走兜底表
            pass

    return _FALLBACK_BUCKETS.get(norm)


# ── 作用域解析 ────────────────────────────────────────────────────


def resolve_targets(
    event_type: str,
    sub_type: str | None,
    symbols: list[str] | tuple[str, ...] | None = None,
    scope: str | None = None,
    *,
    regime_context: dict[str, Any] | None = None,
) -> dict[str, int]:
    """把事件解析为作用目标。

    - 收紧集合（unclassified / sub_type 缺失）：返回 {}；
    - ``scope=macro`` 或 symbols 含 MACRO：返回 {bucket: direction}（仅非 0）；
    - 个股级事件 / ``scope=single``：返回 {symbol: direction}（仅非 0，不外溢）。

    ``regime_context`` 非空时方向经 ``regime_matrix`` 按相位覆盖（P1-8）。
    """
    if is_tighten_only(event_type, sub_type):
        return {}

    symbol_list = [str(s) for s in (symbols or []) if s]

    if str(scope or "") in {"macro", "broadcast"} or (scope is None and "MACRO" in symbol_list):
        directions = class_directions(event_type, sub_type, regime_context=regime_context)
        return {b: v for b, v in directions.items() if v != 0}

    targets: dict[str, int] = {}
    for symbol in symbol_list:
        if symbol == "MACRO":
            continue
        bucket = bucket_of(symbol)
        if bucket is None:
            continue
        if regime_context is not None:
            from .regime_matrix import regime_sign  # 延迟导入避免环

            direction = regime_sign(event_type, sub_type, bucket, regime_context)
        else:
            direction = sign(event_type, sub_type, bucket)
        if direction != 0:
            targets[symbol] = direction
    return targets
