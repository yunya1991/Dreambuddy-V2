"""周期预测统计核心：纯函数，无 IO、无 DB、无网络。

全部口径见 62-周期理论研究/SPEC-63-周期预测与配置-v0.1.md §三。
硬约束：
- KM 只吃已结束段；未结束段只能作查询点 e（防止用「自己还没结束」估自己）。
- 不外推：e 超出支撑区间返回 None + beyond_support，禁止线性延拓。
"""

from __future__ import annotations

import math

QUADRANT_SEQUENCE = ("active_restock", "passive_restock", "passive_destock", "active_destock")


def km_fit(durations: list[int], censored: list[bool] | None = None) -> dict:
    """Kaplan-Meier。durations 单位=月；censored=True 表示右删失（观测期内未结束）。"""
    if not durations:
        return {"times": [], "surv": [], "n_at_risk": [], "n_events": 0}
    n = len(durations)
    if censored is None:
        censored = [False] * n
    if len(censored) != n:
        raise ValueError("durations 与 censored 长度不一致")
    order = sorted(range(n), key=lambda i: (durations[i], censored[i]))
    times: list[int] = []
    surv: list[float] = []
    at_risk: list[int] = []
    s = 1.0
    i = 0
    events = 0
    while i < n:
        t = durations[order[i]]
        group = [order[k] for k in range(i, n) if durations[order[k]] == t]
        risk = n - i
        d = sum(1 for k in group if not censored[k])
        if d > 0:
            s *= 1.0 - d / risk
            events += d
        times.append(t)
        surv.append(s)
        at_risk.append(risk)
        i += len(group)
    return {"times": times, "surv": surv, "n_at_risk": at_risk, "n_events": events}


def _surv_at(km: dict, t: float) -> float | None:
    """S(t)：阶梯函数取值；t 小于最小时间返回 1.0，超出最大时间返回 None（不外推）。"""
    times = km["times"]
    surv = km["surv"]
    if not times:
        return None
    if t < times[0]:
        return 1.0
    if t > times[-1]:
        return None
    value = 1.0
    for ti, si in zip(times, surv, strict=False):
        if ti <= t:
            value = si
        else:
            break
    return value


def km_conditional(km: dict, e: int) -> dict | None:
    """S(t|e)=S(t)/S(e)，返回相对 e 的残差月数分位；e 超出支撑返回 None。"""
    times = km["times"]
    if not times:
        return None
    if e > times[-1]:
        return None
    se = _surv_at(km, e)
    if not se or se <= 0:
        return None
    grid = [e] + [t for t in times if t > e]
    if len(grid) < 2:
        return None
    cond = [(_surv_at(km, t) or 0.0) / se for t in grid]

    def quantile(event_pct: float) -> int | None:
        """event_pct = 事件时间的分位（0.05 表示最早 5% 结束）→ 找 S(t) ≤ 1−event_pct 的首个 t。"""
        level = 1.0 - event_pct
        for t, s in zip(grid, cond, strict=False):
            if s <= level:
                return int(t - e)
        return None

    return {
        "p05": quantile(0.05),
        "p25": quantile(0.25),
        "p50": quantile(0.50),
        "p75": quantile(0.75),
        "p95": quantile(0.95),
        "support_max_months": int(times[-1]),
    }


def p_turn_by_quarter(km: dict, e: int, n_quarters: int = 12) -> list[dict]:
    """p_turn(q)=S(e_q−1|e)−S(e_q|e)；cum 单调不减。"""
    se = _surv_at(km, e)
    if not se or se <= 0:
        return []
    rows: list[dict] = []
    cum = 0.0
    prev = 1.0
    for q in range(n_quarters):
        end = e + 3 * (q + 1)
        s_end = _surv_at(km, end)
        cur = (s_end / se) if s_end is not None else 0.0
        p = max(0.0, prev - cur)
        cum = min(1.0, cum + p)
        rows.append({"q": q, "p_turn": round(p, 4), "cum_p_turn": round(cum, 4)})
        prev = cur
    return rows


def p_turn_in_12m(km: dict, e: int) -> float | None:
    se = _surv_at(km, e)
    s12 = _surv_at(km, e + 12)
    if not se or se <= 0 or s12 is None:
        return None
    return round(max(0.0, 1.0 - s12 / se), 4)


def beta_posterior(k: int, n: int) -> dict:
    """Beta(1+k, 1+n−k) 后验均值。n<15 时措辞守卫切到「案例占比」。"""
    if n <= 0:
        return {"share": None, "n": 0, "wording_guard": "insufficient"}
    a, b = 1 + k, 1 + n - k
    return {
        "share": round(a / (a + b), 4),
        "n": n,
        "k": k,
        "wording_guard": "share" if n < 15 else "probability",
        "interpretation": (
            f"案例占比（n={n}），基于 {n} 个不重叠 episode，非频率派概率"
            if n < 15
            else f"后验占比（n={n}）"
        ),
    }


def benjamini_hochberg(pvals: list[float], q: float = 0.10) -> list[float]:
    """BH 校正，返回与输入同序的 q 值。"""
    m = len(pvals)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: pvals[i])
    adjusted = [0.0] * m
    prev = 1.0
    for rank in range(m - 1, -1, -1):
        idx = order[rank]
        val = min(prev, pvals[idx] * m / (rank + 1))
        adjusted[idx] = round(min(1.0, val), 6)
        prev = val
    return adjusted


def transition_matrix(
    paths: list[list[str]], states: list[str] | None = None, alpha: float = 0.5
) -> dict:
    """拉普拉斯平滑转移矩阵；同时报 off_sequence_rate（非固定循环跳相占比）。"""
    states = list(states or QUADRANT_SEQUENCE)
    idx = {s: i for i, s in enumerate(states)}
    k = len(states)
    counts = [[0.0] * k for _ in range(k)]
    total = 0
    off = 0
    for path in paths:
        for a, b in zip(path, path[1:], strict=False):
            if a not in idx or b not in idx or a == b:
                continue
            counts[idx[a]][idx[b]] += 1
            total += 1
            if states[(idx[a] + 1) % k] != b:
                off += 1
    matrix = []
    for i in range(k):
        row = [counts[i][j] + alpha for j in range(k)]
        if states[i] in idx:
            row[idx[states[i]]] = 0.0
        s = sum(row)
        matrix.append([round(v / s, 4) for v in row])
    return {
        "states": states,
        "matrix": matrix,
        "n_transitions": total,
        "off_sequence_rate": round(off / total, 4) if total else None,
        "alpha": alpha,
    }


def weighted_quantile(
    values: list[float], weights: list[float], qs: tuple[float, ...]
) -> list[float]:
    """加权经验分位（不用插值，避免小样本伪造精度）。"""
    if not values:
        return [math.nan for _ in qs]
    pairs = sorted(zip(values, weights, strict=False))
    total = sum(w for _, w in pairs)
    if total <= 0:
        return [pairs[len(pairs) // 2][0] for _ in qs]
    out: list[float] = []
    acc = 0.0
    for target in qs:
        acc = 0.0
        picked = pairs[-1][0]
        for v, w in pairs:
            acc += w
            if acc / total >= target:
                picked = v
                break
        out.append(picked)
    return out


def effective_n(weights: list[float]) -> float:
    """Kish 有效样本量 n_eff=(Σw)²/Σw²（本项目工程闸门，非 AnEn 惯例）。"""
    s = sum(weights)
    s2 = sum(w * w for w in weights)
    if s2 <= 0:
        return 0.0
    return round(s * s / s2, 2)
