"""L2/L3 力量协议契约：补全轨迹对象、位置因子去重、竞赛稳定性与基线阶梯。

本模块不读取数据、不计算历史分位，只把跨工作包必须遵守的规则固化为
可执行、可测试的常量与纯函数，避免后续实现悄悄回到“价格运动=力量”或
“同一分位同时决定方向和强度”的旧逻辑。
"""

from __future__ import annotations

from dataclasses import dataclass

# L2 只度量因子自身轨迹；价格轨迹仅作背景展示，不进入力方向。
TRAJECTORY_OBJECT = "factor_own_series"
PRICE_TRAJECTORY_ROLE = "background_only"

# L2 只能确认或削弱 L1 语义方向，不能翻转。
TRAJECTORY_CONFIRM = "confirm"
TRAJECTORY_NEUTRAL = "neutral"
TRAJECTORY_CONTRADICT = "contradict"
TRAJECTORY_MULTIPLIERS = {
    TRAJECTORY_CONFIRM: 1.0,
    TRAJECTORY_NEUTRAL: 0.5,
    TRAJECTORY_CONTRADICT: 0.0,
}

# 基线阶梯：每层必须在同一预注册样本外协议下跑赢上一层，否则删除。
BASELINE_LADDER = (
    "semantics_equal_weight",
    "plus_history_strength",
    "plus_group_competition",
    "plus_va_modifier",
)

# 竞赛前质量门：不过门不参与竞赛，直接等权或剔除。
QUALITY_GATES = (
    "coverage",
    "pit_safe",
    "not_stale",
    "not_degenerate",
    "min_history",
)


@dataclass(frozen=True)
class PositionalStrengthRule:
    """位置因子的方向/强度映射：方向只在尾部出现，强度是超过阈值的距离。"""

    upper_tail: float = 0.90
    lower_tail: float = 0.10

    def __post_init__(self) -> None:
        if not 0.0 < self.lower_tail < self.upper_tail < 1.0:
            raise ValueError("require 0 < lower_tail < upper_tail < 1")

    def map(self, percentile: float) -> tuple[int, float]:
        if not 0.0 <= percentile <= 1.0:
            raise ValueError("percentile must be in [0, 1]")
        if percentile >= self.upper_tail:
            span = 1.0 - self.upper_tail
            return -1, (percentile - self.upper_tail) / span
        if percentile <= self.lower_tail:
            span = self.lower_tail
            return 1, (self.lower_tail - percentile) / span
        return 0, 0.0


@dataclass(frozen=True)
class CompetitionPolicy:
    """同源竞赛的稳定性与质量门参数；使用前必须预注册并冻结。"""

    min_history: int
    min_dwell_days: int
    weight_floor: float
    weight_cap: float
    shrinkage: float
    quality_gates: tuple[str, ...] = QUALITY_GATES

    def __post_init__(self) -> None:
        if self.min_history <= 0:
            raise ValueError("min_history must be positive")
        if self.min_dwell_days <= 0:
            raise ValueError("min_dwell_days must be positive")
        if not 0.0 <= self.weight_floor < self.weight_cap <= 1.0:
            raise ValueError("require 0 <= weight_floor < weight_cap <= 1")
        if not 0.0 <= self.shrinkage <= 1.0:
            raise ValueError("shrinkage must be in [0, 1]")
        if not set(self.quality_gates) <= set(QUALITY_GATES):
            raise ValueError("unknown quality gate")
