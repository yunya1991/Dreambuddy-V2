"""滚动 walk-forward 释放器模式选择器。

选择器只使用每个周度生效点之前已经平仓的交易结果，为每个标的在三类释放器
（``depth_only`` / ``time_only`` / ``joint``）之间做类别选择。它不修改 Fibonacci
刻度和 risk_* 连续参数；后者由优化器边界单独管理。

本模块是纯函数 + JSON 产物读写，不联网、不下单，便于研究回测和交易器 shadow
复用同一份 allocation。
"""

from __future__ import annotations

import json
from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from risk_replay_policy import (
    DEFAULT_RELEASE_MODE,
    RELEASE_MODE_DEPTH_ONLY,
    RELEASE_MODE_JOINT,
    RELEASE_MODE_TIME_ONLY,
    RELEASE_MODES,
    normalize_release_mode,
)

__all__ = [
    "ALLOCATION_SCHEMA",
    "DEFAULT_RELEASE_MODE",
    "RELEASE_MODE_DEPTH_ONLY",
    "RELEASE_MODE_JOINT",
    "RELEASE_MODE_TIME_ONLY",
    "RELEASE_MODES",
    "ReleaseModeSelectorConfig",
    "WeeklyAllocationProvider",
    "build_weekly_allocations",
    "monday_floor_ms",
    "normalize_outcomes",
    "outcome_from_backtest_trade",
    "weekly_grid",
    "write_allocation_artifact",
]

UTC = timezone.utc
DAY_MS = 24 * 3_600_000
WEEK_MS = 7 * DAY_MS
ALLOCATION_SCHEMA = "v15_release_mode_allocation/v1"
SELECTED_BY = "walk_forward_realized_risk_adjusted_v1"


@dataclass(frozen=True)
class ReleaseModeSelectorConfig:
    lookback_days: int = 180
    min_closed_trades: int = 3
    score_drawdown_floor_usd: float = 100.0
    min_score_edge: float = 0.05
    confirmation_weeks: int = 2
    default_mode: str = DEFAULT_RELEASE_MODE

    def validated(self) -> "ReleaseModeSelectorConfig":
        if int(self.lookback_days) <= 0:
            raise ValueError("lookback_days must be positive")
        if int(self.min_closed_trades) <= 0:
            raise ValueError("min_closed_trades must be positive")
        if float(self.score_drawdown_floor_usd) <= 0:
            raise ValueError("score_drawdown_floor_usd must be positive")
        if float(self.min_score_edge) < 0:
            raise ValueError("min_score_edge must be non-negative")
        if int(self.confirmation_weeks) <= 0:
            raise ValueError("confirmation_weeks must be positive")
        normalize_release_mode(self.default_mode)
        return self


def monday_floor_ms(ts_ms: int) -> int:
    """返回 ts 所在 UTC 周的周一 00:00:00（毫秒）。"""

    dt = datetime.fromtimestamp(int(ts_ms) / 1000, tz=UTC)
    monday = dt - timedelta(days=dt.weekday())
    monday = monday.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(monday.timestamp() * 1000)


def weekly_grid(start_ms: int, end_ms: int) -> list[int]:
    """返回 ``[start_ms, end_ms]`` 内的 UTC 周一 00:00 网格（含起点所在周一）。"""

    first = monday_floor_ms(start_ms)
    end = int(end_ms)
    points: list[int] = []
    current = first
    while current <= end:
        points.append(current)
        current += WEEK_MS
    return points


def _coin_key(coin: str) -> str:
    return str(coin or "").strip().upper()


def outcome_from_backtest_trade(
    coin: str,
    mode: str,
    trade: Mapping[str, Any],
    h4_rows: Sequence[Mapping[str, Any]],
    bar_ms: int,
) -> dict[str, Any]:
    """把回测 trade 的 bar index 转成 bar 收盘时间，避免在bar未完成时计入选择。"""

    entry_idx = int(trade.get("entry_idx", -1))
    exit_idx = int(trade.get("exit_idx", entry_idx))

    def close_ms(index: int) -> Optional[int]:
        if 0 <= index < len(h4_rows):
            return int(h4_rows[index]["t"]) + int(bar_ms)
        return None

    entry_ts = close_ms(entry_idx)
    exit_ts = close_ms(exit_idx)
    if exit_ts is None:
        raise ValueError(f"invalid exit_idx={exit_idx} for coin={coin}")

    cost = float(trade.get("transaction_cost_usd") or 0.0) + float(
        trade.get("funding_cost_usd") or 0.0
    )
    return {
        "coin": _coin_key(coin),
        "mode": normalize_release_mode(mode),
        "entry_ts_ms": entry_ts,
        "exit_ts_ms": exit_ts,
        "pnl_usd": float(trade.get("pnl_usd") or 0.0),
        "cost_usd": cost,
    }


