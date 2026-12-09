"""L2 原始轨迹表达：只度量因子自身序列，价格轨迹仅作背景。

四层力量识别架构第二步。本模块回答“L1 的语义方向在因子自身时序上是否真的
出现”，不回答“价格怎么走”，也不产生新的多空方向。

红线：
  - 只读因子自身序列；价格轨迹不得作为输入，也不得参与力方向；
  - 只输出 confirm / neutral / contradict，乘数 1.0 / 0.5 / 0.0；
    L2 只能确认或削弱 L1，不能反手；
  - 不输出速度/加速度作为力量；运动形态只用于确认或降级；
  - 缺口保留：不插值、不前向填充；flow 缺口直接 neutral；
  - 月频只在真实发布点看变化，发布点之间保持上次结论；
  - 全部计算单边因果，历史前缀不变。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .factor_semantics import (
    EXTREMUM_CONTINUATION,
    EXTREMUM_READINGS,
    EXTREMUM_REVERSAL,
)
from .force_protocol import (
    PRICE_TRAJECTORY_ROLE,
    TRAJECTORY_CONFIRM,
    TRAJECTORY_CONTRADICT,
    TRAJECTORY_MULTIPLIERS,
    TRAJECTORY_NEUTRAL,
    TRAJECTORY_OBJECT,
)

DATA_FLOW = "flow"
DATA_STOCK = "stock"
DATA_ROLLING_24H = "rolling_24h"
DATA_MONTHLY = "monthly"
DATA_FORMS = frozenset({DATA_FLOW, DATA_STOCK, DATA_ROLLING_24H, DATA_MONTHLY})

MOTION_TREND = "trend"
MOTION_SIDEWAYS = "sideways"
MOTION_TURN = "turn"
MOTION_JUMP = "jump"
MOTION_GAP = "gap"
MOTION_HOLD = "hold"
MOTION_FORMS = frozenset(
    {MOTION_TREND, MOTION_SIDEWAYS, MOTION_TURN, MOTION_JUMP, MOTION_GAP, MOTION_HOLD}
)

VERDICTS = frozenset({TRAJECTORY_CONFIRM, TRAJECTORY_NEUTRAL, TRAJECTORY_CONTRADICT})
VERDICT_MULTIPLIERS = dict(TRAJECTORY_MULTIPLIERS)

DAY_SECONDS = 86400.0

__all__ = [
    "DATA_FLOW",
    "DATA_STOCK",
    "DATA_ROLLING_24H",
    "DATA_MONTHLY",
    "DATA_FORMS",
    "MOTION_TREND",
    "MOTION_SIDEWAYS",
    "MOTION_TURN",
    "MOTION_JUMP",
    "MOTION_GAP",
    "MOTION_HOLD",
    "MOTION_FORMS",
    "VERDICTS",
    "VERDICT_MULTIPLIERS",
    "PRICE_TRAJECTORY_ROLE",
    "TRAJECTORY_OBJECT",
    "TrajectoryPolicy",
    "TrajectoryExpression",
    "default_policy",
    "resolve_data_form",
    "evaluate_trajectory",
]


@dataclass(frozen=True)
class TrajectoryPolicy:
    """单因子轨迹表达参数；使用前必须冻结并随样本外协议预注册。"""

    window_obs: int = 5  # flow 净流求和窗口（按真实观测数）
    horizon_days: int = 7  # stock/rolling 变化参照的时间跨度（天）
    min_duration: int = 2  # confirm/contradict 要求的最小持续观测数
    jump_ratio: float = 3.0  # 跳变阈值：当前步长 > jump_ratio × 历史步长中位数
    max_age_days: int = 7  # stock/rolling/monthly 状态保持上限

    def __post_init__(self) -> None:
        if self.window_obs < 1:
            raise ValueError("window_obs must be >= 1")
        if self.horizon_days < 1:
            raise ValueError("horizon_days must be >= 1")
        if self.min_duration < 1:
            raise ValueError("min_duration must be >= 1")
        if self.jump_ratio <= 1.0:
            raise ValueError("jump_ratio must be > 1")
        if self.max_age_days < 0:
            raise ValueError("max_age_days must be >= 0")


def default_policy(data_form: str) -> TrajectoryPolicy:
    """按数据形态给出默认参数：月频跨月保持，其余按日频口径。"""
    _validate_data_form(data_form)
    if data_form == DATA_MONTHLY:
        return TrajectoryPolicy(horizon_days=28, max_age_days=45)
    if data_form == DATA_FLOW:
        return TrajectoryPolicy(max_age_days=1)
    return TrajectoryPolicy()


@dataclass
class TrajectoryExpression:
    """逐时点的自身轨迹表达；数组长度与输入时间轴一致。"""

    direction: np.ndarray  # 自身轨迹力方向 {-1,0,1}，未知为 NaN
    motion: np.ndarray  # 运动形态（仅确认/降级用）
    duration: np.ndarray  # 同向连续观测数
    verdict: np.ndarray  # confirm / neutral / contradict
    multiplier: np.ndarray  # 1.0 / 0.5 / 0.0
    observed: np.ndarray  # 当前时点是否有真实观测（缺口不被填充）
    data_form: str
    policy: TrajectoryPolicy


def resolve_data_form(native_frequency: str, agg_semantic: str) -> str:
    """把 day_agg_registry 的频率/语义映射为 L2 数据形态。"""
    if native_frequency == "1M":
        return DATA_MONTHLY
    if agg_semantic not in {DATA_FLOW, DATA_STOCK, DATA_ROLLING_24H}:
        raise ValueError(f"unsupported agg_semantic: {agg_semantic}")
    return agg_semantic


def evaluate_trajectory(
    values,
    timestamps,
    *,
    data_form: str,
    l1_direction=0,
    extremum_reading: str = EXTREMUM_CONTINUATION,
    policy: TrajectoryPolicy | None = None,
) -> TrajectoryExpression:
    """计算因子自身轨迹方向、形态与 L1 确认结论（只读、PIT 因果）。

    l1_direction: L1 语义方向，标量或与输入等长数组，取值 -1/0/+1。
      - 方向因子：固定的语义符号（净流入=+1 等）；
      - 位置因子：其历史水平隐含方向（低分位=+1 买盘/支撑，高分位=-1 卖压/阻力，
        中间区间=0）；0 表示无方向，L2 不得凭空确认。

    extremum_reading: 极值读法，取值 continuation / reversal / two_sided / not_applicable。
      - reversal（位置反转因子）：轨迹与水平隐含方向一致（离开极端）才 confirm；
        继续深入极端只给 neutral，绝不给 contradict（反转因子不反向否定）。
      - 其它：沿用 confirm/contradict，轨迹反向时把该因子力度降到 0，不能反手。
    """
    _validate_data_form(data_form)
    if extremum_reading not in EXTREMUM_READINGS:
        raise ValueError(f"unsupported extremum_reading: {extremum_reading}")
    vals, ts = _prepare(values, timestamps)
    policy = policy or default_policy(data_form)
    n = vals.size
    observed = np.isfinite(vals)

    direction = np.full(n, np.nan)
    motion = np.full(n, MOTION_GAP, dtype=object)
    duration = np.zeros(n, dtype=int)
    verdict = np.full(n, TRAJECTORY_NEUTRAL, dtype=object)

    if n == 0:
        return TrajectoryExpression(
            direction,
            motion,
            duration,
            verdict,
            np.asarray([], dtype=float),
            observed,
            data_form,
            policy,
        )

    l1_obs = _l1_per_observation(l1_direction, vals, observed)
    obs_idx = np.flatnonzero(observed)
    obs_ts = ts[obs_idx]
    obs_dir, obs_motion, obs_dur, obs_verdict = _observation_states(
        vals[obs_idx], obs_ts, obs_idx, data_form, policy, l1_obs, extremum_reading
    )

    direction[obs_idx] = obs_dir
    motion[obs_idx] = obs_motion
    duration[obs_idx] = obs_dur
    verdict[obs_idx] = obs_verdict

    _expand_holds(
        ts,
        observed,
        obs_ts,
        obs_dir,
        obs_motion,
        obs_dur,
        obs_verdict,
        data_form,
        policy,
        direction,
        motion,
        duration,
        verdict,
    )

    multiplier = np.asarray([VERDICT_MULTIPLIERS[v] for v in verdict], dtype=float)
    return TrajectoryExpression(
        direction, motion, duration, verdict, multiplier, observed, data_form, policy
    )


# --------------------------------------------------------------------------- #
# 内部实现
# --------------------------------------------------------------------------- #
def _validate_data_form(data_form: str) -> None:
    if data_form not in DATA_FORMS:
        raise ValueError(f"unsupported data_form: {data_form}")


def _prepare(values, timestamps) -> tuple[np.ndarray, np.ndarray]:
    vals = np.asarray(values, dtype=float)
    ts = np.asarray(timestamps, dtype=np.int64)
    if vals.ndim != 1:
        raise ValueError("values must be 1D")
    if vals.shape != ts.shape:
        raise ValueError("values and timestamps must have the same shape")
    order = np.argsort(ts, kind="mergesort")
    return vals[order], ts[order]


def _l1_per_observation(l1_direction, vals: np.ndarray, observed: np.ndarray) -> np.ndarray:
    arr = np.asarray(l1_direction)
    if arr.ndim == 0:
        raw = np.full(vals.shape, int(arr))
    else:
        if arr.shape != vals.shape:
            raise ValueError("l1_direction array must match values shape")
        raw = arr
    out = raw[observed].astype(int)
    if np.any(~np.isin(out, (-1, 0, 1))):
        raise ValueError("l1_direction values must be -1, 0 or 1")
    return out


def _sign(value: float) -> float:
    if not np.isfinite(value) or value == 0:
        return 0.0
    return 1.0 if value > 0 else -1.0


def _reference_position(obs_ts: np.ndarray, k: int, horizon_days: int) -> int | None:
    cutoff = int(obs_ts[k]) - int(horizon_days * DAY_SECONDS)
    pos = int(np.searchsorted(obs_ts, cutoff, side="right")) - 1
    return pos if pos >= 0 else None


def _flow_direction(values: np.ndarray, k: int, window_obs: int) -> float:
    lo = max(0, k - window_obs + 1)
    return _sign(float(np.sum(values[lo : k + 1])))


def _flow_jump(values: np.ndarray, k: int, jump_ratio: float) -> bool:
    if k < 1:
        return False
    scale = float(np.median(np.abs(values[:k])))
    current = abs(float(values[k]))
    if scale == 0:
        return current > 0
    return current > jump_ratio * scale


def _change_direction(values: np.ndarray, obs_ts: np.ndarray, k: int, horizon_days: int) -> float:
    ref = _reference_position(obs_ts, k, horizon_days)
    if ref is None:
        return np.nan
    return _sign(float(values[k] - values[ref]))


def _step_jump(values: np.ndarray, k: int, jump_ratio: float) -> bool:
    if k < 1:
        return False
    current = abs(float(values[k] - values[k - 1]))
    if k < 2:
        return False
    scale = float(np.median(np.abs(np.diff(values[:k]))))
    if scale == 0:
        return current > 0
    return current > jump_ratio * scale


def _observation_states(
    values: np.ndarray,
    obs_ts: np.ndarray,
    obs_idx: np.ndarray,
    data_form: str,
    policy: TrajectoryPolicy,
    l1_obs: np.ndarray,
    extremum_reading: str,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    n_obs = values.size
    dirs = np.full(n_obs, np.nan)
    motions = np.full(n_obs, MOTION_SIDEWAYS, dtype=object)
    durs = np.zeros(n_obs, dtype=int)
    verdicts = np.full(n_obs, TRAJECTORY_NEUTRAL, dtype=object)

    previous = np.nan
    run = 0
    for k in range(n_obs):
        if data_form == DATA_FLOW:
            d = _flow_direction(values, k, policy.window_obs)
            jump = _flow_jump(values, k, policy.jump_ratio)
        else:
            d = _change_direction(values, obs_ts, k, policy.horizon_days)
            jump = _step_jump(values, k, policy.jump_ratio)

        dirs[k] = d
        if not np.isfinite(d) or d == 0:
            run = 0
        elif np.isfinite(previous) and previous != 0 and int(previous) == int(d):
            run += 1
        else:
            run = 1
        durs[k] = run

        if jump:
            motion = MOTION_JUMP
        elif not np.isfinite(d) or d == 0:
            motion = MOTION_SIDEWAYS
        elif np.isfinite(previous) and previous != 0 and int(previous) != int(d):
            motion = MOTION_TURN
        elif run < policy.min_duration:
            motion = MOTION_SIDEWAYS
        else:
            motion = MOTION_TREND
        motions[k] = motion
        verdicts[k] = _map_verdict(d, motion, run, l1_obs[k], policy.min_duration, extremum_reading)
        previous = d

    return dirs, motions, durs, verdicts


def _map_verdict(
    direction: float,
    motion: str,
    run: int,
    l1_direction: int,
    min_duration: int,
    extremum_reading: str,
) -> str:
    if l1_direction == 0 or not np.isfinite(direction) or direction == 0:
        return TRAJECTORY_NEUTRAL
    if motion in {MOTION_JUMP, MOTION_TURN, MOTION_GAP}:
        return TRAJECTORY_NEUTRAL
    if run < min_duration:
        return TRAJECTORY_NEUTRAL
    aligned = int(direction) == int(l1_direction)
    if extremum_reading == EXTREMUM_REVERSAL:
        # 位置反转因子：只有轨迹与水平隐含方向一致（离开极端）才确认；
        # 继续深入极端或平台只算 neutral，绝不 contradict（不反向否定反转语义）。
        return TRAJECTORY_CONFIRM if aligned else TRAJECTORY_NEUTRAL
    return TRAJECTORY_CONFIRM if aligned else TRAJECTORY_CONTRADICT


def _expand_holds(
    ts: np.ndarray,
    observed: np.ndarray,
    obs_ts: np.ndarray,
    obs_dir: np.ndarray,
    obs_motion: np.ndarray,
    obs_dur: np.ndarray,
    obs_verdict: np.ndarray,
    data_form: str,
    policy: TrajectoryPolicy,
    direction: np.ndarray,
    motion: np.ndarray,
    duration: np.ndarray,
    verdict: np.ndarray,
) -> None:
    """非观测日：flow 保持缺口；stock/rolling/monthly 在 max_age 内维持上次状态。"""
    last_k = -1
    for t in range(ts.size):
        if observed[t]:
            last_k += 1
            continue
        if data_form == DATA_FLOW or last_k < 0:
            continue  # 保持 gap / neutral / NaN
        age_days = (int(ts[t]) - int(obs_ts[last_k])) / DAY_SECONDS
        if age_days > policy.max_age_days:
            continue
        direction[t] = obs_dir[last_k]
        motion[t] = MOTION_HOLD
        duration[t] = obs_dur[last_k]
        verdict[t] = obs_verdict[last_k]
