#!/usr/bin/env python3
"""23域路径-阻力-置信度只读可视化诊断（Phase 1 扩展版）.

目标：
1. 用真实 K 线数据验证“路径发现 / 最小阻力 / 置信度”的核心逻辑是否成立；
2. 扩展候选路径集：技术路径 + 趋势通道 + 模型路径 + shadow 方向路径；
3. 修正最小阻力：把趋势连续性作为奖励，避免过度偏向均值回归；
4. 多标的验证：BTC / ETH / SOL 同口径汇总。

设计原则：
- 所有候选路径在 origin t 只使用 <= t 的数据；未来数据仅用于事后评估；
- 平滑与特征计算保持对源价格的贴合，不做幅值裁剪或伪造波动；
- 图表只能由本脚本计算出的真实结果生成，不允许模板/默认值补齐；
- 不修改生产状态、不替换模型、不写生产库。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

# 诊断进程内启用模型推理；仅影响本只读脚本，不修改生产配置文件。
os.environ.setdefault("ENABLE_NEURAL_SDE", "1")
os.environ.setdefault("ENABLE_MOE_SOFT_ROUTING", "1")

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA_DIR = ROOT.parent / "11-易经推理系统/scripts/data/klines"
SHADOW_PATH = ROOT / "dreambuddy_evolution" / "gene_data" / "dr_direction_shadow.jsonl"
REPORT_DIR = ROOT / "reports" / "20261205_path_diagnostics"

LOOKBACK = 96
HORIZON = 20
STEP = 24
ROLLING_CONFIDENCE = 50
MODEL_PATHS = 24
SHADOW_TOLERANCE_SEC = 2 * 3600

np.random.seed(7)


@dataclass
class OriginRecord:
    origin_index: int
    origin_ts: str
    close: float
    selected: str
    candidates: list[str]
    selected_similarity: float
    oracle_similarity: float
    v1_selected: str
    v1_selected_similarity: float
    selected_direction_hit: int | None
    selected_future_return: float | None
    selected_kinematic_resistance: float
    rolling_confidence: float | None
    path_similarity_by_candidate: dict[str, float]
    kinematic_resistance_by_candidate: dict[str, float]


def load_price_series(csv_path: Path) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    df = df.dropna(subset=["timestamp", "close"]).sort_values("timestamp").reset_index(drop=True)
    df["close"] = df["close"].astype(float)
    return df[["timestamp", "close"]]


def load_shadow_directions(shadow_path: Path) -> list[tuple[pd.Timestamp, int]]:
    if not shadow_path.exists():
        return []
    rows: list[tuple[pd.Timestamp, int]] = []
    for line in shadow_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = obj.get("ts")
        direction = obj.get("path_dir") or obj.get("forecast_dir")
        if not isinstance(ts, (int, float)) or direction not in {"long", "short"}:
            continue
        rows.append((pd.to_datetime(ts, unit="s", utc=True), 1 if direction == "long" else -1))
    rows.sort(key=lambda x: x[0])
    return rows


def rolling_regression_slope(y: np.ndarray, window: int) -> np.ndarray:
    x = np.arange(window, dtype=float)
    x_mean = x.mean()
    denom = float(np.sum((x - x_mean) ** 2))
    slope = np.full(len(y), np.nan, dtype=float)
    for i in range(window - 1, len(y)):
        seg = y[i - window + 1 : i + 1]
        if np.std(seg) < 1e-12:
            slope[i] = 0.0
            continue
        slope[i] = float(np.sum((x - x_mean) * (seg - seg.mean())) / denom)
    return slope


def compute_features(df: pd.DataFrame) -> pd.DataFrame:
    close = df["close"].to_numpy(dtype=float)
    out = df.copy()
    out["smooth_close"] = pd.Series(close).ewm(span=12, adjust=False).mean().to_numpy()
    out["ma20"] = pd.Series(close).rolling(20, min_periods=20).mean().to_numpy()
    out["ma50"] = pd.Series(close).rolling(50, min_periods=50).mean().to_numpy()
    out["ema12"] = pd.Series(close).ewm(span=12, adjust=False).mean().to_numpy()
    out["ema26"] = pd.Series(close).ewm(span=26, adjust=False).mean().to_numpy()
    out["slope"] = rolling_regression_slope(out["smooth_close"].to_numpy(), 12)
    out["velocity"] = out["slope"].to_numpy()
    out["acceleration"] = np.concatenate([[np.nan], np.diff(out["slope"].to_numpy())])
    vel = out["velocity"].to_numpy()
    out["curvature"] = np.concatenate([[np.nan, np.nan], np.diff(vel, n=2)])
    return out


def trend_channel_info(
    features: pd.DataFrame, t: int, lookback: int
) -> dict[str, float | np.ndarray]:
    past_idx = np.arange(t - lookback + 1, t + 1)
    y = features.loc[past_idx, "close"].to_numpy(dtype=float)
    x = past_idx.astype(float)
    if np.std(y) > 1e-12:
        coef = np.polyfit(x, y, 1)
    else:
        coef = np.array([0.0, float(y[-1])])
    fitted = np.polyval(coef, x)
    residual_std = float(np.std(y - fitted))
    future = np.arange(t + 1, t + 1 + HORIZON)
    projection = np.polyval(coef, future)
    return {
        "slope": float(coef[0]),
        "intercept": float(coef[1]),
        "residual_std": residual_std,
        "projection": projection,
        "future": future,
    }


def shadow_path_at(
    features: pd.DataFrame, t: int, horizon: int, shadow_rows: list[tuple[pd.Timestamp, int]]
) -> np.ndarray | None:
    if not shadow_rows:
        return None
    ts = features.loc[t, "timestamp"]
    best = None
    best_dt = None
    for shadow_ts, direction in shadow_rows:
        dt = abs((shadow_ts - ts).total_seconds())
        if dt <= SHADOW_TOLERANCE_SEC and (best_dt is None or dt < best_dt):
            best = direction
            best_dt = dt
    if best is None:
        return None
    p0 = float(features.loc[t, "close"])
    recent_ret = np.diff(features.loc[t - 23 : t + 1, "close"].to_numpy(dtype=float))
    step = float(np.mean(np.abs(recent_ret))) if len(recent_ret) else p0 * 0.001
    return p0 + np.cumsum(np.full(horizon, best * step))


def model_path_at(
    features: pd.DataFrame, t: int, horizon: int, context: dict | None
) -> np.ndarray | None:
    if not context or not context.get("enable_model"):
        return None
    solver = context.get("solver")
    if solver is None:
        return None
    p0 = float(features.loc[t, "close"])
    recent_ret = np.diff(features.loc[t - 47 : t + 1, "close"].to_numpy(dtype=float))
    vol = float(np.std(recent_ret)) if len(recent_ret) else p0 * 0.01
    try:
        paths = solver.neural_sde_forecast(
            np.array([p0, vol]), horizon, n_paths=int(context.get("model_paths", MODEL_PATHS))
        )
    except Exception:
        return None
    if getattr(solver, "_sde_backend_used", "") not in {"torchsde", "euler_maruyama"}:
        return None
    if paths is None or len(paths.shape) != 2 or paths.shape[1] < horizon + 1:
        return None
    return paths[:, 1 : horizon + 1].mean(axis=0)


def candidate_paths(
    features: pd.DataFrame, t: int, horizon: int, lookback: int, context: dict | None = None
) -> dict[str, np.ndarray]:
    p0 = float(features.loc[t, "close"])
    future = np.arange(t + 1, t + 1 + horizon)
    past_idx = np.arange(t - lookback + 1, t + 1)
    channel = trend_channel_info(features, t, lookback)
    width = max(float(channel["residual_std"]), p0 * 0.005)
    projection = np.asarray(channel["projection"], dtype=float)

    y = features.loc[past_idx, "smooth_close"].to_numpy(dtype=float)
    x = past_idx.astype(float)
    coef = np.polyfit(x, y, 1) if np.std(y) > 1e-12 else np.array([0.0, y[-1]])
    linear = np.polyval(coef, future)

    y_ema = features.loc[past_idx[-12:], "ema12"].to_numpy(dtype=float)
    x_ema = past_idx[-12:].astype(float)
    ema_coef = np.polyfit(x_ema, y_ema, 1) if np.std(y_ema) > 1e-12 else np.array([0.0, y_ema[-1]])
    ema_trend = np.polyval(ema_coef, future)

    returns = np.diff(features.loc[past_idx[-24:], "close"].to_numpy(dtype=float))
    drift = float(np.mean(returns)) if len(returns) else 0.0
    momentum = p0 + np.cumsum(np.full(horizon, drift))

    ma50 = features.loc[t, "ma50"]
    target = float(ma50) if np.isfinite(ma50) else p0
    mean_revert = np.linspace(p0, target, horizon + 1)[1:]

    flat = np.full(horizon, p0)

    candidates = {
        "linear_trend": linear,
        "ema_trend": ema_trend,
        "momentum": momentum,
        "mean_revert": mean_revert,
        "flat": flat,
        "channel_upper": projection + width,
        "channel_lower": projection - width,
    }
    shadow = shadow_path_at(features, t, horizon, context.get("shadow_rows", []) if context else [])
    if shadow is not None:
        candidates["shadow_direction"] = shadow
    model = model_path_at(features, t, horizon, context)
    if model is not None:
        candidates["model_neural_sde"] = model
    return candidates


def safe_corr(a: np.ndarray, b: np.ndarray) -> float:
    if np.std(a) < 1e-12 or np.std(b) < 1e-12:
        return 0.0
    c = np.corrcoef(a, b)[0, 1]
    return 0.0 if np.isnan(c) else float(c)


def path_similarity(
    candidate: np.ndarray, realized: np.ndarray, p0: float
) -> tuple[float, dict[str, float]]:
    scale = max(abs(realized[-1] - p0), p0 * 0.01, np.ptp(realized), 1e-9)
    corr = safe_corr(candidate, realized)
    endpoint_align = float(np.clip(1.0 - abs(candidate[-1] - realized[-1]) / scale, 0.0, 1.0))
    cand_slope = float(np.polyfit(np.arange(len(candidate)), candidate, 1)[0])
    real_slope = float(np.polyfit(np.arange(len(realized)), realized, 1)[0])
    slope_align = float(np.clip(1.0 - abs(cand_slope - real_slope) / (scale + 1e-9), 0.0, 1.0))
    cand_acc = np.mean(np.abs(np.diff(candidate, n=2))) if len(candidate) >= 3 else 0.0
    real_acc = np.mean(np.abs(np.diff(realized, n=2))) if len(realized) >= 3 else 0.0
    curvature_match = float(np.clip(1.0 - abs(cand_acc - real_acc) / (scale + 1e-9), 0.0, 1.0))
    direction = 1 if (candidate[-1] - p0) * (realized[-1] - p0) > 0 else 0
    if candidate[-1] == p0 or realized[-1] == p0:
        direction = 0
    comps = {
        "correlation": round((corr + 1.0) / 2.0, 6),
        "endpoint_alignment": round(endpoint_align, 6),
        "slope_alignment": round(slope_align, 6),
        "curvature_match": round(curvature_match, 6),
        "direction_hit": float(direction),
    }
    score = (
        0.35 * comps["correlation"]
        + 0.25 * comps["endpoint_alignment"]
        + 0.20 * comps["slope_alignment"]
        + 0.10 * comps["curvature_match"]
        + 0.10 * comps["direction_hit"]
    )
    return round(float(score), 6), comps


def kinematic_resistance_v1(
    features: pd.DataFrame, t: int, candidate: np.ndarray, p0: float
) -> float:
    recent_ret = np.diff(features.loc[t - 23 : t + 1, "close"].to_numpy(dtype=float))
    vol = float(np.std(recent_ret)) if len(recent_ret) else 0.0
    cand_slope = float(np.polyfit(np.arange(len(candidate)), candidate, 1)[0])
    cand_acc = np.mean(np.abs(np.diff(candidate, n=2))) if len(candidate) >= 3 else 0.0
    ema_slope = features.loc[t, "slope"] if np.isfinite(features.loc[t, "slope"]) else 0.0
    ma50 = features.loc[t, "ma50"]
    target = float(ma50) if np.isfinite(ma50) else p0
    scale = max(p0 * 0.01, vol, 1e-9)
    comps = {
        "slope_break": float(np.clip(abs(cand_slope - ema_slope) / scale, 0.0, 1.0)),
        "acceleration": float(np.clip(cand_acc / scale, 0.0, 1.0)),
        "trend_deviation": float(np.clip(abs(candidate[-1] - target) / scale, 0.0, 1.0)),
        "volatility": float(np.clip(vol / max(p0 * 0.02, 1e-9), 0.0, 1.0)),
    }
    score = (
        0.35 * comps["slope_break"]
        + 0.25 * comps["acceleration"]
        + 0.20 * comps["trend_deviation"]
        + 0.20 * comps["volatility"]
    )
    return round(float(np.clip(score, 0.0, 1.0)), 6)


def kinematic_resistance_v2(
    features: pd.DataFrame, t: int, candidate: np.ndarray, p0: float, channel: dict
) -> tuple[float, dict[str, float]]:
    recent_ret = np.diff(features.loc[t - 23 : t + 1, "close"].to_numpy(dtype=float))
    vol = float(np.std(recent_ret)) if len(recent_ret) else 0.0
    cand_slope = float(np.polyfit(np.arange(len(candidate)), candidate, 1)[0])
    cand_acc = np.mean(np.abs(np.diff(candidate, n=2))) if len(candidate) >= 3 else 0.0
    cand_curv = np.std(np.diff(candidate, n=2)) if len(candidate) >= 3 else 0.0
    recent_slope = float(channel["slope"])
    residual_std = max(float(channel["residual_std"]), 1e-9)
    scale = max(p0 * 0.01, vol, residual_std, 1e-9)
    projection = np.asarray(channel["projection"], dtype=float)
    channel_break = float(np.max(np.abs(candidate - projection)) / max(residual_std * 2.0, scale))

    if abs(recent_slope) > 1e-12 and np.sign(cand_slope) == np.sign(recent_slope):
        trend_continuity = float(np.clip(abs(cand_slope) / abs(recent_slope), 0.0, 1.0))
    else:
        trend_continuity = 0.0

    comps = {
        "slope_break": float(np.clip(abs(cand_slope - recent_slope) / scale, 0.0, 1.0)),
        "acceleration": float(np.clip(cand_acc / scale, 0.0, 1.0)),
        "curvature": float(np.clip(cand_curv / scale, 0.0, 1.0)),
        "channel_break": float(np.clip(channel_break, 0.0, 1.0)),
        "volatility": float(np.clip(vol / max(p0 * 0.02, 1e-9), 0.0, 1.0)),
        "trend_continuity_reward": round(trend_continuity, 6),
    }
    penalty = (
        0.22 * comps["slope_break"]
        + 0.20 * comps["acceleration"]
        + 0.18 * comps["curvature"]
        + 0.20 * comps["channel_break"]
        + 0.20 * comps["volatility"]
    )
    score = penalty - 0.35 * trend_continuity
    return round(float(np.clip(score, 0.0, 1.0)), 6), {k: round(v, 6) for k, v in comps.items()}


def spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 5 or np.std(a) < 1e-12 or np.std(b) < 1e-12:
        return None
    return round(float(pd.Series(a).corr(pd.Series(b), method="spearman")), 6)


def run_experiment(
    features: pd.DataFrame,
    lookback: int,
    horizon: int,
    step: int,
    rolling_conf: int,
    context: dict | None = None,
) -> tuple[list[OriginRecord], dict]:
    close = features["close"].to_numpy(dtype=float)
    n = len(features)
    records: list[OriginRecord] = []
    selected_hits: list[int] = []
    availability = {"shadow_direction": 0, "model_neural_sde": 0}
    for t in range(lookback - 1, n - horizon, step):
        p0 = float(close[t])
        realized = close[t + 1 : t + 1 + horizon]
        channel = trend_channel_info(features, t, lookback)
        candidates = candidate_paths(features, t, horizon, lookback, context)
        if "shadow_direction" in candidates:
            availability["shadow_direction"] += 1
        if "model_neural_sde" in candidates:
            availability["model_neural_sde"] += 1
        sim = {name: path_similarity(path, realized, p0)[0] for name, path in candidates.items()}
        kin_v2 = {
            name: kinematic_resistance_v2(features, t, path, p0, channel)[0]
            for name, path in candidates.items()
        }
        kin_v1 = {
            name: kinematic_resistance_v1(features, t, path, p0)
            for name, path in candidates.items()
        }
        selected = min(kin_v2, key=kin_v2.get)
        v1_selected = min(kin_v1, key=kin_v1.get)
        oracle = max(sim, key=sim.get)
        sel_dir = (
            None if candidates[selected][-1] == p0 else int(np.sign(candidates[selected][-1] - p0))
        )
        actual_dir = None if realized[-1] == p0 else int(np.sign(realized[-1] - p0))
        hit = None if sel_dir is None or actual_dir is None else int(sel_dir == actual_dir)
        if hit is not None:
            selected_hits.append(hit)
        rolling_confidence = (
            round(float(np.mean(selected_hits[-rolling_conf:])), 6)
            if len(selected_hits) >= 10
            else None
        )
        records.append(
            OriginRecord(
                origin_index=int(t),
                origin_ts=str(features.loc[t, "timestamp"]),
                close=p0,
                selected=selected,
                candidates=list(candidates),
                selected_similarity=sim[selected],
                oracle_similarity=sim[oracle],
                v1_selected=v1_selected,
                v1_selected_similarity=sim[v1_selected],
                selected_direction_hit=hit,
                selected_future_return=round(float(realized[-1] / p0 - 1.0), 8) if p0 else None,
                selected_kinematic_resistance=kin_v2[selected],
                rolling_confidence=rolling_confidence,
                path_similarity_by_candidate=sim,
                kinematic_resistance_by_candidate=kin_v2,
            )
        )
    return records, {
        "lookback": lookback,
        "horizon": horizon,
        "step": step,
        "rolling_confidence": rolling_conf,
        "resistance_version": "v2_trend_continuity",
        "candidate_availability": availability,
    }


def summarize(records: list[OriginRecord]) -> dict:
    valid = [r for r in records if r.selected_direction_hit is not None]
    with_conf = [
        r
        for r in records
        if r.rolling_confidence is not None and r.selected_future_return is not None
    ]
    if with_conf:
        with_conf_sorted = sorted(with_conf, key=lambda r: r.rolling_confidence)
        q = max(1, len(with_conf_sorted) // 5)
        bottom = with_conf_sorted[:q]
        top = with_conf_sorted[-q:]
        conf_spread_hit = round(
            float(
                np.mean(
                    [r.selected_direction_hit for r in top if r.selected_direction_hit is not None]
                )
            )
            - float(
                np.mean(
                    [
                        r.selected_direction_hit
                        for r in bottom
                        if r.selected_direction_hit is not None
                    ]
                )
            ),
            6,
        )
        conf_spread_ret = round(
            float(np.mean([r.selected_future_return for r in top]))
            - float(np.mean([r.selected_future_return for r in bottom])),
            8,
        )
    else:
        conf_spread_hit = None
        conf_spread_ret = None
    candidate_similarity_samples: dict[str, list[float]] = {}
    for r in records:
        for name, value in r.path_similarity_by_candidate.items():
            candidate_similarity_samples.setdefault(name, []).append(value)
    candidate_mean_similarity = {
        name: round(float(np.mean(values)), 6)
        for name, values in sorted(candidate_similarity_samples.items())
    }
    return {
        "n_origins": len(records),
        "candidate_mean_similarity": candidate_mean_similarity,
        "mean_selected_similarity": round(
            float(np.mean([r.selected_similarity for r in records])), 6
        ),
        "mean_v1_selected_similarity": round(
            float(np.mean([r.v1_selected_similarity for r in records])), 6
        ),
        "mean_oracle_similarity": round(float(np.mean([r.oracle_similarity for r in records])), 6),
        "selected_direction_hit_rate": (
            round(float(np.mean([r.selected_direction_hit for r in valid])), 6) if valid else None
        ),
        "corr_resistance_similarity": spearman(
            [r.selected_kinematic_resistance for r in records],
            [r.selected_similarity for r in records],
        ),
        "corr_confidence_future_return": spearman(
            [r.rolling_confidence for r in with_conf], [r.selected_future_return for r in with_conf]
        ),
        "confidence_top_bottom_hit_spread": conf_spread_hit,
        "confidence_top_bottom_return_spread": conf_spread_ret,
        "candidate_selection_counts": _counts([r.selected for r in records]),
        "v1_candidate_selection_counts": _counts([r.v1_selected for r in records]),
    }


def _counts(values: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def plot_recent_paths(
    features: pd.DataFrame, records: list[OriginRecord], out: Path, context: dict | None = None
) -> None:
    recent = features.tail(240).copy()
    fig, ax = plt.subplots(figsize=(13, 6))
    ax.plot(recent["timestamp"], recent["close"], label="close", color="black", lw=1.2)
    ax.plot(
        recent["timestamp"], recent["smooth_close"], label="smooth(EMA12)", color="tab:blue", lw=1.0
    )
    ax.plot(
        recent["timestamp"], recent["ma20"], label="MA20", color="tab:orange", lw=0.9, alpha=0.8
    )
    ax.plot(recent["timestamp"], recent["ma50"], label="MA50", color="tab:green", lw=0.9, alpha=0.8)
    start_idx = int(recent.index[0])
    colors = {
        "linear_trend": "tab:red",
        "ema_trend": "tab:purple",
        "momentum": "tab:brown",
        "mean_revert": "tab:gray",
        "flat": "tab:cyan",
        "channel_upper": "tab:olive",
        "channel_lower": "tab:pink",
        "shadow_direction": "tab:orange",
        "model_neural_sde": "tab:blue",
    }
    for r in records:
        if r.origin_index < start_idx:
            continue
        t = r.origin_index
        future_idx = np.arange(t + 1, t + 1 + HORIZON)
        if future_idx[-1] >= len(features):
            continue
        cands = candidate_paths(features, t, HORIZON, LOOKBACK, context)
        selected = r.selected
        if selected not in cands:
            continue
        ax.plot(
            features.loc[future_idx, "timestamp"],
            cands[selected],
            color=colors.get(selected, "tab:red"),
            lw=1.5,
            alpha=0.85,
        )
        ax.plot(
            features.loc[future_idx, "timestamp"],
            features.loc[future_idx, "close"],
            color="black",
            lw=1.0,
            alpha=0.30,
        )
    for name, color in colors.items():
        ax.plot([], [], color=color, label=name, lw=1.5)
    ax.set_title("Recent price, smoothed trend, and selected candidate paths")
    ax.set_ylabel("price")
    ax.legend(loc="best", fontsize=7, ncol=2)
    ax.grid(alpha=0.2)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_kinematics(features: pd.DataFrame, out: Path) -> None:
    recent = features.tail(240).copy()
    x = recent["timestamp"]

    def zscore(arr: np.ndarray) -> np.ndarray:
        arr = np.asarray(arr, dtype=float)
        std = np.nanstd(arr)
        return (arr - np.nanmean(arr)) / std if std > 1e-12 else np.zeros_like(arr)

    fig, axes = plt.subplots(3, 1, figsize=(13, 8), sharex=True)
    axes[0].plot(x, zscore(recent["slope"].to_numpy()), color="tab:blue")
    axes[0].set_title("normalized slope")
    axes[1].plot(x, zscore(recent["acceleration"].to_numpy()), color="tab:orange")
    axes[1].set_title("normalized acceleration (slope change)")
    axes[2].plot(x, zscore(recent["curvature"].to_numpy()), color="tab:green")
    axes[2].set_title("normalized curvature")
    for ax in axes:
        ax.grid(alpha=0.2)
        ax.axhline(0, color="black", lw=0.6)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_similarity_ranking(records: list[OriginRecord], out: Path) -> None:
    last = records[-20:]
    idx = np.arange(len(last))
    fig, ax = plt.subplots(figsize=(13, 5))
    ax.bar(
        idx - 0.25,
        [r.selected_similarity for r in last],
        width=0.25,
        label="v2 selected",
        color="tab:blue",
    )
    ax.bar(
        idx,
        [r.v1_selected_similarity for r in last],
        width=0.25,
        label="v1 selected",
        color="tab:orange",
    )
    ax.bar(
        idx + 0.25,
        [r.oracle_similarity for r in last],
        width=0.25,
        label="oracle best",
        color="tab:red",
        alpha=0.7,
    )
    ax.set_title("Path similarity: v2 vs v1 vs oracle (last 20 origins)")
    ax.set_xlabel("origin")
    ax.set_ylabel("similarity")
    ax.set_ylim(0, 1)
    ax.legend()
    ax.grid(alpha=0.2, axis="y")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_confidence_vs_return(records: list[OriginRecord], out: Path) -> None:
    rows = [
        r
        for r in records
        if r.rolling_confidence is not None and r.selected_future_return is not None
    ]
    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    if rows:
        conf = [r.rolling_confidence for r in rows]
        ret = [r.selected_future_return for r in rows]
        axes[0].scatter(conf, ret, alpha=0.55, s=18)
        axes[0].axhline(0, color="black", lw=0.6)
        axes[0].set_title("rolling confidence vs future return")
        axes[0].set_xlabel("confidence")
        axes[0].set_ylabel("future return")
        axes[0].grid(alpha=0.2)
        df = pd.DataFrame(
            {"conf": conf, "ret": ret, "hit": [r.selected_direction_hit for r in rows]}
        )
        df["bucket"] = pd.qcut(df["conf"], q=min(5, df["conf"].nunique()), duplicates="drop")
        grouped = df.groupby("bucket", observed=True).agg(
            mean_ret=("ret", "mean"), hit=("hit", "mean"), n=("ret", "count")
        )
        axes[1].bar(range(len(grouped)), grouped["mean_ret"], color="tab:blue")
        axes[1].set_title("future return by confidence bucket")
        axes[1].set_xlabel("confidence bucket (low -> high)")
        axes[1].set_ylabel("mean future return")
        axes[1].axhline(0, color="black", lw=0.6)
        axes[1].grid(alpha=0.2, axis="y")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_resistance_vs_similarity(records: list[OriginRecord], out: Path) -> None:
    fig, ax = plt.subplots(figsize=(8, 6))
    ax.scatter(
        [r.selected_kinematic_resistance for r in records],
        [r.selected_similarity for r in records],
        alpha=0.5,
        s=18,
    )
    corr = spearman(
        [r.selected_kinematic_resistance for r in records], [r.selected_similarity for r in records]
    )
    ax.set_title(f"kinematic resistance v2 vs realized similarity (Spearman={corr})")
    ax.set_xlabel("selected kinematic resistance v2")
    ax.set_ylabel("realized path similarity")
    ax.grid(alpha=0.2)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def image_base64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def write_symbol_html(symbol_dir: Path, payload: dict, images: dict[str, Path]) -> None:
    img_html = "\n".join(
        f"<h2>{name}</h2><img src='data:image/png;base64,{image_base64(path)}' style='max-width:100%;border:1px solid #ddd'/>"
        for name, path in images.items()
    )
    table = (
        "<table border='1' cellspacing='0' cellpadding='6'>"
        + "".join(
            f"<tr><th>{k}</th><td>{v}</td></tr>"
            for section in ("data_source", "experiment", "summary")
            for k, v in payload[section].items()
        )
        + "</table>"
    )
    html = f"""<!doctype html>
