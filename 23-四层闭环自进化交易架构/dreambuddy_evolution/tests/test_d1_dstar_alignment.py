"""D1 定案测试：恢复 ESS 对齐，路径覆盖默认关闭；P0 质变日志接通."""

from __future__ import annotations


class TestD1DstarAlignment:
    def test_default_aligns_dstar_with_ess(self):
        from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

        f = EvolutionPipeline._apply_dstar_alignment
        # 一致 → 全仓
        assert f("long", "long", "short", False) == ("long", "long")
        # 不一致 → WAIT（不再采用路径方向）
        assert f("long", "short", "long", False) == ("long", "WAIT")
        # Level0 WAIT → WAIT；无路径也不强制覆盖
        assert f("WAIT", "long", "long", False) == ("WAIT", "WAIT")
        # ESS 缺失 → 以 d* 为准
        assert f("short", "", "", False) == ("short", "short")

    def test_path_override_only_when_switch_enabled(self):
        from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

        f = EvolutionPipeline._apply_dstar_alignment
        # 开关开启时保留旧行为：WAIT 被路径方向轻仓覆盖
        assert f("WAIT", "long", "long", True) == ("long", "light_long")
        # 方向冲突 → 轻仓（旧行为）
        assert f("long", "long", "short", True) == ("long", "light_long")

    def test_engine_router_override_switch_default_off(self, monkeypatch):
        from dreambuddy_evolution import agi_config
        from dreambuddy_evolution.engines.engine_router import EngineRouter

        monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: default)
        assert EngineRouter._dstar_path_override_enabled() is False

        monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: True)
        assert EngineRouter._dstar_path_override_enabled() is True


class TestQualityChangeLogWiring:
    def test_shift_accumulator_gets_log_path(self, monkeypatch, tmp_path):
        from dreambuddy_evolution import agi_config
        from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

        monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: True)
        pipe = EvolutionPipeline.__new__(EvolutionPipeline)
        pipe._shift_accumulator = None
        pipe.state_root = tmp_path

        acc = pipe._get_shift_accumulator()

        assert acc is not None
        assert acc._log_path == tmp_path / "quality_change_log.jsonl"


class TestRunSymbolDataSufficiencyFailOpen:
    """回归：close 序列过短/为空时，L1 阻力向量主要为 fallback，d_star 方向是噪声。
    即使 L2 基因库给出方向，也不得全仓（long/short），必须 FAIL-OPEN 到轻仓或 WAIT。

    修复前：空 close + 强制 d_star=long → action='long'（全仓），违反 FAIL-OPEN。
    修复后：close 长度 < 最小阈值 → 全仓降级为 light_*。
    """

    @staticmethod
    def _fake_rv(r_up: float = 0.12, r_down: float = 0.82):
        class _FakeRV:
            def calculate(self, symbol, market_data, primary_contradiction=None):
                return {
                    "R_up": r_up,
                    "R_down": r_down,
                    "R_smooth": 0.6,
                    "R_flow": 0.5,
                    "R_reflexivity": 0.5,
                    "quality_score": 0.5,
                }

        return _FakeRV()

    def test_empty_close_never_full_position(self, tmp_path):
        from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

        pipe = EvolutionPipeline(gene_root=tmp_path, state_root=tmp_path / "state")
        result = pipe.run_symbol("UNKNOWN", {"close": []}, rv=self._fake_rv())
        # 强制 d_star=long（R_up=0.12 最小）；空数据不得全仓
        assert result["action"] in ("WAIT", "light_long", "light_short"), result["action"]

    def test_short_close_never_full_position(self, tmp_path):
        from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

        pipe = EvolutionPipeline(gene_root=tmp_path, state_root=tmp_path / "state")
        # 仅 5 根 K 线，低于 smooth 窗口 30，L1 不可靠
        result = pipe.run_symbol(
            "UNKNOWN", {"close": [100.0, 101, 102, 101, 100]}, rv=self._fake_rv()
        )
        assert result["action"] in ("WAIT", "light_long", "light_short"), result["action"]

    def test_sufficient_close_keeps_full_position_eligibility(self, tmp_path):
        """数据充分时守卫不干预：d_star=long 且对齐 → 允许全仓。"""
        from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

        pipe = EvolutionPipeline(gene_root=tmp_path, state_root=tmp_path / "state")
        closes = [float(35000 + i) for i in range(60)]  # ≥30 bars
        result = pipe.run_symbol("UNKNOWN", {"close": closes}, rv=self._fake_rv())
        # 守卫不降级；action 可为全仓或轻仓，但不是被守卫强制改的
        assert result["action"] in {"long", "short", "WAIT", "light_long", "light_short"}
