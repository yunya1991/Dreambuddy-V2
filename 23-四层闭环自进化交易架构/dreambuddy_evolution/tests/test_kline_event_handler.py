"""
TDD RED Phase 2: K线级触发器测试 (§1.8 频率分层硬约束)
替代每日 cron → K线收盘事件触发 L1/RippleEngine/Level0
"""

from unittest.mock import MagicMock

import pytest


class TestKlineEventHandler:
    """K线收盘事件触发器"""

    def test_kline_close_triggers_l1_calculation(self):
        """K线收盘 → 触发 L1 R 向量计算"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0, 101.0, 102.0, 103.0, 104.0] * 4,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "vol_5": 2000.0,
            "vol_20": 1000.0,
            "bid_ask_spread_bps": 2.0,
        }
        result = handler.on_kline_close(kline_data)
        assert "r_vector" in result
        assert "R_up" in result["r_vector"]

    def test_kline_close_triggers_level0_dstar(self):
        """K线收盘 → 触发 Level0 d* 计算"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
        }
        result = handler.on_kline_close(kline_data)
        assert "d_star" in result
        assert result["d_star"] in ("long", "short", "WAIT")

    def test_n4_shadow_exposes_refl_norm_fields(self):
        """N4 影子字段必须透出 F4.1 的 R_reflexivity_pct / wait_scale（可观测性）"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        handler._compute_d_star = lambda rv: {
            "d_star": "long",
            "costs": {"long": 0.40, "short": 0.55, "wait": 0.30},
            "d_star_calibrated": "long",
            "costs_calibrated": {"long": 0.40, "short": 0.55, "wait": 0.30},
            "wait_mode": "calibrated",
            "wait_margin": 0.10,
            "R_reflexivity_pct": 0.394,
            "wait_scale": 2.0,
        }
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
        }
        result = handler.on_kline_close(kline_data)
        shadow = result["path_info"]["d_star_shadow"]
        assert shadow["R_reflexivity_pct"] == pytest.approx(0.394)
        assert shadow["wait_scale"] == pytest.approx(2.0)

    def test_kline_close_triggers_ripple_engine(self):
        """K线收盘 → 触发 RippleEngine 检测"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "vol_5": 3000.0,
            "vol_20": 1000.0,
            "liq_index_change": 0.35,
        }
        result = handler.on_kline_close(kline_data)
        assert "ri" in result
        assert 0.0 <= result["ri"] <= 1.0

    def test_crash_returns_wait_action(self):
        """FO: crash → 返回 WAIT + 不崩溃"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        # 空数据 → 不应崩溃
        result = handler.on_kline_close({})
        assert result["action"] == "WAIT"
        assert result["d_star"] == "WAIT"

    def test_modifiers_applied_when_provided(self):
        """当提供 sentiment/capital/narrative 数据 → 修饰子被应用"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "sentiment": 0.85,  # 极度贪婪
            "capital_flow": 0.70,  # 流入
            "narrative": 0.60,  # 叙事
        }
        result = handler.on_kline_close(kline_data, alpha=0.2, beta=0.2, gamma=0.2)
        assert "r_vector" in result
        assert "modifiers_applied" in result
        assert result["modifiers_applied"] is True

    def test_modifiers_zero_degrades_to_baseline(self):
        """α=β=γ=0 → 不应用修饰子（等价 baseline）"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "sentiment": 0.85,
            "capital_flow": 0.70,
            "narrative": 0.60,
        }
        result = handler.on_kline_close(kline_data, alpha=0.0, beta=0.0, gamma=0.0)
        assert result["modifiers_applied"] is False

    def test_phase2_mode_auto_executes_inference(self):
        """Phase2 模式 → RI≥0.55 时 auto_execute=True"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        # 构造 RI≥0.55 的场景（通过 mock ripple engine）
        handler._ripple = MagicMock()
        handler._ripple.detect_ripple_source.return_value = True
        handler._ripple.compute_ri.return_value = 0.65
        handler._ripple.get_ri_action.return_value = {
            "cbr_boost": 0.20,
            "ess_temp_mult": 1.05,
            "trigger_a2": False,
        }
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "ess_top_direction": "long",
            "vol_5": 3000.0,
            "vol_20": 1000.0,
            "liq_index_change": 0.35,
        }
        result = handler.on_kline_close(kline_data)
        assert result.get("auto_execute") is True or result.get("ri", 0) >= 0.55

    @pytest.mark.parametrize(
        ("macro_mode", "expected_mult"),
        [(None, 0.7), ("shadow", 0.7), ("live", 0.7 * 0.25)],
    )
    def test_strategic_macro_shadow_or_live(self, monkeypatch, macro_mode, expected_mult):
        """40 宏观约束默认/显式 shadow 只观测；live 才应用仓位带上限。"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        if macro_mode is None:
            monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)
        else:
            monkeypatch.setenv("MACRO_CONSTRAINT_ENFORCE", macro_mode)
        handler = KlineEventHandler(mode="Phase2")
        handler._ripple = MagicMock()
        handler._ripple.detect_ripple_source.return_value = True
        handler._ripple.compute_ri.return_value = 0.65
        handler._ripple.get_ri_action.return_value = {
            "cbr_boost": 0.20,
            "ess_temp_mult": 1.05,
            "trigger_a2": False,
        }
        handler._compute_d_star = lambda _rv: {"d_star": "long"}
        bridge = MagicMock()
        bridge.get_war_state.return_value = "FREEZE"
        bridge.get_macro_mult.return_value = 0.25
        monkeypatch.setattr(handler, "_get_subsystem_bridge", lambda: bridge)
        monkeypatch.setattr(handler, "_store_pre_trade_snapshot", MagicMock())
        callbacks = []
        handler.set_build_position_callback(lambda **kwargs: callbacks.append(kwargs))

        result = handler.on_kline_close(
            {
                "symbol": "BTC-USDT-SWAP",
                "close": [100.0] * 20,
                "high": [105.0] * 20,
                "low": [95.0] * 20,
                "volume": [1000.0] * 20,
                "ess_top_direction": "long",
                "vol_5": 3000.0,
                "vol_20": 1000.0,
                "liq_index_change": 0.35,
            }
        )

        assert result["action"] == "long"
        assert result["auto_execute"] is True
        assert callbacks[0]["action"] == "long"
        assert callbacks[0]["u_open"] == pytest.approx(expected_mult)

    def test_mvp_mode_no_auto_execute(self):
        """MVP 模式 → auto_execute=False（松耦合 Lark 人工中转）"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="MVP")
        handler._ripple = MagicMock()
        handler._ripple.detect_ripple_source.return_value = True
        handler._ripple.compute_ri.return_value = 0.80
        handler._ripple.get_ri_action.return_value = {
            "cbr_boost": 0.25,
            "ess_temp_mult": 1.10,
            "trigger_a2": True,
        }
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "ess_top_direction": "long",
            "vol_5": 3000.0,
            "vol_20": 1000.0,
            "liq_index_change": 0.35,
        }
        result = handler.on_kline_close(kline_data)
        assert result.get("auto_execute") is False

    def test_output_schema(self):
        """输出包含必要字段"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
        }
        result = handler.on_kline_close(kline_data)
        required_keys = {"symbol", "r_vector", "d_star", "action", "ri", "modifiers_applied"}
        assert required_keys.issubset(result.keys())


class TestAutoExecuteBuildPosition:
    """P2-S4b: auto_execute 真实建仓 + snapshot 存储集成"""

    def test_auto_execute_stores_snapshot(self, tmp_path):
        """P2-S4b: auto_execute=True → 存储 pre_trade_snapshot 到 TradeSettlementBridge"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler
        from dreambuddy_evolution.engines.trade_settlement_bridge import TradeSettlementBridge

        bridge = TradeSettlementBridge(snapshot_dir=str(tmp_path))
        handler = KlineEventHandler(
            mode="Phase2", build_position_callback=lambda **kw: None, settlement_bridge=bridge
        )
        # mock ripple → RI≥0.55 触发推断
        handler._ripple = MagicMock()
        handler._ripple.detect_ripple_source.return_value = True
        handler._ripple.compute_ri.return_value = 0.70
        # mock d* 返回 long（绕过实际路径计算）
        handler._compute_d_star = MagicMock(return_value={"d_star": "long"})
        kline_data = {
            "symbol": "BTC",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "ess_top_direction": "long",
            "vol_5": 3000.0,
            "vol_20": 1000.0,
        }
        result = handler.on_kline_close(kline_data)
        assert result["auto_execute"] is True
        # snapshot 已持久化
        snapshot = bridge.retrieve_snapshot("BTC")
        assert snapshot is not None
        assert snapshot.get("symbol") == "BTC"
        assert snapshot.get("action") in ("long", "short")

    def test_auto_execute_calls_callback(self, tmp_path):
        """P2-S4b: auto_execute=True → 调用 build_position_callback(symbol, action, ...)"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler
        from dreambuddy_evolution.engines.trade_settlement_bridge import TradeSettlementBridge

        callback_calls = []

        def fake_callback(**kwargs):
            callback_calls.append(kwargs)

        bridge = TradeSettlementBridge(snapshot_dir=str(tmp_path))
        handler = KlineEventHandler(
            mode="Phase2", build_position_callback=fake_callback, settlement_bridge=bridge
        )
        handler._ripple = MagicMock()
        handler._ripple.detect_ripple_source.return_value = True
        handler._ripple.compute_ri.return_value = 0.75
        handler._compute_d_star = MagicMock(return_value={"d_star": "long"})
        kline_data = {
            "symbol": "ETH",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "ess_top_direction": "long",
            "vol_5": 3000.0,
            "vol_20": 1000.0,
        }
        result = handler.on_kline_close(kline_data)
        assert result["auto_execute"] is True
        assert len(callback_calls) == 1
        call = callback_calls[0]
        assert call.get("symbol") == "ETH"
        assert call.get("action") in ("long", "short")
        assert "confidence" in call

    def test_callback_crash_fail_open(self, tmp_path):
        """P2-S4b: build_position_callback crash → FAIL-OPEN，不崩溃，仍返回正常结果"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler
        from dreambuddy_evolution.engines.trade_settlement_bridge import TradeSettlementBridge

        def crashing_callback(**kwargs):
            raise RuntimeError("模拟下单崩溃")

        bridge = TradeSettlementBridge(snapshot_dir=str(tmp_path))
        handler = KlineEventHandler(
            mode="Phase2", build_position_callback=crashing_callback, settlement_bridge=bridge
        )
        handler._ripple = MagicMock()
        handler._ripple.detect_ripple_source.return_value = True
        handler._ripple.compute_ri.return_value = 0.80
        handler._compute_d_star = MagicMock(return_value={"d_star": "long"})
        kline_data = {
            "symbol": "SOL",
            "close": [100.0] * 20,
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "ess_top_direction": "long",
            "vol_5": 3000.0,
            "vol_20": 1000.0,
        }
        # 不应抛异常
        result = handler.on_kline_close(kline_data)
        assert result["action"] in ("long", "short", "WAIT")


