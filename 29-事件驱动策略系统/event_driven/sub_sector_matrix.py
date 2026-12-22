"""sub_sector_matrix — 子板块层（事件 → 子板块 → 标的）。

SPEC: docs/SPEC-29美股子板块细分与事件推演-v0.1.md §2-§4
PLAN: docs/PLAN-29美股子板块细分与事件推演-v0.1.md P1

职责：
    1. 定义 26 个子板块（美股个股 7 + 美股 ETF 7 + 商品 8 + 避险 4）；
    2. 提供 event_type × sub_type → 子板块方向矩阵（只登记差异行）；
    3. 美股子板块**禁止继承**（未登记即不拦不放），商品/避险允许继承父桶；
    4. 输出 sub_sector_impacts 素材与 sub_sector_targets。

硬边界：
    - 只表达方向（-2..+2）与「拦哪侧」，不含仓位/价格/开仓语义；
    - 成员必须来自 22 live 注册表，SSoT 为 40 `asset_classes.py`；
    - 任何缺失/异常 FAIL-OPEN（返回空），不阻断类别层。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

__all__ = [
    "SUB_SECTOR_DEFS",
    "SUB_SECTOR_MATRIX",
    "SUB_SECTOR_MATRIX_REASONS",
    "SubSectorDef",
    "normalize_symbol",
    "resolve_sub_sector_targets",
    "sub_sector_directions",
    "sub_sectors_of",
]

# 父桶可拦截集合（与 rate_expectation_chain.RISK_BUCKETS 保持一致；
# 此处内联避免跨模块导入时的循环依赖）
_RISK_BUCKETS = frozenset(
    {"crypto_l1l2", "crypto_l3l4", "us_index", "us_etf", "us_stock", "precious_metal"}
)

_SUFFIXES = ("-USDT-SWAP", "/USDT:USDT", "/USDT", "-USDT", "-SWAP")


@dataclass(frozen=True)
class SubSectorDef:
    sector_id: str
    name: str
    parent_bucket: str
    members: tuple[str, ...] = ()
    inherit_allowed: bool = False
    inherit_from: str | None = None  # ETF 继承个股子板块时使用


# ── 26 个子板块（SPEC §2）─────────────────────────────────────────

SUB_SECTOR_DEFS: dict[str, SubSectorDef] = {
    # 美股个股（us_stock，28 只）
    "us_ai_compute": SubSectorDef(
        "us_ai_compute",
        "AI 算力与半导体",
        "us_stock",
        ("NVDA", "AMD", "AVGO", "TSM", "ASML", "MU", "ARM"),
    ),
    "us_ai_platform": SubSectorDef(
        "us_ai_platform",
        "AI 云与平台",
        "us_stock",
        ("MSFT", "GOOGL", "AMZN", "META", "AAPL", "NFLX"),
    ),
    "us_growth_theme": SubSectorDef(
        "us_growth_theme",
        "高 β 主题成长",
        "us_stock",
        ("TSLA", "DELL"),
    ),
    "us_crypto_equity": SubSectorDef(
        "us_crypto_equity",
        "加密权益代理",
        "us_stock",
        ("COIN", "MSTR", "HOOD", "CRCL"),
    ),
    "us_financials": SubSectorDef(
        "us_financials",
        "银行与资管",
        "us_stock",
        ("JPM", "GS", "V", "BRKB", "IBKR"),
    ),
    "us_energy_equity": SubSectorDef(
        "us_energy_equity",
        "能源股",
        "us_stock",
        ("XOM", "CVX", "OXY"),
    ),
    "us_industrials": SubSectorDef(
        "us_industrials",
        "工业",
        "us_stock",
        ("GE",),
    ),
    # 美股 ETF（us_etf，8 只）
    "us_etf_broad": SubSectorDef(
        "us_etf_broad",
        "宽基 ETF",
        "us_etf",
        ("SPY", "QQQ", "IWM"),
    ),
    "us_etf_semi": SubSectorDef(
        "us_etf_semi",
        "半导体 ETF",
        "us_etf",
        ("SMH",),
        inherit_from="us_ai_compute",
    ),
    "us_etf_energy": SubSectorDef(
        "us_etf_energy",
        "能源 ETF",
        "us_etf",
        ("XLE",),
        inherit_from="us_energy_equity",
    ),
    "us_etf_health": SubSectorDef(
        "us_etf_health",
        "医疗 ETF",
        "us_etf",
        ("XLV", "XBI"),
    ),
    "us_etf_nuclear": SubSectorDef(
        "us_etf_nuclear",
        "核能/铀 ETF",
        "us_etf",
        ("URNM",),
    ),
    "us_etf_financials": SubSectorDef(
        "us_etf_financials",
        "金融 ETF",
        "us_etf",
        (),  # XLF 非 live
    ),
    "us_etf_consumer": SubSectorDef(
        "us_etf_consumer",
        "消费 ETF",
        "us_etf",
        (),
    ),
    # 大宗商品
    "energy_crude": SubSectorDef(
        "energy_crude",
        "原油",
        "energy",
        ("CL", "BZ", "USO"),
        inherit_allowed=True,
    ),
    "energy_gas": SubSectorDef(
        "energy_gas",
        "天然气",
        "energy",
        ("NG",),
        inherit_allowed=True,
    ),
    "metal_gold": SubSectorDef(
        "metal_gold",
        "黄金",
        "precious_metal",
        ("XAU",),
        inherit_allowed=True,
    ),
    "metal_silver": SubSectorDef(
        "metal_silver",
        "白银",
        "precious_metal",
        ("XAG",),
        inherit_allowed=True,
    ),
    "metal_pgm": SubSectorDef(
        "metal_pgm",
        "铂/钯",
        "precious_metal",
        ("XPT", "XPD"),
        inherit_allowed=True,
    ),
    "metal_copper": SubSectorDef(
        "metal_copper",
        "铜",
        "industrial_metal",
        ("XCU",),
        inherit_allowed=True,
    ),
    "metal_aluminum": SubSectorDef(
        "metal_aluminum",
        "铝",
        "industrial_metal",
        (),
        inherit_allowed=True,
    ),
    "metal_lithium": SubSectorDef(
        "metal_lithium",
        "锂",
        "industrial_metal",
        (),
        inherit_allowed=True,
    ),
    # 避险资产（跨桶独立组）
    "haven_gold": SubSectorDef(
        "haven_gold",
        "黄金避险",
        "precious_metal",
        ("XAU",),
        inherit_allowed=True,
    ),
    "haven_treasury": SubSectorDef(
        "haven_treasury",
        "美债避险",
        "rates_credit",
        ("TLT",),
        inherit_allowed=True,
    ),
    "haven_jpy": SubSectorDef(
        "haven_jpy",
        "日元避险",
        "fx",
        (),
        inherit_allowed=True,
    ),
    "haven_usd": SubSectorDef(
        "haven_usd",
        "美元避险",
        "fx",
        (),
        inherit_allowed=True,
    ),
}


def _us_row(**values: int) -> dict[str, int]:
    """补齐 14 个美股子板块，未给出的取 0。"""
    us_ids = (
        sid for sid, d in SUB_SECTOR_DEFS.items() if d.parent_bucket in ("us_stock", "us_etf")
    )
    return {sid: int(values.get(sid, 0)) for sid in us_ids}


# ── 矩阵（SPEC §3.2；只登记差异行，商品/避险可显式覆盖继承）──────────

SUB_SECTOR_MATRIX: dict[str, dict[str, dict[str, int]]] = {
    "trade_policy": {
        "escalation": {
            **_us_row(
                us_ai_compute=-2,
                us_ai_platform=-1,
                us_growth_theme=-1,
                us_crypto_equity=-1,
                us_financials=0,
                us_energy_equity=0,
                us_industrials=-1,
                us_etf_broad=-1,
                us_etf_semi=-2,
                us_etf_energy=0,
                us_etf_health=0,
                us_etf_nuclear=-1,
                us_etf_financials=0,
                us_etf_consumer=0,
            ),
            "metal_gold": 1,
            "metal_silver": 0,
            "metal_pgm": -1,
            "metal_copper": -1,
            "energy_crude": -1,
            "haven_gold": 1,
            "haven_treasury": 1,
        },
        "relief": {
            **_us_row(
                us_ai_compute=2,
                us_ai_platform=1,
                us_growth_theme=1,
                us_crypto_equity=1,
                us_industrials=1,
                us_etf_broad=1,
                us_etf_semi=2,
                us_etf_nuclear=1,
            ),
            "metal_gold": -1,
            "metal_silver": 0,
            "metal_pgm": 1,
            "metal_copper": 1,
            "energy_crude": 1,
            "haven_gold": -1,
            "haven_treasury": -1,
        },
    },
    "sanctions": {
        "new": {
            **_us_row(
                us_ai_compute=-1,
                us_energy_equity=1,
                us_etf_semi=-1,
                us_etf_energy=1,
            ),
            "metal_gold": 1,
            "energy_crude": 2,
            "energy_gas": 1,
            "metal_copper": -1,
            "haven_gold": 1,
        },
    },
    "monetary_policy": {
        "tightening": {
            **_us_row(
                us_ai_compute=-2,
                us_ai_platform=-2,
                us_growth_theme=-2,
                us_crypto_equity=-2,
                us_industrials=-1,
                us_etf_broad=-2,
                us_etf_semi=-2,
                us_etf_health=-1,
                us_etf_nuclear=-2,
                us_etf_consumer=-1,
            ),
            "metal_gold": -2,
            "metal_silver": -2,
            "metal_copper": -1,
            "haven_gold": -2,
            "haven_treasury": -2,
        },
    },
    "macro_data": {
        "cpi_up": {
            **_us_row(
                us_ai_compute=-2,
                us_ai_platform=-2,
                us_growth_theme=-2,
                us_crypto_equity=-2,
                us_energy_equity=1,
                us_industrials=-1,
                us_etf_broad=-2,
                us_etf_semi=-2,
                us_etf_energy=1,
                us_etf_health=-1,
                us_etf_nuclear=-2,
                us_etf_consumer=-1,
            ),
            "metal_gold": -1,
            "metal_copper": -1,
            "energy_crude": 1,
            "haven_treasury": -1,
        },
    },
    "financial_stability": {
        "distress": {
            **_us_row(
                us_ai_compute=-1,
                us_ai_platform=-1,
                us_growth_theme=-2,
                us_crypto_equity=-2,
                us_financials=-2,
                us_energy_equity=-1,
                us_industrials=-1,
                us_etf_broad=-2,
                us_etf_semi=-1,
                us_etf_energy=-1,
                us_etf_health=-1,
                us_etf_nuclear=-1,
                us_etf_financials=-2,
                us_etf_consumer=-1,
            ),
            "metal_gold": 2,
            "metal_silver": 1,
            "metal_copper": -1,
            "haven_gold": 2,
            "haven_treasury": 2,
        },
    },
    "regulation_enforcement": {
        "restrictive": {
            **_us_row(
                us_ai_compute=-1,
                us_ai_platform=-2,
                us_growth_theme=-1,
                us_crypto_equity=-2,
                us_etf_broad=-1,
                us_etf_semi=-1,
            ),
            "metal_gold": 0,
            "metal_copper": 0,
            "energy_crude": 0,
        },
    },
    "product_tech": {
        "launch": _us_row(
            us_ai_compute=2,
            us_ai_platform=1,
            us_growth_theme=1,
            us_etf_broad=1,
            us_etf_semi=2,
            us_etf_nuclear=1,
        ),
        "supply": _us_row(
            us_ai_compute=1,
            us_ai_platform=1,
            us_growth_theme=1,
            us_etf_broad=1,
            us_etf_semi=1,
            us_etf_nuclear=1,
        ),
    },
}

# 行级 reason（前端可解释；测试断言每行必须非空）
SUB_SECTOR_MATRIX_REASONS: dict[tuple[str, str], str] = {
    ("trade_policy", "escalation"): "出口管制/芯片管制直接压制 AI 算力链，银行与能源股不外溢",
    ("trade_policy", "relief"): "管制缓和修复 AI 链估值，避险资产回吐",
    ("sanctions", "new"): "制裁推升能源与贵金属，科技链轻度受损",
    ("monetary_policy", "tightening"): "加息压成长估值；银行净息差不被打击（不给正分避免过度自信）",
    ("macro_data", "cpi_up"): "通胀超预期压成长、利多能源股",
    ("financial_stability", "distress"): "银行暴雷首打金融，黄金与美债避险",
    ("regulation_enforcement", "restrictive"): "反垄断/数据监管打平台不打银行",
    ("product_tech", "launch"): "产品/算力利好只作用于 AI 链",
    ("product_tech", "supply"): "供应改善轻度利好 AI 链",
}


# ── 标的归属 ──────────────────────────────────────────────────────


def _normalize(symbol: str) -> str:
    s = str(symbol or "")
    for suffix in _SUFFIXES:
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return s


def normalize_symbol(symbol: str) -> str:
    """公开别名：剥离 -USDT-SWAP 等后缀，供门禁层做标的匹配。"""
    return _normalize(symbol)


def sub_sectors_of(symbol: str) -> tuple[str, ...]:
    """标的 → 所属子板块（支持双归属，如 XAU → metal_gold + haven_gold）。"""
    norm = _normalize(symbol)
    if not norm:
        return ()
    return tuple(sid for sid, d in SUB_SECTOR_DEFS.items() if norm in d.members)


# ── 方向计算 ──────────────────────────────────────────────────────


def _block_side(value: int) -> str:
    if value < 0:
        return "long"
    if value > 0:
        return "short"
    return "none"


def sub_sector_directions(
    event_type: str,
    sub_type: str | None,
    parent_directions: Mapping[str, int] | None = None,
) -> dict[str, dict[str, Any]]:
    """返回全部 26 个子板块的方向与可拦截性。

    - 美股（inherit_allowed=False）：未登记 → value=0 / unregistered（不拦不放）；
    - 商品/避险（inherit_allowed=True）：未登记 → 继承父桶方向；
    - 无可交易标的 → no_tradable_member，永不参与拦截。
    """
    parents = parent_directions or {}
    row: dict[str, int] | None = None
    if event_type and sub_type:
        row = (SUB_SECTOR_MATRIX.get(str(event_type)) or {}).get(str(sub_type))

    out: dict[str, dict[str, Any]] = {}
    for sid, d in SUB_SECTOR_DEFS.items():
        tradable = bool(d.members)
        blockable = tradable and d.parent_bucket in _RISK_BUCKETS
        parent_value = int(parents.get(d.parent_bucket, 0) or 0)

        if not tradable:
            value, inherit, code = 0, False, "no_tradable_member"
        elif row is not None and sid in row:
            value, inherit, code = int(row[sid]), False, "registered"
        elif d.inherit_allowed:
            if d.inherit_from and row is not None and d.inherit_from in row:
                value, code = int(row[d.inherit_from]), "registry_alias"
            elif parent_value:
                value, code = parent_value, "inherit_parent"
            else:
                value, code = 0, "inherit_zero"
            inherit = True
        else:
            value, inherit, code = 0, False, "unregistered"

        out[sid] = {
            "sub_sector_id": sid,
            "name": d.name,
            "parent_bucket": d.parent_bucket,
            "value": value,
            "block_side": _block_side(value),
            "inherit": inherit,
            "tradable": tradable,
            "blockable": blockable,
            "members": len(d.members),
            "reason_code": code,
        }
    return out


def resolve_sub_sector_targets(
    event_type: str,
    sub_type: str | None,
    parent_directions: Mapping[str, int] | None,
    *,
    strength: float,
) -> list[dict[str, Any]]:
    """方向 → 子板块 target 列表（只取有方向、有标的、可拦的）。

    双归属同向去重取 max（调用方聚合），本函数只逐个产出。
    """
    try:
        strength = max(0.0, min(1.0, float(strength)))
    except (TypeError, ValueError):
        return []

    directions = sub_sector_directions(event_type, sub_type, parent_directions)
    targets: list[dict[str, Any]] = []
    for sid, item in directions.items():
        value = int(item["value"])
        if value == 0 or not item["tradable"] or not item["blockable"]:
            continue
        targets.append(
            {
                "sub_sector_id": sid,
                "parent_bucket": item["parent_bucket"],
                "direction": "long" if value > 0 else "short",
                "value": value,
                "strength": strength,
                "inherit": item["inherit"],
                "reason_code": item["reason_code"],
                "symbols": list(SUB_SECTOR_DEFS[sid].members),
            }
        )
    return targets
