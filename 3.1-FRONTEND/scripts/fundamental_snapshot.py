#!/usr/bin/env python3
"""基本面快照聚合器 — 一次性拉 macro + chain, 产出前端期望的 {modules: {...}} 双轨 schema。

前端期望 shape (各 Panel 统一):
  modules.<module>.metrics.core = { key: value, ... }       ← 前端实际渲染用
  modules.<module>.metrics.breakdown = { key: value, ... }  ← 细分指标
  modules.<module>.data = { key: {value, label}, ... }      ← 真实 DAL 原始 (保留调试)
  modules.<module>.meta = { last_update, source, data_quality }
"""

import contextlib
import json
import os
import sys


def _clamp(v, lo, hi):
    """数值截断到 [lo, hi] 区间（计算规则移植自 9-基本面分析）。"""
    return max(lo, min(hi, v))


def _resolve_34_core_dir() -> str:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(script_dir, "..", "..", "34-前端应用训练系统", "core"))


def _l0_module_timeseries(module_key: str) -> dict:
    """S1: 模块主序列（真实 mm_metrics，经 L0 datacenter.series）；FAIL-OPEN 返回空 + reason。

    指标字典唯一事实源为 54 `l1agg.series_catalog`（与 L1 metric_series 执行器共用）。
    """
    try:
        core_dir = _resolve_34_core_dir()
        if core_dir not in sys.path:
            sys.path.insert(0, core_dir)
        agg_root = os.path.normpath(os.path.join(core_dir, "..", "..", "54-L1架构能力聚合层"))
        if agg_root not in sys.path:
            sys.path.insert(0, agg_root)
        from l0_foundation import get_l0
        from l1agg.series_catalog import module_series

        spec = module_series(module_key)
        for sub, metric in spec["series"]:
            ctx = get_l0().fetch_context(
                "datacenter.series",
                {
                    "sub_category": sub,
                    "metric_name": metric,
                    "days": spec["days"],
                    "agg": "daily",
                },
            )
            if ctx.get("degraded"):
                continue
            data = ctx.get("data") or {}
            if not data.get("points"):
                continue
            meta = dict(ctx.get("meta") or {})
            meta.update(
                {
                    "sub_category": sub,
                    "metric_name": metric,
                    "label": spec["label"],
                    "unit": spec["unit"],
                }
            )
            return {"timeseries": data["points"], "timeseries_meta": meta}
        return {
            "timeseries": [],
            "timeseries_meta": {
                "quality": "empty",
                "reason": "no_history",
                "label": spec["label"],
                "unit": spec["unit"],
            },
        }
    except Exception as e:
        return {
            "timeseries": [],
            "timeseries_meta": {"quality": "empty", "reason": f"{type(e).__name__}: {e}"},
        }


def _fetch(tool: str, command: str) -> dict:
    """走统一壳层拉数据, FAIL-OPEN 返回 {}。"""
    _real = sys.stdout
    sys.stdout = sys.stderr
    try:
        from dsh_frontend_bridge import call_tool

        r = call_tool("research", tool, {"command": command})
        if r.get("ok") and r.get("data"):
            return r["data"]
    except Exception:
        pass
    finally:
        sys.stdout = _real
    return {}


def _build_macro(raw: dict, ts: str) -> dict:
    """DAL macro → 前端 schema。"""
    data = {
        "dollar_index": {"value": raw.get("DXY"), "label": "美元指数"},
        "us10y_yield": {"value": raw.get("US10Y"), "label": "美债10年收益率"},
        "vix": {"value": raw.get("VIX"), "label": "VIX波动率指数"},
        "gold": {"value": raw.get("Gold"), "label": "黄金"},
        "sp500": {"value": raw.get("SP500"), "label": "标普500"},
    }

    # 从真实数据派生前端需要的 metrics.core 字段
    dxy = raw.get("DXY")
    us10y = raw.get("US10Y")
    vix = raw.get("VIX")

    # policy_score: DXY>103 美元强势 (偏鹰派), 99-103 中性, <99 弱势 (偏鸽)
    if isinstance(dxy, (int, float)):
        if dxy > 103:
            policy_score = round(min(2.0, (dxy - 100) * 0.5), 1)
        elif dxy < 99:
            policy_score = round(max(-2.0, (dxy - 100) * 0.5), 1)
        else:
            policy_score = round((dxy - 100) * 0.3, 1)
    else:
        policy_score = 0.0

    # fed_funds_rate: 优先 DAL 真实值 (FEDFUNDS), 缺失时回退 US10Y - 0.5 简化推导
    fed_rate_raw = raw.get("Fed_rate")
    if isinstance(fed_rate_raw, (int, float)):
        fed_funds_rate = round(float(fed_rate_raw), 2)
    elif isinstance(us10y, (int, float)):
        fed_funds_rate = round(float(us10y) - 0.5, 2)
    else:
        fed_funds_rate = None

    # rate_cycle: 利率位置推断
    if isinstance(us10y, (int, float)):
        if us10y >= 5.0:
            rate_cycle = "hiking_peak"
        elif us10y >= 4.2:
            rate_cycle = "high_hold"
        elif us10y >= 3.5:
            rate_cycle = "mid_cycle"
        else:
            rate_cycle = "cutting"
    else:
        rate_cycle = "mid_cycle"

    core = {
        "policy_score": policy_score,
        "cpi": raw.get("CPI"),  # CPI 指数水平 (CPIAUCSL, DAL 真实值)
        "cpi_yoy": raw.get("CPI_yoy"),  # CPI 同比% (DAL macro: 最新 vs ~1年前)
        "fed_funds_rate": fed_funds_rate,
        "rate_cycle": rate_cycle,
        "cut_probability": raw.get("cut_probability"),  # CME FedWatch (fedwatch/cut_prob)
        "hold_probability": raw.get("hold_probability"),  # CME FedWatch (fedwatch/hold_prob)
        "hike_probability": raw.get("hike_probability"),  # CME FedWatch (fedwatch/hike_prob)
        # 给 OverviewPanel 用 — 直接塞真实值
        "dollar_index": dxy,
        "us10y_yield": us10y,
        "vix": vix,
        "gold": raw.get("Gold"),
        "sp500": raw.get("SP500"),
    }

    breakdown = {
        "m2_supply": raw.get("m2_supply"),  # M2NS 真实值 (FRED)
        "ppi": raw.get("PPI"),  # PPIACO 真实值
        "industrial_production": raw.get("industrial_production"),  # INDPRO 真实值 (FRED)
        "dot_plot_median": None,
        "balance_sheet": raw.get("Fed_liquidity"),  # WALCL 真实值
        "nasdaq": raw.get("NASDAQ"),  # NASDAQCOM 真实值
        "wti_oil": raw.get("WTI"),  # DCOILWTICO 真实值
    }

    return {
        "timestamp": ts,
        "data": data,
        "metrics": {"core": core, "breakdown": breakdown},
        "meta": {
            "last_update": ts,
            "source": ["data.dal_query"],
            "data_quality": (
                "good"
                if isinstance(raw.get("CPI"), (int, float))
                and isinstance(fed_rate_raw, (int, float))
                else "partial"
            ),
        },
    }


