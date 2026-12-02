#!/usr/bin/env python3
"""exp_29_veto_gain — 规则 vs M1 的 veto 级对照（样本外 test）。

背景（M1 训练闭环第 3 步）
    只看方向 Brier 无法回答「模型拦截是否比规则更值」。本脚本在留出集上对同一批
    事件比较「若持有反向仓，规则/模型各自会拦/会平哪一侧」，并计算：
        拦截胜率、误拦率、平均避免损失、平均错失收益、误平成本。

口径
    * 切分复用 ``m1_model.event_level_split``（70/15/15 + embargo），test 完全不参与训练；
    * 两个预注册变体：baseline（去掉 micro_features）/ micro（全量特征）；
    * 规则强度代理 = ``importance/100``（与 ``news_event_source`` 的单条权重同口径）；
      缺 importance → 0（不臆造，等于不拦）；
    * 模型概率 = 校准后 p_up；阈值先验见 ``event_driven.veto_shadow``。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_29_veto_gain.py
    python3 scripts/experiments/exp_29_veto_gain.py --horizon 4h --samples <jsonl>

输出
    ml_data/experiments/exp_29_veto_gain.json（不写模型、不联网）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.event_scope_tier import classify_event  # noqa: E402
from event_driven.m1_model import (  # noqa: E402
    EMBARGO_DAYS,
    event_level_split,
    predict_proba,
    train_m1,
)
from event_driven.veto_shadow import compare  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "exp_29_veto_gain.json"

LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "24h": ("forward_return_24h", "forward_return"),
    "4h": ("forward_return_4h",),
}


def load_samples(path: Path) -> list[dict]:
    rows: list[dict] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def strip_micro_features(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        copy = dict(row)
        copy.pop("micro_features", None)
        out.append(copy)
    return out


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _forward(row: Mapping[str, Any], horizon: str) -> float | None:
    for key in LABEL_KEYS.get(horizon, LABEL_KEYS["24h"]):
        if row.get(key) is not None:
            return _to_float(row.get(key))
    return None


def rule_strength(row: Mapping[str, Any], mode: str) -> float:
    """规则强度代理。

    ``importance``      = 归档 importance/100（旧口径，默认）；
    ``scope_weight``    = 事件作用域层级权重（§7.7 六层）；
    ``scope_x_importance`` = 两者相乘（影响半径 × 重要度）。
    """
    importance = _to_float(row.get("importance")) / 100.0
    if mode == "importance":
        return importance
    scope = classify_event(
        str(row.get("event_type") or ""),
        row.get("sub_type"),
        title=str(row.get("title") or "") or None,
    )
    if mode == "scope_weight":
        return scope.weight
    return scope.weight * importance


def build_records(
    test_rows: list[dict],
    probabilities: list[float],
    *,
    horizon: str,
    strength_mode: str = "importance",
) -> list[dict]:
    """把 test 行转成 veto_shadow.compare 需要的记录（只做字段映射）。"""
    records: list[dict] = []
    for row, probability in zip(test_rows, probabilities, strict=False):
        forward = _forward(row, horizon)
        if forward is None:
            continue
        matrix = _to_float(row.get("matrix_score"))
        if matrix == 0.0:
            direction = ""
        else:
            direction = "long" if matrix > 0 else "short"
        records.append(
            {
                "asset_class": str(row.get("asset_class") or ""),
                "rule_direction": direction,
                "rule_strength": rule_strength(row, strength_mode),
                "p_up": float(probability),
                "forward_return": forward,
                "close_cost": _to_float(row.get("close_cost")),
            }
        )
    return records


def _variant(
    rows: list[dict],
    *,
    horizon: str,
    embargo_days: int,
    strength_mode: str,
) -> dict[str, Any]:
    split = event_level_split(rows, embargo_days=embargo_days)
    result = train_m1(
        rows,
        model_dir=None,
        embargo_days=embargo_days,
        label_horizon=horizon,
    )
    out: dict[str, Any] = {
        "trained": bool(result.get("trained")),
        "reason": result.get("reason"),
        "n_test": len(split["test"]),
        "metrics": (result.get("manifest") or {}).get("metrics") or {},
        "gate": (result.get("manifest") or {}).get("gate") or {},
    }
    if not result.get("trained"):
        return out
    probabilities = predict_proba(result, split["test"])
    records = build_records(
        split["test"], probabilities, horizon=horizon, strength_mode=strength_mode
    )
    out["records"] = len(records)
    out["veto"] = compare(records)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 规则 vs M1 veto 级对照")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument(
        "--rule-strength",
        default="importance",
        choices=["importance", "scope_weight", "scope_x_importance"],
        help="规则强度口径：归档重要度 / 事件作用域权重 / 两者相乘",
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

    report = {
        "samples": str(path),
        "horizon": args.horizon,
        "embargo_days": args.embargo_days,
        "rule_strength_mode": args.rule_strength,
        "variants": {
            "baseline": _variant(
                strip_micro_features(rows),
                horizon=args.horizon,
                embargo_days=args.embargo_days,
                strength_mode=args.rule_strength,
            ),
            "micro": _variant(
                rows,
                horizon=args.horizon,
                embargo_days=args.embargo_days,
                strength_mode=args.rule_strength,
            ),
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    for name, item in report["variants"].items():
        print(
            f"[{name}] trained={item['trained']} n_test={item['n_test']} "
            f"brier_cal={item['metrics'].get('brier_m1_cal')} "
            f"hit={item['metrics'].get('hit_rate')} shadow={item['gate'].get('shadow_allowed')}"
        )
        veto = item.get("veto") or {}
        for policy, data in (veto.get("policies") or {}).items():
            block = data.get("block") or {}
            close = data.get("close") or {}
            print(
                f"  {policy}: block n={block.get('n')} hit={block.get('hit_rate')} "
                f"false={block.get('false_block_rate')} net={block.get('net')} | "
                f"close n={close.get('n')} hit={close.get('hit_rate')} "
                f"net_after_cost={close.get('net_after_cost')}"
            )
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
