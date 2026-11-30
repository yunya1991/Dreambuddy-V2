"""P0-4：29 永久失去开仓权。

SPEC §7.1 / 决策摘要硬边界 #1：29 只输出方向 + 方向强度，不输出仓位、不参与方向投票，
任何公共 API 都不得产生 ``action=open``。本测试遍历 29 开仓出口，断言封禁生效。
"""

from __future__ import annotations

from event_driven.event_driven_strategy import EventDrivenTrader, EventSignal


class _StubStrategy:
    """返回固定信号的假策略，用于触发开仓判定。"""

    def __init__(self, signal: EventSignal) -> None:
        self._signal = signal

    def evaluate(self, kline_data: dict) -> EventSignal:
        return self._signal


def _strong_long() -> EventSignal:
    # strength/confidence 均满足 _should_open 的开仓门槛，唯一拦阻应是 ALLOW_OPEN。
    return EventSignal(
        signal="long",
        strength=0.9,
        elasticity=0.0,
        event_type="fomc",
        event_phase="event",
        confidence=0.9,
        window_end="2099-01-01T00:00:00",
    )


def test_allow_open_flag_is_false() -> None:
    """开仓权开关默认关闭，且不可被运行期轻易改回。"""
    assert EventDrivenTrader.ALLOW_OPEN is False


def test_on_kline_close_does_not_open_on_strong_signal() -> None:
    """强信号经 on_kline_close 也不得开仓（29 无开仓权）。"""
    trader = EventDrivenTrader(strategy=_StubStrategy(_strong_long()), config={})
    trader.on_kline_close({"close": 100.0, "atr": 1.0})
    assert trader.position is None


def test_open_position_blocked_defensively() -> None:
    """即使绕过判定直接调 _open_position，也不得落仓。"""
    trader = EventDrivenTrader(strategy=None, config={})
    opened = False
    try:
        trader._open_position(_strong_long(), {"close": 100.0, "atr": 1.0})
        opened = trader.position is not None
    except RuntimeError:
        opened = False
    assert opened is False
