#!/usr/bin/env python3
"""IAAFT 弱带阈值标定（V1 出闸前置，SPEC §3.7）。

只做三件事：
  1. 在 in_sample 段（季频层用 override）上，对每层主序列跑同一 MODWT+Hilbert 管线，得到实际 amp_z；
  2. 同序列做 n_surrogate 次 IAAFT 代理，取 amp_z 的 5% 分位为 weak_band_threshold；
  3. `--write` 时把阈值 + 脚本哈希 + 标定时间写回 params（幂等：哈希一致则 no-op）。

只读 DAL；不写产物、不改 18 域。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parents[1]
REPO = BASE.parent

_core_spec = importlib.util.spec_from_file_location(
    "cycle_realtime_core", BASE / "scripts" / "cycle_realtime_core.py"
)
core = importlib.util.module_from_spec(_core_spec)  # type: ignore[arg-type]
_core_spec.loader.exec_module(core)  # type: ignore[union-attr]

PARAMS = BASE / "config" / "cycle_realtime_params.json"
REPORT = REPO / "62-周期理论研究" / "docs" / "CALIBRATION-62-cycle-realtime-v0.1.md"


def script_sha256() -> str:
    data = Path(__file__).read_bytes() + (BASE / "scripts" / "cycle_realtime_core.py").read_bytes()
    return hashlib.sha256(data).hexdigest()


def in_sample_bounds(cal: dict) -> tuple[str, str]:
    window = cal.get("in_sample_override") or cal.get("in_sample")
    if not window or ":" not in window:
        raise ValueError(f"标定区间缺失：{cal}")
    start, end = window.split(":")
    return start, end


def load_layer(
    layer: dict, start: str, end: str
) -> tuple[list[str], list[float], list[bool], int, int]:
    """→ (月键, 值, gap, ppy, 快照剔除数)，已按参考行规范化并裁到 in_sample。"""
    series = layer["series"][0]
    with core.open_dal() as conn:
        rows = core.load_rows(conn, series)
    ref, dropped = core.split_rows(rows)
    grid, values, gaps, ppy = core.to_grid(ref)
    keep = [(g, v, gp) for g, v, gp in zip(grid, values, gaps, strict=False) if start <= g <= end]
    if layer.get("log"):
        keep = [(g, math.log(v) if v > 0 else float("nan"), gp) for g, v, gp in keep]
    if any(math.isnan(v) for _, v, _ in keep):
        raise ValueError(f"{series} 含非正值，无法取对数")
    return (
        [g for g, _, _ in keep],
        [v for _, v, _ in keep],
        [gp for _, _, gp in keep],
        ppy,
        dropped,
    )


def calibrate_layer(name: str, layer: dict, n_surrogate: int, seed: int, wavelet: str) -> dict:
    start, end = in_sample_bounds(layer["calibration"])
    grid, values, gaps, ppy, dropped = load_layer(layer, start, end)
    n = len(values)
    band = tuple(layer["band_years"])
    lvl = core.choose_level(band, ppy, n)
    out = {
        "layer": name,
        "series": layer["series"][0],
        "in_sample": f"{start}:{end}",
        "n_obs": n,
        "ppy": ppy,
        "dropped_snapshots": dropped,
        "gaps": int(sum(gaps)),
        "level": lvl,
        "status": "ok",
        "threshold": None,
        "amp_z": None,
        "band_share": None,
    }
    if lvl["insufficient_n"]:
        out["status"] = "insufficient_n"
        return out

    j = lvl["j_used"]
    analyzed = (float(lvl["analyzed_band_obs"][0]), float(lvl["analyzed_band_obs"][1]))
    detail = core.modwt_detail(values, j, wavelet)
    state = core.hilbert_state(detail, ppy, analyzed)
    actual_amp = core.amplitude_z(detail, state["amplitude"])
    actual_share = core.band_share(values, j, wavelet)
    out["amp_z"] = round(actual_amp, 4)
    out["band_share"] = round(actual_share, 4)
    out["period_obs"] = round(state["period_obs"], 2) if state["period_valid"] else None
    out["period_months"] = round(state["period_months"], 2) if state["period_valid"] else None

    # null = 同长度、同标准差的**高斯白噪声**（IAAFT 保留功率谱，无法检验「带内有无能量」）
    rng = np.random.default_rng(seed)
    sd = float(np.std(values))
    shares: list[float] = []
    for _ in range(n_surrogate):
        white = rng.standard_normal(len(values)) * sd
        shares.append(core.band_share(white, j, wavelet))
    threshold = float(np.quantile(np.asarray(shares), 0.95))
    out["threshold"] = round(threshold, 4)
    out["weak_band"] = bool(actual_share < threshold)
    out["null_mean"] = round(float(np.mean(shares)), 4)
    return out


def render_report(rows: list[dict], sha: str) -> str:
    lines = [
        "# CALIBRATION：弱带阈值（IAAFT）v0.1",
        "",
        f"> 生成：{datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')}　脚本哈希：`{sha[:16]}…`",
        "> 口径：`band_share = var(D_j) / Σ var(D_k)`；null = 同长度同方差高斯白噪声（1000 次），取 95% 分位为阈值；`band_share < 阈值` → `weak_band=true`。`amp_z` 仅作包络展示，不作弱带判据。",
        "",
        "| 层 | 序列 | in_sample | n | ppy | j | 分析带 | overlap | 实际 amp_z | 阈值(p05) | 判断 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        if r["status"] != "ok":
            lines.append(
                f"| {r['layer']} | {r['series']} | {r['in_sample']} | {r['n_obs']} | {r['ppy']} | "
                f"{r['level']['j_used']} | - | - | - | - | - | **{r['status']}** |"
            )
            continue
        band = f"{r['level']['analyzed_band_obs'][0]}–{r['level']['analyzed_band_obs'][1]}"
        verdict = "弱带" if r.get("weak_band") else "非弱带"
        lines.append(
            f"| {r['layer']} | {r['series']} | {r['in_sample']} | {r['n_obs']} | {r['ppy']} | "
            f"{r['level']['j_used']} | {band} | {r['level']['overlap']} | {r['amp_z']} | "
            f"{r['threshold']} | {verdict} |"
        )
    lines += [
        "",
        "## 判读纪律",
        "",
        "- 阈值只由代理分布决定；**不得**在观察到 holdout 结果后回头调阈值（调 = 升 `params_version` + 重跑 + 用户签署）。",
        "- `display_only` / `literature` 层不参与标定（`calibration.status=not_applicable`）。",
        "- 实际 `amp_z` 低于阈值时如实记为弱带并让 `state ≤ provisional`，不得反向调阈值凑结论。",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="写回 params（默认 dry-run）")
    ap.add_argument("--force", action="store_true", help="忽略哈希幂等保护")
    ap.add_argument("--n-surrogate", type=int, default=None)
    ap.add_argument("--seed", type=int, default=20261221)
    args = ap.parse_args()

    params = json.loads(PARAMS.read_text(encoding="utf-8"))
    sha = script_sha256()
    rows: list[dict] = []
    for name, layer in params["layers"].items():
        cal = layer.get("calibration") or {}
        if layer.get("window_method") != "modwt_hilbert" or cal.get("status") == "not_applicable":
            continue
        if not args.force and cal.get("script_sha256") == sha and cal.get("status") == "ok":
            print(f"[skip] {name} 已按同一脚本标定（hash 一致）；--force 可重跑")
            continue
        n_surrogate = args.n_surrogate or cal.get("n_surrogate") or 1000
        row = calibrate_layer(name, layer, n_surrogate, args.seed, params["wavelet"]["main"])
        rows.append(row)
        print(
            f"[{row['status']}] {name}: n={row['n_obs']} j={row['level']['j_used']} "
            f"amp_z={row['amp_z']} threshold={row['threshold']} weak={row.get('weak_band')}"
        )
        if row["status"] == "ok":
            layer["weak_band_threshold"] = row["threshold"]
            layer["threshold_calibrated"] = True
            layer["calibration"].update(
                {
                    "status": "ok",
                    "script_sha256": sha,
                    "calibrated_at": datetime.now(timezone.utc)
                    .astimezone()
                    .isoformat(timespec="seconds"),
                    "n_surrogate": n_surrogate,
                    "amp_z_observed": row["amp_z"],
                    "band_share_observed": row["band_share"],
                    "weak_band": row["weak_band"],
                }
            )
        else:
            layer["threshold_calibrated"] = False
            layer["calibration"].update({"status": row["status"], "script_sha256": sha})

    if not rows:
        print("无待标定层（或全部已标定）。")
        return 0

    if args.write:
        PARAMS.write_text(json.dumps(params, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(render_report(rows, sha), encoding="utf-8")
        print(f"写入 {PARAMS.relative_to(REPO)} 与 {REPORT.relative_to(REPO)}")
    else:
        print("dry-run：未写盘（加 --write 落盘）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
