"""D-2: light_* 动作契约修复。

两个已核实的活 bug：
1. entry_loop._direction 的 _LONG_ALIASES 不含 light_long → light_long 被判为 short（方向错）。
2. entry_runner 巡检只把 long/short 计 opened，light_* 被计入 waited（统计失真）。
"""

from __future__ import annotations


def test_entry_loop_direction_maps_light_actions():
    from dreambuddy_evolution.execution.entry_loop import EvolutionEntryLoop as EntryLoop

    # light 仓位必须归到正确方向，否则方向配额/状态闸门会判错边
    assert EntryLoop._direction("light_long") == "long"
    assert EntryLoop._direction("light_short") == "short"
    # 回归：原有别名不变
    assert EntryLoop._direction("long") == "long"
    assert EntryLoop._direction("buy") == "long"
    assert EntryLoop._direction("short") == "short"


def test_entry_runner_classifies_light_as_opened():
    from dreambuddy_evolution.scripts.entry_runner import _action_is_opened

    # light_* 是轻仓开仓，应计入 opened 而非 waited
    assert _action_is_opened("light_long") is True
    assert _action_is_opened("light_short") is True
    assert _action_is_opened("long") is True
    assert _action_is_opened("short") is True
    assert _action_is_opened("WAIT") is False
    assert _action_is_opened("wait") is False
    assert _action_is_opened("") is False