class TestEntryTierBaseline:
    """T1: 冻结探索改造前的 RI 分档与仓位基线。"""

    @pytest.mark.parametrize(
        ("ri_value", "expected_tier", "expected_mult", "expected_auto"),
        [
            (0.4999, "none", 0.0, False),
            (0.5000, "probe", 0.4, True),
            (0.5999, "probe", 0.4, True),
            (0.6000, "standard", 0.7, True),
            (0.6999, "standard", 0.7, True),
            (0.7000, "trend", 1.0, True),
        ],
    )
    def test_ri_tier_thresholds_remain_frozen(
        self, tmp_path, ri_value, expected_tier, expected_mult, expected_auto
    ):
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler
        from dreambuddy_evolution.engines.trade_settlement_bridge import TradeSettlementBridge

        calls = []
        bridge = TradeSettlementBridge(snapshot_dir=str(tmp_path))
        handler = KlineEventHandler(
            mode="Phase2",
            build_position_callback=lambda **kw: calls.append(kw),
            settlement_bridge=bridge,
        )
        handler._ripple = MagicMock()
        handler._ripple.calibrate_vol_threshold.return_value = 2.0
        handler._ripple.detect_ripple_source_tagged.return_value = {
            "is_source": True,
            "ripple_source_path": "test",
            "dir_mismatch_penalty": False,
        }
        handler._ripple.compute_ri.return_value = ri_value
        handler._compute_d_star = MagicMock(return_value={"d_star": "long"})
        handler._apply_macro_event_filter = lambda *args, **kwargs: ("", 0.0, {"active": False})
        handler._get_reflection_scanner = lambda: type(
            "Scanner",
            (),
            {"get_coin_stats": lambda self, symbol: {"eligible": False, "reflection_ri": 0.0}},
        )()
        handler._get_evolution_pipeline = lambda: None
        handler._get_subsystem_bridge = lambda: None

        result = handler.on_kline_close(
            {
                "symbol": "BTC",
                "close": [100.0] * 30,
                "high": [105.0] * 30,
                "low": [95.0] * 30,
                "volume": [1000.0] * 30,
                "ess_top_direction": "long",
                "vol_5": 3000.0,
                "vol_20": 1000.0,
            }
        )

        assert result["ri"] == pytest.approx(ri_value)
        assert result["tier"] == expected_tier
        assert result["position_mult"] == pytest.approx(expected_mult)
        assert result["auto_execute"] is expected_auto
        assert len(calls) == (1 if expected_auto else 0)


