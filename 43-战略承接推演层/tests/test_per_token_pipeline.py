# -*- coding: utf-8 -*-
"""E4：证据采集接入逐币发布（类级只采一次、逐币显式复制、跳过原因不误杀）。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.per_token_pipeline import (  # noqa: E402
    IntegratedPerTokenBuilder,
    publish_per_token_with_evidence,
)

_NOW = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)


class _Builder:
    def __init__(self, skipped=None):
        self.skipped = skipped
        self.calls = 0

    def build(self, symbol):
        self.calls += 1
        return {
            "symbol": symbol,
            "pair": f"{symbol}/USDT",
            "asset_class": "crypto_usdt",
            "coin_data": {"ma200_distance_percentile": 0.6},
            "inputs": {
                "ma200": {"available": True, "source": "local_ma200"},
                "washout": {"available": False},
                "kline": {"available": True},
            },
            "skipped_reason": self.skipped,
        }


class _Macro:
    def __init__(self):
        self.calls = 0

    def collect(self, symbol, asset_class):
        self.calls += 1
        return {
            "coin_data": {
                "atr_percentile": 0.4,
                "price_amplitude": 5.0,
                "atr": 2.0,
                "cycle4y_t_rel": 0.5,
                "spring_force_score": 75.0,
                "ftd_signal": 0,
                "regime": "ranging",
            },
            "source_payloads": {
                "18-数据获取中心/data_center.db": {
                    "values": {
                        "stablecoin_mcap_bln": 300.0,
                        "stablecoin_change_rate": 0.02,
                        "policy_sentiment_score": 0.62,
                        "merrill_phase": "recovery",
                        "liquidity_score": 0.6,
                        "fedfunds_rate": 3.5,
                    },
                    "as_of": _NOW.isoformat(),
                    "samples": 6,
                }
            },
        }


class _System:
    def __init__(self):
        self.calls = 0

    def collect(self):
        self.calls += 1
        return {
            "source_payloads": {
                "11-易经推理系统/runtime/daily_summary.json": {
                    "values": {"win_rate": 0.55, "profit_factor": 1.6},
                    "as_of": _NOW.isoformat(),
                    "samples": 50,
                },
                "13-通用风控模块/config/risk_trading.json": {
                    "values": {
                        "position_pct": 0.2,
                        "risk_rules": {
                            "stop_loss": True,
                            "drawdown_limit": True,
                            "position_cap": True,
                        },
                    },
                    "as_of": _NOW.isoformat(),
                    "samples": 1,
                },
                "13-通用风控模块/config/exit.json": {
                    "values": {"has_stop_loss": True},
                    "as_of": _NOW.isoformat(),
                    "samples": 1,
                },
                "22-执行引擎中心/runtime": {
                    "values": {"auto_execute": False},
                    "as_of": _NOW.isoformat(),
                    "samples": 1,
                },
            }
        }


class _Strategy:
    def __init__(self):
        self.calls = 0

    def collect(self):
        self.calls += 1
        return {
            "source_payloads": {
                "23-四层闭环自进化交易架构/dreambuddy_evolution/gene_data/strategy_combinations/library.json": {
                    "values": {"implemented_strategies": [f"s{i}" for i in range(8)]},
                    "as_of": _NOW.isoformat(),
                    "samples": 8,
                },
                "23-四层闭环自进化交易架构/dreambuddy_evolution/gene_data/soft_vote_backtest_report.json": {
                    "values": {"backtest_metrics": {"max_drawdown": 0.3, "win_rate": 0.5}},
                    "as_of": _NOW.isoformat(),
                    "samples": 100,
                },
                "23-四层闭环自进化交易架构/dreambuddy_evolution/gene_data": {
                    "values": {"has_review_cycle": True, "has_strategy_retirement": True},
                    "as_of": _NOW.isoformat(),
                    "samples": 1,
                },
            }
        }


def _pipeline(skipped=None):
    return IntegratedPerTokenBuilder(
        data_builder=_Builder(skipped),
        macro_collector=_Macro(),
        system_collector=_System(),
        strategy_collector=_Strategy(),
        now=_NOW,
    )


def test_class_collectors_run_once_for_many_symbols():
    p = _pipeline()
    for sym in ("BTC", "ETH", "SOL"):
        p.build(sym)
    assert p.macro_collector.calls == 3  # 逐币
    assert p.system_collector.calls == 1  # 类级只采一次
    assert p.strategy_collector.calls == 1


def test_per_symbol_state_has_class_evidence_copied():
    data, state = _pipeline().build("ETH")
    assert state["win_rate"] == 0.55
    assert state["implemented_strategies"][0] == "s0"
    assert state["auto_execute"] is False
    assert data["coin_data"]["atr_percentile"] == 0.4


def test_stale_klines_skip_cleared_when_evidence_available():
    data, _ = _pipeline(skipped="stale_klines").build("BTC")
    assert data["skipped_reason"] is None
    assert data["inputs"]["ma200"]["available"] is True
    assert data["inputs"]["washout"]["available"] is True


def test_publish_writes_both_outputs(tmp_path):
    out = tmp_path / "signals.jsonl"
    skipped = tmp_path / "skipped.jsonl"
    summary = publish_per_token_with_evidence(
        symbols=["BTC", "ETH"],
        output_path=str(out),
        skipped_output_path=str(skipped),
        builder=_pipeline(),
        now=_NOW,
    )
    assert summary["total"] == 2
    assert summary["output_written"] and summary["skipped_written"]
    assert out.exists() and skipped.exists()
    records = [
        json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert records and all(r["shadow"] is True for r in records)
    assert summary["max_published_default_ratio"] <= 0.40