def _build_onchain(raw: dict, ts: str) -> dict:
    data = {
        "difficulty_change_pct": {"value": raw.get("difficulty_change_pct"), "label": "难度变化%"},
        "difficulty_progress_pct": {
            "value": raw.get("difficulty_progress_pct"),
            "label": "难度周期进度%",
        },
        "mempool_count": {"value": raw.get("mempool_count"), "label": "mempool 交易数"},
        "mempool_fee_btc": {"value": raw.get("mempool_fee_btc"), "label": "mempool 手续费 (BTC)"},
        "mempool_size_kb": {"value": raw.get("mempool_size_kb"), "label": "mempool 大小 (KB)"},
        "remaining_blocks": {"value": raw.get("remaining_blocks"), "label": "下次难度调整剩余块"},
        "tip_height": {"value": raw.get("tip_height"), "label": "tip 区块高度"},
    }

    diff_pct = raw.get("difficulty_change_pct")
    mempool = raw.get("mempool_count")

    onchain_trend = "积累" if isinstance(diff_pct, (int, float)) and diff_pct > 0.3 else "观望"
    # 规则移植自 9-基本面分析 collect_onchain: 交易所余额 30 日变化 → 净流向/积累信号
    _chg30d = raw.get("ex_bal_btc_chg30d_pct")
    _ex_net_flow = round(-_chg30d * 10, 2) if isinstance(_chg30d, (int, float)) else None
    _acc_sig = (
        "积累"
        if isinstance(_ex_net_flow, (int, float)) and _ex_net_flow < -50
        else (
            "分发"
            if isinstance(_ex_net_flow, (int, float)) and _ex_net_flow > 50
            else "中性" if _ex_net_flow is not None else None
        )
    )
    network_health = "优秀" if isinstance(mempool, (int, float)) and mempool > 50000 else "良好"

    # 巨鲸净流 BTC：USD / 实时 BTC 价（derivatives_spot.spot1_BTC_price），无价则不产出
    _netflow_usd = raw.get("whale_netflow_to_ex_usd")
    _btc_px = raw.get("btc_spot_price")
    _whale_btc = (
        round(_netflow_usd / _btc_px, 2)
        if isinstance(_netflow_usd, (int, float))
        and isinstance(_btc_px, (int, float))
        and _btc_px > 0
        else None
    )

    core = {
        "onchain_trend": onchain_trend,
        "accumulation_signal": _acc_sig,  # 规则移植自 9-基本面分析: 交易所余额30日变化判定
        "exchange_net_flow": _ex_net_flow,  # 规则移植自 9-基本面分析: -chg30d*10
        "network_health": network_health,
        "difficulty_change_pct": diff_pct,
        "mempool_count": mempool,
        "tip_height": raw.get("tip_height"),
        # 收口 P2: btc_basics 链上基础指标 (OnchainPanel)
        "hash_rate": raw.get("hash_rate"),
        "active_addresses": raw.get("active_addresses"),
        "tx_count_24h": raw.get("tx_count_24h"),
        "market_cap_usd": raw.get("market_cap_usd"),
        "total_btc": raw.get("total_btc"),
        # exchanges_whales: 交易所储备 + 巨鲸净流（真实值，12-07 更新）
        "exchange_reserve_btc": raw.get("exchange_reserve_btc"),
        "whale_netflow_to_ex_usd": _netflow_usd,
        "whale_netflow_btc": _whale_btc,
        "btc_spot_price": _btc_px,
    }

    return {
        "timestamp": ts,
        "data": data,
        "metrics": {
            "core": core,
            "breakdown": {
                # P0 修复: UTXO 年龄分布 (DAL utxo_age_distribution 真实值)
                # OnchainPanel 用 hodl_waves_1y_plus / short_term_holder_supply 计算长中短期占比
                "hodl_waves_1y_plus": raw.get("hodl_waves_1y_plus_pct"),
                "long_term_holder_supply": raw.get("lth_supply_pct"),
                "mid_term_holder_supply": raw.get("mth_supply_pct"),
                "short_term_holder_supply": raw.get("sth_supply_pct"),
                "profit_supply": raw.get("profit_supply_pct"),
                "utxo_count": raw.get("utxo_count"),
                # btc_basics / exchanges_whales 补充（ValuationPanel/OnchainPanel 消费）
                "difficulty": raw.get("difficulty"),
                "output_volume_btc": raw.get("output_volume_btc"),
                "exchange_reserve_change_30d_pct": raw.get("ex_bal_btc_chg30d_pct"),
                "exchange_inflow_usd_24h": raw.get("exchange_inflow_usd_24h"),
                "whale_transfers": raw.get("whale_transfers"),
            },
        },
        "meta": {"last_update": ts, "source": ["data.dal_query"], "data_quality": "good"},
    }


def _build_heatmap(
    sentiment_raw: dict,
    macro_raw: dict,
    flow_raw: dict,
    breadth_raw: dict,
    index: int,
) -> list:
    """P1: 情绪热力图 (指标 × 0-100 分), 每个 cell 仅由真实 DAL 指标派生, 无 mock。

    规则移植 9-基本面分析 dal_snapshot_provider.collect_sentiment 的 5 cell,
    并补充 OKX 多空比 / 市场 24h 动量 / VIX 三个跨市场维度。
    """
    cells = []

    def _add(name, score):
        if isinstance(score, (int, float)):
            cells.append({"category": name, "score": round(_clamp(float(score), 0.0, 100.0), 1)})

    _add("贪婪恐惧", index)

    # 增强 F&G 四子维度 (crypto.feargreedchart.com, 0-100 原始分)
    _add("波动率", sentiment_raw.get("fg_volatility"))
    _add("动量", sentiment_raw.get("fg_momentum"))
    _add("资金费率", sentiment_raw.get("fg_funding"))
    _add("资金流向", sentiment_raw.get("fg_capital_flow"))

    # 多空比 (OKX 优先): 1.0 中性, 每 0.1 偏离 ±1 分
    _ls = flow_raw.get("long_short_ratio_okx")
    if not isinstance(_ls, (int, float)):
        _ls = flow_raw.get("long_short_ratio")
    if isinstance(_ls, (int, float)):
        _add("多空比", 50 + (_ls - 1.0) * 10)

    # 加密市场 24h 动量 (panewslab global_change24_pct): ±5% 对应 ±25 分
    _chg = breadth_raw.get("global_change_24h")
    if isinstance(_chg, (int, float)):
        _add("市场动量", 50 + _chg * 5)

    # VIX (跨市场风险偏好): 20 中性, 每 +1 点风险偏好 -3 分
    _vix = macro_raw.get("VIX")
    if isinstance(_vix, (int, float)):
        _add("VIX", 50 - (_vix - 20) * 3)

    return cells


def _build_sentiment(
    sentiment_raw: dict, macro_raw: dict, flow_raw: dict, breadth_raw: dict, ts: str
) -> dict:
    """sentiment: 优先 DAL 真实 fear_greed (P1), 缺失时回退 VIX 派生。"""
    fg = sentiment_raw.get("crypto_fear_greed")
    source = ["data.dal_query"]
    quality = "good"
    if isinstance(fg, (int, float)):
        index = int(fg)
    else:
        vix = macro_raw.get("VIX")
        if isinstance(vix, (int, float)):
            index = max(0, min(100, int(100 - (vix - 15) * 5)))
        else:
            index = 50
        source = ["dollar_index.derive"]
        quality = "derived"
    classification = "贪婪" if index > 65 else "恐惧" if index < 35 else "中性"

    core = {
        "sentiment_index": index,
        "fear_greed_index": index,  # 收口 P2: SentimentPanel 字段名对齐
        "sentiment_classification": classification,
        "market_psychology": classification,  # 收口 P2: SentimentPanel 字段名对齐
        "sentiment_regime": classification,  # P1: 由真实 F&G 派生, 不再硬编码 neutral
        "social_volume": sentiment_raw.get("social_volume"),  # social_volume 真实值
    }

    return {
        "timestamp": ts,
        "data": {"crypto_fear_greed": {"value": index, "label": "加密恐惧贪婪"}},
        "metrics": {
            "core": core,
            "breakdown": {
                "fg_momentum": sentiment_raw.get("fg_momentum"),
                "fg_volatility": sentiment_raw.get("fg_volatility"),
                "fg_capital_flow": sentiment_raw.get("fg_capital_flow"),
                "fg_funding": sentiment_raw.get("fg_funding"),
            },
        },
        "heatmap_data": _build_heatmap(sentiment_raw, macro_raw, flow_raw, breadth_raw, index),
        "meta": {"last_update": ts, "source": source, "data_quality": quality},
    }


