#!/usr/bin/env python3
"""13 域离场闭环周期编排：train / promote / review。

只读 22 账本（SQLite mode=ro + query_only），只写 13 域
``artifacts/exit_snapshots`` 快照状态；不下单、不写生产账本。
每个 context 独立 try/except，单点失败不影响批次。

- train：枚举闭合回合数达标的精确 context，逐 context 跑真实账本训练 +
  4 折 walk-forward；通过门禁仅进入 shadow，由 promote 自动晋升。
- promote：对每个 shadow context 喂入真实闭合回合 ID，满足 24h + 10 独立
  闭合回合后原子晋升。
- review：对每个 active context 喂入真实闭合回合净收益样本，EWMA 衰减即回滚。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parents[2]
RISK_DIR = REPO / "13-通用风控模块"
DOMAIN22 = REPO / "22-执行引擎中心"
DEFAULT_LEDGER = DOMAIN22 / "runtime" / "position_ledger.db"
DEFAULT_STORE = RISK_DIR / "artifacts" / "exit_snapshots"
DEFAULT_REGIME_HISTORY = RISK_DIR / "artifacts" / "exit_regime_history.json"
DEFAULT_BASE_CONFIG = RISK_DIR / "artifacts" / "exit_base_config.json"
TRAIN_RUNS_DIR = "train_runs"

MIN_CLOSED_FOR_TRAIN = 5
MAX_CONTEXTS_PER_RUN = 20


def _setup_path() -> None:
    for path in (str(RISK_DIR), str(RISK_DIR / "scripts"), str(DOMAIN22)):
        if path not in sys.path:
            sys.path.insert(0, path)


_setup_path()

import exit_training_pipeline as P  # noqa: E402
from core.exit_snapshots import SnapshotStore  # noqa: E402


def _code_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True
        ).strip()
    except Exception:
        return "unknown"


def ensure_base_config(path: Path) -> Dict[str, Any]:
    """从 22 域 ``exit_authority.DEFAULT_EXIT_CONFIG`` 刷新 base config（SSoT 对齐）。"""
    try:
        from exit_authority import DEFAULT_EXIT_CONFIG  # type: ignore
    except Exception:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        raise RuntimeError(
            "base config unavailable: cannot import exit_authority.DEFAULT_EXIT_CONFIG "
            f"and no cached JSON at {path}"
        ) from None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(DEFAULT_EXIT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    return DEFAULT_EXIT_CONFIG


def load_rounds(ledger: Path, regime_path: Path) -> List[Any]:
    history: Dict[str, Any] = {}
    try:
        loaded = json.loads(regime_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            history = loaded
    except (OSError, ValueError):
        history = {}
    return P.load_ledger_rounds(ledger, P.HistoricalRegimeResolver(history))


def make_store(base_config: Dict[str, Any], store_root: Path) -> SnapshotStore:
    return SnapshotStore(
        store_root,
        base_config,
        alert_sink=lambda event: print(json.dumps(event, ensure_ascii=False), file=sys.stderr),
    )


def _read_state(store: SnapshotStore) -> Dict[str, Any]:
    try:
        state = json.loads((store.root / "state.json").read_text(encoding="utf-8"))
        if isinstance(state.get("active"), dict) and isinstance(state.get("shadow"), dict):
            return state
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return {"active": {}, "shadow": {}}


# ----------------------------------------------------------------- train


def run_train(
    rounds: List[Any],
    store: SnapshotStore,
    base_config: Dict[str, Any],
    args: argparse.Namespace,
    code_sha: str,
) -> int:
    closed = [item for item in rounds if not item.censored]
    counts = Counter(item.context_key for item in closed)
    candidates = [(key, n) for key, n in counts.most_common() if n >= MIN_CLOSED_FOR_TRAIN][
        :MAX_CONTEXTS_PER_RUN
    ]

    runs_dir = store.root / TRAIN_RUNS_DIR
    runs_dir.mkdir(parents=True, exist_ok=True)
    summary: Dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "code_sha": code_sha,
        "runs": [],
    }
    for key, n in candidates:
        ctx_rounds = [item for item in closed if item.context_key == key]
        record: Dict[str, Any] = {"context_key": key, "closed": n}
        try:
            bars = P._load_bars(ctx_rounds, args.timeframe, P._default_klines_loader)
            result = P.run_pipeline(
                ctx_rounds,
                bars,
                base_config,
                store,
                code_sha=code_sha,
                now=datetime.now(timezone.utc),
                n_trials=args.trials,
                seed=args.seed,
                fee_rate=args.fee_rate,
            )
            tag = key.replace("|", "_").replace("/", "-")
            (runs_dir / f"{tag}.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
            record["status"] = result.get("status")
            record["snapshot_id"] = result.get("snapshot_id")
        except Exception as exc:  # noqa: BLE001
            record["status"] = "error"
            record["error"] = f"{type(exc).__name__}: {exc}"
        summary["runs"].append(record)

    summary["attempted"] = len(summary["runs"])
    summary["shadow_started"] = sum(1 for r in summary["runs"] if r.get("status") == "shadow")
    (store.root / "last_train_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {"attempted": summary["attempted"], "shadow_started": summary["shadow_started"]},
            ensure_ascii=False,
        )
    )
    return 0


# ---------------------------------------------------------------- promote


def run_promote(rounds: List[Any], store: SnapshotStore) -> int:
    shadow_keys = list(_read_state(store).get("shadow", {}).keys())
    now = datetime.now(timezone.utc)
    details: List[Dict[str, Any]] = []
    promoted = 0
    for key in shadow_keys:
        record: Dict[str, Any] = {"context_key": key}
        try:
            ids = [
                str(item.round_id)
                for item in rounds
                if not item.censored and item.context_key == key
            ]
            ok = store.maybe_promote(key, ids, now)
            record["closed_ids"] = len(ids)
            record["promoted"] = bool(ok)
            if ok:
                promoted += 1
        except Exception as exc:  # noqa: BLE001
            record["error"] = f"{type(exc).__name__}: {exc}"
        details.append(record)
    print(
        json.dumps(
            {"shadow_contexts": len(shadow_keys), "promoted": promoted, "details": details},
            ensure_ascii=False,
        )
    )
    return 0


# ---------------------------------------------------------------- review


def run_review(rounds: List[Any], store: SnapshotStore) -> int:
    active_keys = list(_read_state(store).get("active", {}).keys())
    reviewed: List[Dict[str, Any]] = []
    for key in active_keys:
        record: Dict[str, Any] = {"context_key": key}
        try:
            samples = [
                {"net_return": float(item.actual_net_return)}
                for item in rounds
                if not item.censored
                and item.context_key == key
                and item.actual_net_return is not None
            ]
            record["samples"] = len(samples)
            record["status"] = store.review_active(key, samples)
        except Exception as exc:  # noqa: BLE001
            record["error"] = f"{type(exc).__name__}: {exc}"
        reviewed.append(record)
    print(
        json.dumps({"active_contexts": len(active_keys), "reviewed": reviewed}, ensure_ascii=False)
    )
    return 0


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["train", "promote", "review"])
    parser.add_argument("--ledger-db", default=str(DEFAULT_LEDGER))
    parser.add_argument("--store-root", default=str(DEFAULT_STORE))
    parser.add_argument("--regime-history", default=str(DEFAULT_REGIME_HISTORY))
    parser.add_argument("--base-config", default=str(DEFAULT_BASE_CONFIG))
    parser.add_argument(
        "--ensure-base",
        action="store_true",
        help="regenerate base config from exit_authority.DEFAULT_EXIT_CONFIG before run",
    )
    parser.add_argument("--timeframe", default="1H")
    parser.add_argument("--trials", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--fee-rate", type=float, default=0.001)
    args = parser.parse_args(argv)

    if args.ensure_base:
        base_config = ensure_base_config(Path(args.base_config))
    else:
        base_config = json.loads(Path(args.base_config).read_text(encoding="utf-8"))
    store = make_store(base_config, Path(args.store_root))
    rounds = load_rounds(Path(args.ledger_db), Path(args.regime_history))

    if args.mode == "train":
        return run_train(rounds, store, base_config, args, _code_sha())
    if args.mode == "promote":
        return run_promote(rounds, store)
    return run_review(rounds, store)


if __name__ == "__main__":
    raise SystemExit(main())
