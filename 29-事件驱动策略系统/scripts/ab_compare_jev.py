#!/usr/bin/env python3
"""ab_compare_jev — jev 审核员 A/B 对照（SPEC-29 §6.3）。

A = 基础链路（evaluate_macro）；B = 基础链路 + jev 审核员。
同一事件集、同一价格与前向收益口径：

    pass / unavailable → 保持基础方向（unavailable 为完全回退）
    block / abstain    → 不产生该次方向（拦截裁决）

指标：覆盖、方向正确率、误拦（拦掉了本来正确的方向）、平仓收益代理、
弃权率、P95 时延。样本不足 → ``blocked_insufficient_data``；无显著提升 → ``inconclusive``；
同时不劣于 A 且至少一项显著提升 → ``pass``。

只读 DAL；``--llm mock``（默认）不联网，``--llm deepseek`` 需要 ``DEEPSEEK_API_KEY``。

用法：
    python scripts/ab_compare_jev.py --db /path/snapshot.db --llm mock
    python scripts/ab_compare_jev.py --llm deepseek --min-events 20
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import calibrate_macro_gate as cmg  # noqa: E402, I001  (同目录标定脚本，复用数据/价格口径)

from event_driven.jev_adjudicator import (  # noqa: E402
    JevAdjudicator,
    default_deepseek_llm,
    run_shadow,
)

DEFAULT_OUT = BASE_DIR / "runtime" / "jev_ab_comparison.json"
DEFAULT_OUT_MD = BASE_DIR / "runtime" / "JEV-AB-COMPARISON.md"
DEFAULT_CLOSE_THRESHOLD = 0.85
ACTIVE_VERDICTS = frozenset({"pass", "unavailable"})
BOOTSTRAP_ITERATIONS = 2000
SIGNIFICANCE = 0.90
BLIND_SYSTEM_PROMPT = (
    "你是交易事件独立裁决员。输入 evidence 只含事件类型、阶段与原始意外值（surprise_z 等），"
    "不含基础方向。你必须依据证据独立判断风险资产方向：政策主导期数据强→利率预期上行→short，"
    "数据弱→long；增长主导期含义相反。"
    "输出一个 JSON：verdict(pass|abstain)、resolved_direction(long|short|neutral)、scenario、"
    "chain_valid(boolean)、rationale(<=200字)、evidence_refs(必须是 evidence 中真实存在的键)。"
    "证据不足才 abstain；不得编造。"
)


def derive_b_direction(
    a_direction: str,
    verdict: str,
    resolved_direction: str | None = None,
    *,
    blind: bool = False,
) -> str:
    """B 的有效方向。

    * unavailable → 完全回退基础方向；
    * block / abstain → neutral；
    * pass：blind 模式用模型自判 ``resolved_direction``，否则保持基础方向。
    """
    if verdict == "unavailable":
        return a_direction
    if verdict in ("block", "abstain"):
        return "neutral"
    if blind:
        resolved = str(resolved_direction or "neutral").lower()
        return resolved if resolved in ("long", "short") else "neutral"
    return a_direction


def _mean(values: Sequence[float]) -> float | None:
    return round(sum(values) / len(values), 6) if values else None


def _rate(flags: Iterable[bool]) -> float | None:
    items = list(flags)
    return round(sum(1 for flag in items if flag) / len(items), 4) if items else None


def _p95(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return round(ordered[index], 2)


def _bootstrap_p(deltas: Sequence[float], *, seed: int = 42) -> float | None:
    """单侧 bootstrap：P(重采样均值 > 0)。"""
    if not deltas:
        return None
    rng = random.Random(seed)
    count = len(deltas)
    positive = 0
    for _ in range(BOOTSTRAP_ITERATIONS):
        total = 0.0
        for _ in range(count):
            total += deltas[rng.randrange(count)]
        if total / count > 0:
            positive += 1
    return round(positive / BOOTSTRAP_ITERATIONS, 4)


def _horizon_summary(
    rows: Sequence[Mapping[str, Any]],
    decisions: Mapping[str, Mapping[str, Any]],
    *,
    seed: int,
) -> dict:
    a_aligned: list[float] = []
    b_aligned: list[float] = []
    deltas: list[float] = []
    blocked = 0
    blocked_when_base_right = 0
    abstain = 0
    unavailable = 0
    changed = 0
    changed_right = 0
    latencies: list[float] = []
    for row in rows:
        decision = decisions.get(str(row.get("event_id"))) or {"verdict": "unavailable"}
        verdict = str(decision.get("verdict") or "unavailable")
        latencies.append(float(decision.get("latency_ms") or 0.0))
        a_value = float(row.get("aligned") or 0.0)
        a_direction = str(row.get("direction") or "neutral")
        mean_return = row.get("mean_return")
        mean_return = float(mean_return) if mean_return is not None else a_value
        b_direction = str(
            decision.get("b_direction")
            or derive_b_direction(a_direction, verdict, decision.get("resolved_direction"))
        )
        if verdict == "unavailable":
            unavailable += 1
        if b_direction == a_direction:
            b_value = a_value
        elif b_direction == "neutral":
            b_value = 0.0
            blocked += 1
            if verdict == "abstain":
                abstain += 1
            if a_value > 0:
                blocked_when_base_right += 1
        else:
            b_value = mean_return if b_direction == "long" else -mean_return
            changed += 1
            if b_value > 0:
                changed_right += 1
        a_aligned.append(a_value)
        b_aligned.append(b_value)
        deltas.append(b_value - a_value)
    covered = len(rows) - blocked
    return {
        "n": len(rows),
        "A": {
            "accuracy": _rate([value > 0 for value in a_aligned]),
            "mean_aligned": _mean(a_aligned),
            "false_rate": _rate([value < 0 for value in a_aligned]),
        },
        "B": {
            "coverage": round(covered / len(rows), 4) if rows else 0.0,
            "mean_aligned": _mean(b_aligned),
            "blocked": blocked,
            "blocked_when_base_right": blocked_when_base_right,
            "blocked_right_rate": (round(blocked_when_base_right / blocked, 4) if blocked else 0.0),
            "abstain_rate": round(abstain / len(rows), 4) if rows else 0.0,
            "unavailable_rate": round(unavailable / len(rows), 4) if rows else 0.0,
            "changed_direction": changed,
            "changed_right": changed_right,
        },
        "delta_mean": round(_mean(deltas) or 0.0, 6),
        "p_improve": _bootstrap_p(deltas, seed=seed),
        "p95_latency_ms": _p95(latencies),
    }


def compare_rows(
    a_rows: Sequence[Mapping[str, Any]],
    decisions: Mapping[str, Mapping[str, Any]],
    *,
    horizons: Sequence[float],
    close_threshold: float = DEFAULT_CLOSE_THRESHOLD,
    min_events: int = 20,
    seed: int = 42,
) -> dict:
    """A/B 汇总与准入判定（纯函数）。"""
    grouped: dict[float, list[Mapping[str, Any]]] = defaultdict(list)
    for row in a_rows or []:
        grouped[float(row.get("horizon_h") or 0.0)].append(row)

    results: list[dict] = []
    sufficient_any = False
    passed_any = False
    regressions: list[float] = []
    for horizon in horizons:
        rows = grouped.get(float(horizon), [])
        count = len(rows)
        summary = _horizon_summary(rows, decisions, seed=seed)
        # 逐事件标注 active，供 covered 正确率使用
        active_flags: list[bool] = []
        for row in rows:
            decision = decisions.get(str(row.get("event_id"))) or {"verdict": "unavailable"}
            verdict = str(decision.get("verdict") or "unavailable")
            b_direction = str(
                decision.get("b_direction")
                or derive_b_direction(
                    str(row.get("direction") or "neutral"),
                    verdict,
                    decision.get("resolved_direction"),
                )
            )
            active_flags.append(b_direction != "neutral")
        summary["B"]["accuracy_covered"] = _rate(
            [
                float(row.get("aligned") or 0.0) > 0
                for row, flag in zip(rows, active_flags, strict=True)
                if flag
            ]
        )
        close_rows = [
            (row, decision)
            for row in rows
            for decision in [decisions.get(str(row.get("event_id"))) or {"verdict": "unavailable"}]
            if float(row.get("strength") or 0.0) >= float(close_threshold)
        ]
        close_deltas: list[float] = []
        close_a: list[float] = []
        close_b: list[float] = []
        close_blocked_right = 0
        close_blocked = 0
        for row, decision in close_rows:
            verdict = str(decision.get("verdict") or "unavailable")
            a_value = float(row.get("aligned") or 0.0)
            a_direction = str(row.get("direction") or "neutral")
            mean_return = row.get("mean_return")
            mean_return = float(mean_return) if mean_return is not None else a_value
            b_direction = str(
                decision.get("b_direction")
                or derive_b_direction(a_direction, verdict, decision.get("resolved_direction"))
            )
            if b_direction == a_direction:
                b_value = a_value
            elif b_direction == "neutral":
                b_value = 0.0
                close_blocked += 1
                if a_value > 0:
                    close_blocked_right += 1
            else:
                b_value = mean_return if b_direction == "long" else -mean_return
            close_a.append(a_value)
            close_b.append(b_value)
            close_deltas.append(b_value - a_value)
        close = {
            "n": len(close_rows),
            "A_mean_aligned": _mean(close_a),
            "B_mean_aligned": _mean(close_b),
            "blocked": close_blocked,
            "blocked_when_base_right": close_blocked_right,
            "p_improve": _bootstrap_p(close_deltas, seed=seed),
        }
        sufficient = count >= int(min_events)
        sufficient_any = sufficient_any or sufficient
        criteria = {
            "sample_sufficient": sufficient,
            "direction_not_worse": (
                summary["B"]["accuracy_covered"] is not None
                and summary["A"]["accuracy"] is not None
                and summary["B"]["accuracy_covered"] >= summary["A"]["accuracy"] - 0.02
            ),
            "close_not_worse": (
                close["B_mean_aligned"] is not None
                and close["A_mean_aligned"] is not None
                and close["B_mean_aligned"] >= close["A_mean_aligned"] - 1e-12
            ),
            "false_block_not_up": summary["B"]["blocked_right_rate"] is not None
            and summary["A"]["false_rate"] is not None
            and summary["B"]["blocked_right_rate"] <= summary["A"]["false_rate"] + 1e-12,
            "significant_improvement": (summary["p_improve"] or 0.0) >= SIGNIFICANCE
            or (close.get("p_improve") or 0.0) >= SIGNIFICANCE,
        }
        horizon_passed = sufficient and all(criteria.values())
        passed_any = passed_any or horizon_passed
        if sufficient and (not criteria["direction_not_worse"] or not criteria["close_not_worse"]):
            regressions.append(float(horizon))
        summary.update(
            {
                "horizon_h": float(horizon),
                "close": close,
                "criteria": criteria,
                "status": (
                    "insufficient_data"
                    if not sufficient
                    else ("pass" if horizon_passed else "inconclusive")
                ),
            }
        )
        results.append(summary)

    if not sufficient_any:
        status = "blocked_insufficient_data"
    elif passed_any and not regressions:
        status = "pass"
    else:
        status = "inconclusive"
    reasons: list[str] = []
    for item in results:
        failed = [name for name, ok in item["criteria"].items() if not ok]
        if failed:
            reasons.append(f"h={item['horizon_h']}: {','.join(failed)}")
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "horizons": results,
        "gate": {
            "passed": status == "pass",
            "significance_threshold": SIGNIFICANCE,
            "regression_horizons": regressions,
            "reasons": reasons,
        },
    }


def make_mock_adjudicator() -> JevAdjudicator:
    return JevAdjudicator(
        llm_fn=lambda prompt: json.dumps({"verdict": "pass", "evidence_refs": []})
    )


def make_deepseek_adjudicator(timeout_s: float = 20.0, *, blind: bool = False) -> JevAdjudicator:
    system_prompt = BLIND_SYSTEM_PROMPT if blind else None
    return JevAdjudicator(
        llm_fn=lambda prompt: default_deepseek_llm(
            prompt, timeout_s=timeout_s, system_prompt=system_prompt
        ),
        timeout_s=timeout_s,
    )


def build_evidence(event: Mapping[str, Any], *, blind: bool = False) -> dict:
    """构造证据包；blind 模式只给原始驱动，不暴露基础方向结论。"""
    if blind:
        macro = {
            "event_type": event.get("event_type"),
            "phase": event.get("phase"),
            "regime": event.get("regime"),
            "surprise_z": event.get("surprise_z"),
            "surprise": event.get("surprise"),
            "indicator": event.get("indicator"),
            "open_block": event.get("open_block"),
        }
        return {
            "macro": macro,
            "open_block": {"mode": event.get("open_block") or "none"},
        }
    base = {
        key: event.get(key)
        for key in ("event_type", "phase", "direction", "strength", "confidence", "open_block")
    }
    return {
        "macro": base,
        "open_block": {"mode": event.get("open_block") or "none"},
        "rule_chain_trace": list(event.get("chain_trace") or []),
    }


def run_ab(
    db_path: str | Path,
    *,
    adjudicator: JevAdjudicator,
    llm_mode: str,
    days: int | None = None,
    horizons: Sequence[float] = cmg.DEFAULT_HORIZONS,
    close_threshold: float = DEFAULT_CLOSE_THRESHOLD,
    min_events: int = 20,
    limit: int | None = None,
    blind: bool = False,
    seed: int = 42,
) -> dict:
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"db_missing:{path}")
    events = cmg.evaluate_events(cmg.load_surprise_events(path, days=days))
    series = cmg.load_price_series(path)
    a_rows = cmg.build_rows(events, series, horizons)
    row_ids = {str(row.get("event_id")) for row in a_rows}
    directional = [event for event in events if event.get("direction") in ("long", "short")]
    if limit:
        directional = directional[: int(limit)]

    decisions: dict[str, dict] = {}
    latencies: list[float] = []
    for event in directional:
        event_id = str(event.get("event_id"))
        if event_id not in row_ids:
            continue
        payload = run_shadow(
            adjudicator,
            (
                {key: event.get(key) for key in ("event_type", "phase", "regime")}
                if blind
                else event
            ),
            build_evidence(event, blind=blind),
        )
        decision = payload["jev"]
        decision["b_direction"] = derive_b_direction(
            str(event.get("direction") or "neutral"),
            str(decision.get("verdict") or "unavailable"),
            decision.get("resolved_direction"),
            blind=blind,
        )
        decisions[event_id] = decision
        latencies.append(float(decision.get("latency_ms") or 0.0))

    report = compare_rows(
        a_rows,
        decisions,
        horizons=horizons,
        close_threshold=close_threshold,
        min_events=min_events,
        seed=seed,
    )
    by_type: dict[str, int] = {}
    directional_by_type: dict[str, int] = {}
    for event in events:
        event_type = str(event.get("event_type") or "")
        by_type[event_type] = by_type.get(event_type, 0) + 1
        if event.get("direction") in ("long", "short"):
            directional_by_type[event_type] = directional_by_type.get(event_type, 0) + 1
    report["db"] = str(path)
    report["inputs"] = {
        "days": days,
        "events": len(events),
        "directional_events": sum(directional_by_type.values()),
        "adjudicated_events": len(decisions),
        "by_type": by_type,
        "directional_by_type": directional_by_type,
        "price_buckets": sorted(series),
        "horizons": [float(item) for item in horizons],
        "close_threshold": float(close_threshold),
        "min_events": int(min_events),
    }
    report["llm"] = {
        "mode": llm_mode,
        "blind": bool(blind),
        "calls": len(decisions),
        "p95_latency_ms": _p95(latencies),
        "cost_note": "未估算（DeepSeek 返回体未计 token；mock 模式零成本）",
    }
    report["decisions"] = decisions
    return report


def render_markdown(report: Mapping[str, Any]) -> str:
    inputs = report.get("inputs") or {}
    llm = report.get("llm") or {}
    lines = [
        "# jev A/B 对照（SPEC-29 §6.3）",
        "",
        f"- 生成时间：{report.get('generated_at')}",
        f"- 数据源：`{report.get('db')}`",
        f"- LLM：{llm.get('mode')}｜blind={llm.get('blind')}｜"
        f"调用 {llm.get('calls')} 次｜P95 {llm.get('p95_latency_ms')} ms",
        f"- 事件：{inputs.get('events')}（可定向 {inputs.get('directional_events')}）",
        f"- 状态：**{report.get('status')}**",
        "",
        "| 期限 | n | A 正确率 | A 同向收益 | B 覆盖 | B 正确率 | B 同向收益 | "
        "拦掉正确方向 | 改向(对) | 弃权率 | p(提升) | 判定 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for horizon in report.get("horizons") or []:
        a = horizon.get("A") or {}
        b = horizon.get("B") or {}
        close = horizon.get("close") or {}
        lines.append(
            "| {h}h | {n} | {aa} | {am} | {bc} | {ba} | {bm} | {br} | {ch}/{chr} | "
            "{ab} | {p} | {s} |".format(
                h=horizon.get("horizon_h"),
                n=horizon.get("n"),
                aa=a.get("accuracy"),
                am=a.get("mean_aligned"),
                bc=b.get("coverage"),
                ba=b.get("accuracy_covered"),
                bm=b.get("mean_aligned"),
                br=b.get("blocked_when_base_right"),
                ch=b.get("changed_direction"),
                chr=b.get("changed_right"),
                ab=b.get("abstain_rate"),
                p=horizon.get("p_improve"),
                s=horizon.get("status"),
            )
        )
        lines.append(
            "| ↳ 平仓≥{c} | {cn} | {ca} | | | | {cb} | {cr} | | {cp} | |".format(
                c=inputs.get("close_threshold"),
                cn=close.get("n"),
                ca=close.get("A_mean_aligned"),
                cb=close.get("B_mean_aligned"),
                cr=close.get("blocked_when_base_right"),
                cp=close.get("p_improve"),
            )
        )
    gate = report.get("gate") or {}
    lines.extend(
        [
            "",
            "## 准入判定",
            "",
            f"- passed：**{gate.get('passed')}**",
            f"- 回归期限：{gate.get('regression_horizons')}",
            f"- 原因：{'；'.join(gate.get('reasons') or []) or '无'}",
            "",
            "> 口径：pass/unavailable 保持基础方向，block/abstain 拦截该次方向；"
            "平仓收益为「逆向持仓避免损失」的代理（aligned return）。",
            "> 样本不足不替换线上配置；jev 默认保持 shadow。",
        ]
    )
    return "\n".join(lines) + "\n"


def _csv_floats(text: str) -> tuple[float, ...]:
    return tuple(float(part) for part in str(text).split(",") if part.strip())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="jev A/B 对照（SPEC §6.3）")
    parser.add_argument("--db", default=str(cmg.DEFAULT_DB))
    parser.add_argument("--days", type=int, default=None)
    parser.add_argument("--min-events", type=int, default=20)
    parser.add_argument("--horizons", default="1,4,24,72")
    parser.add_argument("--close-threshold", type=float, default=DEFAULT_CLOSE_THRESHOLD)
    parser.add_argument("--llm", choices=("mock", "deepseek"), default="mock")
    parser.add_argument("--timeout-s", type=float, default=20.0)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--blind",
        action="store_true",
        help="盲测：不向模型暴露基础方向/强度/链结论，用模型自判方向参与对照",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--out-md", default=str(DEFAULT_OUT_MD))
    args = parser.parse_args(argv)

    adjudicator: Callable = (
        make_deepseek_adjudicator(args.timeout_s, blind=args.blind)
        if args.llm == "deepseek"
        else make_mock_adjudicator()
    )
    try:
        report = run_ab(
            args.db,
            adjudicator=adjudicator,
            llm_mode=args.llm,
            days=args.days,
            horizons=_csv_floats(args.horizons),
            close_threshold=args.close_threshold,
            min_events=args.min_events,
            limit=args.limit,
            blind=args.blind,
            seed=args.seed,
        )
    except (OSError, ValueError) as exc:
        print(f"ab_compare_jev failed: {exc}", file=sys.stderr)
        return 2

    out_json = Path(args.out)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    out_md = Path(args.out_md)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_markdown(report), encoding="utf-8")

    inputs = report["inputs"]
    print(
        f"status={report['status']} events={inputs['events']} "
        f"directional={inputs['directional_events']} adjudicated={inputs['adjudicated_events']} "
        f"llm={args.llm}"
    )
    print(f"written: {out_json} / {out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
