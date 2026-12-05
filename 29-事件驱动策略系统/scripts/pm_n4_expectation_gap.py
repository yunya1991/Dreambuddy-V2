#!/usr/bin/env python3
"""N4 共识 vs 预测市场预期差评测（SPEC-29 N4 v0.1）。

只读：读取既有 N1 报告（rows+pairs）与 19 宏观共识 / FedWatch，构造
``p_cons`` 与 ``Δ_hawk``，检验其与 ``surprise_z``、结算结果、事件窗收益的关系。
不写生产库、不改 M1、不 live；产物只落 JSON。

两种共识来源：
  * ``--db``：19 ``mm_metrics`` 只读（云端用）；
  * ``--consensus-fixture``：本地 dry-run 用的 JSON（不得当作结论）；
  * ``--event-samples``：29 ``event_samples_*.jsonl``，用于事件窗收益匹配。

无法构造 ``p_cons`` 的行标 ``unsupported`` 并记录原因，禁止造数。
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DAL_ROOT = BASE_DIR.parent / "19-数据访问层"
for _path in (BASE_DIR, DAL_ROOT, BASE_DIR / "scripts"):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.macro_dal_context import MacroDalContext  # noqa: E402
from event_driven.pm_calibration import brier_base, brier_score, brier_skill_score  # noqa: E402
from event_driven.pm_expectation_gap import (  # noqa: E402
    consensus_prob,
    delta_hawk,
    fedwatch_prob,
    hawk_prob,
    sign,
    surprise_z,
)
from pm_n1_evaluate import spearman_ic  # noqa: E402

EVENT_MATCH_WINDOW_S = 2 * 3600
FEDWATCH_LOOKBACK_S = 86400


# ---------------------------------------------------------------- 共识读取
class ConsensusReader:
    """统一封装 fixture / 19 DAL 两种共识来源。"""

    def __init__(self, *, db_path: str | None = None, fixture: str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else None
        self.ctx = (
            MacroDalContext(self.db_path) if self.db_path and self.db_path.is_file() else None
        )
        self.macro_fixture: dict[tuple[str, str], dict] = {}
        self.fed_fixture: dict[str, dict] = {}
        self.source = "none"
        if fixture:
            payload = json.loads(Path(fixture).read_text(encoding="utf-8"))
            self.macro_fixture = {
                (str(item["indicator"]), str(item.get("period", ""))): item
                for item in payload.get("macro", [])
            }
            self.fed_fixture = {
                str(item.get("period", "")): item for item in payload.get("fedwatch", [])
            }
            self.source = "fixture"
        elif self.ctx is not None:
            self.source = "dal"

    @staticmethod
    def _available(record: dict, event_ms: int | None) -> bool:
        available = record.get("available_at")
        if available is None or event_ms is None:
            return True
        return int(available) <= int(event_ms)

    def macro(self, indicator: str, period: str, event_ts: float | None) -> dict | None:
        event_ms = int(event_ts * 1000) if event_ts else None
        if self.source == "fixture":
            record = self.macro_fixture.get((indicator, period))
            if record is None:
                return None
            if not self._available(record, event_ms):
                return {"__unsupported__": "forecast_not_available"}
            return record
        if self.ctx is None or event_ts is None:
            return None
        forecast = self.ctx._metric_on_date(f"us_{indicator}_forecast", event_ts)
        if forecast is None:
            return None
        return {
            "forecast": forecast,
            "actual": self.ctx._metric_on_date(f"us_{indicator}_actual", event_ts),
            "sigma": self.ctx._surprise_sigma((indicator,), event_ts),
        }

    def fedwatch(self, period: str, event_ts: float | None) -> dict | None:
        event_ms = int(event_ts * 1000) if event_ts else None
        if self.source == "fixture":
            record = self.fed_fixture.get(period)
            if record is None:
                return None
            if not self._available(record, event_ms):
                return {"__unsupported__": "fedwatch_not_available"}
            return record
        if self.ctx is None or event_ts is None or not self.ctx.db_path.is_file():
            return None
        try:
            conn = sqlite3.connect(f"file:{self.ctx.db_path.as_posix()}?mode=ro", uri=True)
            try:
                values: dict[str, float] = {}
                for metric in ("cut_prob", "hold_prob", "hike_prob"):
                    row = conn.execute(
                        "SELECT metric_value FROM mm_metrics "
                        "WHERE sub_category='fedwatch' AND metric_name=? "
                        "AND timestamp<=? AND timestamp>=? "
                        "ORDER BY timestamp DESC LIMIT 1",
                        (metric, int(event_ts), int(event_ts) - FEDWATCH_LOOKBACK_S),
                    ).fetchone()
                    if not row or row[0] is None:
                        return None
                    value = float(row[0])
                    values[metric] = value / 100.0 if value > 1.5 else value
            finally:
                conn.close()
        except sqlite3.Error:
            return None
        return values


# ---------------------------------------------------------------- 事件样本
def _norm_title(title) -> str:
    return "".join(ch for ch in str(title or "").lower() if ch.isalnum())


def _ts_to_ms(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value if value > 1e11 else value * 1000)
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def load_event_index(path: str | None) -> dict[str, list[dict]]:
    index: dict[str, list[dict]] = {}
    if not path or not Path(path).is_file():
        return index
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            sample = json.loads(line)
            key = _norm_title(sample.get("title"))
            if key:
                index.setdefault(key, []).append(sample)
    return index


def match_returns(index: dict[str, list[dict]], title, published_ms) -> dict[str, dict] | None:
    """按标题 + 时间窗匹配事件样本，返回 {asset_class: {ret_4h, ret_24h}}。"""
    if not index or published_ms is None:
        return None
    candidates = index.get(_norm_title(title))
    if not candidates:
        return None
    target_s = int(published_ms) / 1000.0
    matched: dict[str, dict] = {}
    for sample in candidates:
        sample_ms = _ts_to_ms(sample.get("ts"))
        if sample_ms is None or abs(sample_ms / 1000.0 - target_s) > EVENT_MATCH_WINDOW_S:
            continue
        asset = str(sample.get("asset_class") or "unknown")
        matched[asset] = {
            "ret_4h": sample.get("forward_return_4h"),
            "ret_24h": sample.get("forward_return_24h"),
        }
    return matched or None


# ---------------------------------------------------------------- 单行构造
def indicator_for(entity: str, pair: dict) -> str | None:
    if entity == "nfp":
        return "nfp"
    if entity == "cpi":
        kind = str(pair["market"].get("kind") or pair["news"].get("kind") or "")
        prefix = "core_cpi_" if "core" in kind else "cpi_"
        if "mm" in kind or "mom" in kind or "月率" in kind:
            return prefix + "mm"
        return prefix + "yy"
    return None


def build_record(row: dict, pair: dict, reader: ConsensusReader, events: dict) -> dict:
    entity = str(row.get("entity") or pair["news"].get("entity"))
    action = str(pair["market"].get("action") or "")
    threshold = pair["market"].get("value")
    value_hi = pair["market"].get("value_hi")
    period = str(pair["market"].get("period") or pair["news"].get("period") or "")
    published_ms = pair["news"].get("published_ms")
    event_ts = float(published_ms) / 1000.0 if published_ms else None
    p_pm = row.get("p_pre")
    label = row.get("outcome_label")

    record = {
        "market_uid": row.get("market_uid"),
        "entity": entity,
        "period": period,
        "action": action,
        "threshold": threshold,
        "news_title": pair["news"].get("title"),
        "news_published_ms": published_ms,
        "p_pm": p_pm,
        "outcome_label": label,
        "label_consistent": row.get("label_consistent"),
        "status": "ok",
        "reason": None,
        "p_cons": None,
        "p_hawk_pm": None,
        "p_hawk_cons": None,
        "delta_hawk": None,
        "gap_abs": None,
        "surprise_z": None,
        "returns": None,
    }
    if p_pm is None:
        record["status"], record["reason"] = "unsupported", "no_p_pm"
        return record

    if entity in ("cpi", "nfp"):
        indicator = indicator_for(entity, pair)
        if indicator is None:
            record["status"], record["reason"] = "unsupported", "no_indicator_map"
            return record
        info = reader.macro(indicator, period, event_ts)
        if info is None:
            record["status"], record["reason"] = "unsupported", "missing_forecast"
            return record
        if info.get("__unsupported__"):
            record["status"], record["reason"] = "unsupported", info["__unsupported__"]
            return record
        if info.get("sigma") is None or float(info["sigma"]) <= 0:
            record["status"], record["reason"] = "unsupported", "missing_sigma"
            return record
        p_cons = consensus_prob(
            action,
            forecast=info.get("forecast"),
            sigma=info.get("sigma"),
            threshold=threshold,
            value_hi=value_hi,
        )
        if p_cons is None:
            record["status"], record["reason"] = "unsupported", "consensus_unavailable"
            return record
        record["p_cons"] = p_cons
        record["surprise_z"] = surprise_z(
            info.get("actual"), info.get("forecast"), info.get("sigma")
        )
    elif entity == "fed_rate":
        coarse = action in ("cut", "hold", "hike") and (
            threshold is None or abs(float(threshold)) < 1e-9
        )
        if not coarse:
            record["status"], record["reason"] = "unsupported", "bps_tier_not_mapped"
            return record
        probabilities = reader.fedwatch(period, event_ts)
        if probabilities is None:
            record["status"], record["reason"] = "unsupported", "missing_fedwatch"
            return record
        if probabilities.get("__unsupported__"):
            record["status"], record["reason"] = "unsupported", probabilities["__unsupported__"]
            return record
        p_cons = fedwatch_prob(
            action,
            cut_prob=probabilities.get("cut_prob"),
            hold_prob=probabilities.get("hold_prob"),
            hike_prob=probabilities.get("hike_prob"),
        )
        if p_cons is None:
            record["status"], record["reason"] = "unsupported", "consensus_unavailable"
            return record
        record["p_cons"] = p_cons
    else:
        record["status"], record["reason"] = "unsupported", "entity_not_supported"
        return record

    record["p_hawk_pm"] = hawk_prob(action, p_pm)
    record["p_hawk_cons"] = hawk_prob(action, record["p_cons"])
    record["delta_hawk"] = delta_hawk(record["p_hawk_pm"], record["p_hawk_cons"])
    record["gap_abs"] = abs(float(p_pm) - float(record["p_cons"]))
    record["returns"] = match_returns(events, pair["news"].get("title"), published_ms)
    return record


# ---------------------------------------------------------------- 统计
def _p_value(ic: float | None, n: int) -> float | None:
    if ic is None or n < 5:
        return None
    clipped = min(max(ic, -0.999999), 0.999999)
    t_stat = clipped * math.sqrt((n - 2) / (1 - clipped * clipped))
    return 2.0 * (1.0 - 0.5 * (1.0 + math.erf(abs(t_stat) / math.sqrt(2.0))))


def _ic_block(pairs: list[tuple[float, float]]) -> dict:
    if len(pairs) < 5:
        return {"n": len(pairs), "ic": None, "p": None}
    xs = [x for x, _ in pairs]
    ys = [y for _, y in pairs]
    ic = spearman_ic(xs, ys)
    return {"n": len(pairs), "ic": ic, "p": _p_value(ic, len(pairs))}


def _bootstrap_ic(pairs: list[tuple[float, float]], *, rounds: int, seed: int) -> dict | None:
    if rounds <= 0 or len(pairs) < 5:
        return None
    rng = random.Random(seed)
    values: list[float] = []
    size = len(pairs)
    for _ in range(rounds):
        xs, ys = [], []
        for _ in range(size):
            x, y = pairs[rng.randrange(size)]
            xs.append(x)
            ys.append(y)
        ic = spearman_ic(xs, ys)
        if ic is not None:
            values.append(ic)
    if len(values) < max(50, rounds // 10):
        return None
    values.sort()
    return {
        "n": len(values),
        "lo": values[int(0.025 * len(values))],
        "hi": values[min(len(values) - 1, int(0.975 * len(values)))],
    }


def _direction_pairs(records: list[dict], target: str, asset: str | None = None):
    pairs = []
    for record in records:
        delta = record.get("delta_hawk")
        if delta is None:
            continue
        if target == "surprise_z":
            value = record.get("surprise_z")
        elif target == "y":
            value = record.get("outcome_label")
        else:
            returns = record.get("returns") or {}
            if asset is None:
                continue
            value = (returns.get(asset) or {}).get(target)
        if value is not None:
            pairs.append((float(delta), float(value)))
    return pairs


def _amplitude_pairs(records: list[dict], target: str, asset: str):
    pairs = []
    for record in records:
        gap = record.get("gap_abs")
        if gap is None:
            continue
        returns = record.get("returns") or {}
        value = (returns.get(asset) or {}).get(target)
        if value is not None:
            pairs.append((float(gap), abs(float(value))))
    return pairs


def _statistics(records: list[dict], *, bootstrap: int, seed: int) -> dict:
    valid = [record for record in records if record["status"] == "ok"]
    direction = [record for record in valid if record.get("delta_hawk") is not None]
    amplitude = [record for record in valid if record.get("gap_abs") is not None]

    stats: dict = {"n": len(records), "n_valid": len(valid)}
    estimate = [
        record
        for record in valid
        if record.get("p_cons") is not None and record.get("outcome_label") is not None
    ]
    if estimate:
        ps = [float(record["p_pm"]) for record in estimate]
        cons = [float(record["p_cons"]) for record in estimate]
        labels = [float(record["outcome_label"]) for record in estimate]
        stats["brier"] = {
            "n": len(estimate),
            "pm": brier_score(ps, labels),
            "cons": brier_score(cons, labels),
            "base": brier_base(ps, labels),
            "skill_pm": brier_skill_score(ps, labels),
            "skill_cons": brier_skill_score(cons, labels),
        }

    for target in ("surprise_z", "y"):
        stats[f"delta~{target}"] = _ic_block(_direction_pairs(direction, target))
        stats[f"delta~{target}"]["ci"] = _bootstrap_ic(
            _direction_pairs(direction, target), rounds=bootstrap, seed=seed
        )

    assets = sorted({asset for record in valid for asset in (record.get("returns") or {})})
    by_asset: dict[str, dict] = {}
    for asset in assets:
        by_asset[asset] = {
            "delta~ret_4h": _ic_block(_direction_pairs(direction, "ret_4h", asset)),
            "delta~ret_24h": _ic_block(_direction_pairs(direction, "ret_24h", asset)),
            "gapabs~abs_4h": _ic_block(_amplitude_pairs(amplitude, "ret_4h", asset)),
            "gapabs~abs_24h": _ic_block(_amplitude_pairs(amplitude, "ret_24h", asset)),
        }
    stats["by_asset"] = by_asset
    stats["n_direction"] = len(direction)
    stats["n_amplitude"] = len(amplitude)
    return stats


def _expanding_windows(records: list[dict], target: str) -> list[dict]:
    ordered = sorted(
        [record for record in records if record.get("delta_hawk") is not None],
        key=lambda record: record.get("news_published_ms") or 0,
    )
    windows = []
    for fraction in (0.25, 0.5, 0.75, 1.0):
        size = max(5, int(round(len(ordered) * fraction)))
        subset = ordered[:size]
        block = _ic_block(_direction_pairs(subset, target))
        windows.append({"fraction": fraction, **block})
    return windows


def _leave_one_out(records: list[dict], target: str, key: str) -> dict:
    groups = sorted({str(record.get(key)) for record in records if record.get(key)})
    out: dict[str, float | None] = {}
    for group in groups:
        subset = [record for record in records if str(record.get(key)) != group]
        out[group] = _ic_block(_direction_pairs(subset, target))["ic"]
    return out


def _bh_adjust(items: list[tuple[str, float]]) -> dict[str, float]:
    if not items:
        return {}
    order = sorted(range(len(items)), key=lambda index: items[index][1])
    adjusted = [1.0] * len(items)
    running = 1.0
    for rank in range(len(items), 0, -1):
        index = order[rank - 1]
        running = min(running, items[index][1] * len(items) / rank)
        adjusted[index] = running
    return {items[index][0]: adjusted[index] for index in range(len(items))}


# ---------------------------------------------------------------- 主流程
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="N4 共识 vs PM 预期差评测")
    parser.add_argument("--n1", required=True, help="N1 报告 JSON（含 rows/pairs）")
    parser.add_argument("--db", default="", help="19 dreambuddy_core.db（只读）")
    parser.add_argument("--consensus-fixture", default="", help="本地 dry-run 共识 JSON")
    parser.add_argument("--event-samples", default="", help="29 event_samples_*.jsonl")
    parser.add_argument(
        "--out", default=str(BASE_DIR / "ml_data/experiments/pm_n4_expectation_gap.json")
    )
    parser.add_argument("--min-n", type=int, default=100)
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    if not args.db and not args.consensus_fixture:
        parser.error("--db 与 --consensus-fixture 至少提供一个")

    n1_payload = json.loads(Path(args.n1).read_text(encoding="utf-8"))
    rows = list(n1_payload.get("rows") or [])
    pairs = list(n1_payload.get("pairs") or [])
    reader = ConsensusReader(db_path=args.db or None, fixture=args.consensus_fixture or None)
    events = load_event_index(args.event_samples)

    row_index = {(row.get("market_uid"), row.get("news_published_ms")): row for row in rows}
    records: list[dict] = []
    unmatched = 0
    for pair in pairs:
        key = (pair["market"].get("market_uid"), pair["news"].get("published_ms"))
        row = row_index.get(key)
        if row is None:
            unmatched += 1
            continue
        records.append(build_record(row, pair, reader, events))

    unsupported: dict[str, int] = {}
    for record in records:
        if record["status"] != "ok":
            unsupported[record["reason"]] = unsupported.get(record["reason"], 0) + 1
    valid = [record for record in records if record["status"] == "ok"]
    matched = [record for record in valid if record.get("returns")]

    entities = sorted({str(record["entity"]) for record in records})
    by_entity = {
        entity: _statistics(
            [record for record in records if str(record["entity"]) == entity],
            bootstrap=args.bootstrap,
            seed=args.seed,
        )
        for entity in entities
    }
    pooled = _statistics(records, bootstrap=args.bootstrap, seed=args.seed)

    primary_target = "surprise_z" if pooled["delta~surprise_z"]["n"] >= 5 else "y"
    windows = _expanding_windows(valid, primary_target)
    loo_entity = _leave_one_out(valid, primary_target, "entity")
    loo_period = _leave_one_out(valid, primary_target, "period")

    bh_items: list[tuple[str, float]] = []
    for name in ("delta~surprise_z", "delta~y"):
        p_value = pooled[name]["p"]
        if p_value is not None:
            bh_items.append((name, p_value))
    bh = _bh_adjust(bh_items)

    coverage = {
        "n1_rows": len(rows),
        "n1_pairs": len(pairs),
        "joined": len(records),
        "unmatched_pairs": unmatched,
        "n_valid": len(valid),
        "n_matched_events": len(matched),
        "event_match_rate": (len(matched) / len(valid)) if valid else None,
        "surprise_z_n": pooled["delta~surprise_z"]["n"],
        "unsupported": unsupported,
        "by_entity_n": {
            entity: {
                "n": by_entity[entity]["n"],
                "n_valid": by_entity[entity]["n_valid"],
            }
            for entity in entities
        },
    }

    reasons: list[str] = []
    entity_max = max((item["n_valid"] for item in by_entity.values()), default=0)
    if len(valid) < args.min_n and entity_max < args.min_n:
        reasons.append("insufficient_valid_pairs")
    if primary_target != "surprise_z":
        reasons.append("surprise_z_unavailable")
    if primary_target == "surprise_z":
        primary_ic = pooled["delta~surprise_z"]["ic"]
        if primary_ic is None or abs(primary_ic) < 0.05:
            reasons.append("ic_below_0.05")
        else:
            same_sign = sum(
                1
                for window in windows
                if window["ic"] is not None and sign(window["ic"]) == sign(primary_ic)
            )
            if same_sign < 3:
                reasons.append("windows_not_consistent")
            if bh.get("delta~surprise_z") is None or bh["delta~surprise_z"] >= 0.05:
                reasons.append("bh_not_significant")
            if any(
                value is not None and sign(value) != sign(primary_ic)
                for value in list(loo_entity.values()) + list(loo_period.values())
            ):
                reasons.append("loo_sign_flip")
    if coverage["event_match_rate"] is not None and coverage["event_match_rate"] < 0.5:
        reasons.append("event_match_below_0.5")

    gate = {
        "verdict": "expectation_gap_pass" if not reasons else "expectation_gap_not_passed",
        "reasons": reasons,
    }
    report = {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "spec": "N4 expectation gap v0.1",
        "n1_source": str(args.n1),
        "consensus_source": reader.source,
        "event_samples": str(args.event_samples) if args.event_samples else None,
        "min_n": args.min_n,
        "coverage": coverage,
        "pooled": pooled,
        "by_entity": by_entity,
        "primary_target": primary_target,
        "expanding_windows": windows,
        "leave_one_out": {"entity": loo_entity, "period": loo_period},
        "bh": bh,
        "negative_decision": None if not reasons else "expectation_gap_not_passed",
        "gate": gate,
        "rows": records,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print(
        json.dumps(
            {
                "consensus_source": reader.source,
                "coverage": coverage,
                "primary_target": primary_target,
                "pooled": {
                    key: value
                    for key, value in pooled.items()
                    if key in ("n", "n_valid", "brier", "delta~surprise_z", "delta~y")
                },
                "gate": report["gate"],
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
