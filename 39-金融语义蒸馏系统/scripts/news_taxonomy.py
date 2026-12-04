# -*- coding: utf-8 -*-
"""新闻多维标签分类树（news_tags/v1）— 零 token 规则版。

SPEC: docs/SPEC-20261130-新闻多维标签与事件分类体系.md §4.3

纪律：
  1. 叶子固定、可穷举；``other.other`` 只做最后兜底（目标占比 ≤ 10%）。
  2. 关键词命中按「标题 2 分 / 正文 1 分」加权；同分取更靠前（更具体）的叶子。
  3. 兼容层：原有 13 枚举保留为 ``legacy_type``，映射见 ``LEGACY_TO_LEAF``。

纯函数 + 模块级常量，无 I/O、无第三方依赖，可离线复现。
"""

from __future__ import annotations

import re

# ── 一级事件类目（8 类）────────────────────────────────────────
EVENT_CLASSES = (
    "macro",
    "corporate",
    "regulatory_legal",
    "geopolitics",
    "crypto",
    "tech",
    "market",
    "other",
)

# 叶子前缀 → 一级类目（geo.* 归 geopolitics；regulatory/legal 归 regulatory_legal）
EVENT_CLASS_ALIASES = {
    "geo": "geopolitics",
    "regulatory": "regulatory_legal",
    "legal": "regulatory_legal",
}


def event_class_of(leaf: str) -> str:
    prefix = str(leaf or "").split(".")[0]
    return EVENT_CLASS_ALIASES.get(prefix, prefix)


# ── 主题簇（沿用 SPEC-20261113 §4.1 的 10 个 topic，改为多标签）──
# 金融加密上下文必须明确；「ETF / SEC / 加密技术」不能单独证明与加密资产相关。
CRYPTO_CONTEXT_TERMS = (
    "比特币",
    "以太坊",
    "狗狗币",
    "瑞波币",
    "加密货币",
    "加密资产",
    "加密市场",
    "加密监管",
    "数字资产",
    "虚拟资产",
    "稳定币",
    "币安",
    "Coinbase",
    "链上",
    "代币",
    "空投",
    "主网",
    "bitcoin",
    "ethereum",
    "dogecoin",
    "crypto",
    "btc",
    "eth",
    "solana",
    "xrp",
    "usdt",
    "usdc",
)
TOPIC_RULES = (
    (
        "rates_policy",
        "利率与央行",
        [
            "美联储",
            "FOMC",
            "降息",
            "加息",
            "利率",
            "鲍威尔",
            "点阵图",
            "逆回购",
            "欧央行",
            "日本央行",
            "LPR",
        ],
    ),
    ("inflation", "通胀", ["CPI", "PCE", "通胀", "物价", "核心通胀", "PPI"]),
    ("labor", "就业", ["非农", "就业", "失业率", "ADP", "就业报告", "初请"]),
    (
        "growth",
        "增长景气",
        ["GDP", "PMI", "社融", "M2", "社零", "进出口", "工业增加值", "零售销售", "ISM"],
    ),
    ("crypto_reg", "加密监管", list(CRYPTO_CONTEXT_TERMS)),
    (
        "geopolitics",
        "地缘政治",
        ["战争", "袭击", "制裁", "胡塞", "俄乌", "中东", "关税", "贸易战", "停火", "冲突"],
    ),
    ("earnings", "财报业绩", ["财报", "业绩", "营收", "净利润", "EPS", "指引", "预警"]),
    (
        "capital_action",
        "资本运作",
        ["收购", "并购", "回购", "分红", "减持", "增持", "IPO", "私有化", "评级"],
    ),
    (
        "tech_ai",
        "科技与 AI",
        ["AI", "芯片", "算力", "英伟达", "OpenAI", "大模型", "半导体", "量子"],
    ),
    ("commodities", "商品", ["黄金", "原油", "天然气", "铜", "OPEC", "白银", "油价", "金价"]),
)
TOPIC_LABELS = {t: label for t, label, _ in TOPIC_RULES}
TOPIC_LABELS["other"] = "其他"

