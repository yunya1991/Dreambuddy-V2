#!/usr/bin/env python3
"""build_model_comparison — T7 编排：刷新 analog 校准 → 配对比较 → 晋升建议 → 报告。

产出：
- runtime/model_comparison.json（机器可读逐组 + 总体 CI）
- runtime/model_comparison_report.md（人类可读结论 + 逐组表 + 晋升建议）
不修改 EVAL_PLAN['primary_baseline']（仍为 analog）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven import event_case_store as store  # noqa: E402
from event_driven.forecast_calibration import EVAL_PLAN  # noqa: E402
from event_driven.model_comparison import (  # noqa: E402
    challenger_group_summaries,
    compare,
    group_heterogeneity,
    promotion_recommendation,
    render_report,
)

RUNTIME = BASE_DIR / "runtime"
DEFAULT_CHALLENGER = RUNTIME / "challenger_walk_forward.jsonl"
DEFAULT_ANALOG_PRED = RUNTIME / "forecast_walk_forward.jsonl"
DEFAULT_ANALOG_SCORES = RUNTIME / "forecast_scores.json"
DEFAULT_COMPARISON = RUNTIME / "model_comparison.json"
DEFAULT_REPORT = RUNTIME / "model_comparison_report.md"


def _load_json(path: str | Path) -> Any:
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def _analog_summaries_by_group(scores: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for group in scores.get("groups", []) or []:
        key = f"{group.get('event_type')}/{group.get('bucket')}"
        out[key] = {
            "n": group.get("n"),
            "hit_rate": group.get("hit_rate"),
            "admission": group.get("admission") or {},
        }
    return out


def build_model_comparison(
    *,
    challenger_path: str | Path = DEFAULT_CHALLENGER,
    analog_pred_path: str | Path = DEFAULT_ANALOG_PRED,
    analog_scores_path: str | Path = DEFAULT_ANALOG_SCORES,
    comparison_path: str | Path = DEFAULT_COMPARISON,
    report_path: str | Path = DEFAULT_REPORT,
    b: int = 1000,
    seed: int = 42,
    min_clusters: int = 10,
    bootstrap_b: int = 1000,
    eval_plan: Mapping[str, Any] = EVAL_PLAN,
) -> dict[str, Any]:
    comparison = compare(
        challenger_path,
        analog_pred_path,
        b=b,
        seed=seed,
        min_clusters=min_clusters,
        write_path=comparison_path,
    )
    challenger_rows = [
        json.loads(line)
        for line in Path(challenger_path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    scores = _load_json(analog_scores_path)
    shadow_events = (scores.get("overall") or {}).get("shadow_events") or 228
    # 兜底：取第一个组 admission 里的 shadow_events（全局口径）
    if not isinstance(shadow_events, int):
        for group in scores.get("groups", []) or []:
            sev = (group.get("admission") or {}).get("shadow_events")
            if isinstance(sev, int):
                shadow_events = sev
                break
    analog_summaries = _analog_summaries_by_group(scores)
    chal_summaries = challenger_group_summaries(
        challenger_rows, shadow_events, bootstrap_b=bootstrap_b
    )
    # eligible = n>=20 且 shadow>=50 的组
    eligible = []
    for key, cs in chal_summaries.items():
        admission = (cs.get("summary") or {}).get("admission") or {}
        if cs.get("n", 0) >= 20 and shadow_events >= 50:
            eligible.append({"group": key, "admitted": bool(admission.get("admitted"))})
    overall = comparison.get("overall") or {}
    brier_low = (overall.get("brier_vs_analog") or {}).get("ci_low")
    crps_low = (overall.get("crps_vs_analog") or {}).get("ci_low")
    recommendation = promotion_recommendation(eligible, brier_low, crps_low)
    heterogeneity = group_heterogeneity(challenger_rows)
    try:
        import sklearn

        sklearn_version = sklearn.__version__
    except Exception:  # noqa: BLE001
        sklearn_version = "unknown"
    window = f"{eval_plan['window']['start']}→{eval_plan['window']['end']}"
    report = render_report(
        comparison,
        chal_summaries,
        analog_summaries,
        recommendation,
        {"window": window, "sklearn": sklearn_version},
        heterogeneity=heterogeneity,
    )
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text(report, encoding="utf-8")
    return {
        "comparison": str(comparison_path),
        "report": str(report_path),
        "verdict": recommendation["verdict"],
        "reasons": recommendation["reasons"],
        "c2_decision": heterogeneity.get("decision"),
        "n_joined": comparison.get("meta", {}).get("n_joined"),
        "eligible_groups": len(eligible),
        "primary_baseline_unchanged": eval_plan.get("primary_baseline"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T7 挑战者对比 + 晋升报告")
    parser.add_argument("--challenger", default=str(DEFAULT_CHALLENGER))
    parser.add_argument("--analog-pred", default=str(DEFAULT_ANALOG_PRED))
    parser.add_argument("--analog-scores", default=str(DEFAULT_ANALOG_SCORES))
    parser.add_argument("--comparison", default=str(DEFAULT_COMPARISON))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--b", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--rebuild-analog",
        action="store_true",
        help="先重跑 build_forecast_calibration 刷新 analog/matrix baseline 产物",
    )
    args = parser.parse_args(argv)
    if args.rebuild_analog:
        from scripts import build_forecast_calibration as bfc  # noqa: WPS433

        bfc.build(
            cases_path=store.DEFAULT_PATH,
            predictions_path=DEFAULT_ANALOG_PRED,
            scores_path=DEFAULT_ANALOG_SCORES,
            report_path=RUNTIME / "forecast_evaluation_report.md",
        )
    stats = build_model_comparison(
        challenger_path=args.challenger,
        analog_pred_path=args.analog_pred,
        analog_scores_path=args.analog_scores,
        comparison_path=args.comparison,
        report_path=args.report,
        b=args.b,
        seed=args.seed,
    )
    print(json.dumps({"ok": True, **stats}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
