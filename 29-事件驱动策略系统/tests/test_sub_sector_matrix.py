"""test_sub_sector_matrix.py — P1 RED：美股/商品/避险子板块定义与事件矩阵

SPEC: docs/SPEC-29美股子板块细分与事件推演-v0.1.md §2 / §3 / §4
PLAN: docs/PLAN-29美股子板块细分与事件推演-v0.1.md P1-1 ~ P1-4

被测模块（尚未实现）: event_driven/sub_sector_matrix.py

契约:
    SUB_SECTOR_DEFS   : dict[sub_sector_id, SubSectorDef]
    SUB_SECTOR_MATRIX : dict[event_type, dict[sub_type, dict[sub_sector_id, int]]]
    sub_sectors_of(symbol) -> tuple[str, ...]
    sub_sector_directions(event_type, sub_type, parent_directions) -> dict[sub_id, dict]
    resolve_sub_sector_targets(event_type, sub_type, parent_directions, strength) -> list[dict]

硬约束（评审 P0-1）:
    - 美股 14 个子板块 inherit_allowed=False，未登记即 block_side=none（不拦不放）；
    - 商品/避险 inherit_allowed=True，可继承父桶方向；
    - 成员必须来自 22 live 注册表，禁止虚构标的。
"""

from __future__ import annotations  # noqa: I001

import json
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_LIVE = json.loads((_ROOT / "22-执行引擎中心/config/live_symbols.json").read_text())
_LIVE_SYMBOLS = set(_LIVE["symbols"])


def _m():
    import event_driven.sub_sector_matrix as m

    return m


# ================================================================
# A. 定义完整性
# ================================================================


def test_all_sub_sectors_registered():
    m = _m()
    assert len(m.SUB_SECTOR_DEFS) == 26, sorted(m.SUB_SECTOR_DEFS)


US_ALL = [
    "us_ai_compute",
    "us_ai_platform",
    "us_growth_theme",
    "us_crypto_equity",
    "us_financials",
    "us_energy_equity",
    "us_industrials",
    "us_etf_broad",
    "us_etf_semi",
    "us_etf_energy",
    "us_etf_health",
    "us_etf_nuclear",
    "us_etf_financials",
    "us_etf_consumer",
]


def test_us_sub_sectors_forbid_inherit():
    m = _m()
    for sid in US_ALL:
        assert m.SUB_SECTOR_DEFS[sid].inherit_allowed is False, sid


@pytest.mark.parametrize(
    "sid",
    [
        "energy_crude",
        "energy_gas",
        "metal_gold",
        "metal_silver",
        "metal_pgm",
        "metal_copper",
        "metal_aluminum",
        "metal_lithium",
        "haven_gold",
        "haven_treasury",
        "haven_jpy",
        "haven_usd",
    ],
)
def test_commodity_and_haven_allow_inherit(sid):
    m = _m()
    assert m.SUB_SECTOR_DEFS[sid].inherit_allowed is True


def test_members_are_all_live_tradable():
    m = _m()
    bad = []
    for sid, d in m.SUB_SECTOR_DEFS.items():
        for sym in d.members:
            if sym not in _LIVE_SYMBOLS:
                bad.append((sid, sym))
    assert not bad, bad


# ================================================================
# B. 成员覆盖：子板块并集 = 父桶并集
# ================================================================


@pytest.mark.parametrize(
    "parent_bucket",
    ["us_stock", "us_etf", "energy", "industrial_metal", "precious_metal"],
)
def test_members_cover_parent_bucket(parent_bucket):
    m = _m()
    union = set()
    for d in m.SUB_SECTOR_DEFS.values():
        if d.parent_bucket == parent_bucket:
            union |= set(d.members)
    expected = {
        "us_stock": {
            "NVDA",
            "AMD",
            "AVGO",
            "TSM",
            "ASML",
            "MU",
            "ARM",
            "AAPL",
            "MSFT",
            "GOOGL",
            "AMZN",
            "META",
            "NFLX",
            "TSLA",
            "GS",
            "JPM",
            "V",
            "BRKB",
            "IBKR",
            "COIN",
            "MSTR",
            "HOOD",
            "CRCL",
            "XOM",
            "CVX",
            "OXY",
            "GE",
            "DELL",
        },
        "us_etf": {"SPY", "QQQ", "IWM", "SMH", "XLE", "XLV", "XBI", "URNM"},
        "energy": {"CL", "BZ", "NG", "USO"},
        "industrial_metal": {"XCU"},
        "precious_metal": {"XAU", "XAG", "XPT", "XPD"},
    }[parent_bucket]
    assert union == expected, (parent_bucket, sorted(expected - union), sorted(union - expected))


def test_no_tradable_member_flagged():
    m = _m()
    for sid in (
        "us_etf_financials",
        "us_etf_consumer",
        "metal_aluminum",
        "metal_lithium",
        "haven_jpy",
        "haven_usd",
    ):
        assert m.SUB_SECTOR_DEFS[sid].members == (), sid


# ================================================================
# C. 矩阵完整性：美股 14 板块 × 登记行必须显式
# ================================================================


