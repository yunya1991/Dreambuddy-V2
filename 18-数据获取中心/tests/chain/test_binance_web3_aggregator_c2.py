"""C2 榜单清洗 + 6 个新聚合指标测试（T5）。

硬约束：既有 L4_meme 5 指标（hype/sentiment_mean/high_risk/top10_conc/meme_score）
口径一行不改；C2 新指标只基于剔除代币化股票后的 crypto 子集。
"""

from __future__ import annotations

import pytest
from data_center.core.contract import DataRecord

MOD = "data_center.collectors.chain.binance_web3_aggregator"


def _rec(sub, metrics, raw=None):
    return DataRecord(
        source="binance_web3_market",
        category="chain",
        sub_category=sub,
        timestamp="2026-12-12T10:00:00+08:00",
        metrics=metrics,
        events=[],
        timeseries=[],
        raw=raw or {},
    )


def _groups():
    return {
        "trending": [
            _rec(
                "web3_trending_spy",
                {"smart_money_pct": 90.0, "search_count_24h": 99999.0, "risk_level": 0.0},
                {"symbol": "SPY", "stockCompanyName": "SPDR S&P 500 ETF"},
            ),
            _rec(
                "web3_trending_btc",
                {"smart_money_pct": 20.0, "search_count_24h": 100.0, "risk_level": 1.0},
                {"symbol": "BTC"},
            ),
        ],
        "top_search": [
            _rec(
                "web3_top_search_qqq",
                {"search_count_24h": 50000.0},
                {"symbol": "QQQ", "stockCompanyName": "Invesco QQQ"},
            ),
            _rec(
                "web3_top_search_eth",
                {"search_count_24h": 200.0},
                {"symbol": "ETH"},
            ),
        ],
        "social": [
            _rec(
                "web3_social_hype_btc",
                {"symbol": "BTC", "social_hype": 100.0, "sentiment_score": 1.0},
                {"symbol": "BTC"},
            ),
            _rec(
                "web3_social_hype_eth",
                {"symbol": "ETH", "social_hype": 200.0, "sentiment_score": -1.0},
                {"symbol": "ETH"},
            ),
            _rec(
                "web3_social_hype_aaplon",
                {"symbol": "AAPLON", "social_hype": 10000.0, "sentiment_score": 1.0},
                {"symbol": "AAPLON", "tagInfoList": ["Tokenized Stocks"]},
            ),
        ],
        "smart": [
            _rec(
                "web3_smart_money_btc",
                {
                    "symbol": "BTC",
                    "smart_traders": 5.0,
                    "tx_count_buy": 30.0,
                    "tx_count_sell": 10.0,
                    "inflow_usd": 100.0,
                },
                {"symbol": "BTC"},
            )
        ],
    }


def test_existing_l4_meme_metrics_keep_original_universe():
    from data_center.collectors.chain.binance_web3_aggregator import aggregate_web3_metrics

    m = aggregate_web3_metrics(_groups())

    # social hype 含代币化股票（10000）→ 中位数仍按全样本 [100,200,10000]
    assert m["web3_hype_med"] == 200.0
    # sentiment_mean 含股票 → (1 - 1 + 1) / 3
    assert m["web3_sentiment_mean"] == pytest.approx(1 / 3)
    # 结构榜计数含股票（既有口径不动）
    assert m["web3_structure_count"] == 4.0


def test_c2_clean_metrics_exclude_tokenized_stocks():
    from data_center.collectors.chain.binance_web3_aggregator import aggregate_web3_metrics

    m = aggregate_web3_metrics(_groups())

    assert m["web3_social_sentiment_btc"] == 1.0
    # 只看 crypto 情绪 [1, -1] → 正面占比 0.5（股票那条 1 被剔除）
    assert m["web3_social_sentiment_breadth"] == pytest.approx(0.5)
    # 搜索注意力中位数只看搜索榜：crypto [200] → 200（QQQ 的 50000 被剔除）
    assert m["web3_search_attention_med"] == pytest.approx(200.0)
    # 聪明钱持仓占比中位：crypto [20] → 20（SPY 的 90 被剔除）
    assert m["web3_smart_holder_pct_med"] == pytest.approx(20.0)
    assert m["web3_smart_money_participation"] == pytest.approx(5.0)
    assert m["web3_smart_buy_tx_ratio"] == pytest.approx(0.75)
    # 清洗后样本量：struct 2 + social 2 + smart 1
    assert m["web3_crypto_sample_count"] == 5.0


def test_all_stocks_produce_no_c2_metrics():
    from data_center.collectors.chain.binance_web3_aggregator import aggregate_web3_metrics

    groups = {
        "trending": [
            _rec(
                "web3_trending_spy",
                {"smart_money_pct": 90.0, "search_count_24h": 1.0},
                {"symbol": "SPY", "stockCompanyName": "SPDR"},
            )
        ],
        "social": [
            _rec(
                "web3_social_hype_qqq",
                {"symbol": "QQQ", "social_hype": 5.0, "sentiment_score": 1.0},
                {"symbol": "QQQ", "tagInfoList": ["Tokenized Stocks"]},
            )
        ],
    }
    m = aggregate_web3_metrics(groups)

    c2_keys = {
        "web3_social_sentiment_btc",
        "web3_social_sentiment_breadth",
        "web3_search_attention_med",
        "web3_smart_money_participation",
        "web3_smart_buy_tx_ratio",
        "web3_smart_holder_pct_med",
        "web3_crypto_sample_count",
    }
    assert c2_keys.isdisjoint(m), "全为股票时不得产出 C2 伪值"
    # 既有指标仍照常产出（口径不变）
    assert m["web3_hype_med"] == 5.0


def test_social_and_rank_stock_detection_are_not_interchangeable():
    from data_center.collectors.chain import binance_web3_aggregator as agg

    # social 记录只有 tagInfoList；即便带 stockCompanyName 也不当作股票
    social_like = _rec("s", {}, {"stockCompanyName": "NVIDIA"})
    assert agg._is_tokenized_stock(social_like, "social") is False
    social_stock = _rec("s", {}, {"tagInfoList": ["Tokenized Stocks", "AI"]})
    assert agg._is_tokenized_stock(social_stock, "social") is True

    # rank 记录只有 stockCompanyName；tagInfoList 不参与判定
    rank_stock = _rec("r", {}, {"stockCompanyName": "NVIDIA"})
    assert agg._is_tokenized_stock(rank_stock, "rank") is True
    rank_like = _rec("r", {}, {"tagInfoList": ["Tokenized Stocks"]})
    assert agg._is_tokenized_stock(rank_like, "rank") is False
