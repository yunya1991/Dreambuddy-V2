"""单币基本面排名器 — CoinFundamentalRanker。

基于 Artemis Fundamentals 架构（Revenue Stability / MC/Fees Mean Reversion /
TVL Growth Momentum / Revenue Quality），覆盖三类资产：
  - crypto_usdt（加密货币）：DeFiLlama TVL/Fees + CoinGecko market_cap
  - us_stock（美股）：yfinance PE/margins/ROE/revenueGrowth
  - precious_metal（贵金属）：yfinance ETF + FRED T10YIE

Shadow 模式：只计算 + 记录 + 审计，不参与任何交易决策。
开关：enable_coin_fundamental_ranker（默认 False）

Phase B1：数据类 + 映射表 + 分类函数。
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_PARENT_DIR = os.path.dirname(_THIS_DIR)
# 脚本直接运行时(python3 script.py)，需父目录在 path 上才能 import force_vector.*
for p in (_PARENT_DIR, _THIS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)


# ===========================================================================
# 开关 + 路径
# ===========================================================================

# 总开关（默认 False，Shadow 模式：只计算 + 记录 + 审计，不参与交易决策）
ENABLE_COIN_FUNDAMENTAL_RANKER = False

# Shadow 审计日志默认路径：11-易经推理系统/scripts/runtime/coin_fundamental_shadow.jsonl
# force_vector → memory_l4 → scripts，然后 + runtime
_RUNTIME_DIR = os.path.normpath(os.path.join(_THIS_DIR, "..", "..", "runtime"))
SHADOW_JSONL_PATH = os.path.join(_RUNTIME_DIR, "coin_fundamental_shadow.jsonl")

# data_center.db 默认路径：dreambuddy-v2/18-数据获取中心/data_center.db
# force_vector → memory_l4 → scripts → 11-易经推理系统 → dreambuddy-v2（4级）
_REPO = os.path.normpath(os.path.join(_THIS_DIR, "..", "..", "..", ".."))
DEFAULT_DB_PATH = os.path.join(_REPO, "18-数据获取中心", "data_center.db")


# ===========================================================================
# 映射表
# ===========================================================================

# BDSM 权威币种池（10 币） — BTC 为 L1 龙头于 L1 代理信号就绪后纳入；
# SKY 暂移除，待原生 collector 补齐后再评估纳入。
# 2026-09-06 新增 ZEC（L1 隐私币）、ARB（L2 龙头）
# 所有需要引用 BDSM 池的模块（polling_trader、data_server、p0_backtest_verify 等）
# 都应该从这里 import BDSM_COINS，避免散落硬编码
BDSM_COINS: frozenset = frozenset(
    {"UNI", "PUMP", "HYPE", "AAVE", "SOL", "CRCL", "ETH", "BTC", "ZEC", "ARB"}
)

# 加密货币映射：币种符号 → (CoinGecko coin_id, DeFiLlama protocol_slug)
# defillama_slug 为 None 表示该币是 L1 链而非 DeFi protocol（无费用数据）
CRYPTO_MAP: Dict[str, Dict[str, Optional[str]]] = {
    "BTC": {"coingecko_id": "bitcoin", "defillama_slug": None},
    "ETH": {"coingecko_id": "ethereum", "defillama_slug": None},
    "SOL": {"coingecko_id": "solana", "defillama_slug": None},
    "UNI": {"coingecko_id": "uniswap", "defillama_slug": "uniswap"},
    "LINK": {"coingecko_id": "chainlink", "defillama_slug": "chainlink"},
    "AAVE": {"coingecko_id": "aave", "defillama_slug": "aave"},
    # --- Phase G 关注范围扩展（可持续回购项目）---
    # SKY: 协议盈余回购，稳定来源（BDSM RQ=高）
    "SKY": {"coingecko_id": "sky-ecosystem", "defillama_slug": "sky"},
    # PUMP: Pump.fun 交易费回购，规模大（BDSM SI=高）
    "PUMP": {"coingecko_id": "pump-fun", "defillama_slug": "pump-fun"},
    # --- Phase E 闭环三案例锚定（E6 扩展）---
    # HYPE: Hyperliquid，盈收强+估值稳，P3 估值修复案例锚定
    "HYPE": {"coingecko_id": "hyperliquid", "defillama_slug": "hyperliquid"},
    # CRCL: 主网预期驱动案例锚定，coingecko_id 视实际可用性调整
    # 注：DeFiLlama slug 为 None（非 DeFi protocol 类，无费用数据）
    "CRCL": {"coingecko_id": "acrocalctoken", "defillama_slug": None},
    # ZEC: L1 隐私币龙头，DeFiLlama 无 protocol 数据（NVT 估值）
    "ZEC": {"coingecko_id": "zcash", "defillama_slug": None},
    # ARB: L2 Arbitrum 治理代币，DeFiLlama 有 protocol 费用数据
    "ARB": {"coingecko_id": "arbitrum", "defillama_slug": "arbitrum"},
    # --- SECTOR_MAP 全量补全（供 query_valuation_percentile / sector_waterline 使用）---
    # 与 coin_fundamental_crypto.py._SECTOR_COIN_META 保持 1:1 对齐
    # DEX
    "CRV": {"coingecko_id": "curve-dao-token", "defillama_slug": "curve-dex"},
    "1INCH": {"coingecko_id": "1inch", "defillama_slug": "1inch"},
    "CAKE": {"coingecko_id": "pancakeswap-token", "defillama_slug": "pancakeswap"},
    # SUSHI 有意使用 classic(sushiswap) 口径，非聚合 sushi；改动需同步 coverage/backfill。
    "SUSHI": {"coingecko_id": "sushi", "defillama_slug": "sushiswap"},
    # Lending
    # COMP 有意使用 V3(compound-v3) 口径；旧 compound slug 已失效。
    "COMP": {"coingecko_id": "compound-governance-token", "defillama_slug": "compound-v3"},
    "MKR": {"coingecko_id": "maker", "defillama_slug": "makerdao"},
    "LDO": {"coingecko_id": "lido-dao", "defillama_slug": "lido"},
    # L1
    "BNB": {"coingecko_id": "binancecoin", "defillama_slug": None},
    "ADA": {"coingecko_id": "cardano", "defillama_slug": None},
    "AVAX": {"coingecko_id": "avalanche-2", "defillama_slug": None},
    "NEAR": {"coingecko_id": "near", "defillama_slug": None},
    # L2
    "OP": {"coingecko_id": "optimism", "defillama_slug": None},
    "MATIC": {"coingecko_id": "matic-network", "defillama_slug": "polygon"},
    "STX": {"coingecko_id": "blockstack", "defillama_slug": "stacks"},
    # Meme
    "DOGE": {"coingecko_id": "dogecoin", "defillama_slug": None},
    "SHIB": {"coingecko_id": "shiba-inu", "defillama_slug": None},
    "PEPE": {"coingecko_id": "pepe", "defillama_slug": None},
    "WIF": {"coingecko_id": "dogwifhat", "defillama_slug": None},
    # Perp DEX
    "GMX": {"coingecko_id": "gmx", "defillama_slug": "gmx"},
    "GNS": {"coingecko_id": "gains-network", "defillama_slug": "gains-network"},
    "DYDX": {"coingecko_id": "dydx", "defillama_slug": "dydx"},
}

# 美股映射：股票代码 → yfinance symbol（1:1，预留未来 ticker 别名）
STOCK_MAP: Dict[str, str] = {
    "NVDA": "NVDA",
    "AAPL": "AAPL",
    "MSFT": "MSFT",
    "TSLA": "TSLA",
    "GOOGL": "GOOGL",
    "META": "META",
}

# 贵金属映射：金属代码 → (yfinance ETF, FRED series)
METAL_MAP: Dict[str, Dict[str, str]] = {
    "XAUUSD": {"yfinance_etf": "GLD", "fred_series": "T10YIE"},
    "XAGUSD": {"yfinance_etf": "SLV", "fred_series": "T10YIE"},
}


# ===========================================================================
# 数据类
# ===========================================================================


@dataclass
class CoinFundamentalSignal:
    """单币基本面信号 — Shadow 模式输出。

    fundamental_score: 等权合成四子信号后的综合分数 [-1.0, +1.0]
    rank: S(≥2子信号>0.5) / A(≥1子信号>0.5) / B(中性) / C(score<-0.3)
    sub_signals: 四个基本面子信号名称→值
    data_quality: sufficient(全4信号) / partial(缺失≤2) / insufficient(缺失>2)
    confidence: 数据覆盖率和信号一致性的综合置信度 [0.0, 1.0]
    error: FAIL-OPEN 时的错误信息（正常为 None）

    Phase E 闭环字段（E4 扩展）：
    current_phase: P1_EXPECTATION / P2_REVENUE_EXPANSION / P3_VALUATION_RECOVERY
    phase_confidence: [0,1] 阶段识别三因子一致性
    phase_switch_triggers: 触发评估的事件/阈值清单
    phase_strategy_hint: 来自 3.8 阶段策略映射表的提示
    """

    coin: str  # 币种标识 (BTC/UNI/NVDA/XAUUSD等)
    asset_class: str  # crypto_usdt / us_stock / precious_metal
    fundamental_score: float  # 综合基本面分数 [-1.0, +1.0]
    rank: str  # S/A/B/C 等级
    sub_signals: Dict[str, float]  # 四个子信号名称→值
    data_quality: str  # sufficient / partial / insufficient
    confidence: float  # 置信度 [0.0, 1.0]
    timestamp: str  # ISO8601 计算时间
    error: Optional[str] = None  # 异常时的错误信息（FAIL-OPEN）
    # --- Phase E 闭环字段（E4 新增，默认中性 P2）---
    current_phase: str = "P2_REVENUE_EXPANSION"
    phase_confidence: float = 0.0
    phase_switch_triggers: List[str] = field(default_factory=list)
    phase_strategy_hint: Dict[str, Any] = field(default_factory=dict)
    # --- 真实行情字段（用于榜单决策卡入场价/止损/止盈）---
    current_price: float = 0.0  # 实时市场价（USD），0 表示不可用
    atr: float = 0.0  # 14 日 ATR（USD），0 表示不可用
    # P0-06：90d 正常化收入影子结果；不得参与旧七信号数值遍历。
    normalized_revenue: Dict[str, Any] = field(default_factory=dict)
    # v2 纵向估值分位（0-100）只供影子快照消费；不得留在 sub_signals 参与旧决策。
    shadow_valuation_percentile: Optional[float] = None


# ===========================================================================
# 分类 + 映射函数
# ===========================================================================


def classify_asset_class(coin: str) -> Optional[str]:
    """分类资产类别。

    Returns:
        "crypto_usdt" / "us_stock" / "precious_metal" / None
    """
    if coin in CRYPTO_MAP:
        return "crypto_usdt"
    if coin in STOCK_MAP:
        return "us_stock"
    if coin in METAL_MAP:
        return "precious_metal"
    return None


def get_protocol_mapping(coin: str) -> Optional[str]:
    """获取 DeFiLlama protocol slug（仅 DeFi protocol 类加密货币有值）。

    BTC/ETH 等 L1 链返回 None（它们是链而非 protocol）。
    """
    info = CRYPTO_MAP.get(coin)
    if info is None:
        return None
    return info.get("defillama_slug")


def get_coingecko_id(coin: str) -> Optional[str]:
    """获取 CoinGecko coin_id（仅加密货币有值）。"""
    info = CRYPTO_MAP.get(coin)
    if info is None:
        return None
    return info.get("coingecko_id")


def get_yfinance_symbol(coin: str) -> Optional[str]:
    """获取 yfinance symbol（美股和贵金属有值，加密货币返回 None）。"""
    if coin in STOCK_MAP:
        return STOCK_MAP[coin]
    if coin in METAL_MAP:
        return METAL_MAP[coin]["yfinance_etf"]
    return None


def get_metal_fred_series(coin: str) -> Optional[str]:
    """获取贵金属对应的 FRED series ID（仅贵金属有值）。"""
    info = METAL_MAP.get(coin)
    if info is None:
        return None
    return info.get("fred_series")


# ===========================================================================
# B5: 主模块合成 — compute_signal + compute_for_coins + write_shadow
# ===========================================================================
# 子模块 compute_all 延迟导入避免循环依赖（子模块 import ranker 的映射函数）
# 模块级变量供测试 mock patch 路径 force_vector.coin_fundamental_ranker.{name}

crypto_compute_all = None
stock_compute_all = None
metal_compute_all = None


def _get_crypto_compute_all():
    global crypto_compute_all
    if crypto_compute_all is None:
        from force_vector.coin_fundamental_crypto import compute_all

        crypto_compute_all = compute_all
    return crypto_compute_all


def _get_stock_compute_all():
    global stock_compute_all
    if stock_compute_all is None:
        from force_vector.coin_fundamental_stock import compute_all

        stock_compute_all = compute_all
    return stock_compute_all


def _get_metal_compute_all():
    global metal_compute_all
    if metal_compute_all is None:
        from force_vector.coin_fundamental_metal import compute_all

        metal_compute_all = compute_all
    return metal_compute_all


# 原四信号（Artemis Fundamentals 架构）
_ORIGINAL_SIGNALS = frozenset(
    {
        "revenue_stability",
        "mc_fees_mean_reversion",
        "tvl_growth_momentum",
        "revenue_quality",
    }
)
# 阶段识别信号（E5/E6/E7 BDSM 三维度）
_PHASE_SIGNALS = frozenset(
    {
        "supply_shrinkage_intensity",
        "value_capture_delta",
        "revenue_sustainability",
    }
)


def _synthesize_score(sub_signals: Dict[str, float]) -> float:
    """分层加权合成子信号 → fundamental_score.

    七信号分层加权（对齐 project_memory 约束）：
      - 原四信号等权占 50%
      - E5/E6/E7 各占约 16.67%（50%/3）

    向后兼容：
      - 仅原四信号（stock/metal）→ 等权合成
      - 仅阶段信号（边缘情况）→ 等权合成

    Returns:
        [-1.0, +1.0]
    """
    if not sub_signals:
        return 0.0
    orig_values = [v for k, v in sub_signals.items() if k in _ORIGINAL_SIGNALS]
    phase_values = [v for k, v in sub_signals.items() if k in _PHASE_SIGNALS]
    orig_score = sum(orig_values) / len(orig_values) if orig_values else 0.0
    phase_score = sum(phase_values) / len(phase_values) if phase_values else 0.0
    if orig_values and phase_values:
        # 七信号：原四50% + 阶段三50%
        raw = orig_score * 0.5 + phase_score * 0.5
    elif orig_values:
        raw = orig_score  # 仅原四（stock/metal）
    elif phase_values:
        raw = phase_score  # 仅阶段（边缘）
    else:
        raw = 0.0
    return max(-1.0, min(1.0, raw))


def _determine_rank(score: float, sub_signals: Dict[str, float]) -> str:
    """等级映射：S / A / B / C。

    - S：score > 0.6 且 ≥2 个子信号 > 0.5（趋势持仓候选）
    - A：score > 0.3（优先关注）
    - B：-0.3 ~ 0.3（正常）
    - C：score < -0.3（谨慎）
    """
    strong_count = sum(1 for v in sub_signals.values() if v > 0.5)
    if score > 0.6 and strong_count >= 2:
        return "S"
    if score > 0.3:
        return "A"
    if score < -0.3:
        return "C"
    return "B"


def _determine_data_quality(sub_signals: Dict[str, float]) -> str:
    """数据质量：sufficient / partial / insufficient。

    - sufficient：全 4 信号非 0
    - partial：1-2 信号为 0
    - insufficient：>2 信号为 0（含全 0）
    """
    if not sub_signals:
        return "insufficient"
    zero_count = sum(1 for v in sub_signals.values() if v == 0.0)
    total = len(sub_signals)
    if zero_count == 0:
        return "sufficient"
    if zero_count <= total // 2:
        return "partial"
    return "insufficient"


def _compute_confidence(sub_signals: Dict[str, float]) -> float:
    """置信度 = 非零信号数 / 总信号数。"""
    if not sub_signals:
        return 0.0
    non_zero = sum(1 for v in sub_signals.values() if v != 0.0)
    return max(0.0, min(1.0, non_zero / len(sub_signals)))


def compute_signal(coin: str, db_path: str = None) -> CoinFundamentalSignal:
    """主入口：计算指定币种的基本面信号。

    1. classify_asset_class → 分派到 crypto/stock/metal compute_all
    2. 等权合成 fundamental_score
    3. 等级映射 S/A/B/C
    4. data_quality + confidence

    FAIL-OPEN：任何异常 → fundamental_score=0.0, rank="B",
              data_quality="insufficient", error=异常信息。
    """
    # 默认 db_path：FV_STORE_BACKEND=dal 时读 19-DAL，否则保持 18-DB
    if db_path is None:
        try:
            from force_vector._store_port import dal_db_path, dal_enabled

            db_path = dal_db_path() if dal_enabled() else DEFAULT_DB_PATH
        except ImportError:
            db_path = DEFAULT_DB_PATH

    now = datetime.now(timezone.utc).astimezone().isoformat()
    neutral = CoinFundamentalSignal(
        coin=coin,
        asset_class="",
        fundamental_score=0.0,
        rank="B",
        sub_signals={},
        data_quality="insufficient",
        confidence=0.0,
        timestamp=now,
        error="neutral default",
    )

    try:
        asset_class = classify_asset_class(coin)
        if asset_class is None:
            neutral.error = f"unknown coin: {coin}"
            neutral.asset_class = "unknown"
            return neutral

        neutral.asset_class = asset_class

        # 分派到子模块
        if asset_class == "crypto_usdt":
            fn = _get_crypto_compute_all()
            sub_signals = fn(coin, db_path)
        elif asset_class == "us_stock":
            fn = _get_stock_compute_all()
            sub_signals = fn(coin, db_path)
        elif asset_class == "precious_metal":
            fn = _get_metal_compute_all()
            sub_signals = fn(coin, db_path)
        else:
            neutral.error = f"unsupported asset_class: {asset_class}"
            return neutral

        normalized_revenue = sub_signals.pop("normalized_revenue", {})
        if not isinstance(normalized_revenue, dict):
            normalized_revenue = {}
        shadow_pct_raw = sub_signals.pop("valuation_percentile", None)
        try:
            shadow_valuation_percentile = (
                float(shadow_pct_raw) if shadow_pct_raw is not None else None
            )
        except (TypeError, ValueError):
            shadow_valuation_percentile = None

        # 合成
        score = _synthesize_score(sub_signals)
        rank = _determine_rank(score, sub_signals)
        quality = _determine_data_quality(sub_signals)
        confidence = _compute_confidence(sub_signals)

        # Phase E 闭环：调用 classify_phase + get_strategy_hint 填充阶段字段
        # 延迟导入避免循环依赖（phase_classifier/phase_strategy_map 不 import ranker）
        phase_classification = None
        try:
            from force_vector.coin_fundamental_event_timeline import query_event_timeline
            from force_vector.coin_fundamental_phase_classifier import classify_phase
            from force_vector.coin_fundamental_valuation_query import query_valuation_percentile

            # F1: valuation_percentile 真实查询（CoinGecko market_chart 历史分位）
            # FAIL-OPEN：查询异常或数据不足返回 50.0（中性）
            valuation_percentile = query_valuation_percentile(coin, db_path)
            # F2: event_timeline 真实查询（odaily newsflash 代币里程碑事件）
            # FAIL-OPEN：查询异常或无事件返回空 list，phase_classifier 走默认规则
            event_timeline = query_event_timeline(coin, db_path)
            phase_classification = classify_phase(
                coin=coin,
                sub_signals=sub_signals,
                valuation_percentile=valuation_percentile,
                event_timeline=event_timeline,
            )
        except Exception as phase_exc:  # FAIL-OPEN：阶段识别异常不阻塞主信号  # noqa: F841
            phase_classification = None

        phase_strategy_hint: Dict[str, Any] = {}
        if phase_classification is not None:
            try:
                from force_vector.coin_fundamental_phase_strategy_map import get_strategy_hint

                phase_strategy_hint = get_strategy_hint(
                    phase_classification.current_phase,
                    rank,
                )
            except Exception:  # FAIL-OPEN：策略映射异常返回中性空 dict
                phase_strategy_hint = {}

        return CoinFundamentalSignal(
            coin=coin,
            asset_class=asset_class,
            fundamental_score=round(score, 4),
            rank=rank,
            sub_signals=sub_signals,
            data_quality=quality,
            confidence=round(confidence, 4),
            timestamp=now,
            error=None,
            current_phase=(
                phase_classification.current_phase
                if phase_classification is not None
                else "P2_REVENUE_EXPANSION"
            ),
            phase_confidence=(
                round(phase_classification.phase_confidence, 4)
                if phase_classification is not None
                else 0.0
            ),
            phase_switch_triggers=(
                list(phase_classification.switch_triggers)
                if phase_classification is not None
                else []
            ),
            phase_strategy_hint=phase_strategy_hint,
            normalized_revenue=normalized_revenue,
            shadow_valuation_percentile=shadow_valuation_percentile,
        )
    except Exception as exc:
        # FAIL-OPEN：6 层堆栈日志 + 中性默认
        tb_lines = traceback.format_exc().splitlines()  # noqa: F841
        neutral.error = f"{type(exc).__name__}: {exc}"
        neutral.sub_signals = neutral.sub_signals or {}
        return neutral


def _compute_atr(
    closes: List[float], highs: List[float], lows: List[float], period: int = 14
) -> float:
    """ATR(period) 绝对值。数据不足返回 0.0。"""
    if len(closes) < period + 1:
        return 0.0
    trs: List[float] = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    return sum(trs[-period:]) / period


def _get_okx_inst_id(coin: str, asset_class: str) -> str:
    """将币种代码映射为 OKX SWAP instId（{SYMBOL}-USDT-SWAP）。

    OKX 支持加密货币、美股 CFD、贵金属 CFD 的 USDT 永续合约，
    无需 API Key 即可通过公开 REST API 获取行情。
    """
    if asset_class == "precious_metal":
        # XAUUSD → XAU, XAGUSD → XAG
        symbol = coin.replace("USD", "")
    else:
        symbol = coin
    return f"{symbol}-USDT-SWAP"


def _fetch_kline_data(coin: str, asset_class: str, db_path: str = None) -> Optional[Dict[str, Any]]:
    """获取币种实时价格 + ATR(14)，供榜单 DecisionCard 计算真实入场/止损/止盈。

    数据源：OKX 公开 REST API（加密货币/美股 CFD/贵金属 CFD 统一走 OKX）。
      - 价格：最新收盘价
      - ATR：14 日 ATR（从 1D K线计算）
    无需 API Key，不依赖系统 PATH。

    Returns:
      {"inst_id", "price", "atr", "high", "low", "candle_count"} 或 None（获取失败）
    """
    import requests

    inst_id = _get_okx_inst_id(coin, asset_class)
    try:
        proxy = os.environ.get("SNAPSHOT_PROXY") or os.environ.get("HTTP_PROXY")
        proxies = {"http": proxy, "https": proxy} if proxy else None

        # 1D K线，取 15 根计算 ATR(14)
        url = "https://www.okx.com/api/v5/market/history-candles"
        params = {"instId": inst_id, "bar": "1D", "limit": "15"}
        resp = requests.get(url, params=params, proxies=proxies, timeout=10)
        data = resp.json()
        raw = list(reversed(data.get("data", []) or []))

        if len(raw) < 15:
            return None

        closes = [float(k[4]) for k in raw if len(k) > 4]
        highs = [float(k[2]) for k in raw if len(k) > 4]
        lows = [float(k[3]) for k in raw if len(k) > 4]

        if not closes:
            return None

        price = closes[-1]
        atr = _compute_atr(closes, highs, lows, 14)
        return {
            "inst_id": inst_id,
            "price": round(price, 6),
            "atr": round(atr, 6),
            "high": round(max(highs[-14:]), 6),
            "low": round(min(lows[-14:]), 6),
            "candle_count": len(closes),
        }
    except Exception:
        return None


def compute_for_coins(coin_list: List[str], db_path: str = None) -> List[CoinFundamentalSignal]:
    """批量计算多币种的基本面信号，并附加实时 K线数据。

    K线获取使用线程池并发，避免串行 OKX 请求拖慢榜单生成。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    signals = [compute_signal(coin, db_path) for coin in coin_list]

    # 并发获取所有币种的 OKX 行情（加密货币/美股/贵金属统一走 OKX）
    kline_map: Dict[str, Optional[Dict[str, Any]]] = {}
    fetch_targets = [sig for sig in signals if sig.asset_class and sig.asset_class != "unknown"]

    def _fetch(sig: CoinFundamentalSignal) -> tuple:
        return sig.coin, _fetch_kline_data(sig.coin, sig.asset_class, db_path)

    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(_fetch, sig): sig for sig in fetch_targets}
        for future in as_completed(futures):
            coin, kline = future.result()
            kline_map[coin] = kline

    for sig in signals:
        kline = kline_map.get(sig.coin)
        if kline:
            sig.current_price = kline["price"]
            sig.atr = kline["atr"]
    return signals