TOPIC_MAX = 3

# ── 发布主体（actor）规则（顺序即优先级：越靠前越具体/权威）──
# 只做零 token 关键词归一化，返回标准 actor 字符串；未命中返回 None。
ACTOR_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("美联储", ("美联储", "FOMC", "鲍威尔", "联储主席")),
    ("中国证监会", ("中国证监会", "证监会")),
    ("美国SEC", ("美国证券交易委员会", "SEC")),
    ("美国国务院", ("美国国务院", "美国国务卿")),
    ("白宫", ("白宫", "美国总统")),
    ("国务院", ("国务院", "国常会")),
    ("国家发改委", ("发改委",)),
    ("中国财政部", ("中国财政部",)),
    ("美国财政部", ("美国财政部", "美财政部")),
    ("金融监管总局", ("金融监管总局",)),
    ("中国人民银行", ("中国人民银行", "中国央行")),
    ("欧央行", ("欧央行", "欧洲央行")),
    ("日本央行", ("日本央行",)),
    ("英国央行", ("英国央行",)),
    ("商务部", ("商务部",)),
    ("工信部", ("工信部",)),
    ("国家能源局", ("国家能源局", "能源局")),
    ("港交所", ("港交所",)),
)

# ── 事件分类树叶子规则（顺序 = 同分优先级，具体 → 泛化）──────
# (leaf, 中文关键词, 英文关键词)；英文按 ASCII 词边界匹配，大小写不敏感。
LEAF_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    # A. 宏观 / 政策
    (
        "macro.monetary.rate_decision",
        (
            "降息",
            "加息",
            "利率决议",
            "维持利率",
            "政策利率",
            "LPR",
            "降准",
            "存款准备金率",
            "逆回购",
        ),
        ("rate cut", "rate hike", "rate decision", "cuts rates", "hikes rates", "holds rates"),
    ),
    (
        "macro.monetary.speech",
        ("鲍威尔", "发表讲话", "讲话称", "央行行长", "官员表示", "行长发话"),
        ("speech", "says fed", "central bank official", "testimony"),
    ),
    (
        "macro.monetary.fomc",
        ("FOMC", "议息会议", "点阵图", "会议纪要", "美联储会议"),
        ("fomc", "dot plot", "fed minutes", "policy meeting"),
    ),
    (
        "macro.monetary.balance_sheet",
        ("缩表", "扩表", "购债", "资产负债表", "量化宽松", "量化紧缩"),
        ("balance sheet", "quantitative easing", "quantitative tightening", "taper"),
    ),
    (
        "macro.inflation.cpi",
        ("CPI", "消费者物价", "核心通胀", "通胀数据"),
        ("consumer price index", "cpi"),
    ),
    ("macro.inflation.ppi", ("PPI", "生产者物价", "工业品出厂价"), ("producer price index", "ppi")),
    ("macro.inflation.pce", ("PCE", "个人消费支出物价"), ("pce", "core pce")),
    (
        "macro.labor.nfp",
        ("非农", "新增就业", "就业报告"),
        ("nonfarm payrolls", "non-farm payrolls", "nfp"),
    ),
    ("macro.labor.unemployment", ("失业率",), ("unemployment rate",)),
    (
        "macro.labor.jobless_claims",
        ("初请失业金", "续请失业金", "领取失业金"),
        ("jobless claims", "initial claims"),
    ),
    ("macro.labor.adp", ("ADP", "小非农"), ("adp employment", "adp payrolls")),
    ("macro.labor.jolts", ("JOLTS", "职位空缺"), ("jolts", "job openings")),
    ("macro.growth.gdp", ("GDP", "国内生产总值"), ("gross domestic product", "gdp")),
    (
        "macro.growth.pmi_ism",
        ("PMI", "ISM", "制造业指数", "非制造业指数"),
        ("pmi", "ism manufacturing", "ism services"),
    ),
    ("macro.growth.retail_sales", ("零售销售", "社零", "社会消费品零售"), ("retail sales",)),
    (
        "macro.policy.domestic",
        (
            "国务院",
            "发改委",
            "工信部",
            "能源局",
            "财政部",
            "部署",
            "调研",
            "座谈会",
            "印发",
            "政策文件",
            "部委",
        ),
        ("government policy", "ministry", "cabinet"),
    ),
    (
        "macro.growth.trade_balance",
        ("贸易帐", "贸易顺差", "贸易逆差", "进出口数据"),
        ("trade balance", "trade deficit"),
    ),
    (
        "macro.housing.starts",
        ("房屋开工", "新屋开工", "营建许可", "成屋销售", "二手房销售"),
        ("housing starts", "building permits", "existing home sales"),
    ),
    ("macro.consumer.confidence", ("消费者信心", "消费者预期"), ("consumer confidence",)),
    (
        "macro.fiscal.budget",
        ("财政预算", "财政赤字", "债务上限", "预算案"),
        ("budget deficit", "debt ceiling", "fiscal budget"),
    ),
    (
        "macro.fiscal.stimulus",
        ("刺激计划", "财政刺激", "纾困方案", "减税", "加税", "税收政策", "税改"),
        ("stimulus", "relief package", "tax cut", "tax hike", "tax reform"),
    ),
    (
        "macro.financial_stability.distress",
        ("挤兑", "流动性危机", "系统性风险", "银行倒闭", "银行破产", "存款保险", "金融稳定"),
        ("bank run", "liquidity crisis", "systemic risk", "bank failure", "financial stability"),
    ),
    (
        "macro.other.money_credit",
        ("社融", "M2", "货币供应", "信贷数据", "新增贷款"),
        ("money supply", "credit growth"),
    ),
    # B. 公司事件
    (
        "corporate.earnings.preannounce",
        ("业绩预告", "业绩快报", "预增", "预减", "预亏"),
        ("profit warning", "preliminary results"),
    ),
    (
        "corporate.earnings.guidance",
        ("业绩指引", "上调预期", "下调预期", "盈利预警", "业绩展望"),
        ("guidance", "raises outlook", "cuts outlook"),
    ),
    (
        "corporate.earnings.release",
        ("财报", "业绩", "营收", "净利润", "季报", "年报", "每股收益", "EPS"),
        ("earnings", "revenue", "quarterly results", "net profit"),
    ),
    ("corporate.capital.buyback", ("回购", "股份回购"), ("buyback", "share repurchase")),
    ("corporate.capital.dividend", ("分红", "派息", "股息", "特别股息"), ("dividend", "payout")),
    (
        "corporate.capital.mna",
        ("收购", "并购", "合并", "要约收购", "私有化"),
        ("acquisition", "merger", "takeover", "buyout"),
    ),
    ("corporate.capital.split", ("拆股", "股票分割"), ("stock split", "share split")),
    (
        "corporate.capital.other_action",
        ("配股", "供股", "定增", "增发", "配售", "分拆", "剥离业务", "轮融资", "Pre-IPO"),
        (
            "rights issue",
            "private placement",
            "secondary offering",
            "spin-off",
            "spinoff",
            "carve-out",
            "funding round",
        ),
    ),
    (
        "corporate.capital.ipo",
        ("IPO", "上市首日", "招股", "新股上市"),
        ("ipo", "initial public offering"),
    ),
    ("corporate.capital.delisting", ("退市", "摘牌"), ("delisting", "delist")),
    (
        "corporate.governance.management_change",
        (
            "辞职",
            "离职",
            "任命",
            "换帅",
            "高管变动",
            "董事长",
            "总裁",
            "CEO",
            "董事会",
            "董事变更",
            "股东大会",
            "年度大会",
        ),
        (
            "steps down",
            "resigns",
            "appoints",
            "ceo",
            "chairman",
            "board change",
            "annual general meeting",
        ),
    ),
    (
        "corporate.governance.activism",
        ("激进投资者", "维权股东"),
        ("activist investor", "proxy fight"),
    ),
    (
        "corporate.governance.insider_trade",
        ("减持", "增持", "大股东", "股东减持"),
        ("insider selling", "stake sale", "reduces stake"),
    ),
    (
        "corporate.operations.contract_win",
        ("中标", "大单", "签约", "订单"),
        ("wins contract", "order win", "signs deal"),
    ),
    (
        "corporate.operations.capacity",
        ("扩产", "产能", "投产", "新工厂"),
        ("capacity expansion", "plant", "production line"),
    ),
    ("corporate.operations.supply_chain", ("供应链", "断供", "缺货"), ("supply chain", "shortage")),
    ("corporate.operations.layoffs", ("裁员", "减员"), ("layoffs", "job cuts")),
    (
        "corporate.operations.bankruptcy",
        ("破产", "重整", "债务违约"),
        ("bankruptcy", "default", "restructuring"),
    ),
    (
        "corporate.operations.product",
        ("发布新品", "推出", "量产", "新品"),
        ("launches", "unveils", "new product"),
    ),
    (
        "corporate.disclosure.accounting_issue",
        ("财务造假", "会计差错", "更换审计"),
        ("accounting irregularity", "restatement", "auditor"),
    ),
    ("corporate.disclosure.filing", ("公告", "披露", "备案", "问询函"), ("filing", "disclosure")),
    (
        "corporate.analyst.rating_change",
        ("评级", "上调评级", "下调评级", "目标价"),
        ("upgrade", "downgrade", "price target", "rating"),
    ),
    (
        "corporate.index.change",
        ("纳入指数", "指数纳入", "调入", "纳入成分股", "剔除指数", "调出指数"),
        ("index inclusion", "added to index", "index removal", "removed from index"),
    ),
    # C. 监管与法律
    ("regulatory.policy.ban", ("禁令", "禁止", "封禁", "下架"), ("ban", "prohibition")),
    (
        "regulatory.policy.license",
        ("牌照", "许可证", "获批", "执业许可", "FDA", "获批上市", "通过审查", "510(k)"),
        ("license", "approval", "fda approval"),
    ),
    (
        "regulatory.policy.new_rule",
        (
            "新规",
            "管理办法",
            "征求意见",
            "条例",
            "监管政策",
            "交易所",
            "保证金比例",
            "证监会",
            "金融监管总局",
        ),
        ("new rule", "regulation", "policy", "exchange rules"),
    ),
    (
        "regulatory.enforcement.fine",
        ("罚款", "处罚", "罚单", "和解", "达成协议"),
        ("fine", "penalty", "settlement"),
    ),
    ("regulatory.enforcement.investigation", ("调查", "立案", "稽查"), ("investigation", "probe")),
    (
        "legal.dispute.litigation",
        ("诉讼", "起诉", "仲裁", "判决", "裁定", "裁决"),
        ("lawsuit", "litigation", "arbitration", "ruling", "verdict"),
    ),
    # D. 地缘政治
    (
        "geo.sanctions.new",
        ("制裁", "出口管制", "实体清单", "管制新规", "禁运", "资产冻结"),
        ("sanctions", "export control", "entity list"),
    ),
    ("geo.conflict.ceasefire", ("停火", "和谈", "和平协议"), ("ceasefire", "truce", "peace talks")),
    (
        "geo.conflict.war",
        ("战争", "军事行动", "空袭", "袭击", "导弹"),
        ("war", "military strike", "attack"),
    ),
    ("geo.trade.tariff", ("关税", "加征", "贸易战"), ("tariff", "trade war")),
    (
        "geo.trade.trade_deal",
        ("贸易协议", "贸易协定", "自贸协定"),
        ("trade deal", "trade agreement"),
    ),
    ("geo.politics.election", ("大选", "选举", "公投"), ("election", "referendum")),
    (
        "geo.politics.diplomacy",
        (
            "会见",
            "磋商",
            "战略对话",
            "外长",
            "访问",
            "会谈",
            "峰会",
            "外交",
            "政变",
            "内阁改组",
            "政局",
        ),
        ("meets", "talks", "diplomatic", "summit", "coup", "government shakeup"),
    ),
    (
        "geo.politics.statement",
        (
            "总统",
            "首相",
            "总理",
            "领袖",
            "防长",
            "发言人",
            "声明",
            "呼吁",
            "敦促",
            "警告",
            "立法",
            "法案",
            "白宫",
            "国会",
        ),
        (
            "president says",
            "prime minister",
            "spokesperson",
            "statement",
            "legislation",
            "white house",
            "congress",
        ),
    ),
    (
        "geo.energy_supply.opec",
        ("OPEC", "减产", "增产", "石油产量"),
        ("opec", "production cut", "output increase"),
    ),
    (
        "geo.energy_supply.shipping_disruption",
        ("霍尔木兹", "红海", "航运中断", "油轮"),
        ("hormuz", "red sea", "shipping disruption"),
    ),
    # E. 加密行业
    (
        "crypto.regulation.etf_approval",
        ("现货ETF", "ETF获批", "ETF申请"),
        ("spot etf", "etf approval"),
    ),
    (
        "crypto.regulation.sec_action",
        ("SEC起诉", "SEC指控", "加密监管", "执法行动", "加密牌照", "虚拟资产牌照", "VASP"),
        ("sec sues", "sec charges", "crypto regulation", "crypto license"),
    ),
    ("crypto.regulation.ban", ("加密禁令", "禁止交易加密"), ("crypto ban", "bans crypto")),
    (
        "crypto.exchange.hack",
        ("被盗", "黑客", "私钥泄露", "闪电贷攻击"),
        ("hack", "exploit", "stolen funds"),
    ),
    (
        "crypto.exchange.insolvency",
        ("暂停提现", "挤兑", "破产清算"),
        ("insolvency", "halts withdrawals"),
    ),
    (
        "crypto.exchange.list_status",
        ("上线交易所", "上线币安", "首发上线", "上线OKX", "下架", "币种下架"),
        ("lists on", "listing on", "delisting"),
    ),
    (
        "crypto.protocol.upgrade",
        ("主网升级", "硬分叉", "版本升级", "安全审计", "审计通过"),
        ("mainnet upgrade", "hard fork", "audit"),
    ),
    ("crypto.protocol.unlock", ("代币解锁", "解锁"), ("token unlock", "unlock")),
    ("crypto.protocol.airdrop", ("空投",), ("airdrop",)),
    (
        "crypto.market_structure.etf_flow",
        ("ETF资金流入", "ETF净流入", "ETF净流出"),
        ("etf inflows", "etf outflows"),
    ),
    ("crypto.market_structure.stablecoin", ("稳定币", "脱锚", "增发USDT"), ("stablecoin", "depeg")),
    ("crypto.market_structure.whale", ("巨鲸", "大户", "鲸鱼"), ("whale", "large holder")),
    (
        "crypto.adoption.institutional",
        ("机构买入", "上市公司增持", "储备比特币"),
        ("institutional adoption", "treasury reserve"),
    ),
    # F. 科技产业
    ("tech.ai.chip", ("AI芯片", "算力", "GPU", "英伟达"), ("ai chip", "gpu", "compute")),
    ("tech.ai.model_release", ("大模型", "发布模型", "GPT", "多模态"), ("model release", "llm")),
    (
        "tech.semiconductor.supply",
        ("半导体", "晶圆", "制程", "芯片短缺"),
        ("semiconductor", "wafer", "foundry"),
    ),
    (
        "tech.cyber.breach",
        ("数据泄露", "网络攻击", "勒索软件", "高危漏洞", "漏洞利用", "CVE"),
        ("data breach", "ransomware", "vulnerability", "cve"),
    ),
    # G. 市场结构 / 行情异动（快讯高频）
    (
        "market.movers.stock",
        (
            "股价",
            "盘中涨",
            "盘中跌",
            "涨停",
            "跌停",
            "涨幅扩大",
            "跌幅扩大",
            "创历史新高",
            "创历史新低",
            "市值增加",
            "涨超",
            "跌超",
            "拉升",
            "跳水",
            "个股",
            "板块",
            "盘前",
            "盘初",
            "走高",
            "走低",
            "下挫",
            "抛售",
            "跟涨",
            "跟跌",
            "逆市",
            "翻红",
            "翻绿",
        ),
        (
            "shares rise",
            "shares fall",
            "stock jumps",
            "stock drops",
            "all-time high",
            "all-time low",
        ),
    ),
    (
        "market.movers.fx",
        (
            "人民币兑美元",
            "汇率",
            "中间价",
            "美元兑",
            "离岸人民币",
            "雷亚尔",
            "日元汇率",
            "美元指数",
        ),
        ("exchange rate", "yuan", "dollar index"),
    ),
    (
        "market.movers.rates",
        ("国债收益率", "收益率下跌", "收益率上涨", "美债收益率", "长端利率"),
        ("treasury yield", "bond yield"),
    ),
    (
        "market.movers.index",
        (
            "指数上涨",
            "指数下跌",
            "指数涨",
            "指数跌",
            "开盘下跌",
            "开盘上涨",
            "收涨",
            "收跌",
            "综指",
            "科创50",
            "中证500",
            "恒指期货",
            "指数",
            "收盘上涨",
            "收盘下跌",
            "涨逾",
            "上涨个股",
            "创业板指",
            "上证",
            "深证",
            "恒指",
            "纳指",
            "道指",
            "日经",
        ),
        ("index rises", "index falls", "index gains", "index drops"),
    ),
    (
        "market.movers.futures",
        (
            "主力合约",
            "期金",
            "期银",
            "期铜",
            "期货",
            "现货黄金",
            "现货白银",
            "现报",
            "日内涨",
            "日内跌",
            "报收",
        ),
        ("futures", "spot gold", "spot silver", "intraday"),
    ),
    (
        "market.movers.crypto",
        ("比特币", "以太坊", "币价", "加密市场", "链上"),
        ("bitcoin", "ethereum", "crypto market"),
    ),
    (
        "market.research.view",
        (
            "研报",
            "展望",
            "预计",
            "看好",
            "分析师",
            "券商",
            "中信证券",
            "高盛",
            "瑞银",
            "摩根士丹利",
        ),
        ("analyst", "outlook", "forecast", "research note"),
    ),
    (
        "market.volatility.halt",
        ("熔断", "停牌", "暂停交易", "交易所故障", "系统故障", "宕机", "临停", "溢价风险"),
        ("circuit breaker", "trading halt", "outage", "exchange glitch"),
    ),
    (
        "market.flow.fund_flow",
        ("资金流入", "资金流出", "北向资金", "净流入"),
        ("fund flows", "inflows"),
    ),
    (
        "market.flow.positioning",
        ("空头持仓", "多头持仓", "做空", "持仓报告"),
        ("short positions", "positioning"),
    ),
    # H. 兜底
    ("other.other", (), ()),
)

