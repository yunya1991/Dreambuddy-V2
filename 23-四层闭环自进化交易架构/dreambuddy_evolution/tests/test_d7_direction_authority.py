"""D7：dr 方向由最小阻力路径决定（开关默认 off）."""

from __future__ import annotations


def test_direction_from_resistance_path():
    from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

    assert EvolutionPipeline._direction_from_resistance_path(100.0, [100, 101]) == "long"
    assert EvolutionPipeline._direction_from_resistance_path(100.0, [100, 99]) == "short"
    assert EvolutionPipeline._direction_from_resistance_path(100.0, [100, 100]) == "neutral"
    assert EvolutionPipeline._direction_from_resistance_path(100.0, []) == "neutral"


def test_resolver_prefers_path_when_switch_on(monkeypatch):
    from dreambuddy_evolution import agi_config
    from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

    monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: True)
    # forecast 向上 2%，路径向下 → D7 应以路径为准
    assert EvolutionPipeline._resolve_dr_direction(100.0, [100, 102], [100, 98]) == "short"


def test_resolver_falls_back_to_forecast_when_switch_off(monkeypatch):
    from dreambuddy_evolution import agi_config
    from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

    monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: False)
    assert EvolutionPipeline._resolve_dr_direction(100.0, [100, 102], [100, 98]) == "long"