REGISTERED_ROWS = [
    ("trade_policy", "escalation"),
    ("trade_policy", "relief"),
    ("sanctions", "new"),
    ("monetary_policy", "tightening"),
    ("macro_data", "cpi_up"),
    ("financial_stability", "distress"),
    ("regulation_enforcement", "restrictive"),
    ("product_tech", "launch"),
    ("product_tech", "supply"),
]


@pytest.mark.parametrize("event_type,sub_type", REGISTERED_ROWS)
def test_us_sectors_explicitly_registered(event_type, sub_type):
    m = _m()
    row = m.SUB_SECTOR_MATRIX[event_type][sub_type]
    missing = [sid for sid in US_ALL if sid not in row]
    assert not missing, (event_type, sub_type, missing)


@pytest.mark.parametrize("event_type,sub_type", REGISTERED_ROWS)
def test_registered_row_has_reason(event_type, sub_type):
    m = _m()
    assert m.SUB_SECTOR_MATRIX_REASONS.get((event_type, sub_type)), (event_type, sub_type)


# ================================================================
# D. 方向语义（案例 C1 / C2 / C3 / C4）
# ================================================================


def test_chip_control_hits_ai_chain_not_banks():
    m = _m()
    dirs = m.sub_sector_directions("trade_policy", "escalation", {})
    assert dirs["us_ai_compute"]["value"] == -2
    assert dirs["us_ai_compute"]["block_side"] == "long"
    assert dirs["us_etf_semi"]["value"] == -2
    assert dirs["us_financials"]["value"] == 0
    assert dirs["us_financials"]["block_side"] == "none"
    assert dirs["metal_gold"]["value"] == 1


def test_chip_control_metals_not_inherit_haven_booster():
    """贵金属在贸易管制下不得继承『避险式』父桶 +2：银/铂钯工业属性更强。"""
    m = _m()
    dirs = m.sub_sector_directions("trade_policy", "escalation", {"precious_metal": 2})
    assert dirs["metal_gold"]["value"] == 1
    assert dirs["metal_silver"]["value"] == 0
    assert dirs["metal_pgm"]["value"] <= 0
    assert dirs["metal_pgm"]["inherit"] is False


def test_hike_hits_growth_not_banks():
    m = _m()
    dirs = m.sub_sector_directions("monetary_policy", "tightening", {})
    assert dirs["us_ai_compute"]["value"] == -2
    assert dirs["us_ai_platform"]["value"] == -2
    assert dirs["us_financials"]["value"] == 0
    assert dirs["metal_gold"]["value"] == -2


def test_bank_distress_hits_financials_and_gold():
    m = _m()
    dirs = m.sub_sector_directions("financial_stability", "distress", {})
    assert dirs["us_financials"]["value"] == -2
    assert dirs["metal_gold"]["value"] == 2
    assert dirs["haven_gold"]["value"] == 2


def test_antitrust_hits_platform_not_banks():
    m = _m()
    dirs = m.sub_sector_directions("regulation_enforcement", "restrictive", {})
    assert dirs["us_ai_platform"]["value"] == -2
    assert dirs["us_financials"]["value"] == 0


# ================================================================
# E. 继承与未登记
# ================================================================


def test_us_unregistered_is_block_none():
    """金融危机外的未登记事件：美股不继承，不拦不放。"""
    m = _m()
    dirs = m.sub_sector_directions("geopolitical_conflict", "escalation", {"us_stock": -2})
    assert dirs["us_ai_compute"]["value"] == 0
    assert dirs["us_ai_compute"]["block_side"] == "none"
    assert dirs["us_ai_compute"]["reason_code"] == "unregistered"


def test_commodity_inherits_parent():
    m = _m()
    dirs = m.sub_sector_directions("geopolitical_conflict", "escalation", {"energy": 2})
    assert dirs["energy_crude"]["value"] == 2
    assert dirs["energy_crude"]["inherit"] is True
    assert dirs["energy_crude"]["reason_code"] == "inherit_parent"


def test_no_tradable_member_never_blocks():
    m = _m()
    dirs = m.sub_sector_directions("trade_policy", "escalation", {})
    assert dirs["us_etf_financials"]["tradable"] is False
    assert dirs["us_etf_financials"]["blockable"] is False
    assert dirs["us_etf_financials"]["reason_code"] == "no_tradable_member"


# ================================================================
# F. 标的归属与双归属
# ================================================================


def test_dual_ownership_gold():
    m = _m()
    assert set(m.sub_sectors_of("XAU")) == {"metal_gold", "haven_gold"}


def test_symbol_mapping():
    m = _m()
    assert m.sub_sectors_of("NVDA") == ("us_ai_compute",)
    assert m.sub_sectors_of("JPM") == ("us_financials",)
    assert m.sub_sectors_of("SMH") == ("us_etf_semi",)
    assert m.sub_sectors_of("UNKNOWN") == ()


# ================================================================
# G. 目标解析
# ================================================================


def test_targets_only_for_registered_tradable():
    m = _m()
    targets = m.resolve_sub_sector_targets("trade_policy", "escalation", {}, strength=0.82)
    ids = {t["sub_sector_id"] for t in targets}
    assert "us_ai_compute" in ids
    assert "us_etf_financials" not in ids
    assert "us_financials" not in ids  # 显式 0
    for t in targets:
        assert t["symbols"]
        assert t["direction"] in ("long", "short")
        assert t["strength"] == pytest.approx(0.82)
