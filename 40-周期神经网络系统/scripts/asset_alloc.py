#!/usr/bin/env python3
"""资产配额引擎：SAA + 有界 TAA → allocation_plan.json（季度产物）。

定位（62 SPEC-62-周期资产配置表 v0.1.2）：
  - 独立引擎、独立产物、独立路由；不被 40 日更链路读取，不写任何表；
  - 输入：theory_cycle.json（康波/朱格拉/基钦相位）+ runtime/merrill_dual_run_*.json（美林象限）；
  - 输出：allocation_plan.json + weights_history.json（append-only）+ snapshots/alloc/{quarter}.json；
  - 康波 λ=0（不计权，仅矩阵展示）；计权三层 λ 与 params 完全一致，不做拟合；
  - 不产 direction、不写 macro_constraint.caps、不出价格目标、不接 11 域；
  - 异常一律 fail-open（写 degraded 产物，退出 0）。

口径（硬约束）：
  - 中性 = 绝对 pp 零和（Σ taa_neutral == 0），不是风险预算中性；
  - 活跃硬顶 ±5pp，相对变动上限 50%，±8pp 为代码不变量（断言）；
  - clamp 固定 3 次迭代，不收敛则不出 target（degraded=clamp_no_converge）；
  - 幂等键 = f"{as_of_quarter}|{params_version}|{saa_version}"（不含 data_cutoff）。
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "allocation_plan.v1"

BASE = Path(__file__).resolve().parent.parent
REPO_ROOT = BASE.parent
DEFAULT_PARAMS = BASE / "config" / "alloc_params.v2.json"
DEFAULT_OUT = BASE / "allocation_plan.json"
DEFAULT_HISTORY = BASE / "weights_history.json"
DEFAULT_SNAPSHOT_DIR = BASE / "snapshots" / "alloc"
DEFAULT_THEORY = BASE / "theory_cycle.json"
MERR_TO_GLOB = "runtime/merrill_dual_run_*.json"

COUNTED_CYCLES = ("merrill", "juglar", "kitchin")
ALL_CYCLES = ("kondratieff", "merrill", "juglar", "kitchin")


# ── 基础工具 ──────────────────────────────────────────────────────


def load_params(path=None) -> dict:
    with open(path or DEFAULT_PARAMS, encoding="utf-8") as f:
        return json.load(f)


def load_json(path) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def atomic_write_json(path, obj) -> None:
    """同目录 tmp 写入后 os.replace，避免跨进程读到半截 JSON。"""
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


def quarter_of(as_of: str) -> str:
    """'2026-Q4' 原样返回；'2026-12-20'/'2026-12' 折算到季度。"""
    raw = (as_of or "").strip()
    if not raw:
        raise ValueError("as_of is required")
    if len(raw) == 7 and raw[4] == "-" and raw[5] == "Q" and raw[6] in "1234":
        return raw
    month = int(raw[5:7])
    if not 1 <= month <= 12:
        raise ValueError(f"bad month in as_of: {raw}")
    return f"{raw[:4]}-Q{(month - 1) // 3 + 1}"


def latest_merrill(base: Path | None = None) -> tuple[dict | None, str | None]:
    pattern = str(base or BASE) + "/" + MERR_TO_GLOB
    files = sorted(glob.glob(pattern))
    if not files:
        return None, None
    latest = files[-1]
    return load_json(latest), latest


def _round_floats(obj, ndigits: int):
    if isinstance(obj, float):
        return round(obj, ndigits)
    if isinstance(obj, dict):
        return {k: _round_floats(v, ndigits) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round_floats(v, ndigits) for v in obj]
    return obj


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# ── 相位与信号 ────────────────────────────────────────────────────


def merrill_block(payload: dict | None, path: str | None) -> dict:
    """美林象限：优先 r40（indpro/cpi 代理口径），记录双跑是否一致。"""
    if not payload:
        return {"available": False, "reason": "merrill_runtime_missing"}
    r40 = payload.get("r40") if isinstance(payload.get("r40"), dict) else {}
    r29 = payload.get("r29") if isinstance(payload.get("r29"), dict) else {}
    quadrant = r40.get("quadrant") or payload.get("quadrant_40") or r29.get("quadrant")
    if quadrant not in ("reflation", "recovery", "overheat", "stagflation"):
        return {"available": False, "reason": "merrill_quadrant_missing"}
    return {
        "available": True,
        "path": path,
        "quadrant": quadrant,
        "quadrant_method": "indpro_cpi_proxy",
        "proxy": True,
        "dual_run_agree": payload.get("agree") if isinstance(payload.get("agree"), bool) else None,
        "as_of": payload.get("as_of"),
    }


def theory_block(payload: dict | None, path: str | None) -> dict:
    cycles = (
        (payload or {}).get("cycles") if isinstance((payload or {}).get("cycles"), dict) else {}
    )
    return {
        "available": bool(cycles),
        "path": path,
        "generated_at": (payload or {}).get("generated_at"),
        "contract_version": (payload or {}).get("contract_version"),
        "data_cutoff": (payload or {}).get("data_cutoff"),
        "phases": {
            cycle: (cycles.get(cycle) or {}).get("phase")
            for cycle in ("kondratieff", "juglar", "kitchin")
        },
    }


def build_phases(theory: dict, merrill: dict, params: dict) -> tuple[list[dict], dict, list[str]]:
    """相位 → 计权 λ（缺层重归一化）。返回 (phases, lambdas_effective, degraded)。"""
    degraded: list[str] = []
    rows = (params.get("matrix") or {}).get("rows") or []
    row_index = {(r.get("group"), r.get("phase")): i for i, r in enumerate(rows)}
    base_lambda = params.get("lambda") or {}
    evidence = params.get("literature_evidence_by_cycle") or {}

    observed = {
        "kondratieff": (theory.get("phases") or {}).get("kondratieff"),
        "merrill": merrill.get("quadrant") if merrill.get("available") else None,
        "juglar": (theory.get("phases") or {}).get("juglar"),
        "kitchin": (theory.get("phases") or {}).get("kitchin"),
    }

    effective = {cycle: float(base_lambda.get(cycle) or 0.0) for cycle in ALL_CYCLES}
    effective["kondratieff"] = 0.0  # D1：康波不计权

    # 缺层 → λ 归零并重归一化（jury: 美林缺→重归一化；两层缺→fail-closed）
    for cycle in COUNTED_CYCLES:
        phase = observed.get(cycle)
        if not phase:
            effective[cycle] = 0.0
            degraded.append(f"layer_missing:{cycle}")
        elif (cycle, phase) not in row_index:
            effective[cycle] = 0.0
            degraded.append(f"phase_without_row:{cycle}.{phase}")

    counted_sum = sum(effective[c] for c in COUNTED_CYCLES)
    if counted_sum <= 0:
        degraded.append("no_counted_layers")
        lambdas = dict.fromkeys(ALL_CYCLES, 0.0)
    elif abs(counted_sum - 1.0) > 1e-9:
        lambdas = {
            c: (effective[c] / counted_sum if c in COUNTED_CYCLES else 0.0) for c in ALL_CYCLES
        }
        degraded.append("lambda_renormalized")
    else:
        # 三层齐备：保留 params 原值（AC-A6：λ 与 params 完全一致）
        lambdas = {
            c: (float(base_lambda.get(c) or 0.0) if c in COUNTED_CYCLES else 0.0)
            for c in ALL_CYCLES
        }

    phases: list[dict] = []
    for cycle in ALL_CYCLES:
        phase = observed.get(cycle)
        lam = lambdas[cycle]
        phases.append(
            {
                "cycle": cycle,
                "phase": phase,
                "lambda": lam,
                "counts_weight": cycle in COUNTED_CYCLES and lam > 0,
                "literature_evidence": evidence.get(cycle),
                "row_index": row_index.get((cycle, phase)) if phase else None,
            }
        )
    return phases, lambdas, degraded


def raw_delta(phases: list[dict], params: dict) -> dict:
    rows = (params.get("matrix") or {}).get("rows") or []
    classes = params.get("classes") or []
    raw = dict.fromkeys(classes, 0.0)
    for entry in phases:
        lam = float(entry.get("lambda") or 0.0)
        idx = entry.get("row_index")
        if lam <= 0 or idx is None:
            continue
        delta = rows[idx].get("delta") or {}
        for c in classes:
            raw[c] += lam * float(delta.get(c, 0) or 0)
    return raw


# ── 投影与合成 ────────────────────────────────────────────────────


def project(delta: dict, saa: dict, constraints: dict) -> dict:
    """固定 3 次迭代：零和 → 绝对硬顶 → 相对上限；不收敛则返回 converged=False。"""
    cap = float(constraints.get("cap", 5.0))
    rel_cap = float(constraints.get("rel_cap", 0.5))
    max_iter = int(constraints.get("iterations", 3))
    tol = float(constraints.get("convergence_tol", 1e-9))
    classes = list(delta.keys())

    d = {c: float(delta[c]) for c in classes}
    clamped: set[str] = set()
    clamped_rel: set[str] = set()
    prev = None
    converged = False
    used = 0
    for i in range(1, max_iter + 1):
        used = i
        mean = sum(d.values()) / len(classes)
        d = {c: d[c] - mean for c in classes}
        for c in classes:
            if d[c] > cap:
                d[c] = cap
                clamped.add(c)
            elif d[c] < -cap:
                d[c] = -cap
                clamped.add(c)
        for c in classes:
            limit = rel_cap * float(saa[c])
            if abs(d[c]) > limit:
                d[c] = math.copysign(limit, d[c])
                clamped_rel.add(c)
        if prev is not None and max(abs(d[c] - prev[c]) for c in classes) < tol:
            converged = True
            break
        prev = dict(d)
    return {
        "neutral": d,
        "clamped": sorted(clamped),
        "clamped_rel": sorted(clamped_rel),
        "iterations": used,
        "converged": converged,
    }


def compose(phases: list[dict], params: dict) -> dict:
    """纯计算核心（无 I/O）：返回 raw/neutral/target/deltas/rel_delta/constraints/band。"""
    classes = params.get("classes") or []
    saa = {c: float((params.get("saa") or {}).get(c, 0.0)) for c in classes}
    constraints_cfg = params.get("constraints") or {}
    band_cfg = params.get("band") or {}
    turnover_cfg = params.get("turnover") or {}
    degraded: list[str] = []

    raw = raw_delta(phases, params)
    if not any(float(p.get("lambda") or 0.0) > 0 for p in phases):
        return {
            "saa": saa,
            "taa_raw": raw,
            "taa_neutral": None,
            "target": None,
            "deltas": None,
            "rel_delta": None,
            "constraints": {
                "cap": constraints_cfg.get("cap"),
                "rel_cap": constraints_cfg.get("rel_cap"),
                "invariant": constraints_cfg.get("invariant"),
                "crypto_cap": constraints_cfg.get("crypto_cap"),
                "cash_floor": constraints_cfg.get("cash_floor"),
                "budget_neutral": constraints_cfg.get("budget_neutral", "absolute_pp"),
                "iterations": 0,
                "clamped": [],
                "clamped_rel": [],
                "scale_factor": None,
            },
            "band": {
                "trigger_pp": band_cfg.get("trigger_pp"),
                "destination_pp": band_cfg.get("destination_pp"),
                "hit": [],
                "status": "no_target",
            },
            "turnover": {
                "est_annual_pct": None,
                "limit_pct": turnover_cfg.get("limit_pct"),
                "alarm": None,
            },
            "diagnostics": {
                "max_abs_delta": None,
                "max_abs_rel_delta": None,
                "corr_us_eq_us_sec": None,
                "corr_window": (params.get("diagnostics") or {}).get("corr_window"),
            },
            "degraded": degraded + ["no_counted_layers"],
        }

    proj = project(raw, saa, constraints_cfg)
    if not proj["converged"]:
        degraded.append("clamp_no_converge")
        return {
            "saa": saa,
            "taa_raw": raw,
            "taa_neutral": proj["neutral"],
            "target": None,
            "deltas": None,
            "rel_delta": None,
            "constraints": {
                "cap": constraints_cfg.get("cap"),
                "rel_cap": constraints_cfg.get("rel_cap"),
                "invariant": constraints_cfg.get("invariant"),
                "crypto_cap": constraints_cfg.get("crypto_cap"),
                "cash_floor": constraints_cfg.get("cash_floor"),
                "budget_neutral": constraints_cfg.get("budget_neutral", "absolute_pp"),
                "iterations": proj["iterations"],
                "clamped": proj["clamped"],
                "clamped_rel": proj["clamped_rel"],
                "scale_factor": None,
            },
            "band": {
                "trigger_pp": band_cfg.get("trigger_pp"),
                "destination_pp": band_cfg.get("destination_pp"),
                "hit": [],
                "status": "no_target",
            },
            "turnover": {
                "est_annual_pct": None,
                "limit_pct": turnover_cfg.get("limit_pct"),
                "alarm": None,
            },
            "diagnostics": {
                "max_abs_delta": None,
                "max_abs_rel_delta": None,
                "corr_us_eq_us_sec": None,
                "corr_window": (params.get("diagnostics") or {}).get("corr_window"),
            },
            "degraded": degraded,
        }

    neutral = proj["neutral"]
    weights = {c: saa[c] + neutral[c] for c in classes}
    weights = {c: max(0.0, v) for c, v in weights.items()}

    # 硬约束（不可配）：CRYPTO ≤ 20、CASH ≥ 8、单类 ≥ 0
    hard_clipped: list[str] = []
    crypto_cap = float(constraints_cfg.get("crypto_cap", 20.0))
    cash_floor = float(constraints_cfg.get("cash_floor", 8.0))
    if weights.get("CRYPTO", 0.0) > crypto_cap:
        weights["CRYPTO"] = crypto_cap
        hard_clipped.append("CRYPTO")
    if weights.get("CASH", 0.0) < cash_floor:
        weights["CASH"] = cash_floor
        hard_clipped.append("CASH")
    if hard_clipped:
        degraded.append("hard_bound_clip")

    total = sum(weights.values())
    scale = 100.0 / total if total > 0 else 1.0
    target = {c: weights[c] * scale for c in classes}
    deltas = {c: target[c] - saa[c] for c in classes}
    rel_delta = {c: (deltas[c] / saa[c] if saa[c] else 0.0) for c in classes}

    invariant = float(constraints_cfg.get("invariant", 8.0))
    if max(abs(deltas[c]) for c in classes) > invariant:
        degraded.append("invariant_violation")
        target = None
        deltas = None
        rel_delta = None
    else:
        if abs(scale - 1.0) > float(constraints_cfg.get("renorm_heavy_tol", 0.005)):
            degraded.append("renorm_heavy")

    hit = []
    if deltas is not None:
        trigger = float(band_cfg.get("trigger_pp", 5.0))
        hit = sorted([c for c in classes if abs(deltas[c]) >= trigger])

    if deltas is not None:
        est = round(sum(abs(deltas[c]) for c in classes), 2) if hit else 0.0
        alarm = est > float(turnover_cfg.get("limit_pct", 20.0))
        turnover = {
            "est_annual_pct": est,
            "limit_pct": turnover_cfg.get("limit_pct"),
            "alarm": alarm,
        }
        diagnostics = {
            "max_abs_delta": round(max(abs(deltas[c]) for c in classes), 6),
            "max_abs_rel_delta": round(max(abs(rel_delta[c]) for c in classes), 6),
            "corr_us_eq_us_sec": None,
            "corr_window": (params.get("diagnostics") or {}).get("corr_window"),
        }
        status = "triggered" if hit else "inside_band"
    else:
        turnover = {
            "est_annual_pct": None,
            "limit_pct": turnover_cfg.get("limit_pct"),
            "alarm": None,
        }
        diagnostics = {
            "max_abs_delta": None,
            "max_abs_rel_delta": None,
            "corr_us_eq_us_sec": None,
            "corr_window": (params.get("diagnostics") or {}).get("corr_window"),
        }
        status = "no_target"

    return {
        "saa": saa,
        "taa_raw": raw,
        "taa_neutral": neutral,
        "target": target,
        "deltas": deltas,
        "rel_delta": rel_delta,
        "constraints": {
            "cap": constraints_cfg.get("cap"),
            "rel_cap": constraints_cfg.get("rel_cap"),
            "invariant": constraints_cfg.get("invariant"),
            "crypto_cap": constraints_cfg.get("crypto_cap"),
            "cash_floor": constraints_cfg.get("cash_floor"),
            "budget_neutral": constraints_cfg.get("budget_neutral", "absolute_pp"),
            "iterations": proj["iterations"],
            "clamped": proj["clamped"],
            "clamped_rel": proj["clamped_rel"],
            "scale_factor": round(scale, 8),
            "hard_clipped": hard_clipped,
        },
        "band": {
            "trigger_pp": band_cfg.get("trigger_pp"),
            "destination_pp": band_cfg.get("destination_pp"),
            "hit": hit,
            "status": status,
        },
        "turnover": turnover,
        "diagnostics": diagnostics,
        "degraded": degraded,
    }


# ── 产物组装 ──────────────────────────────────────────────────────


def run_hash(plan_input: dict) -> str:
    payload = _round_floats(plan_input, 4)
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def build_plan(
    params: dict,
    theory: dict,
    merrill: dict,
    computed: dict,
    as_of_quarter: str,
    degraded: list[str],
    snapshot_path: str,
) -> dict:
    rows = (params.get("matrix") or {}).get("rows") or []
    phases = computed["phases"] if "phases" in computed else []
    h = run_hash(
        {
            "as_of_quarter": as_of_quarter,
            "saa": computed["saa"],
            "taa_raw": computed["taa_raw"],
            "taa_neutral": computed["taa_neutral"],
            "deltas": computed["deltas"],
            "target": computed["target"],
            "phases": phases,
            "matrix": rows,
            "constraints": {
                k: v
                for k, v in (computed.get("constraints") or {}).items()
                if k not in ("iterations", "scale_factor", "hard_clipped")
            },
        }
    )
    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of_quarter": as_of_quarter,
        "params_version": params.get("version"),
        "saa_version": params.get("saa_version"),
        "method": params.get("method"),
        "prior_level": params.get("prior_level"),
        "literature_evidence": params.get("literature_evidence"),
        "acknowledged_by": None,
        "acknowledged_at": None,
        "disclaimer": params.get("disclaimer"),
        "direction": None,
        "source": {
            "theory_cycle": {
                "path": theory.get("path"),
                "generated_at": theory.get("generated_at"),
                "contract_version": theory.get("contract_version"),
            },
            "merrill": {
                "path": merrill.get("path"),
                "quadrant": merrill.get("quadrant"),
                "quadrant_method": merrill.get("quadrant_method"),
                "proxy": merrill.get("proxy"),
                "dual_run_agree": merrill.get("dual_run_agree"),
            },
            "snapshot": snapshot_path,
        },
        "phases": phases,
        "matrix": {"cell_cap": (params.get("matrix") or {}).get("cell_cap"), "rows": rows},
        "saa": computed["saa"],
        "taa_raw": computed["taa_raw"],
        "taa_neutral": computed["taa_neutral"],
        "target": computed["target"],
        "deltas": computed["deltas"],
        "rel_delta": computed["rel_delta"],
        "constraints": computed["constraints"],
        "band": computed["band"],
        "turnover": computed["turnover"],
        "degradation_schedule": params.get("degradation_schedule"),
        "diagnostics": computed["diagnostics"],
        "run_hash": h,
        "idempotency_key": f"{as_of_quarter}|{params.get('version')}|{params.get('saa_version')}",
        "degraded": bool(degraded),
        "degraded_reasons": degraded,
    }


def append_history(history_path, plan: dict) -> tuple[dict, bool]:
    """append-only；同 quarter 同 run_hash 不重复写（AC-A7）。返回 (doc, appended)。"""
    doc = load_json(history_path) or {"schema": "weights_history.v1", "entries": []}
    entries = doc.get("entries") if isinstance(doc.get("entries"), list) else []
    same = [e for e in entries if e.get("as_of_quarter") == plan.get("as_of_quarter")]
    if any(e.get("run_hash") == plan.get("run_hash") for e in same):
        doc["history_conflict"] = len({e.get("run_hash") for e in same}) > 1
        return doc, False
    seq = max([int(e.get("seq") or 0) for e in entries] + [0]) + 1
    entries.append(
        {
            "seq": seq,
            "as_of_quarter": plan.get("as_of_quarter"),
            "target": _round_floats(plan.get("target") or {}, 4),
            "deltas": _round_floats(plan.get("deltas") or {}, 4),
            "hit": (plan.get("band") or {}).get("hit") or [],
            "run_hash": plan.get("run_hash"),
            "params_version": plan.get("params_version"),
            "saa_version": plan.get("saa_version"),
            "recorded_at": plan.get("generated_at"),
        }
    )
    doc["entries"] = entries
    hashes = {
        e.get("run_hash") for e in entries if e.get("as_of_quarter") == plan.get("as_of_quarter")
    }
    doc["history_conflict"] = len(hashes) > 1
    return doc, True


def write_snapshot(snapshot_dir, quarter: str, plan: dict) -> str:
    path = Path(snapshot_dir) / f"{quarter}.json"
    existing = load_json(path)
    if existing and existing.get("run_hash") == plan.get("run_hash"):
        return str(path)
    atomic_write_json(
        path,
        {
            "schema": "alloc_snapshot.v1",
            "as_of_quarter": quarter,
            "run_hash": plan.get("run_hash"),
            "captured_at": plan.get("generated_at"),
            "source": {k: v for k, v in (plan.get("source") or {}).items() if k != "snapshot"},
            "phases": plan.get("phases"),
        },
    )
    return str(path)


def run(
    as_of: str,
    params_path=None,
    theory_path=None,
    merrill_path=None,
    out_path=None,
    history_path=None,
    snapshot_dir=None,
) -> int:
    params = load_params(params_path)
    quarter = quarter_of(as_of)

    theory_raw = load_json(theory_path or DEFAULT_THEORY)
    theory = theory_block(theory_raw, str(theory_path or DEFAULT_THEORY))
    if merrill_path:
        merrill_raw = load_json(merrill_path)
        merrill = merrill_block(merrill_raw, str(merrill_path))
    else:
        merrill_raw, used_path = latest_merrill()
        merrill = merrill_block(merrill_raw, used_path)

    phases, _lambdas, phase_degraded = build_phases(theory, merrill, params)
    computed = compose(phases, params)
    computed["phases"] = phases
    degraded = list(dict.fromkeys(list(phase_degraded) + list(computed.get("degraded") or [])))

    placeholder_snapshot = f"{(params.get('sources') or {}).get('snapshot_dir')}/{quarter}.json"
    plan = build_plan(params, theory, merrill, computed, quarter, degraded, placeholder_snapshot)

    snap_dir = snapshot_dir or DEFAULT_SNAPSHOT_DIR
    plan["source"]["snapshot"] = write_snapshot(snap_dir, quarter, plan)

    hist_doc, appended = append_history(history_path or DEFAULT_HISTORY, plan)
    if plan.get("target") is not None:
        atomic_write_json(history_path or DEFAULT_HISTORY, hist_doc)

    atomic_write_json(out_path or DEFAULT_OUT, plan)
    print(
        f"[asset_alloc] as_of={quarter} target={'ok' if plan.get('target') else 'none'} "
        f"band={(plan.get('band') or {}).get('status')} degraded={plan.get('degraded')} "
        f"history_appended={appended} out={out_path or DEFAULT_OUT}",
        flush=True,
    )
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="资产配额引擎（SAA + 有界 TAA → allocation_plan.json）"
    )
    parser.add_argument(
        "--as-of", required=True, help="季度或日期，如 2026-Q4 / 2026-12-20（必填，不接受实时时钟）"
    )
    parser.add_argument("--params", default=None, help="参数文件")
    parser.add_argument("--theory", default=None, help="theory_cycle.json 路径")
    parser.add_argument(
        "--merrill", default=None, help="merrill_dual_run_*.json 路径（缺省取 runtime 最新）"
    )
    parser.add_argument("--out", default=None, help="产物路径")
    parser.add_argument("--history", default=None, help="weights_history.json 路径")
    parser.add_argument("--snapshot-dir", default=None, help="季度快照目录")
    args = parser.parse_args(argv)
    try:
        return run(
            args.as_of,
            args.params,
            args.theory,
            args.merrill,
            args.out,
            args.history,
            args.snapshot_dir,
        )
    except Exception as exc:  # noqa: BLE001 — fail-open：配额失败不得影响任何其他产物
        print(f"[asset_alloc] fail-open: {type(exc).__name__}: {exc}", flush=True)
        try:
            atomic_write_json(
                args.out or DEFAULT_OUT,
                {
                    "schema": SCHEMA,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "as_of_quarter": None,
                    "direction": None,
                    "disclaimer": "引擎异常降级产物；不输出任何权重",
                    "degraded": True,
                    "degraded_reasons": [f"engine_error:{type(exc).__name__}"],
                },
            )
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
