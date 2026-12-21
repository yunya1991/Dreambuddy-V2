#!/usr/bin/env python3
"""周期实时引擎 · 共享信号核心（唯一实现，供标定脚本与引擎 import）。

只包含可单测的纯函数与只读加载：
  - 参考行判定（SPEC §2.4：timestamp 恰为当月 1 日 00:00）
  - 原生频率网格 + 前向携带 + gap 标记
  - ppy 推断、单 level 选择（§3.2）、MODWT 单层细节、Hilbert 相位/振幅/周期
禁止在此处写产物、写 DAL 或做状态机判定（那些在 cycle_realtime.py）。
"""

from __future__ import annotations

import math
import sqlite3
from pathlib import Path

import numpy as np

PPY_TABLE = (("M", 12, (25, 35)), ("Q", 4, (80, 100)), ("W", 52, (5, 9)), ("D", 252, (0, 3)))


# ── 数据加载（只读） ──────────────────────────────────────────────


def default_dal_path() -> Path:
    import os

    root = Path(os.environ.get("DREAMBUDDY_ROOT") or Path(__file__).resolve().parents[2])
    return Path(
        os.environ.get("DREAMBUDDY_DAL_DB")
        or root / "19-数据访问层" / "data" / "dreambuddy_core.db"
    )


def open_dal(path: Path | str | None = None) -> sqlite3.Connection:
    db = Path(path) if path else default_dal_path()
    if not db.exists():
        raise FileNotFoundError(f"DAL 不存在：{db}")
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def load_rows(
    conn: sqlite3.Connection, series: str, source: str = "fred"
) -> list[tuple[str, float]]:
    """返回 [(YYYY-MM-DDTHH:MM, value)]，按 timestamp 升序；只读。"""
    cur = conn.execute(
        "SELECT timestamp, metric_value FROM mm_metrics "
        "WHERE source=? AND sub_category=? AND metric_name='value' ORDER BY timestamp",
        (source, series),
    )
    out: list[tuple[str, float]] = []
    for ts, value in cur.fetchall():
        if value is None:
            continue
        out.append((_iso(ts), float(value)))
    return out


def _iso(ts: int) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M")


def is_reference_row(iso: str) -> bool:
    """参考行 = 当月 1 日 00:00（SPEC §2.4）。"""
    return len(iso) >= 16 and iso[8:10] == "01" and iso[11:16] == "00:00"


def split_rows(rows: list[tuple[str, float]]) -> tuple[list[tuple[str, float]], int]:
    """→ (参考行, 被剔除的 ingest 快照数)。"""
    ref = [(iso, v) for iso, v in rows if is_reference_row(iso)]
    return ref, len(rows) - len(ref)


# ── 网格与 ppy ───────────────────────────────────────────────────


def infer_ppy(dates: list[str]) -> tuple[str, int]:
    """由**典型观测间隔**推断 (freq_key, ppy)。

    取最小间隔所在频段：缺口会拉大中位数（如季度序列缺 1 期 → 中位 135 天），
    最小间隔对缺口稳健，且参考行已保证每月/每季唯一。
    """
    if len(dates) < 2:
        raise ValueError("样本不足以推断频率")
    from datetime import date

    parsed = [date(int(d[:4]), int(d[5:7]), 1) for d in dates]
    gaps = [(b - a).days for a, b in zip(parsed, parsed[1:], strict=False)]
    gap = float(min(gaps))
    for key, ppy, (lo, hi) in PPY_TABLE:
        if lo <= gap <= hi:
            return key, ppy
    raise ValueError(f"无法识别观测间隔：min={gap:.1f} 天")


def to_grid(rows: list[tuple[str, float]]) -> tuple[list[str], list[float], list[bool], int]:
    """参考行 → (月键列表, 值列表, gap 标记, ppy)；空洞前向携带并标 gap。"""
    if not rows:
        raise ValueError("空序列")
    months = [iso[:7] for iso, _ in rows]
    values = [v for _, v in rows]
    key, ppy = infer_ppy(months)
    step = 1 if key != "Q" else 3
    grid: list[str] = []
    out: list[float] = []
    gaps: list[bool] = []
    start, end = _midx(months[0]), _midx(months[-1])
    cursor = dict(zip(months, values, strict=False))
    last = values[0]
    for idx in range(start, end + 1, step):
        keym = _mstr(idx)
        grid.append(keym)
        if keym in cursor:
            last = cursor[keym]
            out.append(last)
            gaps.append(False)
        else:
            out.append(last)
            gaps.append(True)
    return grid, out, gaps, ppy


def _midx(month: str) -> int:
    return int(month[:4]) * 12 + int(month[5:7]) - 1


def _mstr(idx: int) -> str:
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


# ── level 选择（§3.2） ────────────────────────────────────────────


