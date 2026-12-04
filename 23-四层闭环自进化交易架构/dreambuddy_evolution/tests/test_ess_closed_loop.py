"""ESS 生产闭环测试 — 归因(snapshot) / entry 写回 / 双轨隔离 / 幂等 / L4 合并.

用户确认口径（2026-12-04）:
1. ESS 双轨分离: entry → ess，exit → ess_exit
2. 写回 delta 用 ReflectionEngine 的 ess_delta（不是 pnl*0.1）
3. L4 Bellman get_ess_adjustment 本期接入 entry 同组合
4. 空 combo_id 必须 fail-open 跳过，不回退 top 组合
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest


def _read_library(root):
    path = root / "strategy_combinations" / "library.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _find_combo(root, combo_id):
    for c in _read_library(root):
        if c.get("combo_id") == combo_id:
            return c
    raise AssertionError(f"combo {combo_id} not found")


def _make_trade_rec(decision_id="dec-test-1", pnl=10.0, pnl_pct=0.02):
    return SimpleNamespace(
        inst_id="BTC-USDT-SWAP",
        direction="long",
        entry_price=50000.0,
        exit_price=51000.0,
        pnl=pnl,
        pnl_pct=pnl_pct,
        entry_time="2026-12-04T00:00:00Z",
        exit_time="2026-12-04T01:00:00Z",
        exit_reason="take_profit",
        confidence=0.8,
        decision_id=decision_id,
    )


class TestSnapshotAttribution:
    """Phase 0: snapshot 必须携带可归因的 ess_id / cluster_id / decision_id."""

    def test_store_pre_trade_snapshot_carries_attribution(self, tmp_path):
        from dreambuddy_evolution.engines.result_aggregator import ResultAggregator
        from dreambuddy_evolution.engines.trade_settlement_bridge import TradeSettlementBridge

        bridge = TradeSettlementBridge(snapshot_dir=str(tmp_path))
        agg = ResultAggregator(
            settlement_bridge=bridge,
            router=SimpleNamespace(_last_dimension_predictions={}),
        )

        decision_id = agg.store_pre_trade_snapshot(
            "BTC",
            "long",
            "long",
            "long",
            0.7,
            1.0,
            ess_id="CB-TREND-LONG-001",
            cluster_id="C-1",
        )

        assert decision_id
        snap = bridge.retrieve_snapshot("BTC")
        assert snap is not None
        assert snap["ess_id"] == "CB-TREND-LONG-001"
        assert snap["cluster_id"] == "C-1"
        assert snap["decision_id"] == decision_id

    def test_decision_id_flows_into_entry_signal(self):
        """snapshot 的 decision_id 必须与最终 FinalDecisionSignal 一致（可逐单对齐）."""
        from dreambuddy_evolution.engines.result_aggregator import ResultAggregator

        calls = []
        agg = ResultAggregator(
            build_position_callback=lambda **kw: calls.append(kw),
            router=SimpleNamespace(_last_dimension_predictions={}),
        )

        agg.trigger_build_position(
            "BTC",
            "long",
            "long",
            0.7,
            1.0,
            "standard",
            decision_id="dec-fixed-001",
        )

        assert len(calls) == 1
        assert calls[0]["signal"]["decision_id"] == "dec-fixed-001"


class TestEntryEssWriteback:
    """Phase 1/3: 平仓后用 ReflectionEngine ess_delta 写回 entry 组合，并合入 L4."""

    @pytest.fixture
    def provider(self, tmp_gene_dir):
        from dreambuddy_evolution.adapters.ess_provider import ESSDirectionProvider

        return ESSDirectionProvider(gene_root=str(tmp_gene_dir), min_sample=0)

    def _make_bridge(self, tmp_path, provider, pipeline=None):
        from dreambuddy_evolution.engines.trade_settlement_bridge import TradeSettlementBridge

        return TradeSettlementBridge(
            snapshot_dir=str(tmp_path),
            pipeline=pipeline,
            ess_provider=provider,
        )

    def _store_snapshot(self, bridge, ess_id="CB-TREND-LONG-001"):
        bridge.store_snapshot(
            "BTC",
            {
                "symbol": "BTC",
                "u_open": 0.1,
                "action": "long",
                "level0_dstar": "long",
                "ess_dir": "long",
                "cbr_top1_outcome": "TP",
                "cluster_id": "C-1",
                "ess_id": ess_id,
                "cbr_sim": 0.8,
            },
        )

    def test_entry_writeback_uses_reflection_delta(self, tmp_path, provider, tmp_gene_dir):
        bridge = self._make_bridge(tmp_path, provider)
        self._store_snapshot(bridge)

        result = bridge.on_trade_settled(_make_trade_rec())

        assert result["entry_ess_updated"] is True
        # TP + CS=1.0 → ReflectionEngine delta = +0.05
        assert result["ess_delta"] == pytest.approx(0.05)
        combo = _find_combo(tmp_gene_dir, "CB-TREND-LONG-001")
        assert combo["ess"] == pytest.approx(0.5 + 0.05)
        assert combo["n_samples"] == 1
        # 双轨隔离: exit 轨不能被 entry 写回污染
        assert "ess_exit" not in combo or combo.get("ess_exit") == 0.5

    def test_empty_ess_id_fail_open_no_top_fallback(self, tmp_path, provider, tmp_gene_dir):
        """空 ess_id → 跳过写回，绝不写 top 组合."""
        before = _read_library(tmp_gene_dir)
        bridge = self._make_bridge(tmp_path, provider)
        self._store_snapshot(bridge, ess_id="")

        result = bridge.on_trade_settled(_make_trade_rec())

        assert result["entry_ess_updated"] is False
        assert _read_library(tmp_gene_dir) == before

    def test_l4_bellman_adjustment_merged(self, tmp_path, provider, tmp_gene_dir):
        class _Bellman:
            def get_ess_adjustment(self, symbol, regime=None):
                return 0.02

        pipeline = SimpleNamespace(bellman=_Bellman())
        bridge = self._make_bridge(tmp_path, provider, pipeline=pipeline)
        self._store_snapshot(bridge)

        result = bridge.on_trade_settled(_make_trade_rec())

        assert result["l4_adjustment"] == pytest.approx(0.02)
        combo = _find_combo(tmp_gene_dir, "CB-TREND-LONG-001")
        # 0.5 + 0.05(reflection) + 0.02(L4)
        assert combo["ess"] == pytest.approx(0.57)


class TestEssProviderWriteContract:
    """update_ess: 严格归因 + trade_id 幂等 + 双轨隔离."""

    def test_empty_combo_id_returns_false(self, tmp_gene_dir):
        from dreambuddy_evolution.adapters.ess_provider import ESSDirectionProvider

        provider = ESSDirectionProvider(gene_root=str(tmp_gene_dir), min_sample=0)
        assert provider.update_ess(ess_delta=0.05, combo_id="", ess_type="entry") is False

    def test_unknown_combo_id_returns_false_without_fallback(self, tmp_gene_dir):
        from dreambuddy_evolution.adapters.ess_provider import ESSDirectionProvider

        before = _read_library(tmp_gene_dir)
        provider = ESSDirectionProvider(gene_root=str(tmp_gene_dir), min_sample=0)
        assert (
            provider.update_ess(ess_delta=0.05, combo_id="CB-NOT-EXIST", ess_type="entry") is False
        )
        assert _read_library(tmp_gene_dir) == before

    def test_trade_id_idempotent(self, tmp_gene_dir):
        from dreambuddy_evolution.adapters.ess_provider import ESSDirectionProvider

        provider = ESSDirectionProvider(gene_root=str(tmp_gene_dir), min_sample=0)
        cid = "CB-TREND-LONG-001"
        assert provider.update_ess(0.05, combo_id=cid, ess_type="entry", trade_id="t-1") is True
        assert provider.update_ess(0.05, combo_id=cid, ess_type="entry", trade_id="t-1") is True

        combo = _find_combo(tmp_gene_dir, cid)
        assert combo["n_samples"] == 1
        assert combo["ess"] == pytest.approx(0.55)

    def test_exit_track_isolated(self, tmp_gene_dir):
        from dreambuddy_evolution.adapters.ess_provider import ESSDirectionProvider

        provider = ESSDirectionProvider(gene_root=str(tmp_gene_dir), min_sample=0)
        cid = "CB-TREND-LONG-001"
        provider.update_ess(0.05, combo_id=cid, ess_type="entry")
        provider.update_ess(0.02, combo_id=cid, ess_type="exit")

        combo = _find_combo(tmp_gene_dir, cid)
        assert combo["ess"] == pytest.approx(0.55)
        assert combo["ess_exit"] == pytest.approx(0.52)
        assert combo["n_samples"] == 1
        assert combo["n_samples_exit"] == 1
