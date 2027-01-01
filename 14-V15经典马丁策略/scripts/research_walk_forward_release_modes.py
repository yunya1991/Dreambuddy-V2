#!/usr/bin/env python3
"""三类风险释放器的滚动 walk-forward 按币选择研究脚本（不下单）。

流程：
1. 分别回放 depth_only / time_only / joint 三条固定模式，形成并行影子战绩；
2. 每个 UTC 周一只使用此前已平仓交易，按风险调整分数 + 样本门槛 + 切换迟滞，
   为每个币生成 release-mode allocation；
3. 用 PIT WeeklyAllocationProvider 驱动 W_walk_forward 自适应回测；
4. 输出周度 allocation JSON、切换稳定性统计和收益/回撤对照。

注意：选择器证据来自三条“固定模式并行轨道”的已平仓交易，而不是切换后的自适应
路径本身。这等价于三个 shadow 策略并行记账后做元选择；它不是共享现金/槽位的组合
撮合器。运行依赖 PYTHONPATH=lib:core:scripts，不新增 sys.path 拼接。
"""

from __future__ import annotations

import argparse
import copy
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import release_mode_selector as selector
import research_backtest_risk_layers as rb

FIXED_VARIANTS = ("R_depth_only", "R_time_only", "R_joint")
VARIANT_MODE = {
    "R_depth_only": "depth_only",
    "R_time_only": "time_only",
    "R_joint": "joint",
}
ADAPTIVE_VARIANT = "W_walk_forward"


def _build_market_data(coins: list[str], args):
    evaluator_config = rb.load_risk_evaluator_config()
    bundles: dict[str, dict[str, list[dict[str, Any]]]] = {}
    features: dict[str, dict[str, Any]] = {}
    coin_h4: dict[str, list[dict[str, Any]]] = {}
    asset_classes: dict[str, str] = {}

    for coin in coins:
        h4 = rb.cached_okx_candles(coin, "4h", args.h4_limit, refresh=args.refresh)
        daily = rb.cached_okx_candles(coin, "1d", args.daily_limit, refresh=args.refresh)
        weekly = rb.cached_okx_candles(coin, "1w", args.weekly_limit, refresh=args.refresh)
        if len(h4) < 200 or len(daily) < 60:
            print(f"SKIP {coin}: insufficient bars h4={len(h4)} daily={len(daily)}")
            continue
        bundles[coin] = {"4h": h4, "1d": daily, "1w": weekly}
        coin_h4[coin] = h4
        asset_classes[coin] = rb.resolve_asset_class(coin, overrides={})
        features[coin] = rb.build_coin_features(coin, daily, weekly, evaluator_config)
        print(f"loaded {coin}: h4={len(h4)} daily={len(daily)} weekly={len(weekly)}")

    leaders: dict[str, Optional[dict[str, Any]]] = {}
    for klass, leader_coin in rb.DEFAULT_BUDGET_LEADERS.items():
        if leader_coin in features:
            leaders[klass] = features[leader_coin]
            continue
        daily = rb.cached_okx_candles(leader_coin, "1d", args.daily_limit, refresh=args.refresh)
        weekly = rb.cached_okx_candles(leader_coin, "1w", args.weekly_limit, refresh=args.refresh)
        h4 = rb.cached_okx_candles(leader_coin, "4h", args.h4_limit, refresh=args.refresh)
        if len(daily) >= 60:
            bundles[leader_coin] = {"4h": h4, "1d": daily, "1w": weekly}
            leaders[klass] = rb.build_coin_features(leader_coin, daily, weekly, evaluator_config)
            print(f"loaded leader {leader_coin} for {klass}")
        else:
            leaders[klass] = None
            print(f"leader {leader_coin} unavailable for {klass}")

    return bundles, features, coin_h4, asset_classes, leaders


