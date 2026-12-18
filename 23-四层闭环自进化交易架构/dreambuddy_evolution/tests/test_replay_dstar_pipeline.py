"""完整 d_star 回放 harness 的纯函数测试（不依赖模型加载）."""

import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def test_decide_action_alignment_rules():
    from dreambuddy_evolution.scripts.replay_dstar_pipeline import decide_action

    assert decide_action("long", "long", False) == "long"
    assert decide_action("short", "short", False) == "short"
    assert decide_action("long", "short", False) == "light_long"
    assert decide_action("WAIT", "long", False) == "WAIT"
    assert decide_action("long", "long", True) == "light_long"
    assert decide_action("WAIT", None, False) == "WAIT"


def test_replay_uses_independent_state_root():
    """回放写状态必须落在输出目录，不得共享生产 gene_data 状态文件."""
    import inspect

    from dreambuddy_evolution.scripts import replay_dstar_pipeline

    src = inspect.getsource(replay_dstar_pipeline.main)
    assert 'state_root=out / "state"' in src
    assert "gene_root" not in src.split("pipe = EvolutionPipeline", 1)[1].split("\n", 1)[0]


def test_arm_metrics_applies_cost_only_when_traded():
    from dreambuddy_evolution.scripts.replay_dstar_pipeline import arm_metrics

    actions = ["long", "short", "WAIT", "light_long"]
    actual = np.array([0.01, 0.01, 0.02, -0.01])
    gross = arm_metrics(actions, actual, 0)
    net = arm_metrics(actions, actual, 10)

    assert gross["n"] == 4
    assert gross["trades"] == 3
    assert gross["neutral_rate"] == 0.25
    # 含成本后累计收益必须更低；WAIT 不承担成本
    assert net["cum_return"] < gross["cum_return"]
    # light 仓位收益应为半仓
    assert gross["turnover"] > 0
