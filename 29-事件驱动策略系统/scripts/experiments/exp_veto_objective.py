#!/usr/bin/env python3
"""veto 目标错位实验：把「选阈值」的目标从平衡准确率换成**被拦子集精确率**。

背景（DIAGNOSIS-29-M1 §7）：24h 概率已过校准门（`edge_vs_base` 正、`hit_rate` 0.68），
但 veto 准入卡在 `model_block_hit_ge_0.55` / `model_block_false_le_0.45`。
根因之一是**目标错位**：训练/选阈用的是「涨跌方向命中」（balanced accuracy），
验收却要求「被拦子集的精确率」。本脚本测两条改法：

* **A｜精确率选阈**：在同一次训练产出的 valid 集上扫 `model_block_margin`，
  选「被拦笔数 n≥30 且被拦子集精确率最高」的 margin，再到 test 上一次性评估；
* **B｜高置信×规则同向**：拦截条件收紧为 rule 与 model 同时判同一侧（`policy=both`），
  并同时放大 margin，等价于「模型高置信且规则层同向」。

评估口径与生产 `event_driven/veto_shadow.compare` 完全一致（多空两侧分别判断，
`forward_return` 为绝对前瞻收益；另附 excess 口径作对照，用于暴露「训练用超额、
验收用绝对」的口径错位）。

用法：
    python3 scripts/experiments/exp_veto_objective.py \
        --samples ml_data/event_samples_365d_excess.jsonl --horizon 24h
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    # 29 域根目录含中文，非合法包名；沿用 scripts/ 既有入口模式（B-003 可审计豁免）
    sys.path.insert(0, str(BASE_DIR))  # noqa: guard-sys-path

import event_driven.m1_model as m1  # noqa: E402
from event_driven.abc_replay import load_samples  # noqa: E402
from event_driven.abc_sample_builder import attach_excess_labels  # noqa: E402
from event_driven.veto_shadow import RULE_ON, compare  # noqa: E402

MIN_BLOCK_N = 30
TARGET_HIT = 0.55
TARGET_FALSE = 0.45


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _labels(rows: list[dict], horizon: str, mode: str) -> list[int]:
    return [int(label) for label in m1._labels(rows, horizon, mode)]


def _train_probs(rows: list[dict], horizon: str, label_mode: str = "excess") -> dict:
    """复刻 train_m1 的 split/训练/校准，额外返回逐行 valid/test 概率。"""
    import lightgbm as lgb  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    split = m1.event_level_split(rows, embargo_days=m1.EMBARGO_DAYS)
    vocab = m1._vocab_from(rows)
    x_train = np.asarray(m1._matrix(m1.build_feature_rows(split["train"], vocab)), dtype=float)
    x_valid = np.asarray(m1._matrix(m1.build_feature_rows(split["valid"], vocab)), dtype=float)
    x_test = np.asarray(m1._matrix(m1.build_feature_rows(split["test"], vocab)), dtype=float)
    y_train = _labels(split["train"], horizon, label_mode)
    y_valid = _labels(split["valid"], horizon, label_mode)

    params = {
        "objective": "binary",
        "learning_rate": 0.1,
        "num_leaves": 7,
        "min_data_in_leaf": 10,
        "feature_fraction": 0.9,
        "verbose": -1,
        "seed": 42,
        "num_threads": 2,
    }
    categorical_index = [m1.FEATURE_NAMES.index(name) for name in m1.CATEGORICAL_FEATURES]
    weights, _ = m1._balanced_weights(y_train)
    booster = lgb.train(
        params,
        lgb.Dataset(
            x_train,
            label=y_train,
            weight=np.asarray(weights, dtype=float),
            categorical_feature=categorical_index,
        ),
        num_boost_round=30,
    )
    calibrator = m1._fit_calibrator(list(booster.predict(x_valid)), y_valid, "platt")
    return {
        "valid_rows": split["valid"],
        "test_rows": split["test"],
        "valid_probs": [
            float(max(0.0, min(1.0, v))) for v in calibrator.predict(list(booster.predict(x_valid)))
        ],
        "test_probs": [
            float(max(0.0, min(1.0, v))) for v in calibrator.predict(list(booster.predict(x_test)))
        ],
    }


def _records(rows: list[dict], probs: list[float], horizon: str) -> list[dict]:
    """与 retrain_m1_monthly._veto_records 同口径，额外带 excess 前瞻收益。"""
    label_keys = m1._label_keys(horizon, "raw")
    excess_keys = m1._label_keys(horizon, "excess")
    out: list[dict] = []
    for row, probability in zip(rows, probs, strict=False):
        forward = None
        for key in label_keys:
            if row.get(key) is not None:
                forward = _to_float(row.get(key))
                break
        if forward is None:
            continue
        matrix = _to_float(row.get("matrix_score"))
        direction = "" if matrix == 0.0 else ("long" if matrix > 0 else "short")
        excess = None
        for key in excess_keys:
            if row.get(key) is not None:
                excess = _to_float(row.get(key))
                break
        out.append(
            {
                "asset_class": str(row.get("asset_class") or ""),
                "rule_direction": direction,
                "rule_strength": _to_float(row.get("importance")) / 100.0,
                "p_up": float(probability),
                "forward_return": forward,
                "forward_excess": excess,
                "close_cost": _to_float(row.get("close_cost")),
            }
        )
    return out


def _stats(records: list[dict], *, margin: float, policy: str, on: float = RULE_ON) -> dict:
    """复用生产 compare：给出指定 policy/margin 下的 block 汇总。"""
    report = compare(records, on=on, model_block_margin=margin)
    block = report["policies"][policy]["block"]
    return {
        "policy": policy,
        "margin": round(margin, 4),
        "n": block.get("n"),
        "hit_rate": block.get("hit_rate"),
        "false_block_rate": block.get("false_block_rate"),
        "net_after_cost": block.get("net_after_cost"),
        "pass_n": int(block.get("n") or 0) >= MIN_BLOCK_N,
        "pass_hit": (block.get("hit_rate") or 0.0) >= TARGET_HIT,
        "pass_false": (block.get("false_block_rate") or 1.0) <= TARGET_FALSE,
        "pass_net": (block.get("net_after_cost") or 0.0) > 0.0,
        "passed": bool(
            int(block.get("n") or 0) >= MIN_BLOCK_N
            and (block.get("hit_rate") or 0.0) >= TARGET_HIT
            and (block.get("false_block_rate") or 1.0) <= TARGET_FALSE
            and (block.get("net_after_cost") or 0.0) > 0.0
        ),
    }


def _sweep(
    records: list[dict], *, policy: str, margins: list[float], on: float = RULE_ON
) -> list[dict]:
    return [_stats(records, margin=value, policy=policy, on=on) for value in margins]


def _pick_optimal(rows: list[dict]) -> dict | None:
    """A：按「被拦子集精确率」选阈，n≥30 为硬约束（先满足 n，再最大化命中率）。"""
    feasible = [row for row in rows if row["pass_n"] and row["hit_rate"] is not None]
    if not feasible:
        return None
    return max(feasible, key=lambda row: (row["hit_rate"], row["n"]))


def _pick_constrained(rows: list[dict]) -> dict | None:
    """A2：直接按验收口径选阈——n≥30 且 hit≥0.55 且 false≤0.45，取拦截数最多者。"""
    feasible = [row for row in rows if row["passed"]]
    if not feasible:
        return None
    return max(feasible, key=lambda row: row["n"])


def _to_excess(records: list[dict]) -> list[dict]:
    """把判对口径从绝对前瞻收益换成超额收益（模型训练目标本身就是超额）。"""
    out = []
    for row in records:
        if row.get("forward_excess") is None:
            continue
        item = dict(row)
        item["forward_return"] = row["forward_excess"]
        out.append(item)
    return out


def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="veto 目标错位实验")
    parser.add_argument("--samples", required=True)
    parser.add_argument("--horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--json-out", default="")
    parser.add_argument(
        "--label-mode",
        default="excess",
        choices=["raw", "excess"],
        help="训练标签口径；判对逻辑恒用绝对前瞻收益，便于跨口径对照",
    )
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_samples(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2
    attach_excess_labels(rows)

    trained = _train_probs(rows, args.horizon, args.label_mode)
    valid = _records(trained["valid_rows"], trained["valid_probs"], args.horizon)
    test = _records(trained["test_rows"], trained["test_probs"], args.horizon)
    print(f"样本 {len(rows)} 行 → valid {len(valid)} / test {len(test)} 条 veto 记录")
    print(
        f"规则基线 on={RULE_ON}；准入线：n>={MIN_BLOCK_N}、hit>={TARGET_HIT}、false<={TARGET_FALSE}"
    )

    margins = [round(0.02 + 0.01 * i, 2) for i in range(34)]

    # 现状基线
    base_valid = _stats(valid, margin=0.05, policy="model")
    base_test = _stats(test, margin=0.05, policy="model")
    rule_test = _stats(test, margin=0.05, policy="rule")

    print("\n=== 现状（margin=0.05，balanced-acc 选阈）===")
    print(
        f"test  model: n={base_test['n']} hit={_fmt(base_test['hit_rate'])} "
        f"false={_fmt(base_test['false_block_rate'])} net={_fmt(base_test['net_after_cost'])} "
        f"passed={base_test['passed']}"
    )
    print(
        f"test  rule : n={rule_test['n']} hit={_fmt(rule_test['hit_rate'])} "
        f"false={_fmt(rule_test['false_block_rate'])} net={_fmt(rule_test['net_after_cost'])}"
    )

    # 方向 A：精确率选阈（policy=model）
    sweep_a = _sweep(valid, policy="model", margins=margins)
    best_a = _pick_optimal(sweep_a)
    print("\n=== A｜被拦子集精确率选阈（valid 选、test 评）===")
    if best_a is None:
        print("valid 上无 margin 满足 n≥30 → 不可行")
        test_a = None
    else:
        test_a = _stats(test, margin=best_a["margin"], policy="model")
        print(
            f"选中 margin={best_a['margin']} (valid n={best_a['n']} hit={_fmt(best_a['hit_rate'])})"
        )
        print(
            f"test  model: n={test_a['n']} hit={_fmt(test_a['hit_rate'])} "
            f"false={_fmt(test_a['false_block_rate'])} net={_fmt(test_a['net_after_cost'])} "
            f"passed={test_a['passed']}"
        )

    # 方向 B：模型高置信 × 规则同向（policy=both，margin 同步放大）
    sweep_b = _sweep(valid, policy="both", margins=margins)
    best_b = _pick_optimal(sweep_b)
    print("\n=== B｜模型高置信 × 规则同向（policy=both）===")
    if best_b is None:
        print("valid 上无 margin 满足 n≥30 → 不可行")
        test_b = None
    else:
        test_b = _stats(test, margin=best_b["margin"], policy="both")
        print(
            f"选中 margin={best_b['margin']} (valid n={best_b['n']} hit={_fmt(best_b['hit_rate'])})"
        )
        print(
            f"test  both : n={test_b['n']} hit={_fmt(test_b['hit_rate'])} "
            f"false={_fmt(test_b['false_block_rate'])} net={_fmt(test_b['net_after_cost'])} "
            f"passed={test_b['passed']}"
        )

    # 方向 A2：直接按验收口径选阈（hit≥0.55 & false≤0.45 & n≥30）
    sweep_a2 = _sweep(valid, policy="model", margins=margins)
    best_a2 = _pick_constrained(sweep_a2)
    print("\n=== A2｜按验收口径选阈（valid 上 n≥30 & hit≥0.55 & false≤0.45）===")
    if best_a2 is None:
        test_a2 = None
        print("valid 上无 margin 同时满足三条 → 不可行（不能靠调阈过线）")
    else:
        test_a2 = _stats(test, margin=best_a2["margin"], policy="model")
        print(
            f"选中 margin={best_a2['margin']} (valid n={best_a2['n']} hit={_fmt(best_a2['hit_rate'])})"
        )
        print(
            f"test  model: n={test_a2['n']} hit={_fmt(test_a2['hit_rate'])} "
            f"false={_fmt(test_a2['false_block_rate'])} net={_fmt(test_a2['net_after_cost'])} "
            f"passed={test_a2['passed']}"
        )

    # 方向 B2：交集 + 验收口径选阈
    best_b2 = _pick_constrained(sweep_b)
    print("\n=== B2｜交集 + 验收口径选阈 ===")
    if best_b2 is None:
        test_b2 = None
        print("valid 上无 margin 同时满足三条 → 不可行")
    else:
        test_b2 = _stats(test, margin=best_b2["margin"], policy="both")
        print(
            f"选中 margin={best_b2['margin']} (valid n={best_b2['n']} hit={_fmt(best_b2['hit_rate'])})"
        )
        print(
            f"test  both : n={test_b2['n']} hit={_fmt(test_b2['hit_rate'])} "
            f"false={_fmt(test_b2['false_block_rate'])} net={_fmt(test_b2['net_after_cost'])} "
            f"passed={test_b2['passed']}"
        )

    # 口径对照：判对标准换成超额收益（模型训练目标就是超额）
    valid_x, test_x = _to_excess(valid), _to_excess(test)
    sweep_x = _sweep(valid_x, policy="model", margins=margins)
    best_x = _pick_constrained(sweep_x)
    print("\n=== X｜同一阈值，判对口径改为超额收益（暴露训练/验收口径错位）===")
    print(
        f"test  model(margin=0.05, excess 口径): "
        f"n={_stats(test_x, margin=0.05, policy='model')['n']} "
        f"hit={_fmt(_stats(test_x, margin=0.05, policy='model')['hit_rate'])} "
        f"false={_fmt(_stats(test_x, margin=0.05, policy='model')['false_block_rate'])}"
    )
    if best_x is None:
        test_x_best = None
        print("valid(excess 口径) 上无 margin 满足三条 → 不可行")
    else:
        test_x_best = _stats(test_x, margin=best_x["margin"], policy="model")
        print(
            f"选中 margin={best_x['margin']} (valid n={best_x['n']} hit={_fmt(best_x['hit_rate'])}) "
            f"→ test: n={test_x_best['n']} hit={_fmt(test_x_best['hit_rate'])} "
            f"false={_fmt(test_x_best['false_block_rate'])} passed={test_x_best['passed']}"
        )

    # 前沿表（test 全 margin，供人工判断是否靠调参硬凑）
    print("\n=== test 前沿：policy=model / policy=both ===")
    print(
        f"{'margin':>7s} {'A_n':>5s} {'A_hit':>7s} {'A_false':>8s} {'B_n':>5s} {'B_hit':>7s} {'B_false':>8s}"
    )
    test_a_sweep = _sweep(test, policy="model", margins=margins)
    test_b_sweep = _sweep(test, policy="both", margins=margins)
    for row_a, row_b in zip(test_a_sweep, test_b_sweep, strict=False):
        if (row_a["n"] or 0) < 5 and (row_b["n"] or 0) < 5:
            continue
        print(
            f"{row_a['margin']:>7.2f} {_fmt(row_a['n']):>5s} {_fmt(row_a['hit_rate']):>7s} "
            f"{_fmt(row_a['false_block_rate']):>8s} {_fmt(row_b['n']):>5s} "
            f"{_fmt(row_b['hit_rate']):>7s} {_fmt(row_b['false_block_rate']):>8s}"
        )

    payload = {
        "horizon": args.horizon,
        "n_rows": len(rows),
        "n_valid_records": len(valid),
        "n_test_records": len(test),
        "baseline": {"valid": base_valid, "test": base_test, "rule_test": rule_test},
        "direction_a": {"chosen": best_a, "test": test_a},
        "direction_a2_constrained": {"chosen": best_a2, "test": test_a2},
        "direction_b": {"chosen": best_b, "test": test_b},
        "direction_b2_constrained": {"chosen": best_b2, "test": test_b2},
        "excess_metric": {"chosen": best_x, "test": test_x_best},
        "frontier_test": {"model": test_a_sweep, "both": test_b_sweep},
    }
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