LEGACY_TO_LEAF = {
    "rate_decision": "macro.monetary.rate_decision",
    "fomc": "macro.monetary.fomc",
    "cpi": "macro.inflation.cpi",
    "nfp": "macro.labor.nfp",
    "earnings": "corporate.earnings.release",
    "guidance": "corporate.earnings.guidance",
    "mna": "corporate.capital.mna",
    "buyback": "corporate.capital.buyback",
    "dividend": "corporate.capital.dividend",
    "regulatory": "regulatory.policy.new_rule",
    "legal": "legal.dispute.litigation",
    "product": "corporate.operations.product",
    "macro_other": "other.other",
}
LEGACY_TYPES = tuple(LEGACY_TO_LEAF)

# 叶子 → legacy（应用新标签回写旧枚举时使用；一个 legacy 对应多叶子时取首个）
LEAF_TO_LEGACY: dict[str, str] = {}
for _legacy, _leaf in LEGACY_TO_LEAF.items():
    LEAF_TO_LEGACY.setdefault(_leaf, _legacy)

_ASCII_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _ascii_re(kw: str) -> re.Pattern[str]:
    pat = _ASCII_RE_CACHE.get(kw)
    if pat is None:
        pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(kw) + r"(?![A-Za-z0-9])", re.IGNORECASE)
        _ASCII_RE_CACHE[kw] = pat
    return pat


