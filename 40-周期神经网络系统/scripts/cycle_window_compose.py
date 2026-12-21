#!/usr/bin/env python3
"""compose_window.v1：转折窗口组装的唯一实现（SPEC-62-周期实时引擎 §3.4）。

定位：
  - 输入全部为「自 anchor（= phase_since）起的总月数」，无量纲混淆、无日历字段；
  - `cycle_forecast.py` 与本引擎回测**必须** import 本模块，禁止任何平行实现（S-AC16）；
  - 转日历（anchor + w）只在这里提供 `add_months`，日期出口仍归 cycle_forecast.windows。

口径（硬约束）：
  - 单调：elapsed <= w25 <= w50 <= w75；
  - guard_ok 四条件任一为假 → guard_ok=False 且 w25=w50=w75=elapsed（不允许宽区间掩盖矛盾）；
  - 拐点不可能发生在已过去的时间里（w25 至少为 elapsed）。
"""

from __future__ import annotations

from numbers import Real

FORMULA_VERSION = "compose_window.v1"


def add_months(anchor: str, months: int) -> str:
    """'YYYY-MM' + 月数 → 'YYYY-MM'（只做整数月算术，不做日期/时区推断）。"""
    if len(anchor) != 7 or anchor[4] != "-":
        raise ValueError(f"anchor 必须为 YYYY-MM：{anchor!r}")
    year = int(anchor[:4])
    month = int(anchor[5:7])
    if not 1 <= month <= 12:
        raise ValueError(f"anchor 月份非法：{anchor!r}")
    total = year * 12 + (month - 1) + int(months)
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _num(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Real):
        return float(value)
    return None


def compose_window(
    anchor: str,
    elapsed_months: int,
    dist_raw: dict,
    residual: dict,
) -> dict:
    """按 compose_window.v1 组装 turn_window（只产原料，不含 from/to）。

    dist_raw: {"p25": x, "p50": y, "p75": z}     历史典型区间（自 anchor 总月数）
    residual: {"lo": a, "point": b, "hi": c}     残余相位（自 anchor 总月数，调用方已加 elapsed）
    """
    elapsed = _num(elapsed_months)
    p25, p50, p75 = (_num(dist_raw.get(k)) for k in ("p25", "p50", "p75"))
    lo, point, hi = (_num(residual.get(k)) for k in ("lo", "point", "hi"))

    values = (elapsed, p25, p50, p75, lo, point, hi)
    if any(v is None for v in values):
        return _flat(anchor, elapsed_months)

    t2_lo = elapsed + lo
    t2_hi = elapsed + hi
    w25 = max(p25, t2_lo, elapsed)
    w50 = max((p50 + (elapsed + point)) / 2.0, w25)
    w75 = max(p75, t2_hi, w50)

    ordered = (
        p25 <= p50 <= p75 and lo <= point <= hi and t2_lo <= t2_hi and elapsed <= w25 <= w50 <= w75
    )
    if not ordered:
        return _flat(anchor, elapsed_months)

    return {
        "anchor": anchor,
        "elapsed_months": int(elapsed_months),
        "dist_raw": {
            "p25": _tidy(p25),
            "p50": _tidy(p50),
            "p75": _tidy(p75),
        },
        "residual": {
            "point": _tidy(point),
            "lo": _tidy(lo),
            "hi": _tidy(hi),
        },
        "composed": {"w25": _tidy(w25), "w50": _tidy(w50), "w75": _tidy(w75)},
        "formula_version": FORMULA_VERSION,
        "guard_ok": True,
        "note": "全部为自 anchor 起的总月数；日历换算由 cycle_forecast 完成",
    }


def _flat(anchor: str, elapsed_months: int) -> dict:
    """输入自相矛盾或缺失 → 退化为「持平时长」，由调用方补 window_inconsistent。"""
    elapsed = int(elapsed_months)
    return {
        "anchor": anchor,
        "elapsed_months": elapsed,
        "dist_raw": {"p25": None, "p50": None, "p75": None},
        "residual": {"point": None, "lo": None, "hi": None},
        "composed": {"w25": elapsed, "w50": elapsed, "w75": elapsed},
        "formula_version": FORMULA_VERSION,
        "guard_ok": False,
        "note": "输入不一致或缺失，窗口退化为持平时长；日历换算由 cycle_forecast 完成",
    }


def _tidy(value: float):
    return int(value) if float(value).is_integer() else round(value, 6)
