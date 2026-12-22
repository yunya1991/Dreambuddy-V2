"""test_event_asset_matrix.py — P0-0 RED：事件类型 × 资产类别矩阵

SPEC: docs/SPEC-29二层门禁与新闻驱动-v0.1.md §5.0 / §5.1
RESEARCH: docs/RESEARCH-事件类型与资产类别映射-v0.1.md §3-§8

被测模块（尚未实现）: event_driven/event_asset_matrix.py

约定契约:
    CANONICAL_EVENT_TYPES : frozenset[str]        12 个 canonical + unclassified
    EXPOSURE_BUCKETS      : tuple[str, ...]       12 个敞口桶（crypto 拆 L1/L2 与 L3/L4，含 cn_equity）
    EVENT_ASSET_MATRIX    : dict[event_type, dict[sub_type, dict[bucket, int]]]
    canonical_event_type(raw, *, topic=None, title=None) -> str
    infer_sub_type(event_type, title) -> str | None
    sign(event_type, sub_type, bucket) -> int     值域 {-2,-1,0,1,2}
    class_directions(event_type, sub_type) -> dict[bucket, int]
    is_tighten_only(event_type, sub_type) -> bool
    is_idiosyncratic(event_type) -> bool
    resolve_targets(event_type, sub_type, symbols, scope) -> dict[str, int]
    bucket_of(symbol) -> str | None

本文件为 RED 阶段：模块不存在，全部测试应以 ModuleNotFoundError / ImportError 失败。
"""

from __future__ import annotations  # noqa: I001

import pytest

# 研究文档 §4 的 12 个敞口桶（crypto 按弹性拆两层，含 cn_equity）
EXPECTED_BUCKETS = {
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
}

# 研究文档 §3 的 12 个 canonical 事件类型（+ unclassified 兜底）
# P0-8a 新增 policy_support / policy_tightening（D13：美股优先）
EXPECTED_CANONICAL = {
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
    # v0.5 新增传统金融分类
    "commodity_supply",
    "sovereign_credit",
    "election_politics",
    "market_structure",
    "fund_flow",
    "unclassified",
}


def _mod():
    """延迟导入，保证 RED 阶段逐条失败为 ModuleNotFoundError。"""
    import event_driven.event_asset_matrix as m

    return m


# ================================================================
# A. 常量与矩阵完整性
# ================================================================


def test_canonical_event_types_complete():
    m = _mod()
    assert set(m.CANONICAL_EVENT_TYPES) == EXPECTED_CANONICAL


def test_exposure_buckets_complete():
    m = _mod()
    assert set(m.EXPOSURE_BUCKETS) == EXPECTED_BUCKETS
    assert len(m.EXPOSURE_BUCKETS) == len(set(m.EXPOSURE_BUCKETS)) == 12


def test_matrix_rows_cover_all_buckets():
    """每个 (event_type, sub_type) 行必须覆盖全部 12 个敞口桶。"""
    m = _mod()
    assert set(m.EVENT_ASSET_MATRIX.keys()) == EXPECTED_CANONICAL
    for et, rows in m.EVENT_ASSET_MATRIX.items():
        assert rows, f"{et} 至少需要一个 sub_type 行"
        for st, cells in rows.items():
            assert (
                set(cells.keys()) == EXPECTED_BUCKETS
            ), f"{et}/{st} 桶缺失: {EXPECTED_BUCKETS - set(cells)}"


def test_sign_value_domain():
    """全部矩阵取值必须落在 {-2,-1,0,+1,+2}。"""
    m = _mod()
    for et, rows in m.EVENT_ASSET_MATRIX.items():
        for st, cells in rows.items():
            for bucket, v in cells.items():
                assert v in (-2, -1, 0, 1, 2), f"{et}/{st}/{bucket} 非法取值 {v}"
                assert isinstance(v, int) and not isinstance(v, bool)


# ================================================================
# B. canonical 映射与 sub_type 推断
# ================================================================


