#!/usr/bin/env python3
"""周期定位与窗口引擎：组装 theory_cycle / nesting / merrill / allocation → cycle_forecast.json。

定位（SPEC-62-周期预测引擎 v0.2）：
  - 只读组装器：L1–L3、L5–L6 全部读既有产物，不重算相位、λ、clamp；
  - 唯一新增计算 = L4 窗口归一化（四类窗口统一 schema，不做插值/外推/拟合）；
  - 产物只读，供 3.1 前端与 62 研究；15 告警不接入；23/11/42/43/50 禁止消费；
  - 异常 fail-open：缺输入写 degraded 产物并 exit 0，不补造、不沿用旧值。

口径（硬约束）：
  - direction 恒 null；禁止 point_date / next_turn / target_price / expected_return；
  - 康波证据 C、改造美林 unresolved、预注册窗口当前 0 条；
  - target/deltas/constraints 与 allocation_plan.json 逐字段相等（E-AC4）；
  - 窗口 SOT 在 cycle_forecast.windows（E-AC15）；asset_alloc.py 不得反向读取本产物。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "cycle_forecast.v1"
ENGINE_VERSION = "cycle_forecast.v1.0"
DEFAULT_ROOT = Path(__file__).resolve().parents[2]
DOMAIN40 = "40-周期神经网络系统"
DOMAIN62 = "62-周期理论研究"

CYCLES = ("kondratieff", "kuznets", "juglar", "kitchin")
CYCLE_EVIDENCE = {"kondratieff": "C", "kuznets": "B", "juglar": "B", "kitchin": "B"}
CLASS_ORDER = ("CRYPTO", "US_EQ", "US_SEC", "CN_EQ", "GOLD", "COMM", "BOND", "CASH")
ASSET_LABELS = {
    "CRYPTO": "加密资产",
    "US_EQ": "美股宽基",
    "US_SEC": "美股行业/主题",
    "CN_EQ": "中国权益",
    "GOLD": "黄金",
    "COMM": "大宗商品",
    "BOND": "债券",
    "CASH": "现金/稳定币",
    "RISK_ASSET": "风险资产（未细分）",
}
FORBIDDEN_KEYS = ("point_date", "next_turn", "target_price", "expected_return")
DOMINANCE = {"1y": "kitchin", "3y": "juglar", "10y": "kuznets", "30y": "kondratieff"}
DISCLAIMER = (
    "本产物为周期定位与规则化参考，不含方向判断、价格目标或交易指令；"
    "窗口为历史典型区间，不是拐点预测；康波证据等级 C，样本不足两轮。"
)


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
    """'YYYY-MM' → 连续月序号（用于月差）。"""
    year, month = value[:4], value[5:7]
    return int(year) * 12 + (int(month) - 1)


def month_diff(start: str, end: str) -> int:
    return month_index(end) - month_index(start)


def quarter_of(raw: str) -> str:
    text = (raw or "").strip()
    if len(text) == 7 and text[4] == "-" and text[5] == "Q" and text[6] in "1234":
        return text
    month = int(text[5:7])
    return f"{text[:4]}-Q{(month - 1) // 3 + 1}"


def now_month() -> str:
    return datetime.now().astimezone().strftime("%Y-%m")


def age_days(value: str | None) -> int | None:
    if not value:
        return None
    try:
        text = value.replace("Z", "+00:00")
        ts = datetime.fromisoformat(text)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return max(0, (datetime.now(timezone.utc) - ts.astimezone(timezone.utc)).days)
    except ValueError:
        return None


def window_status(kind: str, start: str | None, end: str | None, as_of: str) -> str:
    if kind == "historical_cluster" or not start or not end:
        return "not_scored"
    if as_of < start:
        return "scheduled"
    if as_of > end:
        return "expired"
    return "open"


def horizon_of(start: str | None, end: str | None) -> int | None:
    if not start or not end:
        return None
    return month_diff(start, end)


def remaining_of(end: str | None, as_of: str) -> int | None:
    if not end:
        return None
    return max(0, month_diff(as_of, end))


# ── L5 资产映射（类归属为本仓映射） ───────────────────────────────


def classify_claim(claim: str) -> list[str]:
    """契约只给 claim，8 类归属由本仓按关键词映射；无法归类则返回空。"""
    if "商品" in claim:
        return ["COMM"]
    if "黄金" in claim:
        return ["GOLD"]
    if "现金" in claim:
        return ["CASH", "BOND"]
    if "风险资产" in claim:
        return ["RISK_ASSET"]
    return []


def build_asset_map(contract: dict, degraded: list[str]) -> list[dict]:
    entries = contract.get("asset_mapping")
    if not isinstance(entries, list):
        return []
    out: list[dict] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        claim = str(entry.get("claim") or "").strip()
        classes = classify_claim(claim)
        if not classes:
            degraded.append(f"asset_map_unmapped:{idx}")
            continue
        for asset in classes:
            out.append(
                {
                    "cycle": entry.get("cycle"),
                    "phase": entry.get("phase"),
                    "asset": asset,
                    "label": ASSET_LABELS[asset],
                    "claim": claim,
                    "claim_origin": "原文" if entry.get("card_ref") else "本仓推断",
                    "class_mapping_origin": "本仓映射",
                    "evidence_level": entry.get("evidence_level") or "C",
                    "apply_scope": "display_only",
                    "source_ref": f"theory_contract.v1.json#/asset_mapping/{idx}",
                }
            )
    return out


# ── L1 相位 / L2 嵌套 / L3 时钟 ───────────────────────────────────


def build_phases(theory: dict) -> list[dict]:
    raw = theory.get("cycles") if isinstance(theory.get("cycles"), dict) else {}
    out: list[dict] = []
    for cycle in CYCLES:
        data = raw.get(cycle) if isinstance(raw.get(cycle), dict) else {}
        if not data:
            continue
        out.append(
            {
                "cycle": cycle,
                "phase": data.get("phase"),
                "phase_from": data.get("phase_from"),
                "phase_to": data.get("phase_to"),
                "phase_since": data.get("phase_since"),
                "turning_point": data.get("turning_point"),
                "as_of_period": data.get("as_of_period"),
                "data_lag_months": data.get("data_lag_months"),
                "method": data.get("method"),
                "mode": data.get("mode") or "unknown",
                "confidence": data.get("confidence"),
                "disputed": data.get("disputed"),
                "evidence_level": CYCLE_EVIDENCE[cycle],
                "counts_weight": bool(data.get("counts_weight", False)),
                "direction": None,
                "source": f"theory_cycle.json#/cycles/{cycle}",
            }
        )
    return out


def build_nesting(theory: dict, generated_at: str | None) -> dict:
    raw = theory.get("nesting_view") or theory.get("nesting")
    if not isinstance(raw, dict) or not raw:
        return {"status": "unavailable", "source": "theory_cycle.json#/nesting"}
    if "constraint" in raw or "layers" in raw or "pairs" in raw:
        constraint = raw.get("constraint") if isinstance(raw.get("constraint"), dict) else {}
        return {
            **raw,
            "constraint_tier": constraint.get("tier"),
            "status": "available",
            "source": "theory_cycle.json#/nesting_view",
            "source_generated_at": generated_at,
        }
    consistent = raw.get("consistent")
    return {
        "schema": "nesting_summary.v1",
        "ratio": raw.get("ratio"),
        "implied_cycle_years": raw.get("implied_cycle_years") or {},
        "violations": raw.get("violations") or [],
        "consistent": consistent,
        "note": raw.get("note"),
        "constraint_tier": None,
        "ratio_verdict": (
            "consistent"
            if consistent is True
            else "violated" if consistent is False else "inconclusive"
        ),
        "dominance_by_horizon": DOMINANCE,
        "status": "available",
        "source": "theory_cycle.json#/nesting",
        "source_generated_at": generated_at,
    }


def latest_merrill(base: Path) -> tuple[dict | None, str | None]:
    files = sorted(glob.glob(str(base / "runtime" / "merrill_dual_run_*.json")))
    if not files:
        return None, None
    return load_json(Path(files[-1])), files[-1]


def build_clock(
    base: Path, theory: dict, nesting: dict, allocation: dict | None
) -> tuple[dict, list[str]]:
    degraded: list[str] = []
    payload, path = latest_merrill(base)
    merrill = None
    if payload:
        r40 = payload.get("r40") if isinstance(payload.get("r40"), dict) else {}
        r29 = payload.get("r29") if isinstance(payload.get("r29"), dict) else {}
        quadrant = r40.get("quadrant") or payload.get("quadrant_40") or r29.get("quadrant")
        if quadrant in ("reflation", "recovery", "overheat", "stagflation"):
            merrill = {
                "quadrant": quadrant,
                "method": "indpro_cpi_proxy",
                "proxy": True,
                "dual_run_agree": (
                    payload.get("agree") if isinstance(payload.get("agree"), bool) else None
                ),
                "as_of": payload.get("as_of"),
            }
        else:
            degraded.append("merrill_quadrant_missing")
    else:
        fallback = ((allocation or {}).get("source") or {}).get("merrill")
        if isinstance(fallback, dict) and fallback.get("quadrant"):
            merrill = {
                "quadrant": fallback["quadrant"],
                "method": fallback.get("quadrant_method") or "indpro_cpi_proxy",
                "proxy": bool(fallback.get("proxy", True)),
                "dual_run_agree": fallback.get("dual_run_agree"),
                "as_of": None,
            }
        else:
            degraded.append("merrill_missing")

    kd = (
        ((theory.get("cycles") or {}).get("kondratieff") or {})
        if isinstance(theory.get("cycles"), dict)
        else {}
    )
    phase_tag = {
        "tier": nesting.get("constraint_tier"),
        "source_cycle": "kondratieff",
        "source_phase": kd.get("phase"),
        "effect": "tag_only",
    }
    return {
        "merrill": merrill,
        "phase_tag": phase_tag if phase_tag["source_phase"] else None,
        "modified_merrill": {
            "status": "unresolved",
            "implemented_as": "baseline_quadrant_plus_phase_tag",
            "reason": "DISTILL §三 #4：改造规则未取得原书；不得臆造",
            "missing_evidence": "改造美林时钟专章正文",
        },
    }, degraded


# ── L4 窗口归一化（唯一新增计算） ─────────────────────────────────


def _base_window(
    *,
    wid: str,
    kind: str,
    cycle: str,
    phase: str | None,
    start: str | None,
    end: str | None,
    as_of: str,
    unit: str,
    granularity: str,
    asset_classes: list[str],
    basis: str,
    method_source: str,
    inferred_by_us: bool,
    evidence_level: str,
    confidence: str,
    disputed: bool,
    quality: str,
    status: str,
    note: str,
    citation: str | None = None,
    offset_days: list[int] | None = None,
) -> dict:
    entry = {
        "id": wid,
        "kind": kind,
        "cycle": cycle,
        "phase": phase,
        "from": start,
        "to": end,
        "unit": unit,
        "granularity": granularity,
        "horizon_months": horizon_of(start, end),
        "months_remaining": remaining_of(end, as_of),
        "asset_classes": asset_classes,
        "asset_class_origin": "本仓映射",
        "basis": basis,
        "method_source": method_source,
        "inferred_by_us": inferred_by_us,
        "evidence_level": evidence_level,
        "confidence": confidence,
        "disputed": disputed,
        "counts_weight": False,
        "window_quality": quality,
        "status": status,
        "judge": None,
        "note": note,
    }
    if citation:
        entry["citation"] = citation
    if offset_days is not None:
        entry["offset_days"] = offset_days
    return entry


def month_add(value: str, months: int) -> str:
    idx = month_index(value) + int(months)
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def _calendar_quarter(anchor: str, month_offset: int) -> str:
    idx = month_index(anchor) + int(month_offset)
    return f"{idx // 12:04d}-Q{idx % 12 // 3 + 1}"


def attach_predictions(windows: list[dict], predict: dict | None, as_of: str) -> list[dict]:
    """SPEC-63 §4.2：把 cycle_predict 的月数分布组装成日历日期（日期唯一出口，加性）。

    缺 cycle_predict.json → 原样返回（退回 v1.1 行为）。
    KM 超支撑（residual=null）→ 只标 prediction_tier=insufficient / status=unavailable，不出日期。
    """
    if not isinstance(predict, dict) or predict.get("schema") != "cycle_predict.v1":
        return windows
    preds = predict.get("predictions") or {}
    for w in windows:
        block = preds.get(w.get("cycle"))
        if not isinstance(block, dict):
            continue
        anchor = block.get("phase_since")
        if not anchor:
            continue
        turn = block.get("turn") or {}
        residual = turn.get("residual_months")
        tier = turn.get("tier") or "insufficient"
        ref = f"cycle_predict.json#predictions.{w.get('cycle')}.turn"
        if not residual or not residual.get("p50"):
            w["prediction_tier"] = "insufficient"
            w["prediction_status"] = "unavailable"
            w["prediction_ref"] = ref
            continue

        lo_bound, hi_bound = w.get("from"), w.get("to")

        # 月数残差是「自 as_of 起的剩余月数」（cycle_predict.turn.residual_basis），
        # 故日历换算 = phase_since + elapsed_months + 残差；缺 elapsed 时按 as_of 与 anchor 之差补。
        elapsed_raw = block.get("elapsed_months")
        if isinstance(elapsed_raw, (int, float)):
            base_elapsed = int(elapsed_raw)
        else:
            base_elapsed = max(0, month_index(as_of) - month_index(anchor))

        def clamp(
            month: str, lo: str | None = lo_bound, hi: str | None = hi_bound
        ) -> tuple[str, bool]:
            if lo and month_index(month) < month_index(lo):
                return lo, True
            if hi and month_index(month) > month_index(hi):
                return hi, True
            return month, False

        point, clipped = clamp(month_add(anchor, int(residual["p50"]) + base_elapsed))
        c50_lo, clip50a = clamp(month_add(anchor, int(residual["p25"]) + base_elapsed))
        c50_hi, clip50b = clamp(month_add(anchor, int(residual["p75"]) + base_elapsed))
        c90_lo, clip90a = clamp(month_add(anchor, int(residual["p05"]) + base_elapsed))
        c90_hi, clip90b = clamp(month_add(anchor, int(residual["p95"]) + base_elapsed))
        clipped = clipped or clip50a or clip50b or clip90a or clip90b

        status = "scheduled"
        if clipped:
            status = "consistency_violation"
            if tier == "experimental":
                tier = "insufficient"
        elif month_index(point) < month_index(as_of):
            status = "pending_confirmation"

        prob = block.get("probability") or {}
        w["point_est"] = point
        w["ci50"] = [c50_lo, c50_hi]
        w["ci90"] = [c90_lo, c90_hi]
        w["p_turn_in_12m"] = prob.get("p_turn_in_12m")
        w["quarter_table"] = [
            {
                "quarter": _calendar_quarter(anchor, base_elapsed + 3 * (int(row["q"]) + 1)),
                "p_turn": row.get("p_turn"),
                "cum_p_turn": row.get("cum_p_turn"),
            }
            for row in prob.get("quarter_offset") or []
        ]
        w["prediction_tier"] = tier
        w["prediction_status"] = status
        w["prediction_ref"] = ref
        w["prediction_tier_reason"] = turn.get("tier_reason")
        w["prediction_n_durations"] = turn.get("n_durations")
        w["prediction_disagreement"] = turn.get("disagreement")
        val = ((predict.get("validation") or {}).get("metrics") or {}).get(w.get("cycle")) or {}
        w["prediction_metrics"] = {
            "coverage_50": val.get("coverage_50"),
            "coverage_90": val.get("coverage_90"),
            "brier_skill": val.get("brier_skill"),
            "mae_months": val.get("mae_months"),
            "n_episodes": val.get("n_episodes"),
            "n_month_obs": val.get("n_month_obs"),
            "evaluated_at": (predict.get("validation") or {}).get("evaluated_at"),
        }
    return windows


def build_windows(
    base: Path,
    contract: dict,
    theory: dict,
    asset_map: list[dict],
    as_of: str,
    degraded: list[str],
) -> tuple[list[dict], bool]:
    windows: list[dict] = []
    cycles = theory.get("cycles") if isinstance(theory.get("cycles"), dict) else {}

    def classes_for(cycle: str, phase: str | None) -> list[str]:
        found = {
            e["asset"]
            for e in asset_map
            if e.get("cycle") == cycle and e.get("phase") == phase and e.get("asset") in CLASS_ORDER
        }
        return [c for c in CLASS_ORDER if c in found]

    # 1) 康波日历窗口
    kd = cycles.get("kondratieff") if isinstance(cycles.get("kondratieff"), dict) else {}
    if kd.get("phase"):
        table = ((contract.get("cycles") or {}).get("kondratieff") or {}).get("phase_table") or {}
        phases = table.get("phases") if isinstance(table.get("phases"), list) else []
        match = next((p for p in phases if p.get("phase") == kd.get("phase")), None)
        if match and match.get("from") and match.get("to"):
            start, end = f"{match['from']}-01", f"{match['to']}-12"
            windows.append(
                _base_window(
                    wid=f"W-KD-{str(kd['phase']).upper()}",
                    kind="phase_calendar",
                    cycle="kondratieff",
                    phase=kd.get("phase"),
                    start=start,
                    end=end,
                    as_of=as_of,
                    unit="month",
                    granularity="year_to_month",
                    asset_classes=classes_for("kondratieff", kd.get("phase")),
                    basis="contract.phase_table(kd.v1)",
                    method_source="原文",
                    inferred_by_us=False,
                    evidence_level="C",
                    confidence="low",
                    disputed=bool(table.get("disputed", True)),
                    quality="calendar_only",
                    status=window_status("phase_calendar", start, end, as_of),
                    note="文献分期区间，非本仓预测；月起止为本仓按年换算；两版分期并存",
                    citation="theory_contract.v1.json#/cycles/kondratieff/phase_table",
                )
            )
        else:
            degraded.append("kd_phase_table_missing")

    # 2) 三层持续期窗口
    for cycle in ("kuznets", "juglar", "kitchin"):
        data = cycles.get(cycle) if isinstance(cycles.get(cycle), dict) else {}
        projection = data.get("projection") if isinstance(data.get("projection"), dict) else None
        if not projection or not projection.get("window"):
            degraded.append(f"projection_missing:{cycle}")
            continue
        window = projection.get("window") or []
        if len(window) != 2:
            degraded.append(f"projection_bad_window:{cycle}")
            continue
        start, end = window[0], window[1]
        phase = data.get("phase")
        windows.append(
            _base_window(
                wid=f"W-{cycle.upper()}-DUR",
                kind="duration_window",
                cycle=cycle,
                phase=phase,
                start=start,
                end=end,
                as_of=as_of,
                unit="month",
                granularity="month",
                asset_classes=classes_for(cycle, phase),
                basis="theory_cycle.projection.window",
                method_source="本仓推断",
                inferred_by_us=True,
                evidence_level="B",
                confidence=data.get("confidence") or "low",
                disputed=bool(data.get("disputed", False)),
                quality="duration_frequency",
                status=window_status("duration_window", start, end, as_of),
                note="历史均长/2 ± 均长/4 的典型持续期，非拐点预言",
                citation=f"theory_cycle.json#/cycles/{cycle}/projection/window",
            )
        )

    # 3) 减半历史聚类（日偏移）
    halving = theory.get("halving") if isinstance(theory.get("halving"), dict) else {}
    historical = ((halving.get("anchor") or {}).get("historical_cycles")) or []
    peaks = [
        c.get("peak_after_days") for c in historical if isinstance(c.get("peak_after_days"), int)
    ]
    bottoms = [
        c.get("bottom_after_days")
        for c in historical
        if isinstance(c.get("bottom_after_days"), int)
    ]
    if peaks:
        windows.append(
            _base_window(
                wid="W-HALV-TOP",
                kind="historical_cluster",
                cycle="halving",
                phase=None,
                start=None,
                end=None,
                as_of=as_of,
                unit="day_offset",
                granularity="day",
                asset_classes=[],
                basis="theory_cycle.halving.anchor.historical_cycles[*].peak_after_days",
                method_source="本仓推断",
                inferred_by_us=True,
                evidence_level="C",
                confidence="low",
                disputed=False,
                quality="historical_cluster",
                status="not_scored",
                note="减半后顶部时间聚类（样本 3 轮）；日偏移，非拐点预测",
                citation="theory_cycle.json#/halving/anchor/historical_cycles",
                offset_days=[min(peaks), max(peaks)],
            )
        )
    if bottoms:
        windows.append(
            _base_window(
                wid="W-HALV-BOTTOM",
                kind="historical_cluster",
                cycle="halving",
                phase=None,
                start=None,
                end=None,
                as_of=as_of,
                unit="day_offset",
                granularity="day",
                asset_classes=[],
                basis="theory_cycle.halving.anchor.historical_cycles[*].bottom_after_days",
                method_source="本仓推断",
                inferred_by_us=True,
                evidence_level="C",
                confidence="low",
                disputed=False,
                quality="historical_cluster",
                status="not_scored",
                note="减半后底部时间聚类（样本 3 轮）；日偏移，非拐点预测",
                citation="theory_cycle.json#/halving/anchor/historical_cycles",
                offset_days=[min(bottoms), max(bottoms)],
            )
        )

    # 4) 预注册窗口（可缺）
    prereg_path = base / "config" / "windows.json"
    raw = load_json(prereg_path)
    entries = raw.get("windows") if isinstance(raw, dict) else raw
    available = isinstance(entries, list) and bool(entries)
    if available:
        for i, item in enumerate(entries):
            if not isinstance(item, dict) or not item.get("from") or not item.get("to"):
                continue
            start, end = item["from"], item["to"]
            classes = [c for c in item.get("asset_classes", []) if c in CLASS_ORDER]
            windows.append(
                _base_window(
                    wid=item.get("id") or f"W-REG-{i + 1}",
                    kind="preregistered",
                    cycle=item.get("cycle") or "kondratieff",
                    phase=item.get("phase"),
                    start=start,
                    end=end,
                    as_of=as_of,
                    unit="month",
                    granularity="month",
                    asset_classes=classes,
                    basis="config/windows.json",
                    method_source="本仓推断",
                    inferred_by_us=True,
                    evidence_level=item.get("evidence_level") or "C",
                    confidence=item.get("confidence") or "low",
                    disputed=bool(item.get("disputed", False)),
                    quality="preregistered",
                    status=(
                        item.get("status")
                        if item.get("status")
                        in ("pending", "hit", "miss", "open", "expired", "scheduled")
                        else "pending"
                    ),
                    note=item.get("note") or "人工预注册窗口，待到期评分",
                    citation="config/windows.json",
                )
            )
    return windows, available


# ── L6 配比 / 规则 / 缺口 ─────────────────────────────────────────


def build_allocation(
    base: Path, as_of_arg: str | None, degraded: list[str]
) -> tuple[dict, dict | None, str | None]:
    payload = load_json(base / "allocation_plan.json")
    if not payload:
        degraded.append("allocation_missing")
        return {"status": "unavailable"}, None, None
    required = ("as_of_quarter", "saa", "target", "deltas", "run_hash")
    if not all(payload.get(k) for k in required):
        degraded.append("allocation_incomplete")
        return {"status": "unavailable"}, payload, None

    conflict = None
    if as_of_arg:
        arg_q = quarter_of(as_of_arg)
        if arg_q != payload.get("as_of_quarter"):
            conflict = "as_of_conflict"
            degraded.append(conflict)

    constraint_status = "not_implemented"
    constraint = payload.get("kondratieff_constraint")
    if isinstance(constraint, dict):
        constraint_status = constraint.get("status") or "not_applied"

    block = {
        "status": "stale" if conflict else "available",
        "as_of_quarter": payload.get("as_of_quarter"),
        "saa_version": payload.get("saa_version"),
        "params_version": payload.get("params_version"),
        "method": payload.get("method"),
        "prior_level": payload.get("prior_level"),
        "literature_evidence": payload.get("literature_evidence"),
        "source_generated_at": payload.get("generated_at"),
        "acknowledged_by": payload.get("acknowledged_by"),
        "acknowledged_at": payload.get("acknowledged_at"),
        "rel_delta": payload.get("rel_delta"),
        "saa": payload.get("saa"),
        "target": payload.get("target"),
        "deltas": payload.get("deltas"),
        "taa_raw": payload.get("taa_raw"),
        "taa_neutral": payload.get("taa_neutral"),
        "constraints": payload.get("constraints") or {},
        "band": payload.get("band") or {},
        "turnover": payload.get("turnover") or {},
        "kondratieff_constraint": constraint,
        "kondratieff_constraint_status": constraint_status,
        "run_hash": payload.get("run_hash"),
        "idempotency_key": payload.get("idempotency_key"),
    }
    if isinstance(payload.get("degradation_schedule"), dict):
        block["degradation_schedule"] = payload["degradation_schedule"]
    return block, payload, conflict


def build_rules(root: Path, degraded: list[str]) -> tuple[dict, str | None]:
    payload = load_json(root / DOMAIN62 / "config" / "cycle_engine_rules.v1.json")
    if not payload or not isinstance(payload.get("rules"), list):
        degraded.append("rules_missing")
        return {
            "version": None,
            "effective": [],
            "unresolved": [],
            "rejected": [],
            "not_triggered": [],
            "gap_only": [],
        }, None
    by_status: dict[str, list[str]] = {}
    for rule in payload["rules"]:
        status = rule.get("engineering_status")
        by_status.setdefault(status, []).append(rule.get("id"))
    gap_only = ["R10"]
    effective = [
        rid
        for status in ("computable", "partial", "shadow_only", "display_only")
        for rid in by_status.get(status, [])
        if rid not in gap_only
    ]
    return {
        "version": payload.get("rule_set_version"),
        "effective": sorted(effective),
        "unresolved": sorted(by_status.get("unresolved", [])),
        "rejected": sorted(by_status.get("rejected", [])),
        "not_triggered": [],
        "gap_only": gap_only,
    }, payload.get("rule_set_version")


def build_gaps(preregistered_available: bool) -> list[dict]:
    gaps = [
        {
            "item": "房地产（REITs）",
            "status": "class_missing",
            "impact": "库兹涅茨层无法映射到可配资产",
        },
        {"item": "美元指数（DXY）", "status": "class_missing", "impact": "R10 仅能叙事"},
        {"item": "中国商品", "status": "class_missing", "impact": "无对应资产类，不映射"},
        {"item": "人民币资产", "status": "class_missing", "impact": "无对应资产类，不映射"},
        {
            "item": "改造美林时钟规则",
            "status": "evidence_missing",
            "impact": "clock.modified_merrill 恒 unresolved",
        },
    ]
    if not preregistered_available:
        gaps.append(
            {
                "item": "预注册窗口",
                "status": "not_implemented",
                "impact": "无到期评分，window_quality 最高只到 duration_frequency",
            }
        )
    return gaps


# ── 组装 ──────────────────────────────────────────────────────────


def build_forecast(
    root: Path | None = None, as_of: str | None = None, as_of_month: str | None = None
) -> dict:
    root = Path(root) if root else DEFAULT_ROOT
    base = root / DOMAIN40
    as_of_month = as_of_month or now_month()
    degraded: list[str] = []

    theory = load_json(base / "theory_cycle.json")
    if not theory:
        degraded.append("theory_cycle_missing")
        theory = {}
    contract = load_json(root / DOMAIN62 / "theory_contract.v1.json")
    if not contract:
        degraded.append("contract_missing")
        contract = {}

    phases = build_phases(theory)
    nesting = build_nesting(theory, theory.get("generated_at"))
    allocation, allocation_payload, as_of_conflict = build_allocation(base, as_of, degraded)
    clock, clock_degraded = build_clock(base, theory, nesting, allocation_payload)
    degraded.extend(clock_degraded)

    as_of_quarter = allocation_payload.get("as_of_quarter") if allocation_payload else None
    if as_of:
        as_of_quarter = quarter_of(as_of)
    if not as_of_quarter:
        as_of_quarter = quarter_of(as_of_month + "-01")

    asset_map = build_asset_map(contract, degraded)
    windows, preregistered_available = build_windows(
        base, contract, theory, asset_map, as_of_month, degraded
    )
    windows = attach_predictions(windows, load_json(base / "cycle_predict.json"), as_of_month)
    rules, rule_set_version = build_rules(root, degraded)

    data_cutoffs = [p["as_of_period"] for p in phases if p.get("as_of_period")]
    data_cutoff = min(data_cutoffs) if data_cutoffs else None

    stale_inputs: list[str] = []
    stale_reasons: list[str] = []
    ages = {
        "theory_cycle": age_days(theory.get("generated_at")),
        "allocation_plan": age_days((allocation_payload or {}).get("generated_at")),
        "merrill": age_days((clock.get("merrill") or {}).get("as_of")),
    }
    thresholds = {"theory_cycle": 45, "allocation_plan": 130, "merrill": 45}
    for name, age in ages.items():
        if age is not None and age > thresholds[name]:
            stale_inputs.append(f"{name}:{age}d")
    if as_of_conflict:
        stale_reasons.append("as_of_conflict")
    if stale_inputs:
        stale_reasons.append("input_age_threshold")

    if degraded:
        status = "degraded"
    elif stale_inputs or stale_reasons:
        status = "stale"
    else:
        status = "ok"

    capability = {
        "phase_position": "available" if phases else "unavailable",
        "nesting": "available" if nesting.get("status") == "available" else "unavailable",
        "clock": "available_proxy" if clock.get("merrill") else "unavailable",
        "modified_merrill": "unavailable",
        "window": "partial" if windows else "unavailable",
        "preregistered_window": "available" if preregistered_available else "not_implemented",
        "point_turn": (
            "partial"
            if any(
                w.get("point_est") or w.get("prediction_status") == "pending_confirmation"
                for w in windows
            )
            else "unavailable"
        ),
        "asset_map": "partial" if asset_map else "unavailable",
        "allocation": (
            allocation.get("status")
            if allocation.get("status") in ("available", "stale")
            else "unavailable"
        ),
        "direction_vote": "forbidden",
    }

    return {
        "schema": SCHEMA,
        "engine_version": ENGINE_VERSION,
        "rule_set_version": rule_set_version,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "as_of_quarter": as_of_quarter,
        "as_of_month": as_of_month,
        "data_cutoff": data_cutoff,
        "status": status,
        "not_a_forecast": True,
        "degraded": sorted(set(degraded)),
        "stale_inputs": stale_inputs,
        "stale_reasons": sorted(set(stale_reasons)),
        "capability": capability,
        "phases": phases,
        "nesting": nesting,
        "clock": clock,
        "windows": windows,
        "preregistered_available": preregistered_available,
        "asset_map": asset_map,
        "gaps": build_gaps(preregistered_available),
        "rules": rules,
        "allocation": allocation,
        "disclaimer": DISCLAIMER,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="周期定位与窗口引擎（只读组装器）")
    parser.add_argument("--root", default=None, help="仓库根（默认按脚本位置推导）")
    parser.add_argument("--as-of", default=None, help="季度或月份，如 2026-Q4 / 2026-12")
    parser.add_argument("--now", default=None, help="测试用 as_of_month，如 2026-12")
    parser.add_argument("--out", default=None, help="输出路径（默认 40/cycle_forecast.json）")
    parser.add_argument("--write", action="store_true", help="落盘；缺省只打印")
    args = parser.parse_args(argv)

    root = Path(args.root) if args.root else DEFAULT_ROOT
    payload = build_forecast(root=root, as_of=args.as_of, as_of_month=args.now)
    if args.write:
        out = Path(args.out) if args.out else root / DOMAIN40 / "cycle_forecast.json"
        atomic_write_json(out, payload)
        print(f"wrote {out} status={payload['status']}")
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