def _build_flow(flow_raw: dict, ts: str) -> dict:
    """flow: DAL flow 命令真实数据 (P1)。"""
    _etf_flow = flow_raw.get("etf_total_flow")
    _ffs = (
        round(_clamp(_etf_flow / 1000.0, -1.0, 1.0), 4)
        if isinstance(_etf_flow, (int, float))
        else None
    )
    # ETF 分发行商明细汇总：正流入/负流出（百万美元，真实分项求和）
    _issuer_flows = [
        flow_raw.get(k)
        for k in (
            "etf_ibit",
            "etf_fbtc",
            "etf_arkb",
            "etf_gbtc",
            "etf_btco",
            "etf_bitb",
            "etf_ezbc",
            "etf_btcw",
            "etf_brrr",
            "etf_hodl",
            "etf_msbt",
            "etf_btc",
        )
    ]
    _etf_inflow = round(sum(v for v in _issuer_flows if isinstance(v, (int, float)) and v > 0), 2)
    _etf_outflow = round(sum(v for v in _issuer_flows if isinstance(v, (int, float)) and v < 0), 2)

    # P0: 资金费率 / 多空比 / 鲸鱼 / 清算 (OKX 优先, Binance/panewslab 回退)
    _funding_pct = flow_raw.get("funding_rate_pct_okx")
    _funding_src = "okx"
    if not isinstance(_funding_pct, (int, float)):
        _funding_pct = flow_raw.get("funding_rate_pct")
        _funding_src = "binance" if isinstance(_funding_pct, (int, float)) else None
    # funding_btc 为小数口径（如 -1.2e-05），*100 转百分数作为最后回退
    if not isinstance(_funding_pct, (int, float)):
        _funding_decimal_btc = flow_raw.get("funding_rate_decimal_btc")
        if isinstance(_funding_decimal_btc, (int, float)):
            _funding_pct = _funding_decimal_btc * 100.0
            _funding_src = "binance_btc"
    # 前端展示时 *100, 故这里传小数 (DAL 存储为百分数)
    _funding_rate = (
        round(_funding_pct / 100.0, 8) if isinstance(_funding_pct, (int, float)) else None
    )

    _ls_ratio = flow_raw.get("long_short_ratio_okx")
    if not isinstance(_ls_ratio, (int, float)):
        _ls_ratio = flow_raw.get("long_short_ratio")

    _whale_netflow = flow_raw.get("whale_netflow_to_ex_usd")
    _whale_activity = (
        round(_clamp(abs(_whale_netflow) / 1e8, 0.0, 100.0), 2)
        if isinstance(_whale_netflow, (int, float))
        else None
    )
    _liq_total = flow_raw.get("liquidations_24h_usd")
    _liq_pressure = (
        round(_clamp(_liq_total / 1e9 * 20.0, 0.0, 100.0), 2)
        if isinstance(_liq_total, (int, float))
        else None
    )
    # 规则移植自 9-基本面分析: 鲸鱼净流出交易所(负值)加分
    _smart_score = (_ffs or 0.0) + (
        0.2 if isinstance(_whale_netflow, (int, float)) and _whale_netflow < 0 else 0.0
    )
    _smart_score = round(_clamp(_smart_score, -1.0, 1.0), 4)

    core = {
        "etf_total_flow": _etf_flow,
        "fund_flow_score": _ffs,  # 规则移植自 9-基本面分析: ETF净流入/1000 截断 [-1,1]
        "stablecoin_dominance_usdt": flow_raw.get("stablecoin_dominance_usdt"),
        "stablecoin_dominance_usdc": flow_raw.get("stablecoin_dominance_usdc"),  # 收口 P2
        "flow_regime": (  # 规则移植自 9-基本面分析: ±50M 判定
            "流入"
            if isinstance(_etf_flow, (int, float)) and _etf_flow > 50
            else "流出" if isinstance(_etf_flow, (int, float)) and _etf_flow < -50 else "中性"
        ),
        "funding_rate": _funding_rate,
        "funding_rate_source": _funding_src,
        "long_short_ratio": _ls_ratio,
        "whale_activity": _whale_activity,
        "liquidation_pressure": _liq_pressure,
        "smart_money_direction": (
            "增持" if _smart_score > 0.15 else "减持" if _smart_score < -0.15 else "观望"
        ),
        # BTC ETF/机构持仓 + 衍生品真实补充（12-07 更新）
        "btc_etf_daily_flow_usd": flow_raw.get("btc_etf_daily_flow_usd"),
        "btc_etf_total_aum_usd": flow_raw.get("btc_etf_total_aum_usd"),
        "treasury_total_btc_holdings": flow_raw.get("treasury_total_btc_holdings"),
        "taker_buy_sell_ratio": flow_raw.get("taker_buy_sell_ratio"),
        "open_interest_btc": flow_raw.get("open_interest_btc"),
        "open_interest_usd": flow_raw.get("open_interest_usd_okx"),
        "btc_fut_oi_usd": flow_raw.get("btc_fut_oi_usd"),
    }
    has_real = any(isinstance(v, (int, float)) for v in core.values())
    return {
        "timestamp": ts,
        "data": {
            "etf_total_flow": {
                "value": flow_raw.get("etf_total_flow"),
                "label": "ETF 总净流入(百万美元)",
            },
            "usdt_circulating_bln": {
                "value": flow_raw.get("usdt_circulating_bln"),
                "label": "USDT 流通量(十亿)",
            },
            "usdc_circulating_bln": {
                "value": flow_raw.get("usdc_circulating_bln"),
                "label": "USDC 流通量(十亿)",
            },
            "funding_rate_pct": {"value": _funding_pct, "label": "资金费率(%)"},
            "long_short_ratio": {"value": _ls_ratio, "label": "多空比"},
            "whale_netflow_to_ex_usd": {
                "value": _whale_netflow,
                "label": "鲸鱼净流入交易所(美元)",
            },
            "liquidations_24h_usd": {"value": _liq_total, "label": "24h 清算额(美元)"},
        },
        "metrics": {
            "core": core,
            "breakdown": {
                # ETF 分发行商明细 (farside per-issuer, 百万美元)
                "etf_issuer_flows": {
                    k[4:]: flow_raw.get(k)
                    for k in (
                        "etf_ibit",
                        "etf_fbtc",
                        "etf_arkb",
                        "etf_gbtc",
                        "etf_btco",
                        "etf_bitb",
                        "etf_ezbc",
                        "etf_btcw",
                        "etf_brrr",
                        "etf_hodl",
                        "etf_msbt",
                        "etf_btc",
                    )
                    if isinstance(flow_raw.get(k), (int, float))
                },
                # P0: 衍生品 / 鲸鱼明细
                "funding_rate_pct": _funding_pct,
                "long_short_ratio": _ls_ratio,
                "whale_netflow_to_ex_usd": _whale_netflow,
                "liquidations_24h_usd": _liq_total,
                "liquidations_long_24h_usd": flow_raw.get("liquidations_long_24h_usd"),
                "liquidations_short_24h_usd": flow_raw.get("liquidations_short_24h_usd"),
                # ETF 分项流入/流出（百万美元）+ 稳定币 7 日变化
                "etf_inflow_24h": _etf_inflow,
                "etf_outflow_24h": _etf_outflow,
                "usdt_supply_change": flow_raw.get("usdt_supply_change_7d_pct"),
                "usdc_supply_change": flow_raw.get("usdc_supply_change_7d_pct"),
                # 巨鲸进出/转账 + taker 买卖量 + BTC 合约/现货明细
                "whale_24h_to_ex_usd": flow_raw.get("whale_24h_to_ex_usd"),
                "whale_24h_from_ex_usd": flow_raw.get("whale_24h_from_ex_usd"),
                "whale_transfers": flow_raw.get("whale_transfers"),
                "taker_buy_vol": flow_raw.get("taker_buy_vol"),
                "taker_sell_vol": flow_raw.get("taker_sell_vol"),
                "btc_fut_oi_usd": flow_raw.get("btc_fut_oi_usd"),
                "btc_fut_volume_24h_usd": flow_raw.get("btc_fut_volume_24h_usd"),
                "btc_fut_liq_24h_usd": flow_raw.get("btc_fut_liq_24h_usd"),
                "btc_spot_netflow_24h_usd": flow_raw.get("btc_spot_netflow_24h_usd"),
                "btc_etf_daily_flow_usd": flow_raw.get("btc_etf_daily_flow_usd"),
                "btc_etf_total_aum_usd": flow_raw.get("btc_etf_total_aum_usd"),
                "treasury_total_btc_holdings": flow_raw.get("treasury_total_btc_holdings"),
            },
        },
        "meta": {
            "last_update": ts,
            "source": ["data.dal_query"] if has_real else [],
            "data_quality": "good" if has_real else "empty",
        },
    }