@pytest.mark.parametrize(
    "raw,topic,title,expected",
    [
        ("rate_decision", "rates_policy", "美联储降息25个基点", "monetary_policy"),
        ("fomc", "rates_policy", "FOMC 声明", "monetary_policy"),
        ("cpi", "inflation", "美国CPI超预期", "macro_data"),
        ("nfp", "labor", "非农就业大幅低于预期", "macro_data"),
        ("earnings", "earnings", "英伟达财报超预期", "earnings"),
        ("guidance", "earnings", "公司下调全年指引", "earnings"),
        ("regulatory", "crypto_reg", "SEC 起诉交易所", "regulation_enforcement"),
        ("legal", "crypto_reg", "法院判决", "regulation_enforcement"),
        ("mna", "capital_action", "A 公司收购 B 公司", "capital_action"),
        ("buyback", "capital_action", "公司宣布回购", "capital_action"),
        ("dividend", "capital_action", "公司提高分红", "capital_action"),
        ("product", "tech_ai", "发布新一代芯片", "product_tech"),
        ("macro_other", "geopolitics", "美国宣布对华加征关税", "trade_policy"),
        ("macro_other", "geopolitics", "欧盟对俄实施新一轮制裁", "sanctions"),
        ("macro_other", "geopolitics", "中东爆发战争，空袭升级", "geopolitical_conflict"),
        ("macro_other", "other", "某地举办行业展会", "unclassified"),
    ],
)
def test_canonical_event_type_mapping(raw, topic, title, expected):
    m = _mod()
    assert m.canonical_event_type(raw, topic=topic, title=title) == expected


def test_canonical_event_type_unknown_falls_back():
    m = _mod()
    assert m.canonical_event_type("never_seen_type", topic=None, title=None) == "unclassified"


@pytest.mark.parametrize(
    "raw,title,expected",
    [
        ("", "OPEC 宣布减产 100 万桶/日", "commodity_supply"),
        ("", "EIA 原油库存超预期增加", "commodity_supply"),
        ("", "穆迪下调美国主权评级", "sovereign_credit"),
        ("", "法国国民议会选举进入第二轮", "election_politics"),
        ("", "标普指数季度再平衡生效", "market_structure"),
        ("", "美国比特币现货ETF净流入创纪录", "fund_flow"),
        ("commodity.supply", "OPEC+ 延长减产", "commodity_supply"),
        ("market.rebalance", "指数再平衡", "market_structure"),
    ],
)
def test_canonical_event_type_v05_new_types(raw, title, expected):
    m = _mod()
    assert m.canonical_event_type(raw, title=title) == expected


def test_39_dotted_labels_route_to_canonical():
    """G-02：39 新增点分叶子 → canonical，且 sub_type 可推断。"""
    m = _mod()
    assert m.canonical_event_type("geo.sanctions.new", title="美国宣布制裁俄油出口") == "sanctions"
    assert (
        m.canonical_event_type(
            "macro.financial_stability.distress", title="某银行挤兑引发流动性危机"
        )
        == "financial_stability"
    )
    assert m.infer_sub_type("sanctions", "美国宣布制裁俄油出口") == "new"
    assert m.infer_sub_type("financial_stability", "某银行挤兑引发流动性危机") == "distress"


@pytest.mark.parametrize(
    "event_type,title,expected",
    [
        ("monetary_policy", "美联储宣布降息25个基点", "easing"),
        ("monetary_policy", "欧央行加息50个基点", "tightening"),
        ("trade_policy", "美国对华加征关税", "escalation"),
        ("trade_policy", "中美达成协议取消部分关税", "relief"),
        ("geopolitical_conflict", "双方达成停火协议", "de_escalation"),
        ("geopolitical_conflict", "导弹袭击升级", "escalation"),
        ("sanctions", "美国财政部宣布新一轮制裁", "new"),
        ("macro_data", "CPI 同比涨幅超预期", "cpi_up"),
        ("crypto_specific", "SEC 批准比特币现货 ETF", "etf_approval"),
        ("crypto_specific", "交易所遭黑客攻击被盗", "breach"),
        ("financial_stability", "银行出现挤兑", "distress"),
    ],
)
def test_infer_sub_type_keywords(event_type, title, expected):
    m = _mod()
    assert m.infer_sub_type(event_type, title) == expected


def test_infer_sub_type_returns_none_when_unknown():
    m = _mod()
    assert m.infer_sub_type("macro_data", "今日天气晴朗") is None


