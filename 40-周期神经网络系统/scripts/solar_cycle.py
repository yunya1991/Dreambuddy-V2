#!/usr/bin/env python3
"""太阳黑子周期引擎：NOAA SWPC 观测 → solar_cycle.json（月度产物）。

定位（62 SPEC-62-太阳黑子周期板块 v0.5）：
  - 独立产物（文件顶层键 solar）+ 独立路由；**不触碰** theory_cycle.json（AC7 文件隔离）；
  - 只展示科学观测与官方预测对照；direction=null、counts_weight=false；
  - 对比子页只做预注册四组映射的证伪检验（candidate / no_robust_evidence / insufficient_n / not_run），
    不得得出因果或预测结论；
  - 许可四字段强制：data_source / license / attribution / retrieved_at；
  - 端点失败保留上次好数据（由 raw 快照承担），缺快照时写 degraded 产物并退出 0。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "solar_cycle.v1"

BASE = Path(__file__).resolve().parent.parent
REPO_ROOT = BASE.parent
DEFAULT_PARAMS = BASE / "config" / "solar_params.json"
DEFAULT_OUT = BASE / "solar_cycle.json"
DEFAULT_RAW_DIR = REPO_ROOT / "18-数据获取中心" / "data" / "raw" / "solar"
DEFAULT_ONI_DIR = REPO_ROOT / "18-数据获取中心" / "data" / "raw" / "solar_oni"
DEFAULT_DAL = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"

VERDICT_LEVELS = ("candidate", "no_robust_evidence", "insufficient_n", "not_run")


# ── 基础工具 ──────────────────────────────────────────────────────


def load_params(path=None) -> dict:
    with open(path or DEFAULT_PARAMS, encoding="utf-8") as f:
        return json.load(f)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def atomic_write_json(path, obj) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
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


def month_index(month: str) -> int | None:
    try:
        year, mon = int(month[:4]), int(month[5:7])
    except (TypeError, ValueError):
        return None
    if not 1 <= mon <= 12:
        return None
    return year * 12 + (mon - 1)


def month_str(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def months_between(a: str, b: str) -> int | None:
    ia, ib = month_index(a), month_index(b)
    if ia is None or ib is None:
        return None
    return ib - ia


# ── 快照与序列 ────────────────────────────────────────────────────


def extract_observations(doc) -> list:
    if isinstance(doc, list):
        return [row for row in doc if isinstance(row, dict)]
    if isinstance(doc, dict):
        for key in ("observations", "data", "series"):
            if isinstance(doc.get(key), list):
                return [row for row in doc[key] if isinstance(row, dict)]
    return []


def load_snapshot(raw_dir=None) -> tuple[dict | None, str | None]:
    """取目录下最新的、含有效观测的快照（倒序）。"""
    directory = Path(raw_dir or DEFAULT_RAW_DIR)
    if not directory.exists():
        return None, None
    for path in sorted(directory.glob("*.json"), reverse=True):
        doc = load_json(path)
        observations = extract_observations(doc)
        if not observations:
            continue
        meta = doc if isinstance(doc, dict) else {}
        return {"observations": observations, "meta": meta}, str(path)
    return None, None


def load_oni(raw_dir=None) -> dict[str, float]:
    """ONI 快照（NOAA CPC，3 月滑动）→ {"YYYY-MM": anom}。

    文件与太阳快照同构（observations + meta），放在独立目录避免被 load_snapshot 误当 SSN 快照。
    失败/缺失返回空 dict（M4 保持 not_run，不补造）。
    """
    directory = Path(raw_dir or DEFAULT_ONI_DIR)
    if not directory.exists():
        return {}
    for path in sorted(directory.glob("*.json"), reverse=True):
        doc = load_json(path)
        observations = extract_observations(doc)
        if not observations:
            continue
        monthly = normalize_observations(observations)
        oni = {m: v["oni"] for m, v in monthly.items() if v.get("oni") is not None}
        if oni:
            return oni
    return {}


def _pick(row: dict, *keys):
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return None


def _to_float(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_observations(observations: list) -> dict[str, dict]:
    """NOAA 行 → {"YYYY-MM": {"ssn","smoothed","f107","oni"}}（同月后者覆盖前者）。

    NOAA 以 -1 表示缺失（如 smoothed_ssn 尾部未平滑月份），SSN/F10.7 不可能为负，
    负值一律视为缺失丢弃；ONI 可为负，不做该过滤。
    """
    out: dict[str, dict] = {}
    for row in observations:
        month = _pick(row, "time-tag", "time_tag", "date", "month", "season")
        if not isinstance(month, str) or len(month) < 7:
            continue
        key = month[:7]
        if month_index(key) is None:
            continue
        entry = out.setdefault(key, {})
        ssn = _to_float(_pick(row, "ssn", "SSN", "total"))
        smoothed = _to_float(_pick(row, "smoothed_ssn", "smoothed-ssn", "smoothed"))
        f107 = _to_float(_pick(row, "f10.7", "f107", "smoothed_f10.7"))
        oni = _to_float(_pick(row, "oni", "anom", "ONI"))
        if ssn is not None and ssn >= 0:
            entry["ssn"] = ssn
        if smoothed is not None and smoothed >= 0:
            entry["smoothed"] = smoothed
        if f107 is not None and f107 >= 0:
            entry["f107"] = f107
        if oni is not None:
            entry["oni"] = oni
    return out


def smooth13(monthly: dict[str, dict], window: int = 13) -> dict[str, float]:
    """缺 smoothed 时用居中滑窗补算（不插值、不填洞）。"""
    keys = sorted(monthly)
    half = window // 2
    index = {month_index(k): k for k in keys}
    smoothed: dict[str, float] = {}
    for key in keys:
        value = monthly[key].get("smoothed")
        if value is not None:
            smoothed[key] = float(value)
            continue
        center = month_index(key)
        if center is None:
            continue
        values = [
            monthly[index[center + offset]]["ssn"]
            for offset in range(-half, half + 1)
            if (center + offset) in index and monthly[index[center + offset]].get("ssn") is not None
        ]
        if len(values) >= half + 1:
            smoothed[key] = sum(values) / len(values)
    return smoothed


# ── 周期识别 ──────────────────────────────────────────────────────


def detect_minima(smoothed: dict[str, float], cfg: dict) -> list[str]:
    keys = sorted(smoothed)
    values = {k: smoothed[k] for k in keys}
    window = int(cfg.get("minima_window_months", 7))
    minima: list[str] = []
    for i, key in enumerate(keys):
        if i == 0 or i == len(keys) - 1:
            continue
        if values[key] > values[keys[i - 1]] or values[key] > values[keys[i + 1]]:
            continue
        neighbors = [values[k] for k in keys[max(0, i - window) : i] + keys[i + 1 : i + 1 + window]]
        if not neighbors or values[key] > min(neighbors):
            continue
        if minima and (month_index(key) or 0) - (month_index(minima[-1]) or 0) < 60:
            if values[key] < values[minima[-1]]:
                minima[-1] = key
            continue
        minima.append(key)
    return minima


def detect_cycles(smoothed: dict[str, float], cfg: dict) -> list[dict]:
    """极小期 → 极小期为一个周；峰值取区间内最大值。"""
    minima = detect_minima(smoothed, cfg)
    first = cfg.get("first_cycle") or {}
    first_start = first.get("start")
    first_number = int(first.get("number", 1))
    cycles: list[dict] = []
    base_number = None
    for i in range(len(minima) - 1):
        start, end = minima[i], minima[i + 1]
        span = months_between(start, end)
        if span is None or span <= 0:
            continue
        inside = [
            m
            for m in sorted(smoothed)
            if (month_index(start) or 0) <= (month_index(m) or 0) <= (month_index(end) or 0)
        ]
        if not inside:
            continue
        peak = max(inside, key=lambda m: smoothed[m])
        if base_number is None:
            offset = abs((months_between(first_start, start) if first_start else 0) or 0)
            base_number = first_number if offset <= 24 else 1
        length_years = round(span / 12.0, 1)
        cycles.append(
            {
                "number": base_number + i,
                "start": start,
                "peak": peak,
                "peak_ssn": round(smoothed[peak], 1),
                "end": end,
                "length_years": length_years,
                "rise_years": round((months_between(start, peak) or 0) / 12.0, 1),
                "decline_years": round((months_between(peak, end) or 0) / 12.0, 1),
                "disputed": bool(length_years < 8 or length_years > 14),
            }
        )
    return cycles


def current_cycle(smoothed: dict[str, float], cycles: list[dict], cfg: dict) -> dict | None:
    if not smoothed:
        return None
    keys = sorted(smoothed)
    latest = keys[-1]
    start = cycles[-1]["end"] if cycles else keys[0]
    span = [m for m in keys if (month_index(m) or 0) >= (month_index(start) or 0)]
    if not span:
        return None
    peak = max(span, key=lambda m: smoothed[m])
    mean_years = float(cfg.get("mean_cycle_years", 11.06))
    elapsed = months_between(start, latest) or 0
    months_since_peak = months_between(peak, latest) or 0
    return {
        "number": (
            (cycles[-1]["number"] + 1)
            if cycles
            else int((cfg.get("first_cycle") or {}).get("number", 1))
        ),
        "start": start,
        "status": "declining" if latest > peak else "ascending",
        "peak_month": peak,
        "peak_ssn_smoothed": round(smoothed[peak], 1),
        "months_since_peak": months_since_peak,
        "cycle_elapsed_ratio": round(elapsed / (mean_years * 12), 3),
        "latest_smoothed_ssn": round(smoothed[latest], 1),
        "latest_month": latest,
    }


def forecast_check(cfg: dict, current: dict | None) -> dict | None:
    panel = cfg.get("forecast_panel") or {}
    if not current:
        return None
    predicted = float(panel.get("predicted_peak", 0) or 0)
    low, high = (panel.get("predicted_range") or [None, None])[:2]
    low_num = _to_float(low)
    high_num = _to_float(high)
    observed = float(current.get("peak_ssn_smoothed") or 0)
    if predicted <= 0 or low_num is None or high_num is None:
        return None
    deviation = round((observed - predicted) / predicted * 100.0, 1)
    above = round((observed - high_num) / high_num * 100.0, 1) if observed > high_num else 0.0
    outside = bool(observed > high_num or observed < low_num)
    if observed > high_num:
        verdict = "点估计与区间均被实测超出"
    elif observed < low_num:
        verdict = "实测低于预测区间"
    else:
        verdict = "实测位于预测区间内"
    return {
        "panel": panel.get("panel"),
        "predicted_peak": predicted,
        "predicted_range": [low_num, high_num],
        "predicted_peak_window": panel.get("predicted_peak_window") or [],
        "observed_peak": observed,
        "observed_peak_month": current.get("peak_month"),
        "deviation_pct": deviation,
        "above_range_pct": above,
        "outside_range": outside,
        "verdict": verdict,
    }


def downsample(points: list[dict], target: int, force_index: set[int] | None = None) -> list[dict]:
    """降采样但保留全局极值与周峰谷点（AC3）。"""
    n = len(points)
    if n <= target:
        return list(points)
    force = set(force_index or set())
    if points:
        values = [p.get("v", 0) or 0 for p in points]
        force.add(values.index(max(values)))
        force.add(values.index(min(values)))
        force.add(0)
        force.add(n - 1)
    step = max(1, math.ceil(n / max(1, target)))
    keep = set(range(0, n, step)) | force
    if len(keep) > target:
        extra = sorted(keep - force)
        allowed = max(0, target - len(force))
        keep = set(force) | set(extra[:allowed])
    return [points[i] for i in sorted(keep)]


# ── 对比研究（预注册 + BH-FDR） ──────────────────────────────────


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _pearson(x: list[float], y: list[float]) -> float | None:
    n = len(x)
    if n < 3:
        return None
    mx, my = _mean(x), _mean(y)
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 0 or syy <= 0:
        return None
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y, strict=False))
    return sxy / math.sqrt(sxx * syy)


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def _spearman(x: list[float], y: list[float]) -> float | None:
    return _pearson(_ranks(x), _ranks(y))


def _rho1(values: list[float]) -> float:
    if len(values) < 3:
        return 0.0
    return _pearson(values[:-1], values[1:]) or 0.0


def effective_n(values: list[float]) -> int:
    """AR(1) 校正有效样本：n·(1−ρ)/(1+ρ)，下限 1。"""
    n = len(values)
    if n < 3:
        return n
    rho = max(-0.99, min(0.99, _rho1(values)))
    return max(1, int(round(n * (1 - rho) / (1 + rho))))


def _p_from_fisher(r: float | None, n_eff: int) -> float | None:
    if r is None or n_eff < 4:
        return None
    r = max(-0.999999, min(0.999999, r))
    z = math.atanh(r) * math.sqrt(n_eff - 3)
    return round(2 * (1 - 0.5 * (1 + math.erf(abs(z) / math.sqrt(2)))), 6)


def bh_fdr(p_values: list[float | None], family_size: int) -> list[float | None]:
    """BH-FDR；族大小固定（16），不因批次缩小。"""
    indexed = [(i, p) for i, p in enumerate(p_values) if p is not None]
    if not indexed:
        return [None for _ in p_values]
    indexed.sort(key=lambda item: item[1])
    m = max(int(family_size), len(indexed))
    adjusted: dict[int, float] = {}
    running = 1.0
    for rank in range(len(indexed), 0, -1):
        i, p = indexed[rank - 1]
        value = min(1.0, p * m / rank)
        running = min(running, value)
        adjusted[i] = round(running, 6)
    return [adjusted.get(i) for i in range(len(p_values))]


def verdict_of(r: float | None, p_fdr: float | None, n_eff: int, cycles: int, cfg: dict) -> str:
    """判定：独立周期 < 8 → insufficient_n；n_eff < 120 封顶（不得 candidate）。

    n_eff 过小（AR(1) 校正后不足 4）时 p 无法计算，但仍属「有效样本不足」，
    不得落成 not_run（not_run 只表示数据源缺失 / 未跑批）。
    """
    if cycles < int(cfg.get("min_independent_cycles", 8)):
        return "insufficient_n"
    if n_eff < int(cfg.get("min_eff_n", 120)):
        return "insufficient_n"
    if r is None or p_fdr is None:
        return "not_run"
    if (
        abs(r) >= float(cfg.get("r_threshold", 0.3))
        and p_fdr < float(cfg.get("alpha", 0.05))
        and n_eff >= int(cfg.get("min_eff_n", 120))
        and cycles >= int(cfg.get("min_independent_cycles", 8))
    ):
        return "candidate"
    return "no_robust_evidence"


def _hypotheses(params: dict) -> list[dict]:
    cfg = params["comparison"]
    out = []
    for mapping in params["mappings"]:
        options = [o["option"] for o in mapping.get("period_options") or []] or [None]
        for option in options:
            for lag in cfg["lag_months"]:
                out.append(
                    {"mapping_id": mapping["id"], "period_option": option, "lag_months": lag}
                )
    return out


def prereg_sha256(params: dict) -> str:
    payload = json.dumps(
        _hypotheses(params), sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _lagged_pairs(
    astro: dict[str, float], eco: dict[str, float], lag: int
) -> tuple[list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []
    astro_index = {month_index(m): v for m, v in astro.items() if month_index(m) is not None}
    for month, value in eco.items():
        idx = month_index(month)
        if idx is None:
            continue
        astro_value = astro_index.get(idx + lag)
        if astro_value is None:
            continue
        xs.append(float(value))
        ys.append(float(astro_value))
    return xs, ys


def build_comparison(
    params: dict,
    monthly: dict[str, dict],
    economic: dict[str, dict] | None,
    oni: dict[str, float] | None = None,
) -> dict:
    cfg = params["comparison"]
    economic = economic or {}
    # 13 月平滑：优先 NOAA smoothed_ssn（已滤 -1），缺失月份用 ssn 居中滑窗补算（不插值、不填洞）
    astro_ssn = smooth13(monthly, int(params.get("smoothing_months", 13)))
    astro_oni = dict(oni or {})
    if not astro_oni:
        astro_oni = {m: v["oni"] for m, v in monthly.items() if v.get("oni") is not None}

    results: list[dict] = []
    for mapping in params["mappings"]:
        options = [o["option"] for o in mapping.get("period_options") or []] or [None]
        cycles = int(mapping.get("sample_cycles") or 0)
        for option in options:
            for lag in cfg["lag_months"]:
                base = {
                    "mapping_id": mapping["id"],
                    "period_option": option,
                    "layer": mapping["economic_layer"],
                    "lag_months": lag,
                    "n": 0,
                    "n_eff": 0,
                    "independent_cycles": cycles,
                    "r_pearson": None,
                    "r_spearman": None,
                    "p_raw": None,
                    "p_fdr": None,
                    "verdict": "not_run",
                }
                if cycles < int(cfg.get("min_independent_cycles", 8)):
                    base["verdict"] = "insufficient_n"
                    results.append(base)
                    continue
                if mapping["id"] == "M3":
                    astro = astro_ssn
                elif mapping["id"] == "M4":
                    astro = astro_oni
                else:
                    astro = {}
                eco = economic.get(mapping["economic_layer"]) or {}
                if not astro or not eco:
                    base["verdict"] = "not_run"
                    results.append(base)
                    continue
                xs, ys = _lagged_pairs(astro, eco, int(lag))
                if len(xs) < 12:
                    base["n"] = len(xs)
                    base["verdict"] = "not_run"
                    results.append(base)
                    continue
                n_eff = effective_n(ys)
                r_p = _pearson(xs, ys)
                r_s = _spearman(xs, ys)
                p_raw = _p_from_fisher(r_s, n_eff)
                base.update(
                    {
                        "n": len(xs),
                        "n_eff": n_eff,
                        "r_pearson": round(r_p, 4) if r_p is not None else None,
                        "r_spearman": round(r_s, 4) if r_s is not None else None,
                        "p_raw": p_raw,
                    }
                )
                results.append(base)

    adjusted = bh_fdr([r["p_raw"] for r in results], int(cfg.get("fdr_family_size", 16)))
    for row, p_fdr in zip(results, adjusted, strict=False):
        row["p_fdr"] = p_fdr
        if row["r_spearman"] is None and row["n"] == 0:
            # 数据源缺失 / 未跑批：保持 not_run，不得被「有效样本不足」覆盖
            continue
        row["verdict"] = verdict_of(
            row["r_spearman"], p_fdr, row["n_eff"], row["independent_cycles"], cfg
        )

    candidates = [r for r in results if r["verdict"] == "candidate"]
    ran = [r for r in results if r["r_spearman"] is not None]
    insufficient = [r for r in results if r["verdict"] == "insufficient_n"]
    if candidates:
        overall_verdict = "candidate"
    elif ran:
        overall_verdict = "no_robust_evidence"
    elif insufficient:
        overall_verdict = "insufficient_n"
    else:
        overall_verdict = "not_run"

    return {
        "method": {
            "alignment": cfg.get("alignment"),
            "normalization": cfg.get("normalization"),
            "metrics": cfg.get("metrics"),
            "primary_metric": cfg.get("primary_metric"),
            "lag_months": cfg.get("lag_months"),
            "fdr": cfg.get("fdr"),
            "fdr_family_size": cfg.get("fdr_family_size"),
            "alpha": cfg.get("alpha"),
            "r_threshold": cfg.get("r_threshold"),
            "min_eff_n": cfg.get("min_eff_n"),
            "min_independent_cycles": cfg.get("min_independent_cycles"),
            "n_eff_method": cfg.get("n_eff_method"),
            "p_method": "fisher_z",
            "preregistered": cfg.get("preregistered"),
            "prereg_id": cfg.get("prereg_id"),
            "prereg_sha256": prereg_sha256(params),
            "prereg_canonicalization": cfg.get("prereg_canonicalization"),
        },
        "mappings": params["mappings"],
        "results": results,
        "overall": {
            "candidates": len(candidates),
            "verdict": overall_verdict,
            "excluded_mappings": sorted({r["mapping_id"] for r in insufficient}),
            "fdr_family_kept": cfg.get("fdr_family_size"),
            "note": "只做证伪：candidate 也只能表述为「候选假设，待外部数据复现」；不得写成相关/驱动/可预测。",
        },
        "verdict_levels": list(VERDICT_LEVELS),
        "verdict_rules": {
            "candidate": "|r| >= 0.30 且 p_fdr < 0.05 且 n_eff >= 120 且 independent_cycles >= 8",
            "insufficient_n": "independent_cycles < 8（不跑回归）或 n_eff < 120（封顶，不得 candidate）",
            "not_run": "数据源缺失 / 预注册缺失 / 未跑批",
            "no_robust_evidence": "已跑且过样本门槛，但未达 candidate",
        },
        "limitations": [
            "ENSO / 火山 / 气溶胶未控制",
            "M1 太阳活动长周期重建序列数据源待接入（period_option 两口径并存，disputed=true）",
            "M2 Hale 极性主源待接入（WSO 许可未确认前不得接入）",
            "相关性不构成因果；样本门槛（独立周期 ≥ 8 且 n_eff ≥ 120）通常导致 insufficient_n",
        ],
    }


# ── 组装产物 ──────────────────────────────────────────────────────


def _stale_days(last_month: str | None, now: datetime) -> int:
    idx = month_index(last_month or "")
    if idx is None:
        return 0
    end = datetime(idx // 12, idx % 12 + 1, 28, tzinfo=timezone.utc)
    return max(0, (now - end).days)


def build_solar_block(
    params: dict,
    snapshot: dict,
    snapshot_path: str | None = None,
    economic: dict[str, dict] | None = None,
    now: datetime | None = None,
    oni: dict[str, float] | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    data = params.get("data") or {}
    monthly = normalize_observations(snapshot.get("observations") or [])
    smoothed = smooth13(monthly, int(params.get("smoothing_months", 13)))
    keys = sorted(smoothed)
    cycles = detect_cycles(smoothed, params)
    current = current_cycle(smoothed, cycles, params)
    forecast = forecast_check(params, current)

    peak_points = (
        {c["peak"] for c in cycles} | {c["start"] for c in cycles} | {c["end"] for c in cycles}
    )
    smoothed_points = [{"t": m, "v": round(smoothed[m], 1)} for m in keys]
    forced = {i for i, p in enumerate(smoothed_points) if p["t"] in peak_points}
    monthly_points = [
        {"t": m, "v": round(monthly[m]["ssn"], 1)}
        for m in sorted(monthly)
        if monthly[m].get("ssn") is not None
    ]
    f107_points = [
        {"t": m, "v": round(monthly[m]["f107"], 1)}
        for m in sorted(monthly)
        if monthly[m].get("f107") is not None
    ]

    preliminary = int(params.get("preliminary_months", 6))
    prelim_from = month_str(month_index(keys[-1]) - preliminary + 1) if keys else None

    meta = snapshot.get("meta") or {}
    retrieved_at = meta.get("retrieved_at") or now.isoformat()
    return {
        "schema": SCHEMA,
        "data_source": data.get("data_source"),
        "source_url": data.get("source_url"),
        "license": data.get("license"),
        "attribution": data.get("attribution"),
        "series_version": meta.get("series_version") or data.get("series_version"),
        "retrieved_at": retrieved_at,
        "snapshot_path": snapshot_path,
        "data_cutoff": keys[-1] if keys else None,
        "stale_days": _stale_days(keys[-1] if keys else None, now),
        "preliminary_months": preliminary,
        "preliminary": {"from": prelim_from, "to": keys[-1] if keys else None},
        "current_cycle": current,
        "series": {
            "monthly": downsample(monthly_points, int(params.get("downsample_target", 600))),
            "smoothed": downsample(
                smoothed_points, int(params.get("downsample_target", 600)), forced
            ),
            "f107": downsample(f107_points, int(params.get("downsample_target", 600))),
            "downsample": {
                "target_points": int(params.get("downsample_target", 600)),
                "method": "decimate_keep_extrema",
            },
        },
        "cycles": cycles,
        "grand_minima": params.get("grand_minima") or [],
        "forecast_check": forecast,
        "comparison": build_comparison(params, monthly, economic, oni),
        "direction": None,
        "counts_weight": False,
        "degraded": None,
    }


def degrade_block(params: dict, reason: str, now: datetime | None = None) -> dict:
    data = params.get("data") or {}
    cfg = params.get("comparison") or {}
    return {
        "schema": SCHEMA,
        "data_source": data.get("data_source"),
        "source_url": data.get("source_url"),
        "license": data.get("license"),
        "attribution": data.get("attribution"),
        "series_version": data.get("series_version"),
        "retrieved_at": None,
        "snapshot_path": None,
        "data_cutoff": None,
        "stale_days": None,
        "preliminary_months": int(params.get("preliminary_months", 6)),
        "preliminary": {"from": None, "to": None},
        "current_cycle": None,
        "series": {
            "monthly": [],
            "smoothed": [],
            "f107": [],
            "downsample": {"target_points": None, "method": None},
        },
        "cycles": [],
        "grand_minima": params.get("grand_minima") or [],
        "forecast_check": None,
        "comparison": {
            "method": {
                "alignment": cfg.get("alignment"),
                "fdr": cfg.get("fdr"),
                "fdr_family_size": cfg.get("fdr_family_size"),
                "alpha": cfg.get("alpha"),
                "preregistered": cfg.get("preregistered"),
                "prereg_id": cfg.get("prereg_id"),
                "prereg_sha256": prereg_sha256(params),
            },
            "mappings": params.get("mappings") or [],
            "results": [],
            "overall": {
                "candidates": 0,
                "verdict": "not_run",
                "excluded_mappings": [],
                "fdr_family_kept": cfg.get("fdr_family_size"),
            },
            "verdict_levels": list(VERDICT_LEVELS),
            "verdict_rules": {},
            "limitations": [],
        },
        "direction": None,
        "counts_weight": False,
        "degraded": reason,
    }


def load_dal_series(dal_path, series_id: str, metric_name: str = "value") -> dict[str, float]:
    """只读 19 DAL mm_metrics → {"YYYY-MM": value}；失败返回空（不抛错）。"""
    path = Path(dal_path)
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
            (series_id, metric_name),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    out: dict[str, float] = {}
    for ts, value in rows:
        if value is None:
            continue
        try:
            month = datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m")
        except (TypeError, ValueError, OSError):
            continue
        out[month] = float(value)
    return out


def load_economic(params: dict, dal_path=None) -> dict[str, dict]:
    mapping = params.get("economic_series") or {}
    out: dict[str, dict] = {}
    for layer, series_id in mapping.items():
        series = load_dal_series(dal_path or DEFAULT_DAL, series_id)
        if series:
            out[layer] = series
    return out


def run(raw_dir=None, out_path=None, params_path=None, dal_path=None, oni_dir=None) -> int:
    params = load_params(params_path)
    snapshot, snapshot_path = load_snapshot(raw_dir)
    if not snapshot:
        block = degrade_block(params, "data_not_collected")
    else:
        economic = load_economic(params, dal_path)
        oni = load_oni(oni_dir)
        block = build_solar_block(params, snapshot, snapshot_path, economic, oni=oni)
    atomic_write_json(out_path or DEFAULT_OUT, {"solar": block})
    print(
        f"[p1c_solar] degraded={block.get('degraded')} cutoff={block.get('data_cutoff')} "
        f"cycles={len(block.get('cycles') or [])} out={out_path or DEFAULT_OUT}",
        flush=True,
    )
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="太阳黑子引擎（NOAA 快照 → solar_cycle.json）")
    parser.add_argument("--raw-dir", default=None, help="raw 快照目录")
    parser.add_argument("--out", default=None, help="产物路径")
    parser.add_argument("--params", default=None, help="参数文件")
    parser.add_argument("--dal", default=None, help="mm_metrics SQLite 路径（只读）")
    parser.add_argument("--oni-dir", default=None, help="ONI 快照目录（NOAA CPC）")
    args = parser.parse_args(argv)
    try:
        return run(args.raw_dir, args.out, args.params, args.dal, args.oni_dir)
    except Exception as exc:  # noqa: BLE001 — fail-open：黑子失败不得影响三线
        print(f"[p1c_solar] fail-open: {type(exc).__name__}: {exc}", flush=True)
        try:
            params = load_params(args.params)
            atomic_write_json(
                args.out or DEFAULT_OUT,
                {"solar": degrade_block(params, f"engine_error:{type(exc).__name__}")},
            )
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