<html lang='zh-CN'>
<head><meta charset='utf-8'><title>{payload['data_source']['symbol']} 路径诊断</title></head>
<body>
<h1>{payload['data_source']['symbol']} 路径-阻力-置信度只读诊断</h1>
<p>生成脚本：scripts/generate_path_diagnostics_report.py。本报告只使用真实 K 线数据与模型只读推理，不修改生产状态。</p>
<h2>指标</h2>{table}
<h2>图表</h2>{img_html}
<p><a href='../index.html'>返回汇总报告</a></p>
</body>
</html>
"""
    (symbol_dir / "index.html").write_text(html, encoding="utf-8")


def write_root_html(report_dir: Path, payloads: list[dict]) -> None:
    rows = []
    for payload in payloads:
        symbol = payload["data_source"]["symbol"]
        summary = payload["summary"]
        rows.append(
            "<tr>"
            f"<td><a href='{symbol}/index.html'>{symbol}</a></td>"
            f"<td>{summary['n_origins']}</td>"
            f"<td>{summary['mean_selected_similarity']}</td>"
            f"<td>{summary['mean_v1_selected_similarity']}</td>"
            f"<td>{summary['mean_oracle_similarity']}</td>"
            f"<td>{summary['selected_direction_hit_rate']}</td>"
            f"<td>{summary['corr_resistance_similarity']}</td>"
            f"<td>{summary['corr_confidence_future_return']}</td>"
            f"<td>{summary['confidence_top_bottom_hit_spread']}</td>"
            f"<td>{summary['confidence_top_bottom_return_spread']}</td>"
            f"<td>{summary['candidate_selection_counts']}</td>"
            "</tr>"
        )
    html = f"""<!doctype html>
