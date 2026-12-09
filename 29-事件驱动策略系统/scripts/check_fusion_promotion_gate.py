#!/usr/bin/env python3
"""融合上线准入闸门：分段对比现有事件推演，必须显著更优。

基线 = 现有事件推演的真实输出（runtime/event_veto_state.json 的 targets）。
旧门禁只输出被拦方向与强度，这里按「隐含允许方向 = 被拦方向的反向」还原方向，
并把 strength 线性映射为方向概率；该口径在报告中显式标注。

判定：pre 与 post 两段都必须满足
    n >= min_samples 且 mean(基线 Brier - 融合 Brier) > 0 且 bootstrap CI 下界 > 0；
否则 BLOCKED（含 announce，不参与准入）。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven.case_outcomes import NEUTRAL_BAND  # noqa: E402
from event_driven.fusion_scoring import direction_brier  # noqa: E402
from event_driven.model_comparison import paired_cluster_bootstrap  # noqa: E402

DEFAULT_ARCHIVE = BASE_DIR / "runtime" / "history"
DEFAULT_CASES = BASE_DIR / "runtime" / "event_cases.jsonl"
HORIZONS = ("1d", "5d", "20d", "60d")
REQUIRED_PHASES = ("pre", "post")
BASELINE_PROB_SOURCE = "strength_linear_opposite_of_blocked"


def _load_json(path: Path) -> Any:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return [row for row in rows if isinstance(row, dict)]


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _key(case_id: Any, bucket: Any) -> str:
    return f"{case_id}:{bucket}"


def load_outcomes(cases_path: str | Path, horizon: str = "20d") -> dict[str, dict[str, Any]]:
    outcomes: dict[str, dict[str, Any]] = {}
    for case in _load_jsonl(Path(cases_path)):
        car = _number((case.get("outcome") or {}).get(f"car_{horizon}"))
        if car is None:
            continue
        returns = {
            name: _number((case.get("outcome") or {}).get(f"car_{name}")) for name in HORIZONS
        }
        label = "neutral" if abs(car) < NEUTRAL_BAND else ("up" if car > 0 else "down")
        outcomes[_key(case.get("case_id"), case.get("bucket"))] = {
            "actual_label": label,
            "actual_returns": returns,
        }
    return outcomes


def _baseline_prob(direction: str, strength: float) -> dict[str, float]:
    """旧门禁拦 direction，则隐含允许方向取反向；强度线性映射为概率。"""
    probability = min(0.5 + 0.5 * max(min(strength, 1.0), 0.0), 0.99)
    allowed = "long" if direction == "short" else "short"
    if allowed == "long":
        return {"up": probability, "down": round(1.0 - probability, 6), "neutral": 0.0}
    return {"up": round(1.0 - probability, 6), "down": probability, "neutral": 0.0}


def _direction_prob(direction: Any, confidence: Any) -> dict[str, float] | None:
    """融合信号只有方向与置信度时，还原为方向概率。"""
    value = _number(confidence)
    name = str(direction or "")
    if value is None or name not in ("long", "short"):
        return None
    probability = min(max(value, 0.0), 1.0)
    rest = round(1.0 - probability, 6)
    if name == "long":
        return {"up": probability, "down": rest, "neutral": 0.0}
    return {"up": rest, "down": probability, "neutral": 0.0}


def _day_rows(
    day_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    fusion_state = _load_json(day_dir / "event_fusion_state.json")
    legacy_state = _load_json(day_dir / "event_veto_state.json")
    cycle = _load_json(day_dir / "cycle_forecasts.json")

    fusion_rows = []
    for signal in fusion_state.get("signals") or []:
        payload = signal.get("payload") if isinstance(signal.get("payload"), Mapping) else {}
        event_ids = payload.get("event_ids") or []
        if not event_ids:
            continue
        fusion_rows.append(
            {
                "forecast_id": _key(event_ids[0], payload.get("bucket")),
                "event_id": str(event_ids[0]),
                "event_type": payload.get("event_type"),
                "bucket": payload.get("bucket"),
                "release_at": payload.get("release_at"),
                "phase": str(payload.get("phase") or "pre"),
                "direction_prob": payload.get("direction_prob")
                or _direction_prob(signal.get("direction"), signal.get("confidence")),
            }
        )

    baseline_rows = []
    for target in legacy_state.get("targets") or []:
        if not isinstance(target, Mapping):
            continue
        event_ids = target.get("event_ids") or []
        event_id = event_ids[0] if event_ids else target.get("event_id") or target.get("case_id")
        if not event_id:
            continue
        strength = _number(target.get("strength")) or 0.5
        baseline_rows.append(
            {
                "forecast_id": _key(event_id, target.get("asset_class") or target.get("bucket")),
                "event_id": str(event_id),
                "direction_prob": _baseline_prob(str(target.get("direction") or ""), strength),
            }
        )
    if not baseline_rows:
        for row in cycle.get("forecasts") or []:
            target = row.get("target") if isinstance(row.get("target"), Mapping) else {}
            analog = row.get("analog") if isinstance(row.get("analog"), Mapping) else {}
            if not target or not analog.get("direction_prob"):
                continue
            baseline_rows.append(
                {
                    "forecast_id": _key(target.get("case_id"), target.get("bucket")),
                    "event_id": str(target.get("case_id") or ""),
                    "direction_prob": analog.get("direction_prob"),
                }
            )
    return fusion_rows, baseline_rows


def _metric(rows: Sequence[Mapping[str, Any]]) -> float:
    diffs = []
    for row in rows:
        actual = row.get("actual_label")
        try:
            fusion_brier = direction_brier(row.get("fusion_prob"), actual)
            baseline_brier = direction_brier(row.get("baseline_prob"), actual)
        except Exception:  # noqa: BLE001 — 缺失/非法概率按不可比跳过
            continue
        if fusion_brier is None or baseline_brier is None:
            continue
        diffs.append(float(baseline_brier) - float(fusion_brier))
    return sum(diffs) / len(diffs) if diffs else float("nan")


def _phase_block(rows: list[dict[str, Any]], *, min_samples: int, b: int) -> dict[str, Any]:
    if len(rows) < min_samples:
        return {"n": len(rows), "metric": None}
    return {"n": len(rows), "metric": paired_cluster_bootstrap(rows, _metric, b=b)}


def evaluate(
    archive_dir: str | Path = DEFAULT_ARCHIVE,
    cases_path: str | Path = DEFAULT_CASES,
    *,
    min_samples: int = 100,
    b: int = 1000,
    horizon: str = "20d",
) -> dict[str, Any]:
    archive = Path(archive_dir)
    days = sorted(path for path in archive.iterdir() if path.is_dir()) if archive.is_dir() else []
    if not days:
        return {
            "verdict": "BLOCKED",
            "reasons": ["no_archived_snapshots"],
            "baseline": "event_gate",
            "n_rows": 0,
        }

    outcomes = load_outcomes(cases_path, horizon=horizon)
    pairs = []
    for day in days:
        fusion_rows, baseline_rows = _day_rows(day)
        baseline_by_id = {row["forecast_id"]: row for row in baseline_rows}
        for fusion in fusion_rows:
            fid = fusion["forecast_id"]
            baseline = baseline_by_id.get(fid)
            outcome = outcomes.get(fid)
            if baseline is None or outcome is None:
                continue
            pairs.append(
                {
                    "forecast_id": fid,
                    "event_id": fusion.get("event_id"),
                    "phase": fusion.get("phase") or "pre",
                    "fusion_prob": fusion.get("direction_prob"),
                    "baseline_prob": baseline.get("direction_prob"),
                    "actual_label": outcome.get("actual_label"),
                }
            )

    reasons: list[str] = []
    phases: dict[str, Any] = {}
    for phase in REQUIRED_PHASES:
        subset = [row for row in pairs if row["phase"] == phase]
        block = _phase_block(subset, min_samples=min_samples, b=b)
        phases[phase] = block
        if block["metric"] is None:
            reasons.append(f"{phase}_insufficient_aligned_samples:{len(subset)}<{min_samples}")
            continue
        metric = block["metric"]
        if float(metric["mean"]) <= 0.0:
            reasons.append(f"{phase}_fusion_not_better_than_baseline")
        elif float(metric["ci_low"]) <= 0.0:
            reasons.append(f"{phase}_improvement_not_significant")

    return {
        "verdict": "APPROVED" if not reasons else "BLOCKED",
        "reasons": reasons,
        "baseline": "event_gate",
        "baseline_prob_source": BASELINE_PROB_SOURCE,
        "n_rows": len(pairs),
        "archive_days": [day.name for day in days],
        "phases": phases,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="融合上线准入：分段超过现有事件推演才允许 live")
    parser.add_argument("--archive", default=str(DEFAULT_ARCHIVE))
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--min-samples", type=int, default=100)
    parser.add_argument("--b", type=int, default=1000)
    parser.add_argument("--horizon", choices=HORIZONS, default="20d")
    parser.add_argument("--out", default=None, help="把判定结果原子写入指定路径")
    parser.add_argument("--report-only", action="store_true", help="无论结论如何都以 0 退出")
    args = parser.parse_args(argv)
    try:
        verdict = evaluate(
            args.archive,
            args.cases,
            min_samples=args.min_samples,
            b=args.b,
            horizon=args.horizon,
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    payload = {"ok": True, **verdict}
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(target.suffix + ".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(target)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if args.report_only:
        return 0
    return 0 if verdict["verdict"] == "APPROVED" else 1


if __name__ == "__main__":
    sys.exit(main())
