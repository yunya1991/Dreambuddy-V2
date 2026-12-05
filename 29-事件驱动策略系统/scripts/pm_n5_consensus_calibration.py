#!/usr/bin/env python3
"""N5 四对象共识校准与交叉验证（SPEC-29 PM 共识校准 v0.1）。

只读：读取 N4 报告 ``rows``（含 ``p_pm/p_cons/outcome_label``），可选叠加
``p_sys``（我方命题概率）artifact / fixture，产出三路校准、两两 Brier、分歧分桶、
稳定性与门禁。不写生产库、不改 M1、不 live；产物只落 JSON。

``p_sys`` 取数纪律（SPEC §2）：
  * ``--p-sys-artifact``：真实 artifact，``is_real=true``，可进入全部门禁；
  * ``--p-sys-fixture``：本地 mock，``is_real=false``，**禁止通过门禁**；
  * 只有方向：降级为方向一致率，不报 Brier、不进 G-PMC-2/3；
  * 都没有：``p_sys_unavailable``，只做 ``p_pm`` vs ``p_cons`` 两路交叉验证。

禁止用 ``p_pm`` / ``p_cons`` / ``y`` 反推或填充 ``p_sys``。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
for _path in (BASE_DIR, BASE_DIR / "scripts"):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.pm_calibration import brier_score, summarize_calibration  # noqa: E402
from event_driven.pm_consensus_calibration import (  # noqa: E402
    DEFAULT_GAP_EDGES,
    benjamini_hochberg,
    direction_agreement,
    disagreement_buckets,
    pairwise_brier,
    three_way_calibration,
)

DIRECTION_ALIASES = {
    "long": 1,
    "yes": 1,
    "hawk": 1,
    "hawkish": 1,
    "above": 1,
    "hike": 1,
    "buy": 1,
    "short": -1,
    "no": -1,
    "dove": -1,
    "dovish": -1,
    "below": -1,
    "cut": -1,
    "sell": -1,
    "neutral": 0,
    "flat": 0,
    "hold": 0,
}

# 校准斜率超过该量级视为准分离发散，n<100 时不可解释，置空标记。
SLOPE_SANITY_MAX = 100.0


def _as_direction(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and value in (-1, 0, 1):
        return int(value)
    key = str(value).strip().lower()
    if key in DIRECTION_ALIASES:
        return DIRECTION_ALIASES[key]
    raise ValueError(f"未知方向：{value}")


def load_p_sys(path: str) -> tuple[dict[str, float], dict[str, int]]:
    """读取 ``p_sys`` / 方向；支持 by_market_uid、by_key、rows 三种形态。"""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    probabilities: dict[str, float] = {}
    directions: dict[str, int] = {}

    def _store(uid, published_ms, probability, direction) -> None:
        if uid is None:
            return
        uid = str(uid)
        probability_value = None
        if probability is not None:
            probability_value = float(probability)
            if not 0.0 <= probability_value <= 1.0:
                raise ValueError(f"p_sys 超出 [0,1]：{probability_value}")
        direction_value = _as_direction(direction)
        keys = [uid]
        if published_ms is not None:
            keys.append(f"{uid}|{published_ms}")
        for key in keys:
            if probability_value is not None:
                probabilities[key] = probability_value
            if direction_value is not None:
                directions[key] = direction_value

    for uid, probability in (payload.get("by_market_uid") or {}).items():
        _store(uid, None, probability, None)
    for key, probability in (payload.get("by_key") or {}).items():
        probabilities[str(key)] = float(probability)
    for item in payload.get("rows") or []:
        _store(
            item.get("market_uid"),
            item.get("news_published_ms"),
            item.get("p_sys"),
            item.get("direction"),
        )
    return probabilities, directions


def _sign(probability) -> int:
    if probability is None:
        return 0
    probability = float(probability)
    if probability > 0.5:
        return 1
    if probability < 0.5:
        return -1
    return 0


def _brier(records: list[dict], key: str, label: str = "y") -> float | None:
    probabilities = [record[key] for record in records if record.get(key) is not None]
    labels = [record[label] for record in records if record.get(key) is not None]
    if not probabilities:
        return None
    return brier_score(probabilities, labels)


def _delta_brier(records: list[dict]) -> float | None:
    left = _brier(records, "p_pm")
    right = _brier(records, "p_cons")
    if left is None or right is None:
        return None
    return left - right


def _expanding_windows(records: list[dict]) -> list[dict]:
    ordered = sorted(records, key=lambda record: record.get("news_published_ms") or 0)
    windows: list[dict] = []
    for fraction in (0.25, 0.5, 0.75, 1.0):
        size = max(5, int(round(len(ordered) * fraction)))
        subset = ordered[:size]
        windows.append(
            {
                "fraction": fraction,
                "n": len(subset),
                "delta_brier_pm_cons": _delta_brier(subset),
            }
        )
    return windows


def _leave_one_out(records: list[dict], key: str) -> dict[str, float | None]:
    groups = sorted({str(record.get(key)) for record in records if record.get(key)})
    return {
        group: _delta_brier([record for record in records if str(record.get(key)) != group])
        for group in groups
    }


def build_records(
    payload: dict, probabilities: dict[str, float], directions: dict[str, int]
) -> list[dict]:
    records: list[dict] = []
    for row in payload.get("rows") or []:
        if row.get("p_pm") is None or row.get("outcome_label") is None:
            continue
        if row.get("p_cons") is None:
            continue
        uid = str(row.get("market_uid"))
        published_ms = row.get("news_published_ms")
        key = f"{uid}|{published_ms}" if published_ms is not None else uid
        records.append(
            {
                "market_uid": uid,
                "entity": row.get("entity"),
                "period": row.get("period"),
                "news_published_ms": published_ms,
                "p_pm": float(row["p_pm"]),
                "p_cons": float(row["p_cons"]),
                "p_hawk_pm": row.get("p_hawk_pm"),
                "y": int(row["outcome_label"]),
                "surprise_z": row.get("surprise_z"),
                "p_sys": probabilities.get(key, probabilities.get(uid)),
                "direction": directions.get(key, directions.get(uid)),
            }
        )
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="N5 PM 共识校准与交叉验证")
    parser.add_argument("--n4", required=True, help="N4 报告 JSON（含 rows）")
    parser.add_argument("--p-sys-fixture", default="", help="本地 mock p_sys / 方向（禁止过门禁）")
    parser.add_argument("--p-sys-artifact", default="", help="真实 p_sys artifact")
    parser.add_argument(
        "--out", default=str(BASE_DIR / "ml_data/experiments/pm_n5_consensus_calibration.json")
    )
    parser.add_argument("--min-n", type=int, default=100)
    parser.add_argument("--min-bucket-n", type=int, default=30)
    parser.add_argument("--bins", type=int, default=5)
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    if args.p_sys_fixture and args.p_sys_artifact:
        parser.error("--p-sys-fixture 与 --p-sys-artifact 只能二选一")

    probabilities: dict[str, float] = {}
    directions: dict[str, int] = {}
    if args.p_sys_artifact:
        probabilities, directions = load_p_sys(args.p_sys_artifact)
    elif args.p_sys_fixture:
        probabilities, directions = load_p_sys(args.p_sys_fixture)

    if probabilities:
        source, is_real, degraded = (
            "artifact" if args.p_sys_artifact else "fixture_mock",
            bool(args.p_sys_artifact),
            False,
        )
    elif directions:
        source, is_real, degraded = "direction", False, True
    else:
        source, is_real, degraded = "none", False, False

    payload = json.loads(Path(args.n4).read_text(encoding="utf-8"))
    records = build_records(payload, probabilities, directions)
    labels = [record["y"] for record in records]

    signals: dict[str, list] = {
        "p_pm": [record["p_pm"] for record in records],
        "p_cons": [record["p_cons"] for record in records],
        "p_mix": [(record["p_pm"] + record["p_cons"]) / 2.0 for record in records],
    }
    base_rate = (sum(labels) / len(labels)) if labels else 0.5
    signals["p_base"] = [base_rate for _ in records]
    if probabilities:
        signals["p_sys"] = [record["p_sys"] for record in records]

    calibration = three_way_calibration(signals, labels, bins=args.bins)
    for item in calibration.values():
        slope = item.get("calibration_slope")
        if slope is not None and abs(slope) > SLOPE_SANITY_MAX:
            # 准分离 / 方差过小会让 IRLS 斜率发散；n<100 时不可解释，置空并标记。
            item["calibration_slope"] = None
            item["calibration_intercept"] = None
            item["flags"] = sorted({*(item.get("flags") or []), "slope_unstable"})
    pairwise = pairwise_brier(signals, labels)
    buckets = disagreement_buckets(
        signals["p_pm"],
        signals["p_cons"],
        labels,
        bootstrap=args.bootstrap,
        seed=args.seed,
    )

    # p_sys 公平对照：同一批同时有 p_sys/p_pm/p_cons/y 的行。
    sys_records = [record for record in records if record["p_sys"] is not None]
    p_sys_eval: dict = {"n": len(sys_records)}
    if sys_records:
        sys_labels = [record["y"] for record in sys_records]
        p_sys_eval.update(
            {
                "brier_p_sys": brier_score([record["p_sys"] for record in sys_records], sys_labels),
                "brier_p_pm": _brier(sys_records, "p_pm"),
                "brier_p_cons": _brier(sys_records, "p_cons"),
                "brier_skill_p_sys": summarize_calibration(
                    [record["p_sys"] for record in sys_records], sys_labels, bins=args.bins
                )["brier_skill"],
            }
        )

    # 方向降级：仅当没有 p_sys 且存在方向时计算。
    direction_block = None
    if directions:
        direction_block = direction_agreement(
            [record["direction"] for record in records],
            [_sign(record["p_hawk_pm"]) for record in records],
        )

    bh = benjamini_hochberg(
        {
            f"bucket_{index}": item["edge_p"]
            for index, item in enumerate(buckets)
            if item["n"] >= 10 and item["edge_p"] is not None
        }
    )

    entity_counts = Counter(str(record["entity"]) for record in records)
    entity_max = max(entity_counts.values(), default=0)
    reasons: list[str] = []
    if len(records) < args.min_n and entity_max < args.min_n:
        reasons.append("insufficient_valid_pairs")
    if source == "none":
        reasons.append("p_sys_unavailable")
    elif source == "direction":
        reasons.append("p_sys_direction_only")
    elif not is_real:
        reasons.append("p_sys_not_real")
    elif p_sys_eval["n"] == 0:
        reasons.append("p_sys_no_match")
    elif not (
        p_sys_eval.get("brier_skill_p_sys") is not None
        and p_sys_eval["brier_skill_p_sys"] > 0
        and p_sys_eval.get("brier_p_sys") is not None
        and p_sys_eval.get("brier_p_pm") is not None
        and p_sys_eval.get("brier_p_cons") is not None
        and p_sys_eval["brier_p_sys"] < min(p_sys_eval["brier_p_pm"], p_sys_eval["brier_p_cons"])
    ):
        reasons.append("p_sys_not_better")

    strong_buckets = [index for index, item in enumerate(buckets) if item["n"] >= args.min_bucket_n]
    edge_significant = any(
        buckets[index]["edge_ci"] is not None
        and buckets[index]["edge_ci"]["lo"] > 0
        and bh.get(f"bucket_{index}", 1.0) < 0.05
        for index in strong_buckets
    )
    if not edge_significant:
        reasons.append("disagreement_not_significant")

    coverage = {
        "n4_rows": len(payload.get("rows") or []),
        "core_n": len(records),
        "p_sys_n": p_sys_eval["n"],
        "p_sys_source": source,
        "p_sys_is_real": is_real,
        "p_sys_degraded": degraded,
        "by_entity_n": dict(entity_counts),
        "base_rate": base_rate,
    }
    gate = {
        "verdict": (
            "pm_consensus_calibration_pass"
            if not reasons
            else "pm_consensus_calibration_not_passed"
        ),
        "reasons": reasons,
        "checks": {
            "G-PMC-1": "insufficient_valid_pairs" not in reasons,
            "G-PMC-2": not any(reason.startswith("p_sys") for reason in reasons),
            "G-PMC-3": "disagreement_not_significant" not in reasons,
            "G-PMC-4": True,
        },
    }
    report = {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "spec": "PM consensus calibration v0.1",
        "n4_source": str(args.n4),
        "p_sys_source": source,
        "p_sys_is_real": is_real,
        "p_sys_degraded": degraded,
        "coverage": coverage,
        "calibration": calibration,
        "pairwise_brier": pairwise,
        "p_sys_eval": p_sys_eval,
        "disagreement": {
            "edges": list(DEFAULT_GAP_EDGES),
            "buckets": buckets,
            "min_bucket_n": args.min_bucket_n,
        },
        "direction_agreement": direction_block,
        "stability": {
            "expanding_windows": _expanding_windows(records),
            "leave_one_out_entity": _leave_one_out(records, "entity"),
            "leave_one_out_period": _leave_one_out(records, "period"),
        },
        "bh": bh,
        "boundary": {
            "read_only": True,
            "shadow": True,
            "m1_injection": False,
            "live": False,
        },
        "gate": gate,
        "negative_decision": None if not reasons else "pm_consensus_calibration_not_passed",
        "rows": records,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print(
        json.dumps(
            {
                "coverage": coverage,
                "calibration_n": {name: item["n"] for name, item in calibration.items()},
                "brier": {name: item.get("brier") for name, item in calibration.items()},
                "brier_skill": {
                    name: item.get("brier_skill") for name, item in calibration.items()
                },
                "pairwise_delta": {name: item["delta"] for name, item in pairwise.items()},
                "disagreement_buckets": [
                    {
                        "bin": item["bin"],
                        "n": item["n"],
                        "edge": item["edge"],
                        "edge_ci": item["edge_ci"],
                    }
                    for item in buckets
                ],
                "gate": gate,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