def _hits(text: str, keywords: tuple[str, ...]) -> int:
    if not text or not keywords:
        return 0
    n = 0
    for kw in keywords:
        if not kw:
            continue
        if kw.isascii():
            if _ascii_re(kw).search(text):
                n += 1
        elif kw in text:
            n += 1
    return n


def _has_crypto_context(text: str) -> bool:
    return _hits(text, CRYPTO_CONTEXT_TERMS) > 0


def topics_of(text: str) -> list[str]:
    """标题/正文 → 多标签主题（最多 TOPIC_MAX 个，保持规则顺序）。"""
    hay = str(text or "")
    out = [topic for topic, _label, kws in TOPIC_RULES if _hits(hay, tuple(kws))]
    return out[:TOPIC_MAX] or ["other"]


def topic_of(text: str) -> str:
    """兼容旧接口：单标签主题（取首个，未命中 other）。"""
    return topics_of(text)[0]


def actor_of(text: str) -> str | None:
    """标题 → 标准化发布主体；未命中返回 None（下游据此 tighten_only）。"""
    hay = str(text or "")
    for actor, keywords in ACTOR_RULES:
        if _hits(hay, keywords):
            return actor
    return None


# ── 预期差（surprise）与承接力（capacity）规则（news_tags/v2）──
# 只做确定性文本解析：无明确依据返回 None，不臆造数值。
_SURPRISE_NUM = r"[+-]?\d+(?:\.\d+)?"
_SURPRISE_EXPECT_FIRST = re.compile(
    r"预期[^0-9+\-]{0,6}("
    + _SURPRISE_NUM
    + r")\s*%?[^。；;]{0,14}?(?:实际|公布|录得|值为)[^0-9+\-]{0,4}("
    + _SURPRISE_NUM
    + r")\s*%?"
)
_SURPRISE_ACTUAL_FIRST = re.compile(
    r"(?:实际|公布|录得|值为)[^0-9+\-]{0,4}("
    + _SURPRISE_NUM
    + r")\s*%?[^。；;]{0,14}?预期[^0-9+\-]{0,6}("
    + _SURPRISE_NUM
    + r")\s*%?"
)
_SURPRISE_OVER = ("超预期", "高于预期", "超出预期", "好于预期", "强于预期", "大超预期")
_SURPRISE_UNDER = ("不及预期", "低于预期", "逊于预期", "弱于预期", "差于预期", "远不及预期")

