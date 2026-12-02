# -*- coding: utf-8 -*-
"""E0：证据契约（25 子指标来源可查、缺失不猜测、类级证据显式复制）。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.evidence_provider import (  # noqa: E402
    EvidenceProvider,
    load_sources,
)
from strategic_extension.five_domain_feature_computer import (  # noqa: E402
    FiveDomainFeatureComputer,
)

_NOW = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)

_COIN_FULL = {
    "stablecoin_mcap_bln": 160.0,
    "policy_sentiment_score": 0.6,
    "stablecoin_change_rate": 0.02,
    "cycle4y_t_rel": 0.4,
    "ma200_distance_percentile": 0.6,
    "merrill_phase": "RECOVERY",
    "atr_percentile": 0.4,
    "liquidity_score": 0.55,
    "fedfunds_rate": 3.5,
    "regime": "trend_up",
    "spring_force_score": 60,
    "price_amplitude": 5.0,
    "ftd_signal": 1,
}
_STATE_FULL = {
    "factor_coverage_pct": 0.8,
    "win_rate": 0.55,
    "position_pct": 0.02,
    "auto_execute": True,
    "has_stop_loss": True,
    "implemented_strategies": ["a", "b", "c", "d", "e", "f"],
    "strategy_match_pct": 0.7,
    "risk_rules": {"stop_loss": True, "drawdown_limit": True, "position_cap": True},
    "backtest_metrics": {"sharpe": 1.2, "max_drawdown": 0.2},
    "has_review_cycle": True,
    "has_strategy_retirement": True,
}


def test_sources_cover_all_25_submetrics():
    cfg = load_sources()
    items = cfg["submetrics"]
    assert len(items) == 25
    by_domain = {}
    for item in items:
        by_domain.setdefault(item["domain"], 0)
        by_domain[item["domain"]] += 1
    assert by_domain == {"dao": 5, "tian": 5, "di": 5, "jiang": 5, "fa": 5}


def test_sources_match_compute_evidence_keys():
    cfg = load_sources()
    configured = {
        tuple(item["keys"]) for item in cfg["submetrics"] if item["id"] != "calendar_seasonality"
    }
    expected = {
        tuple(keys)
        for keys in FiveDomainFeatureComputer._SUBMETRIC_EVIDENCE.values()
        for keys in keys
    }
    assert configured == expected


def test_every_source_declares_contract_fields():
    for item in load_sources()["submetrics"]:
        assert item["source"], item["id"]
        assert item["field"], item["id"]
        assert item["scope"] in ("symbol", "class", "global"), item["id"]
        assert item["ttl_seconds"] >= 0, item["id"]
        assert item["min_samples"] >= 0, item["id"]
        assert item["missing"] in ("default", "never"), item["id"]


def test_thresholds_are_frozen():
    from strategic_extension import signal_publisher

    assert signal_publisher.STRATEGIC_DEFAULT_RATIO_MAX == 0.40
    assert load_sources()["default_ratio_max"] == 0.40


def test_full_evidence_zero_defaults_and_class_copy():
    out = EvidenceProvider(now=_NOW).assemble(
        "ETH", "crypto_usdt", coin_data=_COIN_FULL, class_state=_STATE_FULL
    )
    assert out["default_ratio"] == 0.0
    assert out["defaulted"] == []
    # 道/天/地读 coin_data（类级宏观值显式复制进来）；将/法读 system_state
    assert set(out["coin_data"]) == {
        "stablecoin_mcap_bln",
        "policy_sentiment_score",
        "stablecoin_change_rate",
        "cycle4y_t_rel",
        "merrill_phase",
        "liquidity_score",
        "fedfunds_rate",
        "ma200_distance_percentile",
        "atr_percentile",
        "regime",
        "spring_force_score",
        "price_amplitude",
        "ftd_signal",
    }
    for key in ("win_rate", "risk_rules", "backtest_metrics"):
        assert key in out["system_state"]
        assert out["provenance"][key]["scope"] == "class"
        assert out["provenance"][key]["copied_to"] == "ETH"
    # 类级证据每个币一份显式副本，证明不是逐币采集也不是伪造
    assert out["provenance"]["win_rate"]["source"].startswith("11-")


def test_missing_is_defaulted_not_guessed():
    out = EvidenceProvider(now=_NOW).assemble(
        "BTC", "crypto_usdt", coin_data={"ma200_distance_percentile": 0.6}
    )
    # 可用：日历季节性 + ma200（道/地两组共用一键）→ 22 组默认
    assert out["default_ratio"] == pytest.approx(22 / 25, abs=1e-9)
    assert "stablecoin_mcap_bln" in out["defaulted"]
    # 缺失键不得注入 50 或任何替代值
    assert "stablecoin_mcap_bln" not in out["coin_data"]
    assert "stablecoin_mcap_bln" not in out["system_state"]
    assert out["provenance"]["stablecoin_mcap_bln"]["status"] == "default"
    assert out["provenance"]["calendar_seasonality"]["status"] == "available"


def test_stale_evidence_not_used():
    payloads = {
        "18-数据获取中心/data_center.db": {
            "values": {"stablecoin_mcap_bln": 150.0},
            "as_of": (_NOW - timedelta(days=3)).isoformat(),
        }
    }
    out = EvidenceProvider(now=_NOW).assemble("BTC", "crypto_usdt", source_payloads=payloads)
    assert out["provenance"]["stablecoin_mcap_bln"]["status"] == "stale"
    assert "stablecoin_mcap_bln" not in out["coin_data"]


def test_fresh_source_payload_used():
    payloads = {
        "18-数据获取中心/data_center.db": {
            "values": {"stablecoin_mcap_bln": 150.0},
            "as_of": (_NOW - timedelta(hours=1)).isoformat(),
        }
    }
    out = EvidenceProvider(now=_NOW).assemble("BTC", "crypto_usdt", source_payloads=payloads)
    assert out["coin_data"]["stablecoin_mcap_bln"] == 150.0
    assert out["provenance"]["stablecoin_mcap_bln"]["status"] == "available"
    assert out["default_ratio"] == pytest.approx(23 / 25, abs=1e-9)


def test_min_samples_blocks_unreliable_aggregate():
    """将维胜率类：样本不足时不得把 0/小样本当真值。"""
    payloads = {
        "11-易经推理系统/runtime/daily_summary.json": {
            "values": {"win_rate": 0.0, "profit_factor": 0.0},
            "as_of": _NOW.isoformat(),
            "samples": 2,
        }
    }
    out = EvidenceProvider(now=_NOW).assemble("ETH", "crypto_usdt", source_payloads=payloads)
    assert out["provenance"]["win_rate"]["status"] == "insufficient_samples"
    assert "win_rate" not in out["system_state"]


def test_params_version_present_and_deterministic():
    a = EvidenceProvider(now=_NOW).assemble(
        "ETH", "crypto_usdt", coin_data=_COIN_FULL, class_state=_STATE_FULL
    )
    b = EvidenceProvider(now=_NOW).assemble(
        "ETH", "crypto_usdt", coin_data=_COIN_FULL, class_state=_STATE_FULL
    )
    assert a["params_version"] == load_sources()["params_version"]
    assert a["coin_data"] == b["coin_data"]
    assert a["provenance"] == b["provenance"]