@pytest.mark.parametrize(
    "event_type,title,expected",
    [
        ("macro_data", "美国二季度GDP大幅低于预期", "growth_weak"),
        ("macro_data", "美国二季度GDP超预期增长", "growth_strong"),
        ("macro_data", "美国8月PMI回落至荣枯线下方", "activity_weak"),
        ("macro_data", "美国8月PMI超预期回升", "activity_strong"),
        ("commodity_supply", "OPEC+ 宣布减产", "supply_cut"),
        ("commodity_supply", "EIA 库存超预期增加", "supply_increase"),
        ("sovereign_credit", "穆迪下调某国主权评级", "downgrade"),
        ("sovereign_credit", "标普上调某国主权评级", "upgrade"),
        ("election_politics", "反对党赢得大选", "resolution"),
        ("election_politics", "组阁谈判陷入僵局", "uncertainty"),
        ("market_structure", "交易所触发熔断暂停交易", "disruption"),
        ("market_structure", "标普指数季度再平衡", "rebalance"),
        ("fund_flow", "比特币现货ETF净流入5亿美元", "inflow"),
        ("fund_flow", "比特币现货ETF净流出创纪录", "outflow"),
    ],
)
def test_infer_sub_type_v05_new_types(event_type, title, expected):
    m = _mod()
    assert m.infer_sub_type(event_type, title) == expected


def test_new_types_are_not_tighten_only():
    m = _mod()
    for event_type, sub_type in (
        ("commodity_supply", "supply_cut"),
        ("sovereign_credit", "downgrade"),
        ("election_politics", "uncertainty"),
        ("market_structure", "disruption"),
        ("fund_flow", "inflow"),
    ):
        assert m.is_tighten_only(event_type, sub_type) is False
        assert m.sign(event_type, sub_type, "us_index") != 0


# ================================================================
# C. 方向取值（研究文档 §4 抽样锚点）
# ================================================================


def test_war_escalation_directions():
    m = _mod()
    assert m.sign("geopolitical_conflict", "escalation", "precious_metal") == 2
    assert m.sign("geopolitical_conflict", "escalation", "energy") == 2
    assert m.sign("geopolitical_conflict", "escalation", "crypto_l1l2") == -2
    assert m.sign("geopolitical_conflict", "escalation", "crypto_l3l4") == -2


def test_monetary_easing_directions():
    m = _mod()
    assert m.sign("monetary_policy", "easing", "us_index") == 2
    assert m.sign("monetary_policy", "easing", "rates_credit") == 2
    assert m.sign("monetary_policy", "easing", "fx") == -1


def test_cpi_up_directions():
    m = _mod()
    assert m.sign("macro_data", "cpi_up", "rates_credit") == -2
    assert m.sign("macro_data", "cpi_up", "fx") == 1
    assert m.sign("macro_data", "cpi_up", "us_stock") == -2


def test_trade_policy_not_reuse_risk_off_template():
    """关税冲击是滞胀型：股跌债也可能跌（rates_credit 为价格，+ = 收益率下行 → 债券跌为负）。"""
    m = _mod()
    assert m.sign("trade_policy", "escalation", "us_index") == -2
    assert m.sign("trade_policy", "escalation", "rates_credit") == -1
    assert m.sign("trade_policy", "escalation", "precious_metal") == 2


def test_sanctions_vs_trade_policy_divergence():
    m = _mod()
    # 制裁（涉油）推能源，但不直接打击美股指数
    assert m.sign("sanctions", "new", "energy") == 2
    assert m.sign("sanctions", "new", "us_index") == 0


def test_financial_stability_distress():
    m = _mod()
    assert m.sign("financial_stability", "distress", "rates_credit") == 2
    assert m.sign("financial_stability", "distress", "us_index") == -2
    # crypto 方向不稳（2022 同跌 vs 2023 反向），审计后取 0：不产方向、不下注
    assert m.sign("financial_stability", "distress", "crypto_l1l2") == 0
    assert m.sign("financial_stability", "distress", "crypto_l3l4") == 0


def test_crypto_l4_elasticity_not_weaker_than_l1():
    """同一利空，L4 meme 跌幅不得小于 L1 锚。"""
    m = _mod()
    l1 = m.sign("trade_policy", "escalation", "crypto_l1l2")
    l4 = m.sign("trade_policy", "escalation", "crypto_l3l4")
    assert l1 <= 0 and l4 <= 0
    assert abs(l4) >= abs(l1)


def test_unknown_inputs_are_neutral():
    m = _mod()
    assert m.canonical_event_type("", topic=None, title=None) == "unclassified"
    assert m.sign("unclassified", None, "us_index") == 0
    assert m.sign("monetary_policy", "easing", "not_an_asset_class") == 0
    assert m.sign("monetary_policy", "no_such_subtype", "us_index") == 0


# ================================================================
# D. 广播 / 个股不外溢 / unclassified 只收紧
# ================================================================


def test_macro_broadcast_covers_multiple_buckets():
    m = _mod()
    dirs = m.class_directions("monetary_policy", "easing")
    assert set(dirs.keys()) == EXPECTED_BUCKETS
    assert sum(1 for v in dirs.values() if v != 0) >= 8