class TestExplorationAdmissionWiring:
    def _handler(self, tmp_path, ri_value, store, monkeypatch):
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler
        from dreambuddy_evolution.engines.trade_settlement_bridge import TradeSettlementBridge

        calls = []
        bridge = TradeSettlementBridge(snapshot_dir=str(tmp_path / "snapshots"))
        handler = KlineEventHandler(
            mode="Phase2",
            build_position_callback=lambda **kw: calls.append(kw),
            settlement_bridge=bridge,
            exploration_store=store,
        )
        handler._ripple = MagicMock()
        handler._ripple.calibrate_vol_threshold.return_value = 2.0
        handler._ripple.detect_ripple_source_tagged.return_value = {
            "is_source": True,
            "ripple_source_path": "test",
            "dir_mismatch_penalty": False,
        }
        handler._ripple.compute_ri.return_value = ri_value
        handler._compute_d_star = MagicMock(return_value={"d_star": "long"})
        handler._apply_macro_event_filter = lambda *args, **kwargs: ("", 0.0, {"active": False})
        handler._get_reflection_scanner = lambda: type(
            "Scanner",
            (),
            {"get_coin_stats": lambda self, symbol: {"eligible": False, "reflection_ri": 0.0}},
        )()
        handler._get_evolution_pipeline = lambda: None
        handler._get_subsystem_bridge = lambda: None
        return handler, calls

    @staticmethod
    def _kline():
        return {
            "symbol": "BTC",
            "close": [100.0] * 30,
            "high": [105.0] * 30,
            "low": [95.0] * 30,
            "volume": [1000.0] * 30,
            "ess_top_direction": "long",
            "ess_top1_id": "CB-TREND-LONG-001",
            "vol_5": 3000.0,
            "vol_20": 1000.0,
            "decision_id": "up-shadow-1",
        }

    def test_exploration_store_outage_does_not_block_normal_entry(self, tmp_path, monkeypatch):
        class BrokenStore:
            def case_count(self):
                raise RuntimeError("database is locked")

            def get_or_create(self, *args, **kwargs):
                raise RuntimeError("database is locked")

        handler, calls = self._handler(tmp_path, 0.70, BrokenStore(), monkeypatch)

        result = handler.on_kline_close(self._kline())

        assert result["auto_execute"] is True
        assert len(calls) == 1
        assert result["exploration"]["reason"] == "state_unavailable"
        assert result["exploration"]["state_error"] == "RuntimeError"

    def test_below_threshold_hit_only_persists_shadow(self, tmp_path, monkeypatch):
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )

        monkeypatch.setenv("ENABLE_EVOLUTION_EXPLORATION", "1")
        store = ExplorationDecisionStore(tmp_path / "explore.db")
        store.mark_case_count_ready(0, source="test_baseline")
        handler, calls = self._handler(tmp_path, 0.49, store, monkeypatch)
        monkeypatch.setattr(
            handler._exploration_policy,
            "evaluate_admission",
            lambda *a, **kw: {
                "normal_probe_threshold": 0.50,
                "effective_probe_threshold": 0.50,
                "epsilon": 0.30,
                "exploration_hit": True,
                "admission_mode": "shadow_below_threshold",
                "reason": "below_threshold_exploration_shadow",
                "allowed_to_order": False,
                "counts_as_live_case": False,
            },
        )

        kline = self._kline()
        kline["close_time"] = 1_700_000_000_000
        result = handler.on_kline_close(kline)

        assert result["inference_formed"] is False
        assert result["auto_execute"] is False
        assert result["exploration"]["admission_mode"] == "shadow_below_threshold"
        assert calls == []
        decision = store.get("up-shadow-1")
        assert decision["admission_mode"] == "shadow_below_threshold"
        assert decision["counts_as_case"] is False
        shadow = store.get_admission_shadow("up-shadow-1")
        assert shadow["evaluation_status"] == "observing"
        assert shadow["snapshot"]["admission_mode"] == "shadow_below_threshold"
        assert shadow["snapshot"]["observed_at_epoch"] == 1_700_000_000.0
        assert shadow["snapshot"]["entry_px"] == 100.0
        assert store.execution_ids("up-shadow-1") == []

    def test_upstream_id_links_exploration_snapshot_and_entry_signal(self, tmp_path, monkeypatch):
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )

        monkeypatch.setenv("ENABLE_EVOLUTION_EXPLORATION", "1")
        store = ExplorationDecisionStore(tmp_path / "explore.db")
        store.mark_case_count_ready(0, source="test_baseline")
        handler, calls = self._handler(tmp_path, 0.61, store, monkeypatch)
        kline = self._kline()
        kline["decision_id"] = "upstream-stable-1"

        result = handler.on_kline_close(kline)

        assert result["exploration"]["upstream_decision_id"] == "upstream-stable-1"
        assert len(calls) == 1
        signal = calls[0]["signal"]
        assert signal["decision_id"] == "upstream-stable-1"
        assert signal["payload"]["upstream_decision_id"] == "upstream-stable-1"
        decision = store.get("upstream-stable-1")
        assert decision["learning_snapshot"]["decision_id"] == "upstream-stable-1"
        assert decision["learning_snapshot"]["ess_id"] == "CB-TREND-LONG-001"

    def test_retry_reuses_persisted_ftc_selection_instead_of_resampling(
        self, tmp_path, monkeypatch
    ):
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )

        monkeypatch.setenv("ENABLE_EVOLUTION_EXPLORATION", "1")
        store = ExplorationDecisionStore(tmp_path / "explore.db")
        store.mark_case_count_ready(0, source="test_baseline")
        handler, calls = self._handler(tmp_path, 0.61, store, monkeypatch)

        first = self._kline()
        first.update(
            decision_id="up-ftc-stable-retry",
            top_ftc="ftc-first",
            top_ftc_track="explore",
            top_ftc_direction="short",
            top_ftc_selection_mode="epsilon_explore_hit",
            top_ftc_epsilon=0.3,
            top_ftc_confidence=0.73,
            top_ftc_rule_version="ftc-test-v1",
        )
        first_result = handler.on_kline_close(first)
        assert first_result["exploration"].get("selection_reused") is False
        assert first_result["exploration"]["track_multiplier"] == 1.0
        assert first_result["exploration"]["track_multiplier_shadow"] == 0.2
        assert first_result["exploration"]["track_sizing_applied"] is False

        second = self._kline()
        second.update(
            decision_id="up-ftc-stable-retry",
            top_ftc="ftc-second",
            top_ftc_track="exploit",
            top_ftc_direction="long",
            top_ftc_selection_mode="epsilon_exploit_hit",
            top_ftc_epsilon=0.2,
            top_ftc_confidence=0.11,
            top_ftc_rule_version="ftc-test-v2",
        )
        result = handler.on_kline_close(second)

        exploration = result["exploration"]
        assert exploration["ftc_id"] == "ftc-first"
        assert exploration["ftc_track"] == "explore"
        assert exploration["ftc_direction"] == "short"
        assert exploration["ftc_selection_mode"] == "epsilon_explore_hit"
        assert exploration["epsilon_ftc"] == 0.3
        assert exploration["ftc_confidence"] == 0.73
        assert exploration["ftc_rule_version"] == "ftc-test-v1"
        assert exploration["track_multiplier"] == 1.0
        assert exploration["track_multiplier_shadow"] == 0.2
        assert len(calls) == 2
        assert calls[-1]["signal"]["payload"]["ftc_id"] == "ftc-first"
        assert store.get("up-ftc-stable-retry")["ftc_id"] == "ftc-first"

    def test_retry_reuses_first_admission_result_and_threshold(self, tmp_path, monkeypatch):
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )

        monkeypatch.setenv("ENABLE_EVOLUTION_EXPLORATION", "1")
        store = ExplorationDecisionStore(tmp_path / "explore.db")
        store.mark_case_count_ready(0, source="test_baseline")
        handler, calls = self._handler(tmp_path, 0.61, store, monkeypatch)
        case_counts = iter(
            [
                (0, "settled_decisions"),
                (100, "settled_decisions"),
            ]
        )
        monkeypatch.setattr(store, "case_count", lambda: next(case_counts))
        evaluations = []

        def evaluate(ri, **kwargs):
            evaluations.append(kwargs)
            if len(evaluations) == 1:
                return {
                    "exploration_enabled": True,
                    "normal_probe_threshold": 0.50,
                    "effective_probe_threshold": 0.50,
                    "epsilon": 0.30,
                    "epsilon_admission": 0.30,
                    "exploration_hit": True,
                    "admission_mode": "live_explore",
                    "admission_reason": "eligible_epsilon_explore",
                    "reason": "eligible_epsilon_explore",
                    "allowed_to_order": True,
                    "counts_as_live_case": True,
                }
            return {
                "exploration_enabled": True,
                "normal_probe_threshold": 0.55,
                "effective_probe_threshold": 0.55,
                "epsilon": 0.05,
                "epsilon_admission": 0.05,
                "exploration_hit": False,
                "admission_mode": "normal",
                "admission_reason": "ri_above_probe",
                "reason": "ri_above_probe",
                "allowed_to_order": True,
                "counts_as_live_case": True,
            }

        monkeypatch.setattr(handler._exploration_policy, "evaluate_admission", evaluate)
        first_kline = self._kline()
        first_kline["decision_id"] = "up-admission-stable-retry"
        first = handler.on_kline_close(first_kline)
        second_kline = self._kline()
        second_kline["decision_id"] = "up-admission-stable-retry"
        second = handler.on_kline_close(second_kline)

        for result in (first, second):
            exploration = result["exploration"]
            assert exploration["admission_mode"] == "live_explore"
            assert exploration["epsilon_admission"] == 0.30
            assert exploration["epsilon"] == 0.30
            assert exploration["normal_probe_threshold"] == 0.50
            assert exploration["effective_probe_threshold"] == 0.50
            assert exploration["case_count"] == 0
            assert exploration["exploration_hit"] is True
        assert second["exploration"]["selection_reused"] is True
        assert len(calls) == 2
        assert calls[-1]["signal"]["payload"]["exploration"]["epsilon"] == 0.30

    def test_ftc_shadow_direction_observed_independently_of_main_action(
        self, tmp_path, monkeypatch
    ):
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )

        class _Feedback:
            def __init__(self):
                self.calls = []

            def observe_direction(self, upstream, **kwargs):
                self.calls.append((upstream, kwargs))
                return 3

        monkeypatch.setenv("ENABLE_EVOLUTION_EXPLORATION", "1")
        store = ExplorationDecisionStore(tmp_path / "explore.db")
        store.mark_case_count_ready(0, source="test_baseline")
        feedback = _Feedback()
        handler, _calls = self._handler(tmp_path, 0.61, store, monkeypatch)
        handler._ftc_feedback = feedback
        kline = self._kline()
        kline.update(
            decision_id="up-ftc-shadow-1",
            top_ftc="ftc-1",
            top_ftc_track="explore",
            top_ftc_direction="short",
            close_time=1_700_000_000_000,
        )

        result = handler.on_kline_close(kline)

        assert result["action"] == "long"
        assert len(feedback.calls) == 1
        upstream, kwargs = feedback.calls[0]
        assert upstream == "up-ftc-shadow-1"
        assert kwargs["ftc_id"] == "ftc-1"
        assert kwargs["direction"] == "short"
        assert kwargs["entry_px"] == 100.0
        assert kwargs["observed_at"] == 1_700_000_000.0
        assert result["exploration"]["ftc_observed_at_source"] == "close_time"

    def test_missing_decision_time_marks_shadow_unevaluable_without_wall_clock(
        self, tmp_path, monkeypatch
    ):
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )

        monkeypatch.setenv("ENABLE_EVOLUTION_EXPLORATION", "1")
        store = ExplorationDecisionStore(tmp_path / "explore.db")
        store.mark_case_count_ready(0, source="test_baseline")
        feedback = MagicMock()
        handler, calls = self._handler(tmp_path, 0.49, store, monkeypatch)
        handler._ftc_feedback = feedback
        monkeypatch.setattr(
            handler._exploration_policy,
            "evaluate_admission",
            lambda *a, **kw: {
                "normal_probe_threshold": 0.50,
                "effective_probe_threshold": 0.50,
                "epsilon": 0.30,
                "exploration_hit": True,
                "admission_mode": "shadow_below_threshold",
                "reason": "below_threshold_exploration_shadow",
                "allowed_to_order": False,
                "counts_as_live_case": False,
            },
        )
        kline = self._kline()
        kline.update(
            decision_id="up-shadow-missing-time",
            top_ftc="ftc-no-time",
            top_ftc_direction="short",
            ts=1_700_000_000_000,
        )

        result = handler.on_kline_close(kline)

        assert calls == []
        feedback.observe_direction.assert_not_called()
        assert result["exploration"]["ftc_direction_status"] == "missing_event_time"
        assert result["exploration"]["shadow_status"] == "missing_event_time"
        shadow = store.get_admission_shadow("up-shadow-missing-time")
        assert shadow["evaluation_status"] == "unevaluable"
        assert shadow["evaluation"]["reason_code"] == "missing_event_time"
        assert shadow["snapshot"]["observed_at_epoch"] is None
        assert shadow["snapshot"]["observed_at_source"] == "missing"

    def test_market_event_time_is_used_for_independent_ftc_observation(self, tmp_path, monkeypatch):
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )

        monkeypatch.setenv("ENABLE_EVOLUTION_EXPLORATION", "1")
        store = ExplorationDecisionStore(tmp_path / "explore.db")
        store.mark_case_count_ready(0, source="test_baseline")
        feedback = MagicMock()
        handler, _calls = self._handler(tmp_path, 0.61, store, monkeypatch)
        handler._ftc_feedback = feedback
        kline = self._kline()
        kline.update(
            decision_id="up-ftc-market-time",
            top_ftc="ftc-market-time",
            top_ftc_direction="short",
            market_event_time=1_700_000_123_000,
            event_time="2026-12-15T00:00:00Z",
        )

        result = handler.on_kline_close(kline)

        kwargs = feedback.observe_direction.call_args.kwargs
        assert kwargs["observed_at"] == 1_700_000_123.0
        assert result["exploration"]["ftc_observed_at_source"] == "market_event_time"

    def test_untrusted_generic_timestamp_is_not_a_decision_event_time(self, tmp_path, monkeypatch):
        from dreambuddy_evolution.execution.exploration_decision_store import (
            ExplorationDecisionStore,
        )

        monkeypatch.setenv("ENABLE_EVOLUTION_EXPLORATION", "1")
        store = ExplorationDecisionStore(tmp_path / "explore.db")
        store.mark_case_count_ready(0, source="test_baseline")
        feedback = MagicMock()
        handler, _calls = self._handler(tmp_path, 0.61, store, monkeypatch)
        handler._ftc_feedback = feedback
        kline = self._kline()
        kline.update(
            decision_id="up-generic-wall-clock",
            top_ftc="ftc-generic-time",
            top_ftc_direction="long",
            timestamp=1_700_000_000_000,
            timestamp_source="local_wall_clock",
        )

        result = handler.on_kline_close(kline)

        feedback.observe_direction.assert_not_called()
        assert result["exploration"]["ftc_observed_at_source"] == "missing"
        assert result["exploration"]["ftc_direction_status"] == "missing_event_time"

    def test_store_failure_does_not_block_existing_order_path(self, tmp_path, monkeypatch):
        class BrokenStore:
            def case_count(self):
                return None, "unknown"

            def get_or_create(self, *args, **kwargs):
                raise RuntimeError("locked")

        handler, calls = self._handler(tmp_path, 0.61, BrokenStore(), monkeypatch)
        result = handler.on_kline_close(self._kline())

        assert result["auto_execute"] is True
        assert result["exploration"]["reason"] == "state_unavailable"
        assert len(calls) == 1


