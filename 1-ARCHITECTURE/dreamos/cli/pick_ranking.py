#!/usr/bin/env python3
"""荐币三组件 — 扫描器 / 过滤评估器 / 决策器（P0 · T1–T3）

定位：
    在既有「今日热门资产」链路上做增量重构，不改 42 总线 / 不写 coin_pool.json。
    本文件当前实现 T1（配置）、T2（scan）、T3（evaluate），decide() 由 T5 补齐。

口径（SPEC §9 已拍板）：
    配额 index 6 / crypto 2 / commodity 2，空席不补；归一后 ≥6.0 入榜；
    财报维 P0 仅窗口二分（crypto 恒 None）；资产池新鲜度 8 天；事件维只做低分降级。

用法：
    python3 pick_ranking.py --dry-run            # 在线：拉行情后只在终端打印摘要
    python3 pick_ranking.py --offline --dry-run  # 离线：只用本地快照（放宽新鲜度）
    python3 pick_ranking.py                      # 写 pick_candidates.json / pick_scores.json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import tempfile
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ── T1 配置区（禁止在别处散落常量） ────────────────────────────────
CATEGORY_QUOTA: Tuple[Tuple[str, int], ...] = (("index", 6), ("crypto", 2), ("commodity", 2))
TOP_N = 10
MIN_SCORE = 6.0  # 归一后入榜门槛
SHORT_MIN_SCORE = 5.0  # 空头门槛更低：需同时满足宏观逆风+赛道垫底+破位，天然更难达标
STAR_CUTS: Tuple[Tuple[float, float], ...] = (
    (9.0, 5.0),
    (8.0, 4.5),
    (7.0, 4.0),
    (6.0, 3.0),
    (5.0, 2.5),
    (4.0, 2.0),
    (3.0, 1.5),
    (2.0, 1.0),
    (0.0, 0.5),
)

BUS_MAX_AGE_HOURS = 48
SCAN_MAX_AGE_HOURS = 48
COIN_POOL_MAX_AGE_DAYS = 8
ASSET_POOL_MAX_AGE_DAYS = 8
CONTEXT_MAX_AGE_DAYS = 5

MIN_QUOTE_VOLUME_USD = float(os.environ.get("PICK_MIN_QUOTE_VOLUME_USD", "5000000"))
MIN_MARKET_CAP_USD = float(os.environ.get("PICK_MIN_MARKET_CAP_USD", "100000000"))
LIQUIDITY_TTL_HOURS = 6

REPO = Path(__file__).resolve().parents[3]
SCHED = Path(__file__).parent / "scheduler_data"

BUS_FILE = REPO / "42-神经网络交易协调层" / "runtime" / "bus_state.json"
SUBSYSTEM_SCAN_FILE = SCHED / "ranking_subsystem_signals.json"
COIN_POOL_FILE = SCHED / "coin_pool.json"
ASSET_POOL_FILE = SCHED / "ranking_asset_pool.json"
NEWS_FILE = SCHED / "ranking_news.json"
CYCLE_DIR = REPO / "40-周期神经网络系统"
OUT_CANDIDATES = SCHED / "pick_candidates.json"
OUT_SCORES = SCHED / "pick_scores.json"
OUT_RANKING = SCHED / "pick_ranking.json"
FRONTEND_CACHE_FILE = SCHED / "ranking_frontend_cache.json"
FRONTEND_CACHE_MAX_AGE_HOURS = 24
DECISION_CARD_FILE = SCHED / "ranking_decision_cards.json"
DECISION_CARD_MAX_AGE_HOURS = 36
NEWS_MAX_AGE_HOURS = 24
CONSENSUS_MIN = 0.6  # 方向共识阈值
EVENTS_PER_SYMBOL = 3

_FALLBACK_COMMODITY = {"XAU", "XAG", "XPT", "XPD", "XCU", "CL", "BZ", "NG", "USO"}
_FALLBACK_INDEX = {
    "US500",
    "US100",
    "SPX",
    "US30",
    "JP225",
    "KR200",
    "SPY",
    "QQQ",
    "IWM",
    "SMH",
    "XLE",
    "XLV",
    "XBI",
    "URNM",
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
}
_FALLBACK_US_STOCK = _FALLBACK_INDEX - {
    "US500",
    "US100",
    "SPX",
    "US30",
    "JP225",
    "KR200",
    "SPY",
    "QQQ",
    "IWM",
    "SMH",
    "XLE",
    "XLV",
    "XBI",
    "URNM",
}

_OKX_TICKERS_URL = "https://www.okx.com/api/v5/market/tickers?instType={}"
_COINGECKO_URL = (
    "https://api.coingecko.com/api/v3/coins/markets"
    "?vs_currency=usd&symbols={}&per_page=250&sparkline=false"
)


# ── 通用小工具 ────────────────────────────────────────────────────
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read_json(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _parse_ts(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _fresh(
    payload: Optional[dict], *, hours: Optional[float] = None, days: Optional[float] = None
) -> bool:
    ts = _parse_ts((payload or {}).get("generated_at"))
    if ts is None:
        return False
    limit = timedelta(hours=hours) if hours is not None else timedelta(days=days or 0)
    return _now() - ts <= limit


def _normalize_symbol(symbol: str) -> str:
    text = str(symbol or "").upper()
    for suffix in ("-USDT-SWAP", "/USDT:USDT", "/USDT", "-USDT", "-SWAP"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    return text.split("=")[0]


def _http_json(url: str, timeout: int = 8) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "pick-ranking/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ── 资产宇宙 / 品类 ───────────────────────────────────────────────
def load_universe() -> Dict[str, List[str]]:
    """读 40 域资产注册表；失败用内置兜底。返回 {commodity,index,us_stock,crypto}。"""
    path = CYCLE_DIR / "asset_classes.py"
    classes: Dict[str, Any] = {}
    if path.is_file():
        try:
            spec = importlib.util.spec_from_file_location("asset_classes_40_pick", path)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                classes = getattr(module, "ASSET_CLASSES", {}) or {}
        except Exception:
            classes = {}

    commodity = [
        sym
        for key in ("precious_metal", "industrial_metal", "energy")
        for sym in (classes.get(key, {}) or {}).get("members", [])
    ] or sorted(_FALLBACK_COMMODITY)
    us_stock = list((classes.get("us_stock", {}) or {}).get("members", [])) or sorted(
        _FALLBACK_US_STOCK
    )
    index = [
        sym
        for key in ("us_index", "us_etf", "us_stock")
        for sym in (classes.get(key, {}) or {}).get("members", [])
    ] or sorted(_FALLBACK_INDEX)

    def _dedupe(seq: List[str]) -> List[str]:
        seen, out = set(), []
        for sym in seq:
            sym = str(sym).upper()
            if sym and sym not in seen and sym != "TLT":
                seen.add(sym)
                out.append(sym)
        return out

    return {
        "commodity": _dedupe(commodity),
        "index": _dedupe(index),
        "us_stock": _dedupe(us_stock),
        "crypto": [],
    }


def category_of(symbol: str, universe: Optional[Dict[str, List[str]]] = None) -> str:
    uni = universe or load_universe()
    sym = _normalize_symbol(symbol)
    if sym.startswith("^") or sym in uni["index"]:
        return "index"
    if sym in uni["commodity"]:
        return "commodity"
    return "crypto"


# ── T2 扫描器 ────────────────────────────────────────────────────
def _votes_from_bus(payload: Optional[dict]) -> Dict[str, List[dict]]:
    votes: Dict[str, List[dict]] = {}
    for sig in (payload or {}).get("signals", []) or []:
        if not isinstance(sig, dict):
            continue
        sym = _normalize_symbol(sig.get("symbol") or "")
        direction = sig.get("direction", "neutral")
        if not sym or direction in ("neutral", "flat"):
            continue
        try:
            conf = max(0.0, min(1.0, float(sig.get("confidence", 0) or 0)))
        except (TypeError, ValueError):
            continue
        if conf < 0.05:
            continue
        votes.setdefault(sym, []).append(
            {"subsystem": sig.get("source", "unknown"), "direction": direction, "confidence": conf}
        )
    return votes


def _votes_from_scan(payload: Optional[dict]) -> Dict[str, List[dict]]:
    votes: Dict[str, List[dict]] = {}
    for sig in (payload or {}).get("signals", []) or []:
        if not isinstance(sig, dict):
            continue
        sym = _normalize_symbol(sig.get("symbol") or "")
        direction = sig.get("direction", "neutral")
        if not sym or direction in ("neutral", "flat"):
            continue
        try:
            conf = max(0.0, min(1.0, float(sig.get("confidence", 0) or 0)))
        except (TypeError, ValueError):
            continue
        votes.setdefault(sym, []).append(
            {
                "subsystem": sig.get("subsystem", "unknown"),
                "direction": direction,
                "confidence": conf,
            }
        )
    return votes


def _fetch_okx_markets() -> dict:
    markets: dict = {}
    for inst_type in ("SPOT", "SWAP"):
        payload = _http_json(_OKX_TICKERS_URL.format(inst_type))
        for row in (payload or {}).get("data", []) or []:
            inst_id = row.get("instId", "")
            if not (inst_id.endswith("-USDT") or "-USDT-" in inst_id):
                continue
            sym = _normalize_symbol(inst_id)
            try:
                last = float(row.get("last") or 0)
                raw_vol = float(row.get("volCcy24h") or 0)
            except (TypeError, ValueError):
                continue
            volume = raw_vol if inst_type == "SPOT" else raw_vol * last
            if sym and last > 0 and volume > markets.get(sym, {}).get("quote_volume_usd", 0):
                markets[sym] = {"last": last, "quote_volume_usd": volume}
    return markets


def _load_liquidity() -> dict:
    cache_file = Path(tempfile.gettempdir()) / "pick_ranking_liquidity.json"
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
        if _now() - _parse_ts(cache.get("fetched_at")) < timedelta(hours=LIQUIDITY_TTL_HOURS):
            return cache
    except Exception:
        pass
    try:
        markets = _fetch_okx_markets()
    except Exception:
        return {"markets": {}, "degraded": True}
    snapshot = {"fetched_at": _now().isoformat(), "markets": markets, "degraded": False}
    try:
        cache_file.write_text(json.dumps(snapshot), encoding="utf-8")
    except Exception:
        pass
    return snapshot


def _filter_crypto(items: List[dict], liquidity: dict) -> List[dict]:
    """加密候选须 OKX 可交易 + 24h 成交额达标；降级或无行情时全部放行（FAIL-OPEN）。"""
    if liquidity.get("degraded") or not liquidity.get("markets"):
        return items
    markets = liquidity["markets"]
    kept = []
    for item in items:
        if item["category"] != "crypto":
            kept.append(item)
            continue
        market = markets.get(item["symbol"])
        if not market:
            continue
        if market.get("quote_volume_usd", 0) < MIN_QUOTE_VOLUME_USD:
            continue
        kept.append(item)
    return kept


def scan(*, offline: bool = False) -> dict:
    """四源并集 → 候选（不做优先级判断，不补常量）。"""
    universe = load_universe()
    breakdown = {"bus": 0, "scan": 0, "coin_pool": 0, "asset_pool": 0, "frontend_cache": 0}
    candidates: Dict[str, dict] = {}

    def _add(
        symbol: str,
        source: str,
        votes: Optional[List[dict]] = None,
        price: Optional[float] = None,
        category: Optional[str] = None,
        direction: Optional[str] = None,
    ) -> None:
        sym = _normalize_symbol(symbol)
        if not sym:
            return
        item = candidates.setdefault(
            sym,
            {
                "symbol": sym,
                "category": category or category_of(sym, universe),
                "sources": [],
                "subsystem_votes": [],
                "price": None,
                "direction_hint": None,
            },
        )
        if source not in item["sources"]:
            item["sources"].append(source)
        if votes:
            item["subsystem_votes"].extend(votes)
        if price is not None and item["price"] is None:
            item["price"] = price
        if direction in ("long", "short") and not item.get("direction_hint"):
            item["direction_hint"] = direction

    bus = _read_json(BUS_FILE)
    bus_ok = offline or _fresh(bus, hours=BUS_MAX_AGE_HOURS)
    if bus_ok:
        for sym, votes in _votes_from_bus(bus).items():
            _add(sym, "bus", votes)
            breakdown["bus"] += 1

    scan_payload = _read_json(SUBSYSTEM_SCAN_FILE)
    scan_ok = offline or _fresh(scan_payload, hours=SCAN_MAX_AGE_HOURS)
    if scan_ok:
        for sym, votes in _votes_from_scan(scan_payload).items():
            _add(sym, "scan", votes)
            breakdown["scan"] += 1

    coin_pool = _read_json(COIN_POOL_FILE)
    if coin_pool and (offline or _fresh(coin_pool, days=COIN_POOL_MAX_AGE_DAYS)):
        for dir_key, hint in (("long_pool", "long"), ("short_pool", "short")):
            for entry in coin_pool.get(dir_key) or []:
                sym = _normalize_symbol(entry.get("symbol") or "")
                if sym:
                    _add(sym, "coin_pool", direction=hint)
                    breakdown["coin_pool"] += 1

    asset_pool = _read_json(ASSET_POOL_FILE)
    if asset_pool and (offline or _fresh(asset_pool, days=ASSET_POOL_MAX_AGE_DAYS)):
        for entry in asset_pool.get("items", []) or []:
            sym = _normalize_symbol(entry.get("symbol") or "")
            if not sym:
                continue
            _add(
                sym,
                "asset_pool",
                price=(entry.get("metrics") or {}).get("last_close"),
                category=entry.get("category"),
            )
            breakdown["asset_pool"] += 1

    items = list(candidates.values())
    # 第五源：现有榜单缓存（≤24h）。coin_pool/总线不产出时，靠它保住候选量不被腰斩
    frontend_cache = _read_json(FRONTEND_CACHE_FILE)
    if frontend_cache and (offline or _fresh(frontend_cache, hours=FRONTEND_CACHE_MAX_AGE_HOURS)):
        for entry in (frontend_cache.get("result") or {}).get("items", []) or []:
            sym = _normalize_symbol(entry.get("symbol") or "")
            if not sym:
                continue
            card_entry = (entry.get("decisionCard") or {}).get("entry") or {}
            signal = str(entry.get("signal") or "")
            hint = "short" if "SELL" in signal else ("long" if "BUY" in signal else None)
            _add(
                sym,
                "frontend_cache",
                price=card_entry.get("price"),
                category=entry.get("category"),
                direction=hint,
            )
            breakdown["frontend_cache"] += 1
        items = list(candidates.values())

    liquidity = {"markets": {}, "degraded": True} if offline else _load_liquidity()
    items = _filter_crypto(items, liquidity)
    for item in items:
        if item["price"] is None and item["category"] == "crypto":
            item["price"] = (liquidity.get("markets", {}).get(item["symbol"]) or {}).get("last")

    return {
        "generated_at": _now().isoformat(),
        "items": items,
        "source_breakdown": breakdown,
        "degraded": bool(liquidity.get("degraded")),
        "offline": offline,
    }


# ── T3 过滤评估器 ────────────────────────────────────────────────
_RISK_ON_QUADRANTS = {"reflation", "recovery"}
_RISK_OFF_QUADRANTS = {"deflation", "recession"}
_HIGH_IMPACTS = {"高", "high"}


def _macro_context(offline: bool) -> dict:
    rotation = _read_json(CYCLE_DIR / "asset_rotation.json")
    mapping = _read_json(CYCLE_DIR / "strategy_mapping.json")
    ctx = {"quadrant": None, "stance": None, "dxy_change_pct": None}
    if offline or _fresh(rotation, days=CONTEXT_MAX_AGE_DAYS):
        ctx["quadrant"] = ((rotation or {}).get("merrill_clock") or {}).get("quadrant")
        ctx["dxy_change_pct"] = (rotation or {}).get("dxy_change_pct")
    if offline or _fresh(mapping, days=CONTEXT_MAX_AGE_DAYS):
        ctx["stance"] = ((mapping or {}).get("strategy_suggestion") or {}).get("stance")
    return ctx


def _matrix_context(offline: bool) -> dict:
    payload = _read_json(CYCLE_DIR / "cross_asset_matrix.json")
    out: Dict[str, dict] = {}
    if payload and (offline or _fresh(payload, days=CONTEXT_MAX_AGE_DAYS)):
        out = {
            str(k).upper(): v
            for k, v in (payload.get("assets") or {}).items()
            if isinstance(v, dict)
        }
    # 40 域矩阵只维护少数锚点资产，构不成全品类截面；
    # 用资产池 3 月动量补齐，否则赛道维对所有标的恒为无源。
    asset_pool = _read_json(ASSET_POOL_FILE) or {}
    for entry in asset_pool.get("items", []) or []:
        sym = _normalize_symbol(entry.get("symbol") or "")
        mom = (entry.get("metrics") or {}).get("mom90_pct")
        if sym and isinstance(mom, (int, float)) and sym not in out:
            out[sym] = {"momentum_3m_pct": mom}
    return out


def _news_context(offline: bool) -> dict:
    payload = _read_json(NEWS_FILE)
    if not payload or not (offline or _fresh(payload, hours=24)):
        return {}
    return payload.get("by_symbol") or {}


def _tech_context(asset_pool: dict) -> Dict[str, dict]:
    """技术维输入：优先取资产池 metrics（已是真实日线计算）。"""
    tech: Dict[str, dict] = {}
    for entry in (asset_pool or {}).get("items", []) or []:
        sym = _normalize_symbol(entry.get("symbol") or "")
        metrics = entry.get("metrics") or {}
        if not sym or not metrics:
            continue
        last, ma20, ma200 = metrics.get("last_close"), metrics.get("ma20"), metrics.get("ma200")
        tech[sym] = {
            "mom7_pct": metrics.get("mom7_pct"),
            "mom30_pct": metrics.get("mom30_pct"),
            "mom90_pct": metrics.get("mom90_pct"),
            "above_ma20": (
                (last > ma20)
                if isinstance(last, (int, float)) and isinstance(ma20, (int, float))
                else None
            ),
            "above_ma200": (
                (last > ma200)
                if isinstance(last, (int, float)) and isinstance(ma200, (int, float))
                else None
            ),
            "atr_pct": metrics.get("atr_pct"),
        }
    return tech


def score_macro(category: str, macro: dict, direction: str = "long") -> Tuple[Optional[int], str]:
    quadrant, stance = macro.get("quadrant"), macro.get("stance")
    if not quadrant:
        return None, "40 域周期象限缺失"
    dxy = macro.get("dxy_change_pct")
    tail = f"，美元{'走弱' if (dxy or 0) < 0 else '走强'}" if isinstance(dxy, (int, float)) else ""

    if category == "commodity":
        if quadrant in {"stagflation", "reflation"}:
            score, text = 2, f"象限 {quadrant} 利好实物资产{tail}"
        elif quadrant in _RISK_OFF_QUADRANTS:
            score, text = 0, f"象限 {quadrant} 不利实物资产{tail}"
        else:
            score, text = 1, f"象限 {quadrant} 中性{tail}"
    elif quadrant in _RISK_ON_QUADRANTS:
        score, text = 2, f"象限 {quadrant} 风险资产顺风{('，' + stance) if stance else ''}{tail}"
    elif quadrant in {"deflation", "recession", "stagflation"}:
        score, text = 0, f"象限 {quadrant} 风险资产逆风{('，' + stance) if stance else ''}{tail}"
    else:
        score, text = 1, f"象限 {quadrant} 中性{tail}"

    # 做空视角：逆风即顺风
    if direction == "short":
        return {0: 2, 2: 0}.get(score, score), f"{text}（做空视角）"
    return score, text


def score_event(symbol: str, news: dict, calendar_high: bool) -> Tuple[Optional[int], str]:
    """P0 只能区分「有无高影响事件」，不给 2 分（2 分需 29 矩阵方向，P1 接）。"""
    if not news:
        return None, "新闻/日历快照缺失"
    events = news.get(symbol) or news.get(_normalize_symbol(symbol)) or []
    if any(str(event.get("impact")) in _HIGH_IMPACTS for event in events):
        return 0, "48h 内有高影响事件，方向未定"
    if calendar_high:
        return 0, "48h 内有高影响宏观数据"
    return 1, "48h 内无高影响数据"


def score_sector(
    symbol: str, category: str, matrix: dict, universe: dict, direction: str = "long"
) -> Tuple[Optional[int], str]:
    if not matrix:
        return None, "赛道截面数据缺失"
    peers = [
        (sym, entry.get("momentum_3m_pct"))
        for sym, entry in matrix.items()
        if category_of(sym, universe) == category
        and isinstance(entry.get("momentum_3m_pct"), (int, float))
    ]
    own = next((mom for sym, mom in peers if sym == symbol), None)
    # 商品宇宙成员少，放宽到 ≥2；其余类别需 ≥3 才有截面意义
    min_peers = 2 if category == "commodity" else 3
    if own is None or len(peers) < min_peers:
        return None, "本类赛道截面样本不足"
    peers.sort(key=lambda pair: pair[1], reverse=True)
    order = [sym for sym, _ in peers]
    pct_rank = 1.0 - order.index(symbol) / (len(order) - 1)
    if direction == "short":
        # 做空视角：赛道垫底才是机会
        if pct_rank <= 0.33:
            return 2, f"{category} 截面动量后 1/3（3 月 {own:+.1f}%，做空视角）"
        if pct_rank <= 0.67:
            return 1, f"{category} 截面动量中段（3 月 {own:+.1f}%）"
        return 0, f"{category} 截面动量前 1/3（3 月 {own:+.1f}%，做空逆风）"
    if pct_rank >= 0.67:
        return 2, f"{category} 截面动量前 1/3（3 月 {own:+.1f}%）"
    if pct_rank >= 0.33:
        return 1, f"{category} 截面动量中段（3 月 {own:+.1f}%）"
    return 0, f"{category} 截面动量后 1/3（3 月 {own:+.1f}%）"


def score_earnings(
    symbol: str, category: str, universe: dict, earnings: dict
) -> Tuple[Optional[int], str]:
    """P0：仅美股个股可给窗口二分；crypto/商品/指数 ETF 恒 None。"""
    if category != "index" or symbol not in universe.get("us_stock", []):
        return None, "该类别不适用财报维度"
    entry = earnings.get(symbol)
    if entry is None:
        return None, "财报日历缺失"
    if entry.get("in_window"):
        return 0, f"财报窗口内（{entry.get('next_date') or '日期待定'}）"
    return 1, f"财报窗口外（下次 {entry.get('next_date') or '待定'}）"


def score_tech(symbol: str, tech: dict, direction: str = "long") -> Tuple[Optional[int], str]:
    entry = tech.get(symbol)
    if not entry:
        return None, "行情数据不足"
    above20, above200, mom30 = (
        entry.get("above_ma20"),
        entry.get("above_ma200"),
        entry.get("mom30_pct"),
    )
    hits = sum([bool(above20), bool(above200), isinstance(mom30, (int, float)) and mom30 > 0])
    detail = "站上 MA20" if above20 else "跌破 MA20"
    detail += "、站上 MA200" if above200 else "、未站上 MA200"
    if isinstance(mom30, (int, float)):
        detail += f"，30 日 {mom30:+.1f}%"
    if direction == "short":
        # 做空视角：破位、动量转负才是机会
        bearish = sum(
            [
                above20 is False,
                above200 is False,
                isinstance(mom30, (int, float)) and mom30 < 0,
            ]
        )
        if bearish == 3:
            return 2, f"{detail}（做空顺风）"
        if bearish == 2:
            return 1, f"{detail}（做空）"
        return 0, f"{detail}（做空逆风）"
    if hits == 3:
        return 2, detail
    if hits == 2:
        return 1, detail
    return 0, detail


def infer_direction(item: dict, tech: dict) -> str:
    """方向来源优先级：扫描期显式提示 → 技术面推断 → 默认多头。"""
    hint = item.get("direction_hint")
    if hint in ("long", "short"):
        return hint
    entry = tech.get(item.get("symbol") or "") or {}
    mom30 = entry.get("mom30_pct")
    if entry.get("above_ma20") is False and isinstance(mom30, (int, float)) and mom30 < 0:
        return "short"
    return "long"


def stars_for(norm_score: float) -> Optional[float]:
    for floor, stars in STAR_CUTS:
        if norm_score >= floor:
            return stars
    return None


def evaluate(candidates: dict, contexts: dict) -> dict:
    """五维打分 → 缺维归一 → 门槛 → 星级/强度。纯函数（contexts 可注入）。"""
    universe = contexts.get("universe") or load_universe()
    macro = contexts.get("macro") or {}
    news = contexts.get("news") or {}
    calendar_high = bool(contexts.get("calendar_high"))
    matrix = contexts.get("matrix") or {}
    earnings = contexts.get("earnings") or {}
    tech = contexts.get("tech") or {}

    scored: List[dict] = []
    insufficient: List[dict] = []
    for item in (candidates or {}).get("items", []) or []:
        symbol, category = item["symbol"], item["category"]
        dims: Dict[str, Optional[int]] = {}
        reasons: Dict[str, str] = {}
        direction = infer_direction(item, tech)
        dims["macro"], reasons["macro"] = score_macro(category, macro, direction)
        dims["event"], reasons["event"] = score_event(symbol, news, calendar_high)
        dims["sector"], reasons["sector"] = score_sector(
            symbol, category, matrix, universe, direction
        )
        dims["earnings"], reasons["earnings"] = score_earnings(symbol, category, universe, earnings)
        dims["tech"], reasons["tech"] = score_tech(symbol, tech, direction)

        available = {k: v for k, v in dims.items() if v is not None}
        missing = sorted(k for k, v in dims.items() if v is None)
        if len(available) < 2:
            insufficient.append(
                {
                    "symbol": symbol,
                    "category": category,
                    "reason": "可得维度不足 2 个",
                    "dims": dims,
                }
            )
            continue
        raw = sum(available.values())
        max_score = 2 * len(available)
        norm = round(raw / max_score * 10, 2)
        scored.append(
            {
                "symbol": symbol,
                "category": category,
                "dims": dims,
                "dimReasons": reasons,
                "missing_dims": missing,
                "raw_score": raw,
                "max_score": max_score,
                "norm_score": norm,
                "stars": stars_for(norm),
                "signal_strength": int(round(norm * 10)),
                "sources": item.get("sources", []),
                "subsystem_votes": item.get("subsystem_votes", []),
                "direction_hint": direction,
                "price": item.get("price"),
            }
        )

    return {"generated_at": _now().isoformat(), "items": scored, "insufficient": insufficient}


def apply_quota(scored: List[dict]) -> List[dict]:
    """品类配额 2/2/6 优先；不足 10 条时按分数补齐并标 below_threshold。

    用户口径（2026-12-21）：榜单补齐十条，置信度不足如实标注，不美化分数。
    """
    ordered = sorted(scored, key=lambda x: x["norm_score"], reverse=True)
    picked: List[dict] = []
    seen: set = set()
    for category, quota in CATEGORY_QUOTA:
        taken = 0
        for item in ordered:
            if taken >= quota:
                break
            if item["symbol"] in seen or item["category"] != category:
                continue
            if item["norm_score"] < min_score_for(item):
                continue
            clone = dict(item)
            clone["below_threshold"] = False
            picked.append(clone)
            seen.add(item["symbol"])
            taken += 1
    # 补齐：跨品类按分数取；只有分数不足门槛的才标 below_threshold（配额挤出不算）
    for item in ordered:
        if len(picked) >= TOP_N:
            break
        if item["symbol"] in seen:
            continue
        clone = dict(item)
        clone["below_threshold"] = item["norm_score"] < min_score_for(item)
        picked.append(clone)
        seen.add(item["symbol"])
    picked.sort(key=lambda x: x["norm_score"], reverse=True)
    for index, item in enumerate(picked, start=1):
        item["rank"] = index
    return picked[:TOP_N]


# ── T5 决策器 ────────────────────────────────────────────────────
def _load_decision_cards(*, offline: bool = False) -> dict:
    payload = _read_json(DECISION_CARD_FILE)
    if not payload or not (offline or _fresh(payload, hours=DECISION_CARD_MAX_AGE_HOURS)):
        return {}
    items = payload.get("items")
    return items if isinstance(items, dict) else {}


def _load_news(*, offline: bool = False) -> dict:
    payload = _read_json(NEWS_FILE)
    if not payload or not (offline or _fresh(payload, hours=NEWS_MAX_AGE_HOURS)):
        return {}
    by_symbol = payload.get("by_symbol")
    return by_symbol if isinstance(by_symbol, dict) else {}


def consensus_direction(votes: List[dict]) -> Tuple[str, float, bool]:
    """返回 (方向|hold, 共识占比, 是否冲突)。"""
    longs = [v for v in votes if v.get("direction") == "long"]
    shorts = [v for v in votes if v.get("direction") == "short"]
    total = len(longs) + len(shorts)
    if total == 0:
        return "hold", 0.0, False
    team, group = ("long", longs) if len(longs) >= len(shorts) else ("short", shorts)
    ratio = len(group) / total
    conflict = ratio < CONSENSUS_MIN and bool(longs) and bool(shorts)
    return (team if ratio >= CONSENSUS_MIN else "hold"), round(ratio, 4), conflict


def _direction_signal(norm_score: float, direction: str) -> str:
    """方向优先，避免高分卖出候选被映射成买入。"""
    score = max(0.0, min(1.0, norm_score / 10.0))
    if direction in ("hold", ""):
        return "NEUTRAL"
    if direction == "short":
        return "STRONG_SELL" if score >= 0.75 else ("SELL" if score >= 0.6 else "WEAK_SELL")
    if score >= 0.75:
        return "STRONG_BUY"
    if score >= 0.6:
        return "BUY"
    return "WEAK_BUY"


def _normalize_take_profit(raw) -> List[float]:
    out: List[float] = []
    for entry in raw or []:
        value = entry.get("price") if isinstance(entry, dict) else entry
        try:
            out.append(round(float(value), 6))
        except (TypeError, ValueError):
            continue
    return out


def _align_card(decision: dict, desired: str, card_direction: Optional[str]) -> None:
    """卡片方向与榜单方向冲突时，清空价位指引并标记，避免给出反向止损。

    不镜像：空头卡片的止损在上方、多头卡片的止损在下方，整组翻转会得到
    「做多止损在上方」这类自相矛盾的价位，比不给价位更危险。
    """
    if card_direction not in ("long", "short") or card_direction == desired:
        return
    decision["directionConflict"] = True
    decision["stopLoss"] = None
    decision["takeProfit"] = []
    decision["warnings"] = list(decision.get("warnings") or []) + [
        f"卡片方向 {card_direction} 与榜单方向 {desired} 冲突，价位指引已清空"
    ]


def _card_from_pre(symbol: str, cards: dict, direction: str, price: Optional[float]) -> dict:
    pre = (cards.get(symbol) or {}) if isinstance(cards, dict) else {}
    entry = pre.get("entry") or {}
    decision = {
        "entry": {
            "price": entry.get("price") if isinstance(entry.get("price"), (int, float)) else price,
            "range": entry.get("range") or [None, None],
            "batches": entry.get("batches") or [],
        },
        "stopLoss": pre.get("stopLoss"),
        "takeProfit": _normalize_take_profit(pre.get("takeProfit")),
        "events": [],
        "riskLevel": pre.get("riskLevel") or "intermediate",
        "historicalAnalogy": pre.get("historicalAnalogy") or "",
        "inferred": bool(pre.get("inferred")),
        "directionConflict": False,
        "logic": {"bullish": [], "bearish": [], "confidence": 0.0},
    }
    if pre.get("warnings"):
        decision["warnings"] = pre["warnings"]
    if pre.get("direction"):
        decision["bcrm2Direction"] = pre["direction"]
    if pre.get("confidence") is not None:
        decision["bcrm2Confidence"] = pre["confidence"]
    _align_card(decision, direction, pre.get("direction"))
    decision["invalidLevel"] = decision.get("stopLoss")  # 失效线 = 止损
    return decision


def decide(ranked: List[dict], *, offline: bool = False) -> dict:
    """方向共识 + 决策卡合并 + 事件 + 五维证据（不改排名）。"""
    cards = _load_decision_cards(offline=offline)
    news = _load_news(offline=offline)
    items: List[dict] = []
    for item in ranked:
        symbol = item["symbol"]
        votes = item.get("subsystem_votes") or []
        direction, ratio, conflict = consensus_direction(votes)
        if direction == "hold" and not votes:
            # 无子系统票时用扫描期方向提示；都没有才按多头观察
            direction = item.get("direction_hint") or "long"
        decision = _card_from_pre(symbol, cards, direction, item.get("price"))
        events = news.get(symbol) or []
        decision["events"] = [
            {
                "date": str(e.get("date", "")),
                "name": str(e.get("name", "")),
                "impact": str(e.get("impact", "低")),
            }
            for e in events[:EVENTS_PER_SYMBOL]
            if e.get("name")
        ]
        dims = item.get("dims") or {}
        reasons = item.get("dimReasons") or {}
        decision["logic"] = {
            "bullish": [
                f"{k}: {v}"
                for k, v in reasons.items()
                if dims.get(k) is not None and (dims[k] or 0) >= 1
            ][:4],
            "bearish": [f"{k}: {v}" for k, v in reasons.items() if dims.get(k) == 0][:4],
            "confidence": round(item["norm_score"] / 10.0, 2),
        }
        items.append(
            {
                "rank": item.get("rank"),
                "symbol": symbol,
                "category": item["category"],
                "score": item["norm_score"],
                "stars": item.get("stars"),
                "signalStrength": item.get("signal_strength"),
                "signal": _direction_signal(item["norm_score"], direction),
                "direction": direction,
                "conflict": conflict,
                "belowThreshold": bool(item.get("below_threshold")),
                "consensus": ratio,
                "fiveDim": dims,
                "missingDims": item.get("missing_dims"),
                "dimReasons": reasons,
                "decisionCard": decision,
            }
        )
    return {"generated_at": _now().isoformat(), "items": items, "source": "pick_ranking"}


def _crypto_tech(symbols: List[str]) -> Dict[str, dict]:
    """为加密候选拉 OKX 日线并算技术维指标（资产池不含 crypto）。"""
    if not symbols:
        return {}
    try:
        import ranking_asset_pool as rap  # 同目录模块，脚本运行时可用
    except Exception:
        return {}
    try:
        feed = rap.OkxFeed()
    except Exception:
        return {}
    out: Dict[str, dict] = {}
    for symbol in symbols:
        try:
            candles = feed.candles(f"{symbol}-USDT")
        except Exception:
            continue
        rows: List[Tuple[int, float]] = []
        for item in candles or []:
            if isinstance(item, (list, tuple)) and len(item) >= 5:
                try:
                    rows.append((int(item[0]), float(item[4])))
                except (TypeError, ValueError):
                    continue
        rows.sort()
        closes = [close for _, close in rows if close > 0]
        if len(closes) < 30:
            continue
        last = closes[-1]
        ma20 = sum(closes[-20:]) / 20
        tail200 = closes[-200:]
        ma200 = sum(tail200) / len(tail200)
        out[symbol] = {
            "mom7_pct": _pct_change(closes, last, 7),
            "mom30_pct": _pct_change(closes, last, 30),
            "mom90_pct": _pct_change(closes, last, 90),
            "above_ma20": last > ma20,
            "above_ma200": last > ma200,
            "atr_pct": None,
        }
    return out


def _pct_change(closes: List[float], last: float, periods: int) -> Optional[float]:
    if len(closes) <= periods:
        return None
    base = closes[-1 - periods]
    return round((last / base - 1) * 100, 2) if base else None


def load_contexts(*, offline: bool = False) -> dict:
    asset_pool = _read_json(ASSET_POOL_FILE) or {}
    return {
        "universe": load_universe(),
        "macro": _macro_context(offline),
        "news": _news_context(offline),
        "calendar_high": False,  # P0 未接经济日历实时判定，由 T9/P1 补
        "matrix": _matrix_context(offline),
        "earnings": {},
        "tech": _tech_context(asset_pool),
    }


def min_score_for(item: dict) -> float:
    """空头用更低门槛（5.0），多头维持 6.0。"""
    return SHORT_MIN_SCORE if item.get("direction_hint") == "short" else MIN_SCORE


def build(*, offline: bool = False) -> dict:
    candidates = scan(offline=offline)
    contexts = load_contexts(offline=offline)
    if not offline:
        crypto_missing = [
            item["symbol"]
            for item in candidates["items"]
            if item["category"] == "crypto" and item["symbol"] not in contexts["tech"]
        ]
        crypto_tech = _crypto_tech(crypto_missing)
        contexts["tech"].update(crypto_tech)
        # 加密赛道截面：用同一批日线的 3 月动量补齐（40 域矩阵不含这些币）
        for symbol, values in crypto_tech.items():
            contexts["matrix"].setdefault(symbol, {})["momentum_3m_pct"] = values.get("mom90_pct")
    scored = evaluate(candidates, contexts)
    ranked = apply_quota(scored["items"])
    final = decide(ranked, offline=offline)
    return {"candidates": candidates, "scored": scored, "ranked": ranked, "final": final}


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def main() -> int:
    parser = argparse.ArgumentParser(description="荐币三组件（扫描器 / 过滤评估器）")
    parser.add_argument("--offline", action="store_true", help="只用本地快照，放宽新鲜度校验")
    parser.add_argument("--dry-run", action="store_true", help="只打印摘要，不写产物")
    args = parser.parse_args()

    result = build(offline=args.offline)
    candidates, scored, final = result["candidates"], result["scored"], result["final"]

    print(f"[scan] 候选 {len(candidates['items'])} 个  breakdown={candidates['source_breakdown']}")
    print(f"[eval] 可评估 {len(scored['items'])} / 不可评估 {len(scored['insufficient'])}")
    for item in final["items"]:
        dims = " ".join(
            f"{k}={'-' if v is None else v}" for k, v in (item["fiveDim"] or {}).items()
        )
        card = item["decisionCard"]
        conflict = " ⚠方向冲突" if card.get("directionConflict") else ""
        print(
            f"  #{item['rank']} {item['category']:<9} {item['symbol']:<7} score={item['score']:<5} "
            f"stars={item['stars']} strength={item['signalStrength']}% signal={item['signal']} "
            f"dir={item['direction']}{conflict} [{dims}]"
        )
        print(
            f"      入场 {card['entry'].get('range')} ｜ 止损 {card.get('stopLoss')} ｜ "
            f"止盈 {card.get('takeProfit')} ｜ 失效线 {card.get('invalidLevel')}"
        )
        for key, text in (item["dimReasons"] or {}).items():
            print(f"      {key}: {text}")
    print(f"[quota] 入榜 {len(final['items'])} 条（配额 index6/crypto2/commodity2，空席不补）")

    if not args.dry_run:
        _write(OUT_CANDIDATES, candidates)
        _write(
            OUT_SCORES,
            {
                "generated_at": scored["generated_at"],
                "items": scored["items"],
                "insufficient": scored["insufficient"],
                "ranked": result["ranked"],
            },
        )
        _write(OUT_RANKING, final)
        print(f"[write] {OUT_CANDIDATES}\n[write] {OUT_SCORES}\n[write] {OUT_RANKING}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
