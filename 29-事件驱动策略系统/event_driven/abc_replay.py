"""abc_replay — 90 天宏观事件 A/B/C 对照回放框架（SPEC-29 §5.6 准入 / §9 P1-7）。

样本单位：事件 × 资产类别，一行一个 JSON：
    {"event_id": "...", "asset_class": "crypto_l1l2",
     "matrix_score": 0.6,                     # A：矩阵先验（可负）
     "stat": {"score": 0.5, "usable": true},  # 来自 stat_baseline
     "llm": {"signed": 0.4, "abstain": false},# 可空；空 = LLM 未参与
     "forward_return": 0.012,                 # 4h/24h 前瞻收益（已按 as_of 截断）
     "close_cost": 0.0}                       # 单次平仓费用（手续费+滑点）

三组对照：
    A = 矩阵先验
    B = 矩阵 + 统计基线（LLM 不参与）
    C = B + LLM 三方融合

准入（SPEC §5.6）：C 相对 B 的 Brier 改善 ≥5% 且误平成本不升 → LLM 才允许参与 live；
否则 LLM 仅保留解释与审计角色。样本不足时直接返回 ``llm_live_allowed=False``。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from .direction_fusion import fuse

__all__ = [
    "DEFAULT_THRESHOLD",
    "DEFAULT_MIN_N",
    "MIN_LLM_GAIN",
    "evaluate_samples",
    "load_samples",
    "run_replay",
    "variant_scores",
]

DEFAULT_THRESHOLD = 0.55
DEFAULT_MIN_N = 30
MIN_LLM_GAIN = 0.05

# G-09：分层（可计算代理 §6）；缺失因子=1.0，只调强度不改方向。
FACTOR_FLOOR = 0.6
POSITIONING_HIGH = 0.80
POSITIONING_FACTOR = 0.6
REGIME_FACTORS: dict[str, float] = {
    "risk_off": 0.85,
    "crisis": 0.65,
    "overheat": 0.95,
    "stagflation": 0.90,
}


def load_samples(path: str | Path) -> list[dict]:
    """读取 JSONL 样本；空行跳过，坏行跳过并保留可解析样本。"""
    rows: list[dict] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                payload = json.loads(text)
            except ValueError:
                continue
            if isinstance(payload, Mapping):
                rows.append(dict(payload))
    return rows


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _matrix_score(sample: Mapping[str, Any]) -> float:
    value = sample.get("matrix_score")
    if value is None and isinstance(sample.get("matrix"), Mapping):
        value = sample["matrix"].get("score")
    return _to_float(value)


def _stat_score(sample: Mapping[str, Any]) -> dict:
    stat = sample.get("stat")
    if not isinstance(stat, Mapping):
        return {"score": 0.0, "usable": False, "degraded": True}
    return {
        "score": _to_float(stat.get("score")),
        "usable": bool(stat.get("usable")),
        "degraded": bool(stat.get("degraded")),
    }


def _llm_result(sample: Mapping[str, Any], asset_class: str) -> dict:
    item = sample.get("llm")
    if not isinstance(item, Mapping) or bool(item.get("abstain")):
        return {"used": False, "per_class": {}}
    return {
        "used": True,
        "per_class": {
            asset_class: {
                "asset_class": asset_class,
                "signed": _to_float(item.get("signed")),
                "abstain": False,
            }
        },
    }


def _variant_scores(
    samples: Iterable[Mapping[str, Any]],
) -> tuple[list[float], list[float], list[float]]:
    """保留 A/B/C 三元组（向后兼容）。"""
    scores = variant_scores(samples)
    return scores["a"], scores["b"], scores["c"]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _unit_factor(value: Any) -> float:
    """[0,1] 因子 → 强度乘数；缺失/非法 = 1.0（不臆造、不放大）。"""
    if value is None or value == "":
        return 1.0
    try:
        number = _clamp(float(value), 0.0, 1.0)
    except (TypeError, ValueError):
        return 1.0
    return FACTOR_FLOOR + (1.0 - FACTOR_FLOOR) * number


def _positioning_regime_factor(sample: Mapping[str, Any]) -> float:
    factor = 1.0
    crowd = sample.get("positioning")
    if crowd is not None and crowd != "":
        try:
            if _clamp(float(crowd), 0.0, 1.0) > POSITIONING_HIGH:
                factor *= POSITIONING_FACTOR
        except (TypeError, ValueError):
            pass
    regime = str(sample.get("regime") or "").strip().lower()
    factor *= REGIME_FACTORS.get(regime, 1.0)
    return _clamp(factor, 0.4, 1.0)


def variant_scores(samples: Iterable[Mapping[str, Any]]) -> dict[str, list[float]]:
    """A–F 六组分数；D/E/F 在 B 上依次乘 credibility/capacity/positioning+regime。"""
    rows = [sample for sample in samples if isinstance(sample, Mapping)]
    out: dict[str, list[float]] = {key: [] for key in ("a", "b", "c", "d", "e", "f")}
    for sample in rows:
        asset_class = str(sample.get("asset_class") or "unknown")
        matrix = _matrix_score(sample)
        stat = _stat_score(sample)
        a = fuse({asset_class: matrix}, {}, None)[asset_class]["score"]
        b = fuse({asset_class: matrix}, {asset_class: stat}, None)[asset_class]["score"]
        c = fuse(
            {asset_class: matrix},
            {asset_class: stat},
            _llm_result(sample, asset_class),
        )[
            asset_class
        ]["score"]
        d = _clamp(b * _unit_factor(sample.get("credibility")), -1.0, 1.0)
        e = _clamp(d * _unit_factor(sample.get("capacity")), -1.0, 1.0)
        f = _clamp(e * _positioning_regime_factor(sample), -1.0, 1.0)
        out["a"].append(a)
        out["b"].append(b)
        out["c"].append(c)
        out["d"].append(d)
        out["e"].append(e)
        out["f"].append(f)
    return out


def _metrics(scores: list[float], samples: list[Mapping[str, Any]], threshold: float) -> dict:
    if not scores:
        return {
            "n": 0,
            "brier": 0.0,
            "hit_rate": 0.0,
            "triggered": 0,
            "wrong_close_cost": 0.0,
        }
    brier = 0.0
    hits = 0
    decided = 0
    triggered = 0
    wrong_cost = 0.0
    for score, sample in zip(scores, samples, strict=False):
        forward = _to_float(sample.get("forward_return"))
        outcome = 1.0 if forward > 0 else 0.0
        probability = (score + 1.0) / 2.0
        brier += (probability - outcome) ** 2
        if abs(score) < threshold:
            continue
        triggered += 1
        if score == 0:
            continue
        decided += 1
        correct = (score > 0) == (forward > 0)
        if correct:
            hits += 1
        else:
            wrong_cost += abs(forward) + max(0.0, _to_float(sample.get("close_cost")))
    return {
        "n": len(scores),
        "brier": round(brier / len(scores), 6),
        "hit_rate": round(hits / decided, 6) if decided else 0.0,
        "triggered": triggered,
        "wrong_close_cost": round(wrong_cost, 8),
    }


def evaluate_samples(
    samples: Iterable[Mapping[str, Any]],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    min_n: int = DEFAULT_MIN_N,
    min_llm_gain: float = MIN_LLM_GAIN,
) -> dict:
    """计算 A–F 指标与 LLM 准入结论（C 准入口径不变）。"""
    rows = [sample for sample in samples if isinstance(sample, Mapping)]
    scores = variant_scores(rows)
    a = _metrics(scores["a"], rows, threshold)
    b = _metrics(scores["b"], rows, threshold)
    c = _metrics(scores["c"], rows, threshold)
    d = _metrics(scores["d"], rows, threshold)
    e = _metrics(scores["e"], rows, threshold)
    f = _metrics(scores["f"], rows, threshold)

    # F 按 regime 分层（缺失标 unknown）
    buckets: dict[str, list[int]] = {}
    for index, sample in enumerate(rows):
        label = str(sample.get("regime") or "unknown").strip().lower() or "unknown"
        buckets.setdefault(label, []).append(index)
    f_by_regime = {
        label: _metrics([scores["f"][i] for i in indexes], [rows[i] for i in indexes], threshold)
        for label, indexes in buckets.items()
    }

    reasons: list[str] = []
    if len(rows) < int(min_n):
        reasons.append(f"insufficient_samples:{len(rows)}<{min_n}")
        gain = None
    else:
        gain = (b["brier"] - c["brier"]) / b["brier"] if b["brier"] > 0 else 0.0
        if gain < min_llm_gain:
            reasons.append(f"brier_gain_below:{gain:.4f}<{min_llm_gain}")
        if c["wrong_close_cost"] > b["wrong_close_cost"]:
            reasons.append(
                f"wrong_close_cost_worse:{c['wrong_close_cost']}>{b['wrong_close_cost']}"
            )

    return {
        "samples": len(rows),
        "threshold": threshold,
        "a": a,
        "b": b,
        "c": c,
        "d": d,
        "e": e,
        "f": f,
        "f_by_regime": f_by_regime,
        "brier_gain_c_vs_b": None if gain is None else round(gain, 6),
        "llm_live_allowed": len(reasons) == 0,
        "reasons": reasons,
    }


def run_replay(
    samples_path: str | Path,
    *,
    threshold: float = DEFAULT_THRESHOLD,
    min_n: int = DEFAULT_MIN_N,
    min_llm_gain: float = MIN_LLM_GAIN,
) -> dict:
    """读取样本文件并返回回放结论。"""
    return evaluate_samples(
        load_samples(samples_path),
        threshold=threshold,
        min_n=min_n,
        min_llm_gain=min_llm_gain,
    )
