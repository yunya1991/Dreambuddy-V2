#!/usr/bin/env python3
"""离线实验：24h vs 4h 标签 + 分事件大类 / 分资产桶 + 跨资产特征开/关。

用法：
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_segmented_4h.py
    python3 scripts/experiments/exp_segmented_4h.py \
        --samples ml_data/event_samples_365d_ev_micro_xasset.jsonl \
        --out ml_data/experiments/segmented_4h_xasset.json

实验口径：
    a. 全局 24h / 4h 基线（``train_m1``）；
    b. 每组跑两档：``no_xasset``（把 evidence_features 的 ev_x_* 置 0）
       与 ``with_xasset``（保留回填值），其余字段完全一致 → 严格消融；
    c. 分事件大类（event_type 前缀；无虚线的历史值归并到 policy/macro/
       geopolitical/crypto 四个家族）在 4h 标签上单独训练；
    d. 分资产桶（asset_class）同上；
    e. ``crypto_l1l2`` 桶在 4h / 24h × 两档特征下单独训练（重点复核）。

硬约束：
    * 分组 ``n_events < MIN_EVENTS(500)`` → 如实标 ``skipped``，回退全局 4h 模型
      （用全局 4h 模型在该组 test 行上打分），**不合并小样本硬训**；
    * 分组与全局共用**同一事件级 70/15/15 切分 + 5 天 embargo**
      （切分来自 ``event_level_split``，与 ``train_m1`` 内部完全一致）；
    * 分组训练复用 ``train_m1`` 的超参与校准口径（LightGBM 同参 + 等渗校准 +
      验证集平衡准确率阈值），只替换样本子集，不写模型、不联网；
    * 不修改 ``event_driven/`` 生产模块，仅只读 import 其口径函数。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需要先把系统根目录加入 sys.path 才能 import event_driven
import argparse
import copy
import json
import sys
from collections import defaultdict
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.evidence_features import EVIDENCE_FEATURE_NAMES  # noqa: PLC0415
from event_driven.m1_model import (  # noqa: PLC0415
    CATEGORICAL_FEATURES,
    EMBARGO_DAYS,
    FEATURE_NAMES,
    HIT_RATE_MIN,
    MIN_EVENTS,
    SHADOW_BRIER_GAIN,
    _balanced_accuracy,
    _balanced_weights,
    _best_threshold,
    _brier,
    _labels,
    _matrix,
    _to_float,
    _vocab_from,
    build_feature_rows,
    event_level_split,
    predict_matrix,
    predict_proba,
    train_m1,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "segmented_4h.json"
XASSET_KEYS: tuple[str, ...] = tuple(
    name for name in EVIDENCE_FEATURE_NAMES if name.startswith("ev_x_")
)
MODES: tuple[str, ...] = ("no_xasset", "with_xasset")

# event_type 实文件值为下划线风格（monetary_policy 等），无 "policy.xxx" 虚线前缀；
# 归并到任务要求的四个大类，命名的虚线形式（policy.xxx）也按前缀切分。
EVENT_TYPE_FAMILY: dict[str, str] = {
    "monetary_policy": "policy",
    "fiscal_policy": "policy",
    "macro_data": "macro",
    "geopolitical_conflict": "geopolitical",
}

_TRAIN_PARAMS = {
    "objective": "binary",
    "learning_rate": 0.1,
    "num_leaves": 7,
    "min_data_in_leaf": 10,
    "feature_fraction": 0.9,
    "verbose": -1,
    "seed": 42,
    "num_threads": 2,
}
_NUM_BOOST_ROUND = 30
_LABEL_KEYS = {
    "24h": ("forward_return_24h", "forward_return"),
    "4h": ("forward_return_4h",),
}


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def has_label(row: dict, horizon: str) -> bool:
    return any(row.get(key) is not None for key in _LABEL_KEYS[horizon])


def event_type_group(value: object) -> str:
    text = str(value or "")
    if "." in text:
        return text.split(".", 1)[0]
    return EVENT_TYPE_FAMILY.get(text, text)


def asset_group(value: object) -> str:
    return str(value or "")


def zero_xasset(rows: list[dict]) -> list[dict]:
    """把 ev_x_* 置 0（其它字段不动），构造「不加跨资产」对照。"""
    out: list[dict] = []
    for row in rows:
        item = dict(row)
        evidence = dict(item.get("evidence_features") or {})
        for key in XASSET_KEYS:
            evidence[key] = 0.0
        item["evidence_features"] = evidence
        out.append(item)
    return out


def xasset_coverage(rows: list[dict]) -> dict:
    total = len(rows) or 1
    nonzero: dict[str, int] = dict.fromkeys(XASSET_KEYS, 0)
    covered = 0
    for row in rows:
        evidence = row.get("evidence_features") or {}
        hit = False
        for key in XASSET_KEYS:
            if abs(_to_float(evidence.get(key))) > 1e-12:
                nonzero[key] += 1
                hit = True
        if hit:
            covered += 1
    return {
        "rows": len(rows),
        "feature_names": list(XASSET_KEYS),
        "covered_rows": covered,
        "covered_ratio": round(covered / total, 4),
        "nonzero_rows": nonzero,
        "nonzero_ratio": {key: round(value / total, 4) for key, value in nonzero.items()},
    }


def _event_ids(rows: list[dict]) -> set[str]:
    return {str(row.get("event_id") or "") for row in rows if row.get("event_id") is not None}


def _n_events(rows: list[dict]) -> int:
    return len({eid for eid in _event_ids(rows) if eid})


def _global_metrics(result: dict) -> dict:
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics") or {}
    gate = manifest.get("gate") or {}
    return {
        "trained": bool(result.get("trained")),
        "reason": result.get("reason"),
        "n_events": manifest.get("n_events"),
        "n_samples": manifest.get("n_samples"),
        "n_train": (manifest.get("data_window") or {}).get("n_train"),
        "n_valid": (manifest.get("data_window") or {}).get("n_valid"),
        "n_test": (manifest.get("data_window") or {}).get("n_test"),
        "brier_m0": metrics.get("brier_m0"),
        "brier_m1_raw": metrics.get("brier_m1_raw"),
        "brier_m1_cal": metrics.get("brier_m1_cal"),
        "brier_base": metrics.get("brier_base"),
        "improvement": metrics.get("improvement"),
        "edge_vs_base": metrics.get("edge_vs_base"),
        "hit_rate": metrics.get("hit_rate"),
        "balanced_accuracy": metrics.get("balanced_accuracy"),
        "decision_threshold": metrics.get("decision_threshold"),
        "test_up_rate": (manifest.get("label_balance") or {}).get("test_up_rate"),
        "shadow_allowed": bool(gate.get("shadow_allowed")),
    }


def _score_block(
    calibrated: list[float],
    raw: list[float],
    m0: list[float],
    labels: list[int],
    threshold: float,
) -> dict:
    """与 ``train_m1`` 同口径的 test 指标块。"""
    brier_m0 = _brier(m0, labels)
    brier_raw = _brier(raw, labels)
    brier_cal = _brier(calibrated, labels)
    improvement = float((brier_m0 - brier_cal) / brier_m0 if brier_m0 > 0 else 0.0)
    base_rate = float(sum(labels) / len(labels)) if labels else 0.0
    brier_base = base_rate * (1.0 - base_rate)
    edge_vs_base = float((brier_base - brier_cal) / brier_base if brier_base > 0 else 0.0)
    hit_rate = (
        float(
            sum(
                1
                for probability, label in zip(calibrated, labels, strict=False)
                if (probability >= threshold) == (label == 1)
            )
            / len(labels)
        )
        if labels
        else 0.0
    )
    shadow_allowed = bool(
        improvement >= SHADOW_BRIER_GAIN and brier_cal < brier_base and hit_rate > HIT_RATE_MIN
    )
    return {
        "n_test": len(labels),
        "brier_m0": round(brier_m0, 6),
        "brier_m1_raw": round(brier_raw, 6),
        "brier_m1_cal": round(brier_cal, 6),
        "brier_base": round(brier_base, 6),
        "improvement": round(improvement, 6),
        "edge_vs_base": round(edge_vs_base, 6),
        "hit_rate": round(hit_rate, 6),
        "balanced_accuracy": round(
            _balanced_accuracy(calibrated, labels, threshold) if labels else 0.0, 6
        ),
        "decision_threshold": round(float(threshold), 4),
        "test_up_rate": round(base_rate, 6),
        "hit_rate_pass_55": bool(hit_rate > HIT_RATE_MIN),
        "shadow_allowed": shadow_allowed,
    }


def _train_segment(seg_rows: list[dict], split: dict, horizon: str) -> dict:
    """在给定事件级切分窗口内训练一个分组模型（口径对齐 ``train_m1``）。"""
    import lightgbm as lgb  # noqa: PLC0415 — 仅训练路径需要
    import numpy as np  # noqa: PLC0415
    from sklearn.isotonic import IsotonicRegression  # noqa: PLC0415

    def _rows_of(partition: str) -> list[dict]:
        ids = _event_ids(split[partition])
        return [row for row in seg_rows if str(row.get("event_id") or "") in ids]

    train_rows = _rows_of("train")
    valid_rows = _rows_of("valid")
    test_rows = _rows_of("test")
    if not train_rows or not valid_rows or not test_rows:
        return {"trained": False, "reason": "insufficient_split_after_embargo"}

    vocab = _vocab_from(seg_rows)
    x_train = np.asarray(_matrix(build_feature_rows(train_rows, vocab)), dtype=float)
    x_valid = np.asarray(_matrix(build_feature_rows(valid_rows, vocab)), dtype=float)
    x_test = np.asarray(_matrix(build_feature_rows(test_rows, vocab)), dtype=float)
    y_train = np.asarray(_labels(train_rows, horizon), dtype=int)
    y_valid = np.asarray(_labels(valid_rows, horizon), dtype=int)
    y_test = np.asarray(_labels(test_rows, horizon), dtype=int)
    if len(set(y_train.tolist())) < 2 or len(set(y_valid.tolist())) < 2:
        return {"trained": False, "reason": "single_class_in_split"}

    categorical_index = [FEATURE_NAMES.index(name) for name in CATEGORICAL_FEATURES]
    weights_train, _ = _balanced_weights(y_train)
    booster = lgb.train(
        _TRAIN_PARAMS,
        lgb.Dataset(
            x_train,
            label=y_train,
            weight=np.asarray(weights_train, dtype=float),
            categorical_feature=categorical_index,
        ),
        num_boost_round=_NUM_BOOST_ROUND,
    )

    raw_valid = [float(value) for value in booster.predict(x_valid)]
    raw_test = [float(value) for value in booster.predict(x_test)]
    calibrator = IsotonicRegression(out_of_bounds="clip")
    calibrator.fit(raw_valid, y_valid)
    calibrated_valid = [float(max(0.0, min(1.0, value))) for value in calibrator.predict(raw_valid)]
    calibrated_test = [float(max(0.0, min(1.0, value))) for value in calibrator.predict(raw_test)]
    threshold = _best_threshold(calibrated_valid, y_valid)

    m0 = [(_to_float(row.get("matrix_score")) + 1.0) / 2.0 for row in test_rows]
    block = _score_block(calibrated_test, raw_test, m0, y_test.tolist(), threshold)
    block.update(
        {
            "trained": True,
            "reason": "ok",
            "n_events": _n_events(seg_rows),
            "n_samples": len(seg_rows),
            "n_train": len(train_rows),
            "n_valid": len(valid_rows),
            "n_test": len(test_rows),
        }
    )
    block["_test_rows"] = test_rows
    block["_calibrated_test"] = calibrated_test
    return block


def _fallback_block(
    global_result: dict,
    global_metrics: dict,
    seg_test_rows: list[dict],
    horizon: str,
) -> dict:
    """样本不足：用全局 4h 模型在该组 test 行上打分（生产回退口径）。"""
    if not seg_test_rows:
        return {"n_test": 0, "reason": "empty_test"}
    features = build_feature_rows(seg_test_rows, global_result.get("vocab"))
    raw = predict_matrix({**global_result, "calibrator": None}, features)
    calibrated = predict_proba(global_result, seg_test_rows)
    m0 = [(_to_float(row.get("matrix_score")) + 1.0) / 2.0 for row in seg_test_rows]
    labels = _labels(seg_test_rows, horizon)
    threshold = float(global_metrics.get("decision_threshold") or 0.5)
    block = _score_block(calibrated, raw, m0, labels, threshold)
    # 回退不是一次独立准入：无自有模型即不允许 shadow，避免借用全局模型的通过结论。
    block["shadow_allowed"] = False
    return block


def _segments(
    groups: dict[str, list[dict]],
    split: dict,
    horizon: str,
    global_result: dict,
    global_metrics: dict,
    members: dict[str, list[str]],
) -> dict:
    out: dict[str, dict] = {}
    for name in sorted(groups):
        seg_rows = groups[name]
        n_events = _n_events(seg_rows)
        entry: dict = {
            "n_events": n_events,
            "n_samples": len(seg_rows),
            "event_types": members.get(name, []),
        }
        if n_events < MIN_EVENTS:
            test_ids = _event_ids(split["test"])
            seg_test = [row for row in seg_rows if str(row.get("event_id") or "") in test_ids]
            entry.update(
                {
                    "skipped": True,
                    "skip_reason": f"insufficient_events:{n_events}<{MIN_EVENTS}",
                    "fallback": "global_4h",
                    "beats_global": None,
                    "own_model": False,
                }
            )
            entry.update(_fallback_block(global_result, global_metrics, seg_test, horizon))
            out[name] = entry
            continue

        model = _train_segment(seg_rows, split, horizon)
        test_rows = model.pop("_test_rows", [])
        model.pop("_calibrated_test", None)
        global_cal = predict_proba(global_result, test_rows) if test_rows else []
        labels = _labels(test_rows, horizon) if test_rows else []
        global_brier = round(_brier(global_cal, labels), 6) if labels else None
        seg_brier = model.get("brier_m1_cal")
        entry.update(
            {
                "skipped": False,
                "fallback": None,
                "own_model": bool(model.get("trained")),
                "global_4h_brier_cal_on_group_test": global_brier,
                "beats_global": (
                    bool(seg_brier < global_brier)
                    if isinstance(seg_brier, (int, float)) and isinstance(global_brier, float)
                    else None
                ),
            }
        )
        entry.update(model)
        out[name] = entry
    return out


def _bucket_focus(
    rows: list[dict],
    horizon: str,
    mode: str,
    group: str,
    split: dict,
    global_result: dict,
) -> dict:
    """单一资产桶在指定标签周期 + 特征档位下的独立训练结果。"""
    subset = [row for row in rows if has_label(row, horizon)]
    if mode == "no_xasset":
        subset = zero_xasset(subset)
    seg_rows = [row for row in subset if asset_group(row.get("asset_class")) == group]
    n_events = _n_events(seg_rows)
    if n_events < MIN_EVENTS:
        return {
            "mode": mode,
            "skipped": True,
            "skip_reason": f"insufficient_events:{n_events}<{MIN_EVENTS}",
            "n_events": n_events,
            "n_samples": len(seg_rows),
        }
    model = _train_segment(seg_rows, split, horizon)
    test_rows = model.pop("_test_rows", [])
    model.pop("_calibrated_test", None)
    labels = _labels(test_rows, horizon) if test_rows else []
    global_cal = predict_proba(global_result, test_rows) if test_rows else []
    global_brier = round(_brier(global_cal, labels), 6) if labels else None
    seg_brier = model.get("brier_m1_cal")
    return {
        "mode": mode,
        "skipped": False,
        "global_brier_cal_on_bucket_test": global_brier,
        "beats_global": (
            bool(seg_brier < global_brier)
            if isinstance(seg_brier, (int, float)) and isinstance(global_brier, float)
            else None
        ),
        **model,
    }


def _delta(with_block: dict, no_block: dict, key: str) -> float | None:
    """with_xasset − no_xasset（负值表示跨资产特征改善 Brier）。"""
    left, right = with_block.get(key), no_block.get(key)
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return round(float(left) - float(right), 6)
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="24h/4h + 分组建模 + 跨资产消融实验")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2
    rows.sort(key=lambda row: str(row.get("ts") or ""))

    coverage = xasset_coverage(rows)
    subset_by_horizon = {
        horizon: [row for row in rows if has_label(row, horizon)] for horizon in ("24h", "4h")
    }

    global_blocks: dict[str, dict[str, dict]] = {}
    global_results: dict[tuple[str, str], dict] = {}
    for horizon, subset in subset_by_horizon.items():
        global_blocks[horizon] = {}
        for mode in MODES:
            data = zero_xasset(subset) if mode == "no_xasset" else subset
            result = train_m1(copy.deepcopy(data), model_dir=None, label_horizon=horizon)
            global_results[(horizon, mode)] = result
            global_blocks[horizon][mode] = _global_metrics(result)

    splits = {
        horizon: event_level_split(subset, embargo_days=EMBARGO_DAYS)
        for horizon, subset in subset_by_horizon.items()
    }

    subset_4h = subset_by_horizon["4h"]
    by_event_type: dict[str, list[dict]] = defaultdict(list)
    et_members: dict[str, set[str]] = defaultdict(set)
    for row in subset_4h:
        group = event_type_group(row.get("event_type"))
        by_event_type[group].append(row)
        et_members[group].add(str(row.get("event_type") or ""))

    by_asset: dict[str, list[dict]] = defaultdict(list)
    for row in subset_4h:
        by_asset[asset_group(row.get("asset_class"))].append(row)

    event_type_segments = _segments(
        dict(by_event_type),
        splits["4h"],
        "4h",
        global_results[("4h", "with_xasset")],
        global_blocks["4h"]["with_xasset"],
        {name: sorted(values) for name, values in et_members.items()},
    )
    asset_segments = _segments(
        dict(by_asset),
        splits["4h"],
        "4h",
        global_results[("4h", "with_xasset")],
        global_blocks["4h"]["with_xasset"],
        {},
    )

    focus_group = "crypto_l1l2"
    crypto_focus: dict[str, dict] = {"asset_class": focus_group}
    for horizon in ("24h", "4h"):
        crypto_focus[horizon] = {}
        for mode in MODES:
            crypto_focus[horizon][mode] = _bucket_focus(
                rows,
                horizon,
                mode,
                focus_group,
                splits[horizon],
                global_results[(horizon, mode)],
            )

    focus_deltas: dict[str, dict] = {}
    for horizon in ("24h", "4h"):
        with_block = crypto_focus[horizon]["with_xasset"]
        no_block = crypto_focus[horizon]["no_xasset"]
        focus_deltas[horizon] = {
            "brier_m1_cal_delta": _delta(with_block, no_block, "brier_m1_cal"),
            "hit_rate_delta": _delta(with_block, no_block, "hit_rate"),
            "edge_vs_base_delta": _delta(with_block, no_block, "edge_vs_base"),
            "xasset_helps": (
                bool(
                    isinstance(with_block.get("brier_m1_cal"), (int, float))
                    and isinstance(no_block.get("brier_m1_cal"), (int, float))
                    and with_block["brier_m1_cal"] < no_block["brier_m1_cal"]
                )
                if not with_block.get("skipped") and not no_block.get("skipped")
                else None
            ),
        }

    beating: list[str] = []
    skipped: list[str] = []
    for bucket, segments in (("event_type", event_type_segments), ("asset_class", asset_segments)):
        for name, entry in segments.items():
            if entry.get("skipped"):
                skipped.append(f"{bucket}:{name}")
            elif entry.get("beats_global"):
                beating.append(f"{bucket}:{name}")

    g24_no = global_blocks["24h"]["no_xasset"]
    g24_x = global_blocks["24h"]["with_xasset"]
    g4_no = global_blocks["4h"]["no_xasset"]
    g4_x = global_blocks["4h"]["with_xasset"]

    payload = {
        "samples": str(path),
        "rows": len(rows),
        "n_events": _n_events(rows),
        "xasset_coverage": coverage,
        "label_horizon_support": {
            horizon: {"rows": len(subset), "events": _n_events(subset)}
            for horizon, subset in subset_by_horizon.items()
        },
        "split": {
            "policy": "event_level_time_70_15_15_with_embargo",
            "embargo_days": EMBARGO_DAYS,
            "24h": {
                "n_train_events": _n_events(splits["24h"]["train"]),
                "n_valid_events": _n_events(splits["24h"]["valid"]),
                "n_test_events": _n_events(splits["24h"]["test"]),
            },
            "4h": {
                "n_train_events": _n_events(splits["4h"]["train"]),
                "n_valid_events": _n_events(splits["4h"]["valid"]),
                "n_test_events": _n_events(splits["4h"]["test"]),
            },
        },
        "gate": {
            "min_events": MIN_EVENTS,
            "hit_rate_min": HIT_RATE_MIN,
            "shadow_brier_gain": SHADOW_BRIER_GAIN,
        },
        "global": global_blocks,
        "global_xasset_delta": {
            "24h": {
                "brier_m1_cal_delta": _delta(g24_x, g24_no, "brier_m1_cal"),
                "hit_rate_delta": _delta(g24_x, g24_no, "hit_rate"),
                "edge_vs_base_delta": _delta(g24_x, g24_no, "edge_vs_base"),
            },
            "4h": {
                "brier_m1_cal_delta": _delta(g4_x, g4_no, "brier_m1_cal"),
                "hit_rate_delta": _delta(g4_x, g4_no, "hit_rate"),
                "edge_vs_base_delta": _delta(g4_x, g4_no, "edge_vs_base"),
            },
        },
        "crypto_focus": crypto_focus,
        "crypto_focus_delta": focus_deltas,
        "segments": {"event_type": event_type_segments, "asset_class": asset_segments},
        "conclusion": {
            "segments_beating_global": sorted(beating),
            "segments_skipped": sorted(skipped),
            "any_segment_beats_global": bool(beating),
            "global_4h_better_than_24h": bool(
                isinstance(g4_x.get("brier_m1_cal"), (int, float))
                and isinstance(g24_x.get("brier_m1_cal"), (int, float))
                and g4_x["brier_m1_cal"] < g24_x["brier_m1_cal"]
            ),
            "global_4h_shadow_allowed": g4_x.get("shadow_allowed"),
            "crypto_4h_shadow_allowed": crypto_focus["4h"]["with_xasset"].get("shadow_allowed"),
            "crypto_24h_shadow_allowed": crypto_focus["24h"]["with_xasset"].get("shadow_allowed"),
            "crypto_4h_xasset_helps": focus_deltas["4h"]["xasset_helps"],
            "crypto_24h_xasset_helps": focus_deltas["24h"]["xasset_helps"],
            "global_24h_xasset_helps": bool(
                isinstance(g24_x.get("brier_m1_cal"), (int, float))
                and isinstance(g24_no.get("brier_m1_cal"), (int, float))
                and g24_x["brier_m1_cal"] < g24_no["brier_m1_cal"]
            ),
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "out": str(out),
                "xasset_coverage": payload["xasset_coverage"],
                "global": payload["global"],
                "crypto_focus": payload["crypto_focus"],
                "crypto_focus_delta": payload["crypto_focus_delta"],
                "global_xasset_delta": payload["global_xasset_delta"],
                "conclusion": payload["conclusion"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if g4_x.get("trained") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
