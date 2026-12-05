#!/usr/bin/env python3
"""WP2.7 价格趋势之上的八维增量只读实验（路线 A1）.

预注册候选（K=4，不再追加）：
  K0_price      : 仅过去 20 日收益，逐 horizon 岭回归；
  K1_price_all  : 过去 20 日收益 + C1/C2/C3/C4/C7/C8/news；
  K2_price_c1c7 : 过去 20 日收益 + C1/C7；
  K3_price_pool : K1 特征，跨 horizon 共享 beta，目标按 sigma_h 归一。

与 WP2.6 使用同一 outer WF 250/60/60、4 folds、purge=max(7,h)、费用与指标。
差异：训练段最后 60 日只用于 conformal 校准，不参与拟合；门禁额外要求至少
2 个 folds 的 20bp 净 Sharpe 高于 K0，且候选自身 20bp 净 Sharpe 必须为正。只读、不写库、不修改生产链。

用法：
  python scripts/wp27_price_increment_readonly.py --db <DAL_DB> [--price-csv x.csv]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sqlite3
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DAL_DB = REPO / "19-数据访问层" / "data" / "dreambuddy_core.db"
OUT = ROOT / "reports" / "20261205_wp27_price_increment"
WP26_PATH = ROOT / "scripts" / "wp26_conditional_baseline_readonly.py"

spec = importlib.util.spec_from_file_location("wp26_conditional_baseline_readonly", WP26_PATH)
wp26 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wp26)

DIMS = ["C1", "C2", "C3", "C4", "C7", "C8", "news"]
HORIZONS = wp26.HORIZONS
TRAIN, TEST, STEP = wp26.TRAIN, wp26.TEST, wp26.STEP
CALIB = 60


def candidate_matrices(rows: list[dict], dims: list[str]) -> dict[str, np.ndarray]:
    price = np.array([r["past20"] for r in rows], dtype=float)[:, None]
    all_dims = wp26.vectorize(rows, dims)
    c1c7 = wp26.vectorize(rows, ["C1", "C7"])
    price_all = np.column_stack([price, all_dims])
    return {
        "K0_price": price,
        "K1_price_all": price_all,
        "K2_price_c1c7": np.column_stack([price, c1c7]),
        "K3_price_pool": price_all,
    }


def split_calibration(indices: list[int], size: int = CALIB) -> tuple[list[int], list[int]]:
    if len(indices) < 120:
        return indices, []
    return indices[:-size], indices[-size:]


def fit_candidate(X: np.ndarray, y: np.ndarray, fit_idx: list[int], h: int) -> np.ndarray:
    lam = wp26.inner_lambda(X[fit_idx], y[fit_idx], h)
    return wp26.ridge_fit(X[fit_idx], y[fit_idx], lam)


def spa_against_baseline(candidate: dict, baseline: dict) -> float:
    if np.allclose(candidate["_mu"], baseline["_mu"], rtol=0.0, atol=1e-12):
        return 1.0
    diff = [
        (a - y) ** 2 - (b - y) ** 2
        for a, b, y in zip(candidate["_mu"], baseline["_mu"], candidate["_y"], strict=False)
    ]
    if sum(diff) >= 0:  # 仅候选 MSE 优于基线时，才进入“更优”检验。
        return 1.0
    return wp26.bootstrap_p(diff)


def increment_verdict(candidate: dict, baseline: dict) -> str:
    if candidate.get("n", 0) < 120:
        return "INSUFFICIENT_SAMPLE"
    candidate_sr = (candidate.get("net_sharpe") or {}).get("20")
    baseline_sr = (baseline.get("net_sharpe") or {}).get("20")
    improving_folds = sum(1 for d in candidate.get("fold_delta_sharpe", []) if d > 0)
    if (
        candidate_sr is not None
        and candidate_sr > 0
        and baseline_sr is not None
        and candidate_sr > baseline_sr
        and candidate.get("spa_p") is not None
        and candidate["spa_p"] < 0.05
        and 0.90 <= candidate.get("cov95", 0.0) <= 0.98
        and candidate.get("ic", -1.0) > 0
        and improving_folds >= 2
    ):
        return "PASS"
    return "NO_INCREMENT"


def run_symbol(con, sym: str, members: list[str], price_override=None) -> dict:
    panel = wp26.build_panel(con, sym, members, price_override)
    if panel is None:
        return {"symbol": sym, "status": "NO_PRICE", "verdict": "INSUFFICIENT_SAMPLE"}
    rows = panel["rows"]
    matrices = candidate_matrices(rows, DIMS)
    valid_end = len(rows) - max(HORIZONS)
    folds = []
    start = 0
    while start + TRAIN + TEST <= len(rows):
        folds.append((start, start + TRAIN, min(start + TRAIN + TEST, valid_end)))
        start += STEP

    records = {h: {key: [] for key in matrices} for h in HORIZONS}
    last_betas = {}
    for fold_id, (a, b, c) in enumerate(folds):
        if b >= c:
            continue
        for h in HORIZONS:
            target = f"r{h}"
            tr_idx = [i for i in range(a, b - max(7, h)) if rows[i][target] is not None]
            te_idx = [i for i in range(b, c) if rows[i][target] is not None]
            if len(tr_idx) < 120 or len(te_idx) < 10:
                continue
            fit_idx, calib_idx = split_calibration(tr_idx)
            y = np.array([rows[i][target] for i in tr_idx])
            fit_positions = [tr_idx.index(i) for i in fit_idx]
            sig_te = np.array([max(rows[i]["sigma1"], 1e-6) * math.sqrt(h) for i in te_idx])
            sig_cal = np.array([max(rows[i]["sigma1"], 1e-6) * math.sqrt(h) for i in calib_idx])
            calib_rows = [rows[i] for i in calib_idx]
            te_rows = [rows[i] for i in te_idx]

            for key in ("K0_price", "K1_price_all", "K2_price_c1c7"):
                X = matrices[key]
                beta = fit_candidate(X, y, fit_positions, h)
                mu_cal = wp26.ridge_pred(beta, X[calib_idx]) if calib_idx else np.array([])
                mu_te = wp26.ridge_pred(beta, X[te_idx])
                mult = wp26.fit_calib(calib_rows, mu_cal, sig_cal, h)
                met = wp26.evaluate(te_rows, mu_te, sig_te * mult, h)
                if met:
                    records[h][key].append({"fold": fold_id, "rows": te_rows, "met": met})
                if key == "K1_price_all":
                    last_betas[str(h)] = [round(float(v), 6) for v in beta]

            # K3：跨 horizon 共享系数；每折只拟合一次，按当前 h 校准和预测。
            pool_idx = [i for i in range(a, b - max(HORIZONS)) if rows[i]["sigma1"] > 0]
            pool_fit, pool_cal = split_calibration(pool_idx)
            Xp, yp = [], []
            for hh in HORIZONS:
                for i in pool_fit:
                    value = rows[i][f"r{hh}"]
                    if value is not None:
                        Xp.append(matrices["K3_price_pool"][i])
                        yp.append(value / (rows[i]["sigma1"] * math.sqrt(hh)))
            if len(yp) >= 100:
                Xp_arr, yp_arr = np.array(Xp), np.array(yp)
                lam = wp26.inner_lambda(Xp_arr, yp_arr, 1)
                beta_pool = wp26.ridge_fit(Xp_arr, yp_arr, lam)
                cal_idx = [i for i in pool_cal if rows[i][target] is not None]
                cal_rows = [rows[i] for i in cal_idx]
                sig_pool_cal = np.array(
                    [max(rows[i]["sigma1"], 1e-6) * math.sqrt(h) for i in cal_idx]
                )
                mu_pool_cal = (
                    wp26.ridge_pred(beta_pool, matrices["K3_price_pool"][cal_idx]) * sig_pool_cal
                    if cal_idx
                    else np.array([])
                )
                mu_pool_te = wp26.ridge_pred(beta_pool, matrices["K3_price_pool"][te_idx]) * sig_te
                mult = wp26.fit_calib(cal_rows, mu_pool_cal, sig_pool_cal, h)
                met = wp26.evaluate(te_rows, mu_pool_te, sig_te * mult, h)
                if met:
                    records[h]["K3_price_pool"].append(
                        {"fold": fold_id, "rows": te_rows, "met": met}
                    )

    aggregated = {h: {} for h in HORIZONS}
    for h in HORIZONS:
        for key, items in records[h].items():
            all_rows, mus, sigmas = [], [], []
            for item in items:
                all_rows.extend(item["rows"])
                mus.extend(item["met"]["_mu"])
                sigmas.extend(item["met"]["_s"])
            if not all_rows:
                continue
            met = wp26.evaluate(all_rows, np.array(mus), np.array(sigmas), h)
            if met:
                met["folds"] = len(items)
                aggregated[h][key] = met

    h1 = aggregated[1]
    baseline = h1.get("K0_price")
    if baseline:
        baseline["net_sharpe"] = {
            str(bp): wp26.net_sharpe_from_arrays(baseline, bp) for bp in wp26.COSTS_BP
        }
    for key, met in h1.items():
        met["net_sharpe"] = {str(bp): wp26.net_sharpe_from_arrays(met, bp) for bp in wp26.COSTS_BP}
        skew, kurt = wp26.theil(met["_y"])
        sr10 = met["net_sharpe"]["10"]
        met["dsr"] = (
            round(wp26.deflated_sharpe(sr10, met["n"], 4, skew, kurt), 4)
            if sr10 is not None
            else None
        )
        if key != "K0_price" and baseline:
            met["spa_p"] = spa_against_baseline(met, baseline)
            deltas = []
            for item in records[1][key]:
                fold_id = item["fold"]
                base_item = next((x for x in records[1]["K0_price"] if x["fold"] == fold_id), None)
                if base_item:
                    cand_sr = wp26.net_sharpe_from_arrays(item["met"], 20)
                    base_sr = wp26.net_sharpe_from_arrays(base_item["met"], 20)
                    if cand_sr is not None and base_sr is not None:
                        deltas.append(round(cand_sr - base_sr, 4))
            met["fold_delta_sharpe"] = deltas
            met["increment_verdict"] = increment_verdict(met, baseline)
        else:
            met["spa_p"] = None
            met["fold_delta_sharpe"] = []
            met["increment_verdict"] = "BASELINE"

    verdicts = [m["increment_verdict"] for k, m in h1.items() if k != "K0_price"]
    verdict = "PASS" if "PASS" in verdicts else "NO_INCREMENT"
    if not baseline:
        verdict = "INSUFFICIENT_SAMPLE"
    return {
        "symbol": sym,
        "status": "OK",
        "n_price": panel["n_price"],
        "folds": len(folds),
        "coverage": panel["feats"]["avail"],
        "verdict": verdict,
        "betas_K1_last": last_betas,
        "metrics": {
            str(h): {
                key: {k: v for k, v in met.items() if not k.startswith("_")}
                for key, met in aggregated[h].items()
            }
            for h in HORIZONS
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DAL_DB))
    ap.add_argument("--as-of", default="2026-12-05")
    ap.add_argument("--symbols", default="BTC,ETH,SOL")
    ap.add_argument("--price-csv", default="")
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    members = wp26.load_members()
    price_override = None
    if args.price_csv:
        price_override = {}
        for line in Path(args.price_csv).read_text().splitlines():
            parts = line.split(",")
            if len(parts) == 3 and parts[0].isdigit():
                price_override.setdefault(parts[1].upper(), {})[int(parts[0])] = float(parts[2])

    output = {
        "as_of": args.as_of,
        "protocol": {
            "train": TRAIN,
            "test": TEST,
            "step": STEP,
            "calibration": CALIB,
            "horizons": HORIZONS,
            "k_candidates": 4,
            "costs_bp": wp26.COSTS_BP,
            "seed": wp26.SEED,
        },
        "symbols": [],
    }
    for sym in [s.strip().upper() for s in args.symbols.split(",") if s.strip()]:
        result = run_symbol(con, sym, members, price_override)
        result.pop("coverage", None)  # 大型逐日明细不写入报告；覆盖率沿用 WP2.6。
        output["symbols"].append(result)
    con.close()

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    lines = [
        "# WP2.7 价格趋势之上的八维增量只读实验",
        "",
        f"- 协议：outer WF {TRAIN}/{TEST}/{STEP}，4 folds；拟合与最后 {CALIB} 日校准段分离；K=4。",
        "- 对照：K0 仅价格趋势；K1 价格+七维；K2 价格+C1/C7；K3 价格+七维跨 horizon 共享。",
        "- PASS 需同时满足：候选20bp净Sharpe>0且>K0、SPA p<0.05、cov95∈[0.90,0.98]、IC>0、至少2折改善。",
        "",
        "| 标的 | 候选 | n | IC(1d) | 命中 | cov95 | 净Sharpe20bp | ΔSharpe vs K0 | SPA p | DSR | 判定 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for result in output["symbols"]:
        metrics = result.get("metrics", {}).get("1", {})
        base_sr = (metrics.get("K0_price", {}).get("net_sharpe") or {}).get("20")
        for key in ("K0_price", "K1_price_all", "K2_price_c1c7", "K3_price_pool"):
            met = metrics.get(key)
            if not met:
                continue
            sr = (met.get("net_sharpe") or {}).get("20")
            delta = round(sr - base_sr, 4) if sr is not None and base_sr is not None else None
            lines.append(
                f"| {result['symbol']} | {key} | {met['n']} | {met['ic']} | {met['hit']} | {met['cov95']} | "
                f"{sr} | {delta} | {met.get('spa_p')} | {met.get('dsr')} | {met.get('increment_verdict')} |"
            )
    lines += ["", "## 总体判定", ""]
    for result in output["symbols"]:
        lines.append(f"- {result['symbol']}: **{result['verdict']}**")
    (OUT / "findings.md").write_text("\n".join(lines), encoding="utf-8")
    print("WP27_DONE " + " ".join(f"{s['symbol']}={s['verdict']}" for s in output["symbols"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