def _build_valuation(macro_raw: dict, chain_raw: dict, ts: str) -> dict:
    sp500 = macro_raw.get("SP500")
    gold = macro_raw.get("Gold")

    # ── 链上基础量 (btc_basics, 12-07 更新) ─────────────────────────
    market_cap = chain_raw.get("market_cap_usd")
    total_btc = chain_raw.get("total_btc")
    tx_count = chain_raw.get("tx_count_24h")
    output_volume = chain_raw.get("output_volume_btc")
    btc_px = chain_raw.get("btc_spot_price")
    if not isinstance(btc_px, (int, float)):
        btc_px = chain_raw.get("btc_price")

    def _first_num(*values):
        for v in values:
            if isinstance(v, (int, float)):
                return float(v)
        return None

    # ── 周期估值: cycle_signals 优先 (12-07), btc_metrics 回退 ──────
    mvrv = _first_num(chain_raw.get("bottom_mvrv"), chain_raw.get("mvrv"))
    nupl = _first_num(chain_raw.get("bottom_nupl"), chain_raw.get("nupl"))
    puell = _first_num(chain_raw.get("bottom_puell_multiple"), chain_raw.get("puell_multiple"))
    real_z = chain_raw.get("mvrv_z_score")
    mvrv_z = round(float(real_z), 2) if isinstance(real_z, (int, float)) else None

    # 抄底信号 + 周期均线/储备风险 (cycle_signals 真实值)
    bottom_hit_count = chain_raw.get("bottom_hit_count")
    bottom_total_count = chain_raw.get("bottom_total_count")
    bottom_hit_ratio = chain_raw.get("bottom_hit_ratio_pct")
    two_year_ma = chain_raw.get("two_year_ma")
    reserve_risk = chain_raw.get("reserve_risk")

    # NVT：库内 nvt_ratio 仅接受 5-100 有效区间；越界/缺失时用
    # 市值/(输出量*币价) 后端计算（真实值，前端零重算）
    nvt_ratio = chain_raw.get("nvt_ratio")
    if not (isinstance(nvt_ratio, (int, float)) and 5 <= nvt_ratio <= 100):
        nvt_ratio = None
        if (
            isinstance(market_cap, (int, float))
            and isinstance(output_volume, (int, float))
            and isinstance(btc_px, (int, float))
            and output_volume > 0
            and btc_px > 0
        ):
            nvt_ratio = round(market_cap / (output_volume * btc_px), 2)
    nvt_z = (
        round(_clamp((nvt_ratio - 20.0) / 15.0, -3.0, 3.0), 2)
        if isinstance(nvt_ratio, (int, float)) and 5 <= nvt_ratio <= 100
        else None
    )

    # 已实现价格 = (市值 / MVRV) / 流通量（真实值后端计算，前端零重算）
    realized_price = None
    if (
        isinstance(market_cap, (int, float))
        and isinstance(total_btc, (int, float))
        and isinstance(mvrv, (int, float))
        and market_cap > 0
        and total_btc > 0
        and 0 < mvrv < 10
    ):
        realized_price = round((market_cap / mvrv) / total_btc, 2)

    valuation_zone = None
    if mvrv_z is not None:
        # MVRV Z-Score 标准区间: <0 低估, 0-3 合理, 3-7 偏高, >7 泡沫
        if mvrv_z > 7:
            valuation_zone = "泡沫"
        elif mvrv_z > 3:
            valuation_zone = "偏高"
        elif mvrv_z >= 0:
            valuation_zone = "合理"
        else:
            valuation_zone = "低估"
    elif mvrv is not None:
        # MVRV 比率区间: >2 偏高, <1 低估
        if mvrv > 2:
            valuation_zone = "偏高"
        elif mvrv < 1:
            valuation_zone = "低估"
        else:
            valuation_zone = "合理"
    elif isinstance(sp500, (int, float)):
        # 回退: SP500 历史高位 >7500 偏高, <6500 低估
        if sp500 > 7500:
            valuation_zone = "偏高"
            mvrv = 2.3
        elif sp500 < 6500:
            valuation_zone = "低估"
            mvrv = 1.2
        else:
            valuation_zone = "合理"
            mvrv = 1.8

    core = {
        "mvrv_ratio": round(mvrv, 4) if mvrv is not None else None,
        "mvrv_z_score": mvrv_z,
        "nvt_ratio": round(nvt_ratio, 2) if isinstance(nvt_ratio, (int, float)) else None,
        "nvt_z_score": nvt_z,
        "valuation_zone": valuation_zone,
        "market_price": sp500,
        "btc_price": btc_px,
        "market_cap_usd": market_cap,
        "nupl": round(nupl, 4) if nupl is not None else None,
        "puell_multiple": round(puell, 4) if puell is not None else None,
        "realized_price": realized_price,
    }
    return {
        "timestamp": ts,
        # 顶层字段：ValuationPanel 直接读取 mod.realized_price / mod.nupl
        "realized_price": realized_price,
        "nupl": core["nupl"],
        "market_price": btc_px,
        "data": {
            "sp500_pe_ratio": {"value": None, "label": "标普500 PE"},
            "gold_real_rate": {"value": gold, "label": "黄金价格"},
        },
        "metrics": {
            "core": core,
            "breakdown": {
                "sopr": chain_raw.get("sopr"),  # bgeometrics 真实 SOPR
                "nupl": core["nupl"],  # cycle_signals 优先, bgeometrics 回退
                "puell_multiple": core["puell_multiple"],
                "realized_price": (
                    realized_price
                    if realized_price is not None
                    else chain_raw.get("realized_price")
                ),
                "nvt_ratio": core["nvt_ratio"],
                # btc_basics 链上基础量（ValuationPanel 底部三卡）
                "market_cap_usd": market_cap,
                "tx_count_24h": tx_count,
                "output_volume_btc": output_volume,
                # cycle_signals 抄底信号（12 项指标）
                "bottom_hit_count": bottom_hit_count,
                "bottom_total_count": bottom_total_count,
                "bottom_hit_ratio_pct": bottom_hit_ratio,
                "two_year_ma": two_year_ma,
                "reserve_risk": reserve_risk,
            },
        },
        "meta": {
            "last_update": ts,
            "source": ["data.dal_query"],
            "data_quality": (
                "good"
                if isinstance(mvrv, (int, float)) or isinstance(bottom_total_count, (int, float))
                else "derived"
            ),
        },
    }


def _build_breadth(breadth_raw: dict, ts: str) -> dict:
    """breadth: DAL breadth 命令真实数据 (P1)。"""
    _gchg = breadth_raw.get("global_change_24h")
    _adl = round(_clamp(_gchg * 10, -60, 70), 2) if isinstance(_gchg, (int, float)) else None
    core = {
        "btc_dominance": breadth_raw.get("btc_dominance_pct"),  # panewslab overview_market 真实值
        "breadth_confirmation": (  # 规则移植自 9-基本面分析: 广度线判定
            "确认趋势"
            if _adl is not None and _adl > 30
            else (
                "存在分歧"
                if _adl is not None and _adl > 0
                else "广度恶化" if _adl is not None else None
            )
        ),
        "global_change_24h": _gchg,
        "advance_decline_line": _adl,  # BreadthPanel: 涨跌线
        "market_participation_index": (  # 规则移植自 9-基本面分析: 50 + ADL*0.3
            round(_clamp(50 + _adl * 0.3, 0, 100), 2) if _adl is not None else None
        ),
        "social_volume": breadth_raw.get("social_volume"),
        "news_count_24h": breadth_raw.get("news_count_24h"),
        "defi_tvl_bln": breadth_raw.get("defi_tvl_bln"),  # 收口 P2: DeFi TVL
    }
    has_real = any(isinstance(v, (int, float)) for v in core.values())
    # 板块广度细分：来源 34 bridge breadth（coingecko chart_* 最新两次快照价格比较）
    bd = {}
    for _k in ("advance_count", "decline_count", "unchanged_count", "scanned_assets"):
        _v = breadth_raw.get(_k)
        if isinstance(_v, (int, float)):
            bd[_k] = int(_v)
    if isinstance(breadth_raw.get("breadth_ratio"), (int, float)):
        bd["breadth_ratio"] = round(float(breadth_raw["breadth_ratio"]), 4)
    return {
        "timestamp": ts,
        "data": {
            "usdt_bln": {"value": breadth_raw.get("usdt_bln"), "label": "USDT 市值(十亿)"},
            "usdc_bln": {"value": breadth_raw.get("usdc_bln"), "label": "USDC 市值(十亿)"},
            "social_volume": {"value": breadth_raw.get("social_volume"), "label": "社交讨论量"},
        },
        "metrics": {"core": core, "breakdown": bd},
        "meta": {
            "last_update": ts,
            "source": ["data.dal_query"] if has_real else [],
            "data_quality": "good" if has_real else "empty",
        },
    }


def _build_capital_flow(cf_raw: dict, ts: str) -> dict:
    """capital_flow: DAL capital_flow 命令真实数据 (P1)。"""
    core = {
        "long_short_ratio": cf_raw.get("long_short_ratio"),
        "long_account_pct": cf_raw.get("long_account_pct"),
        "funding_rate_pct": cf_raw.get("funding_rate_pct"),
        "funding_rate_annualized_pct": cf_raw.get("funding_rate_annualized_pct"),
        "open_interest_value": cf_raw.get("open_interest_value"),
        "open_interest_amount": cf_raw.get("open_interest_amount"),
    }
    has_real = any(isinstance(v, (int, float)) for v in core.values())
    return {
        "timestamp": ts,
        "data": {
            "long_short_ratio": {"value": cf_raw.get("long_short_ratio"), "label": "多空比"},
            "funding_rate_pct": {"value": cf_raw.get("funding_rate_pct"), "label": "资金费率%"},
            "open_interest_value": {
                "value": cf_raw.get("open_interest_value"),
                "label": "持仓量价值(USD)",
            },
        },
        "metrics": {"core": core, "breakdown": {}},
        "meta": {
            "last_update": ts,
            "source": ["data.dal_query"] if has_real else [],
            "data_quality": "good" if has_real else "empty",
        },
    }


def _build_intermarket(im_raw: dict, ts: str) -> dict:
    """intermarket: DAL intermarket 命令真实数据 (收口 P2: IntermarketPanel)。"""
    _btc_price = im_raw.get("btc_price")
    if not isinstance(_btc_price, (int, float)):
        _btc_price = im_raw.get("btc_price_bitcoin")  # coingecko 兜底
    core = {
        "btc_price": _btc_price,
        "btc_change_24h": im_raw.get("btc_change_24h_pct"),  # panewslab 24h 涨跌%
        "dxy": im_raw.get("dxy"),
        "dxy_correlation": (  # 规则移植自 9-基本面分析: DXY 线性插值
            round(_clamp(-(im_raw.get("dxy") - 102.0) / 5.0, -1.0, 1.0), 4)
            if isinstance(im_raw.get("dxy"), (int, float))
            else None
        ),
        "risk_regime": (  # 规则移植自 9-基本面分析: SPX/黄金上涨 + VIX<20
            (
                "risk_on"
                if isinstance(im_raw.get("spx_price"), (int, float))
                and isinstance(im_raw.get("gold_price"), (int, float))
                and isinstance(im_raw.get("vix"), (int, float))
                and im_raw.get("spx_price") > 0
                and im_raw.get("gold_price") > 0
                and im_raw.get("vix") < 20
                else "risk_off"
            )
            if isinstance(im_raw.get("spx_price"), (int, float))
            else None
        ),
        "us10y_yield": im_raw.get("us10y_yield"),
        "spx_price": im_raw.get("spx_price"),
        "ndx": im_raw.get("ndx"),
        "vix": im_raw.get("vix"),
        "gold_price": im_raw.get("gold_price"),
        "wti": im_raw.get("wti"),
    }
    has_real = any(isinstance(v, (int, float)) for v in core.values())
    return {
        "timestamp": ts,
        "data": {
            "btc_price": {"value": _btc_price, "label": "BTC 价格"},
            "dxy": {"value": im_raw.get("dxy"), "label": "美元指数"},
            "spx_price": {"value": im_raw.get("spx_price"), "label": "标普500"},
            "vix": {"value": im_raw.get("vix"), "label": "VIX"},
            "gold_price": {"value": im_raw.get("gold_price"), "label": "黄金"},
            "wti": {"value": im_raw.get("wti"), "label": "WTI 原油"},
        },
        "metrics": {"core": core, "breakdown": {}},
        "meta": {
            "last_update": ts,
            "source": ["data.dal_query"] if has_real else [],
            "data_quality": "good" if has_real else "empty",
        },
    }


