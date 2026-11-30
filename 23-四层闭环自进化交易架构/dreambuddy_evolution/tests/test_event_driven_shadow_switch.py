"""29 事件影子注入 23 的 AGI 开关（enable_event_driven_shadow）。

口径（2026-12-01 用户确认）：
    * 29 事件注入 23 仅允许影子/模拟作用，且**默认关闭**；
    * 关闭时不得构造 29 EventDrivenStrategy、不得写 event_driven_state.json；
    * `ENABLE_EVENT_DRIVEN_SHADOW=1` 可临时恢复，便于回滚与对比；
    * 开关判定失败一律 FAIL-OPEN 到「关闭」（宁可不注入）。

本文件为 RED 阶段：开关不存在时默认仍会写文件 → 测试失败。
"""

from __future__ import annotations  # noqa: I001

import json

from dreambuddy_evolution.engines.event_receiver import EventReceiver

KLINE = {"symbol": "BTC", "close": [100.0, 101.0, 102.0]}


class _FakeSignal:
    def to_dict(self) -> dict:
        return {"signal": "long", "strength": 0.8, "reason": "test"}


class _FakeStrategy:
    def evaluate(self, kline_data: dict) -> _FakeSignal:
        return _FakeSignal()


class _FakeRouter:
    def __init__(self) -> None:
        self.calls = 0

    def get_event_driven_strategy(self) -> _FakeStrategy:
        self.calls += 1
        return _FakeStrategy()


def _receiver(router=None) -> EventReceiver:
    return EventReceiver(router=router or _FakeRouter())


# ================================================================
# A. 默认关闭
# ================================================================


def test_switch_default_false():
    from dreambuddy_evolution.agi_config import AGI_SWITCHES

    assert AGI_SWITCHES["enable_event_driven_shadow"] is False


def test_default_off_skips_strategy_and_file(tmp_path, monkeypatch):
    state_path = tmp_path / "event_driven_state.json"
    monkeypatch.setenv("EVENT_DRIVEN_STATE_PATH", str(state_path))
    monkeypatch.delenv("ENABLE_EVENT_DRIVEN_SHADOW", raising=False)
    router = _FakeRouter()

    _receiver(router).write_event_driven_state(KLINE, {"d_star": "long"})

    assert not state_path.exists()
    assert router.calls == 0


# ================================================================
# B. 显式开启后恢复
# ================================================================


def test_env_enabled_writes_state(tmp_path, monkeypatch):
    state_path = tmp_path / "event_driven_state.json"
    monkeypatch.setenv("EVENT_DRIVEN_STATE_PATH", str(state_path))
    monkeypatch.setenv("ENABLE_EVENT_DRIVEN_SHADOW", "1")
    router = _FakeRouter()

    _receiver(router).write_event_driven_state(KLINE, {"d_star": "long"})

    assert router.calls == 1
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    assert payload["signal"]["signal"] == "long"
    assert payload["mode"] == "shadow"


def test_env_disabled_explicit(tmp_path, monkeypatch):
    state_path = tmp_path / "event_driven_state.json"
    monkeypatch.setenv("EVENT_DRIVEN_STATE_PATH", str(state_path))
    monkeypatch.setenv("ENABLE_EVENT_DRIVEN_SHADOW", "0")

    _receiver().write_event_driven_state(KLINE, {})

    assert not state_path.exists()


# ================================================================
# C. FAIL-OPEN：开关判定异常按关闭处理
# ================================================================


def test_switch_lookup_failure_defaults_off(tmp_path, monkeypatch):
    state_path = tmp_path / "event_driven_state.json"
    monkeypatch.setenv("EVENT_DRIVEN_STATE_PATH", str(state_path))

    def _boom(name: str) -> bool:
        raise RuntimeError("config down")

    monkeypatch.setattr("dreambuddy_evolution.agi_config.is_enabled", _boom)

    _receiver().write_event_driven_state(KLINE, {})

    assert not state_path.exists()
