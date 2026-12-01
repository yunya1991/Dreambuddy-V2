#!/usr/bin/env python3
"""真实离场优化闭环：train → walk-forward → shadow → promote/review。

train 只读 22 账本与历史 K 线；promote/review 只操作 13 域快照目录。
本脚本没有交易所/Gateway 依赖，不能提交订单。11 域仅可作为离线 K 线 CSV loader，
不会进入 22 生产 provider。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from core.exit_engine import ExitEngine  # noqa: E402
from core.exit_optimization import (  # noqa: E402
    bayesian_search,
    dataset_fingerprint,
    run_walk_forward,
)
from core.exit_replay import (  # noqa: E402
    LedgerRound,
    closed_rounds,
    reconstruct_rounds,
    replay_oco_round,
    replay_round,
)
from core.exit_snapshots import (  # noqa: E402
    SnapshotStore,
    build_snapshot,
)
from core.registry import RuleRegistry  # noqa: E402
from rules.exit_rules import register_default_exit_rules  # noqa: E402

SEARCH_SPACES = {
    "trend": {
        "chandelier_N": (10, 30, "int"),
        "chandelier_k": (1.5, 4.0, "float"),
        "trailing_arm_pct": (0.01, 0.05, "float"),
        "stop_loss_pct": (0.04, 0.12, "float"),
        "take_profit_pct": (0.06, 0.30, "float"),
    },
    "chop": {
        "trailing_pct": (0.01, 0.03, "float"),
        "trailing_arm_pct": (0.01, 0.04, "float"),
    },
    "default": {
        "trailing_pct": (0.01, 0.03, "float"),
        "trailing_arm_pct": (0.01, 0.04, "float"),
    },
}


def _dt(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _atomic_json(path: Path, data: Dict[str, Any]) -> None:
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


class HistoricalRegimeResolver:
    """54 域历史 regime 的 as-of 视图；严禁读取入场时点之后的记录。"""

    def __init__(self, history: Dict[str, Any]):
        self.history: Dict[str, List[tuple[datetime, str]]] = {}
        for symbol, rows in (history or {}).items():
            if not isinstance(rows, list):
                continue
            parsed = []
            for row in rows:
                try:
                    regime = str(row.get("exit_regime") or "default")
                    if regime not in {"trend", "chop", "default"}:
                        continue
                    parsed.append((_dt(row["ts"]), regime))
                except (KeyError, TypeError, ValueError):
                    continue
            self.history[str(symbol)] = sorted(parsed, key=lambda item: item[0])

    def get(self, symbol: str, at: str) -> str:
        rows = self.history.get(symbol)
        if rows is None:
            base = str(symbol).upper().replace("/", "-").split("-")[0]
            rows = self.history.get(base, [])
        moment = _dt(at)
        eligible = [regime for ts, regime in rows if ts <= moment]
        return eligible[-1] if eligible else "default"


def load_ledger_rounds(
    db_path: Path,
    regime_resolver: HistoricalRegimeResolver,
    *,
    include_censored: bool = False,
) -> List[LedgerRound]:
    """以 SQLite mode=ro + query_only 读取 lots/fills，不创建/修改生产表。"""
    path = Path(db_path)
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.row_factory = sqlite3.Row
        lots = [dict(row) for row in conn.execute("SELECT * FROM position_lots ORDER BY lot_id")]
        fills = [dict(row) for row in conn.execute("SELECT * FROM fills ORDER BY id")]
    finally:
        conn.close()
    return reconstruct_rounds(
        lots,
        fills,
        regime_at=regime_resolver.get,
        include_censored=include_censored,
    )


def _column(data: Any, name: str) -> List[Any]:
    try:
        col = data[name]
    except Exception:
        return []
    return list(getattr(col, "values", col))


def bars_for_round(item: LedgerRound, market: Any) -> List[Dict[str, Any]]:
    """只截取 [opened_at, closed_at]；缺 timestamp 时拒绝猜测，避免未来数据。"""
    timestamps = _column(market, "timestamp")
    if not timestamps or item.closed_at is None:
        return []
    closes, highs, lows = (_column(market, name) for name in ("close", "high", "low"))
    opened, closed = _dt(item.opened_at), _dt(item.closed_at)
    bars = []
    for index, raw_ts in enumerate(timestamps):
        try:
            ts = _dt(raw_ts)
            close = float(closes[index])
        except (IndexError, TypeError, ValueError):
            continue
        if not opened <= ts <= closed:
            continue
        bars.append(
            {
                "timestamp": str(raw_ts),
                "close": close,
                "high": float(highs[index]) if index < len(highs) else close,
                "low": float(lows[index]) if index < len(lows) else close,
            }
        )
    return bars


def _merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def params_to_overrides(regime: str, params: Dict[str, Any]) -> Dict[str, Any]:
    trailing = {
        key: params[key]
        for key in (
            "trailing_method",
            "trailing_pct",
            "trailing_arm_pct",
            "chandelier_N",
            "chandelier_k",
        )
        if key in params
    }
    if "chandelier_N" in trailing or "chandelier_k" in trailing:
        trailing["trailing_method"] = "chandelier"
    elif regime in {"chop", "default"}:
        trailing["trailing_method"] = "pct"
    overrides: Dict[str, Any] = {"trailing_stop": trailing}
    if "stop_loss_pct" in params:
        overrides["stop_loss_barrier"] = {
            "stop_method": "pct",
            "stop_loss_pct": float(params["stop_loss_pct"]),
        }
    for key in ("take_profit_pct", "tp_reduce_frac", "rr_ratio"):
        if key in params:
            overrides.setdefault("take_profit_barrier", {})[key] = params[key]
    if "take_profit_pct" in params:
        overrides["take_profit_barrier"]["tp_method"] = "pct"
    for key in ("time_barrier_sec", "time_barrier_min_profit_pct"):
        if key in params:
            overrides.setdefault("time_barrier", {})[key] = params[key]
    return overrides


def summarize_results(results: Sequence[Any]) -> Dict[str, float]:
    closed = [item for item in results if not item.censored and item.net_return is not None]
    returns = [float(item.net_return) for item in closed]
    n = len(returns)
    if not n:
        return {"net_return": 0.0, "calmar": 0.0, "max_dd": 0.0, "win_rate": 0.0, "n": 0}
    equity, peak, max_dd = 0.0, 0.0, 0.0
    for value in returns:
        equity += value
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak)
    calmar = equity / max_dd if max_dd > 1e-12 else (equity if equity > 0 else 0.0)
    return {
        "net_return": sum(returns) / n,
        "calmar": float(calmar),
        "max_dd": float(max_dd),
        "win_rate": sum(1 for value in returns if value > 0) / n,
        "n": n,
    }


def evaluate_config(
    config: Dict[str, Any],
    rounds: Sequence[LedgerRound],
    bars_by_round: Dict[str, Sequence[Dict[str, Any]]],
    *,
    fee_rate: float,
) -> Dict[str, float]:
    registry = RuleRegistry()
    register_default_exit_rules(registry, {})
    engine = ExitEngine(registry=registry, config=config)

    def replay(item: LedgerRound) -> Any:
        def decide(position: Any, bar: Dict[str, Any]) -> Any:
            position.atr_pct = float(bar.get("atr_pct") or position.atr_pct or 0.02)
            return engine.check(position)

        return replay_round(item, bars_by_round.get(item.round_id, []), decide, fee_rate=fee_rate)

    return summarize_results([replay(item) for item in rounds])


def run_pipeline(
    rounds: Sequence[LedgerRound],
    bars_by_round: Dict[str, Sequence[Dict[str, Any]]],
    base_config: Dict[str, Any],
    store: SnapshotStore,
    *,
    code_sha: str,
    now: Any,
    n_trials: int = 30,
    seed: int = 42,
    fee_rate: float = 0.001,
    walk_forward_runner: Optional[Callable[..., Dict[str, Any]]] = None,
    search_fn: Callable[..., Dict[str, Any]] = bayesian_search,
) -> Dict[str, Any]:
    """真实训练入口；WF 失败零写入，成功仅启动 shadow，由 promote 自动晋升。"""
    usable = [item for item in closed_rounds(rounds) if bars_by_round.get(item.round_id)]
    if not usable:
        return {"status": "rejected", "error": "no_aligned_closed_rounds", "pass": False}
    regime = usable[0].exit_regime
    space = copy.deepcopy(SEARCH_SPACES.get(regime, SEARCH_SPACES["default"]))
    key = usable[0].context_key
    checkpoint_tag = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]

    def config_for(params: Dict[str, Any]) -> Dict[str, Any]:
        return _merge(base_config, params_to_overrides(regime, params))

    def fit(
        train: Sequence[LedgerRound], fold: int, dataset_hash: Optional[str] = None
    ) -> Dict[str, Any]:
        fingerprint = dataset_hash or dataset_fingerprint(train)

        def objective(params: Dict[str, Any]) -> float:
            return float(
                evaluate_config(config_for(params), train, bars_by_round, fee_rate=fee_rate)[
                    "calmar"
                ]
            )

        result = search_fn(
            space,
            objective,
            n_trials=n_trials,
            seed=int(seed) + int(fold),
            code_sha=code_sha,
            dataset_hash=fingerprint,
            checkpoint_path=store.root / "checkpoints" / f"{checkpoint_tag}_{fold}.json",
        )
        return dict(result["best_params"])

    runner = walk_forward_runner or run_walk_forward
    active_snapshot = store.active(key)
    active_config = active_snapshot["params"] if active_snapshot is not None else base_config

    def evaluate_active(oos: Sequence[LedgerRound]) -> Dict[str, float]:
        return evaluate_config(active_config, oos, bars_by_round, fee_rate=fee_rate)

    def evaluate_oco(oos: Sequence[LedgerRound]) -> Dict[str, float]:
        return summarize_results(
            [
                replay_oco_round(item, bars_by_round[item.round_id], fee_rate=fee_rate)
                for item in oos
            ]
        )

    report = runner(
        usable,
        fit,
        lambda params, oos: evaluate_config(
            config_for(params), oos, bars_by_round, fee_rate=fee_rate
        ),
        evaluate_active,
        evaluate_oco,
        folds=4,
        min_samples=50,
    )
    if not report.get("pass", False):
        return {"status": "rejected", "pass": False, "walk_forward": report}

    final_params = fit(usable, 99, dataset_hash=str(report["dataset_hash"]))
    context = {
        "strategy_id": usable[0].strategy_id,
        "symbol": usable[0].symbol,
        "side": usable[0].side,
        "exit_regime": usable[0].exit_regime,
    }
    candidate = build_snapshot(
        context,
        params_to_overrides(regime, final_params),
        base_config,
        {
            "walk_forward": {
                "passed": True,
                "gate": report.get("gate", {}),
                "folds": report.get("folds", 0),
                "history": report.get("history", []),
            },
            "oos": report.get("candidate", {}),
            "active": report.get("active", {}),
            "oco": report.get("oco", {}),
        },
        code_sha=code_sha,
        dataset_hash=str(report["dataset_hash"]),
        previous_id=active_snapshot["snapshot_id"] if active_snapshot is not None else None,
    )
    store.put_candidate(candidate)
    store.start_shadow(candidate["snapshot_id"], now)
    return {
        "status": "shadow",
        "pass": True,
        "snapshot_id": candidate["snapshot_id"],
        "previous_id": candidate["previous_id"],
        "walk_forward": report,
        "final_params": final_params,
    }


def _default_klines_loader(symbol: str, timeframe: str) -> Any:
    """离线 CSV loader；只在 train CLI 调用，不出现在 22 生产热路径。"""
    scripts = BASE_DIR.parent / "11-易经推理系统" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from memory_l4.bcrm2.sltp_bayesian_optimizer import load_klines

    return load_klines(symbol, timeframe)


def _load_bars(
    rounds: Sequence[LedgerRound], timeframe: str, loader: Callable[[str, str], Any]
) -> Dict[str, List[Dict[str, Any]]]:
    markets: Dict[str, Any] = {}
    output: Dict[str, List[Dict[str, Any]]] = {}
    for item in rounds:
        if item.symbol not in markets:
            base = item.symbol.upper().replace("/", "-").split("-")[0]
            markets[item.symbol] = loader(base, timeframe)
        output[item.round_id] = bars_for_round(item, markets[item.symbol])
    return output


def _base_and_store(args: argparse.Namespace) -> SnapshotStore:
    base = json.loads(Path(args.base_config).read_text(encoding="utf-8"))
    return SnapshotStore(
        Path(args.store_root),
        base,
        alert_sink=lambda event: print(json.dumps(event, ensure_ascii=False), file=sys.stderr),
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    train = sub.add_parser("train", help="真实账本训练 + 4折WF + 启动shadow")
    train.add_argument("--ledger-db", required=True)
    train.add_argument("--regime-history", required=True)
    train.add_argument("--base-config", required=True)
    train.add_argument("--store-root", required=True)
    train.add_argument("--strategy-id", required=True)
    train.add_argument("--symbol", required=True)
    train.add_argument("--side", required=True, choices=["long", "short"])
    train.add_argument("--regime", required=True, choices=["trend", "chop", "default"])
    train.add_argument("--code-sha", required=True)
    train.add_argument("--timeframe", default="1H")
    train.add_argument("--trials", type=int, default=30)
    train.add_argument("--seed", type=int, default=42)
    train.add_argument("--fee-rate", type=float, default=0.001)

    promote = sub.add_parser("promote", help="影子达到24h/10独立闭合回合后自动晋升")
    for command in (promote,):
        command.add_argument("--base-config", required=True)
        command.add_argument("--store-root", required=True)
        command.add_argument("--context-key", required=True)
    promote.add_argument("--round-ids-json", required=True)
    promote.add_argument("--now", default="")
    promote.add_argument("--kill", action="store_true")

    review = sub.add_parser("review", help="按闭合回合EWMA自动衰减回滚")
    review.add_argument("--base-config", required=True)
    review.add_argument("--store-root", required=True)
    review.add_argument("--context-key", required=True)
    review.add_argument("--samples-json", required=True)
    review.add_argument("--kill", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "train":
        store = _base_and_store(args)
        history = json.loads(Path(args.regime_history).read_text(encoding="utf-8"))
        rounds = load_ledger_rounds(Path(args.ledger_db), HistoricalRegimeResolver(history))
        selected = [
            item
            for item in rounds
            if item.strategy_id == args.strategy_id
            and item.symbol == args.symbol
            and item.side == args.side
            and item.exit_regime == args.regime
        ]
        bars = _load_bars(selected, args.timeframe, _default_klines_loader)
        result = run_pipeline(
            selected,
            bars,
            store.base_config,
            store,
            code_sha=args.code_sha,
            now=datetime.now(timezone.utc),
            n_trials=args.trials,
            seed=args.seed,
            fee_rate=args.fee_rate,
        )
        _atomic_json(store.root / "last_training.json", result)
        print(json.dumps({"status": result["status"], "snapshot_id": result.get("snapshot_id")}))
        return 0 if result["status"] == "shadow" else 2

    store = _base_and_store(args)
    if args.command == "promote":
        ids = json.loads(Path(args.round_ids_json).read_text(encoding="utf-8"))
        now = _dt(args.now) if args.now else datetime.now(timezone.utc)
        promoted = store.maybe_promote(args.context_key, ids, now, kill=args.kill)
        print(json.dumps({"promoted": promoted, "context_key": args.context_key}))
        return 0 if promoted else 1

    samples = json.loads(Path(args.samples_json).read_text(encoding="utf-8"))
    status = store.review_active(args.context_key, samples, kill=args.kill)
    print(json.dumps({"status": status, "context_key": args.context_key}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
