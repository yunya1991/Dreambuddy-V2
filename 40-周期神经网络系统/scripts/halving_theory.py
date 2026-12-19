#!/usr/bin/env python3
"""BTC 四年减半理论曲线（40 唯一计算源）。

定位（62 SPEC §五 + SPEC-62-减半宏观迁移-40域-v0.1.md）：
  - 4y 是纯时间锚理论曲线（减半日 + PCHIP 锚点 + 里程碑），不依赖 K 线、不做在线学习；
  - 输出只有形态 level 与时间位置，**不含价格、目标位、方向量**（direction 恒为 null）；
  - 62 只定口径（theory_contract.cycles.halving），40 计算并落 theory_cycle.json.halving；
  - 参数全部外置到 config/halving_params.json，代码不硬编码锚点数值。

用法：
    from halving_theory import cycle4y_theory
    block = cycle4y_theory(today="2026-12-19")
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "halving_theory.v1"

BASE = Path(__file__).resolve().parent.parent
DEFAULT_PARAMS = BASE / "config" / "halving_params.json"


def load_params(path=None) -> dict:
    with open(path or DEFAULT_PARAMS, encoding="utf-8") as f:
        return json.load(f)


def _add_days(date_str: str, n: int) -> str:
    try:
        d = datetime.strptime(date_str[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        d = datetime.now(timezone.utc).date()
    return (d + timedelta(days=n)).strftime("%Y-%m-%d")


def _days_between(a_str: str, b_str: str) -> int:
    try:
        a = datetime.strptime(a_str[:10], "%Y-%m-%d").date()
        b = datetime.strptime(b_str[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return 0
    return (b - a).days


def _resolve_today(today) -> str:
    if today:
        try:
            return datetime.strptime(str(today)[:10], "%Y-%m-%d").date().strftime("%Y-%m-%d")
        except ValueError:
            pass
    return datetime.now(timezone.utc).date().strftime("%Y-%m-%d")


def _pchip_of(param_ranges: list):
    """锚点均值 → PCHIP 插值函数（x 严格递增，重复值微扰）。"""
    from scipy.interpolate import PchipInterpolator

    ts = [float(r["t_rel_mean"]) for r in param_ranges]
    ls = [float(r["level_mean"]) for r in param_ranges]
    order = sorted(range(len(ts)), key=lambda i: ts[i])
    anchor_ts = [ts[i] for i in order]
    anchor_ls = [ls[i] for i in order]
    for i in range(1, len(anchor_ts)):
        if anchor_ts[i] <= anchor_ts[i - 1]:
            anchor_ts[i] = anchor_ts[i - 1] + 0.01
    pchip = PchipInterpolator(anchor_ts, anchor_ls)

    def _level_at(t_rel_i: float) -> float:
        return float(max(-4.0, min(4.0, float(pchip(t_rel_i)))))

    return _level_at


def level_at(t_rel_i: float, params: dict | None = None) -> float:
    """按锚点插值得到任意 t_rel 的形态 level（[-4, 4] 截断）。"""
    p = params or load_params()
    return _pchip_of(p["param_ranges"])(t_rel_i)


def stage_of_level(level: float, stages: list) -> str:
    """7 段形态名：按下界升序取最后一个 level >= lo 的段。"""
    name = stages[0][1] if stages else "未知"
    for lo, label in stages:
        if level >= float(lo):
            name = label
    return name


def cycle4y_theory(today=None, samples: int | None = None, params: dict | None = None) -> dict:
    """生成 4y 理论曲线 + 当前定位。

    today: YYYY-MM-DD（缺省 UTC 今天）
    samples: 等距采样点数（缺省取 params.series_samples）
    返回块见 SPEC §三；任何字段都不含价格/收益/方向。
    """
    p = params or load_params()
    anchor = p["anchor"]
    halving_date = anchor["halving_date"]
    total_days = int(anchor["total_days"])
    n_samples = int(samples if samples is not None else p.get("series_samples", 365))

    today_s = _resolve_today(today)
    t_rel = _days_between(halving_date, today_s)
    t_rel_mod = ((t_rel % total_days) + total_days) % total_days
    progress = t_rel_mod / total_days

    _level_at = _pchip_of(p["param_ranges"])

    if n_samples > 1:
        step = total_days / float(n_samples - 1)
        grid = [i * step for i in range(n_samples)]
    else:
        grid = [float(t_rel_mod)]
    # level 在未取整的等距网格上求值（与 11 旧实现逐点一致），t_rel 仅作展示取整
    levels = [round(_level_at(t), 4) for t in grid]
    sample_ts = [int(round(t)) for t in grid]
    current_level = round(_level_at(float(t_rel_mod)), 4)

    milestones = [
        {
            "t_rel": int(t_rel_m),
            "label": label_m,
            "date": _add_days(halving_date, int(t_rel_m)),
        }
        for t_rel_m, label_m, _lv in p["milestones"]
    ]

    return {
        "schema": SCHEMA,
        "method": "halving_aligned_pchip",
        "mode": "shadow_record_only",
        "counts_weight": False,
        "direction": None,
        "computed_by_40": True,
        "as_of": today_s,
        "total_days": total_days,
        "anchor": {
            "halving_date": halving_date,
            "historical_cycles": p["historical_cycles"],
            "method": anchor["method"],
        },
        "milestones": milestones,
        "param_ranges": p["param_ranges"],
        "t_rel_current": int(t_rel_mod),
        "progress": round(progress, 4),
        "current_level": current_level,
        "current_stage_name": stage_of_level(current_level, p["regime_stages"]),
        "series": {"t_rel": sample_ts, "level": levels},
        "degraded": None,
        "note": "仅背景/影子用途，不计权；不含价格目标与方向票（62 契约 cycles.halving）",
    }


if __name__ == "__main__":  # pragma: no cover
    print(json.dumps(cycle4y_theory(), ensure_ascii=False, indent=2))