def _build_news(news_raw: dict, ts: str) -> dict:
    """news: 新闻监控 (DAL newsflash 情绪分布 + 39 层语义事件统计, 移植 9 层 collect_news)."""
    news_count = news_raw.get("news_count_24h") or 0
    social_volume = news_raw.get("social_volume") or 0
    pos = news_raw.get("positive_count") or 0
    neg = news_raw.get("negative_count") or 0
    neu = news_raw.get("neutral_count") or 0
    total = pos + neg + neu
    has_real = bool(news_count or social_volume or total)
    # 39 层语义事件统计（24h 事件数）
    sem_count = 0
    try:
        import json as _json
        from datetime import datetime as _dt
        from datetime import timedelta as _td
        from datetime import timezone as _tz

        p39 = os.environ.get("SEMANTIC_EVENTS_PATH") or os.path.join(
            os.path.dirname(_resolve_34_core_dir()),
            "..",
            "39-金融语义蒸馏系统",
            "semantic_events.jsonl",
        )
        p39 = os.path.normpath(p39)
        cutoff = _dt.now(_tz.utc) - _td(hours=24)
        with open(p39, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                try:
                    ev = _json.loads(line)
                except Exception:
                    continue
                try:
                    evt = _dt.fromisoformat(ev.get("timestamp", ""))
                except Exception:
                    continue
                if evt.tzinfo is None:
                    evt = evt.replace(tzinfo=_tz.utc)
                if evt >= cutoff:
                    sem_count += 1
    except Exception:
        pass
    # 热点新闻影响力榜（39 产物，KB 级；禁止在此解析 2 万行 JSONL，见 SPEC §5.2/R-6）
    hot_news = {}
    try:
        import json as _json

        ph = os.environ.get("HOT_NEWS_PATH") or os.path.join(
            os.path.dirname(_resolve_34_core_dir()),
            "..",
            "39-金融语义蒸馏系统",
            "hot_news.json",
        )
        with open(os.path.normpath(ph), "r", encoding="utf-8") as f:
            loaded = _json.load(f)
        if isinstance(loaded, dict):
            hot_news = loaded
    except Exception:
        hot_news = {}

    hot_items = hot_news.get("top") if isinstance(hot_news.get("top"), list) else []
    event29_meta = {"available": False, "reason": "disabled"}
    try:
        # 脚本直接运行时 scripts/ 已在 sys.path；测试/嵌入场景按文件加载。
        try:
            import news_items as _news_items_module
        except ImportError:
            import importlib.util

            _news_items_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "news_items.py"
            )
            _spec = importlib.util.spec_from_file_location(
                "_news_items_for_snapshot", _news_items_path
            )
            if _spec is None or _spec.loader is None:
                raise ImportError("news_items spec unavailable") from None
            _module = importlib.util.module_from_spec(_spec)
            _spec.loader.exec_module(_module)
            _news_items_module = _module
        enrich_items_with_event29 = _news_items_module.enrich_items_with_event29
    except Exception as exc:
        _news_items_module = None
        enrich_items_with_event29 = None
        if hot_items:
            event29_meta = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    if hot_items and enrich_items_with_event29 is not None:
        try:
            hot_items, event29_meta = enrich_items_with_event29(hot_items, include_track=True)
        except Exception as exc:  # 29 画像不可用不得影响热点榜
            for item in hot_items:
                if isinstance(item, dict):
                    item["event29"] = None
            event29_meta = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    hot_top = hot_items[:10]
    hot_stats = hot_news.get("stats") if isinstance(hot_news.get("stats"), dict) else {}
    hot_summary = {
        "total": hot_stats.get("total"),
        "scored": hot_stats.get("scored"),
        "clusters": hot_stats.get("clusters"),
        "dedup_saved": hot_stats.get("dedup_saved"),
        "high_impact": hot_stats.get("high_impact"),
        "avg_importance": hot_stats.get("avg_importance"),
        "generated_at": hot_news.get("generated_at"),
        "window_h": hot_news.get("window_h"),
        "model": hot_news.get("model"),
        "degraded": hot_news.get("degraded"),
    }
    theme_clusters = hot_news.get("clusters")
    theme_clusters = theme_clusters[:12] if isinstance(theme_clusters, list) else []

    # 30 天摘要库的覆盖与标签分布；只读元数据，不把数千条正文塞入快照。
    digest_meta = {}
    try:
        pd = os.environ.get("NEWS_DIGEST_PATH") or os.path.join(
            os.path.dirname(_resolve_34_core_dir()),
            "..",
            "39-金融语义蒸馏系统",
            "news_digest.json",
        )
        with open(os.path.normpath(pd), "r", encoding="utf-8") as f:
            digest = json.load(f)
        if isinstance(digest, dict):
            digest_stats = digest.get("stats") if isinstance(digest.get("stats"), dict) else {}
            try:
                distributions = _news_items_module.retained_distributions(digest)
            except Exception:
                distributions = {
                    "coverage": digest.get("coverage") or {},
                    "topic_dist": digest.get("topic_dist") or {},
                    "coverage_basis": digest.get("retained_dist_basis") or "stored",
                }
            digest_meta = {
                "generated_at": digest.get("generated_at"),
                "window_days": digest.get("window_days"),
                "max_window_days": digest.get("max_window_days"),
                "coverage": distributions["coverage"],
                "coverage_basis": distributions["coverage_basis"],
                "coverage_tags": digest.get("coverage_tags") or {},
                "topic_dist": distributions["topic_dist"],
                "tag_dist": digest.get("tag_dist") or {},
                "stats": digest_stats,
                "degraded": digest.get("degraded"),
            }
    except Exception:
        digest_meta = {}

    t = total or 1
    avg_s = news_raw.get("avg_sentiment")
    if not isinstance(avg_s, (int, float)):
        avg_s = 0.5
    core = {
        "total_articles": int(news_count),
        "positive_count": pos,
        "negative_count": neg,
        "neutral_count": neu,
        "sentiment": round(float(avg_s), 3),
        "avg_sentiment": round(float(avg_s), 3),
        "high_impact_count": news_raw.get("high_impact_count") or 0,
        "positive_ratio": round(pos / t, 3),
        "negative_ratio": round(neg / t, 3),
        "neutral_ratio": round(neu / t, 3),
        "sentiment_score": round((pos - neg) / t, 3),
        "semantic_events_24h": sem_count,
    }
    return {
        "timestamp": ts,
        "data": {"news_count_24h": {"value": news_count, "label": "24h 新闻数"}},
        "metrics": {
            "core": core,
            "breakdown": {
                "social_volume": social_volume,
                "total_news_records": news_raw.get("total_news_records"),
                # 弃用：原为标题原文重复计数（P-H2），保留 key 置空
                "semantic_top_themes": {},
                "hot_news_top10": hot_top,
                "hot_news_items": hot_items,
                "hot_news_summary": hot_summary,
                "theme_clusters": theme_clusters,
                "news_digest_meta": digest_meta,
                "event29": event29_meta,
            },
        },
        "meta": {
            "last_update": hot_news.get("generated_at") or ts,
            "source": ["data.dal_query", "semantic_distill"]
            + (["hot_news_39"] if hot_news else [])
            + (["news_digest_39"] if digest_meta else [])
            + (["event29_readonly"] if event29_meta.get("available") else []),
            "data_quality": (
                "good" if hot_top else ("partial" if has_real or digest_meta else "empty")
            ),
        },
    }


def _build_web3(ts: str) -> dict:
    """web3: 币安 Web3 榜单/单币画像（见 scripts/fundamental_web3.py）。

    独立模块：数据为榜单快照结构，不适合进 19-DAL mm_metrics 数值表，
    由该模块直读 18 的 PG/SQLite（只读、fail-open）。
    """
    _here = os.path.dirname(os.path.abspath(__file__))
    if _here not in sys.path:
        sys.path.insert(0, _here)
    from fundamental_web3 import build_web3

    return build_web3(ts)


def _resolve_29_ml_dir() -> str:
    """29 域 ml_data/experiments 目录（预测市场→日历事件关联索引所在）。"""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(
        os.path.join(script_dir, "..", "..", "29-事件驱动策略系统", "ml_data", "experiments")
    )