def choose_level(band_years: tuple[float, float], ppy: int, n_obs: int) -> dict:
    """单 level 选择：整段落入优先；否则 overlap 最大且 ≥0.60；再按 n 钳位。"""
    low = band_years[0] * ppy
    high = band_years[1] * ppy
    if not 0 < low < high:
        raise ValueError(f"通带非法：{band_years}")
    width = high - low

    chosen = None
    for j in range(1, 24):
        if 2**j <= low and high < 2 ** (j + 1):
            chosen = {"j": j, "overlap": 1.0, "exact": True}
            break

    if chosen is None:
        best = None
        for j in range(1, 24):
            lo, hi = 2.0**j, 2.0 ** (j + 1)
            inter = max(0.0, min(hi, high) - max(lo, low))
            ratio = inter / width
            if best is None or ratio > best["overlap"]:
                best = {"j": j, "overlap": ratio, "exact": False}
        chosen = best  # type: ignore[assignment]

    weak_band = chosen["overlap"] < 0.60
    j_max = max(1, int(math.floor(math.log2(max(n_obs, 4)))) - 2)
    j_used = min(chosen["j"], j_max)
    insufficient = n_obs < 2 ** (j_used + 2)
    return {
        "j": chosen["j"],
        "j_used": j_used,
        "overlap": round(chosen["overlap"], 3),
        "exact": chosen["exact"],
        "weak_band": weak_band,
        "insufficient_n": insufficient,
        "band_obs": [round(low, 3), round(high, 3)],
        "analyzed_band_obs": [2**j_used, 2 ** (j_used + 1)],
        "n_obs": n_obs,
    }


# ── MODWT 单层细节 + Hilbert ─────────────────────────────────────


def modwt_detail(values: list[float] | np.ndarray, j: int, wavelet: str = "db4") -> np.ndarray:
    """MODWT（norm=True）第 j 层细节系数 D_j，长度与输入一致。"""
    import pywt

    arr = np.asarray(values, dtype=float)
    n = arr.size
    block = 2**j
    pad = (-n) % block
    if pad:
        arr = np.pad(arr, (0, pad), mode="reflect" if n > pad else "edge")
    coeffs = pywt.swt(arr, wavelet, level=j, trim_approx=True, norm=True)
    detail = np.asarray(coeffs[1], dtype=float)
    return detail[:n]


def hilbert_state(detail: np.ndarray, ppy: int, band_obs: tuple[float, float]) -> dict:
    """→ {phase_deg, amplitude, period_obs, period_months, period_valid, dphi}。

    相位斜率取「末尾 span≈2×带上沿、跳过最后 8 点」的中位 dφ/dt：
    只取末端 24 点时相位斜率会被边界振铃带偏（实测 T=60 → 69.8），落在带外即判 invalid。
    """
    from scipy.signal import hilbert

    arr = np.asarray(detail, dtype=float)
    n = arr.size
    analytic = hilbert(arr)
    phi = np.unwrap(np.angle(analytic))
    amp = np.abs(analytic)
    dphi = np.diff(phi)
    phase_deg = float((math.degrees(phi[-1]) % 360.0))

    lo, hi = band_obs
    span = int(min(max(2 * hi, 32), max(n - 1, 1)))
    trim = int(min(8, max(span // 4, 1)))
    end = max(n - 1 - trim, 1)
    start = max(0, end - span)
    seg = dphi[start:end]
    omega = float(np.median(seg)) if seg.size else float("nan")
    valid = omega > 0
    period_obs = (2 * math.pi / omega) if valid else float("nan")
    if valid and not (lo <= period_obs <= hi):
        valid = False
    window_amp = amp[start : end + 1]
    return {
        "phase_deg": phase_deg,
        "amplitude": float(np.median(window_amp)) if window_amp.size else float(amp[-1]),
        "dphi": omega,
        "period_obs": float(period_obs),
        "period_months": float(period_obs * 12.0 / ppy) if valid else float("nan"),
        "period_valid": bool(valid),
    }


def band_share(values: list[float] | np.ndarray, j: int, wavelet: str = "db4") -> float:
    """第 j 层占全部细节能量的比例：var(D_j) / Σ_{k=1..j} var(D_k)。

    趋势被 A_j 吸收，故对 log 水平序列也稳定；白噪声约 1/2^j，
    在带内存在真实周期时接近 1（实测 BUSINV 0.54 / GPDI 0.34 / 白噪声 0.02–0.04）。
    """
    arr = np.asarray(values, dtype=float)
    variances = [float(np.var(modwt_detail(arr, k, wavelet))) for k in range(1, j + 1)]
    total = float(sum(variances))
    return float(variances[-1] / total) if total > 0 else 0.0


def amplitude_z(detail: np.ndarray, amplitude: float) -> float:
    sd = float(np.std(detail))
    return float(amplitude / sd) if sd > 0 else 0.0


def iaaft_surrogate(
    arr: np.ndarray, n_iter: int = 100, rng: np.random.Generator | None = None
) -> np.ndarray:
    """IAAFT：同时匹配振幅分布与功率谱的代理序列。"""
    rng = rng or np.random.default_rng(0)
    x = np.asarray(arr, dtype=float)
    n = x.size
    target_amp = np.abs(np.fft.rfft(x))
    sorted_x = np.sort(x)
    y = rng.permutation(x)
    for _ in range(n_iter):
        spectrum = np.fft.rfft(y)
        phase = np.divide(
            spectrum, np.abs(spectrum), out=np.ones_like(spectrum), where=np.abs(spectrum) > 0
        )
        y = np.fft.irfft(target_amp * phase, n=n)
        ranks = np.argsort(np.argsort(y))
        y = sorted_x[ranks]
    return y