def test_idiosyncratic_events_do_not_spill():
    m = _mod()
    for et in ("earnings", "capital_action", "product_tech"):
        assert m.is_idiosyncratic(et) is True

    targets = m.resolve_targets("earnings", "miss", symbols=["NVDA"], scope="single")
    assert targets == {"NVDA": -2}, f"个股事件只作用于该 symbol，实际: {targets}"


def test_idiosyncratic_without_symbol_produces_no_targets():
    """个股级事件若没有可解析标的，不得外溢到资产类别。"""
    m = _mod()
    assert m.resolve_targets("earnings", "miss", symbols=[], scope="single") == {}
    assert m.resolve_targets("earnings", "miss", symbols=["MACRO"], scope="single") == {}


def test_macro_placeholder_broadcasts_not_symbol():
    m = _mod()
    targets = m.resolve_targets("monetary_policy", "easing", symbols=["MACRO"], scope="broadcast")
    assert all(k in EXPECTED_BUCKETS for k in targets), f"MACRO 必须按类别广播，实际: {targets}"
    assert "MACRO" not in targets


def test_unclassified_is_tighten_only():
    m = _mod()
    assert m.is_tighten_only("unclassified", None) is True
    assert m.class_directions("unclassified", None) == dict.fromkeys(EXPECTED_BUCKETS, 0)
    assert m.resolve_targets("unclassified", None, symbols=["BTC"], scope="single") == {}


def test_low_confidence_subtype_is_tighten_only():
    """sub_type 缺失（关键词未命中）时降级：只收紧、不平仓。"""
    m = _mod()
    assert m.is_tighten_only("trade_policy", None) is True


def test_geopolitical_conflict_is_tighten_only():
    """2026-12-22：地缘冲突整族只收紧不产方向。

    依据 scripts/recompute_excess_labels.py 回放：1581 样本，全部桶超额收益
    均值 |mean| <= 0.0006，命中率 34.8%-65.3% 摆动，无可测量方向能力。
    """
    m = _mod()
    assert m.is_tighten_only("geopolitical_conflict", "escalation") is True
    assert m.class_directions("geopolitical_conflict", "escalation") == dict.fromkeys(
        EXPECTED_BUCKETS, 0
    )
    assert m.resolve_targets("geopolitical_conflict", "escalation", ["MACRO"], "macro") == {}


# ================================================================
# E. 标的 → 敞口桶
# ================================================================


@pytest.mark.parametrize(
    "symbol,bucket",
    [
        ("BTC", "crypto_l1l2"),
        ("ETH", "crypto_l1l2"),
        ("SOL", "crypto_l1l2"),
        ("DOGE", "crypto_l3l4"),
        ("PEPE", "crypto_l3l4"),
        ("XAU", "precious_metal"),
        ("CL", "energy"),
        ("US500", "us_index"),
        ("SPY", "us_etf"),
        ("NVDA", "us_stock"),
        ("JP225", "apac_index"),
        ("TLT", "rates_credit"),
    ],
)
def test_bucket_of(symbol, bucket):
    m = _mod()
    assert m.bucket_of(symbol) == bucket


def test_bucket_of_normalizes_inst_id():
    m = _mod()
    assert m.bucket_of("BTC-USDT-SWAP") == "crypto_l1l2"
    assert m.bucket_of("not_a_symbol") is None


# ================================================================
# F. G-03：cn_equity 第 12 桶
# ================================================================


def test_cn_equity_policy_events_have_direction():
    m = _mod()
    assert m.sign("policy_support", "emergency", "cn_equity") == 2
    assert m.sign("policy_support", "stimulus", "cn_equity") == 2
    assert m.sign("policy_tightening", "liquidity", "cn_equity") == -2
    assert m.sign("trade_policy", "escalation", "cn_equity") == -2


def test_cn_equity_bucket_of_a_share_symbols():
    m = _mod()
    assert m.bucket_of("CSI300") == "cn_equity"
    assert m.bucket_of("STAR50") == "cn_equity"
    assert m.bucket_of("CHINEXT") == "cn_equity"
    assert m.bucket_of("000300.SS") == "cn_equity"


def test_old_eleven_buckets_unchanged_for_policy_support():
    m = _mod()
    dirs = m.class_directions("policy_support", "emergency")
    assert set(dirs) == EXPECTED_BUCKETS
    assert dirs["us_index"] == 2 and dirs["apac_index"] == 1 and dirs["cn_equity"] == 2
