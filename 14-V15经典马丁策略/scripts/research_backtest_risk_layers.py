#!/usr/bin/env python3
"""两层风险规则的历史 A/B 回放与组合占用审计（研究工具，不下单）。

运行方式（不在新文件里使用 sys.path 拼接，遵守 B-003）：

    cd "14-V15经典马丁策略"
    PYTHONPATH=lib:core python3 scripts/research_backtest_risk_layers.py \
        --coins BTC,ETH,AAVE,UNI,LINK \
        --variants A_baseline,A1_quality,B_macro_fib_0618,C20_60_M70,D_618_HEAT

行情缓存与 JSON 结果写入 data/risk_replay/，属于运行期数据，不应提交 Git。

口径边界：core/v15_backtest.py 是单币独立资金马丁引擎。本脚本在其完整交易路径
上接入 PIT 风险钩子，并在交易流之上聚合组合仓位/保证金占用；它不是共享现金、
仓位竞争路径依赖的组合撮合器。
"""

from __future__ import annotations

import argparse
import copy
import json
import statistics as stats
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import v15_backtest as bt
from asset_budget_policy import (
    DEFAULT_BUDGET_LEADERS,
    DEFAULT_CLASS_QUOTAS,
    resolve_asset_class,
)
from martin_risk_evaluator import evaluate_risk_params, load_risk_evaluator_config
from okx_market_data import fetch_okx_candles
from portfolio_trade_matcher import (
    DEFAULT_LEVERAGE as PORTFOLIO_LEVERAGE,
)
from portfolio_trade_matcher import (
    simulate_portfolio_trades,
    trade_to_portfolio_event,
)
from risk_cell_adapter import profile_addon_ratios
from risk_replay_policy import (
    PitFeatureLookup,
    ReplayRuleConfig,
    evaluate_replay_rules,
    infer_bar_ms,
    normalize_release_mode,
    resolve_coin_release_mode,
    window_features,
)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "risk_replay"
CACHE_DIR = DATA_DIR / "cache"