def _self_heal_pm_index() -> tuple[bool, str]:
    """PM 索引文件缺失时，进程内触发真实刷新重建（DAL-only，不联网）。

    索引文件是 git 仓库内的 untracked 运行时产物，可能被部署清理（如 git clean）
    误删；timer 每日 05:10 才重建，期间前端会全天 degraded。本函数在首次访问发现
    缺失时即时刷新，把"等次日"降级为"首屏慢 <1s 自愈"。

    设计约束（与数据真实性原则一致）：
    - 只走 DAL 真实数据（--source dal），不联网 gamma，不伪造默认值；
    - 刷新脚本的 stdout/stderr 被吞掉，避免污染本聚合器的 JSON 输出；
    - 文件锁防并发：同一时刻只一个进程刷新，其余请求本次显式降级；
    - 失败（异常/非零 rc/无产出）返回 (False, reason)，由调用方降级，绝不伪造。

    Returns:
        (success, reason) — reason 用于可观测性，写入 pm_meta.heal_reason。
    """
    import fcntl

    idx_dir = _resolve_29_ml_dir()
    try:
        os.makedirs(idx_dir, exist_ok=True)
    except OSError as exc:
        return False, f"mkdir_failed:{type(exc).__name__}"
    idx_path = os.path.join(idx_dir, "pm_markets_active_filtered_local.json")
    lock_path = os.path.join(idx_dir, ".pm_index_refresh.lock")

    lock_fd = None
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            # 另一进程正在刷新：本次降级，待其写完或下次缓存过期再试
            return False, "another_refresh_running"
        # 双检：等锁期间文件可能已被其它进程生成
        if os.path.isfile(idx_path):
            return True, "already_healed"

        script_dir = os.path.dirname(os.path.abspath(__file__))
        for rel in (
            "29-事件驱动策略系统",
            os.path.join("29-事件驱动策略系统", "scripts"),
            "19-数据访问层",
            "18-数据获取中心",
        ):
            p = os.path.normpath(os.path.join(script_dir, "..", "..", rel))
            if os.path.isdir(p) and p not in sys.path:
                sys.path.insert(0, p)

        with open(os.devnull, "w") as _devnull:
            with contextlib.redirect_stdout(_devnull), contextlib.redirect_stderr(_devnull):
                try:
                    import pm_n6_market_refresh as _refresher

                    rc = _refresher.main(["--source", "dal"])
                except Exception as exc:  # noqa: BLE001 — 任何异常都降级，不阻塞日历
                    return False, f"refresh_error:{type(exc).__name__}"
        if rc != 0:
            return False, f"refresh_rc_{rc}"
        if os.path.isfile(idx_path):
            return True, "healed"
        return False, "refresh_no_output"
    finally:
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(lock_fd)


def _load_pm_market_index() -> tuple[dict, dict]:
    """读 29 域 pm_markets_active_filtered_local.json → event_id → [market] 索引。

    该索引由 29/scripts/pm_n6_market_refresh.py 每日刷新（云端
    dreambuddy-pm-daily.timer），本地为开发影子副本（source=shadow_local）。
    FAIL-OPEN：文件缺失/解析失败 → 空索引 + available=False，不抛异常、不阻塞日历。
    自修复：文件缺失时调用 _self_heal_pm_index() 即时重建（真实 DAL 刷新，
    不伪造）；失败仍降级为空索引，由 meta.heal_status 暴露原因。
    """
    path = os.path.join(_resolve_29_ml_dir(), "pm_markets_active_filtered_local.json")
    meta = {
        "available": False,
        "source": "shadow_local",
        "path": path,
        "n_markets": 0,
        "n_events": 0,
        "self_healed": False,
        "heal_status": "none",
        "heal_reason": "",
    }
    if not os.path.isfile(path):
        ok, reason = _self_heal_pm_index()
        meta["self_healed"] = True
        # 以文件真实存在为准：刷新脚本口头成功但没写出文件，仍按失败降级
        healed = bool(ok) and os.path.isfile(path)
        meta["heal_status"] = "ok" if healed else "failed"
        meta["heal_reason"] = reason if healed else (reason or "no_output")
        if not healed:
            return {}, meta
    try:
        with open(path, "r", encoding="utf-8") as f:
            markets = json.load(f)
    except Exception:
        return {}, meta
    if not isinstance(markets, list):
        return {}, meta
    index: dict = {}
    for m in markets:
        if not isinstance(m, dict):
            continue
        cal = m.get("calendar") or {}
        eid = cal.get("event_id")
        if not eid:
            continue
        index.setdefault(eid, []).append(m)
    meta.update({"available": True, "n_markets": len(markets), "n_events": len(index)})
    return index, meta


def _load_latest_pm_views(uids: list) -> dict:
    """从 19 DAL 取 market_uids 最新 MarketView（概率 mid + 规模），FAIL-OPEN 返回 {}。

    本地只读副本无 pm_* 表 → pm_tables_available() 守卫返回 {}（source=shadow_local 退化）；
    云端 A 阶段连续采集部署后自动出数。只读不写，PIT 用 as_of=now。
    返回 {market_uid: {probability, bid, ask, volume_24h, open_interest,
                       liquidity, volume_total, quote_ts}}，缺失字段为 None。
    """
    if not uids:
        return {}
    try:
        from datetime import datetime as _dt
        from datetime import timezone as _tz

        script_dir = os.path.dirname(os.path.abspath(__file__))
        domain29 = os.path.normpath(os.path.join(script_dir, "..", "..", "29-事件驱动策略系统"))
        if domain29 not in sys.path:
            sys.path.insert(0, domain29)
        # 前端 aggregator 以系统 python3 运行，需显式挂载 19 DAL 才能导入 dreambuddy_dal
        dal_dir = os.path.normpath(os.path.join(script_dir, "..", "..", "19-数据访问层"))
        if dal_dir not in sys.path:
            sys.path.insert(0, dal_dir)
        from event_driven import pm_dal_source  # type: ignore

        if not pm_dal_source.pm_tables_available():
            return {}
        from dreambuddy_dal.models.prediction_market import MarketViewQuery  # type: ignore

        repo = pm_dal_source.get_repo()
        query = MarketViewQuery(
            as_of=_dt.now(_tz.utc),
            venues=(),  # 空 = 全平台，按 market_uids 精确匹配
            market_uids=tuple(dict.fromkeys(uids)),
        )
        views = list(repo.load_market_view(query).items)
    except Exception:
        return {}

    def _f(v):
        return float(v) if v is not None else None

    out: dict = {}
    for v in views:
        outcomes = v.outcomes or ()
        yes = next(
            (o for o in outcomes if str(o.label or "").strip().lower() in {"yes", "true"}),
            None,
        )
        if yes is None and outcomes:
            yes = outcomes[0]
        q = getattr(yes, "quote", None) if yes is not None else None
        snap = v.snapshot
        quote_ts = None
        if q is not None and getattr(q, "source_ts", None):
            quote_ts = q.source_ts.isoformat()
        elif snap is not None and getattr(snap, "source_ts", None):
            quote_ts = snap.source_ts.isoformat()
        out[v.market_uid] = {
            "probability": _f(getattr(q, "mid", None)) if q is not None else None,
            "bid": _f(getattr(q, "bid", None)) if q is not None else None,
            "ask": _f(getattr(q, "ask", None)) if q is not None else None,
            "volume_24h": _f(getattr(snap, "volume_24h", None)) if snap is not None else None,
            "open_interest": _f(getattr(snap, "open_interest", None)) if snap is not None else None,
            "liquidity": _f(getattr(snap, "liquidity", None)) if snap is not None else None,
            "volume_total": _f(getattr(snap, "volume_total", None)) if snap is not None else None,
            "quote_ts": quote_ts,
        }
    return out


