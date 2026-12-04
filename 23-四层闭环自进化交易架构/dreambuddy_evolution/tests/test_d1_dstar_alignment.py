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
    def test_shift_accumulator_gets_log_path(self, monkeypatch):
        from dreambuddy_evolution import agi_config
        from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

        monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: True)
        pipe = EvolutionPipeline.__new__(EvolutionPipeline)
        pipe._shift_accumulator = None

        acc = pipe._get_shift_accumulator()

        assert acc is not None
        assert acc._log_path is not None
        assert acc._log_path.name == "quality_change_log.jsonl"