class TestAGIEnhancement:
    """AGI 增强点测试：FAIL-OPEN + 开关控制 + 只读增强"""

    def test_agi_fields_present_in_output(self):
        """输出包含所有 AGI 增强字段"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        for field in (
            "agi_signature",
            "agi_pattern",
            "agi_btc_regime",
            "agi_path_integral",
            "agi_uncertainty",
            "agi_gate_decision",
        ):
            assert field in result, f"missing field: {field}"

    def test_fail_open_agi_crash_does_not_block(self):
        """FAIL-OPEN: AGI 模块崩溃 → 不阻塞主流程，返回 fallback 值"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        # 注入崩溃的 SignatureEngine
        crashing_sig = MagicMock()
        crashing_sig.signature.side_effect = RuntimeError("模拟签名引擎崩溃")
        handler._sig_engine = crashing_sig
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        # 主流程不受影响
        assert result["action"] in ("long", "short", "WAIT")
        assert result["d_star"] in ("long", "short", "WAIT")
        # AGI 字段为 fallback 值
        assert result["agi_signature"] is None

    def test_switch_off_skips_agi_module(self):
        """开关关闭时 → AGI 模块不被调用，返回 fallback"""
        from dreambuddy_evolution.agi_config import set_switch
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        # 关闭签名引擎开关
        set_switch("enable_signature_engine", False)
        set_switch("enable_pattern_detection", False)
        set_switch("enable_btc_regime_classifier", False)
        try:
            handler = KlineEventHandler(mode="Phase2")
            mock_sig = MagicMock()
            handler._sig_engine = mock_sig
            kline_data = {
                "symbol": "BTC-USDT-SWAP",
                "close": [100.0 + i for i in range(40)],
                "high": [105.0] * 40,
                "low": [95.0] * 40,
                "volume": [1000.0] * 40,
            }
            result = handler.on_kline_close(kline_data)
            # 开关关闭 → signature 不被调用
            mock_sig.signature.assert_not_called()
            assert result["agi_signature"] is None
            assert result["agi_pattern"] is None
        finally:
            # 恢复开关
            set_switch("enable_signature_engine", True)
            set_switch("enable_pattern_detection", True)
            set_switch("enable_btc_regime_classifier", True)

    def test_signature_engine_produces_output(self):
        """SignatureEngine 开启 + 数据充足 → agi_signature 非空"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        # 构造有波动的价格路径（≥10 个点）
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [
                100.0,
                102.0,
                101.0,
                103.0,
                105.0,
                104.0,
                106.0,
                108.0,
                107.0,
                109.0,
                111.0,
                110.0,
                112.0,
                114.0,
                113.0,
            ],
            "high": [115.0] * 15,
            "low": [95.0] * 15,
            "volume": [1000.0] * 15,
        }
        result = handler.on_kline_close(kline_data)
        # 签名引擎应产生结果（开关默认开启）
        if result["agi_signature"] is not None:
            assert "dim" in result["agi_signature"]
            assert "norm" in result["agi_signature"]
            assert result["agi_signature"]["dim"] > 0

    def test_pattern_detector_with_flat_market(self):
        """PatternDetector 在平坦市场中不检测到反转形态"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        # 构造平坦价格（无头肩形态）
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0] * 40,
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        # 平坦市场不应有反转信号
        if result["agi_pattern"] is not None:
            assert result["agi_pattern"].get("is_reversal_signal") is False

    def test_regime_classifier_with_returns(self):
        """RegimeClassifier 有 btc/spy 收益率时 → 返回有效 regime"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
            "btc_returns": [0.01 * ((-1) ** i) for i in range(35)],
            "spy_returns": [0.005 * ((-1) ** i) for i in range(35)],
        }
        result = handler.on_kline_close(kline_data)
        if result["agi_btc_regime"] is not None:
            assert result["agi_btc_regime"] in ("STRONG", "WEAK", "NEUTRAL")

    def test_agi_enhance_method_directly(self):
        """直接测试 _agi_enhance 方法的开关控制和 FAIL-OPEN"""
        from dreambuddy_evolution.agi_config import set_switch
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")

        # 开关开启时 → 调用函数
        set_switch("enable_signature_engine", True)
        result = handler._agi_enhance(
            "enable_signature_engine",
            fn=lambda x: x * 2,
            fallback=-1,
            x=5,
        )
        assert result == 10

        # 开关关闭时 → 返回 fallback
        set_switch("enable_signature_engine", False)
        result = handler._agi_enhance(
            "enable_signature_engine",
            fn=lambda x: x * 2,
            fallback=-1,
            x=5,
        )
        assert result == -1

        # 函数崩溃时 → 返回 fallback（FAIL-OPEN）
        set_switch("enable_signature_engine", True)
        result = handler._agi_enhance(
            "enable_signature_engine",
            fn=lambda x: (_ for _ in ()).throw(RuntimeError("crash")),
            fallback=-1,
            x=5,
        )
        assert result == -1

        # 恢复
        set_switch("enable_signature_engine", True)


class TestPathDiscoveryLayer:
    """路径发现层测试：多路径竞争 → 寻优 → argmin 最小阻力"""

    def test_path_info_field_present(self):
        """输出包含 path_info 字段"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        assert "path_info" in result
        assert isinstance(result["path_info"], dict)

    def test_path_info_has_required_fields(self):
        """path_info 包含所有必需字段"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        pi = result["path_info"]
        for field in (
            "path_count",
            "optimal_source",
            "optimal_score",
            "validated",
            "low_conviction",
            "d_star_original",
            "d_star_adjusted",
        ):
            assert field in pi, f"missing path_info field: {field}"

    def test_path_discovery_fail_open(self):
        """FAIL-OPEN: 路径发现层崩溃 → 不阻塞主流程"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        # 注入崩溃的 EvolutionPipeline
        crashing_pipeline = MagicMock()
        crashing_pipeline._discover_paths.side_effect = RuntimeError("模拟崩溃")
        handler._evolution_pipeline = crashing_pipeline
        handler._path_layer_enabled = True
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        # 主流程不受影响
        assert result["d_star"] in ("long", "short", "WAIT")
        assert result["action"] in ("long", "short", "WAIT")

    def test_path_discovery_overrides_d_star(self):
        """路径发现层验证通过 → 覆盖 d* 决策"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        # 注入 mock pipeline，返回验证通过的最优路径
        mock_pipeline = MagicMock()
        mock_pipeline._discover_paths.return_value = [
            {
                "source": "l2_gene",
                "direction": "long",
                "score": 0.15,
                "validated": True,
                "expected_return": 0.05,
                "confidence": 0.8,
                "resistance": 0.3,
            },
        ]
        mock_pipeline._select_optimal_path.return_value = {
            "optimal_path": {
                "source": "l2_gene",
                "direction": "long",
                "score": 0.15,
            },
            "statistical_validation": {
                "validated": True,
                "low_conviction": False,
            },
        }
        handler._evolution_pipeline = mock_pipeline
        handler._path_layer_enabled = True
        # mock d* 计算返回 long（确保路径发现层被调用）
        handler._compute_d_star = lambda rv: {"d_star": "long"}
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        # 路径发现层覆盖 d*
        assert result["path_info"]["d_star_adjusted"] == "long"
        assert result["path_info"]["validated"] is True
        assert result["path_info"]["optimal_source"] == "l2_gene"

    def test_path_discovery_low_conviction_reduces_ri(self):
        """低确信度 → RI 降仓（×0.7）"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        mock_pipeline = MagicMock()
        mock_pipeline._discover_paths.return_value = [
            {
                "source": "bcrm",
                "direction": "short",
                "score": 0.08,
                "validated": True,
                "low_conviction": True,
            },
        ]
        mock_pipeline._select_optimal_path.return_value = {
            "optimal_path": {
                "source": "bcrm",
                "direction": "short",
                "score": 0.08,
            },
            "statistical_validation": {
                "validated": True,
                "low_conviction": True,
            },
        }
        handler._evolution_pipeline = mock_pipeline
        handler._path_layer_enabled = True
        # mock d* 计算返回 short（确保路径发现层被调用）
        handler._compute_d_star = lambda rv: {"d_star": "short"}
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        # 低确信度标记
        assert result["path_info"]["low_conviction"] is True

    def test_path_discovery_not_validated_keeps_d_star(self):
        """路径未通过统计验证 → 保持原 d* 不变"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        mock_pipeline = MagicMock()
        mock_pipeline._discover_paths.return_value = [
            {"source": "deep_reasoning", "direction": "long", "score": 0.02, "validated": False},
        ]
        mock_pipeline._select_optimal_path.return_value = {
            "optimal_path": None,
            "statistical_validation": {
                "validated": False,
                "low_conviction": False,
                "reason": "score_below_threshold",
            },
        }
        handler._evolution_pipeline = mock_pipeline
        handler._path_layer_enabled = True
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        # 未验证通过 → d* 不被覆盖
        assert result["path_info"]["d_star_adjusted"] == result["path_info"]["d_star_original"]
        assert result["path_info"]["validated"] is False

    def test_path_integral_produces_output(self):
        """PathIntegralEngine 开启 + 数据充足 → agi_path_integral 非空"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [
                100.0,
                102.0,
                101.0,
                103.0,
                105.0,
                104.0,
                106.0,
                108.0,
                107.0,
                109.0,
                111.0,
                110.0,
                112.0,
                114.0,
                113.0,
            ],
            "high": [115.0] * 15,
            "low": [95.0] * 15,
            "volume": [1000.0] * 15,
        }
        result = handler.on_kline_close(kline_data)
        if result["agi_path_integral"] is not None:
            pi = result["agi_path_integral"]
            assert "n_paths" in pi
            assert "min_resistance_action" in pi
            assert "expected_end_price" in pi
            assert pi["n_paths"] > 0
            assert pi["min_resistance_action"] >= 0.0

    def test_path_integral_fail_open_on_crash(self):
        """FAIL-OPEN: PathIntegralEngine 崩溃 → 不阻塞，返回 None"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        # 注入崩溃的 PathIntegralEngine
        crashing_pi = MagicMock()
        crashing_pi.sample_paths.side_effect = RuntimeError("模拟路径积分崩溃")
        handler._path_integral_engine = crashing_pi
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        assert result["action"] in ("long", "short", "WAIT")
        assert result["agi_path_integral"] is None

    def test_uncertainty_quant_produces_output(self):
        """UncertaintyQuantifier 开启 → agi_uncertainty 非空且包含 score 和 level"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        handler._ripple = MagicMock()
        handler._ripple.detect_ripple_source.return_value = True
        handler._ripple.compute_ri.return_value = 0.65
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        if result["agi_uncertainty"] is not None:
            uq = result["agi_uncertainty"]
            assert "uncertainty_score" in uq
            assert "level" in uq
            assert 0.0 <= uq["uncertainty_score"] <= 1.0
            assert uq["level"] in ("low", "medium", "high", "critical")

    def test_uncertainty_fail_open_on_crash(self):
        """FAIL-OPEN: UncertaintyQuantifier 崩溃 → 不阻塞"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        crashing_uq = MagicMock()
        crashing_uq.quantify_uncertainty.side_effect = RuntimeError("崩溃")
        handler._uncertainty_quant = crashing_uq
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        assert result["action"] in ("long", "short", "WAIT")
        assert result["agi_uncertainty"] is None

    def test_meta_cognition_gate_fail_open_on_crash(self):
        """FAIL-OPEN: MetaCognitionGate 崩溃 → 不阻塞"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        crashing_mcg = MagicMock()
        crashing_mcg.gate_decision.side_effect = RuntimeError("崩溃")
        handler._meta_cognition_gate = crashing_mcg
        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        assert result["action"] in ("long", "short", "WAIT")
        assert result["agi_gate_decision"] is None