def normalize_outcomes(
    outcomes_by_mode_coin: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]],
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """把 ``{mode: {coin: [trade]}}`` 规范成 ``{coin: {mode: [outcome]}}``。"""

    normalized: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for mode, by_coin in (outcomes_by_mode_coin or {}).items():
        mode_name = normalize_release_mode(mode)
        if mode not in RELEASE_MODES and str(mode) not in RELEASE_MODES:
            # 调用方可能传入非法键；规范化到默认会混淆模式，因此直接跳过。
            continue
        if not isinstance(by_coin, Mapping):
            continue
        for coin, trades in by_coin.items():
            key = _coin_key(coin)
            bucket = normalized.setdefault(key, {m: [] for m in RELEASE_MODES})
            for raw in trades or []:
                if not isinstance(raw, Mapping):
                    continue
                exit_ms = raw.get("exit_ts_ms") or raw.get("exit_time_ms")
                if exit_ms is None:
                    continue
                bucket[mode_name].append(
                    {
                        "entry_ts_ms": raw.get("entry_ts_ms"),
                        "exit_ts_ms": int(exit_ms),
                        "pnl_usd": float(raw.get("pnl_usd") or 0.0),
                        "cost_usd": float(raw.get("cost_usd") or raw.get("total_cost_usd") or 0.0),
                    }
                )
    for by_mode in normalized.values():
        for trades in by_mode.values():
            trades.sort(key=lambda x: int(x["exit_ts_ms"]))
    return normalized


def _realized_drawdown_usd(trades: Sequence[Mapping[str, Any]]) -> float:
    cumulative = 0.0
    peak = 0.0
    max_dd = 0.0
    for trade in sorted(trades, key=lambda x: int(x["exit_ts_ms"])):
        cumulative += float(trade.get("pnl_usd") or 0.0)
        peak = max(peak, cumulative)
        max_dd = max(max_dd, peak - cumulative)
    return max(0.0, max_dd)


def score_trades(
    trades: Sequence[Mapping[str, Any]],
    config: ReleaseModeSelectorConfig,
) -> dict[str, Any]:
    count = len(trades)
    pnl = round(sum(float(t.get("pnl_usd") or 0.0) for t in trades), 4)
    cost = round(sum(float(t.get("cost_usd") or 0.0) for t in trades), 4)
    wins = sum(float(t.get("pnl_usd") or 0.0) > 0 for t in trades)
    drawdown = round(_realized_drawdown_usd(trades), 4)
    denominator = drawdown + float(config.score_drawdown_floor_usd)
    raw_score = pnl / denominator if denominator > 0 else 0.0
    # 小样本收缩：n 越接近最低样本数，置信权重越低。
    confidence = count / (count + int(config.min_closed_trades)) if count else 0.0
    score = raw_score * confidence
    return {
        "closed_trades": count,
        "wins": wins,
        "win_rate": round(wins / count, 6) if count else None,
        "pnl_usd": pnl,
        "cost_usd": cost,
        "realized_drawdown_usd": drawdown,
        "raw_risk_score": round(raw_score, 6),
        "sample_confidence": round(confidence, 6),
        "score": round(score, 6),
    }


def _empty_selection(
    *,
    previous_mode: str,
    default_mode: str,
    as_of_ms: int,
    window_start_ms: int,
    reason: str,
    config: ReleaseModeSelectorConfig,
    scores: dict[str, Any],
    eligible: Sequence[str],
    pending_mode: Optional[str] = None,
    confirmation_count: int = 0,
    switched: bool = False,
) -> dict[str, Any]:
    return {
        "mode": default_mode if reason == "insufficient_evidence" else previous_mode,
        "previous_mode": previous_mode,
        "switched": bool(switched),
        "selected_by": SELECTED_BY,
        "reason": reason,
        "as_of_ms": as_of_ms,
        "valid_from_ms": as_of_ms,
        "window_start_ms": window_start_ms,
        "window_end_ms": as_of_ms,
        "lookback_days": int(config.lookback_days),
        "scores": scores,
        "eligible_modes": list(eligible),
        "closed_trades": (scores.get(default_mode) or {}).get("closed_trades", 0),
        "pending_mode": pending_mode,
        "confirmation_count": int(confirmation_count),
        "config_digest": _config_digest(config),
    }


def _config_digest(config: ReleaseModeSelectorConfig) -> dict[str, Any]:
    return asdict(config.validated())