def _trade_outcomes(
    per_coin: dict[str, dict[str, Any]],
    coin_h4: dict[str, list[dict[str, Any]]],
    h4_ms: dict[str, int],
    mode: str,
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    outcomes: dict[str, dict[str, list[dict[str, Any]]]] = {mode: {}}
    for coin, result in per_coin.items():
        rows = coin_h4[coin]
        bar_ms = h4_ms[coin]
        rows_out = []
        for trade in result.get("trades") or []:
            try:
                rows_out.append(
                    selector.outcome_from_backtest_trade(coin, mode, trade, rows, bar_ms)
                )
            except ValueError:
                continue
        outcomes[mode][coin] = rows_out
    return outcomes


def _all_outcomes(
    all_per_coin: dict[str, dict[str, dict[str, Any]]],
    coin_h4,
    h4_ms,
):
    merged: dict[str, dict[str, list[dict[str, Any]]]] = {
        selector.RELEASE_MODE_DEPTH_ONLY: {},
        selector.RELEASE_MODE_TIME_ONLY: {},
        selector.RELEASE_MODE_JOINT: {},
    }
    for variant, mode in VARIANT_MODE.items():
        part = _trade_outcomes(all_per_coin[variant], coin_h4, h4_ms, mode)
        merged[mode].update(part[mode])
    return merged


def allocation_stability(artifact: dict[str, Any]) -> dict[str, Any]:
    weeks = artifact.get("weeks") or []
    coins = artifact.get("coins") or []
    per_coin: dict[str, Any] = {}
    reason_counts: Counter[str] = Counter()
    mode_week_counts: Counter[str] = Counter()
    total_weekly_switches = 0
    changes_after_first_week = 0

    for coin in coins:
        sequence: list[str] = []
        reasons: Counter[str] = Counter()
        pending_weeks = 0
        for week in weeks:
            selection = (week.get("allocations") or {}).get(coin) or {}
            mode = selection.get("mode") or selector.DEFAULT_RELEASE_MODE
            sequence.append(mode)
            mode_week_counts[mode] += 1
            reason = str(selection.get("reason") or "unknown")
            reason_counts[reason] += 1
            reasons[reason] += 1
            if selection.get("switched") is True:
                total_weekly_switches += 1
            if selection.get("pending_mode"):
                pending_weeks += 1
        changes = sum(1 for prev, cur in zip(sequence, sequence[1:], strict=False) if prev != cur)
        changes_after_first_week += changes
        per_coin[coin] = {
            "mode_weeks": dict(Counter(sequence)),
            "mode_changes_between_weeks": changes,
            "pending_weeks": pending_weeks,
            "reasons": dict(reasons),
            "first_mode": sequence[0] if sequence else None,
            "latest_mode": sequence[-1] if sequence else None,
        }

    return {
        "week_count": len(weeks),
        "coin_count": len(coins),
        "all_coin_week_switches_including_initial": total_weekly_switches,
        "mode_changes_between_consecutive_weeks": changes_after_first_week,
        "mode_week_distribution": dict(mode_week_counts),
        "reason_counts": dict(reason_counts),
        "per_coin": per_coin,
    }


def _print_comparison(rows: list[dict[str, Any]]) -> None:
    print("\n" + "=" * 112)
    print("滚动 walk-forward 释放器选择（独立 10k sleeve/币；选择仅用已平仓交易）")
    print("=" * 112)
    print(
        f"{'variant':22s} {'trades':>6s} {'PnL$':>10s} {'IS$':>10s} {'OOS$':>10s} {'DD$':>9s} {'heat':>5s}"
    )
    for row in rows:
        periods = row.get("period_summary") or {}
        allp = periods.get("all") or {}
        isp = periods.get("in_sample") or {}
        oosp = periods.get("out_of_sample") or {}
        dd = (row.get("realized_drawdown") or {}).get("max_dd_usd_summed_sleeves")
        print(
            f"{row['variant']:22s} {allp.get('trades', 0):6d} "
            f"{allp.get('pnl_usd_sum', 0):10.1f} "
            f"{isp.get('pnl_usd_sum', 0):10.1f} "
            f"{oosp.get('pnl_usd_sum', 0):10.1f} "
            f"{dd or 0:9.1f} {row.get('heat_adjustment_events', 0):5d}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="V15 release-mode walk-forward selector")
    parser.add_argument("--coins", default=",".join(rb.DEFAULT_COINS))
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--h4-limit", type=int, default=4500)
    parser.add_argument("--daily-limit", type=int, default=900)
    parser.add_argument("--weekly-limit", type=int, default=300)
    parser.add_argument("--lookback-days", type=int, default=180)
    parser.add_argument("--min-closed-trades", type=int, default=3)
    parser.add_argument("--min-score-edge", type=float, default=0.05)
    parser.add_argument("--confirmation-weeks", type=int, default=2)
    parser.add_argument("--allocation-output", default="")
    parser.add_argument("--replay-output", default="")
    parser.add_argument(
        "--skip-adaptive",
        action="store_true",
        help="只生成周度 allocation，不再跑 W_walk_forward 自适应回放（生产 timer 使用）",
    )
    args = parser.parse_args()

    coins = [x.strip().upper() for x in args.coins.split(",") if x.strip()]
    selector_config = selector.ReleaseModeSelectorConfig(
        lookback_days=args.lookback_days,
        min_closed_trades=args.min_closed_trades,
        min_score_edge=args.min_score_edge,
        confirmation_weeks=args.confirmation_weeks,
    ).validated()

    bundles, features, coin_h4, asset_classes, leaders = _build_market_data(coins, args)
    if not coin_h4:
        raise SystemExit("no coins with sufficient data")

    h4_ms = {coin: rb.infer_bar_ms(rows) or 14_400_000 for coin, rows in coin_h4.items()}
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
    configs = rb.variant_configs()
    original_fetch = rb.bt.fetch_klines
    rb.bt.fetch_klines = rb.okx_fetch_klines_factory(bundles, args.refresh)  # type: ignore[assignment]

    fixed_per_coin: dict[str, dict[str, dict[str, Any]]] = {v: {} for v in FIXED_VARIANTS}
    fixed_events: dict[str, dict[str, list[dict[str, Any]]]] = {v: {} for v in FIXED_VARIANTS}
    try:
        for coin, rows in coin_h4.items():
            rb.bt.run_backtest(coin, klines=copy.deepcopy(rows), **run_kwargs)
            klass = asset_classes[coin]
            for variant in FIXED_VARIANTS:
                events: list[dict[str, Any]] = []
                fixed_events[variant][coin] = events
                hook = rb.make_hook(
                    coin=coin,
                    asset_class=klass,
                    features=features[coin],
                    leader=leaders.get(klass),
                    h4_ms=h4_ms[coin],
                    rule_config=configs[variant],
                    events=events,
                )
                result = rb.bt.run_backtest(
                    coin,
                    klines=copy.deepcopy(rows),
                    entry_risk_hook=hook,
                    **run_kwargs,
                )
                if "error" in result:
                    print(f"ERROR {variant}/{coin}: {result['error']}")
                    continue
                fixed_per_coin[variant][coin] = result
            print(f"fixed modes completed for {coin}")
    finally:
        rb.bt.fetch_klines = original_fetch  # type: ignore[assignment]

    outcomes = _all_outcomes(fixed_per_coin, coin_h4, h4_ms)
    first_bar_ms = min(int(rows[0]["t"]) for rows in coin_h4.values())
    last_close_ms = max(int(rows[-1]["t"]) + h4_ms[coin] for coin, rows in coin_h4.items())
    first_close_ms = min(int(rows[0]["t"]) + h4_ms[coin] for coin, rows in coin_h4.items())
    grid = selector.weekly_grid(first_close_ms, last_close_ms)
    artifact = selector.build_weekly_allocations(
        outcomes,
        grid,
        selector_config,
        coins=list(coin_h4),
    )
    artifact["sample_split"] = {
        "in_sample_end_ms": rb.IS_END_MS,
        "out_of_sample_start_ms": rb.OOS_START_MS,
    }
    artifact["data_range"] = {
        "first_bar_open_ms": first_bar_ms,
        "last_bar_close_ms": last_close_ms,
    }

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    allocation_path = (
        Path(args.allocation_output)
        if args.allocation_output
        else (rb.DATA_DIR / "release_mode_allocations" / f"release_mode_allocation_{stamp}.json")
    )
    selector.write_allocation_artifact(artifact, allocation_path)
    current_allocation = rb.DATA_DIR / "release_mode_allocation.json"
    selector.write_allocation_artifact(artifact, current_allocation)
    print(f"allocation archive: {allocation_path}")
    print(f"allocation current: {current_allocation}")

    provider = selector.WeeklyAllocationProvider(artifact)
    adaptive_per_coin: dict[str, dict[str, Any]] = {}
    adaptive_events: dict[str, list[dict[str, Any]]] = {}

    if args.skip_adaptive:
        print("skip adaptive replay (--skip-adaptive); allocation artifact is ready")
    else:
        rb.bt.fetch_klines = rb.okx_fetch_klines_factory(bundles, args.refresh)  # type: ignore[assignment]
        try:
            for coin, rows in coin_h4.items():
                # 与固定模式相同的一次性预热，降低首次运行漂移。
                rb.bt.run_backtest(coin, klines=copy.deepcopy(rows), **run_kwargs)
                events: list[dict[str, Any]] = []
                adaptive_events[coin] = events
                hook = rb.make_hook(
                    coin=coin,
                    asset_class=asset_classes[coin],
                    features=features[coin],
                    leader=leaders.get(asset_classes[coin]),
                    h4_ms=h4_ms[coin],
                    rule_config=configs["R_joint"],
                    events=events,
                    release_mode_provider=provider.mode_provider,
                )
                result = rb.bt.run_backtest(
                    coin,
                    klines=copy.deepcopy(rows),
                    entry_risk_hook=hook,
                    **run_kwargs,
                )
                if "error" in result:
                    print(f"ERROR {ADAPTIVE_VARIANT}/{coin}: {result['error']}")
                    continue
                adaptive_per_coin[coin] = result
                print(f"adaptive completed for {coin}")
        finally:
            rb.bt.fetch_klines = original_fetch  # type: ignore[assignment]

    fixed_results = []
    for variant in FIXED_VARIANTS:
        aggregated = rb.aggregate_variant(
            variant,
            fixed_per_coin[variant],
            fixed_events[variant],
            {},
            coin_h4,
            asset_classes,
        )
        aggregated["rule_config"] = {
            k: v for k, v in vars(configs[variant]).items() if k != "extra"
        }
        fixed_results.append(aggregated)

    rows = list(fixed_results)
    if not args.skip_adaptive:
        adaptive_result = rb.aggregate_variant(
            ADAPTIVE_VARIANT,
            adaptive_per_coin,
            adaptive_events,
            {},
            coin_h4,
            asset_classes,
        )
        adaptive_result["selection"] = {
            "provider": "WeeklyAllocationProvider",
            "allocation_schema": selector.ALLOCATION_SCHEMA,
            "allocation_path": str(allocation_path),
            "current_allocation_path": str(current_allocation),
        }
        rows.append(adaptive_result)

    stability = allocation_stability(artifact)
    mode_counts = Counter()
    for coin_events in adaptive_events.values():
        for event in coin_events:
            selected = event.get("release_mode_selection") or {}
            if selected.get("mode"):
                mode_counts[selected["mode"]] += 1
    stability["adaptive_logged_event_mode_counts"] = dict(mode_counts)

    _print_comparison(rows)
    print("\n切换稳定性：")
    print(
        f"  weeks={stability['week_count']} coins={stability['coin_count']} "
        f"consecutive_week_changes={stability['mode_changes_between_consecutive_weeks']} "
        f"switches_incl_initial={stability['all_coin_week_switches_including_initial']}"
    )
    print(f"  mode-weeks={stability['mode_week_distribution']}")
    print(f"  reasons={stability['reason_counts']}")

    replay_payload = {
        "schema": "v15_walk_forward_release_replay/v1",
        "generated_at_ms": int(time.time() * 1000),
        "allocation_path": str(allocation_path),
        "current_allocation_path": str(current_allocation),
        "selector_config": selector_config.__dict__,
        "stability": stability,
        "results": rows,
        "note": (
            "Selector evidence is from parallel fixed-mode closed trades; "
            "independent sleeves only, not shared-cash/slot portfolio matching."
        ),
    }
    replay_path = (
        Path(args.replay_output)
        if args.replay_output
        else (rb.DATA_DIR / "release_mode_allocations" / f"walk_forward_replay_{stamp}.json")
    )
    replay_path.parent.mkdir(parents=True, exist_ok=True)
    replay_path.write_text(
        json.dumps(replay_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    latest_replay = rb.DATA_DIR / "walk_forward_release_latest.json"
    latest_replay.write_text(
        json.dumps(replay_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nreplay JSON: {replay_path}")
    print(f"latest: {latest_replay}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
