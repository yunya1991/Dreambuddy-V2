"""r3_state_gate — R3 形态 v2：条件校准 + 分档阈值（**纯函数，无 IO 副作用**）。

背景（SPEC §7.1 / §7.2）：1400d 上「给 R3 分类头加 `support_*` 特征」零增量，根因是
support 与 R1 特征同源。故 v2 不再加特征、不再重训 R3 头，改为把 R1 的概率**条件化**：

    ① ``composite_support = mean(available dims 的 support)``；全不可用 → ``state="unknown"``；
    ② ``state ∈ {low, mid, high}`` 由 **train+valid 段**的三分位切点（q33/q67）决定，
       **test 绝不参与**（``build_states`` 只读 ``fit_mask=True`` 的位置）；
    ③ 每档用 **valid 段**（该档样本）拟合 platt，把 R1 概率 ``p_mag`` 映射为 ``p_state``；
       valid 行数 < ``MIN_STATE_VALID_ROWS``（150）→ 回退 global platt 并标 degraded；
    ④ 分档阈值 ``tau_s`` 沿用 R1 规则：该档 valid 上「最小的 τ 使
       ``precision(|ret|>p70) ≥ 0.60``」；达不到取最大 F1 的 τ 并标 degraded；
    ⑤ 基线 = R1 单阈值门控（global τ / 逐窗 τ 各一版），同一批 test 行、同一 platt 概率；
    ⑥ 判据见 ``DESIGN`` / ``evaluate_vs_baseline``。

硬边界：本模块只做数学，不读文件、不训练模型、不写盘；IO 在 ``scripts/r3_state_gate.py``。
指标口径复用 ``m1_model._fit_calibrator``（与 R1 同一个 platt 实现）与
``three_ring._bss`` / ``r1_gate.gate_metrics``（脚本层调用），不新增第二套定义。
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

# 与 R1 同一个 platt 实现（C=1.0 / max_iter=1000 的 1 维逻辑回归）。
from .m1_model import _fit_calibrator  # noqa: PLC2701 — SPEC §8：不新增第二套校准器

__all__ = [
    "DESIGN",
    "MIN_STATE_VALID_ROWS",
    "PRECISION_MIN",
    "STATES",
    "STATE_HIGH",
    "STATE_LOW",
    "STATE_MID",
    "STATE_UNKNOWN",
    "apply_state_calibration",
    "build_states",
    "composite_support",
    "evaluate_vs_baseline",
    "fit_state_calibrators",
    "select_state_thresholds",
    "state_gate_metrics",
]

STATE_LOW = "low"
STATE_MID = "mid"
STATE_HIGH = "high"
STATE_UNKNOWN = "unknown"
STATES: tuple[str, str, str] = (STATE_LOW, STATE_MID, STATE_HIGH)

MIN_STATE_VALID_ROWS = 150
PRECISION_MIN = 0.60

# 预注册判据的默认阈值（与 SPEC §7.2 设计 6 逐字对应；单位 = 百分点 pp）。
PRECISION_TARGET = 0.60
PRECISION_WINDOWS_MIN = 3
PRECISION_GAIN_PP = 2.0
BSS_GAIN_PP = 1.0
BSS_DROP_TOL_PP = 2.0
COVERAGE_DROP_TOL_PP = 5.0
WINDOWS_REQUIRED = 4

_Z_CLAMP = 30.0

DESIGN: dict[str, Any] = {
    "version": "v2",
    "why": (
        "§7.1 已证明「加特征」形态零增量（support 与 R1 特征同源）；v2 不再加特征、不重训 "
        "R3 头，改为把 R1 概率条件化：support 分档 → 档内重校准 → 每档单独定阈值。"
    ),
    "items": [
        "composite_support = mean(available dims 的 support)，仅用 available=true 的维度；"
        '全不可用 → state="unknown"（归入 global 校准，不单独分档）',
        "state 由 train+valid 段的 composite_support 三分位切点（q33/q67）决定，"
        "state ∈ {low, mid, high}；切点只在 train+valid 上算，test 绝不参与",
        "每个 state 上：用 valid 段（该 state 内的样本）拟合 platt 把 p_mag（R1 原概率，"
        "不动模型）映射为 p_state；valid 行数 <150 的 state 回退到 global platt 并标 degraded",
        "分档阈值 tau_s：沿用 R1 规则「该 state valid 上最小的 τ 使 precision(|ret|>p70) ≥ 0.60；"
        "达不到取 valid 最大 F1 的 τ，标 degraded」",
        "对照基线 = R1 单阈值门控（global τ 0.4559 与逐窗 τ 各一版），同一批 test 行、同一 platt 概率",
        "预注册成功判据：满足其一才算 v2 有效——(a) precision_high 4 窗中 ≥3 窗 ≥0.60 且均值较基线"
        "提升 ≥2pp；(b) BSS 均值提升 ≥1pp 且 4 窗无单窗下降 >2pp；且两者都要求 coverage_high "
        "相对基线下降 ≤5pp。未达标即判否决，不许放宽",
    ],
    "preregistered": {
        "P1_baseline": (
            "逐项取两版基线中更强的一版：bss / precision_high 取 max；coverage_high 也取 max "
            "作覆盖率参照（最严），不挑软柿子"
        ),
        "P2_coverage_per_window": (
            "4 窗每窗都要满足 coverage_high(v2) − coverage_high(base) ≥ −5pp；"
            "任一窗跌破则 (a)/(b) 均不成立"
        ),
        "P3_units": "「pp」= 百分点；比较式一律 (v2 − base) × 100；bss 本身是比例（0.1952 = 19.52%）",
        "P4_state_rule": (
            "composite < q33 → low；q33 ≤ composite < q67 → mid；composite ≥ q67 → high；"
            "composite is None → unknown（用 global 校准与 global τ，不单独分档）；"
            "切点用线性插值分位（确定性，不引 numpy）"
        ),
        "P5_p_state": (
            "p_mag = R1 现有 platt 输出；p_state = 档内 platt 对 p_mag 的二次映射；"
            "v2 的 BSS 用 p_state 算，基线 BSS 用 p_mag 算，两者同一批 test 行"
        ),
        "P6_hard_fail": "windows < 4、任一窗训练失败、任一窗关键指标为 None → 直接 fail",
        "P7_verdict": "verdict = (a ∨ b) ∧ coverage；hit 记录命中哪条；两条都没命中即 fail",
    },
}


# ---------------------------------------------------------------- ① composite


def composite_support(dims: Mapping[str, float | None]) -> float | None:
    """``composite_support = mean(available dims)``；全维不可用 → ``None``。

    ``dims`` 的 ``None`` 值表示该维 ``available=false``（**不是**中性 0.5）：按 SPEC §3.2，
    不可用维度不参与均值，也绝不拿 0.5 顶替。
    """
    values = [float(value) for value in dims.values() if value is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 6)


# ---------------------------------------------------------------- ② 分档


def _quantile(ordered: Sequence[float], quantile: float) -> float:
    """线性插值分位（``ordered`` 必须已升序）；单点/边界确定性，不依赖 numpy。"""
    total = len(ordered)
    if not total:
        raise ValueError("empty_values")
    if total == 1:
        return float(ordered[0])
    position = (total - 1) * float(quantile)
    low = int(math.floor(position))
    high = min(total - 1, low + 1)
    frac = position - low
    return float(ordered[low]) * (1.0 - frac) + float(ordered[high]) * frac


def _state_of(value: float | None, q33: float, q67: float) -> str:
    if value is None:
        return STATE_UNKNOWN
    if value < q33:
        return STATE_LOW
    if value < q67:
        return STATE_MID
    return STATE_HIGH


def build_states(
    composite: Sequence[float | None],
    fit_mask: Sequence[bool],
) -> dict[str, Any]:
    """三分位切点（**只用 fit_mask=True 的位置**）+ 逐位置 state。

    ``fit_mask`` 由调用方按「train+valid」给出；test 位置**必须**为 ``False``——本函数
    在算切点时物理上不读它们，故 ``state`` 的切点与 test 分布无关（单测锁定）。
    拟合样本 <3 或全部 ``None`` → 切点为 ``None``、所有位置 ``unknown`` 并标 degraded
    （不臆造切点）。
    """
    if len(composite) != len(fit_mask):
        raise ValueError("length_mismatch")
    fit_values = sorted(
        float(value)
        for value, flag in zip(composite, fit_mask, strict=False)
        if flag and value is not None
    )
    n_fit_unknown = sum(
        1 for value, flag in zip(composite, fit_mask, strict=False) if flag and value is None
    )
    degraded: list[str] = []
    if len(fit_values) < 3:
        degraded.append("insufficient_fit_values")
        state_of = [STATE_UNKNOWN] * len(composite)
        cutpoints: dict[str, float] | None = None
    else:
        q33 = _quantile(fit_values, 1.0 / 3.0)
        q67 = _quantile(fit_values, 2.0 / 3.0)
        cutpoints = {"q33": round(q33, 6), "q67": round(q67, 6)}
        state_of = [_state_of(value, q33, q67) for value in composite]

    counts = dict.fromkeys(STATES, 0)
    counts[STATE_UNKNOWN] = 0
    counts_fit = dict.fromkeys(STATES, 0)
    counts_fit[STATE_UNKNOWN] = 0
    for state, flag in zip(state_of, fit_mask, strict=False):
        counts[state] = counts.get(state, 0) + 1
        if flag:
            counts_fit[state] = counts_fit.get(state, 0) + 1
    return {
        "cutpoints": cutpoints,
        "n_fit_values": len(fit_values),
        "n_fit_unknown": n_fit_unknown,
        "n_unused": sum(1 for flag in fit_mask if not flag),
        "state_of": state_of,
        "counts": counts,
        "counts_fit": counts_fit,
        "degraded": degraded,
    }


# ---------------------------------------------------------------- ③ 档内 platt


def _fit_platt(probabilities: Sequence[float], labels: Sequence[int]) -> dict[str, Any]:
    """与 R1 同一个 platt（``m1_model._fit_calibrator(kind="platt")``）；单类 → 恒等。"""
    calibrator = _fit_calibrator(probabilities, labels, "platt")
    coef = getattr(calibrator, "coef", None)
    intercept = getattr(calibrator, "intercept", None)
    if coef is None or intercept is None:
        return {"kind": "identity", "coef": 1.0, "intercept": 0.0}
    return {"kind": "platt", "coef": round(float(coef), 8), "intercept": round(float(intercept), 8)}


def fit_state_calibrators(
    probabilities: Sequence[float],
    labels: Sequence[int],
    states: Sequence[str],
    *,
    min_rows: int = MIN_STATE_VALID_ROWS,
) -> dict[str, Any]:
    """在**valid 段**逐档拟合 platt；行数不足或单类 → 回退 global 并标 degraded。

    入参必须是 valid 段（调用方保证 test 不进这里）。``unknown`` 不单独拟合——四维全
    不可用的行直接走 ``global``（设计 1）。
    """
    if not (len(probabilities) == len(labels) == len(states)):
        raise ValueError("length_mismatch")
    scores = [float(value) for value in probabilities]
    targets = [1 if int(label) else 0 for label in labels]

    degraded: list[str] = []
    if len(set(targets)) < 2:
        global_params = {"kind": "identity", "coef": 1.0, "intercept": 0.0}
        degraded.append("global_single_class")
    else:
        global_params = _fit_platt(scores, targets)
    global_block = dict(global_params)
    global_block["valid_rows"] = len(scores)

    by_state: dict[str, dict[str, Any]] = {}
    fallback_states: list[str] = []
    for state in STATES:
        picked = [index for index, value in enumerate(states) if value == state]
        rows = len(picked)
        state_degraded: list[str] = []
        if rows < int(min_rows):
            params = dict(global_params)
            fallback = "global"
            state_degraded.append(f"valid_rows_lt_{int(min_rows)}")
        elif len({targets[index] for index in picked}) < 2:
            params = dict(global_params)
            fallback = "global"
            state_degraded.append("single_class")
        else:
            params = _fit_platt([scores[i] for i in picked], [targets[i] for i in picked])
            fallback = None
        if fallback:
            fallback_states.append(state)
            degraded.extend(f"{state}:{item}" for item in state_degraded)
        by_state[state] = {
            "valid_rows": rows,
            "platt": params,
            "fallback": fallback,
            "degraded": state_degraded,
        }
    return {
        "global": global_block,
        "states": by_state,
        "fallback_states": fallback_states,
        "unknown_uses": "global",
        "min_rows": int(min_rows),
        "degraded": degraded,
    }


def apply_state_calibration(
    probabilities: Sequence[float],
    states: Sequence[str],
    calibrators: Mapping[str, Any],
) -> list[float]:
    """按行 state 取对应 platt 把 ``p_mag`` 映射成 ``p_state``；``unknown`` → global。"""
    if len(probabilities) != len(states):
        raise ValueError("length_mismatch")
    global_params = calibrators.get("global") or {"coef": 1.0, "intercept": 0.0}
    state_params = calibrators.get("states") or {}
    out: list[float] = []
    for probability, state in zip(probabilities, states, strict=False):
        params = state_params.get(state) or global_params
        platt = params.get("platt") or params
        coef = float(platt.get("coef", 1.0))
        intercept = float(platt.get("intercept", 0.0))
        z = max(-_Z_CLAMP, min(_Z_CLAMP, coef * float(probability) + intercept))
        out.append(1.0 / (1.0 + math.exp(-z)))
    return out


# ---------------------------------------------------------------- ④ 阈值


def _pick_tau(
    probabilities: Sequence[float],
    labels: Sequence[int],
    *,
    precision_min: float,
) -> dict[str, Any]:
    """R1 规则原样复刻：候选 τ = 概率去重升序值，取最小 τ 使 ``precision(p≥τ) ≥ 0.60``；
    无解 → 取最大 F1 的 τ（并列取更小 τ）并标 ``precision_unmet``。

    与 ``scripts/r1_gate.py::select_taus`` 同口径（``tests/test_r3_state_gate.py`` 锁等价）。
    """
    pairs = sorted(
        (float(probability), 1 if int(label) else 0)
        for probability, label in zip(probabilities, labels, strict=False)
    )
    total = len(pairs)
    if not total:
        return {"tau": None, "n": 0, "degraded": ["empty_valid"]}
    total_pos = sum(label for _, label in pairs)
    prefix_pos = [0] * (total + 1)
    for index, (_, label) in enumerate(pairs):
        prefix_pos[index + 1] = prefix_pos[index] + label

    candidates: list[dict[str, float]] = []
    cursor = 0
    while cursor < total:
        value = pairs[cursor][0]
        end = cursor
        while end + 1 < total and pairs[end + 1][0] == value:
            end += 1
        ge_count = total - cursor
        ge_pos = total_pos - prefix_pos[cursor]
        precision = ge_pos / ge_count if ge_count else 0.0
        recall = ge_pos / total_pos if total_pos else 0.0
        f1 = 2.0 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
        candidates.append({"tau": value, "precision_high": precision, "f1_high": f1})
        cursor = end + 1

    degraded: list[str] = []
    chosen = next((item for item in candidates if item["precision_high"] >= precision_min), None)
    if chosen is None:
        chosen = max(candidates, key=lambda item: (item["f1_high"], -item["tau"]))
        degraded.append("tau_precision_unmet")
    return {"tau": round(float(chosen["tau"]), 6), "n": total, "degraded": degraded}


def select_state_thresholds(
    probabilities: Sequence[float],
    labels: Sequence[int],
    states: Sequence[str],
    *,
    fallback_states: Sequence[str] = (),
    precision_min: float = PRECISION_MIN,
) -> dict[str, Any]:
    """逐档在 **valid** 上选 τ；``fallback_states``（校准已回退 global）直接沿用 global τ。

    ``probabilities`` 必须是**已按档校准后的 valid 概率**（``p_state``）：档内阈值要对着
    该档自己的概率分布选，否则分档失去意义。
    """
    if not (len(probabilities) == len(labels) == len(states)):
        raise ValueError("length_mismatch")
    global_tau = _pick_tau(probabilities, labels, precision_min=precision_min)
    degraded: list[str] = list(global_tau["degraded"])
    by_state: dict[str, dict[str, Any]] = {}
    for state in STATES:
        picked = [index for index, value in enumerate(states) if value == state]
        block: dict[str, Any] = {"valid_rows": len(picked), "fallback": None, "degraded": []}
        if state in fallback_states:
            block["tau"] = global_tau["tau"]
            block["fallback"] = "global"
            block["degraded"] = ["calibrator_fallback_global"]
            degraded.append(f"{state}:calibrator_fallback_global")
        else:
            chosen = _pick_tau(
                [probabilities[i] for i in picked],
                [labels[i] for i in picked],
                precision_min=precision_min,
            )
            block["tau"] = chosen["tau"]
            block["degraded"] = list(chosen["degraded"])
            degraded.extend(f"{state}:{item}" for item in chosen["degraded"])
        by_state[state] = block
    return {
        "global": {"tau": global_tau["tau"], "valid_rows": global_tau["n"]},
        "by_state": by_state,
        "precision_min": float(precision_min),
        "degraded": degraded,
    }


def _tau_for(state: str, thresholds: Mapping[str, Any]) -> float | None:
    block = (thresholds.get("by_state") or {}).get(state)
    if block is not None and block.get("tau") is not None:
        return float(block["tau"])
    global_block = thresholds.get("global") or {}
    return None if global_block.get("tau") is None else float(global_block["tau"])


def state_gate_metrics(
    probabilities: Sequence[float],
    labels: Sequence[int],
    states: Sequence[str],
    thresholds: Mapping[str, Any],
) -> dict[str, Any]:
    """分档门控指标：``p_state ≥ tau(state)`` 记 ``high``，``unknown`` 用 global τ。

    返回整体（``coverage_high`` / ``precision_high`` / ``recall_high`` / ``coverage_rest`` /
    ``precision_rest`` / ``n``）与逐档明细（每档的覆核与被判 high 的比例），口径与 R1 的
    ``gate_metrics`` 一致，只是 τ 随档变化。
    """
    if not (len(probabilities) == len(labels) == len(states)):
        raise ValueError("length_mismatch")
    total = len(probabilities)
    if not total:
        return {
            "n": 0,
            "coverage_high": None,
            "precision_high": None,
            "recall_high": None,
            "coverage_rest": None,
            "precision_rest": None,
            "by_state": {},
        }
    high_hits = high_count = rest_hits = rest_count = positives = 0
    per_state: dict[str, dict[str, Any]] = {}
    for probability, label, state in zip(probabilities, labels, states, strict=False):
        tau = _tau_for(state, thresholds)
        positive = 1 if int(label) else 0
        positives += positive
        bucket = per_state.setdefault(
            state, {"n": 0, "high": 0, "high_hits": 0, "positives": 0, "tau": tau}
        )
        bucket["n"] += 1
        bucket["positives"] += positive
        if tau is not None and float(probability) >= tau:
            high_count += 1
            high_hits += positive
            bucket["high"] += 1
            bucket["high_hits"] += positive
        else:
            rest_count += 1
            rest_hits += 0 if positive else 1
    for bucket in per_state.values():
        bucket["coverage_high"] = round(bucket["high"] / bucket["n"], 6) if bucket["n"] else None
        bucket["precision_high"] = (
            round(bucket["high_hits"] / bucket["high"], 6) if bucket["high"] else None
        )
    return {
        "n": total,
        "coverage_high": round(high_count / total, 6),
        "precision_high": round(high_hits / high_count, 6) if high_count else None,
        "recall_high": round(high_hits / positives, 6) if positives else None,
        "coverage_rest": round(rest_count / total, 6),
        "precision_rest": round(rest_hits / rest_count, 6) if rest_count else None,
        "positives": positives,
        "by_state": per_state,
    }


# ---------------------------------------------------------------- ⑤⑥ 判据


def _stronger_baseline(
    baselines: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """逐项取两版基线中**更强**的一版（P1：bss/precision/coverage 都取 max → 最严）。"""
    names = list(baselines)
    if not names:
        return {"name": None, "bss": None, "precision_high": None, "coverage_high": None}

    def _best(key: str) -> tuple[str | None, float | None]:
        best_name: str | None = None
        best_value: float | None = None
        for name in names:
            value = baselines[name].get(key)
            if value is None:
                continue
            if best_value is None or float(value) > best_value:
                best_name, best_value = name, float(value)
        return best_name, best_value

    picked: dict[str, Any] = {}
    for key in ("bss", "precision_high", "coverage_high"):
        name, value = _best(key)
        picked[key] = value
        picked[f"{key}_from"] = name
    picked["name"] = picked.get("bss_from")
    return picked


def evaluate_vs_baseline(
    by_window: Sequence[Mapping[str, Any]],
    *,
    precision_target: float = PRECISION_TARGET,
    precision_windows_min: int = PRECISION_WINDOWS_MIN,
    precision_gain_pp: float = PRECISION_GAIN_PP,
    bss_gain_pp: float = BSS_GAIN_PP,
    bss_drop_tol_pp: float = BSS_DROP_TOL_PP,
    coverage_drop_tol_pp: float = COVERAGE_DROP_TOL_PP,
    windows_required: int = WINDOWS_REQUIRED,
) -> dict[str, Any]:
    """按 SPEC §7.2 设计 6 的预注册判据判定 ``pass`` / ``fail``（不放宽）。

    ``by_window`` 每项：``{"window": int, "v2": {bss, precision_high, coverage_high},
    "baselines": {name: {bss, precision_high, coverage_high}}}``；基线参照取两版中更强的
    一版（P1），覆盖率约束逐窗核（P2）。
    """
    rows: list[dict[str, Any]] = []
    reasons: list[str] = []
    for item in by_window:
        v2 = item.get("v2") or {}
        reference = _stronger_baseline(item.get("baselines") or {})
        rows.append(
            {
                "window": item.get("window"),
                "v2": v2,
                "reference": reference,
                "precision_gain_pp": _pp(v2.get("precision_high"), reference.get("precision_high")),
                "bss_gain_pp": _pp(v2.get("bss"), reference.get("bss")),
                "coverage_gain_pp": _pp(v2.get("coverage_high"), reference.get("coverage_high")),
            }
        )

    n_windows = len(rows)
    hard_fail = None
    if n_windows < int(windows_required):
        hard_fail = f"windows_lt_{int(windows_required)}"
    elif any(row["precision_gain_pp"] is None or row["bss_gain_pp"] is None for row in rows):
        hard_fail = "missing_metric"

    precision_values = [float(row["v2"].get("precision_high") or 0.0) for row in rows]
    windows_ge_target = sum(1 for value in precision_values if value >= precision_target)
    precision_gain_mean = _mean([row["precision_gain_pp"] for row in rows])
    bss_gain_mean = _mean([row["bss_gain_pp"] for row in rows])
    bss_gain_min = min(
        (row["bss_gain_pp"] for row in rows if row["bss_gain_pp"] is not None), default=None
    )
    coverage_gain_min = min(
        (row["coverage_gain_pp"] for row in rows if row["coverage_gain_pp"] is not None),
        default=None,
    )

    crit_a_pass = (
        windows_ge_target >= int(precision_windows_min)
        and precision_gain_mean is not None
        and precision_gain_mean >= float(precision_gain_pp)
    )
    crit_b_pass = (
        bss_gain_mean is not None
        and bss_gain_mean >= float(bss_gain_pp)
        and bss_gain_min is not None
        and bss_gain_min >= -float(bss_drop_tol_pp)
    )
    coverage_pass = coverage_gain_min is not None and coverage_gain_min >= -float(
        coverage_drop_tol_pp
    )

    hit: list[str] = []
    if crit_a_pass:
        hit.append("a")
    if crit_b_pass:
        hit.append("b")
    if hard_fail is not None:
        verdict = "fail"
        reasons.append(hard_fail)
        hit = []
    else:
        verdict = "pass" if (crit_a_pass or crit_b_pass) and coverage_pass else "fail"
        if not coverage_pass:
            reasons.append("coverage_drop_exceeds_tolerance")
        if not (crit_a_pass or crit_b_pass):
            reasons.append("neither_a_nor_b")

    return {
        "verdict": verdict,
        "hit": hit,
        "reasons": reasons,
        "n_windows": n_windows,
        "criteria": {
            "a": {
                "windows_precision_ge_target": windows_ge_target,
                "windows_required": int(precision_windows_min),
                "precision_target": float(precision_target),
                "precision_gain_mean_pp": precision_gain_mean,
                "precision_gain_required_pp": float(precision_gain_pp),
                "pass": crit_a_pass,
            },
            "b": {
                "bss_gain_mean_pp": bss_gain_mean,
                "bss_gain_required_pp": float(bss_gain_pp),
                "bss_gain_min_pp": bss_gain_min,
                "bss_drop_tolerance_pp": -float(bss_drop_tol_pp),
                "pass": crit_b_pass,
            },
            "coverage": {
                "coverage_gain_min_pp": coverage_gain_min,
                "coverage_drop_tolerance_pp": -float(coverage_drop_tol_pp),
                "pass": coverage_pass,
            },
        },
        "by_window": rows,
    }


def _pp(value: Any, reference: Any) -> float | None:
    """比例差 → 百分点（P3）；任一为 None → None（不臆造）。"""
    if value is None or reference is None:
        return None
    return round((float(value) - float(reference)) * 100.0, 4)


def _mean(values: Sequence[float | None]) -> float | None:
    picked = [float(value) for value in values if value is not None]
    if not picked:
        return None
    return round(sum(picked) / len(picked), 4)
