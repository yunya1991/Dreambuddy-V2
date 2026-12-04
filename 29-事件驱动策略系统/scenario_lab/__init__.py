"""scenario_lab — 传统金融场景仿真验证台（SPEC-29宏观事件链路打通与三阶段验证 §5，M-B0）。

组成：
    * ``scenarios.py``：确定性场景库（附录 B 16 类 × ≥4 场景，含金融语义一句话说明）；
    * ``runner.py``：黄金断言 + 6 条全局不变量校验，驱动生产 ``evaluate_macro`` 纯函数；
    * ``29/tests/test_scenario_lab.py``：CI 参数化执行，full 场景失败即红。

support 口径：
    * ``full``：当前链路已具备该语义，golden 断言为硬门槛；
    * ``gap``：需要新数据字段/新通道（如 ISM 分项、前值修正、QRA 流动性），
      只强制全局不变量并计入 known_gaps，**不硬断言方向**——未达标不伪装达标。
"""

from .runner import ScenarioResult, coverage, run_all, run_scenario
from .scenarios import CATEGORIES, SCENARIOS, Expectation, Scenario

__all__ = [
    "CATEGORIES",
    "SCENARIOS",
    "Expectation",
    "Scenario",
    "ScenarioResult",
    "coverage",
    "run_all",
    "run_scenario",
]
