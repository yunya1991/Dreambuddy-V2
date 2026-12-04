"""D6 离线验证后的生产接线：exp(-res) 置信度标定."""

from __future__ import annotations

import math


def test_confidence_uses_exp_by_default(monkeypatch):
    from dreambuddy_evolution import agi_config
    from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

    monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: default)
    val = EvolutionPipeline._confidence_from_resistance(0.2)
    assert abs(val - math.exp(-0.2)) < 1e-9


def test_confidence_rolls_back_to_linear_when_switch_off(monkeypatch):
    from dreambuddy_evolution import agi_config
    from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

    monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: False)
    assert abs(EvolutionPipeline._confidence_from_resistance(0.2) - 0.8) < 1e-9
