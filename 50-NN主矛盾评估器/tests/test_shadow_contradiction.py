"""SPEC-M5 A3：矛盾影子统计测试（开关默认关、字段完整、FAIL-OPEN）。"""

from __future__ import annotations

import json

import pytest
from tools import shadow_contradiction as sc


def _write(path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def artifacts_dir(tmp_path):
    d = tmp_path / "40"
    d.mkdir()
    _write(
        d / "cycle_state.json",
        {
            "real_cycle": {"last_change": "down", "state": "cutting"},
            "technical_anchor": {"assets": {"a": {"above": True}}, "regime": "bull"},
        },
    )
    _write(
        d / "sector_transmission.json",
        {
            "layers": {"L1_anchor": ["BTC/USDT"], "L2_major": ["ETH/USDT"]},
            "assets": {
                "BTC/USDT": {"layer": "L1_anchor", "momentum_3m_pct": 5.0},
                "ETH/USDT": {"layer": "L2_major", "momentum_3m_pct": 10.0},
            },
            "layer_median_momentum_3m_pct": {"L1_anchor": 5.0, "L2_major": 10.0},
            "transmission": {"state": "expanding", "meme_vs_major_gap_pct": -7.0},
        },
    )
    _write(
        d / "resonance_matrix.json",
        {
            "assets": {
                "ETH/USDT": {
                    "corr0": 0.9,
                    "lag_profile": [0.9, 0.4],
                    "beta": 1.2,
                    "down_corr": 1.0,
                    "granger_p": 0.01,
                }
            }
        },
    )
    _write(
        d / "washout_verdicts.json",
        {
            "verdicts": {
                "BTC/USDT": {"label": "unknown", "confidence": 0.0, "asset_class": "crypto"},
                "ETH/USDT": {"label": "weakness", "confidence": 0.7, "asset_class": "crypto"},
            }
        },
    )
    return d


@pytest.fixture
def bus_state(tmp_path):
    p = tmp_path / "bus_state.json"
    _write(
        p,
        {
            "signals": [
                {
                    "signal_id": "sig-eth-d1",
                    "source": "11-bcrm-tactical",
                    "symbol": "ETH-USDT-SWAP",
                    "direction": "short",
                    "confidence": 0.8,
                    "horizon": "hours",
                    "payload": {"dimension_hint": "D1"},
                }
            ]
        },
    )
    return p


def test_disabled_does_not_write(tmp_path, artifacts_dir, bus_state, monkeypatch):
    monkeypatch.delenv(sc.ENV_FLAG, raising=False)
    out = tmp_path / "contradiction_stats.json"
    result = sc.run(artifacts_dir, bus_state, out)
    assert result["status"] == "skipped"
    assert not out.exists()


def test_stats_fields_complete(tmp_path, artifacts_dir, bus_state, monkeypatch):
    monkeypatch.setenv(sc.ENV_FLAG, "1")
    out = tmp_path / "contradiction_stats.json"
    result = sc.run(artifacts_dir, bus_state, out)

    assert result["status"] == "ok"
    assert out.exists()
    stats = json.loads(out.read_text(encoding="utf-8"))
    for key in (
        "generated_at",
        "window",
        "decisions",
        "dimension_count_hist",
        "conflict_rate",
        "washout_coverage",
        "washout_insufficient_ohlcv",
        "by_asset_class",
        "degraded",
    ):
        assert key in stats

    assert stats["decisions"] == 2
    # BTC 只有 D1 达阈值；ETH 有 D1 + washout(weakness)
    assert stats["dimension_count_hist"].get("2") == 1
    # ETH 宏微观 D1 反向 → 冲突率 1/2
    assert stats["conflict_rate"] == 0.5
    # washout：BTC unknown，ETH weakness → 1/2
    assert stats["washout_coverage"] == 0.5
    assert stats["by_asset_class"]["crypto"]["symbols"] == 2
    assert "washout_unknown" in stats["degraded"]


def test_fail_open_writes_degraded(tmp_path, artifacts_dir, bus_state, monkeypatch):
    monkeypatch.setenv(sc.ENV_FLAG, "1")

    def _boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(sc, "build_stats", _boom)
    out = tmp_path / "contradiction_stats.json"
    result = sc.run(artifacts_dir, bus_state, out)

    assert result["status"] == "degraded"
    assert out.exists()
    stats = json.loads(out.read_text(encoding="utf-8"))
    assert "shadow_contradiction_error" in stats["degraded"]


def test_washout_insufficient_ohlcv_gap(tmp_path, artifacts_dir, bus_state, monkeypatch):
    """insufficient_ohlcv 标的被 coverage 剔除 → 单列为覆盖率缺口指标，且不改 coverage 口径。"""
    monkeypatch.setenv(sc.ENV_FLAG, "1")
    wf = artifacts_dir / "washout_verdicts.json"
    payload = json.loads(wf.read_text(encoding="utf-8"))
    payload["verdicts"]["ASML/USDT"] = {"asset_class": "us_stock", "error": "insufficient_ohlcv"}
    wf.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    out = tmp_path / "contradiction_stats.json"
    result = sc.run(artifacts_dir, bus_state, out)
    assert result["status"] == "ok"
    stats = json.loads(out.read_text(encoding="utf-8"))

    # 数据缺口可观测：1 个标的被 coverage 剔除
    assert stats["washout_insufficient_ohlcv"] == 1
    # coverage 口径不变：仍只统计有 label 的 BTC(unknown)+ETH(weakness) → 0.5
    assert stats["washout_coverage"] == 0.5
