"""把 V15 回测交易按风险格 × profile 聚合成寻优器证据。

设计要点：
- 每个资产/profile/参数集必须是**独立回测 run**；不能事后给同一批交易贴不同
  profile 标签来冒充三套分层结果。
- 风险标签只使用入场 K 线时点之前已收盘的日/周 K，由
  ``martin_risk_evaluator`` 完成截断，避免前视。
- 本模块只做标签、聚合和统计；真实 walk-forward/PBO/参数高原需要更重的回测
  矩阵，若 run 未提供对应证据，cell report 保持缺失，治理门禁会 fail-closed。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional, Sequence

from asset_budget_policy import resolve_asset_class
from martin_risk_evaluator import evaluate_risk_params
from optimizer_validation import (
    build_performance_matrix,
    build_plateau_evidence,
    build_walk_forward_evidence,
    compute_cscv_pbo,
    plan_walk_forward_windows,
)
from strategy_optimizer_governance import (
    DEFAULT_LAYER_PROFILES,
    DEFAULT_STRATEGY_IDS,
    bootstrap_mean_ci,
    deflated_sharpe_ratio,
)
from stress_loss_audit import build_backtest_grid_evidence

DEFAULT_STRATEGY_ID = DEFAULT_STRATEGY_IDS[0]
_PARAM_SETS = ("champion", "candidate")


def profile_addon_ratios(profile: str, *, max_addons: int = 3) -> list[float]:
    """返回各加仓层相对首单金额的比例，供 v15_backtest 的 size ratios 使用。"""

    from capital_manager import BASE_POSITION_PCT, _active_grid_weights

    _, weights, _ = _active_grid_weights(BASE_POSITION_PCT, profile, max_addons=max_addons)
    base = max(1e-12, float(weights[0]))
    return [float(w) / base for w in weights[1 : max_addons + 1]]


def _trade_return_fraction(trade: Mapping[str, Any]) -> float:
    try:
        return float(trade.get("pnl_pct") or 0.0) / 100.0
    except (TypeError, ValueError):
        return 0.0


def _cycle_efficiency_pct(trades: Sequence[Mapping[str, Any]]) -> tuple[float, float, float]:
    pnl_sum = 0.0
    cost_sum = 0.0
    for trade in trades:
        pnl_sum += float(trade.get("pnl_usd") or 0.0)
        cost_sum += float(trade.get("total_cost") or 0.0)

    if cost_sum > 1e-12:
        efficiency = pnl_sum / cost_sum * 100.0
    else:
        returns = [_trade_return_fraction(t) * 100.0 for t in trades]
        efficiency = sum(returns) / len(returns) if returns else 0.0
    return efficiency, pnl_sum, cost_sum


def _per_cycle_sharpe(returns: Sequence[float]) -> Optional[float]:
    values = [float(x) for x in returns if x == x]
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    variance = sum((x - mean) ** 2 for x in values) / (len(values) - 1)
    std = variance**0.5
    if std <= 1e-12:
        return None
    return mean / std


def label_trade_at_entry(
    trade: Mapping[str, Any],
    *,
    klines_4h: Sequence[Mapping[str, Any]],
    daily_candles: Sequence[Mapping[str, Any]],
    weekly_candles: Sequence[Mapping[str, Any]] | None = None,
    symbol: str = "",
    asset_class: str | None = None,
    evaluator: Callable[..., Mapping[str, Any]] = evaluate_risk_params,
) -> dict[str, Any]:
    """用入场 K 线索引对应的时间戳重放风险评估。"""

    entry_idx = int(trade.get("entry_idx") or 0)
    if not klines_4h or entry_idx < 0 or entry_idx >= len(klines_4h):
        return {
            "risk_type": "unknown",
            "risk_band": "unknown",
            "trend_state": "unknown",
            "asset_class": asset_class or resolve_asset_class(symbol),
            "label_error": "ENTRY_INDEX_OUT_OF_RANGE",
        }

    entry_bar = klines_4h[entry_idx]
    entry_ts = int(entry_bar.get("t") or entry_bar.get("ts") or 0)
    entry_price = None
    try:
        entry_price = float(trade.get("entry_price") or entry_bar.get("c"))
    except (TypeError, ValueError):
        entry_price = None

    risk = evaluator(
        symbol,
        daily_candles=daily_candles,
        weekly_candles=weekly_candles or [],
        as_of_price=entry_price,
        as_of_ms=entry_ts,
    )
    return {
        "risk_type": risk.get("risk_type") or "unknown",
        "depth_band": risk.get("depth_band"),
        "risk_band": risk.get("risk_band"),
        "trend_state": risk.get("trend_state") or "unknown",
        "asset_class": asset_class or resolve_asset_class(symbol),
        "ratio": risk.get("ratio"),
        "drawdown_from_high": risk.get("drawdown_from_high"),
        "structure_confirmation": risk.get("structure_confirmation"),
        "labeled_at_ms": entry_ts,
        "data_quality": risk.get("data_quality"),
    }


def _default_labeler(trade: Mapping[str, Any], run: Mapping[str, Any]) -> dict[str, Any]:
    return label_trade_at_entry(
        trade,
        klines_4h=run.get("klines_4h") or [],
        daily_candles=run.get("daily_candles") or [],
        weekly_candles=run.get("weekly_candles") or [],
        symbol=str(run.get("symbol") or ""),
        asset_class=run.get("asset_class"),
    )


def _trade_ts(trade: Mapping[str, Any]) -> float:
    label = trade.get("risk_label") if isinstance(trade.get("risk_label"), Mapping) else {}
    try:
        return float(label.get("labeled_at_ms") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _computed_statistical_evidence(
    *,
    bucket: Mapping[str, Any],
    candidate_trades: Sequence[Mapping[str, Any]],
    candidate_eff: float,
    block_edges_ms: Optional[Sequence[float]],
    wf_config: Optional[Mapping[str, Any]],
) -> dict[str, Any]:
    """从 grid/fold runs 计算 CSCV/PBO、参数高原和 walk-forward 证据。"""

    result: dict[str, Any] = {}

    config_trades = bucket.get("config_trades") or {}
    if block_edges_ms and config_trades:
        observations: dict[str, list[dict[str, float]]] = {
            "candidate": [
                {
                    "ts": _trade_ts(trade),
                    "return_pct": _trade_return_fraction(trade) * 100.0,
                }
                for trade in candidate_trades
            ]
        }
        config_scores: list[dict[str, Any]] = []
        for name, trades in config_trades.items():
            if name == "candidate":
                continue
            observations[name] = [
                {
                    "ts": _trade_ts(trade),
                    "return_pct": _trade_return_fraction(trade) * 100.0,
                }
                for trade in trades
            ]
            score, _, _ = _cycle_efficiency_pct(trades)
            config_scores.append({"name": name, "score": score})

        matrix, labels = build_performance_matrix(observations, block_edges_ms)
        result["cscv"] = compute_cscv_pbo(matrix)
        result["pbo"] = result["cscv"].get("pbo")

        trial_sharpes = []
        for name in labels:
            if name == "candidate":
                trades = candidate_trades
            else:
                trades = config_trades.get(name) or []
            sharpe = _per_cycle_sharpe([_trade_return_fraction(t) for t in trades])
            if sharpe is not None:
                trial_sharpes.append(sharpe)
        if len(trial_sharpes) >= 2:
            mean_sharpe = sum(trial_sharpes) / len(trial_sharpes)
            variance = sum((x - mean_sharpe) ** 2 for x in trial_sharpes) / (len(trial_sharpes) - 1)
            result["trial_sharpe_std"] = variance**0.5
            result["trial_count"] = len(labels)

        result["plateau"] = build_plateau_evidence(
            center={"name": "candidate", "score": candidate_eff},
            neighbors=config_scores,
            min_neighbors=min(4, max(1, len(config_scores))),
        )

    fold_trades = bucket.get("fold_trades") or []
    if wf_config and fold_trades:
        groups: dict[tuple[Any, str], list[Mapping[str, Any]]] = {}
        for trade in fold_trades:
            fold_id = trade.get("fold_id")
            param_set = str(trade.get("param_set") or "candidate")
            groups.setdefault((fold_id, param_set), []).append(trade)

        fold_ids = sorted({fold_id for fold_id, _ in groups}, key=lambda x: (x is None, x))
        rows = []
        for fold_id in fold_ids:
            cand = groups.get((fold_id, "candidate"), [])
            champ = groups.get((fold_id, "champion"), [])
            cand_score, _, _ = _cycle_efficiency_pct(cand)
            champ_score, _, _ = _cycle_efficiency_pct(champ)
            rows.append(
                {
                    "fold_id": fold_id,
                    "candidate_score": cand_score,
                    "champion_score": champ_score,
                    "candidate_trades": len(cand),
                    "champion_trades": len(champ),
                }
            )

        wf_evidence = build_walk_forward_evidence(
            rows,
            purge_bars=int(wf_config.get("purge_bars") or 0),
            embargo_bars=int(wf_config.get("embargo_bars") or 0),
            min_folds=int(wf_config.get("folds") or 3),
        )
        # 当前折叠窗复用全样本选出的候选参数；这是“固定参数 + purge 窗口”的
        # OOS 交易稳定性验证，不是每折重新拟合的 anchored/rolling optimization。
        wf_evidence["evaluation_mode"] = "purged_window_fixed_params_v1"
        result["walk_forward"] = wf_evidence

    return result


def _aggregate_profile(
    *,
    profile: str,
    bucket: Mapping[str, Any],
    block_edges_ms: Optional[Sequence[float]] = None,
    wf_config: Optional[Mapping[str, Any]] = None,
    asset_class: Optional[str] = None,
    max_addons: int = 3,
    leverage: float = 5.0,
) -> dict[str, Any]:
    candidate_trades = list(bucket.get("candidate") or [])
    champion_trades = list(bucket.get("champion") or [])
    candidate_returns = [_trade_return_fraction(t) for t in candidate_trades]
    champion_returns = [_trade_return_fraction(t) for t in champion_trades]

    candidate_eff, candidate_pnl, candidate_cost = _cycle_efficiency_pct(candidate_trades)
    champion_eff, champion_pnl, champion_cost = _cycle_efficiency_pct(champion_trades)

    trend_states = {
        (t.get("risk_label") or {}).get("trend_state") or "unknown" for t in candidate_trades
    }
    labels = [(t.get("risk_label") or {}).get("risk_type") or "unknown" for t in candidate_trades]

    ci_low, ci_high = bootstrap_mean_ci(candidate_returns)
    champion_ci_low, champion_ci_high = bootstrap_mean_ci(champion_returns)
    sharpe = _per_cycle_sharpe(candidate_returns)

    evidence_list = list(bucket.get("evidence") or [])
    evidence = evidence_list[0] if evidence_list else {}
    # 多标的 run 时保留全部证据，顶层采用保守聚合。
    trial_sharpe_std_values = [
        float(e["trial_sharpe_std"])
        for e in evidence_list
        if isinstance(e, Mapping) and e.get("trial_sharpe_std") is not None
    ]
    trial_sharpe_std = max(trial_sharpe_std_values) if trial_sharpe_std_values else None
    n_trials_values = [
        int(e.get("n_trials") or 0)
        for e in evidence_list
        if isinstance(e, Mapping) and e.get("n_trials")
    ]
    n_trials = max(n_trials_values) if n_trials_values else 1

    computed = _computed_statistical_evidence(
        bucket=bucket,
        candidate_trades=candidate_trades,
        candidate_eff=candidate_eff,
        block_edges_ms=block_edges_ms,
        wf_config=wf_config,
    )

    effective_trial_std = computed.get("trial_sharpe_std")
    if effective_trial_std is None:
        effective_trial_std = trial_sharpe_std
    effective_trial_count = computed.get("trial_count") or n_trials

    dsr = evidence.get("dsr")
    if dsr is None and sharpe is not None and effective_trial_std is not None:
        dsr = deflated_sharpe_ratio(
            sharpe=sharpe,
            n_observations=len(candidate_returns),
            n_trials=effective_trial_count,
            trial_sharpe_std=effective_trial_std,
        )

    stress_evidence = evidence.get("stress")
    if not isinstance(stress_evidence, Mapping):
        stress_evidence = build_backtest_grid_evidence(
            candidate_trades,
            profile=profile,
            addon_ratios=profile_addon_ratios(profile, max_addons=max_addons),
            leverage=leverage,
            max_addons=max_addons,
            asset_class=asset_class,
        )

    return {
        "completed_cycles": len(candidate_trades),
        "champion_cycles": len(champion_trades),
        "regime_count": len(trend_states),
        "trend_states": sorted(trend_states),
        "risk_labels": sorted(set(labels)),
        "champion_return_pct": round(champion_eff, 6),
        "candidate_return_pct": round(candidate_eff, 6),
        "improvement_pct": round(candidate_eff - champion_eff, 6),
        "champion_pnl_usd": round(champion_pnl, 6),
        "candidate_pnl_usd": round(candidate_pnl, 6),
        "total_cost_usd": round(candidate_cost, 6),
        "mean_cycle_return_fraction": (
            round(sum(candidate_returns) / len(candidate_returns), 8) if candidate_returns else None
        ),
        "return_bootstrap_ci95": [ci_low, ci_high],
        "champion_return_bootstrap_ci95": [champion_ci_low, champion_ci_high],
        "per_cycle_sharpe": sharpe,
        "dsr": dsr if dsr is not None else evidence.get("dsr"),
        "pbo": computed.get("pbo") if computed.get("pbo") is not None else evidence.get("pbo"),
        "cscv": computed.get("cscv"),
        "walk_forward": computed.get("walk_forward") or evidence.get("walk_forward"),
        "plateau": computed.get("plateau") or evidence.get("plateau"),
        "stress": stress_evidence,
        "trial_sharpe_std": effective_trial_std,
        "trial_count": effective_trial_count,
        "run_count": int(bucket.get("run_count") or 0),
        "symbols": sorted(bucket.get("symbols") or []),
    }


def _conservative_evidence(profile_results: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    profile_count = len(profile_results)
    dsr_values = [
        p.get("dsr") for p in profile_results.values() if isinstance(p.get("dsr"), (int, float))
    ]
    pbo_values = [
        p.get("pbo") for p in profile_results.values() if isinstance(p.get("pbo"), (int, float))
    ]
    # 保守聚合不允许只用部分 profile 的统计值代表整个 cell。
    dsr_conservative = min(dsr_values) if len(dsr_values) == profile_count else None
    pbo_conservative = max(pbo_values) if len(pbo_values) == profile_count else None

    wf_evidence = [p.get("walk_forward") for p in profile_results.values()]
    wf_present = [w for w in wf_evidence if isinstance(w, Mapping)]
    if len(wf_present) != len(profile_results):
        walk_forward = {"passed": False, "reason_codes": ["WALK_FORWARD_EVIDENCE_MISSING"]}
    else:
        walk_forward = {
            "passed": all(bool(w.get("passed")) for w in wf_present),
            "profiles": wf_present,
        }

    plateau_evidence = [p.get("plateau") for p in profile_results.values()]
    plateau_present = [w for w in plateau_evidence if isinstance(w, Mapping)]
    if len(plateau_present) != len(profile_results):
        plateau = {"passed": False, "reason_codes": ["PARAMETER_PLATEAU_EVIDENCE_MISSING"]}
    else:
        plateau = {
            "passed": all(bool(w.get("passed")) for w in plateau_present),
            "profiles": plateau_present,
        }

    stress_evidence = [(profile, p.get("stress")) for profile, p in profile_results.items()]
    stress_present = [(profile, w) for profile, w in stress_evidence if isinstance(w, Mapping)]
    if len(stress_present) != len(profile_results):
        stress = {
            "passed": False,
            "evidence_complete": False,
            "risk_cap_enabled": False,
            "risk_cap_passed": None,
            "gate_semantics": "stress_evidence_incomplete_or_missing",
            "reason_codes": ["STRESS_EVIDENCE_MISSING"],
            "profiles": {
                profile: evidence
                for profile, evidence in stress_evidence
                if isinstance(evidence, Mapping)
            },
        }
    else:
        margin_losses = [
            float(w["worst_loss_to_margin_pct"])
            for _, w in stress_present
            if isinstance(w.get("worst_loss_to_margin_pct"), (int, float))
        ]
        depletions = [
            float(w["worst_depletion_drop_pct"])
            for _, w in stress_present
            if isinstance(w.get("worst_depletion_drop_pct"), (int, float))
        ]
        reason_codes = []
        for _, w in stress_present:
            for code in w.get("reason_codes") or []:
                if code not in reason_codes:
                    reason_codes.append(str(code))
        cap_enabled = any(bool(w.get("risk_cap_enabled")) for _, w in stress_present)
        evidence_complete = all(
            bool(w.get("evidence_complete", w.get("passed"))) for _, w in stress_present
        )
        if not cap_enabled:
            risk_cap_passed = None
            gate_semantics = "evidence_completeness_only_v1_no_loss_cap"
        else:
            risk_cap_passed = all(w.get("risk_cap_passed") is True for _, w in stress_present)
            gate_semantics = "evidence_completeness_plus_loss_cap_v1"
        leverage_values = sorted(
            {
                float(w["leverage_used"])
                for _, w in stress_present
                if isinstance(w.get("leverage_used"), (int, float))
            }
        )
        stress = {
            "passed": all(bool(w.get("passed")) for _, w in stress_present),
            "evidence_complete": evidence_complete,
            "risk_cap_passed": risk_cap_passed,
            "gate_semantics": gate_semantics,
            "schema": "optimizer_stress_conservative.v1",
            "leverage_used": leverage_values[0] if len(leverage_values) == 1 else None,
            "leverage_values": leverage_values,
            "worst_loss_to_margin_pct": max(margin_losses) if margin_losses else None,
            "worst_depletion_drop_pct": min(depletions) if depletions else None,
            "worst_loss_pct_equity": None,
            "risk_mode": (
                "audit_only"
                if all(w.get("risk_mode") == "audit_only" for _, w in stress_present)
                else "mixed_or_hard_cap"
            ),
            "risk_cap_enabled": cap_enabled,
            "reason_codes": reason_codes,
            "profiles": {
                profile: {
                    "passed": w.get("passed"),
                    "evidence_complete": w.get("evidence_complete"),
                    "risk_cap_passed": w.get("risk_cap_passed"),
                    "gate_semantics": w.get("gate_semantics"),
                    "leverage_used": w.get("leverage_used"),
                    "cycles_audited": w.get("cycles_audited"),
                    "cycles_total": w.get("cycles_total"),
                    "worst_loss_to_margin_pct": w.get("worst_loss_to_margin_pct"),
                    "worst_depletion_drop_pct": w.get("worst_depletion_drop_pct"),
                    "risk_cap_enabled": w.get("risk_cap_enabled"),
                    "reason_codes": w.get("reason_codes"),
                }
                for profile, w in stress_present
            },
        }

    return {
        "dsr": dsr_conservative,
        "pbo": pbo_conservative,
        "walk_forward": walk_forward,
        "plateau": plateau,
        "stress": stress,
    }


def execute_profile_matrix(
    symbols: Sequence[str],
    *,
    champion_params: Mapping[str, Any],
    candidate_params: Mapping[str, Any],
    market_data_provider: Callable[[str], Mapping[str, Sequence[Mapping[str, Any]]]],
    backtest_fn: Callable[..., Mapping[str, Any]],
    profiles: Sequence[str] = DEFAULT_LAYER_PROFILES,
    max_addons: int = 3,
    strategy_id: str = DEFAULT_STRATEGY_ID,
    base_backtest_kwargs: Optional[Mapping[str, Any]] = None,
    asset_resolver: Optional[Callable[[str], str]] = None,
    evidence_builder: Optional[
        Callable[[str, str, str, Mapping[str, Any]], Mapping[str, Any]]
    ] = None,
    trade_labeler: Optional[Callable[..., Mapping[str, Any]]] = None,
    parameter_grid: Optional[Sequence[Mapping[str, Any]]] = None,
    walk_forward_windows: Optional[Sequence[Mapping[str, Any]]] = None,
    walk_forward_folds: int = 4,
    wf_config: Optional[Mapping[str, Any]] = None,
    block_edges_ms: Optional[Sequence[float]] = None,
    block_count: int = 8,
    fold_warmup_bars: int = 200,
    progress_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    leverage: float = 5.0,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """对每个币 × profile × champion/candidate 独立执行回测并聚合 cell reports。

    ``market_data_provider(symbol)`` 返回 ``{"4h": ..., "1d": ..., "1w": ...}``。
    ``backtest_fn`` 由生产回测层或测试 fake 提供；本函数不直接发网络请求。
    """

    runs: list[dict[str, Any]] = []
    base_kwargs = dict(base_backtest_kwargs or {})
    time_min_ms: Optional[float] = None
    time_max_ms: Optional[float] = None
    time_step_ms: Optional[float] = None

    for symbol_index, symbol in enumerate(symbols):
        runs_before_symbol = len(runs)
        if progress_callback is not None:
            try:
                progress_callback(
                    {
                        "event": "symbol_start",
                        "symbol": symbol,
                        "index": symbol_index,
                        "total": len(symbols),
                    }
                )
            except Exception:
                pass
        try:
            market_data = dict(market_data_provider(symbol) or {})
        except Exception as exc:
            runs.append(
                {
                    "symbol": symbol,
                    "profile": "normalized",
                    "param_set": "champion",
                    "strategy_id": strategy_id,
                    "trades": [],
                    "data_error": f"MARKET_DATA_ERROR:{exc}",
                }
            )
            if progress_callback is not None:
                try:
                    progress_callback(
                        {
                            "event": "symbol_error",
                            "symbol": symbol,
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )
                except Exception:
                    pass
            continue

        klines_4h = market_data.get("4h") or market_data.get("klines_4h") or []
        daily = market_data.get("1d") or market_data.get("daily") or []
        weekly = market_data.get("1w") or market_data.get("weekly") or []
        data_sources = market_data.get("_sources") or {}
        if not klines_4h:
            runs.append(
                {
                    "symbol": symbol,
                    "profile": None,
                    "param_set": None,
                    "scope": "data_error",
                    "strategy_id": strategy_id,
                    "asset_class": (
                        asset_resolver(symbol) if asset_resolver else resolve_asset_class(symbol)
                    ),
                    "trades": [],
                    "data_error": "NO_4H_MARKET_DATA",
                    "data_sources": data_sources,
                }
            )
            if progress_callback is not None:
                try:
                    progress_callback(
                        {
                            "event": "symbol_error",
                            "symbol": symbol,
                            "error": "NO_4H_MARKET_DATA",
                            "sources": data_sources,
                        }
                    )
                except Exception:
                    pass
            continue
        asset_class = asset_resolver(symbol) if asset_resolver else resolve_asset_class(symbol)

        if klines_4h:
            first_ts = float(klines_4h[0].get("t") or 0.0)
            last_ts = float(klines_4h[-1].get("t") or 0.0)
            if first_ts and last_ts:
                time_min_ms = first_ts if time_min_ms is None else min(time_min_ms, first_ts)
                time_max_ms = last_ts if time_max_ms is None else max(time_max_ms, last_ts)
                if len(klines_4h) >= 2:
                    step = float(klines_4h[1].get("t") or 0.0) - first_ts
                    if step > 0:
                        time_step_ms = step

        def execute_one(
            *,
            symbol: str,
            asset_class: str,
            daily_candles: Sequence[Mapping[str, Any]],
            weekly_candles: Sequence[Mapping[str, Any]],
            symbol_data_sources: Mapping[str, str],
            profile: str,
            param_set: str,
            params: Mapping[str, Any],
            data_klines: Sequence[Mapping[str, Any]],
            scope: str,
            config_name: str | None = None,
            fold_id: int | None = None,
            run_suffix: str = "",
        ) -> None:
            ratios = profile_addon_ratios(profile, max_addons=max_addons)
            kwargs = {
                **base_kwargs,
                "addon_size_ratios": ratios,
                "max_addons": max_addons,
            }
            try:
                result = backtest_fn(
                    symbol,
                    data_klines,
                    dict(params or {}),
                    **kwargs,
                )
            except Exception as exc:
                runs.append(
                    {
                        "symbol": symbol,
                        "profile": profile,
                        "param_set": param_set,
                        "scope": scope,
                        "config_name": config_name,
                        "fold_id": fold_id,
                        "strategy_id": strategy_id,
                        "asset_class": asset_class,
                        "trades": [],
                        "execution_error": f"{type(exc).__name__}: {exc}",
                    }
                )
                return

            labeled_trades: list[dict[str, Any]] = []
            for trade in result.get("trades") or []:
                if not isinstance(trade, Mapping):
                    continue
                active_labeler = trade_labeler or label_trade_at_entry
                label = active_labeler(
                    trade,
                    klines_4h=data_klines,
                    daily_candles=daily_candles,
                    weekly_candles=weekly_candles,
                    symbol=symbol,
                    asset_class=asset_class,
                )
                labeled = dict(trade)
                labeled["risk_label"] = label
                labeled_trades.append(labeled)

            evidence = None
            if param_set == "candidate" and evidence_builder is not None and scope == "full":
                evidence = evidence_builder(symbol, profile, param_set, result)

            runs.append(
                {
                    "symbol": symbol,
                    "profile": profile,
                    "param_set": param_set,
                    "scope": scope,
                    "config_name": config_name,
                    "fold_id": fold_id,
                    "strategy_id": strategy_id,
                    "asset_class": asset_class,
                    "trades": labeled_trades,
                    "metrics": result.get("metrics") or {},
                    "evidence": evidence or {},
                    "data_sources": dict(symbol_data_sources or {}),
                    "grid_step_pct": (result.get("metrics") or {}).get("effective_addon_pct"),
                    "run_id": f"{symbol}:{profile}:{run_suffix or param_set}",
                    "params_hash": None,
                }
            )

        # 1) 全样本 champion / candidate（分格样本与收益证据）。
        for param_set, params in (
            ("champion", champion_params),
            ("candidate", candidate_params),
        ):
            for profile in profiles:
                execute_one(
                    symbol=symbol,
                    asset_class=asset_class,
                    daily_candles=daily,
                    weekly_candles=weekly,
                    symbol_data_sources=data_sources,
                    profile=profile,
                    param_set=param_set,
                    params=params,
                    data_klines=klines_4h,
                    scope="full",
                )

        # 2) 参数邻域矩阵（CSCV/PBO + 参数高原）。
        for grid_config in parameter_grid or []:
            if not isinstance(grid_config, Mapping):
                continue
            config_name = str(grid_config.get("name") or "grid")
            grid_params = grid_config.get("params") or {}
            for profile in profiles:
                execute_one(
                    symbol=symbol,
                    asset_class=asset_class,
                    daily_candles=daily,
                    weekly_candles=weekly,
                    symbol_data_sources=data_sources,
                    profile=profile,
                    param_set="candidate",
                    params=grid_params,
                    data_klines=klines_4h,
                    scope="grid",
                    config_name=config_name,
                    run_suffix=f"grid:{config_name}",
                )

        # 3) Walk-forward / purge / embargo 测试窗（champion 与 candidate 独立跑）。
        if walk_forward_windows is not None:
            windows = list(walk_forward_windows)
        elif wf_config and len(klines_4h) >= int(wf_config.get("warmup_bars") or 200) + 100:
            windows = plan_walk_forward_windows(
                n_bars=len(klines_4h),
                folds=int(wf_config.get("folds") or walk_forward_folds),
                warmup_bars=int(wf_config.get("warmup_bars") or 200),
                purge_bars=int(wf_config.get("purge_bars") or 24),
                embargo_bars=int(wf_config.get("embargo_bars") or 6),
            )
        else:
            windows = []
        for window in windows:
            if not isinstance(window, Mapping):
                continue
            fold_id = window.get("fold_id")
            test_start = int(window.get("test_start_idx") or 0)
            test_end = int(window.get("test_end_idx") or len(klines_4h))
            slice_start = max(0, test_start - fold_warmup_bars)
            fold_klines = klines_4h[slice_start:test_end]
            for param_set, params in (
                ("champion", champion_params),
                ("candidate", candidate_params),
            ):
                for profile in profiles:
                    execute_one(
                        symbol=symbol,
                        asset_class=asset_class,
                        daily_candles=daily,
                        weekly_candles=weekly,
                        symbol_data_sources=data_sources,
                        profile=profile,
                        param_set=param_set,
                        params=params,
                        data_klines=fold_klines,
                        scope="walk_forward",
                        fold_id=fold_id,
                        run_suffix=f"fold{fold_id}:{param_set}",
                    )

        if progress_callback is not None:
            try:
                progress_callback(
                    {
                        "event": "symbol_complete",
                        "symbol": symbol,
                        "runs": len(runs) - runs_before_symbol,
                        "bars_4h": len(klines_4h),
                    }
                )
            except Exception:
                pass

    if block_edges_ms is None and time_min_ms and time_max_ms:
        step = time_step_ms or 4 * 3_600_000
        end_exclusive = time_max_ms + step
        block_count_safe = max(2, int(block_count))
        span = (end_exclusive - time_min_ms) / block_count_safe
        block_edges_ms = [time_min_ms + i * span for i in range(block_count_safe + 1)]

    reports = build_cell_reports(
        runs,
        asset_resolver=asset_resolver,
        risk_labeler=lambda trade, _run: trade.get("risk_label")
        or {"risk_type": "unknown", "asset_class": "unknown"},
        profiles=profiles,
        strategy_ids=(strategy_id,),
        block_edges_ms=block_edges_ms,
        wf_config=wf_config,
        max_addons=max_addons,
        leverage=leverage,
    )
    return runs, reports


def build_cell_reports(
    runs: Sequence[Mapping[str, Any]],
    *,
    asset_resolver: Optional[Callable[[str], str]] = None,
    risk_labeler: Optional[
        Callable[[Mapping[str, Any], Mapping[str, Any]], Mapping[str, Any]]
    ] = None,
    profiles: Sequence[str] = DEFAULT_LAYER_PROFILES,
    strategy_ids: Sequence[str] = DEFAULT_STRATEGY_IDS,
    block_edges_ms: Optional[Sequence[float]] = None,
    wf_config: Optional[Mapping[str, Any]] = None,
    max_addons: int = 3,
    leverage: float = 5.0,
) -> dict[str, dict[str, Any]]:
    """把独立 profile/param-set 回测 runs 聚合为 governance cell_reports。"""

    labeler = risk_labeler or _default_labeler
    profile_set = tuple(profiles)
    strategy_set = {str(s) for s in strategy_ids}

    cells: dict[str, dict[str, Any]] = {}

    for run in runs or []:
        if not isinstance(run, Mapping):
            continue
        profile = str(run.get("profile") or "").strip()
        param_set = str(run.get("param_set") or "candidate").strip()
        scope = str(run.get("scope") or "full").strip()
        config_name = str(run.get("config_name") or param_set)
        strategy_id = str(run.get("strategy_id") or DEFAULT_STRATEGY_ID)
        if profile not in profile_set or strategy_id not in strategy_set:
            continue
        if scope == "full" and param_set not in _PARAM_SETS:
            continue

        symbol = str(run.get("symbol") or "")
        resolved_class = (
            run.get("asset_class")
            or (asset_resolver(symbol) if asset_resolver else resolve_asset_class(symbol))
            or "unknown"
        )

        # 先按 run 内第一笔交易的标签确定 cell；同一 run 的入场风险格可能不同，
        # 因此仍需逐笔分组，run 级证据会复制到该 run 实际落入的每个 cell。
        run_evidence = run.get("evidence")
        run_evidence = dict(run_evidence) if isinstance(run_evidence, Mapping) else None

        for raw_trade in run.get("trades") or []:
            if not isinstance(raw_trade, Mapping):
                continue
            label = labeler(raw_trade, run) or {}
            risk_type = str(label.get("risk_type") or "unknown")
            asset_class = str(label.get("asset_class") or resolved_class)
            cell_key = f"{risk_type}|{strategy_id}|{asset_class}"

            cell = cells.setdefault(
                cell_key,
                {
                    "risk_type": risk_type,
                    "strategy_id": strategy_id,
                    "asset_class": asset_class,
                    "symbols": set(),
                    "profiles": {
                        p: {
                            "candidate": [],
                            "champion": [],
                            "evidence": [],
                            "evidence_keys": set(),
                            "run_keys": set(),
                            "config_trades": {},
                            "fold_trades": [],
                            "symbols": set(),
                            "run_count": 0,
                        }
                        for p in profile_set
                    },
                },
            )
            cell["symbols"].add(symbol)
            bucket = cell["profiles"][profile]
            bucket["symbols"].add(symbol)
            run_key = str(
                run.get("run_id")
                or run.get("params_hash")
                or f"{symbol}:{profile}:{param_set}:{len(run.get('trades') or [])}"
            )
            if scope == "full" and run_key not in bucket["run_keys"]:
                bucket["run_keys"].add(run_key)
                bucket["run_count"] += 1
            trade_copy = dict(raw_trade)
            trade_copy["risk_label"] = label
            trade_copy.setdefault("symbol", symbol)
            if run.get("grid_step_pct") is not None:
                trade_copy.setdefault("grid_step_pct", run.get("grid_step_pct"))

            if scope == "walk_forward":
                trade_copy["fold_id"] = run.get("fold_id")
                trade_copy["param_set"] = param_set
                bucket["fold_trades"].append(trade_copy)
            elif scope == "grid":
                bucket["config_trades"].setdefault(config_name, []).append(trade_copy)
            else:
                bucket[param_set].append(trade_copy)

            if scope == "full" and param_set == "candidate" and run_evidence is not None:
                evidence_key = run_key
                if evidence_key not in bucket["evidence_keys"]:
                    bucket["evidence_keys"].add(evidence_key)
                    bucket["evidence"].append(run_evidence)

    reports: dict[str, dict[str, Any]] = {}
    for cell_key, cell in cells.items():
        profile_results: dict[str, Any] = {}
        missing_profiles: list[str] = []
        completed_cycles_by_profile: list[int] = []
        regime_counts: list[int] = []
        improvements: list[float] = []

        for profile in profile_set:
            bucket = cell["profiles"][profile]
            result = _aggregate_profile(
                profile=profile,
                bucket=bucket,
                block_edges_ms=block_edges_ms,
                wf_config=wf_config,
                asset_class=cell.get("asset_class"),
                max_addons=max_addons,
                leverage=leverage,
            )
            profile_results[profile] = result
            if result["run_count"] <= 0:
                missing_profiles.append(profile)
            completed_cycles_by_profile.append(result["completed_cycles"])
            regime_counts.append(result["regime_count"])
            if result["champion_cycles"] > 0:
                improvements.append(result["improvement_pct"])

        conservative = _conservative_evidence(profile_results)
        # 所有要求的 profile 都必须有候选样本；否则 cell 样本数记 0，触发样本门槛。
        min_cycles = min(completed_cycles_by_profile) if completed_cycles_by_profile else 0
        min_regimes = min(regime_counts) if regime_counts else 0
        min_improvement = min(improvements) if improvements else None

        reports[cell_key] = {
            "completed_cycles": min_cycles,
            "regime_count": min_regimes,
            "improvement_pct": min_improvement,
            "profile_results": profile_results,
            "missing_profiles": missing_profiles,
            "sample_scope": {
                "symbols": sorted(cell["symbols"]),
                "profiles": list(profile_set),
                "strategy_id": cell["strategy_id"],
                "asset_class": cell["asset_class"],
            },
            **conservative,
        }

    return reports
