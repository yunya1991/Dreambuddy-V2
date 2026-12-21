"""季度配额时间线（allocation_timeline.v1）：append-only 季度快照。

定义：62-周期理论研究/SPEC-64-多维评分与案例类比推演-v0.1.md §6.2
     + 62-周期理论研究/docs/DESIGN-64-cycle-analog-data.md §5.1（rev 契约）
铁律：
- append-only：历史季度行不被改写；同季度每次**有效**写入 rev+1，旧行保留（可回看口径演进）。
- 幂等：同 quarter + 同 run_hash 重跑整体 no-op，不写盘。
- 不回溯：类比项依赖当期五维快照，历史季度无法事后重算 → 只写当期一行，禁止伪造历史行。
- 不补造：tilt 缺失或字段缺失输出 {} / 0 / null，不编默认档位。
- forecast：未来 N 个季度的按季度推演，每次运行重建（不 append、不进 rows、不进 run_hash）；
  w_eff 取 SPEC-63 §3.6：w_eff = p_turn_in_12m，低于 0.20 下限则档位全 0（维持）；
  本脚本只透传当期 tilt 的 grades/actions/pp_range，不用 conditional_pp 现算档位。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ALLOC = ROOT / "allocation_plan.json"
DEFAULT_PREDICT = ROOT / "cycle_predict.json"
DEFAULT_OUT = ROOT / "allocation_timeline.json"

SCHEMA = "allocation_timeline.v1"
TIER_ORDER = {"insufficient": 0, "experimental": 1, "validated": 2}
# tilt 动作词（cycle_predict.build_tilt 的 overweight/underweight）→ 本表只用相对档位词
ACTION_MAP = {"overweight": "add", "underweight": "reduce", "maintain": "maintain"}
NOTE = (
    "历史季度未回溯：类比项依赖当期五维快照，无法事后重算；" "本表 append-only，每季度运行一次累加"
)
NOTE_NO_TILT = "；allocation_tilt 缺失：grades/actions/pp_range 留空（不补造）"
POLICY = {"append_only": True, "idempotent_key": "quarter+run_hash", "rewrite_forbidden": True}

# forecast（未来季度推演）口径
DEFAULT_HORIZON = 4
MAX_HORIZON = 8
TURN_THRESHOLD = 0.5
SCENARIO_RULE = (
    "cum_p_turn ≥ 0.5 当季切至 next_phase，否则维持 phase_now；"
    "概率取自 kitchin.probability.quarter_offset"
)
FORECAST_NOTE = (
    "档位照抄当期 tilt 快照（grade_from_pp(w_eff×条件 delta)）；"
    "conditional_pp 为相位切换后的条件 delta（分），不是 pp"
)


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def atomic_write_json(path: Path, obj: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)


def tilt_items(predict: dict) -> list[dict] | None:
    """allocation_tilt.tilt；缺失返回 None（区别于「有 tilt 但为空」）。"""
    tilt = (predict.get("allocation_tilt") or {}).get("tilt")
    if not isinstance(tilt, list):
        return None
    return [it for it in tilt if isinstance(it, dict) and it.get("asset")]


def phase_key_of(alloc: dict, predict: dict) -> str:
    kitchin = ((predict.get("predictions") or {}).get("kitchin") or {}).get("phase_now")
    juglar = next(
        (p.get("phase") for p in alloc.get("phases") or [] if p.get("cycle") == "juglar"),
        None,
    )
    return f"kitchin:{kitchin or 'unavailable'} / juglar:{juglar or 'unavailable'}"


def pick_tier(items: list[dict]) -> str | None:
    """tier 取众数；并列取最低档（保守）。"""
    tiers = [it.get("tier") for it in items if it.get("tier") in TIER_ORDER]
    if not tiers:
        return None
    counts = Counter(tiers)
    top = max(counts.values())
    return min((t for t in counts if counts[t] == top), key=lambda t: TIER_ORDER[t])


def tilt_snapshot(items: list[dict] | None) -> tuple[dict, dict, dict]:
    """tilt 列表 → (grades, actions, pp_range)；缺字段输出 0 / None / [0,0]，不补造。"""
    grades: dict[str, int] = {}
    actions: dict[str, str | None] = {}
    pp_range: dict[str, list[float]] = {}
    for it in items or []:
        asset = it["asset"]
        grade = it.get("grade")
        grades[asset] = int(grade) if isinstance(grade, (int, float)) else 0
        actions[asset] = ACTION_MAP.get(it.get("action"))
        pp = it.get("pp_range")
        pp_range[asset] = (
            [round(float(pp[0]), 2), round(float(pp[1]), 2)]
            if isinstance(pp, list) and len(pp) == 2
            else [0.0, 0.0]
        )
    return grades, actions, pp_range


def build_row(alloc: dict, predict: dict, *, written_at: str) -> dict:
    """当期一行；rev/supersedes_rev 由 merge_rows 填。"""
    items = tilt_items(predict)
    grades, actions, pp_range = tilt_snapshot(items)
    row = {
        "quarter": alloc.get("as_of_quarter"),
        "rev": None,
        "run_hash": None,
        "params_version": predict.get("params_version"),
        "supersedes_rev": None,
        "phase_key": phase_key_of(alloc, predict),
        "composite": (predict.get("factors_now") or {}).get("composite"),
        "grades": grades,
        "actions": actions,
        "pp_range": pp_range,
        "tier": pick_tier(items or []),
        "analog_included": bool(predict.get("analog_assets")),
        "note": NOTE if items is not None else NOTE + NOTE_NO_TILT,
        "written_at": written_at,
    }
    row["run_hash"] = run_hash(alloc, predict, row)
    return row


def run_hash(alloc: dict, predict: dict, row: dict) -> str:
    """关键输入指纹：季度 + 口径版本 + 上游指纹 + 本行内容。"""
    payload = {
        "quarter": row.get("quarter"),
        "params_version": row.get("params_version"),
        "alloc_run_hash": alloc.get("run_hash"),
        "predict_input_fingerprint": predict.get("input_fingerprint"),
        "phase_key": row.get("phase_key"),
        "composite": row.get("composite"),
        "grades": row.get("grades"),
        "actions": row.get("actions"),
        "pp_range": row.get("pp_range"),
        "tier": row.get("tier"),
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(blob.encode()).hexdigest()


def merge_rows(old_rows: list[dict], row: dict) -> tuple[list[dict], bool]:
    """append-only 合并：同 quarter 同 run_hash → no-op；否则 rev=max+1 追加。"""
    same = [r for r in old_rows if r.get("quarter") == row["quarter"]]
    if any(r.get("run_hash") == row["run_hash"] for r in same):
        return old_rows, False
    max_rev = max((int(r.get("rev") or 0) for r in same), default=0)
    row["rev"] = max_rev + 1
    row["supersedes_rev"] = max_rev if same else None
    return [*old_rows, row], True


def quarter_add(base: str | None, offset: int) -> str | None:
    """季度递推：'2026-Q4' + 1 → '2027-Q1'（跨年正确）；无法解析返回 None。"""
    if not isinstance(base, str):
        return None
    parts = base.strip().upper().split("-")
    if len(parts) != 2:
        return None
    year_txt, q_txt = parts[0].strip(), parts[1].strip()
    if len(q_txt) != 2 or q_txt[0] != "Q" or q_txt[1] not in "1234" or not year_txt.isdigit():
        return None
    idx = int(year_txt) * 4 + (int(q_txt[1]) - 1) + offset
    return f"{idx // 4}-Q{idx % 4 + 1}"


def kitchin_block(predict: dict) -> dict:
    return (predict.get("predictions") or {}).get("kitchin") or {}


def probability_by_offset(predict: dict) -> dict[int, dict]:
    """kitchin.probability.quarter_offset → {q: 概率行}。"""
    rows = (kitchin_block(predict).get("probability") or {}).get("quarter_offset")
    if not isinstance(rows, list):
        return {}
    out: dict[int, dict] = {}
    for it in rows:
        if not isinstance(it, dict):
            continue
        q = it.get("q")
        if isinstance(q, int) and not isinstance(q, bool):
            out[q] = it
    return out


def conditional_pp_map(predict: dict) -> dict | None:
    """allocation_tilt.conditional_view（asset→分）原样透传；缺失返回 None。"""
    view = (predict.get("allocation_tilt") or {}).get("conditional_view")
    if not isinstance(view, dict):
        return None
    keep = {
        asset: val
        for asset, val in view.items()
        if isinstance(val, (int, float)) and not isinstance(val, bool)
    }
    return keep or None


def num_or_none(val) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    return None


def scenario_phase(
    cum_p_turn: float | None, phase_now: str | None, next_phase: str | None
) -> tuple[str | None, bool]:
    """scenario_rule：cum_p_turn ≥ 0.5 切至 next_phase，否则维持 phase_now。"""
    if cum_p_turn is not None and cum_p_turn >= TURN_THRESHOLD and next_phase:
        return next_phase, True
    return phase_now, False


def build_forecast(alloc: dict, predict: dict, *, horizon: int) -> dict | None:
    """未来 horizon 个季度推演；base_quarter 无法解析 → None（rows 逻辑不受影响）。"""
    base_quarter = quarter_add(alloc.get("as_of_quarter"), 0)
    if base_quarter is None:
        return None
    kitchin = kitchin_block(predict)
    phase_now = kitchin.get("phase_now")
    next_phase = (kitchin.get("turn") or {}).get("next_phase")
    probs = probability_by_offset(predict)
    grades, actions, pp_range = tilt_snapshot(tilt_items(predict))
    conditional_pp = conditional_pp_map(predict)
    composite = (predict.get("factors_now") or {}).get("composite")
    rows: list[dict] = []
    for offset in range(1, horizon + 1):
        prob = probs.get(offset) or {}
        p_turn = num_or_none(prob.get("p_turn"))
        cum_p_turn = num_or_none(prob.get("cum_p_turn"))
        phase, switched = scenario_phase(cum_p_turn, phase_now, next_phase)
        note = FORECAST_NOTE
        if not prob:
            note = (
                f"{FORECAST_NOTE}；q={offset} 概率缺失：phase 维持 phase_now，"
                "p_turn/cum_p_turn 记 null"
            )
        rows.append(
            {
                "quarter": quarter_add(base_quarter, offset),
                "offset": offset,
                "phase": phase,
                "phase_switched": switched,
                "p_turn": p_turn,
                "cum_p_turn": cum_p_turn,
                "composite": composite,
                "grades": dict(grades),
                "actions": dict(actions),
                "pp_range": {asset: list(rng) for asset, rng in pp_range.items()},
                "conditional_pp": dict(conditional_pp) if conditional_pp else None,
                "analog_included": False,
                "tier": None,
                "note": note,
            }
        )
    return {
        "horizon_quarters": horizon,
        "base_quarter": base_quarter,
        "scenario_rule": SCENARIO_RULE,
        "w_eff": (predict.get("allocation_tilt") or {}).get("w_eff"),
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--alloc", default=str(DEFAULT_ALLOC))
    ap.add_argument("--predict", default=str(DEFAULT_PREDICT))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--horizon-quarters", type=int, default=DEFAULT_HORIZON)
    args = ap.parse_args(argv)
    horizon = max(0, min(int(args.horizon_quarters), MAX_HORIZON))

    alloc = load_json(Path(args.alloc))
    predict = load_json(Path(args.predict))
    if not alloc.get("as_of_quarter"):
        print(
            json.dumps(
                {"status": "error", "reason": "alloc.as_of_quarter_missing"}, ensure_ascii=False
            )
        )
        return 1
    out_path = Path(args.out)
    old = load_json(out_path) if out_path.exists() else {}
    old_rows = [r for r in (old.get("rows") or []) if isinstance(r, dict)]

    row = build_row(alloc, predict, written_at=now_iso())
    rows, changed = merge_rows(old_rows, row)
    forecast = build_forecast(alloc, predict, horizon=horizon)
    payload = {
        "schema": SCHEMA,
        "generated_at": row["written_at"],
        "as_of_quarter": alloc.get("as_of_quarter"),
        "params_version": predict.get("params_version"),
        "policy": POLICY,
        "forecast": forecast,
        "rows": rows,
    }
    if not changed:
        if old.get("forecast") == forecast:
            print(
                json.dumps(
                    {
                        "status": "noop",
                        "quarter": row["quarter"],
                        "reason": "same_quarter_same_run_hash",
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        # rows 无变化但 forecast 有变化（forecast 不进 run_hash）→ 只刷新 forecast 段
        atomic_write_json(out_path, payload)
        print(
            json.dumps(
                {
                    "status": "forecast_refreshed",
                    "quarter": row["quarter"],
                    "rows": len(rows),
                    "forecast_rows": len((forecast or {}).get("rows") or []),
                },
                ensure_ascii=False,
            )
        )
        return 0
    atomic_write_json(out_path, payload)
    print(
        json.dumps(
            {
                "status": "written",
                "quarter": row["quarter"],
                "rev": row["rev"],
                "rows": len(rows),
                "forecast_rows": len((forecast or {}).get("rows") or []),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
