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
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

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


# ── 实际曲线 / 偏差 / 有界校准（Fed 预期管理口径） ─────────────────
#
# 参考美联储 SEP 点阵图与市场定价的关系（Chicago Fed 2026 / NY Fed SR1204）：
#   - 理论路径是"条件预测/参考点"，不是承诺；
#   - 市场只部分、渐进地向理论靠拢，偏差本身是信息；
#   - 因此保留预注册理论曲线不动，另列实际曲线、偏差曲线，
#     再用"有界部分调整"给出一条校准曲线（只平移相位/幅度，不外推、不给目标价）。


def load_daily_closes(dal_path, sub_category: str, metric_name: str) -> dict[str, float]:
    """只读 19 DAL mm_metrics → {"YYYY-MM-DD": close}（同一天多条取最后一条）。"""
    from pathlib import Path as _Path

    path = _Path(dal_path)
    if not path.exists():
        return {}
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute(
            "SELECT timestamp, metric_value FROM mm_metrics "
            "WHERE sub_category = ? AND metric_name = ? ORDER BY timestamp ASC",
            (sub_category, metric_name),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    out: dict[str, float] = {}
    for ts, value in rows:
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if value <= 0:
            continue
        try:
            day = datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")
        except (TypeError, ValueError, OSError):
            continue
        out[day] = value
    return out


def _minmax(values: list[float]) -> list[float]:
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    return [(v - lo) / span for v in values]


def market_alignment(theory: dict, closes: dict[str, float], params: dict | None = None) -> dict:
    """理论 vs 实际（窗口内 min-max 形态对齐）+ 偏差 + 有界校准。

    theory: cycle4y_theory() 的产物（需要 anchor.halving_date / total_days）
    closes: {"YYYY-MM-DD": close}
    返回 {actual, deviation, calibration}；数据不足时 actual.degraded 说明原因，
    理论曲线不受影响（fail-open）。
    """
    p = params or load_params()
    cfg = p.get("market") or {}
    cal = cfg.get("calibration") or {}
    halving_date = theory["anchor"]["halving_date"]
    min_days = int(cfg.get("min_days", 120))

    uniq: dict[int, tuple[str, float]] = {}
    for day, close in closes.items():
        if day < halving_date or not close or float(close) <= 0:
            continue
        t_rel = _days_between(halving_date, day)
        if t_rel < 0:
            continue
        uniq[t_rel] = (day, float(close))
    if len(uniq) < min_days:
        return {
            "actual": {"degraded": "insufficient_price_history", "n_days": len(uniq)},
            "deviation": None,
            "calibration": None,
        }

    ts = sorted(uniq)
    dates = [uniq[t][0] for t in ts]
    px = [uniq[t][1] for t in ts]
    t_now = ts[-1]

    level_fn = _pchip_of(p["param_ranges"])
    levels = [level_fn(float(t)) for t in ts]
    u_theory = _minmax(levels)
    u_actual = _minmax([math.log(c) for c in px])
    gap = [a - b for a, b in zip(u_actual, u_theory, strict=True)]

    peak_i = max(range(len(px)), key=lambda i: px[i])
    trough_i = min(range(len(px)), key=lambda i: px[i])
    theory_trough_i = min(range(len(levels)), key=lambda i: levels[i])
    base_close = px[ts.index(0)] if 0 in uniq else px[0]
    last_close = px[-1]
    drawdown_from_peak_pct = (px[trough_i] / px[peak_i] - 1.0) * 100.0
    current_drawdown_pct = (last_close / px[peak_i] - 1.0) * 100.0

    step_days = max(1, int(cfg.get("sample_days", 7)))
    keep = [i for i, t in enumerate(ts) if t % step_days == 0 or i == len(ts) - 1]

    # ── 有界校准：在最近 window 内网格搜索相位 δ 与幅度 β ──
    win = int(cal.get("window_days", 180))
    max_shift = int(cal.get("max_phase_shift_days", 120))
    step = max(1, int(cal.get("phase_step_days", 5)))
    max_off = float(cal.get("max_level_offset", 0.15))
    min_improve = float(cal.get("min_improvement_ratio", 0.10))
    min_overlap = int(cal.get("min_overlap_days", 120))
    mae_threshold = float(cal.get("credibility_mae_threshold", 0.15))

    sel = [i for i, t in enumerate(ts) if t >= t_now - win]
    raw_mae = (
        sum(abs(gap[i]) for i in sel) / len(sel) if sel else sum(abs(g) for g in gap) / len(gap)
    )
    best: tuple[int, float, float, int] | None = None
    if sel:
        arr_t = np.asarray(ts, dtype=float)
        arr_th = np.asarray(u_theory, dtype=float)
        arr_ac = np.asarray(u_actual, dtype=float)
        sel_t = arr_t[sel]
        sel_ac = arr_ac[sel]
        for delta in range(-max_shift, max_shift + 1, step):
            shifted = np.interp(sel_t - delta, arr_t, arr_th, left=np.nan, right=np.nan)
            mask = ~np.isnan(shifted)
            n_overlap = int(mask.sum())
            if n_overlap < min_overlap:
                continue
            beta = float(np.clip((sel_ac[mask] - shifted[mask]).mean(), -max_off, max_off))
            mae = float(np.abs(sel_ac[mask] - (shifted[mask] + beta)).mean())
            if best is None or mae < best[2]:
                best = (delta, beta, mae, n_overlap)

    calibration = {
        "method": "bounded_partial_adjustment",
        "window_days": win,
        "phase_shift_days": best[0] if best else None,
        "level_offset": round(best[1], 4) if best else None,
        "mae_raw": round(raw_mae, 4),
        "mae_calibrated": round(best[2], 4) if best else None,
        "improvement_pct": (
            round((1 - best[2] / raw_mae) * 100.0, 1) if best and raw_mae > 0 else None
        ),
        "applied": bool(best and best[2] <= raw_mae * (1 - min_improve)),
        "at_bound": bool(best and (abs(best[0]) >= max_shift or abs(best[1]) >= max_off - 1e-9)),
        "credibility": "ok" if raw_mae <= mae_threshold else "low",
        "theory_trough": {"t_rel": ts[theory_trough_i], "date": dates[theory_trough_i]},
        "actual_trough": {"t_rel": ts[trough_i], "date": dates[trough_i]},
        "phase_lag_days": ts[trough_i] - ts[theory_trough_i],
        "calibrated_series": None,
        "note": "校准只做相位/幅度有界平移，形状保持；不外推、不构成目标价（shadow_record_only）",
    }
    if calibration["applied"]:
        arr_t = np.asarray(ts, dtype=float)
        arr_th = np.asarray(u_theory, dtype=float)
        shifted_full = np.interp(arr_t - best[0], arr_t, arr_th, left=np.nan, right=np.nan)
        shifted_full = np.where(np.isnan(shifted_full), arr_th, shifted_full)
        calibrated = np.clip(shifted_full + best[1], -0.2, 1.2)
        calibration["calibrated_series"] = {
            "t_rel": [ts[i] for i in keep],
            "level": [round(float(calibrated[i]), 4) for i in keep],
        }

    return {
        "actual": {
            "source": f"19 DAL mm_metrics {cfg.get('dal_sub_category', 'BTC/USDT')}"
            f" {cfg.get('metric_name', 'close_1d')}",
            "as_of": dates[-1],
            "n_days": t_now,
            "base_close": round(base_close, 2),
            "last_close": round(last_close, 2),
            "peak": {"t_rel": ts[peak_i], "date": dates[peak_i], "close": round(px[peak_i], 2)},
            "trough": {
                "t_rel": ts[trough_i],
                "date": dates[trough_i],
                "close": round(px[trough_i], 2),
            },
            "drawdown_from_peak_pct": round(drawdown_from_peak_pct, 2),
            "current_drawdown_pct": round(current_drawdown_pct, 2),
            "degraded": None,
            "series": {
                "t_rel": [ts[i] for i in keep],
                "close": [round(px[i], 2) for i in keep],
                "norm": [round(u_actual[i], 4) for i in keep],
            },
        },
        "deviation": {
            "align": "minmax_log_norm_0_1",
            "series": {
                "t_rel": [ts[i] for i in keep],
                "theory": [round(u_theory[i], 4) for i in keep],
                "actual": [round(u_actual[i], 4) for i in keep],
                "gap": [round(gap[i], 4) for i in keep],
            },
            "current_gap": round(gap[-1], 4),
            "mae": round(sum(abs(g) for g in gap) / len(gap), 4),
            "max_abs_gap": round(max(abs(g) for g in gap), 4),
        },
        "calibration": calibration,
    }


if __name__ == "__main__":  # pragma: no cover
    print(json.dumps(cycle4y_theory(), ensure_ascii=False, indent=2))
