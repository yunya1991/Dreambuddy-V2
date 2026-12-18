"""13 域内部贝叶斯搜索与无泄露 walk-forward 门禁。

不依赖 11 域；优化器只操作调用方注入的纯评估函数，不下单、不写生产配置。
"""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .exit_replay import closed_rounds

SearchSpace = Dict[str, Tuple[float, float, str]]


def dataset_fingerprint(rounds: Sequence[Any]) -> str:
    rows = [dataclasses.asdict(item) if dataclasses.is_dataclass(item) else item for item in rounds]
    payload = json.dumps(
        rows, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _atomic_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _load_checkpoint(path: Optional[Path]) -> Dict[str, Any]:
    if path is None:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {}


def _default_optimizer_factory(pbounds: Dict[str, Tuple[float, float]], seed: int) -> Any:
    from bayes_opt import BayesianOptimization

    return BayesianOptimization(f=None, pbounds=pbounds, random_state=int(seed), verbose=0)


def _normalized(raw: Dict[str, float], space: SearchSpace) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for name, (low, high, kind) in space.items():
        value = min(max(float(raw[name]), float(low)), float(high))
        result[name] = int(round(value)) if kind == "int" else float(value)
    return result


def bayesian_search(
    space: SearchSpace,
    evaluate: Callable[[Dict[str, Any]], float],
    *,
    n_trials: int,
    seed: int,
    code_sha: str,
    dataset_hash: str,
    checkpoint_path: Optional[Path] = None,
    optimizer_factory: Optional[Callable[[Dict[str, Tuple[float, float]], int], Any]] = None,
) -> Dict[str, Any]:
    """逐次 suggest/register 的贝叶斯搜索；同代码/数据/seed 可从 checkpoint 续跑。"""
    path = Path(checkpoint_path) if checkpoint_path is not None else None
    pbounds = {name: (float(low), float(high)) for name, (low, high, _kind) in space.items()}
    factory = optimizer_factory or _default_optimizer_factory
    optimizer = factory(pbounds, int(seed))
    checkpoint = _load_checkpoint(path)
    compatible = (
        checkpoint.get("optimizer") == "bayes_opt.BayesianOptimization"
        and int(checkpoint.get("seed", -1)) == int(seed)
        and checkpoint.get("code_sha") == code_sha
        and checkpoint.get("dataset_hash") == dataset_hash
        and checkpoint.get("space") == json.loads(json.dumps(space))
    )
    done: Dict[int, Dict[str, Any]] = {}
    if compatible:
        done = {
            int(row["i"]): row
            for row in checkpoint.get("trials", [])
            if isinstance(row, dict) and "i" in row and int(row["i"]) < int(n_trials)
        }

    for index in range(int(n_trials)):
        raw = {key: float(value) for key, value in optimizer.suggest().items()}
        if index in done:
            # 仍消费同一次 suggest，保证续跑与不中断运行的随机状态/后验序列一致。
            optimizer.register(params=raw, target=float(done[index]["target"]))
            continue
        params = _normalized(raw, space)
        target = float(evaluate(params))
        if not math.isfinite(target):
            target = -1e12
        optimizer.register(params=raw, target=target)
        done[index] = {
            "i": index,
            "params": params,
            "raw_params": raw,
            "target": target,
        }
        if path is not None:
            _atomic_json(
                path,
                {
                    "optimizer": "bayes_opt.BayesianOptimization",
                    "seed": int(seed),
                    "code_sha": code_sha,
                    "dataset_hash": dataset_hash,
                    "space": space,
                    "trials": [done[i] for i in sorted(done)],
                },
            )

    history = [done[i] for i in sorted(done)]
    best = max(history, key=lambda row: float(row["target"])) if history else None
    return {
        "optimizer": "bayes_opt.BayesianOptimization",
        "seed": int(seed),
        "code_sha": code_sha,
        "dataset_hash": dataset_hash,
        "n_trials": len(history),
        "history": history,
        "best_params": dict(best["params"]) if best else {},
        "best_target": float(best["target"]) if best else 0.0,
        "checkpoint": str(path) if path is not None else None,
    }


def _empty_gates(sample_count: int = 0) -> Dict[str, bool]:
    return {
        "sample_count": False,
        "net_positive": False,
        "not_worse_active": False,
        "not_worse_oco": False,
        "calmar_improved": False,
        "folds_not_worse": False,
        "drawdown_not_worse": False,
    }


def cscv_pbo(matrix: Sequence[Sequence[float]], s_blocks: Optional[int] = None) -> float:
    """基于分块指标矩阵的 CSCV 过拟合概率（PBO），口径对齐 45 评测的 pbo_cscv。

    ``matrix``：行=参数/策略，列=时间分块（如 walk-forward 各折 OOS 指标）。
    每个 CSCV 组合把 S 个分块均分为 IS / OOS 两半，取 IS 最优策略，若其 OOS 分位
    ≤0.5（即样本内最优在样本外落到后 50%）计入过拟合。PBO = 过拟合组合占比。

    分块数须为偶数；若传入奇数块则自动截断为最大的偶数字块。策略数或分块不足
    2 时抛 ``ValueError``（证据不足以计算，交由调用方判 insufficient-evidence）。
    """
    rows = [list(row) for row in matrix]
    if len(rows) < 2:
        raise ValueError("CSCV 至少需要 2 个策略/参数集")
    n_blocks = len(rows[0])
    if n_blocks < 2 or any(len(row) != n_blocks for row in rows):
        raise ValueError("CSCV 分块维度不一致或不足 2")
    s = s_blocks if s_blocks is not None else (n_blocks if n_blocks % 2 == 0 else n_blocks - 1)
    if s < 2 or s % 2 != 0 or s > n_blocks:
        raise ValueError("CSCV 分块数必须为不超过总块数的偶数")

    data = [row[:s] for row in rows]
    half = s // 2
    overfit = 0
    total = 0
    for is_blocks in itertools.combinations(range(s), half):
        oos_blocks = [b for b in range(s) if b not in is_blocks]
        is_scores = [sum(row[b] for b in is_blocks) / half for row in data]
        best = max(range(len(data)), key=lambda i: is_scores[i])
        oos_scores = [sum(row[b] for b in oos_blocks) / half for row in data]
        best_oos = oos_scores[best]
        # 相对分位：IS 最优策略在 OOS 中的排名占比（1=最好，1/N=最差）
        rank = sum(1 for score in oos_scores if score <= best_oos) / len(oos_scores)
        if rank <= 0.5:
            overfit += 1
        total += 1
    return overfit / total


def promotion_gates(
    candidate: Dict[str, float],
    active: Dict[str, float],
    oco: Dict[str, float],
    fold_results: Sequence[Tuple[bool, bool]],
    sample_count: int,
    min_samples: int = 50,
) -> Dict[str, bool]:
    """数值门禁；不接受 waiver/历史人工豁免参数。"""
    c_net, a_net, o_net = (
        float(candidate.get("net_return", 0.0)),
        float(active.get("net_return", 0.0)),
        float(oco.get("net_return", 0.0)),
    )
    c_calmar, a_calmar = float(candidate.get("calmar", 0.0)), float(active.get("calmar", 0.0))
    c_dd, a_dd = float(candidate.get("max_dd", 0.0)), float(active.get("max_dd", 0.0))
    if a_calmar > 0:
        calmar_ok = c_calmar >= a_calmar * 1.10
    else:
        calmar_ok = c_net > a_net and c_dd < a_dd
    required_folds = int(math.ceil(len(fold_results) * 0.75)) if fold_results else 1
    return {
        "sample_count": int(sample_count) >= int(min_samples),
        "net_positive": c_net > 0.0,
        "not_worse_active": c_net >= a_net,
        "not_worse_oco": c_net >= o_net,
        "calmar_improved": bool(calmar_ok),
        "folds_not_worse": bool(fold_results)
        and sum(1 for net_ok, _dd_ok in fold_results if net_ok) >= required_folds,
        "drawdown_not_worse": c_dd <= a_dd,
    }


def _aggregate(rows: Sequence[Dict[str, float]]) -> Dict[str, float]:
    total = sum(int(row.get("n", 0)) for row in rows)
    if not rows or total <= 0:
        return {"net_return": 0.0, "calmar": 0.0, "max_dd": 0.0, "n": total}
    return {
        "net_return": sum(float(row.get("net_return", 0.0)) * int(row.get("n", 0)) for row in rows)
        / total,
        "calmar": sum(float(row.get("calmar", 0.0)) * int(row.get("n", 0)) for row in rows) / total,
        "max_dd": max(float(row.get("max_dd", 0.0)) for row in rows),
        "n": total,
    }


def _failed_report(rounds: Sequence[Any], error: str) -> Dict[str, Any]:
    count = len(closed_rounds(rounds))
    gate = _empty_gates(count)
    return {
        "pass": False,
        "error": error,
        "sample_count": count,
        "folds": 0,
        "gate": gate,
        "history": [],
        "dataset_hash": dataset_fingerprint(closed_rounds(rounds)),
    }


def run_walk_forward(
    rounds: Sequence[Any],
    select_params: Callable[[Sequence[Any], int], Dict[str, Any]],
    evaluate_candidate: Callable[[Dict[str, Any], Sequence[Any]], Dict[str, float]],
    evaluate_active: Callable[[Sequence[Any]], Dict[str, float]],
    evaluate_oco: Callable[[Sequence[Any]], Dict[str, float]],
    *,
    folds: int = 4,
    min_samples: int = 50,
) -> Dict[str, Any]:
    """扩张训练窗 + folds 个独立 OOS 段；首段只训练，绝不当 OOS 回填。"""
    ordered = sorted(closed_rounds(rounds), key=lambda item: (item.closed_at or "", item.round_id))
    if not ordered:
        return _failed_report(rounds, "no_closed_rounds")
    keys = {item.context_key for item in ordered}
    if any(item.strategy_id == "unknown" for item in ordered):
        return _failed_report(rounds, "unknown_context")
    if len(keys) != 1:
        return _failed_report(rounds, "mixed_context")
    folds = int(folds)
    if folds < 4:
        raise ValueError("production gate requires at least 4 OOS folds")
    if len(ordered) < folds + 1:
        return _failed_report(rounds, "insufficient_folds")

    bounds = [round(i * len(ordered) / (folds + 1)) for i in range(folds + 2)]
    history: List[Dict[str, Any]] = []
    candidate_rows: List[Dict[str, float]] = []
    active_rows: List[Dict[str, float]] = []
    oco_rows: List[Dict[str, float]] = []
    fold_results: List[Tuple[bool, bool]] = []
    for fold in range(folds):
        train_end, oos_end = bounds[fold + 1], bounds[fold + 2]
        train, oos = ordered[:train_end], ordered[train_end:oos_end]
        if not train or not oos:
            continue
        params = select_params(train, fold)
        candidate = dict(evaluate_candidate(params, oos))
        active = dict(evaluate_active(oos))
        oco = dict(evaluate_oco(oos))
        candidate.setdefault("n", len(oos))
        active.setdefault("n", len(oos))
        oco.setdefault("n", len(oos))
        candidate_rows.append(candidate)
        active_rows.append(active)
        oco_rows.append(oco)
        fold_results.append(
            (
                float(candidate.get("net_return", 0.0)) >= float(active.get("net_return", 0.0)),
                float(candidate.get("max_dd", 0.0)) <= float(active.get("max_dd", 0.0)),
            )
        )
        history.append(
            {
                "fold": fold,
                "train_round_ids": [item.round_id for item in train],
                "oos_round_ids": [item.round_id for item in oos],
                "train_closed_at": [item.closed_at for item in train],
                "oos_closed_at": [item.closed_at for item in oos],
                "params": params,
                "candidate": candidate,
                "active": active,
                "oco": oco,
            }
        )

    candidate_all = _aggregate(candidate_rows)
    active_all = _aggregate(active_rows)
    oco_all = _aggregate(oco_rows)
    gate = promotion_gates(
        candidate_all, active_all, oco_all, fold_results, len(ordered), min_samples=min_samples
    )
    return {
        "pass": all(gate.values()) and len(history) == folds,
        "sample_count": len(ordered),
        "folds": len(history),
        "context_key": next(iter(keys)),
        "candidate": candidate_all,
        "active": active_all,
        "oco": oco_all,
        "gate": gate,
        "history": history,
        "dataset_hash": dataset_fingerprint(ordered),
    }
