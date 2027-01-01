"""历史回放用的两层风险规则。

本模块只做纯计算与 PIT 特征对齐，不访问网络、不读写状态，便于回测脚本和
测试复用。宏观层负责类别级否决，个币层负责数据质量否决与热度降档。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, field, fields, replace
from typing import Any, Mapping, Optional, Sequence

from asset_budget_policy import (
    BUDGET_TIER_PARAMS,
    DEFAULT_CLASS_QUOTAS,
    budget_tier_for_risk_band,
)
from martin_risk_policy import _data_quality_decision

_EPS = 1e-12
_DAY_MS = 86_400_000

# Fibonacci/黄金分割临界点是用户冻结的宏观口径，不参与阈值寻优。
MACRO_FIB_CRITICAL_THRESHOLDS = (0.382, 0.5, 0.618)
HORIZON_SHORT = 20
HORIZON_MEDIUM = 50
HORIZON_STRUCTURAL = 120
HORIZON_REASON_CODES = {
    HORIZON_SHORT: "COIN_SHORT_HEAT",
    HORIZON_MEDIUM: "COIN_MEDIUM_HEAT",
    HORIZON_STRUCTURAL: "COIN_STRUCTURAL_EXTENSION",
}
HORIZON_CODE_PREFIX = {
    HORIZON_SHORT: "COIN_SHORT",
    HORIZON_MEDIUM: "COIN_MEDIUM",
    HORIZON_STRUCTURAL: "COIN_STRUCTURAL",
}
# 三类释放器是周度风险评估器可按标的选择的策略族；模式本身是类别选择，
# 不放进连续参数 bounds，由 per-coin allocation 产物下发。
RELEASE_MODE_DEPTH_ONLY = "depth_only"
RELEASE_MODE_TIME_ONLY = "time_only"
RELEASE_MODE_JOINT = "joint"
RELEASE_MODES = (
    RELEASE_MODE_DEPTH_ONLY,
    RELEASE_MODE_TIME_ONLY,
    RELEASE_MODE_JOINT,
)
DEFAULT_RELEASE_MODE = RELEASE_MODE_JOINT

# 空间释放度量固定使用 Fibonacci 三档；这是评估刻度，不参与寻优。
SPACE_RELEASE_LEVELS = (0.382, 0.5, 0.618)
# 三档对应的“热度收紧量释放比例”默认值；可由优化器在 [0,1] 内调整。
DEFAULT_DEPTH_RELEASE_STRENGTHS = (0.25, 0.50, 1.00)
DEFAULT_TIME_SCORE_FLOOR = 0.20
DEFAULT_TIME_CONFIRM_THRESHOLD = 0.55
DEFAULT_JOINT_FULL_RELEASE_THRESHOLD = 0.80
SMA_NEAR_BAND_PCT = 0.10
CONTRACTION_RECENT_BARS = 10
CONTRACTION_BASELINE_BARS = 30
RANGE_WINDOW_BARS = 20
PLATFORM_LOOKBACK_BARS = 40
PLATFORM_MAX_WIDTH_PCT = 0.35
BREAKOUT_LOOKBACK_BARS = 20
DEFAULT_BREAKOUT_TOLERANCE_PCT = 0.01
TIME_COMPONENT_WEIGHTS = {
    "age": 0.20,
    "contraction": 0.20,
    "narrowing": 0.20,
    "platform": 0.15,
    "reclaim": 0.15,
    "breakout": 0.10,
}
_HORIZON_PROFILE_HINT = {
    HORIZON_SHORT: "base22_equal",
    HORIZON_MEDIUM: "base22_pyramid",
    HORIZON_STRUCTURAL: "base22_pyramid",
}


@dataclass(frozen=True)
class ReplayRuleConfig:
    """回放规则开关与候选阈值；研究参数不是生产默认值。"""

    enable_quality_gate: bool = True
    macro_enabled: bool = False
    macro_missing_action: str = "allow"  # allow | block
    heat_enabled: bool = True
    gain20_threshold: Optional[float] = 0.80
    gain50_threshold: Optional[float] = 0.80
    gain120_threshold: Optional[float] = 0.80
    position_threshold: Optional[float] = 0.80
    position120_threshold: Optional[float] = None
    # 深度档响应强度（Fib 刻度固定，强度可优化）。
    depth_strength_382: float = DEFAULT_DEPTH_RELEASE_STRENGTHS[0]
    depth_strength_500: float = DEFAULT_DEPTH_RELEASE_STRENGTHS[1]
    depth_strength_618: float = DEFAULT_DEPTH_RELEASE_STRENGTHS[2]
    # 释放器模式：joint=深度×时间；depth_only=只看 Fib 深度；time_only=只看时间分。
    release_mode: str = DEFAULT_RELEASE_MODE
    # 深度 × 时间联合释放。time_score_floor 控制无时间证据时深度档的基础释放。
    time_score_floor: float = DEFAULT_TIME_SCORE_FLOOR
    time_confirm_threshold: float = DEFAULT_TIME_CONFIRM_THRESHOLD
    joint_full_release_threshold: float = DEFAULT_JOINT_FULL_RELEASE_THRESHOLD
    # 时间观测器参数。
    time_age_target_ratio: float = 0.50
    contraction_full_ratio: float = 0.70
    contraction_zero_ratio: float = 1.15
    range_narrow_full_ratio: float = 0.70
    range_narrow_zero_ratio: float = 1.20
    platform_target_bars: int = 15
    reclaim_confirm_bars: int = 3
    breakout_tolerance_pct: float = 0.01
    heat_size_mult: float = 0.5
    heat_spacing_mult: float = 1.0
    heat_max_addons: Optional[int] = None
    extra: Mapping[str, Any] = field(default_factory=dict)


RISK_LAYER_PARAM_PREFIX = "risk_"


def normalize_release_mode(mode: Any, *, default: str = DEFAULT_RELEASE_MODE) -> str:
    value = str(mode or "").strip().lower()
    return value if value in RELEASE_MODES else str(default)


def resolve_coin_release_mode(
    coin: str,
    allocation: Optional[Mapping[str, Any]] = None,
    *,
    default: str = DEFAULT_RELEASE_MODE,
) -> tuple[str, Optional[Mapping[str, Any]]]:
    """从周度 per-coin allocation 中解析某币的释放器模式与审计元数据。

    支持两种 allocation 形态：
    - ``{"BTC": "time_only"}``
    - ``{"BTC": {"mode": "joint", "selected_by": "...", ...}}``

    非法/缺失模式回落到 ``default``；调用方不应把缺失 allocation 解释成
    “评估器主动选择了默认模式”，因此第二个返回值在无 allocation 时为 None。
    """

    fallback = normalize_release_mode(default)
    if not isinstance(allocation, Mapping):
        return fallback, None
    if coin in allocation:
        raw = allocation.get(coin)
    else:
        upper = str(coin).upper()
        raw = allocation.get(upper)
        if raw is None:
            for key, value in allocation.items():
                if str(key).upper() == upper:
                    raw = value
                    break
    if isinstance(raw, Mapping):
        mode = normalize_release_mode(raw.get("mode"), default=fallback)
        return mode, raw
    if raw is not None:
        return normalize_release_mode(raw, default=fallback), {"mode": raw}
    return fallback, None


def config_from_optimized_params(
    base: "ReplayRuleConfig",
    params: Mapping[str, Any],
) -> "ReplayRuleConfig":
    """把周度优化器的 ``risk_*`` 候选参数映射回回放/执行配置。

    非 ``risk_`` 前缀的核心参数由其他执行层消费，本函数直接忽略；未知风险字段
    也不写入 dataclass。参数边界和类型由 strategy_optimizer_governance 兜底。
    """

    valid_fields = {item.name for item in fields(ReplayRuleConfig) if item.init}
    overrides: dict[str, Any] = {}
    for key, value in (params or {}).items():
        if not str(key).startswith(RISK_LAYER_PARAM_PREFIX):
            continue
        field_name = str(key)[len(RISK_LAYER_PARAM_PREFIX) :]
        if field_name not in valid_fields or value is None:
            continue
        current = getattr(base, field_name, None)
        if isinstance(current, int) or field_name in {
            "heat_max_addons",
            "platform_target_bars",
            "reclaim_confirm_bars",
        }:
            try:
                overrides[field_name] = int(round(float(value)))
            except (TypeError, ValueError):
                continue
        else:
            try:
                overrides[field_name] = float(value)
            except (TypeError, ValueError):
                continue
    return replace(base, **overrides)


def infer_bar_ms(rows: Sequence[Mapping[str, Any]]) -> Optional[int]:
    """从相邻 K 线时间戳推断周期（毫秒）。"""

    ts_values = [int(r["t"]) for r in rows[:20] if "t" in r]
    diffs = [b - a for a, b in zip(ts_values, ts_values[1:], strict=False) if b > a]
    if not diffs:
        return None
    diffs.sort()
    return int(diffs[len(diffs) // 2])


def window_features(
    rows: Sequence[Mapping[str, Any]],
    *,
    end_index: int,
    window: int,
) -> dict[str, Any]:
    """计算截至 ``end_index`` 已收盘 K 线的 N 根窗口特征。"""

    start = max(0, int(end_index) - int(window) + 1)
    subset = rows[start : int(end_index) + 1]
    bars = len(subset)
    if bars == 0:
        return {
            "window": int(window),
            "bars_available": 0,
            "gain_from_low": None,
            "range_position": None,
            "drawdown_from_high": None,
            "fib_retracement": None,
            "high_age_bars": None,
            "low_age_bars": None,
            "sma20_gap_pct": None,
            "sma50_gap_pct": None,
            "near_sma20_ratio_10": None,
            "volatility_contraction_ratio": None,
            "range_narrowing_ratio": None,
            "platform_duration_bars": 0,
            "breakout_confirmed": False,
            "breakout_strength_pct": None,
            "sma20_hold_bars": 0,
            "sma50_hold_bars": 0,
        }

    lows = [float(r["l"]) for r in subset]
    highs = [float(r["h"]) for r in subset]
    low = min(lows)
    high = max(highs)
    close = float(rows[end_index]["c"])
    low_offset = lows.index(low)
    high_offset = highs.index(high)

    gain = close / low - 1.0 if low > 0 else None
    drawdown = close / high - 1.0 if high > 0 else None
    position = (close - low) / (high - low) if high > low else None
    if position is not None:
        position = max(0.0, min(1.0, position))

    # 以窗口内最高点之前的最低低点作为本轮上涨腿，衡量从该腿的 Fib 回撤。
    leg_low = min(lows[: high_offset + 1])
    fib_retracement = (high - close) / (high - leg_low) if high > leg_low else 0.0
    high_age_bars = bars - 1 - high_offset
    low_age_bars = bars - 1 - low_offset

    sma20_at_end = _sma(rows, end_index, 20)
    sma50_at_end = _sma(rows, end_index, 50)
    sma20_gap = close / sma20_at_end - 1.0 if sma20_at_end and sma20_at_end > 0 else None
    sma50_gap = close / sma50_at_end - 1.0 if sma50_at_end and sma50_at_end > 0 else None

    near_flags: list[bool] = []
    for absolute_idx in range(max(0, int(end_index) - 9), int(end_index) + 1):
        ma20 = _sma(rows, absolute_idx, 20)
        if ma20 and ma20 > 0:
            candle_close = float(rows[absolute_idx]["c"])
            near_flags.append(abs(candle_close / ma20 - 1.0) <= SMA_NEAR_BAND_PCT + _EPS)
    near_sma20_ratio = sum(near_flags) / len(near_flags) if near_flags else None

    recent_atr_pct = _mean_true_range_pct(rows, end_index, CONTRACTION_RECENT_BARS)
    baseline_end = int(end_index) - CONTRACTION_RECENT_BARS
    baseline_atr_pct = (
        _mean_true_range_pct(rows, baseline_end, CONTRACTION_BASELINE_BARS)
        if baseline_end >= 1
        else None
    )
    volatility_ratio = (
        recent_atr_pct / baseline_atr_pct
        if recent_atr_pct is not None and baseline_atr_pct is not None and baseline_atr_pct > _EPS
        else None
    )

    recent_range = _window_range_pct(rows, end_index - RANGE_WINDOW_BARS + 1, end_index)
    prior_range = _window_range_pct(
        rows,
        end_index - 2 * RANGE_WINDOW_BARS + 1,
        end_index - RANGE_WINDOW_BARS,
    )
    range_narrowing_ratio = (
        recent_range / prior_range
        if recent_range is not None and prior_range is not None and prior_range > _EPS
        else None
    )

    platform_duration = _platform_duration_bars(
        rows,
        end_index,
        lookback=PLATFORM_LOOKBACK_BARS,
        max_width_pct=PLATFORM_MAX_WIDTH_PCT,
    )
    prior_high = _max_high(
        rows,
        end_index - BREAKOUT_LOOKBACK_BARS,
        end_index - 1,
    )
    breakout_strength = close / prior_high - 1.0 if prior_high and prior_high > 0 else None
    breakout_confirmed = (
        breakout_strength is not None and breakout_strength + _EPS >= DEFAULT_BREAKOUT_TOLERANCE_PCT
    )
    sma20_hold = _consecutive_sma_hold_bars(rows, end_index, 20)
    sma50_hold = _consecutive_sma_hold_bars(rows, end_index, 50)

    return {
        "window": int(window),
        "bars_available": bars,
        "gain_from_low": gain,
        "range_position": position,
        "drawdown_from_high": drawdown,
        "fib_retracement": fib_retracement,
        "high_age_bars": high_age_bars,
        "low_age_bars": low_age_bars,
        "sma20_gap_pct": sma20_gap,
        "sma50_gap_pct": sma50_gap,
        "near_sma20_ratio_10": near_sma20_ratio,
        "volatility_contraction_ratio": volatility_ratio,
        "range_narrowing_ratio": range_narrowing_ratio,
        "platform_duration_bars": platform_duration,
        "breakout_confirmed": breakout_confirmed,
        "breakout_strength_pct": breakout_strength,
        "sma20_hold_bars": sma20_hold,
        "sma50_hold_bars": sma50_hold,
    }


def _sma(rows: Sequence[Mapping[str, Any]], end_index: int, window: int) -> Optional[float]:
    start = int(end_index) - int(window) + 1
    if start < 0:
        return None
    values = [float(r["c"]) for r in rows[start : int(end_index) + 1]]
    if len(values) < int(window):
        return None
    return sum(values) / len(values)


def _mean_true_range_pct(
    rows: Sequence[Mapping[str, Any]],
    end_index: int,
    count: int,
) -> Optional[float]:
    start = int(end_index) - int(count) + 1
    if start < 1 or end_index >= len(rows):
        return None
    values: list[float] = []
    for idx in range(start, int(end_index) + 1):
        high = float(rows[idx]["h"])
        low = float(rows[idx]["l"])
        prev_close = float(rows[idx - 1]["c"])
        true_range = max(
            high - low,
            abs(high - prev_close),
            abs(low - prev_close),
        )
        close = float(rows[idx]["c"])
        if close > 0:
            values.append(true_range / close)
    return sum(values) / len(values) if values else None


def _window_range_pct(
    rows: Sequence[Mapping[str, Any]],
    start_index: int,
    end_index: int,
) -> Optional[float]:
    if start_index < 0 or end_index < start_index or end_index >= len(rows):
        return None
    subset = rows[start_index : end_index + 1]
    high = max(float(r["h"]) for r in subset)
    low = min(float(r["l"]) for r in subset)
    close = float(rows[end_index]["c"])
    return (high - low) / close if close > 0 else None


def _max_high(
    rows: Sequence[Mapping[str, Any]],
    start_index: int,
    end_index: int,
) -> Optional[float]:
    if start_index < 0 or end_index < start_index or end_index >= len(rows):
        return None
    return max(float(r["h"]) for r in rows[start_index : end_index + 1])


def _platform_duration_bars(
    rows: Sequence[Mapping[str, Any]],
    end_index: int,
    *,
    lookback: int,
    max_width_pct: float,
) -> int:
    """截至 end_index 的最长低波幅平台持续根数（窗口宽度口径）。"""

    max_len = min(int(lookback), int(end_index) + 1)
    duration = 0
    for length in range(2, max_len + 1):
        start = int(end_index) - length + 1
        width = _window_range_pct(rows, start, int(end_index))
        if width is not None and width <= max_width_pct + _EPS:
            duration = length
        else:
            break
    return duration


def _consecutive_sma_hold_bars(
    rows: Sequence[Mapping[str, Any]],
    end_index: int,
    sma_window: int,
    *,
    max_lookback: int = 120,
) -> int:
    count = 0
    earliest = max(sma_window - 1, int(end_index) - max_lookback + 1)
    for idx in range(int(end_index), earliest - 1, -1):
        ma = _sma(rows, idx, sma_window)
        close = float(rows[idx]["c"])
        if ma is None or close + _EPS < ma:
            break
        count += 1
    return count


class PitFeatureLookup:
    """按 K 线收盘时间对齐日级特征，避免把未收盘日 K 喂给 4H 决策。"""

    def __init__(
        self,
        rows: Sequence[Mapping[str, Any]],
        features_by_window: Mapping[int, Mapping[int, Mapping[str, Any]]],
        *,
        bar_ms: Optional[int] = None,
    ) -> None:
        self.rows = rows
        self.features_by_window = dict(features_by_window)
        inferred = bar_ms or infer_bar_ms(rows) or _DAY_MS
        self.bar_ms = int(inferred)
        self.effective_ms = [int(row["t"]) + self.bar_ms for row in rows]

    def latest_index(self, decision_ms: int) -> Optional[int]:
        idx = bisect_right(self.effective_ms, int(decision_ms)) - 1
        return int(idx) if idx >= 0 else None

    def table_at(
        self,
        table: Mapping[int, Mapping[str, Any]],
        decision_ms: int,
    ) -> Optional[dict[str, Any]]:
        idx = self.latest_index(decision_ms)
        if idx is None:
            return None
        feature = table.get(idx)
        return dict(feature) if isinstance(feature, Mapping) else None

    def lookup(self, window: int, decision_ms: int) -> Optional[dict[str, Any]]:
        table = self.features_by_window.get(int(window)) or {}
        return self.table_at(table, decision_ms)


class RiskLayerFeatureFactory:
    """为回测优化器/研究 runner 预计算各币 PIT 日级窗口并生成 hook。"""

    H4_BAR_MS = 4 * 3_600_000

    def __init__(
        self,
        daily_by_coin: Mapping[str, Sequence[Mapping[str, Any]]],
        *,
        leader_daily_by_class: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
        windows: Sequence[int] = (HORIZON_SHORT, HORIZON_MEDIUM, HORIZON_STRUCTURAL),
    ) -> None:
        self.windows = tuple(int(w) for w in windows)
        self.stores = {
            str(coin).upper(): self._build_store(rows, self.windows)
            for coin, rows in (daily_by_coin or {}).items()
            if rows
        }
        self.leaders = {
            str(klass).lower(): self._build_store(rows, self.windows)
            for klass, rows in (leader_daily_by_class or {}).items()
            if rows
        }

    @staticmethod
    def _build_store(
        rows: Sequence[Mapping[str, Any]],
        windows: Sequence[int],
    ) -> PitFeatureLookup:
        features = {
            window: {
                idx: window_features(rows, end_index=idx, window=window) for idx in range(len(rows))
            }
            for window in windows
        }
        return PitFeatureLookup(rows, features)

    def _coin_windows(self, coin: str, decision_ms: int) -> dict[int, dict[str, Any]]:
        store = self.stores.get(str(coin).upper())
        if store is None:
            return {}
        return {
            window: feature
            for window in self.windows
            if (feature := store.lookup(window, decision_ms)) is not None
        }

    def _leader_features(self, asset_class: str, decision_ms: int) -> Optional[dict[str, Any]]:
        store = self.leaders.get(str(asset_class or "crypto").lower())
        if store is None:
            return None
        feature_120 = store.lookup(HORIZON_STRUCTURAL, decision_ms)
        if feature_120 is None:
            return None
        # 宏观 Fib ratio 与评估器的 120 日区间位置同口径。
        return {"ratio": feature_120.get("range_position")}

    def make_hook(
        self,
        coin: str,
        asset_class: str,
        config: ReplayRuleConfig,
        *,
        h4_bar_ms: int = H4_BAR_MS,
        release_modes: Optional[Mapping[str, Any]] = None,
        release_mode_provider: Optional[Any] = None,
    ):
        """生成单币 hook。

        ``release_modes`` 是周度 allocation 的静态映射；``release_mode_provider``
        可为 ``(coin, decision_ms) -> str | Mapping`` 的 PIT 提供者，用于回测
        周度切换。二者同时存在时 provider 优先。
        """

        def hook(ctx: Mapping[str, Any]) -> dict[str, Any]:
            bar = ctx.get("bar") or {}
            decision_ms = int(bar.get("t", 0)) + int(h4_bar_ms)

            selected_mode = normalize_release_mode(config.release_mode)
            selection_meta: Optional[Mapping[str, Any]] = None
            selection_source = "global_config"
            raw_selection: Any = None
            if callable(release_mode_provider):
                raw_selection = release_mode_provider(coin, decision_ms)
                selection_source = "weekly_provider"
            elif release_modes is not None:
                selected_mode, selection_meta = resolve_coin_release_mode(
                    coin,
                    release_modes,
                    default=selected_mode,
                )
                if selection_meta is not None:
                    selection_source = "weekly_allocation"
            if raw_selection is not None:
                if isinstance(raw_selection, Mapping):
                    selection_meta = raw_selection
                    selected_mode = normalize_release_mode(
                        raw_selection.get("mode"),
                        default=selected_mode,
                    )
                else:
                    selected_mode = normalize_release_mode(
                        raw_selection,
                        default=selected_mode,
                    )
                    selection_meta = {"mode": selected_mode}

            coin_config = config
            if selected_mode != normalize_release_mode(config.release_mode):
                coin_config = replace(config, release_mode=selected_mode)

            coin_windows = self._coin_windows(coin, decision_ms)
            leader_features = self._leader_features(asset_class, decision_ms)
            decision = evaluate_replay_rules(
                direction=str(ctx.get("direction") or "LONG"),
                asset_class=asset_class,
                leader_features=leader_features,
                coin_risk={},
                coin_windows=coin_windows,
                config=coin_config,
            )
            decision["release_mode_selection"] = {
                "mode": selected_mode,
                "source": selection_source,
                "allocation": dict(selection_meta) if isinstance(selection_meta, Mapping) else None,
            }
            profile_hint = decision.get("profile_hint")
            if decision.get("allowed", True) and profile_hint:
                cap = decision.get("max_addons")
                layer_count = max(0, int(cap)) if cap is not None else 4
                try:
                    from risk_cell_adapter import profile_addon_ratios

                    decision["addon_size_ratios"] = profile_addon_ratios(
                        str(profile_hint),
                        max_addons=layer_count,
                    )
                except Exception:
                    decision["profile_hint"] = None
            return decision

        return hook


def macro_class_policy(
    leader_features: Optional[Mapping[str, Any]],
    *,
    asset_class: str,
    missing_action: str = "allow",
    quotas: Optional[Mapping[str, int]] = None,
) -> dict[str, Any]:
    """BTC/SPY 龙头 Fib 临界值 → 类别开关、预算档、envelope 与槽位。

    临界值固定为 ``0.382/0.5/0.618``。预算档沿用生产
    ``low→risk_on / middle→neutral / high/extreme→defensive`` 口径；
    ``ratio >= 0.618`` 时额外关闭该类别新初始仓，但不改变存量仓管理口径。
    """

    klass = str(asset_class or "crypto").strip().lower()
    quota_map = dict(quotas or DEFAULT_CLASS_QUOTAS)
    quota = int(quota_map.get(klass, 0))
    total_slots = sum(max(0, int(v)) for v in quota_map.values()) or max(1, quota)

    ratio = None
    if isinstance(leader_features, Mapping):
        raw_ratio = leader_features.get("ratio")
        try:
            ratio = float(raw_ratio) if raw_ratio is not None else None
        except (TypeError, ValueError):
            ratio = None

    reasons: list[str] = []
    if ratio is None:
        band = "unknown"
        tier = budget_tier_for_risk_band(band)
        allowed = str(missing_action).lower() != "block"
        critical = False
        reasons.append("MACRO_LEADER_UNAVAILABLE")
    else:
        low, mid, high = MACRO_FIB_CRITICAL_THRESHOLDS
        if ratio + _EPS >= high:
            band = "extreme" if ratio > high + _EPS else "high"
            critical = True
            allowed = False
            reasons.append("MACRO_LEADER_FIB_0618_CRITICAL")
        elif ratio + _EPS >= mid:
            band = "high"
            critical = False
            allowed = True
        elif ratio + _EPS >= low:
            band = "middle"
            critical = False
            allowed = True
        else:
            band = "low"
            critical = False
            allowed = True
        tier = budget_tier_for_risk_band(band)

    params = BUDGET_TIER_PARAMS[tier]
    global_target_pct = float(params["global_target_pct"])
    class_target_pct = global_target_pct * quota / total_slots if quota > 0 else 0.0

    return {
        "asset_class": klass,
        "leader_ratio": ratio,
        "risk_band": band,
        "budget_tier": tier,
        "critical": critical,
        "new_entries_allowed": allowed,
        "global_target_pct": global_target_pct,
        "class_target_pct": round(class_target_pct, 6),
        "coin_margin_cap_pct": float(params["coin_margin_cap_pct"]),
        "slot_quota": quota,
        "available_new_slot_quota": quota if allowed else 0,
        "critical_thresholds": MACRO_FIB_CRITICAL_THRESHOLDS,
        "reason_codes": reasons,
    }


def _horizon_signal(
    window: int,
    feature: Optional[Mapping[str, Any]],
    *,
    gain_threshold: Optional[float],
    position_threshold: Optional[float],
) -> bool:
    if gain_threshold is None or not isinstance(feature, Mapping):
        return False
    if int(feature.get("bars_available") or 0) < int(window):
        return False
    gain = feature.get("gain_from_low")
    if gain is None:
        return False
    if float(gain) + _EPS < float(gain_threshold):
        return False
    if position_threshold is not None:
        position = feature.get("range_position")
        if position is None or float(position) + _EPS < float(position_threshold):
            return False
    return True


def _fib_retracement(feature: Optional[Mapping[str, Any]]) -> Optional[float]:
    if not isinstance(feature, Mapping):
        return None
    raw = feature.get("fib_retracement")
    if raw is not None:
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            pass
    position = feature.get("range_position")
    if position is not None:
        try:
            return max(0.0, 1.0 - float(position))
        except (TypeError, ValueError):
            pass
    drawdown = feature.get("drawdown_from_high")
    if drawdown is not None:
        try:
            return abs(float(drawdown))
        except (TypeError, ValueError):
            return None
    return None


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _ratio_score(
    value: Any,
    *,
    full_at_or_below: float,
    zero_at_or_above: float,
) -> Optional[float]:
    if value is None:
        return None
    ratio = float(value)
    if ratio <= full_at_or_below + _EPS:
        return 1.0
    if ratio >= zero_at_or_above - _EPS:
        return 0.0
    span = zero_at_or_above - full_at_or_below
    if span <= _EPS:
        return 0.0
    return _clamp01((zero_at_or_above - ratio) / span)


def _spatial_release(
    fib_retracement: Optional[float],
    config: ReplayRuleConfig,
) -> dict[str, Any]:
    """固定 Fibonacci 三档空间释放刻度；响应强度由参数决定。"""

    strengths = (
        float(config.depth_strength_382),
        float(config.depth_strength_500),
        float(config.depth_strength_618),
    )
    if fib_retracement is None:
        return {"tier": "none", "level": None, "strength": 0.0, "code_token": None}

    tier = "none"
    level: Optional[float] = None
    strength = 0.0
    code_token: Optional[str] = None
    tokens = ("0382", "0500", "0618")
    for idx, threshold in enumerate(SPACE_RELEASE_LEVELS):
        if fib_retracement + _EPS >= threshold:
            tier = f"{threshold:.3f}".rstrip("0").rstrip(".")
            level = threshold
            strength = _clamp01(strengths[idx])
            code_token = tokens[idx]
    return {
        "tier": tier,
        "level": level,
        "strength": strength,
        "code_token": code_token,
    }


def _time_release_score(
    feature: Optional[Mapping[str, Any]],
    window: int,
    config: ReplayRuleConfig,
) -> dict[str, Any]:
    """把波动/振幅收缩、平台、突破和均线收复合成为 [0,1] 时间确认分。"""

    if not isinstance(feature, Mapping):
        return {"score": None, "confirmed": False, "components": {}}

    age = feature.get("high_age_bars")
    age_target = max(
        1,
        math.ceil(int(window) * float(config.time_age_target_ratio) - _EPS),
    )
    age_score = _clamp01(float(age) / age_target) if age is not None else None

    contraction_score = _ratio_score(
        feature.get("volatility_contraction_ratio"),
        full_at_or_below=float(config.contraction_full_ratio),
        zero_at_or_above=float(config.contraction_zero_ratio),
    )
    narrowing_score = _ratio_score(
        feature.get("range_narrowing_ratio"),
        full_at_or_below=float(config.range_narrow_full_ratio),
        zero_at_or_above=float(config.range_narrow_zero_ratio),
    )

    platform_bars = feature.get("platform_duration_bars")
    platform_score = (
        _clamp01(float(platform_bars) / max(1, int(config.platform_target_bars)))
        if platform_bars is not None
        else None
    )

    hold20 = feature.get("sma20_hold_bars")
    hold50 = feature.get("sma50_hold_bars")
    confirm_bars = max(1, int(config.reclaim_confirm_bars))
    reclaim_parts: list[float] = []
    if hold20 is not None:
        reclaim_parts.append(1.0 if int(hold20) >= confirm_bars else 0.0)
    if hold50 is not None:
        reclaim_parts.append(1.0 if int(hold50) >= confirm_bars else 0.0)
    reclaim_score = sum(reclaim_parts) / len(reclaim_parts) if reclaim_parts else None

    breakout_strength = feature.get("breakout_strength_pct")
    if breakout_strength is not None:
        breakout_score = (
            1.0 if float(breakout_strength) + _EPS >= float(config.breakout_tolerance_pct) else 0.0
        )
    elif feature.get("breakout_confirmed") is not None:
        breakout_score = 1.0 if bool(feature.get("breakout_confirmed")) else 0.0
    else:
        breakout_score = None

    components = {
        "age": age_score,
        "contraction": contraction_score,
        "narrowing": narrowing_score,
        "platform": platform_score,
        "reclaim": reclaim_score,
        "breakout": breakout_score,
    }
    weighted_sum = 0.0
    weight_sum = 0.0
    for name, score in components.items():
        if score is None:
            continue
        weight = float(TIME_COMPONENT_WEIGHTS.get(name, 0.0))
        weighted_sum += weight * float(score)
        weight_sum += weight

    score = weighted_sum / weight_sum if weight_sum > _EPS else None
    confirmed = score is not None and score + _EPS >= float(config.time_confirm_threshold)
    return {
        "score": score,
        "confirmed": bool(confirmed),
        "components": {
            key: (round(value, 4) if value is not None else None)
            for key, value in components.items()
        },
        "age_target_bars": age_target,
    }


def _heat_decision(
    windows: Mapping[int, Mapping[str, Any]],
    config: ReplayRuleConfig,
    *,
    macro_entries_open: bool,
) -> dict[str, Any]:
    active_codes: list[str] = []
    release_codes: list[str] = []
    horizon_keys = (HORIZON_SHORT, HORIZON_MEDIUM, HORIZON_STRUCTURAL)
    raw_signals = dict.fromkeys(horizon_keys, False)
    active_signals = dict(raw_signals)
    released_signals = dict(raw_signals)
    release_detail: dict[int, dict[str, Any]] = {}
    selected_horizon: Optional[int] = None

    specs = (
        (HORIZON_SHORT, config.gain20_threshold, config.position_threshold),
        (HORIZON_MEDIUM, config.gain50_threshold, config.position_threshold),
        (HORIZON_STRUCTURAL, config.gain120_threshold, config.position120_threshold),
    )

    residual_strengths: dict[int, float] = {}
    for window, gain_threshold, position_threshold in specs:
        feature = (windows or {}).get(window)
        fib = _fib_retracement(feature)
        spatial = _spatial_release(fib, config)
        time_info = _time_release_score(feature, window, config)
        triggered = config.heat_enabled and _horizon_signal(
            window,
            feature,
            gain_threshold=gain_threshold,
            position_threshold=position_threshold,
        )
        raw_signals[window] = bool(triggered)

        time_score = time_info.get("score")
        time_factor = (
            float(config.time_score_floor)
            + (1.0 - float(config.time_score_floor)) * float(time_score)
            if time_score is not None
            else float(config.time_score_floor)
        )
        depth_score = float(spatial["strength"]) if macro_entries_open else 0.0
        joint_score = _clamp01(depth_score * _clamp01(time_factor))
        mode = str(config.release_mode or "joint").lower()
        if mode == "depth_only":
            release_score = depth_score
        elif mode == "time_only":
            release_score = (
                _clamp01(float(time_score))
                if time_score is not None and macro_entries_open
                else 0.0
            )
        else:
            mode = "joint"
            release_score = joint_score

        detail = {
            "triggered": bool(triggered),
            "macro_open": bool(macro_entries_open),
            "release_mode": mode,
            "fib_retracement": fib,
            "spatial_tier": spatial["tier"],
            "depth_score": depth_score,
            "spatial_release_strength": spatial["strength"],
            "time": time_info,
            "time_score": time_score,
            "time_confirmed": bool(time_info.get("confirmed")),
            "time_components": time_info.get("components") or {},
            "time_factor": time_factor,
            "joint_score": joint_score,
            "release_score": release_score,
            "released": False,
        }

        if not triggered:
            release_detail[window] = detail
            continue

        full_threshold = float(config.joint_full_release_threshold)
        fully_released = macro_entries_open and (
            release_score + _EPS >= full_threshold or release_score >= 1.0 - _EPS
        )
        effective_release_score = 1.0 if fully_released else release_score
        residual_strength = max(0.0, 1.0 - effective_release_score)

        detail["released"] = bool(fully_released)
        release_detail[window] = detail

        prefix = HORIZON_CODE_PREFIX[window]
        if (
            mode in {"joint", "depth_only"}
            and macro_entries_open
            and spatial["code_token"] is not None
            and depth_score > _EPS
        ):
            release_codes.append(f"{prefix}_FIB_{spatial['code_token']}_RELEASE")
        if mode in {"joint", "time_only"} and fully_released and time_info.get("confirmed"):
            release_codes.append(f"{prefix}_TIME_RELEASE")

        if fully_released:
            released_signals[window] = True
            continue

        active_signals[window] = True
        residual_strengths[window] = residual_strength
        active_codes.append(HORIZON_REASON_CODES[window])

    max_residual = max(residual_strengths.values(), default=0.0)
    active_horizons = list(residual_strengths)
    size_mult = 1.0
    spacing_mult = 1.0
    max_addons: Optional[int] = None
    if active_horizons and max_residual > _EPS:
        size_mult = 1.0 - (1.0 - float(config.heat_size_mult)) * max_residual
        spacing_mult = 1.0 + (float(config.heat_spacing_mult) - 1.0) * max_residual
        if config.heat_max_addons is not None:
            max_addons = max(0, int(config.heat_max_addons))
        # 结构层(120d)优先决定 profile；其次 50d，最后 20d。
        selected_horizon = max(active_horizons)

    return {
        "active_codes": active_codes,
        "release_codes": release_codes,
        "size_mult": size_mult,
        "spacing_mult": spacing_mult,
        "max_addons": max_addons,
        "raw_signals": raw_signals,
        "active_signals": active_signals,
        "released_signals": released_signals,
        "release_detail": release_detail,
        "selected_horizon": selected_horizon,
    }


def evaluate_replay_rules(
    *,
    direction: str,
    asset_class: str,  # noqa: ARG001 - 预留类别差异化阈值
    leader_features: Optional[Mapping[str, Any]],
    coin_risk: Mapping[str, Any],
    coin_windows: Mapping[int, Mapping[str, Any]],
    config: ReplayRuleConfig,
) -> dict[str, Any]:
    """返回一次初始仓回放决策。

    执行优先级：宏观类别否决 > 个币数据质量否决 > 个币热度降档。热度规则只
    调整尺寸/加仓层数，默认不硬拦。SHORT 不启用这批 LONG-only 风控规则。
    """

    if str(direction or "").upper() != "LONG":
        return {
            "allowed": True,
            "size_mult": 1.0,
            "max_addons": None,
            "addon_spacing_mult": 1.0,
            "profile_hint": None,
            "evaluator_profile": None,
            "horizon_signals": {20: False, 50: False, 120: False},
            "triggered_horizon_signals": {20: False, 50: False, 120: False},
            "released_horizon_signals": {20: False, 50: False, 120: False},
            "macro_policy": None,
            "reason_codes": [],
            "gate_scope": "short_disabled",
            "quality_reason_codes": [],
            "heat_reason_codes": [],
            "release_reason_codes": [],
        }

    reasons: list[str] = []
    blocked = False
    block_scope: Optional[str] = None
    macro_policy: Optional[dict[str, Any]] = None
    macro_entries_open = True

    if config.macro_enabled:
        macro_policy = macro_class_policy(
            leader_features,
            asset_class=asset_class,
            missing_action=config.macro_missing_action,
        )
        macro_entries_open = bool(macro_policy.get("new_entries_allowed", True))
        for code in macro_policy.get("reason_codes") or []:
            if code not in reasons:
                reasons.append(code)
        if not macro_entries_open:
            blocked = True
            block_scope = "macro_class"

    quality_codes: list[str] = []
    if config.enable_quality_gate:
        quality = _data_quality_decision(
            coin_risk or {},
            enforcement_enabled=True,
        )
        quality_codes = list(quality.get("reason_codes") or [])
        if quality.get("blocked"):
            for code in quality_codes:
                if code not in reasons:
                    reasons.append(code)
            if not blocked:
                blocked = True
                block_scope = "coin_quality"

    heat = _heat_decision(
        coin_windows or {},
        config,
        macro_entries_open=macro_entries_open,
    )
    heat_codes = heat["active_codes"]
    release_codes = heat["release_codes"]
    for code in [*heat_codes, *release_codes]:
        if code not in reasons:
            reasons.append(code)

    size_mult = float(heat["size_mult"])
    max_addons = heat["max_addons"]
    spacing_mult = float(heat["spacing_mult"])
    evaluator_profile_raw = (
        coin_risk.get("recommended_profile") if isinstance(coin_risk, Mapping) else None
    )
    evaluator_profile = str(evaluator_profile_raw) if evaluator_profile_raw else None
    # 本轮实验只把 20/50/120 日热度触发的 profile 作为增量注入；评估器既有 Fib
    # profile 仅记录为对照字段，避免污染 A1_quality 基线。
    selected_horizon = heat.get("selected_horizon")
    profile_hint = (
        _HORIZON_PROFILE_HINT.get(selected_horizon)
        if heat_codes and selected_horizon is not None
        else None
    )

    if blocked and block_scope is None:
        block_scope = "coin_quality" if quality_codes else "macro_class"

    scope = block_scope
    if scope is None and heat_codes:
        scope = "coin_heat"
    if scope is None:
        scope = "allow"

    return {
        "allowed": not blocked,
        "size_mult": size_mult,
        "max_addons": max_addons,
        "addon_spacing_mult": spacing_mult,
        "profile_hint": profile_hint,
        "evaluator_profile": evaluator_profile,
        "horizon_signals": heat["active_signals"],
        "triggered_horizon_signals": heat["raw_signals"],
        "released_horizon_signals": heat["released_signals"],
        "release_detail": heat["release_detail"],
        "macro_policy": macro_policy,
        "reason_codes": reasons,
        "gate_scope": scope,
        "quality_reason_codes": quality_codes,
        "heat_reason_codes": heat_codes,
        "release_reason_codes": release_codes,
    }