def build_weekly_allocations(
    outcomes_by_mode_coin: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]],
    week_starts_ms: Sequence[int],
    config: Optional[ReleaseModeSelectorConfig] = None,
    *,
    coins: Optional[Sequence[str]] = None,
) -> dict[str, Any]:
    """生成每周 per-coin mode allocation。

    ``week_starts_ms`` 是该周选择生效时间（通常为 UTC 周一 00:00）。只有
    ``exit_ts_ms < week_start`` 的已平仓交易可进入评分，严格避免使用当周尚未
    收盘的交易。
    """

    cfg = (config or ReleaseModeSelectorConfig()).validated()
    outcomes = normalize_outcomes(outcomes_by_mode_coin)
    universe = [_coin_key(c) for c in (coins or outcomes.keys())]
    universe = sorted(set(universe))
    weeks = sorted(int(x) for x in week_starts_ms)

    default_mode = normalize_release_mode(cfg.default_mode)
    current_modes = dict.fromkeys(universe, default_mode)
    pending_modes: dict[str, Optional[str]] = dict.fromkeys(universe)
    confirmation: dict[str, int] = dict.fromkeys(universe, 0)

    week_records: list[dict[str, Any]] = []
    latest: dict[str, Any] = {}

    for week_start in weeks:
        window_start = week_start - int(cfg.lookback_days) * DAY_MS
        allocations: dict[str, Any] = {}

        for coin in universe:
            by_mode_all = outcomes.get(coin, {m: [] for m in RELEASE_MODES})
            scores: dict[str, Any] = {}
            eligible: list[str] = []
            for mode in RELEASE_MODES:
                visible = [
                    trade
                    for trade in by_mode_all.get(mode, [])
                    if window_start <= int(trade["exit_ts_ms"]) < week_start
                ]
                score_row = score_trades(visible, cfg)
                scores[mode] = score_row
                if score_row["closed_trades"] >= int(cfg.min_closed_trades):
                    eligible.append(mode)

            previous_mode = current_modes[coin]
            best_mode: Optional[str] = None
            if eligible:
                best_mode = max(
                    eligible,
                    key=lambda m: (
                        float(scores[m]["score"]),
                        float(scores[m]["pnl_usd"]),
                        -RELEASE_MODES.index(m),
                    ),
                )

            if best_mode is None:
                selected_mode = normalize_release_mode(cfg.default_mode)
                switched = selected_mode != previous_mode
                pending_modes[coin] = None
                confirmation[coin] = 0
                selection = {
                    "mode": selected_mode,
                    "previous_mode": previous_mode,
                    "switched": switched,
                    "selected_by": SELECTED_BY,
                    "reason": "insufficient_evidence",
                    "as_of_ms": week_start,
                    "valid_from_ms": week_start,
                    "window_start_ms": window_start,
                    "window_end_ms": week_start,
                    "lookback_days": int(cfg.lookback_days),
                    "scores": scores,
                    "eligible_modes": [],
                    "closed_trades": 0,
                    "pending_mode": None,
                    "confirmation_count": 0,
                    "config_digest": _config_digest(cfg),
                }
                current_modes[coin] = selected_mode
            elif best_mode == previous_mode:
                pending_modes[coin] = None
                confirmation[coin] = 0
                selection = {
                    "mode": previous_mode,
                    "previous_mode": previous_mode,
                    "switched": False,
                    "selected_by": SELECTED_BY,
                    "reason": "incumbent_best",
                    "as_of_ms": week_start,
                    "valid_from_ms": week_start,
                    "window_start_ms": window_start,
                    "window_end_ms": week_start,
                    "lookback_days": int(cfg.lookback_days),
                    "scores": scores,
                    "eligible_modes": eligible,
                    "closed_trades": scores[previous_mode]["closed_trades"],
                    "pending_mode": None,
                    "confirmation_count": 0,
                    "config_digest": _config_digest(cfg),
                }
            else:
                incumbent_eligible = previous_mode in eligible
                incumbent_score = float(scores.get(previous_mode, {}).get("score") or 0.0)
                challenger_score = float(scores[best_mode]["score"])
                edge = challenger_score - incumbent_score

                if not incumbent_eligible:
                    selected_mode = best_mode
                    reason = "incumbent_evidence_insufficient"
                    switched = True
                    pending_modes[coin] = None
                    confirmation[coin] = 0
                elif edge + 1e-12 < float(cfg.min_score_edge):
                    selected_mode = previous_mode
                    reason = "edge_below_threshold"
                    switched = False
                    if pending_modes[coin] == best_mode:
                        confirmation[coin] += 1
                    else:
                        pending_modes[coin] = best_mode
                        confirmation[coin] = 1
                else:
                    if pending_modes[coin] == best_mode:
                        confirmation[coin] += 1
                    else:
                        pending_modes[coin] = best_mode
                        confirmation[coin] = 1

                    if confirmation[coin] >= int(cfg.confirmation_weeks):
                        selected_mode = best_mode
                        reason = "confirmed_edge_switch"
                        switched = True
                        pending_modes[coin] = None
                        confirmation[coin] = 0
                    else:
                        selected_mode = previous_mode
                        reason = "confirmation_pending"
                        switched = False

                current_modes[coin] = selected_mode
                selection = {
                    "mode": selected_mode,
                    "previous_mode": previous_mode,
                    "switched": switched,
                    "selected_by": SELECTED_BY,
                    "reason": reason,
                    "score_edge": round(edge, 6),
                    "as_of_ms": week_start,
                    "valid_from_ms": week_start,
                    "window_start_ms": window_start,
                    "window_end_ms": week_start,
                    "lookback_days": int(cfg.lookback_days),
                    "scores": scores,
                    "eligible_modes": eligible,
                    "closed_trades": scores[selected_mode]["closed_trades"],
                    "pending_mode": pending_modes[coin],
                    "confirmation_count": confirmation[coin],
                    "config_digest": _config_digest(cfg),
                }

            allocations[coin] = selection
            latest[coin] = selection

        week_records.append(
            {
                "week_key": datetime.fromtimestamp(week_start / 1000, tz=UTC).strftime("%G-W%V"),
                "as_of_ms": week_start,
                "valid_from_ms": week_start,
                "allocations": allocations,
            }
        )

    return {
        "schema": ALLOCATION_SCHEMA,
        "generated_at_ms": None,
        "scope": "research_walk_forward",
        "selection_config": _config_digest(cfg),
        "coins": universe,
        "modes": list(RELEASE_MODES),
        "weeks": week_records,
        "latest": latest,
        "note": (
            "PIT selector using only trades closed before each weekly valid_from; "
            "scores come from parallel fixed-mode track records, not the switched "
            "adaptive path."
        ),
    }