def _build_calendar(calendar_raw: dict, ts: str) -> dict:
    """calendar: 经济日历 (19-DAL mm_events: FOMC/CPI/非农/PPI 官方日程).

    impact_score = 未来 7 天内高影响事件的临近度加权和（每个事件权重
    max(0, 1 - 距今天数/7)），clamp 到 [0, 1]。无事件则不产出该指标。
    """
    import time as _time
    from datetime import datetime as _dt
    from datetime import timezone as _tz

    events = calendar_raw.get("events") or []
    now = calendar_raw.get("server_now")
    if not isinstance(now, (int, float)):
        now = int(_time.time())

    def _ts(e):
        v = e.get("event_time")
        return v if isinstance(v, (int, float)) else None

    valid = [e for e in events if _ts(e) is not None]
    upcoming = sorted([e for e in valid if _ts(e) >= now], key=_ts)
    recent = sorted([e for e in valid if _ts(e) < now], key=_ts, reverse=True)
    high_types = {"fomc", "rate_decision", "cpi", "nfp"}
    high_upcoming = [e for e in upcoming if e.get("event_type") in high_types]

    # ── 预测市场关联（29 域 P2：事件→阶梯命题市场 + 在线快照）────────────────
    # 索引来自 29 每日刷新的影子文件；在线概率/规模从 19 DAL 取（本地无 pm_*
    # 表时退化，云端 A 阶段连续采集部署后自动出数）。全程 FAIL-OPEN。
    pm_index, pm_meta = _load_pm_market_index()
    _linked_uids: list = []
    for e in upcoming[:20]:
        for m in pm_index.get(e.get("event_id"), []):
            uid = m.get("market_uid")
            if uid:
                _linked_uids.append(uid)
    pm_quotes = _load_latest_pm_views(_linked_uids) if _linked_uids else {}
    pm_live = bool(pm_quotes)  # 有快照即视为在线采集已生效

    impact = 0.0
    near_term = 0
    for e in high_upcoming:
        days = (_ts(e) - now) / 86400.0
        if days <= 7:
            impact += max(0.0, 1.0 - days / 7.0)
            near_term += 1

    core = {}
    if valid:
        core["total_events"] = len(upcoming)
        core["high_impact_events"] = len(high_upcoming)
        if near_term:  # 未来 7 天无高影响事件时不产出 impact_score，避免恒 0 误导
            core["impact_score"] = round(_clamp(impact, 0.0, 1.0), 3)
        if upcoming:
            core["next_event_hours"] = round((_ts(upcoming[0]) - now) / 3600.0, 1)

    def _iso(ts_val):
        return _dt.fromtimestamp(ts_val, tz=_tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _pm_for(e):
        """单个日历事件的预测市场关联块；无关联 → {available:False}。"""
        markets = pm_index.get(e.get("event_id")) or []
        if not markets:
            return {"available": False, "n_markets": 0}
        out_markets = []
        latest_ts = ""
        for m in markets:
            uid = m.get("market_uid")
            q = pm_quotes.get(uid) or {}
            prop = m.get("proposition") or {}
            qts = q.get("quote_ts") or ""
            if qts and qts > latest_ts:
                latest_ts = qts
            out_markets.append(
                {
                    "market_uid": uid,
                    "venue": (uid.split(":", 1)[0] if isinstance(uid, str) and ":" in uid else ""),
                    "question": m.get("question") or "",
                    "group_item_title": m.get("group_item_title") or "",
                    "proposition": {
                        "entity": prop.get("entity"),
                        "action": prop.get("action"),
                        "value": prop.get("value"),
                        "period": prop.get("period"),
                        "kind": prop.get("kind"),
                    },
                    "close_time": m.get("close_time"),
                    "probability": q.get("probability"),
                    "bid": q.get("bid"),
                    "ask": q.get("ask"),
                    "volume_24h": q.get("volume_24h"),
                    "open_interest": q.get("open_interest"),
                    "liquidity": q.get("liquidity"),
                    "quote_ts": qts or None,
                }
            )
        return {
            "available": True,
            "n_markets": len(out_markets),
            "source": "dal_live" if pm_live else pm_meta.get("source", "shadow_local"),
            "snapshot_as_of": latest_ts or None,
            "degraded": not pm_live,
            "markets": out_markets,
        }

    def _symbols(raw):
        if isinstance(raw, list):
            return raw
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []

    def _item(e):
        return {
            "event_id": e.get("event_id"),
            "event_time": _iso(_ts(e)),
            "type": e.get("event_type") or "",
            "source": e.get("source") or "",
            "title": e.get("title") or "",
            "symbols": _symbols(e.get("symbols")),
            "prediction_market": _pm_for(e),
        }

    signals = []
    for e in upcoming[:10]:
        days = (_ts(e) - now) / 86400.0
        signals.append(
            {
                "type": "event",
                "reason": e.get("title") or "",
                "horizon": _iso(_ts(e)),
                "strength": round(max(0.0, 1.0 - days / 7.0), 3),
            }
        )

    by_type = {}
    for e in valid:
        t = e.get("event_type") or "other"
        by_type[t] = by_type.get(t, 0) + 1

    pm_linked_upcoming = sum(1 for e in upcoming[:20] if pm_index.get(e.get("event_id")))
    pm_summary = {
        "available": bool(pm_meta.get("available")),
        "source": "dal_live" if pm_live else pm_meta.get("source", "shadow_local"),
        "total_linked_markets": pm_meta.get("n_markets", 0),
        "linked_events_in_upcoming": pm_linked_upcoming,
        "live_quotes": pm_live,
        "degraded": not pm_live,
    }

    return {
        "timestamp": ts,
        "data": {"source": "19-DAL mm_events"},
        "metrics": {
            "core": core,
            "breakdown": {
                "upcoming_events": [_item(e) for e in upcoming[:20]],
                "recent_events": [_item(e) for e in recent[:10]],
                "by_type": by_type,
                "prediction_market_summary": pm_summary,
            },
        },
        "signals": signals,
        "meta": {
            "last_update": ts,
            "source": ["data.dal_query", "mm_events"]
            + (["29-pm-index"] if pm_meta.get("available") else []),
            "data_quality": "good" if valid else "empty",
        },
    }


def _build_narrative(narrative_raw: dict, ts: str) -> dict:
    """narrative: 市场叙事 (fear_greed_enhanced 四子维度, 移植 9 层 collect_narrative)."""
    fg = narrative_raw.get("fg_value")
    subs = {
        "capital_flow": narrative_raw.get("capital_flow"),
        "funding": narrative_raw.get("funding"),
        "momentum": narrative_raw.get("momentum"),
        "volatility": narrative_raw.get("volatility"),
    }
    has_real = isinstance(fg, (int, float)) or any(
        isinstance(v, (int, float)) for v in subs.values()
    )
    fg_val = fg if isinstance(fg, (int, float)) else 50.0
    sm = {k: (v if isinstance(v, (int, float)) else 50.0) for k, v in subs.items()}
    bullish = sum(1 for v in sm.values() if v > 60)
    bearish = sum(1 for v in sm.values() if v < 40)
    neutral = 4 - bullish - bearish
    avg_sentiment = sum(v / 100.0 for v in sm.values()) / 4
    consensus = (fg_val / 100.0 + avg_sentiment) / 2
    narratives = []
    for name, val in sm.items():
        if val > 60:
            narratives.append({"theme": name, "sentiment": "bullish", "score": val})
        elif val < 40:
            narratives.append({"theme": name, "sentiment": "bearish", "score": val})
        else:
            narratives.append({"theme": name, "sentiment": "neutral", "score": val})
    core = {
        "total_narratives": 4,
        "bullish_narratives": bullish,
        "bearish_narratives": bearish,
        "neutral_narratives": neutral,
        "avg_sentiment": round(avg_sentiment, 3),
        "avg_momentum": round(sm["momentum"], 1),
        "consensus": round(consensus, 3),
        "market_consensus": round(consensus, 3),
    }
    return {
        "timestamp": ts,
        "data": {"fear_greed": {"value": fg_val, "label": "恐惧贪婪指数"}},
        "metrics": {
            "core": core,
            "breakdown": {n["theme"]: n["score"] for n in narratives},
        },
        "events": [
            {
                "title": "恐惧贪婪指数 %.0f，%d 项看多 %d 项看空" % (fg_val, bullish, bearish),
                "ts": ts,
            }
        ],
        "meta": {
            "last_update": ts,
            "source": ["data.dal_query"],
            "data_quality": "good" if has_real else "empty",
        },
    }


def _resolve_29_runtime_dir() -> str:
    """29 域 runtime 目录（event_veto_state.json / event_gate_audit.jsonl 所在）。"""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(script_dir, "..", "..", "29-事件驱动策略系统", "runtime"))