# 顺序即优先级：落地/生效最强，计划次之，讨论最弱。
_CAPACITY_RULES: tuple[tuple[float, tuple[str, ...]], ...] = (
    (
        0.9,
        (
            "落地",
            "生效",
            "签署",
            "实施",
            "正式",
            "已批准",
            "批准",
            "通过",
            "决议",
            "成交",
            "已发布",
        ),
    ),
    (0.6, ("计划", "拟", "预计", "有望", "准备", "即将", "将")),
    (0.3, ("讨论", "提议", "建议", "研究", "考虑", "酝酿", "征求意见")),
)


def surprise_of(text: str) -> float | None:
    """预期差：优先解析「预期 X … 实际 Y」数值差，否则超/不及预期关键词 ±1，无则 None。"""
    hay = str(text or "")
    if not hay:
        return None
    match = _SURPRISE_EXPECT_FIRST.search(hay)
    if match:
        diff = float(match.group(2)) - float(match.group(1))
        return max(-3.0, min(3.0, round(diff, 6)))
    match = _SURPRISE_ACTUAL_FIRST.search(hay)
    if match:
        diff = float(match.group(1)) - float(match.group(2))
        return max(-3.0, min(3.0, round(diff, 6)))
    if any(keyword in hay for keyword in _SURPRISE_OVER):
        return 1.0
    if any(keyword in hay for keyword in _SURPRISE_UNDER):
        return -1.0
    return None