class WeeklyAllocationProvider:
    """按 decision_ms 查询最近一个已生效周 allocation。"""

    def __init__(self, artifact: Mapping[str, Any]):
        self.artifact = dict(artifact)
        weeks = list(artifact.get("weeks") or [])
        weeks.sort(key=lambda w: int(w.get("valid_from_ms") or w.get("as_of_ms") or 0))
        self._weeks = weeks
        self._effective_ms = [int(w.get("valid_from_ms") or w.get("as_of_ms") or 0) for w in weeks]

    @classmethod
    def from_json_file(cls, path: str | Path) -> "WeeklyAllocationProvider":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data)

    def selection_for(self, coin: str, decision_ms: int) -> Optional[dict[str, Any]]:
        idx = bisect_right(self._effective_ms, int(decision_ms)) - 1
        if idx < 0:
            return None
        week = self._weeks[idx]
        allocations = week.get("allocations") or {}
        key = _coin_key(coin)
        selection = allocations.get(key)
        if selection is None:
            for raw_key, value in allocations.items():
                if _coin_key(raw_key) == key:
                    selection = value
                    break
        if not isinstance(selection, Mapping):
            return None
        result = dict(selection)
        result.setdefault("as_of_ms", week.get("as_of_ms"))
        result.setdefault("valid_from_ms", week.get("valid_from_ms"))
        result["week_key"] = week.get("week_key")
        return result

    def mode_for(
        self,
        coin: str,
        decision_ms: int,
        *,
        default: str = DEFAULT_RELEASE_MODE,
    ) -> str:
        selection = self.selection_for(coin, decision_ms)
        if selection is None:
            return normalize_release_mode(default)
        return normalize_release_mode(selection.get("mode"), default=default)

    def mode_provider(self, coin: str, decision_ms: int):
        """适配 RiskLayerFeatureFactory.make_hook(release_mode_provider=...)。"""

        return self.selection_for(coin, decision_ms)


def write_allocation_artifact(
    artifact: Mapping[str, Any],
    path: str | Path,
    *,
    generated_at_ms: Optional[int] = None,
) -> Path:
    import os
    import time

    payload = dict(artifact)
    payload["generated_at_ms"] = int(
        generated_at_ms if generated_at_ms is not None else time.time() * 1000
    )
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False),
        encoding="utf-8",
    )
    # 同目录原子替换，避免交易器读到写一半的 JSON；reader 也会保留上一版 provider。
    os.replace(tmp_path, target)
    return target