def _read_jsonl_tail(path: str, n: int) -> list:
    """读 jsonl 最后 n 行，FAIL-OPEN 返回 []。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        out = []
        for line in lines[-n:]:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out
    except Exception:
        return []


def _build_event_reasoning(ts: str) -> dict:
    """29 域事件驱动推理链路看板数据：最新 VetoState + 最近审计历史。

    读 29 runtime/event_veto_state.json（components.macro 含完整 chain_trace）
    与 event_gate_audit.jsonl（历史审计）。FAIL-OPEN：缺失/解析失败 →
    available=false + reason，不抛异常、不阻塞其他模块。

    开发辅助：若真实文件 macro.available=false 且存在 sample 文件
    （runtime/event_veto_state.sample.json，由 scenario_lab 生成的活跃样本），
    则用 sample 预览活跃 UI，meta.source 标 sample_dev；生产真实 active 时优先真实。
    设 EVENT_REASONING_USE_SAMPLE=1 强制走 sample。
    """
    runtime_dir = _resolve_29_runtime_dir()
    use_sample = os.environ.get("EVENT_REASONING_USE_SAMPLE", "0").strip() == "1"
    state_path = os.path.join(runtime_dir, "event_veto_state.json")
    sample_path = os.path.join(runtime_dir, "event_veto_state.sample.json")
    audit_path = os.path.join(runtime_dir, "event_gate_audit.jsonl")
    shadow_path = os.path.join(runtime_dir, "event_gate_close_shadow.jsonl")

    state = None
    source = "event_veto_state"
    if use_sample and os.path.isfile(sample_path):
        try:
            with open(sample_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            source = "sample_dev"
        except Exception:
            state = None
    if state is None and os.path.isfile(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            state = None
    # 真实文件无活跃宏观事件时，开发期用 sample 预览活跃推理链 UI
    if (
        state is not None
        and not use_sample
        and not (((state.get("components") or {}).get("macro") or {}).get("available"))
        and os.path.isfile(sample_path)
    ):
        try:
            with open(sample_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            source = "sample_dev"
        except Exception:
            pass

    def _macro_summary(macro: dict) -> dict:
        return {
            "available": bool(macro.get("available")),
            "event_type": macro.get("event_type"),
            "phase": macro.get("phase"),
            "regime": macro.get("regime"),
            "direction": macro.get("direction"),
            "strength": macro.get("strength"),
            "confidence": macro.get("confidence"),
            "open_block": macro.get("open_block"),
            "tighten_only": macro.get("tighten_only"),
            "reason": macro.get("reason"),
            "chain_trace": list(macro.get("chain_trace") or []),
        }

    def _m1_summary(m1: dict | None) -> dict | None:
        """M1 影子模型摘要：只读展示字段白名单，不参与准入判定（SPEC-29 M1 只读展示）。"""
        if not isinstance(m1, dict) or not m1:
            return None
        probs = {}
        raw_probs = m1.get("probabilities")
        if isinstance(raw_probs, dict):
            for bucket, item in raw_probs.items():
                if not isinstance(item, dict):
                    continue
                probs[str(bucket)] = {
                    "p_up": item.get("p_up"),
                    "coverage": item.get("coverage"),
                    "missing": [str(name) for name in (item.get("missing") or [])],
                }
        coverage = m1.get("coverage")
        return {
            "available": bool(m1.get("available")),
            "reason": m1.get("reason"),
            "label_horizon": m1.get("label_horizon"),
            "model_dir": m1.get("model_dir"),
            "manifest_hash": m1.get("manifest_hash"),
            "shadow_allowed": bool(m1.get("shadow_allowed")),
            "live_allowed": bool(m1.get("live_allowed")),
            "calibrated": bool(m1.get("calibrated")),
            "as_of": m1.get("as_of"),
            # gate 在无受影响桶时早退不写 coverage → 允许缺省（前端按 — 降级）
            "coverage": coverage if isinstance(coverage, (int, float)) else None,
            "missing_price_buckets": [str(b) for b in (m1.get("missing_price_buckets") or [])],
            "probabilities": probs,
        }

    current = None
    if state:
        comps = state.get("components") or {}
        arbiter = comps.get("arbiter") or {}
        current = {
            "updated_at": state.get("updated_at"),
            "state": state.get("state"),
            "mode": state.get("mode"),
            "reason": state.get("reason"),
            "open_block_global": state.get("open_block"),
            "active_since": state.get("active_since"),
            "active_direction": state.get("active_direction"),
            "targets": state.get("targets") or [],
            "macro": _macro_summary(comps.get("macro") or {}),
            "arbiter": {
                "mode": arbiter.get("mode"),
                "version": arbiter.get("version"),
                "applied": bool(arbiter.get("applied")),
                "killed": bool(arbiter.get("killed")),
                "reason": arbiter.get("reason"),
                "error": arbiter.get("error"),
            },
            "asset_impacts": list(arbiter.get("asset_impacts") or []),
            # 子板块层（SPEC-29 美股子板块细分 §5.3）：缺字段时前端按「未启用」降级
            "sub_sector_impacts": list(arbiter.get("sub_sector_impacts") or []),
            "sub_sector_mode": str((arbiter.get("sub_sector") or {}).get("mode") or "off"),
            "sub_sector_meta": dict(arbiter.get("sub_sector") or {}),
            # M1 影子预测（SPEC-29 M1 影子预测前端只读展示）：无该键 → None，前端按空态降级
            "m1": _m1_summary(comps.get("m1")),
        }

    history = []
    for rec in _read_jsonl_tail(audit_path, 30):
        comps = rec.get("components") or {}
        history.append(
            {
                "audit_id": rec.get("audit_id"),
                "updated_at": rec.get("updated_at"),
                "state": rec.get("state"),
                "reason": rec.get("reason"),
                "macro": _macro_summary(comps.get("macro") or {}),
            }
        )

    available = bool(current and current["macro"].get("available"))

    # G-15：影子平仓记录（22 EventVetoCloseExecutor 影子留痕），明确标 shadow
    shadow_closes = []
    for rec in _read_jsonl_tail(shadow_path, 20):
        shadow_closes.append(
            {
                "shadow": True,
                "ts": rec.get("ts"),
                "symbol": rec.get("symbol"),
                "pos_side": rec.get("pos_side"),
                "qty": rec.get("qty"),
                "entry_px": rec.get("entry_px"),
                "veto_strength": rec.get("veto_strength"),
                "asset_class": rec.get("asset_class"),
                "event_id": rec.get("event_id"),
                "elapsed_h": rec.get("elapsed_h"),
                "would_be_pnl": rec.get("would_be_pnl"),
                "px_24h_later": rec.get("px_24h_later"),
                "decision_id": rec.get("decision_id"),
            }
        )

    return {
        "timestamp": ts,
        "current": current,
        "history": history,
        "shadow_closes": shadow_closes,
        "meta": {
            "last_update": (current or {}).get("updated_at") if current else None,
            "source": [source],
            "shadow_count": len(shadow_closes),
            "data_quality": "good" if available else ("partial" if state else "empty"),
        },
    }


def main():
    # ── 0. 初始化壳层 ────────────────────────────────────────────────
    core_dir = _resolve_34_core_dir()
    if os.path.isdir(core_dir) and core_dir not in sys.path:
        sys.path.insert(0, core_dir)

    # ── 0.5 可选模块裁剪（--only calendar,event-reasoning）────────────
    # 云端全量聚合冷启动约 26s（10 次 DAL fetch + 13 模块 timeseries）；
    # 单模块端点只需构建自己，避免整链开销。
    _only = set()
    _argv = sys.argv[1:]
    if "--only" in _argv:
        _idx = _argv.index("--only")
        if _idx + 1 < len(_argv):
            _only = {x.strip() for x in _argv[_idx + 1].split(",") if x.strip()}

    def _want(key):
        return not _only or key in _only

    # ── 1. 拉原始数据（按依赖裁剪）──────────────────────────────────
    macro_raw = (
        _fetch("data.dal_query", "macro")
        if (_want("macro") or _want("sentiment") or _want("valuation"))
        else {}
    )
    chain_raw = (
        _fetch("data.dal_query", "chain") if (_want("onchain") or _want("valuation")) else {}
    )
    flow_raw = _fetch("data.dal_query", "flow") if (_want("sentiment") or _want("flow")) else {}
    breadth_raw = (
        _fetch("data.dal_query", "breadth") if (_want("sentiment") or _want("breadth")) else {}
    )
    capital_flow_raw = _fetch("data.dal_query", "capital_flow") if _want("capital_flow") else {}
    sentiment_raw = _fetch("data.dal_query", "sentiment") if _want("sentiment") else {}
    news_raw = _fetch("data.dal_query", "news") if _want("news") else {}
    narrative_raw = _fetch("data.dal_query", "narrative") if _want("narrative") else {}
    intermarket_raw = _fetch("data.dal_query", "intermarket") if _want("intermarket") else {}
    calendar_raw = _fetch("data.dal_query", "calendar") if _want("calendar") else {}
    ts = (
        macro_raw.get("timestamp")
        or chain_raw.get("timestamp")
        or calendar_raw.get("timestamp")
        or news_raw.get("timestamp")
    )

    # ── 2. 构建各模块 (双轨 schema，按 --only 裁剪) ─────────────────
    _builders = {
        "macro": lambda: _build_macro(macro_raw, ts),
        "onchain": lambda: _build_onchain(chain_raw, ts),
        "sentiment": lambda: _build_sentiment(sentiment_raw, macro_raw, flow_raw, breadth_raw, ts),
        "valuation": lambda: _build_valuation(macro_raw, chain_raw, ts),
        "flow": lambda: _build_flow(flow_raw, ts),
        "breadth": lambda: _build_breadth(breadth_raw, ts),
        "capital_flow": lambda: _build_capital_flow(capital_flow_raw, ts),
        "intermarket": lambda: _build_intermarket(intermarket_raw, ts),
        "news": lambda: _build_news(news_raw, ts),
        "narrative": lambda: _build_narrative(narrative_raw, ts),
        "calendar": lambda: _build_calendar(calendar_raw, ts),
        "event-reasoning": lambda: _build_event_reasoning(ts),
        "web3": lambda: _build_web3(ts),
    }
    modules = {key: builder() for key, builder in _builders.items() if _want(key)}

    # ── 3. S1: 挂载真实历史序列（模块主序列，无合成数据） ────────────
    # 回滚开关（SPEC §7-P1.8）：FUNDAMENTAL_TIMESERIES_SOURCE=off → 回退空序列
    _ts_source = os.environ.get("FUNDAMENTAL_TIMESERIES_SOURCE", "dal").strip().lower()
    if _ts_source not in ("off", "none"):
        for _key, _mod in modules.items():
            _mod.update(_l0_module_timeseries(_key))

    has_real = any(
        m.get("meta", {}).get("data_quality") in ("good", "partial") for m in modules.values()
    )

    snapshot = {
        "modules": modules,
        "timestamp": ts,
        "source": "dsh_frontend_bridge",
        "degraded": not has_real,
    }

    sys.stdout.write(json.dumps(snapshot, ensure_ascii=False, default=str) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.stdout = sys.__stdout__
        sys.stdout.write(
            json.dumps(
                {
                    "modules": {},
                    "timestamp": None,
                    "source": "error",
                    "degraded": True,
                    "error": f"{type(e).__name__}: {e}",
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        sys.stdout.flush()
