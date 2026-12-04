"""B1: D7 shadow 证据链 — 记录 forecast 与最小阻力路径的方向分歧。

核心诉求：开关 enable_dr_direction_from_hjb 默认 off 时，最小阻力方向 path_dir
不能被静默丢弃，必须落盘，否则永远无法累积切开关的命中率证据。
"""

from __future__ import annotations

import json


def _bare_pipeline():
    """构造不触发 __init__ 的 EvolutionPipeline 实例（仅测纯实例方法）."""
    from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline

    return EvolutionPipeline.__new__(EvolutionPipeline)


def test_direction_from_forecast():
    from dreambuddy_evolution.evolution_pipeline import EvolutionPipeline as EP

    # forecast 末端相对当前价的涨跌，阈值 1%（与 _resolve_dr_direction 一致）
    assert EP._direction_from_forecast(100.0, [100, 102]) == "long"
    assert EP._direction_from_forecast(100.0, [100, 98]) == "short"
    assert EP._direction_from_forecast(100.0, [100, 100.0005]) == "neutral"  # <1%
    assert EP._direction_from_forecast(100.0, []) == "neutral"
    assert EP._direction_from_forecast(100.0, None) == "neutral"


def test_log_writes_divergence_fields(tmp_path, monkeypatch):
    from dreambuddy_evolution import agi_config

    monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: False)
    p = _bare_pipeline()
    ledger = tmp_path / "dr_shadow.jsonl"
    p._log_dr_direction_shadow(
        current_price=100.0,
        forecast_dir="long",
        path_dir="short",
        market_data={"symbol": "BTC"},
        ledger_path=str(ledger),
    )
    assert ledger.exists()
    rec = json.loads(ledger.read_text().strip())
    assert rec["symbol"] == "BTC"
    assert rec["forecast_dir"] == "long"
    assert rec["path_dir"] == "short"
    assert rec["switch_enabled"] is False
    assert rec["agreed"] is False  # long vs short = 分歧
    assert rec["current_price"] == 100.0


def test_log_records_agreement_when_same(tmp_path, monkeypatch):
    from dreambuddy_evolution import agi_config

    monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: True)
    p = _bare_pipeline()
    ledger = tmp_path / "dr_shadow.jsonl"
    p._log_dr_direction_shadow(100.0, "long", "long", {"symbol": "ETH"}, str(ledger))
    rec = json.loads(ledger.read_text().strip())
    assert rec["switch_enabled"] is True
    assert rec["agreed"] is True


def test_log_fail_open_on_unwritable_path(tmp_path, monkeypatch):
    """不可写路径不应抛异常（FAIL-OPEN，不阻塞决策链）."""
    from dreambuddy_evolution import agi_config

    monkeypatch.setattr(agi_config, "get_switch", lambda key, default=False: False)
    p = _bare_pipeline()
    # 传一个目录路径 → open("a") 会抛 IsADirectoryError，必须被吞掉
    p._log_dr_direction_shadow(100.0, "long", "short", {"symbol": "X"}, str(tmp_path))