IS_END_MS = int(datetime(2026, 6, 30, 23, 59, 59, tzinfo=timezone.utc).timestamp() * 1000)
OOS_START_MS = int(datetime(2026, 7, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)

DEFAULT_COINS = [
    "BTC",
    "ETH",
    "UNI",
    "HYPE",
    "NVDA",
    "PUMP",
    "ZEC",
    "ANTHROPIC",
    "NEAR",
    "PANW",
    "AAVE",
    "LINK",
    "SPCX",
]

VARIANT_ORDER = [
    "A_baseline",
    "A1_quality",
    "M_macro_fib",
    "C20_60_D70",
    "C20_80_D50",
    "C50_80_D70",
    "C120_80_D80",
    "D_two_layer",
    "T_time_release",
    "R_depth_only",
    "R_time_only",
    "R_joint",
    "Q_depth_only",
    "Q_time_only",
    "Q_joint",
]


def _cache_path(coin: str, interval: str, limit: int) -> Path:
    safe_coin = coin.replace("/", "_")
    return CACHE_DIR / f"{safe_coin}_{interval}_{limit}.json"


def cached_okx_candles(
    coin: str,
    interval: str,
    limit: int,
    *,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(coin, interval, limit)
    if path.exists() and not refresh:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            rows = payload.get("data") or []
            if rows:
                return rows
        except (json.JSONDecodeError, OSError):
            pass

    rows = fetch_okx_candles(coin, interval, limit)
    if rows:
        path.write_text(
            json.dumps(
                {
                    "cached_at_ms": int(time.time() * 1000),
                    "coin": coin,
                    "interval": interval,
                    "data": rows,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return rows


def okx_fetch_klines_factory(bundles: dict[str, dict[str, list[dict[str, Any]]]], refresh: bool):
    def _fetch(coin: str, interval: str = "4h", limit: int = 1500):
        key_interval = (
            "1d" if interval in {"1d", "1D"} else ("1w" if interval in {"1w", "1W"} else "4h")
        )
        bundle = bundles.get(coin.upper())
        if bundle and key_interval in bundle:
            rows = bundle[key_interval]
        else:
            rows = cached_okx_candles(
                coin.upper(), key_interval, max(int(limit), 300), refresh=refresh
            )
        return copy.deepcopy(rows[-int(limit) :])

    return _fetch


def build_coin_features(
    coin: str,
    daily: list[dict[str, Any]],
    weekly: list[dict[str, Any]],
    evaluator_config,
) -> dict[str, Any]:
    day_ms = infer_bar_ms(daily) or 86_400_000
    risk_by_index: dict[int, dict[str, Any]] = {}
    windows: dict[int, dict[int, dict[str, Any]]] = {20: {}, 50: {}, 120: {}}

    for i, row in enumerate(daily):
        as_of_ms = int(row["t"]) + day_ms - 1
        risk_by_index[i] = evaluate_risk_params(
            coin,
            daily_candles=daily,
            weekly_candles=weekly,
            as_of_ms=as_of_ms,
            config=evaluator_config,
            candle_source="swap",
        )
        for window in windows:
            windows[window][i] = window_features(daily, end_index=i, window=window)

    lookup = PitFeatureLookup(daily, windows, bar_ms=day_ms)
    return {
        "day_ms": day_ms,
        "risk_by_index": risk_by_index,
        "windows": windows,
        "lookup": lookup,
    }


def make_hook(
    *,
    coin: str,
    asset_class: str,
    features: dict[str, Any],
    leader: Optional[dict[str, Any]],
    h4_ms: int,
    rule_config: ReplayRuleConfig,
    events: list[dict[str, Any]],
    release_modes: Optional[dict[str, Any]] = None,
    release_mode_provider=None,
):
    def hook(ctx: dict[str, Any]) -> dict[str, Any]:
        bar = ctx.get("bar") or {}
        decision_ms = int(bar.get("t", 0)) + h4_ms

        selected_mode = normalize_release_mode(rule_config.release_mode)
        selection_meta: Optional[dict[str, Any]] = None
        selection_source = "global_config"
        raw_selection: Any = None
        if callable(release_mode_provider):
            raw_selection = release_mode_provider(coin, decision_ms)
            selection_source = "weekly_provider"
        elif release_modes is not None:
            selected_mode, mapped_meta = resolve_coin_release_mode(
                coin,
                release_modes,
                default=selected_mode,
            )
            selection_meta = dict(mapped_meta) if isinstance(mapped_meta, dict) else None
            if selection_meta is not None:
                selection_source = "weekly_allocation"
        if raw_selection is not None:
            if isinstance(raw_selection, dict):
                selection_meta = dict(raw_selection)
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

        effective_config = rule_config
        if selected_mode != normalize_release_mode(rule_config.release_mode):
            effective_config = replace(rule_config, release_mode=selected_mode)

        lookup: PitFeatureLookup = features["lookup"]
        idx = lookup.latest_index(decision_ms)

        risk = features["risk_by_index"].get(idx) or {}
        coin_windows = {
            window: features["windows"][window].get(idx) or {} for window in (20, 50, 120)
        }

        leader_features = None
        if leader is not None:
            leader_idx = leader["lookup"].latest_index(decision_ms)
            if leader_idx is not None:
                leader_features = leader["risk_by_index"].get(leader_idx)

        decision = evaluate_replay_rules(
            direction=str(ctx.get("direction") or "LONG"),
            asset_class=asset_class,
            leader_features=leader_features,
            coin_risk=risk,
            coin_windows=coin_windows,
            config=effective_config,
        )
        decision["release_mode_selection"] = {
            "mode": selected_mode,
            "source": selection_source,
            "allocation": selection_meta,
        }

        # 把 profile hint 转成回测引擎可执行的分层尺寸比例。
        profile_hint = decision.get("profile_hint")
        if decision.get("allowed", True) and profile_hint:
            cap = decision.get("max_addons")
            layer_count = max(0, int(cap)) if cap is not None else 4
            try:
                decision["addon_size_ratios"] = profile_addon_ratios(
                    str(profile_hint),
                    max_addons=layer_count,
                )
            except Exception:
                # profile 仅为研究增强；转换失败不应改变入场主路径。
                decision["profile_hint"] = None

        codes = list(decision.get("reason_codes") or [])
        macro_policy = decision.get("macro_policy")
        if codes or macro_policy or not decision.get("allowed", True):
            events.append(
                {
                    "coin": coin,
                    "bar_index": ctx.get("bar_index"),
                    "ts": int(bar.get("t", 0)),
                    "decision_ms": decision_ms,
                    "allowed": bool(decision.get("allowed")),
                    "scope": decision.get("gate_scope"),
                    "codes": codes,
                    "size_mult": decision.get("size_mult"),
                    "max_addons": decision.get("max_addons"),
                    "addon_spacing_mult": decision.get("addon_spacing_mult"),
                    "profile_hint": decision.get("profile_hint"),
                    "horizon_signals": decision.get("horizon_signals"),
                    "triggered_horizon_signals": decision.get("triggered_horizon_signals"),
                    "released_horizon_signals": decision.get("released_horizon_signals"),
                    "release_detail": decision.get("release_detail"),
                    "release_mode_selection": decision.get("release_mode_selection"),
                    "heat_reason_codes": decision.get("heat_reason_codes") or [],
                    "release_reason_codes": decision.get("release_reason_codes") or [],
                    "macro_tier": (macro_policy or {}).get("budget_tier"),
                    "macro_new_entries_allowed": (macro_policy or {}).get("new_entries_allowed"),
                    "macro_envelope_pct": (macro_policy or {}).get("class_target_pct"),
                    "anchor_status": risk.get("anchor_status"),
                    "range_position_120d": risk.get("range_position_120d"),
                    "leader_ratio": (
                        (leader_features or {}).get("ratio") if leader_features else None
                    ),
                }
            )
        return decision

    return hook


def variant_configs() -> dict[str, Optional[ReplayRuleConfig]]:
    quality = ReplayRuleConfig(
        enable_quality_gate=True,
        macro_enabled=False,
        heat_enabled=False,
    )

    macro = replace(quality, macro_enabled=True)

    c20_60 = ReplayRuleConfig(
        enable_quality_gate=True,
        heat_enabled=True,
        gain20_threshold=0.60,
        gain50_threshold=None,
        gain120_threshold=None,
        position_threshold=0.80,
        heat_size_mult=0.70,
        heat_spacing_mult=1.15,
        heat_max_addons=3,
    )
    c20_80 = ReplayRuleConfig(
        enable_quality_gate=True,
        heat_enabled=True,
        gain20_threshold=0.80,
        gain50_threshold=None,
        gain120_threshold=None,
        position_threshold=0.80,
        heat_size_mult=0.50,
        heat_spacing_mult=1.25,
        heat_max_addons=2,
    )
    c50_80 = ReplayRuleConfig(
        enable_quality_gate=True,
        heat_enabled=True,
        gain20_threshold=None,
        gain50_threshold=0.80,
        gain120_threshold=None,
        position_threshold=0.80,
        heat_size_mult=0.70,
        heat_spacing_mult=1.15,
        heat_max_addons=3,
    )
    c120_80 = ReplayRuleConfig(
        enable_quality_gate=True,
        heat_enabled=True,
        gain20_threshold=None,
        gain50_threshold=None,
        gain120_threshold=0.80,
        position120_threshold=None,
        heat_size_mult=0.80,
        heat_spacing_mult=1.10,
        heat_max_addons=4,
    )
    combined = ReplayRuleConfig(
        enable_quality_gate=True,
        macro_enabled=True,
        macro_missing_action="allow",
        heat_enabled=True,
        gain20_threshold=0.80,
        gain50_threshold=0.80,
        gain120_threshold=0.80,
        position_threshold=0.80,
        position120_threshold=None,
        heat_size_mult=0.50,
        heat_spacing_mult=1.25,
        heat_max_addons=2,
    )
    time_release = replace(
        combined,
        # D 已使用深度×时间联合分；T 变体测试更重视时间确认、给无时间证据
        # 的深度释放更低基础分，并降低时间确认门槛。
        time_score_floor=0.10,
        time_confirm_threshold=0.45,
        joint_full_release_threshold=0.75,
    )
    depth_only = replace(combined, release_mode="depth_only")
    time_only = replace(combined, release_mode="time_only")
    joint_ablation = replace(combined, release_mode="joint")
    # 隔离宏观关停：只保留数据质量门，比较释放评估器在全部时间段的路径差异。
    release_isolation_base = replace(combined, macro_enabled=False)
    q_depth_only = replace(release_isolation_base, release_mode="depth_only")
    q_time_only = replace(release_isolation_base, release_mode="time_only")
    q_joint = replace(release_isolation_base, release_mode="joint")

    return {
        "A_baseline": None,
        "A1_quality": quality,
        "M_macro_fib": macro,
        "C20_60_D70": c20_60,
        "C20_80_D50": c20_80,
        "C50_80_D70": c50_80,
        "C120_80_D80": c120_80,
        "D_two_layer": combined,
        "T_time_release": time_release,
        "R_depth_only": depth_only,
        "R_time_only": time_only,
        "R_joint": joint_ablation,
        "Q_depth_only": q_depth_only,
        "Q_time_only": q_time_only,
        "Q_joint": q_joint,
    }


def _entry_ts(h4_rows: list[dict[str, Any]], entry_idx: int) -> Optional[int]:
    if 0 <= entry_idx < len(h4_rows):
        return int(h4_rows[entry_idx]["t"])
    return None


def _period_of_ts(ts_ms: Optional[int]) -> str:
    if ts_ms is None:
        return "unknown"
    if ts_ms <= IS_END_MS:
        return "in_sample"
    if ts_ms >= OOS_START_MS:
        return "out_of_sample"
    return "gap"


def summarize_trades(
    coin: str,
    h4_rows: list[dict[str, Any]],
    trades: list[dict[str, Any]],
) -> dict[str, Any]:
    rows = []
    for trade in trades:
        entry_ts = _entry_ts(h4_rows, int(trade.get("entry_idx", -1)))
        rows.append((entry_ts, trade))

    def subset(period: Optional[str] = None):
        selected = [
            (ts, trade) for ts, trade in rows if period is None or _period_of_ts(ts) == period
        ]
        if not selected:
            return {
                "trades": 0,
                "win_rate": None,
                "pnl_usd_sum": 0.0,
                "pnl_pct_median": None,
                "cost_usd_sum": 0.0,
                "levels_dist": {},
                "exit_reasons": {},
            }
        pnls = [float(t.get("pnl_usd") or 0.0) for _, t in selected]
        pnl_pcts = [float(t.get("pnl_pct") or 0.0) for _, t in selected]
        wins = sum(p > 0 for p in pnls)
        levels: dict[str, int] = {}
        reasons: dict[str, int] = {}
        costs = 0.0
        for _, t in selected:
            lv = str(t.get("levels_used"))
            levels[lv] = levels.get(lv, 0) + 1
            reason = str(t.get("exit_reason") or "unknown")
            reasons[reason] = reasons.get(reason, 0) + 1
            costs += float(t.get("transaction_cost_usd") or 0.0) + float(
                t.get("funding_cost_usd") or 0.0
            )
        return {
            "trades": len(selected),
            "win_rate": wins / len(selected),
            "pnl_usd_sum": round(sum(pnls), 2),
            "pnl_pct_median": round(stats.median(pnl_pcts), 4),
            "cost_usd_sum": round(costs, 2),
            "levels_dist": levels,
            "exit_reasons": reasons,
        }

    return {
        "coin": coin,
        "all": subset(),
        "in_sample": subset("in_sample"),
        "out_of_sample": subset("out_of_sample"),
    }


def portfolio_audit(
    coin_h4: dict[str, list[dict[str, Any]]],
    coin_trades: dict[str, list[dict[str, Any]]],
    asset_classes: dict[str, str],
    leverage: float = 5.0,
) -> dict[str, Any]:
    active_by_ts: dict[int, list[tuple[str, dict[str, Any]]]] = {}

    for coin, trades in coin_trades.items():
        rows = coin_h4.get(coin) or []
        for trade in trades:
            entry_idx = int(trade.get("entry_idx", -1))
            exit_idx = int(trade.get("exit_idx", entry_idx))
            if entry_idx < 0 or exit_idx < entry_idx:
                continue
            fills = trade.get("layer_fills") or [
                {"bar_idx": entry_idx, "notional": float(trade.get("total_cost") or 0.0)}
            ]
            fills_by_bar = sorted(
                (int(f.get("bar_idx", entry_idx)), float(f.get("notional") or 0.0)) for f in fills
            )
            fill_cursor = 0
            cumulative_notional = 0.0
            for idx in range(entry_idx, exit_idx + 1):
                while fill_cursor < len(fills_by_bar) and fills_by_bar[fill_cursor][0] <= idx:
                    cumulative_notional += fills_by_bar[fill_cursor][1]
                    fill_cursor += 1
                if idx >= len(rows):
                    continue
                ts = int(rows[idx]["t"])
                active_by_ts.setdefault(ts, []).append(
                    (
                        coin,
                        {
                            "notional": cumulative_notional,
                            "margin": cumulative_notional / max(1.0, leverage),
                            "class": asset_classes.get(coin, "crypto"),
                        },
                    )
                )

    quotas = DEFAULT_CLASS_QUOTAS
    max_total = 0
    max_by_class: dict[str, int] = {}
    peak_margin = 0.0
    breach_bars = 0
    class_breach_bars: dict[str, int] = {}
    breach_entries: set[tuple[str, int]] = set()

    for ts, positions in sorted(active_by_ts.items()):
        class_count: dict[str, int] = {}
        margin_sum = 0.0
        for _coin, pos in positions:
            klass = str(pos["class"])
            class_count[klass] = class_count.get(klass, 0) + 1
            margin_sum += float(pos["margin"])
        max_total = max(max_total, len(positions))
        peak_margin = max(peak_margin, margin_sum)
        for klass, count in class_count.items():
            max_by_class[klass] = max(max_by_class.get(klass, 0), count)
            quota = int(quotas.get(klass, 99))
            if count > quota:
                breach_bars += 1
                class_breach_bars[klass] = class_breach_bars.get(klass, 0) + 1
                for coin, _pos in positions:
                    if asset_classes.get(coin) == klass:
                        breach_entries.add((coin, ts))

    return {
        "active_bars": len(active_by_ts),
        "max_concurrent_positions": max_total,
        "max_class_positions": max_by_class,
        "quotas": quotas,
        "quota_breach_bars": breach_bars,
        "class_breach_bars": class_breach_bars,
        "quota_breach_coin_bars": len(breach_entries),
        "estimated_peak_margin_usd_per_independent_sleeves": round(peak_margin, 2),
        "margin_leverage_assumption": leverage,
        "note": "各币使用独立 10k sleeve 回测；保证金为 layer fills 名义本金/杠杆的估算值。",
    }


def build_portfolio_matches(
    coin_h4: dict[str, list[dict[str, Any]]],
    all_trades: dict[str, list[dict[str, Any]]],
    asset_classes: dict[str, str],
) -> dict[str, Any]:
    """共享现金/类别槽位的交易流组合撮合，跑现金约束与纯槽位约束两个情景。"""

    events_by_coin: dict[str, list[dict[str, Any]]] = {}
    for coin, trades in all_trades.items():
        rows = coin_h4[coin]
        bar_ms = infer_bar_ms(rows) or 14_400_000
        events = []
        for trade in trades:
            try:
                events.append(
                    trade_to_portfolio_event(
                        coin,
                        trade,
                        rows,
                        bar_ms,
                        leverage=PORTFOLIO_LEVERAGE,
                        asset_class=asset_classes.get(coin),
                    )
                )
            except ValueError:
                continue
        events_by_coin[coin] = events

    scenarios = {
        "shared_cash_50k_slots5": 50_000.0,
        "summed_sleeves_130k_slots5": float(len(coin_h4) * 10_000),
    }
    results = {}
    for name, cash in scenarios.items():
        results[name] = simulate_portfolio_trades(
            events_by_coin,
            asset_classes=asset_classes,
            initial_cash_usd=cash,
            class_quotas=DEFAULT_CLASS_QUOTAS,
            total_slots=sum(int(v) for v in DEFAULT_CLASS_QUOTAS.values()) or 5,
            leverage=PORTFOLIO_LEVERAGE,
        )
    return {
        "default_scenario": "shared_cash_50k_slots5",
        "leverage": PORTFOLIO_LEVERAGE,
        "class_quotas": dict(DEFAULT_CLASS_QUOTAS),
        "scenarios": results,
        "note": (
            "Trade-stream path-dependent cash/slot matching. Rejected trades do not "
            "recompute the coin's later martingale path."
        ),
    }


def aggregate_variant(
    variant: str,
    per_coin: dict[str, dict[str, Any]],
    events: dict[str, list[dict[str, Any]]],
    baseline_trades: dict[str, list[dict[str, Any]]],
    coin_h4: dict[str, list[dict[str, Any]]],
    asset_classes: dict[str, str],
) -> dict[str, Any]:
    all_trades: dict[str, list[dict[str, Any]]] = {}
    summaries = {}
    flat_trades: list[tuple[str, dict[str, Any]]] = []
    for coin, result in per_coin.items():
        trades = result.get("trades") or []
        all_trades[coin] = trades
        summaries[coin] = summarize_trades(coin, coin_h4[coin], trades)
        flat_trades.extend((coin, t) for t in trades)

    period_totals = {}
    for period in ("all", "in_sample", "out_of_sample"):
        if period == "all":
            selected = flat_trades
        else:
            selected = []
            for coin, trade in flat_trades:
                ts = _entry_ts(coin_h4[coin], int(trade.get("entry_idx", -1)))
                if _period_of_ts(ts) == period:
                    selected.append((coin, trade))
        pnls = [float(t.get("pnl_usd") or 0.0) for _, t in selected]
        pnl_pcts = [float(t.get("pnl_pct") or 0.0) for _, t in selected]
        period_totals[period] = {
            "trades": len(selected),
            "win_rate": (sum(p > 0 for p in pnls) / len(pnls)) if pnls else None,
            "pnl_usd_sum": round(sum(pnls), 2),
            "pnl_pct_median": round(stats.median(pnl_pcts), 4) if pnl_pcts else None,
            "cost_usd_sum": round(
                sum(
                    float(t.get("transaction_cost_usd") or 0.0)
                    + float(t.get("funding_cost_usd") or 0.0)
                    for _, t in selected
                ),
                2,
            ),
        }

    # 已实现 PnL 时间序列回撤（按平仓 idx 排序；不是浮亏回撤）。
    exit_points = []
    for coin, trade in flat_trades:
        rows = coin_h4[coin]
        exit_idx = int(trade.get("exit_idx", -1))
        ts = int(rows[exit_idx]["t"]) if 0 <= exit_idx < len(rows) else 0
        exit_points.append((ts, float(trade.get("pnl_usd") or 0.0)))
    cumulative = 0.0
    peak = 0.0
    max_dd_usd = 0.0
    for _ts, pnl in sorted(exit_points):
        cumulative += pnl
        peak = max(peak, cumulative)
        max_dd_usd = max(max_dd_usd, peak - cumulative)

    block_events = []
    heat_events = []
    release_events = []
    for _coin, coin_events in events.items():
        for event in coin_events:
            if event.get("allowed") is False:
                block_events.append(event)
            elif event.get("heat_reason_codes"):
                heat_events.append(event)
            if event.get("release_reason_codes"):
                release_events.append(event)

    baseline_entry_map: dict[tuple[str, int], dict[str, Any]] = {}
    for coin, trades in baseline_trades.items():
        for trade in trades:
            baseline_entry_map[(coin, int(trade.get("entry_idx", -1)))] = trade

    counterfactual = []
    for event in block_events:
        trade = baseline_entry_map.get((event["coin"], int(event.get("bar_index", -1))))
        if trade is not None:
            counterfactual.append(
                {
                    "coin": event["coin"],
                    "bar_index": event["bar_index"],
                    "ts": event["ts"],
                    "codes": event["codes"],
                    "baseline_pnl_usd": trade.get("pnl_usd"),
                    "baseline_pnl_pct": trade.get("pnl_pct"),
                    "baseline_levels": trade.get("levels_used"),
                    "baseline_total_cost": trade.get("total_cost"),
                    "exit_reason": trade.get("exit_reason"),
                }
            )

    cf_pnls = [float(x["baseline_pnl_usd"] or 0.0) for x in counterfactual]
    nonblocking_codes = {
        "COIN_SHORT_HEAT",
        "COIN_MEDIUM_HEAT",
        "COIN_STRUCTURAL_EXTENSION",
    }
    code_counts: dict[str, int] = {}
    release_code_counts: dict[str, int] = {}
    for event in block_events:
        release_codes = set(event.get("release_reason_codes") or [])
        for code in event.get("codes") or []:
            if code in release_codes or code in nonblocking_codes or code.endswith("_RELEASE"):
                continue
            code_counts[code] = code_counts.get(code, 0) + 1
    for event in release_events:
        for code in event.get("release_reason_codes") or []:
            release_code_counts[code] = release_code_counts.get(code, 0) + 1

    audit = portfolio_audit(coin_h4, all_trades, asset_classes)
    portfolio_match = build_portfolio_matches(coin_h4, all_trades, asset_classes)

    return {
        "variant": variant,
        "period_summary": period_totals,
        "realized_drawdown": {
            "max_dd_usd_summed_sleeves": round(max_dd_usd, 2),
            "sleeve_capital_usd": len(coin_h4) * 10_000,
        },
        "block_events": len(block_events),
        "block_code_counts": code_counts,
        "heat_adjustment_events": len(heat_events),
        "release_events": len(release_events),
        "release_code_counts": release_code_counts,
        "blocked_baseline_entries_matched": len(counterfactual),
        "blocked_baseline_pnl_sum_usd": round(sum(cf_pnls), 2),
        "blocked_baseline_would_have_won": sum(p > 0 for p in cf_pnls),
        "counterfactual_trades": counterfactual,
        "portfolio_audit": audit,
        "portfolio_match": portfolio_match,
        "coin_summaries": summaries,
        "events": events,
    }


def _print_table(results: list[dict[str, Any]]) -> None:
    print("\n" + "=" * 118)
    print("V15 两层风险规则历史回放（独立 10k sleeve/币；成本 5bp 双边 + 5bp 平仓滑点）")
    print("=" * 118)
    header = (
        f"{'variant':20s} {'trades':>6s} {'win%':>6s} {'PnL$':>10s} "
        f"{'med%':>7s} {'DD$':>9s} {'block':>5s} {'cfPnL$':>9s} {'heat':>5s} {'maxPos':>6s}"
    )
    print(header)
    print("-" * 118)
    for r in results:
        allp = r["period_summary"]["all"]
        win = allp.get("win_rate")
        print(
            f"{r['variant']:20s} {allp['trades']:6d} "
            f"{(win * 100 if win is not None else 0):6.1f} "
            f"{allp['pnl_usd_sum']:10.1f} {allp.get('pnl_pct_median') or 0:7.2f} "
            f"{r['realized_drawdown']['max_dd_usd_summed_sleeves']:9.1f} "
            f"{r['block_events']:5d} {r['blocked_baseline_pnl_sum_usd']:9.1f} "
            f"{r['heat_adjustment_events']:5d} "
            f"{r['portfolio_audit']['max_concurrent_positions']:6d}"
        )
    print("-" * 118)
    print("样本内/外交易数与 PnL：")
    for r in results:
        ins = r["period_summary"]["in_sample"]
        oos = r["period_summary"]["out_of_sample"]
        print(
            f"  {r['variant']:20s} IS n={ins['trades']:3d} pnl={ins['pnl_usd_sum']:9.1f} | "
            f"OOS n={oos['trades']:3d} pnl={oos['pnl_usd_sum']:9.1f}"
        )
    print("=" * 118)


def main() -> int:
    parser = argparse.ArgumentParser(description="V15 两层风险规则研究回放")
    parser.add_argument("--coins", default=",".join(DEFAULT_COINS))
    parser.add_argument("--variants", default=",".join(VARIANT_ORDER))
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--h4-limit", type=int, default=4500)
    parser.add_argument("--daily-limit", type=int, default=900)
    parser.add_argument("--weekly-limit", type=int, default=300)
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    coins = [x.strip().upper() for x in args.coins.split(",") if x.strip()]
    selected_variants = [x.strip() for x in args.variants.split(",") if x.strip()]
    configs = variant_configs()
    unknown = [v for v in selected_variants if v not in configs]
    if unknown:
        raise SystemExit(f"unknown variants: {unknown}; choices={list(configs)}")

    evaluator_config = load_risk_evaluator_config()
    bundles: dict[str, dict[str, list[dict[str, Any]]]] = {}
    features: dict[str, dict[str, Any]] = {}
    coin_h4: dict[str, list[dict[str, Any]]] = {}
    asset_classes: dict[str, str] = {}

    for coin in coins:
        h4 = cached_okx_candles(coin, "4h", args.h4_limit, refresh=args.refresh)
        daily = cached_okx_candles(coin, "1d", args.daily_limit, refresh=args.refresh)
        weekly = cached_okx_candles(coin, "1w", args.weekly_limit, refresh=args.refresh)
        if len(h4) < 200 or len(daily) < 60:
            print(f"SKIP {coin}: insufficient bars h4={len(h4)} daily={len(daily)}")
            continue
        bundles[coin] = {"4h": h4, "1d": daily, "1w": weekly}
        coin_h4[coin] = h4
        asset_classes[coin] = resolve_asset_class(coin, overrides={})
        features[coin] = build_coin_features(coin, daily, weekly, evaluator_config)
        print(f"loaded {coin}: h4={len(h4)} daily={len(daily)} weekly={len(weekly)}")

    # 龙头数据（加密 BTC；美股 SPY 不可用时保留 None 并在原因码中记录）。
    leaders: dict[str, Optional[dict[str, Any]]] = {}
    for klass, leader_coin in DEFAULT_BUDGET_LEADERS.items():
        if leader_coin in features:
            leaders[klass] = features[leader_coin]
            continue
        daily = cached_okx_candles(leader_coin, "1d", args.daily_limit, refresh=args.refresh)
        weekly = cached_okx_candles(leader_coin, "1w", args.weekly_limit, refresh=args.refresh)
        h4 = cached_okx_candles(leader_coin, "4h", args.h4_limit, refresh=args.refresh)
        if len(daily) >= 60:
            bundles[leader_coin] = {"4h": h4, "1d": daily, "1w": weekly}
            leaders[klass] = build_coin_features(leader_coin, daily, weekly, evaluator_config)
            print(f"loaded leader {leader_coin} for {klass}")
        else:
            leaders[klass] = None
            print(f"leader {leader_coin} unavailable for {klass}")

    original_fetch = bt.fetch_klines
    bt.fetch_klines = okx_fetch_klines_factory(bundles, args.refresh)  # type: ignore[assignment]

    # 回测器首次运行存在跨次状态预热导致的路径轻微漂移。每个币先做一次丢弃的
    # warm-up，再生成 baseline 对照，确保 baseline 与各 hook 变体在同一状态基线上。
    run_kwargs = {
        "initial_capital": 10_000.0,
        "base_position_pct": 0.05,
        "confidence_threshold": 0,
        "long_only": True,
        "use_btc_windvane": False,
        "use_direction_gate": True,
        "use_kelly": False,
        "use_atr": True,
        "use_elder_ray": True,
        "use_trailing_tp": False,
        "trading_fee_rate": 0.0005,
        "exit_slippage_rate": 0.0005,
    }

    variant_per_coin: dict[str, dict[str, dict[str, Any]]] = {v: {} for v in selected_variants}
    variant_events: dict[str, dict[str, list[dict[str, Any]]]] = {v: {} for v in selected_variants}
    baseline_trades: dict[str, list[dict[str, Any]]] = {}
    baseline_results: dict[str, dict[str, Any]] = {}

    try:
        for coin, h4_rows in coin_h4.items():
            # 丢弃首次预热结果；不进入统计。
            bt.run_backtest(coin, klines=copy.deepcopy(h4_rows), **run_kwargs)

            baseline_result = bt.run_backtest(
                coin,
                klines=copy.deepcopy(h4_rows),
                **run_kwargs,
            )
            if "error" in baseline_result:
                print(f"ERROR baseline/{coin}: {baseline_result['error']}")
                continue
            baseline_results[coin] = baseline_result
            baseline_trades[coin] = baseline_result.get("trades") or []
            if "A_baseline" in variant_per_coin:
                variant_per_coin["A_baseline"][coin] = baseline_result

            h4_ms = infer_bar_ms(h4_rows) or 14_400_000
            klass = asset_classes.get(coin, "crypto")

            for variant in selected_variants:
                if variant == "A_baseline":
                    continue
                rule_config = configs[variant]
                coin_events: list[dict[str, Any]] = []
                variant_events[variant][coin] = coin_events
                hook = make_hook(
                    coin=coin,
                    asset_class=klass,
                    features=features[coin],
                    leader=leaders.get(klass),
                    h4_ms=h4_ms,
                    rule_config=rule_config or variant_configs()["A1_quality"],
                    events=coin_events,
                )
                result = bt.run_backtest(
                    coin,
                    klines=copy.deepcopy(h4_rows),
                    entry_risk_hook=hook,
                    **run_kwargs,
                )
                if "error" in result:
                    print(f"ERROR {variant}/{coin}: {result['error']}")
                    continue
                variant_per_coin[variant][coin] = result
            print(f"completed all variants for {coin}")

        all_results: list[dict[str, Any]] = []
        for variant in selected_variants:
            rule_config = configs[variant]
            aggregated = aggregate_variant(
                variant,
                variant_per_coin[variant],
                variant_events[variant],
                baseline_trades,
                coin_h4,
                asset_classes,
            )
            aggregated["rule_config"] = (
                {k: v for k, v in vars(rule_config).items() if k != "extra"}
                if rule_config is not None
                else None
            )
            all_results.append(aggregated)
            print(
                f"done {variant}: trades={aggregated['period_summary']['all']['trades']} "
                f"blocks={aggregated['block_events']} heat={aggregated['heat_adjustment_events']}"
            )
    finally:
        bt.fetch_klines = original_fetch  # type: ignore[assignment]

    _print_table(all_results)

    output_path = (
        Path(args.output)
        if args.output
        else (
            DATA_DIR
            / f"risk_layer_replay_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
        )
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(
            {
                "generated_at_ms": int(time.time() * 1000),
                "coins": list(coin_h4),
                "asset_classes": asset_classes,
                "sample_split": {
                    "in_sample_end_ms": IS_END_MS,
                    "out_of_sample_start_ms": OOS_START_MS,
                },
                "note": (
                    "Independent per-coin sleeves and trade-stream portfolio audit; "
                    "not path-dependent shared-cash/class-slot matching."
                ),
                "results": all_results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    latest = DATA_DIR / "latest.json"
    latest.write_text(output_path.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"\nJSON: {output_path}")
    print(f"LATEST: {latest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