def capacity_of(text: str) -> float | None:
    """承接力：落地/生效=0.9、计划/将=0.6、讨论/提议=0.3，无明确线索返回 None。"""
    hay = str(text or "")
    for value, keywords in _CAPACITY_RULES:
        if any(keyword in hay for keyword in keywords):
            return value
    return None


def classify_event(title: str, body: str = "", legacy_type: str | None = None) -> dict:
    """标题/正文 → 多维标签（event_class / event_type / topics / legacy_type / actor /
    surprise / capacity / confidence）。

    规则见 SPEC §4.3：标题命中权重 2、正文 1；同分取更靠前（更具体）的叶子；
    全部未命中时回落 legacy_type 映射，仍无则 other.other。
    surprise / capacity 为 v2 新增：只做确定性文本解析，缺失返回 None（不臆造）。
    """
    title = str(title or "")
    body = str(body or "")
    hay = f"{title}。{body}" if body else title

    best_leaf = ""
    best_score = 0
    for leaf, cn_kws, en_kws in LEAF_RULES:
        if leaf == "other.other":
            continue
        if leaf.startswith("crypto.") and not _has_crypto_context(hay):
            continue
        score = 2 * _hits(title, cn_kws + en_kws) + _hits(body, cn_kws + en_kws)
        if score > best_score:  # 严格大于 → 同分保留更靠前的叶子
            best_leaf, best_score = leaf, score

    legacy = str(legacy_type or "")
    if not best_leaf:
        best_leaf = LEGACY_TO_LEAF.get(legacy, "other.other")

    event_class = event_class_of(best_leaf)
    mapped_legacy = LEAF_TO_LEGACY.get(best_leaf) or (
        legacy if legacy in LEGACY_TO_LEAF else "macro_other"
    )
    if best_score == 0:
        confidence = 0.35 if best_leaf != "other.other" else 0.0
    else:
        confidence = round(min(0.95, 0.5 + 0.15 * best_score), 3)

    return {
        "version": "news_tags/v2",
        "event_class": event_class,
        "event_type": best_leaf,
        "legacy_type": mapped_legacy,
        "topics": topics_of(hay),
        "actor": actor_of(title),
        "surprise": surprise_of(hay),
        "capacity": capacity_of(hay),
        "confidence": confidence,
    }