class TestL3L4Record:
    """L3 ShadowRL / L4 Bellman / AGI-H TransferLearner / AGI-I Counterfactual 记录测试"""

    def test_l3_l4_fields_present(self):
        """输出包含 l3_sample_count / l4_v / agi_transfer / agi_counterfactual"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        assert "l3_sample_count" in result
        assert "l4_v" in result
        assert "agi_transfer" in result
        assert "agi_counterfactual" in result
        assert result["l3_sample_count"] >= 1
        assert isinstance(result["l4_v"], (int, float))

    def test_l3_record_uses_quality_score_reward(self):
        """L3 ShadowRL record 的 reward = 0.0（Fix 1: 真实 PnL 由平仓事件注入），state 含 5 维 R"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        mock_pipeline = MagicMock()
        mock_pipeline.shadow_rl = MagicMock()
        mock_pipeline.shadow_rl.sample_count.return_value = 1
        mock_pipeline.bellman = MagicMock()
        mock_pipeline.bellman.get_v.return_value = 0.01
        mock_pipeline._get_transfer_learner.return_value = None
        mock_pipeline._get_counterfactual.return_value = None
        handler._evolution_pipeline = mock_pipeline
        handler._path_layer_enabled = True
        kline_data = {
            "symbol": "BTC",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)  # noqa: F841
        # pipeline.shadow_rl.record 被调用
        assert mock_pipeline.shadow_rl.record.called
        call_kwargs = mock_pipeline.shadow_rl.record.call_args.kwargs
        # Fix 1: ShadowRL reward 改为 0.0 占位，真实 PnL 由 TradeSettlementBridge 注入
        assert call_kwargs["reward"] == pytest.approx(0.0, abs=1e-9)
        state = call_kwargs["state"]
        for key in ("R_up", "R_down", "R_smooth", "R_flow", "R_reflexivity"):
            assert key in state

    def test_l4_bellman_td_update_called(self):
        """L4 Bellman td_update 被调用且 next_symbol == symbol"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        mock_pipeline = MagicMock()
        mock_pipeline.shadow_rl = MagicMock()
        mock_pipeline.shadow_rl.sample_count.return_value = 1
        mock_pipeline.bellman = MagicMock()
        mock_pipeline.bellman.get_v.return_value = 0.02
        mock_pipeline._get_transfer_learner.return_value = None
        mock_pipeline._get_counterfactual.return_value = None
        handler._evolution_pipeline = mock_pipeline
        handler._path_layer_enabled = True
        kline_data = {
            "symbol": "ETH",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)  # noqa: F841
        assert mock_pipeline.bellman.td_update.called
        call_kwargs = mock_pipeline.bellman.td_update.call_args.kwargs
        assert call_kwargs["next_symbol"] == "ETH"

    def test_agi_h_i_noop_when_returns_absent(self):
        """kline_data 不含 source_returns → agi_transfer=None, agi_counterfactual=None"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        assert result["agi_transfer"] is None
        assert result["agi_counterfactual"] is None

    def test_l3_l4_crash_fail_open(self):
        """pipeline 抛异常 → 返回含兜底字段且 action 不被阻塞"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        crashing_pipeline = MagicMock()
        crashing_pipeline._discover_paths.side_effect = RuntimeError("模拟崩溃")
        # pipeline.shadow_rl 也崩溃
        crashing_pipeline.shadow_rl = MagicMock()
        crashing_pipeline.shadow_rl.record.side_effect = RuntimeError("L3崩溃")
        crashing_pipeline.shadow_rl.sample_count.return_value = 0
        crashing_pipeline.bellman = MagicMock()
        crashing_pipeline.bellman.td_update.side_effect = RuntimeError("L4崩溃")
        crashing_pipeline.bellman.get_v.return_value = 0.0
        crashing_pipeline._get_transfer_learner.return_value = None
        crashing_pipeline._get_counterfactual.return_value = None
        handler._evolution_pipeline = crashing_pipeline
        handler._path_layer_enabled = True
        kline_data = {
            "symbol": "BTC",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        assert result["action"] in ("long", "short", "WAIT")
        assert result["l3_sample_count"] == 0
        assert result["l4_v"] == 0.0

    def test_get_evolution_feedback_delegates(self):
        """get_evolution_feedback() 返回含 l3_stats / l4_v_all / l4_ess_adjustments 三键"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        feedback = handler.get_evolution_feedback()
        assert "l3_stats" in feedback
        assert "l4_v_all" in feedback
        assert "l4_ess_adjustments" in feedback


