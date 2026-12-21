#!/usr/bin/env python3
"""周期实时状态引擎（cycle_realtime.v1）：E0–E9（SPEC-62-周期实时引擎 v0.3.1）。

只读 18 域 DAL；只写 40/cycle_realtime.json。红线：
  - 不产方向票/价格/仓位；direction 恒 null、counts_weight 恒 false；
  - 窗口只产原料（turn_window），日历日期归 cycle_forecast；
  - 康波只读文献相位，永不滤波；库兹涅茨本轮 display_only。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parents[1]
REPO = BASE.parent


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


core = _load_module("cycle_realtime_core", BASE / "scripts" / "cycle_realtime_core.py")
compose = _load_module("cycle_window_compose", BASE / "scripts" / "cycle_window_compose.py")

SCHEMA = "cycle_realtime.v1"
ENGINE_VERSION = "cycle_realtime.v1.0"
DEFAULT_PARAMS = BASE / "config" / "cycle_realtime_params.json"
DEFAULT_OUTPUT = BASE / "cycle_realtime.json"
THEORY_CYCLE = BASE / "theory_cycle.json"
FORECAST = BASE / "cycle_forecast.json"
LAYERS = ("kitchin", "juglar", "kuznets", "kondratieff")
DISCLAIMER = (
    "周期定位与规则化参考，不含方向判断、价格目标或交易指令；窗口由 cycle_forecast 统一出口，"
    "为历史典型区间与残余相位估计，不是拐点预测；康波证据等级 C；回测使用伪 vintage，指标为上限估计。"
)
QUADRANT = {
    (1, 1): "active_restock",
    (1, -1): "passive_restock",
    (-1, 1): "passive_destock",
    (-1, -1): "active_destock",
}
QUADRANT_THETA = {
    "active_restock": 0.0,
    "passive_restock": 0.25,
    "passive_destock": 0.5,
    "active_destock": 0.75,
}
JUGLAR_THETA = {"expansion": 0.0, "contraction": 0.5}


# ── 基础工具 ──────────────────────────────────────────────────────


def load_json(path: Path) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def atomic_write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def month_index(value: str) -> int:
    return int(value[:4]) * 12 + int(value[5:7]) - 1


def month_diff(start: str, end: str) -> int:
    return month_index(end) - month_index(start)


def now_month() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m")


def round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


def circular_deg(a: float, b: float) -> float:
    d = abs((a - b) % 360.0)
    return min(d, 360.0 - d)


# ── E0：参考行规范化 ─────────────────────────────────────────────


def series_frame(conn, name: str) -> dict:
    rows = core.load_rows(conn, name)
    ref, dropped = core.split_rows(rows)
    grid, values, gaps, ppy = core.to_grid(ref)
    last_snapshot = None
    if dropped and rows:
        snap = [iso for iso, _ in rows if not core.is_reference_row(iso)]
        last_snapshot = snap[-1].replace("T", " ") if snap else None
    return {
        "name": name,
        "grid": grid,
        "values": np.asarray(values, dtype=float),
        "gaps": gaps,
        "ppy": ppy,
        "dropped": dropped,
        "last_snapshot": last_snapshot,
        "vintage": grid[-1],
    }


def align(base_grid: list[str], frame: dict) -> tuple[np.ndarray, list[bool]]:
    """把辅助序列对齐到主网格：缺失月前向携带并标 gap。"""
    lookup = dict(zip(frame["grid"], frame["values"], strict=False))
    out: list[float] = []
    gaps: list[bool] = []
    last = None
    for month in base_grid:
        if month in lookup:
            last = float(lookup[month])
            gaps.append(False)
        else:
            gaps.append(True)
        out.append(last if last is not None else float("nan"))
    return np.asarray(out, dtype=float), gaps


# ── E1–E3：level / 小波 / Hilbert / 稳健性 ───────────────────────


def layer_signal(values: np.ndarray, layer: dict, ppy: int) -> dict:
    level = core.choose_level(tuple(layer["band_years"]), ppy, int(values.size))
    j = level["j_used"]
    detail = core.modwt_detail(values, j, WAVELET)
    control = core.modwt_detail(values, j, "sym8")
    band = (float(level["analyzed_band_obs"][0]), float(level["analyzed_band_obs"][1]))
    state = core.hilbert_state(detail, ppy, band)
    return {"level": level, "detail": detail, "control": control, "band": band, "state": state}


def leave_one_retest(
    values: np.ndarray, ppy: int, j: int, band: tuple[float, float], guard_obs: int
) -> dict:
    """留一重估：多加一个末点后，**guard 外**的公共参考点相位是否漂移。

    参考点取 t* = n−1−guard_obs：guard 内本身只算 provisional，端点失真由扰动测试负责；
    若拿 t*=n−1 比，会把「端点本身不稳」误判成「新数据改写历史」。
    """
    from scipy.signal import hilbert

    full = core.modwt_detail(values, j, WAVELET)
    phi_full = np.unwrap(np.angle(hilbert(full)))
    reduced = core.modwt_detail(values[:-1], j, WAVELET)
    phi_red = np.unwrap(np.angle(hilbert(reduced)))
    st_full = core.hilbert_state(full, ppy, band)
    st_red = core.hilbert_state(reduced, ppy, band)
    t_star = max(1, min(phi_red.size - 1, values.size - 1 - max(guard_obs, 1)))
    dphi = circular_deg(
        math.degrees(phi_full[t_star]) % 360.0, math.degrees(phi_red[t_star]) % 360.0
    )
    t_ref = st_full["period_obs"]
    rel = (
        abs(st_red["period_obs"] - t_ref) / t_ref
        if (t_ref and math.isfinite(t_ref) and t_ref > 0)
        else 1.0
    )
    return {"dphi_deg": round(dphi, 2), "period_rel": round(rel, 3), "t_star": int(t_star)}


def perturb_drift(
    values: np.ndarray, layer: dict, ppy: int, j: int, band: tuple[float, float], sigma: float
) -> float:
    sd = float(np.std(values))
    base = core.hilbert_state(core.modwt_detail(values, j, WAVELET), ppy, band)["phase_deg"]
    drifts = []
    for sign in (1.0, -1.0):
        perturbed = values.copy()
        perturbed[-2:] += sign * sigma * sd
        st = core.hilbert_state(core.modwt_detail(perturbed, j, WAVELET), ppy, band)
        drifts.append(circular_deg(st["phase_deg"], base))
    return round(max(drifts), 2)


def wavelet_bias_deg(
    detail: np.ndarray, control: np.ndarray, t_star: int, span: int = 96
) -> tuple[float, float]:
    """两种小波在**当前相位**上的圆周偏差：在参考点 t* 去掉圆均值偏置后取圆周距离。

    不取全序列 max：低振幅点相位无定义，db4/sym8 会在过零点附近跳 180°，全序列 max 必然超阈值（假门禁）。
    """
    from scipy.signal import hilbert

    a = np.angle(hilbert(detail))
    b = np.angle(hilbert(control))
    diffs = np.degrees(a - b)
    lo = max(0, t_star - span)
    window = diffs[lo : t_star + 1]
    bias = float(math.degrees(np.angle(np.mean(np.exp(1j * np.radians(window))))))
    dev = abs(((diffs[t_star] - bias + 180.0) % 360.0) - 180.0)
    return bias, round(float(dev), 2)


# ── E4：Bry-Boschan 确认 ─────────────────────────────────────────


def bry_boschan(detail: np.ndarray, min_sep: int) -> list[tuple[int, str]]:
    from scipy.signal import find_peaks

    d = np.asarray(detail, dtype=float)
    peaks, _ = find_peaks(d, distance=min_sep)
    troughs, _ = find_peaks(-d, distance=min_sep)
    cand = sorted([(int(i), "peak") for i in peaks] + [(int(i), "trough") for i in troughs])
    alt: list[tuple[int, str]] = []
    for i, kind in cand:
        if alt and alt[-1][1] == kind:
            j, _ = alt[-1]
            if (kind == "peak" and d[i] > d[j]) or (kind == "trough" and d[i] < d[j]):
                alt[-1] = (i, kind)
        else:
            alt.append((i, kind))
    out: list[tuple[int, str]] = []
    for i, kind in alt:
        if out and i - out[-1][0] < min_sep:
            j, _ = out[-1]
            if abs(d[i]) > abs(d[j]):
                out[-1] = (i, kind)
            continue
        out.append((i, kind))
    return out


def split_confirmed(turns: list[tuple[int, str]], n: int, guard_obs: int) -> tuple[list, list]:
    confirmed = [t for t in turns if (n - 1 - t[0]) >= guard_obs]
    edge = [t for t in turns if (n - 1 - t[0]) < guard_obs]
    return confirmed, edge


def phase_from_turns(
    turns: list[tuple[int, str]], grid: list[str]
) -> tuple[str | None, str | None]:
    if not turns:
        return None, None
    idx, kind = turns[-1]
    return ("contraction" if kind == "peak" else "expansion"), grid[idx]


def cycle_percentiles(turns: list[tuple[int, str]], ppy: int) -> dict | None:
    peaks = [i for i, k in turns if k == "peak"]
    if len(peaks) < 5:
        return None
    months = [round_half_up((b - a) * 12.0 / ppy) for a, b in zip(peaks, peaks[1:], strict=False)]
    months = [m for m in months if m > 0]
    if len(months) < 4:
        return None
    return {
        "p25": int(np.percentile(months, 25)),
        "p50": int(np.percentile(months, 50)),
        "p75": int(np.percentile(months, 75)),
    }


def residual_from_progress(
    detail: np.ndarray,
    anchor_idx: int,
    band: tuple[float, float],
    ppy: int,
    period_months: float | None,
) -> dict:
    from scipy.signal import hilbert

    phi = np.unwrap(np.angle(hilbert(detail)))
    if anchor_idx < 0 or anchor_idx >= phi.size:
        anchor_idx = max(phi.size - 1, 0)
    progress = ((phi[-1] - phi[anchor_idx]) / (2 * math.pi)) % 1.0
    remain = 1.0 - progress
    t_point = (
        period_months
        if period_months and math.isfinite(period_months)
        else float(np.mean(band)) * 12.0 / ppy
    )
    lo = band[0] * 12.0 / ppy
    hi = band[1] * 12.0 / ppy
    return {
        "point": int(round_half_up(max(t_point * remain, 0))),
        "lo": int(round_half_up(max(lo * remain, 0))),
        "hi": int(round_half_up(max(hi * remain, 0))),
    }


# ── E5：基钦四象限 ───────────────────────────────────────────────


def momentum(values: np.ndarray, kind: str) -> np.ndarray:
    x = np.asarray(values, dtype=float)
    out = np.full(x.shape, np.nan)
    if kind == "yoy12_smooth3":
        diff = x[12:] - x[:-12]
        for i in range(diff.size):
            lo = max(0, i - 2)
            out[12 + i] = float(np.mean(diff[lo : i + 1]))
    elif kind == "momentum3_annualized":
        out[3:] = (x[3:] - x[:-3]) * 4.0
    elif kind == "momentum1":
        out[1:] = x[1:] - x[:-1]
    else:
        raise ValueError(f"未知动量口径：{kind}")
    return out


def quadrant_path(
    inv: np.ndarray, sal: np.ndarray, confirm_n: int
) -> tuple[list[str | None], int | None, list[tuple[int, str]]]:
    labels: list[str | None] = [None] * inv.size
    cur: str | None = None
    since: int | None = None
    pending: str | None = None
    count = 0
    switches: list[tuple[int, str]] = []
    for i in range(inv.size):
        if not (math.isfinite(inv[i]) and math.isfinite(sal[i])):
            labels[i] = cur
            continue
        code = QUADRANT[(1 if inv[i] >= 0 else -1, 1 if sal[i] >= 0 else -1)]
        if cur is None:
            cur, since = code, i
            labels[i] = cur
            continue
        if code == cur:
            pending, count = None, 0
        else:
            if pending == code:
                count += 1
            else:
                pending, count = code, 1
            if count >= confirm_n:
                cur, since = code, i
                pending, count = None, 0
                switches.append((i, code))
        labels[i] = cur
    return labels, since, switches


def path_segments(path: list[str | None]) -> list[dict]:
    """把象限标签序列压成相位段（段起点 + 段终点下标）；末段 to_idx=None 表示未结束。"""
    starts: list[tuple[int, str]] = []
    cur: str | None = None
    for i, code in enumerate(path):
        if code is None or code == cur:
            continue
        cur = code
        starts.append((i, code))
    segs: list[dict] = []
    for k, (idx, code) in enumerate(starts):
        segs.append(
            {
                "phase": code,
                "from_idx": idx,
                "to_idx": starts[k + 1][0] - 1 if k + 1 < len(starts) else None,
            }
        )
    return segs


MIN_PHASE_MONTHS = 6


def phase_path_months(
    segments: list[dict], grid: list[str], min_months: int = MIN_PHASE_MONTHS
) -> list[dict]:
    """下标相位段 → 月份段落。只供 cycle_predict 估 Kaplan-Meier，不参与本引擎判定。"""
    out: list[dict] = []
    for seg in segments:
        first = int(seg["from_idx"])
        end = seg["to_idx"]
        if first >= len(grid):
            continue
        last = len(grid) - 1 if end is None else min(int(end), len(grid) - 1)
        months = last - first + 1
        out.append(
            {
                "phase": seg["phase"],
                "from_month": grid[first],
                "to_month": grid[last] if end is not None else None,
                "months": months,
                "confirmed": months >= min_months,
                "closed": end is not None,
            }
        )
    return out


def kitchin_phase(log_inv: np.ndarray, log_sal: np.ndarray, sens: dict, confirm_n: int) -> dict:
    runs: dict[str, dict] = {}
    segments_b: list[dict] = []
    for key, kind in sens.items():
        path, since_idx, _ = quadrant_path(
            momentum(log_inv, kind), momentum(log_sal, kind), confirm_n
        )
        runs[key] = {"phase": path[-1] if path else None, "since_idx": since_idx}
        if key == "B":
            segments_b = path_segments(path)
    idxs = [r["since_idx"] for r in runs.values()]
    if any(i is None for i in idxs):
        return {
            "phase": runs["B"]["phase"],
            "since_idx": runs["B"]["since_idx"],
            "runs": runs,
            "span": None,
            "segments": segments_b,
        }
    ordered = sorted(int(i) for i in idxs)  # type: ignore[arg-type]
    span = ordered[-1] - ordered[0]
    votes = [r["phase"] for r in runs.values()]
    mode = max(set(votes), key=votes.count)
    if votes.count(mode) * 2 <= len(votes):
        mode = runs["B"]["phase"]
    # 锚点取三跑 since 的中位：最早一跑会把锚推到一个周期之前，最晚一跑又过于激进
    return {
        "phase": mode,
        "since_idx": ordered[len(ordered) // 2],
        "runs": runs,
        "span": int(span),
        "segments": segments_b,
    }


# ── 层评估 ───────────────────────────────────────────────────────


def guard_fields(level: dict, ppy: int, fraction: float) -> tuple[int, int]:
    guard_obs = int(math.ceil(fraction * 2 ** (level["j_used"] + 1)))
    return guard_obs, round_half_up(guard_obs * 12.0 / ppy)


WAVELET = "db4"


def base_layer(layer: dict, frame: dict, evidence: str, lag: int, series_used: list[str]) -> dict:
    return {
        "phase": None,
        "phase_method": layer["phase_method"],
        "window_method": layer["window_method"],
        "phase_since": None,
        "elapsed_months": None,
        "phase_confidence": "none",
        "phase_angle_deg": None,
        "phase_angle_state": "unavailable",
        "phase_edge_trim_obs": None,
        "amplitude_z": None,
        "band_share": None,
        "weak_band": False,
        "period_est_months": None,
        "period_valid": False,
        "analyzed_band_obs": None,
        "turn_window": None,
        "state": "unavailable",
        "state_reasons": [],
        "vintage": frame["vintage"],
        "data_lag_months": lag,
        "series_used": series_used,
        "sensitivity": None,
        "evidence_level": evidence,
        "counts_weight": False,
        "direction": None,
        "guard_obs": None,
        "guard_unit": "obs",
        "guard_months": None,
        "boundary_affected": False,
        "classifier_sensitivity": "normal",
        "threshold_calibrated": layer.get("threshold_calibrated"),
        "weak_band_threshold": layer.get("weak_band_threshold"),
        "degraded": [],
    }


def evaluate_wave_layer(
    name: str,
    layer: dict,
    frame: dict,
    evidence: str,
    lag: int,
    series_used: list[str],
    as_of: str,
    cfg: dict,
    extra: dict | None = None,
) -> dict:
    out = base_layer(layer, frame, evidence, lag, series_used)
    values = frame["values"]
    ppy = frame["ppy"]
    if layer.get("log"):
        values = np.log(np.clip(values, 1e-9, None))
    sig = layer_signal(values, layer, ppy)
    level, detail, state = sig["level"], sig["detail"], sig["state"]
    if level["insufficient_n"]:
        out["degraded"].append("insufficient_n")
        out["analyzed_band_obs"] = level["analyzed_band_obs"]
        return out

    guard_obs, guard_months = guard_fields(level, ppy, cfg["guard"]["fraction"])
    out["guard_obs"], out["guard_months"] = guard_obs, guard_months
    out["analyzed_band_obs"] = level["analyzed_band_obs"]
    out["boundary_affected"] = bool(frame["gaps"] and frame["gaps"][-1])

    amp = core.amplitude_z(detail, state["amplitude"])
    share = core.band_share(values, level["j_used"], WAVELET)
    threshold = layer.get("weak_band_threshold")
    out["amplitude_z"] = round(amp, 4)
    out["band_share"] = round(share, 4)
    out["weak_band"] = bool(threshold is not None and share < threshold)
    out["period_est_months"] = round(state["period_months"], 2) if state["period_valid"] else None
    out["period_valid"] = bool(state["period_valid"])
    out["phase_angle_deg"] = round(state["phase_deg"], 2)
    out["phase_edge_trim_obs"] = 1

    min_sep = max(2, int(round(0.25 * 2 ** level["j_used"])))
    turns = bry_boschan(detail, min_sep)
    confirmed, edge = split_confirmed(turns, values.size, guard_obs)

    reasons: list[str] = []
    if edge:
        reasons.append("edge_guard")
        out["boundary_affected"] = True

    if name == "kitchin" and extra is not None:
        phase_info = extra["phase_info"]
        if phase_info["phase"] is None:
            out["degraded"].append("insufficient_n")
            out["analyzed_band_obs"] = level["analyzed_band_obs"]
            return out
        out["phase"] = phase_info["phase"]
        since_idx = phase_info["since_idx"]
        out["sensitivity"] = {
            k: {
                "phase": v["phase"],
                "phase_since": (
                    frame["grid"][v["since_idx"]] if v["since_idx"] is not None else None
                ),
            }
            for k, v in phase_info["runs"].items()
        }
        out["sensitivity"]["span"] = phase_info["span"]
        out["phase_path"] = phase_path_months(phase_info.get("segments") or [], frame["grid"])
        span = phase_info["span"]
        high = span is None or span > int(cfg["layers"]["kitchin"]["span_high_months"])
        out["classifier_sensitivity"] = "high" if high else "normal"
        if high:
            reasons.append("classifier_sensitivity_high")
    else:
        pool = confirmed or turns
        phase, since = phase_from_turns(pool, frame["grid"])
        if phase is None:
            out["degraded"].append("insufficient_n")
            out["state_reasons"] = sorted(set(reasons))
            return out
        out["phase"], out["phase_since"] = phase, since
        since_idx = frame["grid"].index(since) if since else values.size - 1

    if out["phase_since"] is None and name == "kitchin" and out.get("phase"):
        out["phase_since"] = frame["grid"][since_idx] if since_idx is not None else None
    if (
        out.get("phase_path")
        and out["phase_since"]
        and out["phase_path"][-1]["from_month"] != out["phase_since"]
    ):
        reasons.append("path_anchor_mismatch")
    if out["phase_since"]:
        out["elapsed_months"] = max(0, month_diff(out["phase_since"], as_of))

    retest = leave_one_retest(values, ppy, level["j_used"], sig["band"], guard_obs)
    out["retest_dphi_deg"] = retest["dphi_deg"]
    drift = perturb_drift(
        values, layer, ppy, level["j_used"], sig["band"], cfg["thresholds"]["perturb_sigma"]
    )
    t_star = max(1, values.size - 1 - guard_obs)
    _, wdev = wavelet_bias_deg(detail, sig["control"], t_star)
    stable = (
        bool(out["period_valid"])
        and retest["dphi_deg"] <= cfg["thresholds"]["retest_dphi_deg"]
        and retest["period_rel"] <= cfg["thresholds"]["retest_period_rel"]
        and drift <= cfg["thresholds"]["perturb_dphi_deg"]
    )
    out["phase_angle_state"] = "stable" if stable else "unstable"
    if not stable:
        reasons.append("phase_unstable")
    if wdev > cfg["thresholds"]["wavelet_bias_deg"]:
        reasons.append("wavelet_conflict")
    if out["weak_band"]:
        reasons.append("weak_band")
    if (
        layer.get("window_method") == "modwt_hilbert"
        and layer.get("threshold_calibrated") is not True
    ):
        reasons.append("threshold_uncalibrated")

    dist = cycle_percentiles(turns, ppy)
    if dist is not None:
        residual = residual_from_progress(
            detail, since_idx, sig["band"], ppy, out["period_est_months"]
        )
        window = compose.compose_window(
            anchor=out["phase_since"],  # type: ignore[arg-type]
            elapsed_months=out["elapsed_months"] or 0,
            dist_raw=dist,
            residual=residual,
        )
        out["turn_window"] = window
        if not window["guard_ok"]:
            reasons.append("window_inconsistent")

    out["state_reasons"] = sorted(set(reasons))
    return out


def evaluate_display_only(
    name: str, layer: dict, frame: dict, evidence: str, lag: int, cfg: dict
) -> dict:
    out = base_layer(layer, frame, evidence, lag, list(layer["series"]))
    values = np.log(np.clip(frame["values"], 1e-9, None)) if layer.get("log") else frame["values"]
    level = core.choose_level(tuple(layer["band_years"]), frame["ppy"], int(values.size))
    out["analyzed_band_obs"] = level["analyzed_band_obs"]
    out["guard_obs"], out["guard_months"] = guard_fields(
        level, frame["ppy"], cfg["guard"]["fraction"]
    )
    if not level["insufficient_n"]:
        detail = core.modwt_detail(values, level["j_used"], WAVELET)
        st = core.hilbert_state(
            detail,
            frame["ppy"],
            (float(level["analyzed_band_obs"][0]), float(level["analyzed_band_obs"][1])),
        )
        out["amplitude_z"] = round(core.amplitude_z(detail, st["amplitude"]), 4)
        out["band_share"] = round(core.band_share(values, level["j_used"], WAVELET), 4)
        out["weak_band"] = True
    out["phase"] = None
    out["state"] = "unavailable"
    out["state_reasons"] = ["display_only_insufficient_band"]
    out["phase_confidence"] = "none"
    return out


def evaluate_literature(name: str, layer: dict, theory: dict, as_of: str, evidence: str) -> dict:
    block = (theory.get("cycles") or {}).get(name) or {}
    phase = block.get("phase")
    generated = (theory.get("generated_at") or "")[:7] or as_of
    frame = {"vintage": generated}
    out = base_layer(layer, frame, evidence, 0, [])
    out.update(
        {
            "phase": phase,
            "phase_since": None,
            "elapsed_months": None,
            "phase_confidence": "low",
            "phase_angle_deg": None,
            "phase_angle_state": "unavailable",
            "state": "provisional",
            "state_reasons": ["evidence_c"],
            "counts_weight": False,
            "direction": None,
            "weak_band": False,
        }
    )
    return out


# ── E7：状态矩阵（6 行，按序命中即停） ───────────────────────────


def state_of(layer: dict, as_of: str, backtest_status: str) -> tuple[str, list[str]]:
    reasons = list(layer.get("state_reasons") or [])
    degraded = list(layer.get("degraded") or [])

    if layer.get("phase") is None:
        if "display_only_insufficient_band" in reasons:
            return "unavailable", reasons
        if any(code in degraded for code in ("insufficient_n", "too_many_gaps", "dal_unavailable")):
            return "unavailable", sorted(set(reasons + degraded))
        return "unavailable", sorted(set(reasons + ["display_only_insufficient_band"]))

    if any(code in degraded for code in ("insufficient_n", "too_many_gaps", "dal_unavailable")):
        return "unavailable", sorted(set(reasons + degraded))

    tolerance = int(layer.get("stale_tolerance_months") or 2)
    vintage = layer.get("vintage")
    if vintage and month_diff(vintage, as_of) > int(layer.get("data_lag_months") or 0) + tolerance:
        return "stale", sorted(set(reasons + ["stale_vintage"]))

    if backtest_status == "failed":
        return "provisional", sorted(set(reasons + ["backtest_failed"]))
    if reasons:
        return "provisional", reasons
    return "confirmed", reasons


# ── E8：agreement / roadmap / watchlist / crosscheck ─────────────


def theta_of(name: str, layer: dict, cfg: dict) -> float | None:
    phase = layer.get("phase")
    if not phase:
        return None
    if name == "kitchin":
        return QUADRANT_THETA.get(phase)
    if name == "juglar":
        return JUGLAR_THETA.get(phase)
    if name == "kondratieff":
        return cfg["agreement"]["kondratieff_theta"].get(phase)
    return None


def agreement_of(layers: dict, cfg: dict) -> dict:
    thetas = {n: theta_of(n, layers[n], cfg) for n in LAYERS}
    pairs = []
    total_w = 0.0
    total = 0.0
    for key, weight in cfg["agreement"]["weights"].items():
        a, b = key.split("|")
        ta, tb = thetas.get(a), thetas.get(b)
        if ta is None or tb is None:
            continue
        delta = abs((ta - tb) % 1.0)
        d = 1.0 - min(delta, 1.0 - delta) * 2.0
        pairs.append(
            {"a": a, "b": b, "theta_a": ta, "theta_b": tb, "d": round(d, 6), "w": float(weight)}
        )
        total_w += float(weight)
        total += float(weight) * d
    if total_w == 0:
        return {
            "score": None,
            "verdict": "unavailable",
            "formula_version": "agreement.v1",
            "pairs": pairs,
        }
    score = round(total / total_w, 6)
    verdict = "aligned" if score >= 0.75 else ("partial" if score >= 0.5 else "conflict")
    return {"score": score, "verdict": verdict, "formula_version": "agreement.v1", "pairs": pairs}


def roadmap_of(layers: dict, forecast: dict | None, as_of: str) -> dict:
    windows = {w.get("id"): w for w in (forecast or {}).get("windows", []) if isinstance(w, dict)}
    kitchin_w = windows.get("W-KITCHIN-DUR") or {}
    juglar_w = windows.get("W-JUGLAR-DUR") or {}
    k_phase = layers["kitchin"].get("phase")
    j_phase = layers["juglar"].get("phase")

    def seg(sid: str, start: int, end: int, wref: str | None, phase_map: dict, text: str) -> dict:
        from_month = compose.add_months(as_of, start)
        to_month = compose.add_months(as_of, end)
        item = {
            "id": sid,
            "from_month": from_month,
            "to_month": to_month,
            "horizon_months": end - start,
            "expected_phase": phase_map,
            "transition_confidence": "medium" if any(phase_map.values()) else "none",
            "confirm_observations": ["W1"],
            "invalidate_observations": ["W2"],
            "disputed": sid in ("S3", "S4"),
            "playbook": {
                "mode": "display_only",
                "refs": ["allocation_plan.json#taa_raw"],
                "text": text,
            },
        }
        if wref:
            item["window_ref"] = wref
            start_month = windows.get(wref, {}).get("from")
            if start_month and start_month > to_month:
                item["starts_in_sector"] = "S2" if sid == "S1" else "S3"
        return item

    return {
        "anchor_month": as_of,
        "segments": [
            seg(
                "S0",
                0,
                3,
                None,
                {"kitchin": k_phase, "juglar": j_phase},
                "近 3 个月：相位延续与观测项状态",
            ),
            seg(
                "S1",
                3,
                12,
                "W-KITCHIN-DUR" if kitchin_w else None,
                {"kitchin": k_phase},
                "被动/主动补库的文献表述（证据 C，非交易指令）",
            ),
            seg(
                "S2",
                12,
                30,
                "W-JUGLAR-DUR" if juglar_w else None,
                {"juglar": j_phase},
                "设备投资周期的文献表述（证据 C，非交易指令）",
            ),
            seg("S3", 30, 60, None, {"kuznets": None}, "库兹涅茨本轮 display_only，不出窗口"),
            seg(
                "S4",
                60,
                120,
                None,
                {"kondratieff": layers["kondratieff"].get("phase")},
                "康波文献阶段（背景标签，不计权）",
            ),
        ],
    }


def watchlist_of(cfg: dict, frames: dict) -> list[dict]:
    out = []
    for item in cfg.get("watchlist", []):
        frame = frames.get(item["series"])
        status = "unavailable"
        if frame is not None and frame["values"].size > 13:
            x = np.asarray(frame["values"], dtype=float)
            ppy = int(frame.get("ppy") or 12)
            if item["stat"] == "yoy":
                stat = x[ppy:] / x[:-ppy] - 1.0
            elif item["stat"] == "mom3":
                step = max(1, ppy // 4)
                stat = x[step:] / x[:-step] - 1.0
            else:
                stat = x
            tail = stat[-int(item["consecutive"]) :]
            ops = {
                "<": np.less,
                "<=": np.less_equal,
                ">": np.greater,
                ">=": np.greater_equal,
                "==": np.equal,
            }
            status = (
                "triggered"
                if bool(np.all(ops[item["op"]](tail, item["value"])))
                else "not_triggered"
            )
        out.append(
            {
                "id": item["id"],
                "layer": item["layer"],
                "role": item["role"],
                "series": item["series"],
                "stat": item["stat"],
                "op": item["op"],
                "value": item["value"],
                "consecutive": item["consecutive"],
                "status": status,
                "template_version": item["template_version"],
            }
        )
    return out


def crosscheck_of(layers: dict, theory: dict, forecast: dict | None) -> dict:
    cycles = (theory or {}).get("cycles") or {}
    p1b = {}
    match = {}
    for name in LAYERS:
        ref = cycles.get(name) or {}
        p1b[name] = {
            "phase": ref.get("phase"),
            "phase_since": ref.get("phase_since"),
            "generated_at": (theory or {}).get("generated_at"),
        }
        phase = layers[name].get("phase")
        since = layers[name].get("phase_since")
        if not phase or not ref.get("phase"):
            match[name] = "unavailable"
        elif phase != ref.get("phase"):
            match[name] = "unavailable"
        elif since and ref.get("phase_since"):
            diff = abs(month_diff(ref["phase_since"], since))
            match[name] = "agree" if diff == 0 else f"disagree_by_{diff}m"
        else:
            match[name] = "agree" if phase == ref.get("phase") else "unavailable"
    anchor = "unavailable"
    windows = (forecast or {}).get("windows") or []
    kw = next((w for w in windows if isinstance(w, dict) and w.get("id") == "W-KITCHIN-DUR"), None)
    tw = layers["kitchin"].get("turn_window")
    if kw and kw.get("anchor") and tw:
        anchor = "agree" if kw.get("anchor") == tw.get("anchor") else "mismatch"
    return {"p1b": p1b, "match": match, "window_anchor": anchor}


def fingerprint_of(frames: dict) -> dict:
    out = {}
    for name, frame in frames.items():
        tail = np.asarray(frame["values"][-24:], dtype=float)
        digest = hashlib.sha256(",".join(f"{v:.6f}" for v in tail).encode()).hexdigest()
        out[name] = {
            "max_month": frame["vintage"],
            "n_obs": int(frame["values"].size),
            "sha256_tail24": digest,
        }
    return out


# ── 组装 ─────────────────────────────────────────────────────────


def build_artifact(cfg: dict, as_of: str | None = None, mode: str = "live") -> dict:
    as_of = as_of or now_month()
    theory = load_json(THEORY_CYCLE) or {}
    forecast = load_json(FORECAST)
    series_names: set[str] = set()
    for layer in cfg["layers"].values():
        series_names.update(layer.get("series") or [])
        series_names.update(layer.get("aux") or [])
        series_names.update(layer.get("quadrant_axes") or [])
        if layer.get("cross"):
            series_names.add(layer["cross"])
    frames: dict = {}
    degraded_series: list[str] = []
    try:
        with core.open_dal() as conn:
            for name in series_names:
                frames[name] = series_frame(conn, name)
    except (FileNotFoundError, RuntimeError) as exc:  # DAL 不可读 → 全层降级
        degraded_series = [str(exc)]

    layers: dict = {}
    if degraded_series:
        for name in LAYERS:
            layer_cfg = cfg["layers"][name]
            frame = {"vintage": as_of}
            out = base_layer(layer_cfg, frame, "C" if name == "kondratieff" else "B", 0, [])
            out["degraded"].append("dal_unavailable")
            out["state"], out["state_reasons"] = "unavailable", ["dal_unavailable"]
            layers[name] = out
    else:
        base = frames[cfg["layers"]["kitchin"]["series"][0]]
        k_log_inv = np.log(np.clip(base["values"], 1e-9, None))
        sal_frame = frames[cfg["layers"]["kitchin"]["quadrant_axes"][1]]
        sal_values, _ = align(base["grid"], sal_frame)
        k_log_sal = np.log(np.clip(sal_values, 1e-9, None))
        phase_info = kitchin_phase(
            k_log_inv,
            k_log_sal,
            cfg["layers"]["kitchin"]["sensitivity"],
            int(cfg["layers"]["kitchin"]["phase_confirm_n"]),
        )
        layers["kitchin"] = evaluate_wave_layer(
            "kitchin",
            cfg["layers"]["kitchin"],
            base,
            "B",
            2,
            ["BUSINV", "RSAFS", "ISRATIO"],
            as_of,
            cfg,
            extra={"phase_info": phase_info},
        )
        g_frame = frames[cfg["layers"]["juglar"]["series"][0]]
        layers["juglar"] = evaluate_wave_layer(
            "juglar", cfg["layers"]["juglar"], g_frame, "B", 3, ["GPDI", "INDPRO"], as_of, cfg
        )
        layers["kuznets"] = evaluate_display_only(
            "kuznets",
            cfg["layers"]["kuznets"],
            frames[cfg["layers"]["kuznets"]["series"][0]],
            "B",
            1,
            cfg,
        )
        layers["kondratieff"] = evaluate_literature(
            "kondratieff", cfg["layers"]["kondratieff"], theory, as_of, "C"
        )

    for name in LAYERS:
        layer = layers[name]
        layer["stale_tolerance_months"] = int(cfg["normalize"]["stale_tolerance_months"])
        state, reasons = state_of(layer, as_of, "untested")
        layer["state"], layer["state_reasons"] = state, reasons
        if state == "confirmed":
            layer["phase_confidence"] = "high"
        elif state == "provisional":
            layer["phase_confidence"] = "low" if name == "kondratieff" else "medium"
        elif state == "stale":
            layer["phase_confidence"] = "low"
        else:
            layer["phase_confidence"] = "none"
        layers[name].pop("stale_tolerance_months", None)

    ingest_dups = [
        {"series": f["name"], "dropped_rows": f["dropped"], "last_snapshot": f["last_snapshot"]}
        for f in frames.values()
        if f["dropped"] > 0
    ]
    gaps = [
        {"series": f["name"], "month": f["grid"][i]}
        for f in frames.values()
        for i, flag in enumerate(f["gaps"])
        if flag
    ]
    vintage_candidates = [layers[n]["vintage"] for n in LAYERS if layers[n]["vintage"]]
    data_cutoff = min(vintage_candidates) if vintage_candidates else as_of
    degraded_layers = [n for n in LAYERS if layers[n].get("degraded")]
    effective_mode = (
        "backtest" if mode == "backtest" else ("degraded" if degraded_layers else "live")
    )

    return {
        "schema": SCHEMA,
        "engine_version": ENGINE_VERSION,
        "params_version": cfg["params_version"],
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "as_of_month": as_of,
        "data_cutoff": data_cutoff,
        "mode": effective_mode,
        "input_fingerprint": fingerprint_of(frames) if frames else {},
        "capability": {
            "phase_estimation": "modwt_hilbert+inventory_quadrant",
            "point_turn": "unavailable",
            "direction": "forbidden",
            "kondratieff_selfcomputed": "forbidden",
            "allocation_driven": "forbidden",
            "window_dates": "owned_by_cycle_forecast",
            "backtest_available": True,
        },
        "layers": layers,
        "agreement": agreement_of(layers, cfg),
        "nesting": {
            "consistent": (theory.get("nesting") or {}).get("consistent"),
            "violations": [
                f"{v.get('layer')}:{v.get('deviation_pct')}%"
                for v in (theory.get("nesting") or {}).get("violations", [])
                if isinstance(v, dict)
            ],
            "ratio": (theory.get("nesting") or {}).get("ratio"),
            "source": "theory_cycle.json#nesting",
        },
        "roadmap": roadmap_of(layers, forecast, as_of),
        "watchlist": watchlist_of(cfg, frames),
        "crosscheck": crosscheck_of(layers, theory, forecast),
        "backtest": {
            "in_sample": {"window": cfg["backtest"]["in_sample"], "label_source": None},
            "holdout": {"window": cfg["backtest"]["holdout"], "label_source": None},
            "status": "untested",
            "known_bias": "no_true_vintage",
            "report_ref": None,
        },
        "quality": {
            "ingest_duplicates": ingest_dups,
            "gaps": gaps,
            "all_calibrated": all(
                cfg["layers"][n].get("threshold_calibrated") is True
                for n in LAYERS
                if cfg["layers"][n].get("window_method") == "modwt_hilbert"
            ),
            "degraded_layers": degraded_layers,
        },
        "data_gaps": cfg.get("data_gaps", []),
        "disclaimer": DISCLAIMER,
    }


# ── CLI ─────────────────────────────────────────────────────────


def fingerprint_equal(old: dict | None, new: dict) -> bool:
    if not old:
        return False
    return old.get("input_fingerprint") == new.get("input_fingerprint")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["live", "backtest"], default="live")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--if-new-data", action="store_true")
    ap.add_argument("--as-of", default=None)
    ap.add_argument("--params", default=str(DEFAULT_PARAMS))
    ap.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = ap.parse_args()

    cfg = json.loads(Path(args.params).read_text(encoding="utf-8"))
    artifact = build_artifact(cfg, as_of=args.as_of, mode=args.mode)
    output = Path(args.output)

    if args.if_new_data:
        old = load_json(output)
        if fingerprint_equal(old, artifact):
            print("输入指纹未变化，跳过写盘")
            return 0

    summary = {
        name: {
            "phase": artifact["layers"][name]["phase"],
            "state": artifact["layers"][name]["state"],
            "since": artifact["layers"][name]["phase_since"],
            "window": (artifact["layers"][name]["turn_window"] or {}).get("composed"),
            "reasons": artifact["layers"][name]["state_reasons"],
        }
        for name in LAYERS
    }
    print(
        json.dumps(
            {"as_of": artifact["as_of_month"], "mode": artifact["mode"], "layers": summary},
            ensure_ascii=False,
            indent=2,
        )
    )

    if args.write and not args.dry_run:
        atomic_write_json(output, artifact)
        print(f"已写入 {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