def asset_classes_of(entities: list[dict]) -> list[str]:
    """entities → 资产类别（去重保序）；无实体视为 macro。"""
    out: list[str] = []
    for ent in entities or []:
        ac = ent.get("asset_class") if isinstance(ent, dict) else None
        if ac and ac not in out:
            out.append(ac)
    return out or ["macro"]


_REGION_EQUITY = {"CN": "equity_cn", "HK": "equity_hk", "US": "equity_us"}


def resolve_asset_classes(tags: dict, entities: list[dict]) -> list[str]:
    """实体优先；无实体时按事件类型/地区推断（个股异动 → 对应市场，指数异动 → index）。"""
    acs = asset_classes_of(entities)
    if acs != ["macro"]:
        return acs
    event_type = str(tags.get("event_type") or "")
    if event_type.startswith("market.movers.index"):
        return ["index"]
    if event_type.startswith("market.movers.stock"):
        region = (tags.get("region") or ["GLOBAL"])[0]
        return [_REGION_EQUITY[region]] if region in _REGION_EQUITY else acs
    return acs


def regions_of(text: str) -> list[str]:
    """粗粒度地区标注（默认 GLOBAL）。"""
    hay = str(text or "")
    rules = (
        ("CN", ("中国", "A股", "沪指", "深证", "创业板", "证监会", "央行降准", "人民币")),
        ("HK", ("香港", "港股", "恒生", "港交所")),
        ("US", ("美国", "美联储", "美股", "白宫", "国会", "SEC", "纳斯达克", "标普")),
        ("EU", ("欧洲", "欧央行", "欧盟", "欧元区", "德国", "法国")),
        ("JP", ("日本", "日央行", "日经", "日元")),
        ("UK", ("英国", "英央行", "英镑")),
    )
    out = [code for code, kws in rules if any(k in hay for k in kws)]
    return out[:2] or ["GLOBAL"]