<html lang='zh-CN'>
<head><meta charset='utf-8'><title>23域多标的路径诊断汇总</title></head>
<body>
<h1>23域多标的路径-阻力-置信度诊断汇总</h1>
<p>阻力版本：v2_trend_continuity。候选路径集：技术路径 + 趋势通道 + 模型路径 + shadow 方向路径（若可用）。</p>
<table border='1' cellspacing='0' cellpadding='6'>
<tr><th>symbol</th><th>origins</th><th>v2 similarity</th><th>v1 similarity</th><th>oracle</th><th>hit</th><th>res-sim corr</th><th>conf-ret corr</th><th>conf hit spread</th><th>conf ret spread</th><th>selection counts</th></tr>
{''.join(rows)}
</table>
</body>
</html>
"""
    (report_dir / "index.html").write_text(html, encoding="utf-8")


def make_context(enable_model: bool, model_paths: int) -> dict:
    context = {
        "enable_model": enable_model,
        "model_paths": model_paths,
        "shadow_rows": load_shadow_directions(SHADOW_PATH),
        "solver": None,
    }
    if enable_model:
        try:
            from dreambuddy_evolution.engines.sde_solver import SDESolver

            context["solver"] = SDESolver()
        except Exception:
            context["solver"] = None
    return context


def process_symbol(
    symbol: str, data_dir: Path, report_dir: Path, args: argparse.Namespace, context: dict | None
) -> dict:
    csv_path = data_dir / f"{symbol}.csv"
    if not csv_path.exists():
        raise FileNotFoundError(f"missing data file: {csv_path}")
    symbol_dir = report_dir / symbol
    symbol_dir.mkdir(parents=True, exist_ok=True)
    df = load_price_series(csv_path)
    features = compute_features(df)
    records, experiment = run_experiment(
        features, args.lookback, args.horizon, args.step, args.rolling_confidence, context
    )
    summary = summarize(records)
    payload = {
        "data_source": {
            "file": str(csv_path),
            "symbol": symbol,
            "rows": int(len(df)),
            "min_ts": str(df["timestamp"].min()),
            "max_ts": str(df["timestamp"].max()),
        },
        "experiment": experiment,
        "summary": summary,
        "records": [asdict(r) for r in records[-200:]],
    }
    (symbol_dir / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    images = {
        "01_recent_price_and_paths": symbol_dir / "01_recent_price_and_paths.png",
        "02_slope_acceleration_curvature": symbol_dir / "02_slope_acceleration_curvature.png",
        "03_path_similarity_ranking": symbol_dir / "03_path_similarity_ranking.png",
        "04_confidence_vs_return": symbol_dir / "04_confidence_vs_return.png",
        "05_resistance_vs_similarity": symbol_dir / "05_resistance_vs_similarity.png",
    }
    plot_recent_paths(features, records, images["01_recent_price_and_paths"], context)
    plot_kinematics(features, images["02_slope_acceleration_curvature"])
    plot_similarity_ranking(records, images["03_path_similarity_ranking"])
    plot_confidence_vs_return(records, images["04_confidence_vs_return"])
    plot_resistance_vs_similarity(records, images["05_resistance_vs_similarity"])
    write_symbol_html(symbol_dir, payload, images)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", default="BTC_1H,ETH_1H,SOL_1H")
    parser.add_argument("--data-dir", default=str(DATA_DIR))
    parser.add_argument("--out-dir", default=str(REPORT_DIR))
    parser.add_argument("--lookback", type=int, default=LOOKBACK)
    parser.add_argument("--horizon", type=int, default=HORIZON)
    parser.add_argument("--step", type=int, default=STEP)
    parser.add_argument("--rolling-confidence", type=int, default=ROLLING_CONFIDENCE)
    parser.add_argument("--model-paths", type=int, default=MODEL_PATHS)
    parser.add_argument("--disable-model", action="store_true")
    args = parser.parse_args()

    report_dir = Path(args.out_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    context = make_context(enable_model=not args.disable_model, model_paths=args.model_paths)
    payloads = [
        process_symbol(symbol.strip(), Path(args.data_dir), report_dir, args, context)
        for symbol in args.symbols.split(",")
        if symbol.strip()
    ]
    aggregate = {
        "symbols": [p["data_source"]["symbol"] for p in payloads],
        "summaries": {p["data_source"]["symbol"]: p["summary"] for p in payloads},
    }
    (report_dir / "summary.json").write_text(
        json.dumps(aggregate, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_root_html(report_dir, payloads)
    print(
        json.dumps(
            {"report_dir": str(report_dir), "summaries": aggregate["summaries"]},
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
