#!/usr/bin/env python3
"""WP3.3 / WP3.4 Phase3 运动学增量只读基准（H1 运动学 / H2 regime）.

预注册候选（`docs/phase3_candidates.v0.1.json` 冻结，K=3 含基线）：
  K0_price            : past20，逐 horizon 岭回归（复现 WP2.7 K0）；
  K1_price_kin        : past20 + 8 维 × 6 运动学特征 + 8 缺失指示位；
  K2_price_kin_regime : K1 + regime 主效应 + (past20/运动学) × regime 交互。

协议（不修改）：outer WF 250/60/60、4 folds、purge=max(7,h)、训练段最后 60 日
仅做 conformal 校准；horizon 1/3/7/14；block bootstrap 20d/1000 次且 5 seed
取平均；BH-FDR 仅并列报告；只读、不训练生产模型、不写库。

WP3.4：逐候选按 §4.3 六项判定（≥2/3 标的成立 + 留一 ablation 无单维反向主导），
全部未过则按 §4.4 输出全局 Kill 负结论。

用法：
  python scripts/wp33_kinematics_benchmark_readonly.py \
      --db <DAL_DB> --panel-db <panel_db> [--symbols BTC,ETH,SOL] [--price-csv x.csv]
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import random
import sqlite3
import sys
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
PANEL_DB = ROOT / "data" / "factor_panel_v1.db"
OUT = ROOT / "reports" / "20261207_phase3_benchmark"
CANDIDATES_PATH = ROOT / "docs" / "phase3_candidates.v0.1.json"
WP26_PATH = ROOT / "scripts" / "wp26_conditional_baseline_readonly.py"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dreambuddy_evolution.core.dimension_mapping import EIGHT_DIMS  # noqa: E402
from dreambuddy_evolution.feature_layer.dimension_trajectory_features import (  # noqa: E402
    build_dimension_features,
)

spec = importlib.util.spec_from_file_location("wp26_conditional_baseline_readonly", WP26_PATH)
wp26 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wp26)

K0, K1, K2 = "K0_price", "K1_price_kin", "K2_price_kin_regime"
CANDIDATES = (K0, K1, K2)
DIMS = list(EIGHT_DIMS)
KIN_FEATURES = ("lvl_rz", "vel_7d", "acc_7d", "curv", "agree", "disp")
HORIZONS = wp26.HORIZONS
TRAIN, TEST, STEP = wp26.TRAIN, wp26.TEST, wp26.STEP
CALIB = 60
SEEDS = (42, 43, 44, 45, 46)
MIN_SYMBOLS = 2


# ---------------------------------------------------------------- 冻结校验
def load_frozen_candidates(path: Path = CANDIDATES_PATH) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    recorded = data.pop("content_sha256", "")
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    actual = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    if recorded != actual:
        raise SystemExit(f"FROZEN_CANDIDATES_HASH_MISMATCH {recorded} != {actual}")
    data["content_sha256"] = actual
    return data


# ---------------------------------------------------------------- 特征对齐
def align_features(feats, timestamps: list[int]) -> dict[str, np.ndarray]:
    """把维度特征块 as-of 对齐到决策时点；只用 <= 决策点的最近特征点（无未来）。"""
    ts_grid = np.asarray(getattr(feats, "timestamps", np.empty(0)), dtype=np.int64)
    names = list(getattr(feats, "features", {}))
    out = {name: np.full(len(timestamps), np.nan) for name in names}
    if ts_grid.size == 0 or not names:
        return out
    for k, ts in enumerate(timestamps):
        j = int(np.searchsorted(ts_grid, int(ts), side="right")) - 1
        if j < 0:
            continue
        for name in names:
            value = feats.features[name][j]
            if np.isfinite(value):
                out[name][k] = float(value)
    return out


def kinematic_columns(
    kin: dict[str, dict[str, np.ndarray]], dims: list[str] | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """返回 (运动学列, 缺失指示位)；任一特征 NaN → 整维置 0 且指示位=1。"""
    dims = list(dims or DIMS)
    n = len(next(iter(kin[dims[0]].values()))) if kin else 0
    values = np.zeros((n, len(dims) * len(KIN_FEATURES)))
    missing = np.zeros((n, len(dims)))
    for di, dim in enumerate(dims):
        block = np.column_stack([kin[dim][name] for name in KIN_FEATURES])
        bad = ~np.all(np.isfinite(block), axis=1)
        block = np.where(bad[:, None], 0.0, block)
        values[:, di * len(KIN_FEATURES) : (di + 1) * len(KIN_FEATURES)] = block
        missing[:, di] = bad.astype(float)
    return values, missing


def candidate_matrices(rows: list[dict], kin: dict, dims: list[str] | None = None) -> dict:
    dims = list(dims or DIMS)
    price = np.array([r["past20"] for r in rows], dtype=float)[:, None]
    values, missing = kinematic_columns(kin, dims)
    k1 = np.column_stack([price, values, missing])
    regime = (wp26.vol_z(rows) > 0).astype(float)[:, None]
    interaction = np.column_stack([price, values]) * regime
    k2 = np.column_stack([k1, regime, interaction])
    return {K0: price, K1: k1, K2: k2}


# ---------------------------------------------------------------- 切分与拟合
def build_folds(n_rows: int) -> list[tuple[int, int, int]]:
    valid_end = n_rows - max(HORIZONS)
    folds = []
    start = 0
    while start + TRAIN + TEST <= n_rows:
        folds.append((start, start + TRAIN, min(start + TRAIN + TEST, valid_end)))
        start += STEP
    return folds


def split_calibration(indices: list[int], size: int = CALIB) -> tuple[list[int], list[int]]:
    if len(indices) < 120:
        return indices, []
    return indices[:-size], indices[-size:]


def run_matrix(X: np.ndarray, rows: list[dict], folds: list[tuple[int, int, int]], horizons=None):
    """对给定特征矩阵跑 outer WF，返回 {horizon: {"met": 聚合指标, "items": 逐折明细}}。"""
    horizons = list(horizons or HORIZONS)
    records = {h: [] for h in horizons}
    for fold_id, (a, b, c) in enumerate(folds):
        if b >= c:
            continue
        for h in horizons:
            target = f"r{h}"
            tr_idx = [i for i in range(a, b - max(7, h)) if rows[i][target] is not None]
            te_idx = [i for i in range(b, c) if rows[i][target] is not None]
            if len(tr_idx) < 120 or len(te_idx) < 10:
                continue
            fit_idx, calib_idx = split_calibration(tr_idx)
            y_fit = np.array([rows[i][target] for i in fit_idx])
            beta = wp26.ridge_fit(X[fit_idx], y_fit, wp26.inner_lambda(X[fit_idx], y_fit, h))
            mu_cal = wp26.ridge_pred(beta, X[calib_idx]) if calib_idx else np.array([])
            sig_cal = np.array([max(rows[i]["sigma1"], 1e-6) * math.sqrt(h) for i in calib_idx])
            mult = wp26.fit_calib([rows[i] for i in calib_idx], mu_cal, sig_cal, h)
            mu_te = wp26.ridge_pred(beta, X[te_idx])
            sig_te = np.array([max(rows[i]["sigma1"], 1e-6) * math.sqrt(h) for i in te_idx])
            met = wp26.evaluate([rows[i] for i in te_idx], mu_te, sig_te * mult, h)
            if met:
                records[h].append({"fold": fold_id, "rows": [rows[i] for i in te_idx], "met": met})

    out: dict[str, dict] = {}
    for h in horizons:
        items = records[h]
        if not items:
            continue
        all_rows, mus, sigmas = [], [], []
        for item in items:
            all_rows.extend(item["rows"])
            mus.extend(item["met"]["_mu"])
            sigmas.extend(item["met"]["_s"])
        met = wp26.evaluate(all_rows, np.array(mus), np.array(sigmas), h)
        if met:
            met["folds"] = len(items)
            out[str(h)] = {"met": met, "items": items}
    return out


# ---------------------------------------------------------------- 统计推断
def _block_p(diff: list[float], seed: int) -> float | None:
    """单侧 percentile bootstrap p = P(bootstrap mean(diff) >= 0)。

    diff = 候选平方误差 - 基线平方误差，候选更优时 mean(diff) < 0，p 趋近 0。
    """
    if len(diff) < 20:
        return None
    rng = random.Random(seed)
    n = len(diff)
    means = []
    for _ in range(wp26.BOOT):
        idx: list[int] = []
        while len(idx) < n:
            start = rng.randrange(n)
            idx.extend(((start + k) % n) for k in range(wp26.BLOCK))
        idx = idx[:n]
        means.append(sum(diff[i] for i in idx) / n)
    return sum(1 for x in means if x >= 0) / len(means)


def multiseed_spa_p(candidate: dict, baseline: dict, seeds: int = len(SEEDS)):
    """单侧 SPA：H0 候选不优于基线；返回 (5 seed 平均 p, 标准差)。"""
    if np.allclose(candidate["_mu"], baseline["_mu"], rtol=0.0, atol=1e-12):
        return 1.0, 0.0
    diff = [
        (a - y) ** 2 - (b - y) ** 2
        for a, b, y in zip(candidate["_mu"], baseline["_mu"], candidate["_y"], strict=False)
    ]
    if sum(diff) >= 0:  # 候选 MSE 不优于基线 → 不进入“更优”检验。
        return 1.0, 0.0
    ps = [_block_p(diff, SEEDS[i]) for i in range(seeds)]
    ps = [p for p in ps if p is not None]
    if not ps:
        return None, None
    return round(float(np.mean(ps)), 4), round(float(np.std(ps)), 4)


def bh_fdr(pvals: list[float | None]) -> list[float | None]:
    """Benjamini–Hochberg q 值（仅报告用）。"""
    idx = [i for i, p in enumerate(pvals) if p is not None]
    q: list[float | None] = [None] * len(pvals)
    if not idx:
        return q
    order = sorted(idx, key=lambda i: pvals[i])
    m = len(order)
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, pvals[i] * m / rank)
        q[i] = round(min(1.0, running), 4)
    return q


def pbo_from_folds(fold_sr: dict[str, list[float]]) -> float | None:
    """CSCV 简化版：fold 组合 IS/OOS 各半，看 IS 最优者 OOS 是否跌出前 50%。"""
    keys = list(fold_sr)
    n_folds = min((len(v) for v in fold_sr.values()), default=0)
    if len(keys) < 2 or n_folds < 4:
        return None
    combos = list(combinations(range(n_folds), n_folds // 2))
    if not combos:
        return None
    failures = 0
    for is_folds in combos:
        oos = [f for f in range(n_folds) if f not in is_folds]
        is_sr = {k: float(np.mean([fold_sr[k][f] for f in is_folds])) for k in keys}
        oos_sr = {k: float(np.mean([fold_sr[k][f] for f in oos])) for k in keys}
        best_is = max(keys, key=lambda k: is_sr[k])
        better = sum(1 for k in keys if oos_sr[k] > oos_sr[best_is])
        if better > (len(keys) - 1) / 2:
            failures += 1
    return round(failures / len(combos), 4)


# ---------------------------------------------------------------- 判定门禁
def symbol_verdict(candidate: dict, baseline: dict) -> str:
    if candidate.get("n", 0) < 120:
        return "INSUFFICIENT_SAMPLE"
    cand_sr = (candidate.get("net_sharpe") or {}).get("20")
    base_sr = (baseline.get("net_sharpe") or {}).get("20")
    improving = sum(1 for d in candidate.get("fold_delta_sharpe", []) if d > 0)
    if (
        cand_sr is not None
        and cand_sr > 0
        and base_sr is not None
        and cand_sr > base_sr
        and (candidate.get("spa_p") is not None and candidate["spa_p"] < 0.05)
        and 0.90 <= candidate.get("cov95", 0.0) <= 0.98
        and candidate.get("ic", -1.0) > 0
        and improving >= 2
    ):
        return "PASS"
    return "NO_INCREMENT"


def ablation_dominant(ablation: dict[str, dict[str, float]], drop: float = 0.10) -> list[str]:
    """留一 ablation：某维去掉使 IC 下降 > drop 且跨 >=2 标的同向。"""
    out = []
    for dim, per_symbol in ablation.items():
        if sum(1 for v in per_symbol.values() if v > drop) >= MIN_SYMBOLS:
            out.append(dim)
    return sorted(out)


def final_gate(verdicts: dict[str, dict[str, str]], ablation: dict) -> dict:
    blocked = ablation_dominant(ablation)
    out: dict = {}
    for cand, per_symbol in verdicts.items():
        passes = sum(1 for v in per_symbol.values() if v == "PASS")
        out[cand] = "PASS" if (passes >= MIN_SYMBOLS and not blocked) else "NO_INCREMENT"
    out["global"] = "CONTINUE" if any(v == "PASS" for v in out.values()) else "KILL"
    out["blocked_dims"] = blocked
    return out


def build_scorecard(output: dict) -> dict:
    """§4.3 六项逐候选逐标的记分卡（布尔列，便于审计）。"""
    score: dict[str, dict] = {}
    blocked = bool(output["gate"].get("blocked_dims"))
    for result in output["symbols"]:
        m1 = result.get("metrics", {}).get("1", {})
        base_sr = (m1.get(K0, {}).get("net_sharpe") or {}).get("20")
        for cand in (K1, K2):
            met = m1.get(cand)
            if not met:
                continue
            sr = (met.get("net_sharpe") or {}).get("20")
            score.setdefault(cand, {})[result["symbol"]] = {
                "c1_sharpe_gt0_and_gt_K0": bool(
                    sr is not None and sr > 0 and base_sr is not None and sr > base_sr
                ),
                "c2_spa_p_lt_005": bool(met.get("spa_p") is not None and met["spa_p"] < 0.05),
                "c3_cov95_in_range": bool(0.90 <= met.get("cov95", 0.0) <= 0.98),
                "c4_ic_gt0": bool(met.get("ic", -1.0) > 0),
                "c5_folds_improved_ge2": bool(
                    sum(1 for d in met.get("fold_delta_sharpe", []) if d > 0) >= 2
                ),
                "c6_no_ablation_dominance": not blocked,
                "verdict": met.get("verdict"),
            }
    return {"by_candidate": score, "gate": output["gate"]}


# ---------------------------------------------------------------- 数据与单标的
def build_price_rows(con, sym: str, price_override=None) -> list[dict] | None:
    px = price_override.get(sym, {}) if price_override else wp26.load_price(con, sym)
    if not px:
        return None
    cal = [t for t in sorted(px) if t % 86400 == 57600]
    if len(cal) < 120:
        cal = sorted(px)
    closes = np.array([px[t] for t in cal], dtype=float)
    rets = np.diff(np.log(closes), prepend=math.log(closes[0]))
    rows = []
    for i, t in enumerate(cal):
        hist = rets[max(0, i - 20) : i]
        row = {
            "ts": t,
            "i": i,
            "sigma1": float(np.std(hist, ddof=1)) if len(hist) >= 10 else 0.0,
            "past20": float(np.sum(rets[max(0, i - 20) : i])),
        }
        for h in HORIZONS:
            t1 = t + 86400 * h
            row[f"r{h}"] = math.log(px[t1] / px[t]) if t1 in px and px[t] > 0 else None
        rows.append(row)
    return rows


def regime_breakdown(items: list[dict], volz: np.ndarray) -> dict:
    buckets = {
        "high_vol": {"mu": [], "y": [], "sign_hit": 0},
        "low_vol": {"mu": [], "y": [], "sign_hit": 0},
    }
    for item in items:
        met = item["met"]
        for k, idx in enumerate(met["_idx"]):
            row = item["rows"][idx]
            key = "high_vol" if volz[row["i"]] > 0 else "low_vol"
            buckets[key]["mu"].append(met["_mu"][k])
            buckets[key]["y"].append(met["_y"][k])
            if row.get("r1") is not None:
                buckets[key]["sign_hit"] += (met["_mu"][k] > 0) == (row["r1"] > 0)
    out = {}
    for key, b in buckets.items():
        n = len(b["mu"])
        out[key] = {
            "n": n,
            "ic": round(wp26.spearman(b["mu"], b["y"]), 4) if n >= 20 else None,
            "hit": round(b["sign_hit"] / n, 4) if n else None,
        }
    return out


def analyse_symbol(
    rows: list[dict], kin: dict, folds: list[tuple[int, int, int]], do_ablation: bool = True
) -> dict:
    matrices = candidate_matrices(rows, kin)
    runs = {key: run_matrix(matrices[key], rows, folds) for key in CANDIDATES}
    if "1" not in runs[K0]:
        return {"status": "INSUFFICIENT_SAMPLE"}

    baseline = runs[K0]["1"]["met"]
    for key in CANDIDATES:
        if "1" not in runs[key]:
            continue
        met = runs[key]["1"]["met"]
        met["net_sharpe"] = {str(bp): wp26.net_sharpe_from_arrays(met, bp) for bp in wp26.COSTS_BP}
        skew, kurt = wp26.theil(met["_y"])
        sr10 = met["net_sharpe"]["10"]
        met["dsr"] = (
            round(wp26.deflated_sharpe(sr10, met["n"], len(CANDIDATES) - 1, skew, kurt), 4)
            if sr10 is not None
            else None
        )
        if key == K0:
            met["spa_p"] = None
            met["fold_delta_sharpe"] = []
            met["verdict"] = "BASELINE"
            continue
        met["spa_p"], met["spa_p_std"] = multiseed_spa_p(met, baseline)
        deltas = []
        for item in runs[key]["1"]["items"]:
            base_item = next((x for x in runs[K0]["1"]["items"] if x["fold"] == item["fold"]), None)
            if base_item is None:
                continue
            cand_sr = wp26.net_sharpe_from_arrays(item["met"], 20)
            base_sr = wp26.net_sharpe_from_arrays(base_item["met"], 20)
            if cand_sr is not None and base_sr is not None:
                deltas.append(round(cand_sr - base_sr, 4))
        met["fold_delta_sharpe"] = deltas
        met["verdict"] = symbol_verdict(met, baseline)

    # 留一 ablation（仅 h=1，K1 特征）
    ablation_ic = {}
    full_ic = runs[K1]["1"]["met"]["ic"] if ("1" in runs[K1] and do_ablation) else None
    for dim in DIMS if do_ablation else []:
        sub_dims = [d for d in DIMS if d != dim]
        x_sub = candidate_matrices(rows, kin, sub_dims)[K1]
        run_sub = run_matrix(x_sub, rows, folds, horizons=[1])
        sub_ic = run_sub["1"]["met"]["ic"] if "1" in run_sub else None
        if full_ic is None or sub_ic is None:
            continue
        ablation_ic[dim] = round(full_ic - sub_ic, 4)

    volz = wp26.vol_z(rows)
    regimes = {
        key: regime_breakdown(runs[key]["1"]["items"], volz) for key in (K1, K2) if "1" in runs[key]
    }

    fold_sr = {}
    for key in (K1, K2):
        if "1" not in runs[key]:
            continue
        fold_sr[key] = [
            wp26.net_sharpe_from_arrays(item["met"], 20) or 0.0 for item in runs[key]["1"]["items"]
        ]
    pbo = pbo_from_folds(fold_sr)

    return {
        "status": "OK",
        "n_price": len(rows),
        "folds": len(folds),
        "metrics": {
            str(h): {
                key: {k: v for k, v in runs[key][str(h)]["met"].items() if not k.startswith("_")}
                for key in CANDIDATES
                if str(h) in runs[key]
            }
            for h in HORIZONS
        },
        "ablation_ic_drop": ablation_ic,
        "regime": regimes,
        "pbo": pbo,
        "verdict": (runs[K1]["1"]["met"].get("verdict") if "1" in runs[K1] else None),
    }


def _file_meta(path_str: str) -> dict:
    path = Path(path_str)
    if not path.exists():
        return {"path": str(path), "exists": False}
    stat = path.stat()
    return {
        "path": str(path),
        "exists": True,
        "size_bytes": stat.st_size,
        "mtime_utc": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    ap.add_argument("--panel-db", default=str(PANEL_DB))
    ap.add_argument("--as-of", default="2026-12-08")
    ap.add_argument("--symbols", default="BTC,ETH,SOL")
    ap.add_argument("--price-csv", default="")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--no-ablation", action="store_true", help="冒烟时跳过留一 ablation")
    args = ap.parse_args()

    frozen = load_frozen_candidates()
    as_of_ts = (
        int(datetime.strptime(args.as_of, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
        + 86399
    )

    blocks = {
        dim: build_dimension_features(Path(args.panel_db), dim, as_of=as_of_ts) for dim in DIMS
    }

    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    price_override = None
    if args.price_csv:
        price_override = {}
        for line in Path(args.price_csv).read_text().splitlines():
            parts = line.split(",")
            if len(parts) == 3 and parts[0].isdigit():
                price_override.setdefault(parts[1].upper(), {})[int(parts[0])] = float(parts[2])

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    results = []
    verdicts: dict[str, dict[str, str]] = {K1: {}, K2: {}}
    ablation: dict[str, dict[str, float]] = {dim: {} for dim in DIMS}

    for sym in symbols:
        rows = build_price_rows(con, sym, price_override)
        if not rows:
            results.append({"symbol": sym, "status": "NO_PRICE"})
            continue
        kin = {dim: align_features(blocks[dim], [r["ts"] for r in rows]) for dim in DIMS}
        folds = build_folds(len(rows))
        symbol_result = analyse_symbol(rows, kin, folds, do_ablation=not args.no_ablation)
        symbol_result["symbol"] = sym
        results.append(symbol_result)
        for cand in (K1, K2):
            met = symbol_result.get("metrics", {}).get("1", {}).get(cand)
            verdicts[cand][sym] = met.get("verdict") if met else "INSUFFICIENT_SAMPLE"
        for dim, v in symbol_result.get("ablation_ic_drop", {}).items():
            ablation[dim][sym] = v

    gate = (
        final_gate(verdicts, ablation)
        if not args.no_ablation
        else {
            cand: (
                "PASS"
                if sum(1 for v in per.values() if v == "PASS") >= MIN_SYMBOLS
                else "NO_INCREMENT"
            )
            for cand, per in verdicts.items()
        }
    )

    # BH-FDR（同标的内 K1/K2 家族，仅报告）
    for result in results:
        metrics = result.get("metrics", {}).get("1", {})
        pvals = [(metrics.get(c) or {}).get("spa_p") for c in (K1, K2)]
        qvals = bh_fdr(pvals)
        for cand, q in zip((K1, K2), qvals, strict=True):
            if cand in metrics:
                metrics[cand]["bh_q"] = q

    output = {
        "as_of": args.as_of,
        "candidates_frozen": frozen["content_sha256"],
        "data": {"dal": _file_meta(args.db), "panel": _file_meta(args.panel_db)},
        "protocol": {
            "train": TRAIN,
            "test": TEST,
            "step": STEP,
            "calibration": CALIB,
            "horizons": HORIZONS,
            "k_candidates": len(CANDIDATES),
            "costs_bp": wp26.COSTS_BP,
            "seeds": list(SEEDS),
        },
        "symbols": results,
        "verdicts": verdicts,
        "ablation_ic_drop": ablation,
        "gate": gate,
    }
    output["scorecard"] = build_scorecard(output)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (out_dir / "scorecard.json").write_text(
        json.dumps(output["scorecard"], ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (out_dir / "findings.md").write_text(render_findings(output), encoding="utf-8")
    print(
        "WP33_DONE "
        + " ".join(f"{r['symbol']}={r.get('verdict')}" for r in results)
        + f" gate={gate.get('global')}"
    )
    return 0


def render_findings(output: dict) -> str:
    lines = [
        "# Phase3 运动学增量基准（WP3.3/WP3.4）",
        "",
        f"- 候选冻结哈希：`{output['candidates_frozen']}`（`docs/phase3_candidates.v0.1.json`）",
        f"- 数据版本：DAL `{output['data']['dal'].get('mtime_utc')}`；"
        f"面板 `{output['data']['panel'].get('mtime_utc')}`（只读快照）",
        f"- 协议：outer WF {TRAIN}/{TEST}/{STEP}，{output['protocol']['k_candidates']} 候选，"
        f"最后 {CALIB} 日仅做 conformal 校准；horizon {HORIZONS}；SPA 5 seed 平均。",
        "",
        "## 1d 主表",
        "",
        "| 标的 | 候选 | n | IC | 命中 | cov95 | 净Sharpe20bp | Δ vs K0 | SPA p | BH q | DSR | 判定 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for result in output["symbols"]:
        metrics = result.get("metrics", {}).get("1", {})
        base_sr = (metrics.get(K0, {}).get("net_sharpe") or {}).get("20")
        for key in CANDIDATES:
            met = metrics.get(key)
            if not met:
                continue
            sr = (met.get("net_sharpe") or {}).get("20")
            delta = round(sr - base_sr, 4) if sr is not None and base_sr is not None else None
            lines.append(
                f"| {result['symbol']} | {key} | {met.get('n')} | {met.get('ic')} | "
                f"{met.get('hit')} | {met.get('cov95')} | {sr} | {delta} | "
                f"{met.get('spa_p')} | {met.get('bh_q')} | {met.get('dsr')} | {met.get('verdict')} |"
            )

    lines += [
        "",
        "## 留一 ablation（1d IC 下降，>0.10 且 ≥2 标的同向即反向主导）",
        "",
        "| 维度 | " + " | ".join(r["symbol"] for r in output["symbols"]) + " |",
        "|---|" + "---|" * len(output["symbols"]),
    ]
    for dim in DIMS:
        per = output["ablation_ic_drop"].get(dim, {})
        if not per:
            continue
        lines.append(
            f"| {dim} | " + " | ".join(str(per.get(r["symbol"])) for r in output["symbols"]) + " |"
        )

    lines += ["", "## regime 分层（1d）", ""]
    for result in output["symbols"]:
        reg = result.get("regime") or {}
        for cand, buckets in reg.items():
            lines.append(
                f"- {result['symbol']} {cand}: "
                f"高波动 IC={buckets['high_vol']['ic']} hit={buckets['high_vol']['hit']}；"
                f"低波动 IC={buckets['low_vol']['ic']} hit={buckets['low_vol']['hit']}"
            )

    lines += [
        "",
        "- PBO（CSCV 简化，K1 vs K2）："
        + "、".join(f"{r['symbol']}={r.get('pbo')}" for r in output["symbols"]),
        "",
        "## §4.3 六项记分卡",
        "",
        "| 标的 | 候选 | c1 Sharpe>0&>K0 | c2 SPA p<0.05 | c3 cov95 | c4 IC>0 | c5 ≥2 folds | c6 无反向主导 | 判定 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for cand, per_symbol in output["scorecard"]["by_candidate"].items():
        for sym, row in per_symbol.items():
            marks = [
                "✓" if row[key] else "✗"
                for key in (
                    "c1_sharpe_gt0_and_gt_K0",
                    "c2_spa_p_lt_005",
                    "c3_cov95_in_range",
                    "c4_ic_gt0",
                    "c5_folds_improved_ge2",
                    "c6_no_ablation_dominance",
                )
            ]
            lines.append(f"| {sym} | {cand} | " + " | ".join(marks) + f" | {row['verdict']} |")

    lines += [
        "",
        "## 门禁判定（§4.3 六项，≥2/3 标的成立且无反向主导）",
        "",
    ]
    for cand in (K1, K2):
        lines.append(f"- {cand}: **{output['gate'].get(cand)}**（{output['verdicts'].get(cand)}）")
    lines.append(f"- 反向主导维度：{output['gate'].get('blocked_dims') or '无'}")
    lines.append(f"- 全局：**{output['gate'].get('global')}**")
    if output["gate"].get("global") == "KILL":
        lines += [
            "",
            "> 按 SPEC §4.4「K-全部未过」：关闭八维增量方向（不再生成新假设、不启动 shadow、不进入训练）。",
            "> 结论作用域：日频 1d_eod / 标的池 BTC+ETH+SOL / 必需数据版本见结果 JSON。",
        ]
    lines += [
        "",
        "## 口径说明",
        "",
        "- K0 与 WP2.7 不可逐位对比：WP2.7 拟合阶段用训练段相对位置索引全局特征矩阵（fold≥1 时特征与目标错位），"
        "本脚本统一用全局行号；协议、候选与门禁未变，故 K0 视为同协议重跑而非逐位复现。",
        "- SPA 为单侧 percentile bootstrap：p = P(bootstrap mean(ΔSE) ≥ 0)，5 seed 平均；"
        "候选 MSE 不优于基线（或预测完全一致）时按负向约束直接 p=1.0。",
        "- 运动学特征为市场级（八维），按 as-of 对齐到各标的 16:00 UTC 日频决策点；缺失=0+指示位，无 donor。",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
