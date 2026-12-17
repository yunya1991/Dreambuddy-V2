"""多资产类别八维（SPEC-20261216 P0-C）契约测试。

覆盖：
  1. 类别清单：6 类可点亮 + 5 类灰显（带原因），不伪造占位；
  2. 声明式矩阵自洽：每个非 crypto 定义都有 day_agg / processing / semantics 登记；
  3. 注册表按类别隔离：默认仍只出 crypto 定义（训练/健康路径零漂移），
     非 crypto id 带 realization 命名空间且全局唯一；
  4. 投影参数化：asset_scope / matrix 列 / 每维 source / 无源维度 unavailable_reason /
     lighting 门禁（own 可用维 ≥2）；
  5. 价格上下文按标的解析（XAU 只有收盘价 → has_ohlc=False）；
  6. 周频 COT 不在日频前向填充（非空原始点只出现在真实观测日，间隔 7 天）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dreambuddy_evolution.feature_layer import asset_definitions as AD
from dreambuddy_evolution.feature_layer import day_agg_registry as D
from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import price_context as PC
from dreambuddy_evolution.feature_layer import processing_registry as PR
from dreambuddy_evolution.feature_layer import projection as P
from dreambuddy_evolution.feature_layer import registry as R

DAY = 86400
BASE = 1700000000  # 2023-11-14 附近，避开未来脏数据过滤


def _create_db(db: Path, rows: list[tuple]) -> Path:
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def _seed_precious_metal(tmp_path: Path) -> Path:
    rows: list[tuple] = []
    # C1：COT 周频 60 周
    for i in range(60):
        rows.append(
            (
                "cftc_cot",
                "GOLD_FUTURES_COMEX",
                "noncomm_net",
                float(1000 + (i % 11) * 50),
                BASE + i * 7 * DAY,
            )
        )
    # C6：实际利率日频 420 天
    for i in range(420):
        rows.append(("fred", "DFII10", "value", float(1.5 + (i % 13) * 0.01), BASE + i * DAY))
    # C7：黄金成交额日频 420 天
    for i in range(420):
        rows.append(("okx", "XAU", "volume_usd", float(1e8 + (i % 17) * 1e6), BASE + i * DAY))
    # 价格上下文：XAU 只有收盘价
    for i in range(420):
        rows.append(("okx", "XAU", "close_usd", float(2000 + (i % 9)), BASE + i * DAY))
    return _create_db(tmp_path / "panel.db", rows)


def test_asset_class_matrix_is_declared():
    supported = set(AD.SUPPORTED_ASSET_CLASSES)
    assert supported == {
        "crypto",
        "precious_metal",
        "industrial_metal",
        "energy",
        "us_index",
        "us_stock",
    }
    greyed = [s for s in AD.ASSET_CLASS_SPECS if not s.enabled]
    assert len(greyed) == 5
    assert all(s.disabled_reason for s in greyed)
    assert all(not s.members for s in greyed)


@pytest.mark.parametrize("asset_class", [c for c in AD.SUPPORTED_ASSET_CLASSES if c != "crypto"])
def test_every_definition_is_registered(asset_class):
    decls = AD.definitions_for(asset_class)
    assert decls, f"{asset_class} 无定义"
    for decl in decls:
        assert (
            D.get_day_aggregation(decl.sub_category, decl.metric_name) is not None
        ), f"{asset_class} {decl.factor_name} 未登记日聚合"
        spec = PR.get_processing(decl.factor_name)  # 未登记即抛 KeyError
        assert spec.leader_asset
        sem = S.get_semantics(decl.factor_name)  # 未登记即抛 KeyError
        assert sem.dimension == decl.dimension
        assert sem.display_name


def test_registry_is_class_scoped_and_ids_unique():
    R.reset_cache_for_tests()
    crypto = R.list_definitions()
    assert crypto, "默认必须只出 crypto 定义"
    assert {fd.asset_class for fd in crypto} == {"crypto"}

    pm = R.list_definitions(asset_class="precious_metal")
    assert pm
    assert {fd.asset_class for fd in pm} == {"precious_metal"}
    assert all(fd.feature_definition_id.startswith("precious_metal:") for fd in pm)
    assert all(fd.usage_scope == "visual_only" for fd in pm)
    assert all(fd.input_schema["candidate_eligible"] is False for fd in pm)

    all_ids = R.all_definition_ids()
    assert len(all_ids) == len(set(all_ids))

    # (sub, metric) 索引按类别隔离：公共分量同名但不同类别互不串台。
    crypto_vix = R.definitions_for_factor("VIXCLS", "value")
    pm_vix = R.definitions_for_factor("VIXCLS", "value", asset_class="precious_metal")
    assert crypto_vix and pm_vix
    assert {fd.asset_class for fd in crypto_vix} == {"crypto"}
    assert {fd.asset_class for fd in pm_vix} == {"precious_metal"}


def test_projection_is_parameterized_by_asset_class(tmp_path):
    db = _seed_precious_metal(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=None, symbols=["BTC"], min_visual_samples=100, asset_class="precious_metal"
    )
    assert payload["asset_class"] == "precious_metal"
    assert payload["asset"] == "XAU"
    assert payload["asset_scope"] == "precious_metal:XAU"
    assert payload["matrix"]["cols"] == ["XAU"]
    assert payload["matrix"]["market_level_proxy"] is False
    assert payload["price_context"]["leader"] == "XAU"
    assert payload["price_context"]["has_ohlc"] is False

    dims = {d["dimension"]: d for d in payload["dimensions"]}
    # own 维：C1/C6/C7 可用，来源标注 own
    for dim in ("C1", "C6", "C7"):
        assert dims[dim]["status"] == "available"
        assert dims[dim]["source"] == "own"
    # 公共维：C8 来源 public
    assert dims["C8"]["source"] == "public"
    # 无源维：显式原因，不伪造占位因子；C2 已接 own 源（GVZ）但本库未回填 →
    # 因子存在、状态 unavailable，原因不再是"本类无源"。
    assert dims["C2"]["status"] == "unavailable"
    assert dims["C2"]["unavailable_reason"]
    assert [f["factor_name"] for f in dims["C2"]["factors"]] == ["gold_implied_vol"]
    assert dims["C2"]["factors"][0]["status"] == "unavailable"
    assert payload["lighting"]["lit"] is True
    assert set(payload["lighting"]["own_available_dimensions"]) >= {"C1", "C6", "C7"}


def test_weekly_cot_is_not_forward_filled(tmp_path):
    db = _seed_precious_metal(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=None, min_visual_samples=100, asset_class="precious_metal"
    )
    c1 = next(d for d in payload["dimensions"] if d["dimension"] == "C1")
    cot = next(f for f in c1["factors"] if f["factor_name"] == "gold_cot_noncomm_net")
    assert cot["status"] == "available"
    raw_points = [p for p in cot["series"] if p["raw"] is not None]
    assert len(raw_points) == 60
    gaps = {raw_points[i + 1]["t"] - raw_points[i]["t"] for i in range(len(raw_points) - 1)}
    assert gaps == {7 * DAY}, "周频序列被前向填充成日频"


def test_price_context_accepts_metric_override(tmp_path):
    db = _seed_precious_metal(tmp_path)
    ctx = PC.load_price_context(db, leader="XAU", metric_close="close_usd", metric_open=None)
    assert ctx.leader == "XAU"
    assert ctx.n > 0
    assert ctx.has_ohlc is False
    assert ctx.latest()["close"] is not None


def test_unknown_asset_falls_back_to_class_leader():
    assert AD.resolve_asset("precious_metal", "ETH") == "XAU"
    assert AD.resolve_asset("us_stock", "AAPL") == "AAPL"


def test_member_without_own_series_is_labeled_as_fallback(tmp_path):
    """类内非龙头暂无 own 序列：必须回退龙头并标注，禁止换名不换数。"""
    db = _seed_precious_metal(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=None, min_visual_samples=100, asset_class="precious_metal", asset="XAG"
    )
    assert payload["asset"] == "XAU"
    assert payload["requested_asset"] == "XAG"
    assert payload["asset_scope"] == "precious_metal:XAU"
    assert payload["asset_fallback_reason"]
    assert payload["matrix"]["cols"] == ["XAU"]
    # crypto 同理：ETH 面板不得把 BTC 市场级数据标成 ETH
    payload = P.build_eight_dim_payload(db, as_of=None, asset_class="crypto", asset="ETH")
    assert payload["asset"] == "BTC"
    assert payload["requested_asset"] == "ETH"
    assert payload["asset_scope"] == "crypto:BTC"


def _seed_energy(tmp_path: Path) -> Path:
    """energy 的 own 源：COT 周频 + OVX 日频 + EIA 周频 + Brent−WTI 价差日频。"""
    rows: list[tuple] = []
    for i in range(60):  # C1 COT 60 周
        rows.append(
            ("cftc_cot", "WTI_CRUDE_FUTURES_NYMEX", "noncomm_net", 1e5 + i, BASE + i * 7 * DAY)
        )
    for i in range(300):  # C2 OVX 日频
        rows.append(("cboe_vol", "CBOE_OVX", "close", 35.0 + (i % 7), BASE + i * DAY))
    for i in range(60):  # C3 EIA 周频
        rows.append(
            ("eia", "EIA_CRUDE_OIL_STOCKS", "stocks_kbbl", 4e5 + i * 10, BASE + i * 7 * DAY)
        )
    for i in range(300):  # C6 价差日频
        rows.append(
            (
                "energy_term_structure",
                "CL_BZ_SPREAD",
                "brent_wti_spread",
                3.0 + (i % 5) * 0.1,
                BASE + i * DAY,
            )
        )
    return _create_db(tmp_path / "energy.db", rows)


def test_p0d_gap_dimensions_are_filled_from_new_sources(tmp_path):
    """P0-D D1：金/油 C2（GVZ/OVX own）与 energy C6（Brent−WTI 价差 own）可点亮。"""
    # 定义/语义/日聚合登记链完整
    for factor in ("gold_implied_vol", "oil_implied_vol", "brent_wti_spread"):
        PR.get_processing(factor)
        assert S.get_semantics(factor).display_name
    assert AD.dimension_gap("precious_metal", "C2") == ""
    assert AD.dimension_gap("energy", "C2") == ""
    assert AD.dimension_gap("energy", "C6") == ""

    db = _seed_energy(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=None, min_visual_samples=250, asset_class="energy"
    )
    dims = {d["dimension"]: d for d in payload["dimensions"]}
    for dim in ("C1", "C2", "C3", "C6"):
        assert dims[dim]["status"] == "available", dim
        assert dims[dim]["source"] == "own", dim
    names = {f["factor_name"] for f in dims["C2"]["factors"]}
    assert names == {"oil_implied_vol"}
    assert {f["factor_name"] for f in dims["C6"]["factors"]} == {"brent_wti_spread"}


def test_unsupported_asset_class_is_rejected(tmp_path):
    db = _create_db(tmp_path / "empty.db", [])
    with pytest.raises(ValueError):
        P.build_eight_dim_payload(db, as_of=None, asset_class="us_etf")


def test_p0d_energy_c7_uses_open_interest_proxy(tmp_path):
    """P0-D D3：yfinance CL=F 成交量不可用 → C7 用 COT 持仓量代理（proxy，非成交量）。"""
    rows = [
        (
            "cftc_cot",
            "WTI_CRUDE_FUTURES_NYMEX",
            "open_interest",
            1.5e6 + i * 1000,
            BASE + i * 7 * DAY,
        )
        for i in range(300)
    ]
    db = _create_db(tmp_path / "energy_c7.db", rows)
    payload = P.build_eight_dim_payload(
        db, as_of=None, min_visual_samples=100, asset_class="energy"
    )
    c7 = next(d for d in payload["dimensions"] if d["dimension"] == "C7")
    assert c7["status"] == "available"
    assert c7["source"] == "proxy"
    factor = c7["factors"][0]
    assert factor["factor_name"] == "wti_open_interest"
    assert "流动性代理" in factor["display_name"]
    assert AD.dimension_gap("energy", "C7") == ""
    # 周频原始点不得被前向填充成日频
    raw_points = [p for p in factor["series"] if p["raw"] is not None]
    gaps = {raw_points[i + 1]["t"] - raw_points[i]["t"] for i in range(len(raw_points) - 1)}
    assert gaps == {7 * DAY}


def test_p2_gaps_document_prerequisite_and_workplan():
    """P0-D W4：铜 C2、US500 C3/C6/C7 的缺口原因须含前置条件与 P2 工作包。"""
    for asset_class, dim in (
        ("industrial_metal", "C2"),
        ("us_index", "C3"),
        ("us_index", "C6"),
        ("us_index", "C7"),
    ):
        reason = AD.dimension_gap(asset_class, dim)
        assert "前置" in reason, (asset_class, dim, reason)
        assert "P2" in reason, (asset_class, dim, reason)


_NEWS_FACTORS: dict[str, tuple[str, str]] = {
    # asset_class → (sub_category, factor_name)
    "precious_metal": ("GDELT_GOLD", "gold_news_volume"),
    "industrial_metal": ("GDELT_COPPER", "copper_news_volume"),
    "energy": ("GDELT_OIL", "oil_news_volume"),
    "us_index": ("GDELT_EQUITY", "equity_news_volume"),
    "us_stock": ("GDELT_NVDA", "nvda_news_volume"),
}


def _seed_gdelt_news(tmp_path: Path) -> Path:
    """五类 GDELT 关键词时间线各 300 天（日频原始条数）。"""
    rows: list[tuple] = []
    for sub, _factor in _NEWS_FACTORS.values():
        for i in range(300):
            rows.append(
                ("gdelt_timeline", sub, "article_count", 500.0 + (i % 17) * 20, BASE + i * DAY)
            )
    return _create_db(tmp_path / "news.db", rows)


def test_p0d_news_dimensions_are_filled_from_gdelt(tmp_path):
    """P0-D D2：五类 news 维由本类 GDELT 关键词时间线点亮（public，不跨类代填）。"""
    for factor in (f for _sub, f in _NEWS_FACTORS.values()):
        PR.get_processing(factor)
        sem = S.get_semantics(factor)
        assert sem.dimension == "news"
        assert sem.force_axis == S.AXIS_NON_DIRECTIONAL
    for asset_class in _NEWS_FACTORS:
        assert AD.dimension_gap(asset_class, "news") == ""

    db = _seed_gdelt_news(tmp_path)
    for asset_class, (_sub, factor) in _NEWS_FACTORS.items():
        payload = P.build_eight_dim_payload(
            db, as_of=None, min_visual_samples=100, asset_class=asset_class
        )
        dims = {d["dimension"]: d for d in payload["dimensions"]}
        news = dims["news"]
        assert news["status"] == "available", asset_class
        assert news["source"] == "public", asset_class
        assert news["factors"][0]["source_kind"] == "public", asset_class
        assert {f["factor_name"] for f in news["factors"]} == {factor}, asset_class