def write_shadow(signal: CoinFundamentalSignal, jsonl_path: str = SHADOW_JSONL_PATH) -> None:
    """追加写入 Shadow JSONL 审计日志。

    格式对齐 SPEC §5.1：包含 price_at_signal / price_7d_after 等留空字段，
    由定时任务在 7d/14d/30d 后回填，用于计算 IC 和命中率。
    """
    # 确保目录存在
    dir_path = os.path.dirname(jsonl_path)
    if dir_path:
        os.makedirs(dir_path, exist_ok=True)

    record = {
        "coin": signal.coin,
        "asset_class": signal.asset_class,
        "timestamp": signal.timestamp,
        "fundamental_score": signal.fundamental_score,
        "rank": signal.rank,
        "sub_signals": signal.sub_signals,
        "data_quality": signal.data_quality,
        "confidence": signal.confidence,
        "error": signal.error,
        # 价格追踪字段（信号生成时留空，由定时任务回填）
        "price_at_signal": None,
        "price_7d_after": None,
        "price_14d_after": None,
        "price_30d_after": None,
        "return_7d": None,
        "return_14d": None,
        "return_30d": None,
    }

    with open(jsonl_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


# ===========================================================================
# CLI 入口：python3 coin_fundamental_ranker.py [--force]
# 输出 JSON 数组到 stdout，供 7-产物中台 trigger 路由解析
# ===========================================================================

# 榜单覆盖币种：加密货币 + 美股 + 贵金属
_RANKING_COINS: List[str] = (
    list(CRYPTO_MAP.keys()) + list(STOCK_MAP.keys()) + list(METAL_MAP.keys())
)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="基本面评分 + 实时行情")
    parser.add_argument("--force", action="store_true", help="强制重新计算")
    parser.add_argument(
        "--coins",
        nargs="*",
        default=None,
        help="指定币种列表（默认全量）",
    )
    args = parser.parse_args()

    coin_list = args.coins if args.coins else _RANKING_COINS
    signals = compute_for_coins(coin_list)

    # 序列化为 JSON 数组输出到 stdout
    output = [asdict(s) for s in signals]
    print(json.dumps(output, ensure_ascii=False))