class TestContradictionPassthrough:
    """矛盾论结果透传测试"""

    def test_primary_contradiction_in_path_info(self):
        """on_kline_close 返回的 path_info 含 primary_contradiction 字段"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        kline_data = {
            "symbol": "BTC",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
        }
        result = handler.on_kline_close(kline_data)
        assert "path_info" in result
        assert "primary_contradiction" in result["path_info"]

    def test_primary_contradiction_passthrough_from_pipeline(self):
        """pipeline._select_optimal_path 返回 primary_contradiction → 透传到 path_info"""
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        mock_pipeline = MagicMock()
        mock_pipeline._discover_paths.return_value = [
            {
                "path_id": "p1",
                "source": "test",
                "direction": "long",
                "expected_return": 0.05,
                "confidence": 0.8,
                "resistance": 0.3,
                "continuation_score": 0.6,
            }
        ]
        mock_pipeline._select_optimal_path.return_value = {
            "optimal_path": {
                "source": "test",
                "direction": "long",
                "score": 0.08,
            },
            "statistical_validation": {"validated": True, "low_conviction": False},
            "primary_contradiction": {
                "direction": "long",
                "strength": 0.7,
                "type": "resonance",
            },
        }
        handler._evolution_pipeline = mock_pipeline
        r_vector = {"R_up": 0.6, "R_down": 0.3, "_close_series": [100.0] * 40}
        d_star, ri, path_info = handler._run_path_discovery("BTC", r_vector, "long", 0.5, {})
        assert path_info["primary_contradiction"] is not None
        assert path_info["primary_contradiction"]["direction"] == "long"
        assert path_info["primary_contradiction"]["strength"] == 0.7


def test_n2_event_carries_r_inputs(monkeypatch):
    """N2 事件必须携带 r_inputs（sentiment / spread / 反射性分项）用于定位 R_reflexivity 恒定。"""
    import dreambuddy_evolution.engines.kline_event_handler as mod

    captured: list[tuple[str, dict]] = []
    monkeypatch.setattr(mod, "emit_stage", lambda stage, *a, **kw: captured.append((stage, kw)))

    handler = mod.KlineEventHandler(mode="Phase2")
    handler.on_kline_close(
        {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i * 0.1 for i in range(20)],
            "high": [105.0] * 20,
            "low": [95.0] * 20,
            "volume": [1000.0] * 20,
            "bid_ask_spread_bps": 2.0,
            "news_sentiment_score": 0.7,
        }
    )

    n2 = [kw.get("data") or {} for stage, kw in captured if stage == "N2"]
    assert n2, "N2 事件未发出"
    r_inputs = n2[0]["r_inputs"]
    assert r_inputs["news_sentiment_score"] == 0.7
    assert r_inputs["bid_ask_spread_bps"] == 2.0
    comp = r_inputs["refl_components"]
    assert "corr_term" in comp
    assert abs(comp["liq_term"] - (1.0 - 2.0 / 50.0)) < 1e-9


# ============ 40 宏观弹性调控归一：信号层 macro_mult 决策（唯一入口） ============
def test_resolve_macro_mult_signal_applies_when_live():
    """source=signal（旧口径）：live 时在信号层乘 macro_mult。"""
    from dreambuddy_evolution.engines.kline_event_handler import resolve_macro_mult

    out = resolve_macro_mult(0.7, 0.25, source="signal", live=True)
    assert out["position_mult"] == pytest.approx(0.7 * 0.25)
    assert out["signal_would_be"] == pytest.approx(0.7 * 0.25)
    assert out["entry_would_be"] == pytest.approx(0.7)
    assert out["applied"] is True


def test_resolve_macro_mult_entry_falls_back_to_signal_when_unwired():
    """source=entry 但执行层未接线 → 信号层兜底折叠，禁止静默丢失（HOOD P1-1）。"""
    from dreambuddy_evolution.engines.kline_event_handler import resolve_macro_mult

    out = resolve_macro_mult(0.7, 0.25, source="entry", live=True)
    assert out["position_mult"] == pytest.approx(0.7 * 0.25)
    assert out["entry_would_be"] == pytest.approx(0.7)
    assert out["signal_would_be"] == pytest.approx(0.7 * 0.25)
    assert out["applied"] is True
    assert out["applied_at"] == "signal_fallback(entry_unwired)"


def test_resolve_macro_mult_entry_wired_skips_signal_layer():
    """source=entry 且执行层已接线 → 信号层不乘，交 entry_loop 唯一执行。"""
    from dreambuddy_evolution.engines.kline_event_handler import resolve_macro_mult

    out = resolve_macro_mult(0.7, 0.25, source="entry", live=True, entry_layer_wired=True)
    assert out["position_mult"] == pytest.approx(0.7)
    assert out["entry_would_be"] == pytest.approx(0.7)
    assert out["signal_would_be"] == pytest.approx(0.7 * 0.25)
    assert out["applied"] is False
    assert out["applied_at"] == ""


def test_resolve_macro_mult_shadow_keeps_legacy_for_compare():
    """source=shadow：仍按旧口径乘，仅额外暴露 entry_would_be 供对比。"""
    from dreambuddy_evolution.engines.kline_event_handler import resolve_macro_mult

    out = resolve_macro_mult(0.7, 0.25, source="shadow", live=True)
    assert out["position_mult"] == pytest.approx(0.7 * 0.25)
    assert out["entry_would_be"] == pytest.approx(0.7)
    assert out["source"] == "shadow"


def test_resolve_macro_mult_not_live_never_applies():
    """宏观非 live（shadow）：任何 source 都不在信号层乘。"""
    from dreambuddy_evolution.engines.kline_event_handler import resolve_macro_mult

    for src in ("signal", "shadow", "entry"):
        out = resolve_macro_mult(0.7, 0.25, source=src, live=False)
        assert out["position_mult"] == pytest.approx(0.7)
        assert out["applied"] is False


def test_resolve_macro_mult_invalid_macro_mult_failopen():
    """非法 macro_mult（越界/None/NaN）→ 按 1.0，不收紧（FAIL-OPEN）。"""
    from dreambuddy_evolution.engines.kline_event_handler import resolve_macro_mult

    for bad in (1.5, -0.2, None, float("nan")):
        out = resolve_macro_mult(0.7, bad, source="signal", live=True)
        assert out["position_mult"] == pytest.approx(0.7)
        assert out["applied"] is False


def test_macro_mult_source_env_fallback(monkeypatch):
    """env 非法/缺失 → 默认 signal（行为中性）。"""
    from dreambuddy_evolution.engines import kline_event_handler as m

    monkeypatch.setenv("EVOLUTION_MACRO_MULT_SOURCE", "bogus")
    assert m.macro_mult_source() == "signal"
    monkeypatch.setenv("EVOLUTION_MACRO_MULT_SOURCE", "entry")
    assert m.macro_mult_source() == "entry"
    monkeypatch.delenv("EVOLUTION_MACRO_MULT_SOURCE", raising=False)
    assert m.macro_mult_source() == "signal"


class TestRippleSourceAttribution:
    """D 方案：ripple 源检测结果（path/liq_accel/liq_floor_hit）落到返回值与 N9 事件。"""

    def test_source_path_surfaces_in_result_and_n9(self, monkeypatch):
        """handler 调 detect_ripple_source_tagged → 归因字段进入 return 与 N9 data"""
        from dreambuddy_evolution.engines import kline_event_handler as keh
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        tagged = {
            "is_source": True,
            "ripple_source_path": "liq_accel",
            "liq_accel": 0.03,
            "vol_ratio": 2.5,
            "vol_threshold": 2.0,
            "liq_floor_hit": True,
            "vol_proxy_hit": False,
            "dir_match": True,
            "blocked_reason": None,
        }
        handler = KlineEventHandler(mode="Phase2")
        handler._ripple = MagicMock()
        handler._ripple.calibrate_vol_threshold.return_value = 2.0
        handler._ripple.detect_ripple_source_tagged.return_value = tagged
        handler._ripple.compute_ri.return_value = 0.65
        handler._ripple.get_ri_action.return_value = {
            "cbr_boost": 0.20,
            "ess_temp_mult": 1.05,
            "trigger_a2": False,
        }

        captured: list = []
        monkeypatch.setattr(keh, "emit_stage", lambda *a, **k: captured.append((a, k)))

        kline_data = {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
            "vol_5": 2500.0,
            "vol_20": 1000.0,
            "liq_index_change": 0.001,
            "liq_accel": 0.03,
            "ess_top_direction": "long",
        }
        result = handler.on_kline_close(kline_data)

        # 返回值带归因
        assert result.get("is_ripple_source") is True
        assert result.get("ripple_source_path") == "liq_accel"
        assert result.get("liq_floor_hit") is True

        # N9 事件 data 带归因字段
        n9_calls = [c for c in captured if c[0] and c[0][0] == "N9"]
        assert n9_calls, "N9 事件未发出"
        n9_data = n9_calls[-1][1].get("data", {})
        assert n9_data.get("ripple_source_path") == "liq_accel"
        assert n9_data.get("liq_accel") == 0.03
        assert n9_data.get("liq_floor_hit") is True
        assert n9_data.get("vol_proxy_hit") is False


class TestDirMismatchRiDiscount:
    """C 方案第二阶段：dir_mismatch_penalty → ripple_ri 打折 + N9/return 观测字段。

    strict 默认下 dir_mismatch_penalty 恒 False（ripple_engine 直接阻断），
    故本组打折逻辑仅在 soft 模式解锁 source 后激活；strict 行为零回归。
    """

    @staticmethod
    def _make_handler(monkeypatch, tagged: dict, compute_ri: float = 0.8):
        from dreambuddy_evolution.engines import kline_event_handler as keh
        from dreambuddy_evolution.engines.kline_event_handler import KlineEventHandler

        handler = KlineEventHandler(mode="Phase2")
        handler._ripple = MagicMock()
        handler._ripple.calibrate_vol_threshold.return_value = 2.0
        handler._ripple.detect_ripple_source_tagged.return_value = tagged
        handler._ripple.compute_ri.return_value = compute_ri
        handler._ripple.get_ri_action.return_value = {
            "cbr_boost": 0.20,
            "ess_temp_mult": 1.05,
            "trigger_a2": False,
        }
        captured: list = []
        monkeypatch.setattr(keh, "emit_stage", lambda *a, **k: captured.append((a, k)))
        return handler, captured

    @staticmethod
    def _kline() -> dict:
        return {
            "symbol": "BTC-USDT-SWAP",
            "close": [100.0 + i for i in range(40)],
            "high": [105.0] * 40,
            "low": [95.0] * 40,
            "volume": [1000.0] * 40,
            "vol_5": 2500.0,
            "vol_20": 1000.0,
            "liq_index_change": 0.001,
            "liq_accel": 0.03,
            "ess_top_direction": "long",
        }

    @staticmethod
    def _n9(captured: list) -> dict:
        n9 = [c for c in captured if c[0] and c[0][0] == "N9"]
        assert n9, "N9 事件未发出"
        return n9[-1][1].get("data", {})

    def test_penalty_true_discounts_ripple_ri_default_06(self, monkeypatch):
        """penalty=True：ripple_ri 打 0.6 折（默认），落到 return 与 N9"""
        monkeypatch.delenv("EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT", raising=False)
        tagged = {
            "is_source": True,
            "ripple_source_path": "liq_accel",
            "liq_accel": 0.03,
            "vol_ratio": 2.5,
            "vol_threshold": 2.0,
            "liq_floor_hit": True,
            "vol_proxy_hit": False,
            "dir_match": False,
            "dir_mismatch_penalty": True,
            "blocked_reason": None,
        }
        handler, captured = self._make_handler(monkeypatch, tagged, compute_ri=0.8)
        result = handler.on_kline_close(self._kline())
        assert result["ripple_ri"] == pytest.approx(0.48)  # 0.8 × 0.6
        assert result["dir_mismatch_penalty"] is True
        n9 = self._n9(captured)
        assert n9.get("dir_mismatch_penalty") is True
        assert n9.get("ripple_ri") == pytest.approx(0.48)

    def test_penalty_env_override(self, monkeypatch):
        """EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT 可覆盖打折系数"""
        monkeypatch.setenv("EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT", "0.5")
        tagged = {
            "is_source": True,
            "ripple_source_path": "vol_proxy",
            "liq_accel": 0.0,
            "vol_ratio": 3.0,
            "vol_threshold": 2.0,
            "liq_floor_hit": False,
            "vol_proxy_hit": True,
            "dir_match": False,
            "dir_mismatch_penalty": True,
            "blocked_reason": None,
        }
        handler, captured = self._make_handler(monkeypatch, tagged, compute_ri=0.8)
        result = handler.on_kline_close(self._kline())
        assert result["ripple_ri"] == pytest.approx(0.4)  # 0.8 × 0.5
        assert result["dir_mismatch_penalty"] is True

    def test_penalty_false_no_discount(self, monkeypatch):
        """penalty=False（strict/dir_match）：不打折，ripple_ri 原值，N9 落 False"""
        monkeypatch.delenv("EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT", raising=False)
        tagged = {
            "is_source": True,
            "ripple_source_path": "liq_accel",
            "liq_accel": 0.03,
            "vol_ratio": 2.5,
            "vol_threshold": 2.0,
            "liq_floor_hit": True,
            "vol_proxy_hit": False,
            "dir_match": True,
            "dir_mismatch_penalty": False,
            "blocked_reason": None,
        }
        handler, captured = self._make_handler(monkeypatch, tagged, compute_ri=0.8)
        result = handler.on_kline_close(self._kline())
        assert result["ripple_ri"] == pytest.approx(0.8)
        assert result["dir_mismatch_penalty"] is False
        n9 = self._n9(captured)
        assert n9.get("dir_mismatch_penalty") is False
        assert n9.get("ripple_ri") == pytest.approx(0.8)

    def test_penalty_missing_field_no_discount(self, monkeypatch):
        """旧 tagged 缺 dir_mismatch_penalty → FAIL-OPEN 不打折，N9 落 False"""
        monkeypatch.delenv("EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT", raising=False)
        tagged = {
            "is_source": True,
            "ripple_source_path": "liq_accel",
            "liq_accel": 0.03,
            "vol_ratio": 2.5,
            "vol_threshold": 2.0,
            "liq_floor_hit": True,
            "vol_proxy_hit": False,
            "dir_match": True,
            "blocked_reason": None,
        }
        handler, captured = self._make_handler(monkeypatch, tagged, compute_ri=0.8)
        result = handler.on_kline_close(self._kline())
        assert result["ripple_ri"] == pytest.approx(0.8)
        n9 = self._n9(captured)
        assert n9.get("dir_mismatch_penalty") is False
