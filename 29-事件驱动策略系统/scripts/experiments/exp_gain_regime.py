#!/usr/bin/env python3
"""离线消融：48 域 regime 四态 + 40 域美林象限是否为 M1（40 维）带来增益。

背景
    29 域 ``regime_context.py`` 只消费 48/40 的**最新**产物（``load_latest_regime``
    取 runtime 目录最后一天），运行链路里没有可直接训练的历史序列。本实验先验证
    历史序列能否由**只读快照 + 官方实现重算**得到，再按 t0 逐日取「当时」的
    regime / 象限，注入 ``evidence_features`` 与 40 维基线做 4 窗口消融。

数据来源（全部本地只读，禁止联网/造数）
    * 48 四态：``19-数据访问层/data/dreambuddy_core.db``（云端快照只读副本）
      的 ``mm_metrics`` 表：
        - ``sub_category='VIXCLS'``            → VIX 日频（1990 起）
        - ``sub_category='crypto_fear_greed'`` → Crypto F&G 日频（2018 起）
      口径完全复用 ``48-涌现架构/metrics/regime.py`` 的 ``build_regime_schema``
      （VIX 分档 + F&G 交叉），再复用 ``29 event_driven/regime_context.py`` 的
      ``RegimeTracker`` 做「确认 2 日 / 最短 3 日」平滑。
    * 40 象限：同上快照 ``mm_metrics`` 的 ``INDPRO`` / ``CPIAUCSL`` 月度水平值，
      复用 ``40-周期神经网络系统/scripts/p2_asset_rotation.py`` 的 ``yoy`` 与
      ``clock_quadrant``（growth 1.5 / inflation 2.5 阈值）。

前视偏差控制
    * regime：取**严格早于 t0 日期**的最后一个日终 RegimeSchema（VIX 收盘晚于
      当日盘中事件，故不用当日值）；
    * 象限：月度数据按「月末 + 15 天」估算发布日，只取发布日 ≤ t0 的月份；
    * 平滑器按日期顺序增量更新，等价于线上每日跑一次的行为；
    * 全程不读 t0 之后的任何行，不写生产表、不落模型、不联网。

用法
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_gain_regime.py

输出
    ``ml_data/experiments/gain_regime.json``：可行性与消融结论；
    历史序列不可用时输出 ``status=BLOCKED`` 的可行性 JSON（不硬造数据）。
    消融组：``regime``（四特征主组）与 ``regime_pair``（仅两维编码的对照），
    判定只看 ``regime`` 组。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根与 scripts 加入 sys.path
import argparse
import bisect
import calendar
import copy
import importlib.util
import json
import math
import sqlite3
import statistics
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = BASE_DIR / "scripts"
for path in (str(BASE_DIR), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import event_driven.m1_model as m1  # noqa: E402
from eval_cross_asset_features import load_rows  # noqa: E402
from event_driven.m1_model import EMBARGO_DAYS, _parse_ts, event_level_split, train_m1  # noqa: E402
from event_driven.regime_context import RegimeTracker, strength_multiplier  # noqa: E402

ROOT = BASE_DIR.parent
DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_xasset.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "gain_regime.json"
DEFAULT_SNAPSHOT_DB = ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
REGIME_MODULE = ROOT / "48-涌现架构" / "metrics" / "regime.py"
QUADRANT_MODULE = ROOT / "40-周期神经网络系统" / "scripts" / "p2_asset_rotation.py"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
HISTORY_START = "2023-01-01"  # 留够 1 年分位窗口 + 平滑预热
QUADRANT_RELEASE_LAG_DAYS = 15  # 月度宏观数据在次月 ~15 日发布

REGIME_KEYS = ("regime_code", "quadrant_code", "regime_risk_on", "regime_mult")
REGIME_CODES = {"risk_on": 0.0, "neutral": 1.0, "risk_off": 2.0, "crisis": 3.0}
QUADRANT_CODES = {"recovery": 0.0, "reflation": 1.0, "overheat": 2.0, "stagflation": 3.0}
# 主组 = 四特征；regime_pair = 仅两维编码，用于判断 regime_mult/risk_on 是否引入噪声
GROUPS: dict[str, tuple[str, ...]] = {
    "regime": REGIME_KEYS,
    "regime_pair": ("regime_code", "quadrant_code"),
}
METRIC_KEYS = (
    "brier_m1_raw",
    "brier_m1_cal",
    "brier_base",
    "improvement",
    "edge_vs_base",
    "hit_rate",
    "balanced_acc_test",
    "shadow_allowed",
)

BASE_NAMES = m1.FEATURE_NAMES[
    : len(m1.FEATURE_NAMES) - len(m1.MICRO_FEATURE_NAMES) - len(m1.EVIDENCE_FEATURE_NAMES)
]
MICRO_NAMES = m1.MICRO_FEATURE_NAMES
ORIG_EVIDENCE = m1.EVIDENCE_FEATURE_NAMES
ORIG_FEATURE_NAMES = m1.FEATURE_NAMES


def _patch_feature_names(extra: tuple[str, ...]) -> None:
    """把候选特征临时并进特征清单（实验结束恢复）。"""
    evidence = ORIG_EVIDENCE + tuple(extra)
    m1.EVIDENCE_FEATURE_NAMES = evidence
    m1.FEATURE_NAMES = tuple(BASE_NAMES) + evidence + tuple(MICRO_NAMES)


def _restore_feature_names() -> None:
    m1.EVIDENCE_FEATURE_NAMES = ORIG_EVIDENCE
    m1.FEATURE_NAMES = ORIG_FEATURE_NAMES


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载模块：{path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _month_end(month: str) -> date:
    year, mon = int(month[:4]), int(month[5:7])
    return date(year, mon, calendar.monthrange(year, mon)[1])


def _load_daily(con: sqlite3.Connection, sub_category: str, start: str) -> dict[str, float]:
    """取某指标每日最后一条（同一天多次采集只保留最新 timestamp）。"""
    out: dict[str, float] = {}
    rows = con.execute(
        "select date(timestamp,'unixepoch') d, metric_value v from mm_metrics "
        "where sub_category=? and metric_name='value' and timestamp>=strftime('%s',?) "
        "order by timestamp",
        (sub_category, start),
    )
    for day, value in rows:
        if day and value is not None:
            out[str(day)] = float(value)
    return out


def _load_monthly(con: sqlite3.Connection, sub_category: str, start: str) -> dict[str, float]:
    """取某月度指标每月最后一条水平值。"""
    out: dict[str, float] = {}
    rows = con.execute(
        "select date(timestamp,'unixepoch') d, metric_value v from mm_metrics "
        "where sub_category=? and metric_name='value' and timestamp>=strftime('%s',?) "
        "order by timestamp",
        (sub_category, start),
    )
    for day, value in rows:
        if day and value is not None:
            out[str(day)[:7]] = float(value)
    return out


def build_history(snapshot_db: Path) -> dict[str, Any]:
    """重算 2024-11~2025-11 覆盖的日频 regime 四态与月度美林象限。

    返回 ``{"ok": bool, "reason": str|None, "regime": {date: dict}, "quadrants": {month: dict}, ...}``。
    """
    if not snapshot_db.is_file():
        return {"ok": False, "reason": f"snapshot_missing:{snapshot_db}"}
    if not REGIME_MODULE.is_file():
        return {"ok": False, "reason": f"regime_module_missing:{REGIME_MODULE}"}
    if not QUADRANT_MODULE.is_file():
        return {"ok": False, "reason": f"quadrant_module_missing:{QUADRANT_MODULE}"}

    con = sqlite3.connect(f"file:{snapshot_db}?mode=ro", uri=True)
    try:
        vix = _load_daily(con, "VIXCLS", HISTORY_START)
        fng = _load_daily(con, "crypto_fear_greed", HISTORY_START)
        indpro = _load_monthly(con, "INDPRO", HISTORY_START)
        cpi = _load_monthly(con, "CPIAUCSL", HISTORY_START)
    finally:
        con.close()

    if not vix:
        return {"ok": False, "reason": "vix_history_empty"}
    if not fng:
        return {"ok": False, "reason": "crypto_fng_history_empty"}

    r48 = _load_module("metrics_regime_48", REGIME_MODULE)
    p2 = _load_module("p2_asset_rotation_40", QUADRANT_MODULE)

    fng_history = {day: {"value": value} for day, value in fng.items()}
    rows: list[dict] = []
    cursor = date.fromisoformat(HISTORY_START)
    last_day = date.fromisoformat(max(vix))
    while cursor <= last_day:
        key = cursor.isoformat()
        if key in vix:
            rows.append(
                {
                    "date": key,
                    "vix": vix[key],
                    "vix3m": None,  # 快照无 VIX3M → slope 缺失，confidence 以 level+fng 计
                    "vvix": None,
                    "put_call_ratio": None,
                    "source": "snapshot:mm_metrics",
                }
            )
        cursor += timedelta(days=1)

    tracker = RegimeTracker()
    regime: dict[str, dict] = {}
    for index, row in enumerate(rows):
        schema = r48.build_regime_schema(
            rows[: index + 1], crypto_fng=r48.pick_crypto_fng(fng_history, row["date"])
        )
        smooth = tracker.update(schema["label"], as_of=row["date"])
        confidence = float(schema.get("confidence") or 0.0)
        # 与 regime_context.build_regime_context 同口径：confidence<0.5 视为 degraded
        regime[row["date"]] = {
            "label": smooth["label"],
            "raw_label": smooth["raw_label"],
            "confidence": confidence,
            "available": confidence >= 0.5,
        }

    quadrants: dict[str, dict] = {}
    for month in sorted(set(indpro) & set(cpi)):
        growth = p2.yoy(indpro, month)
        inflation = p2.yoy(cpi, month)
        if growth is None or inflation is None:
            continue
        available_on = _month_end(month) + timedelta(days=QUADRANT_RELEASE_LAG_DAYS)
        quadrants[month] = {
            "quadrant": p2.clock_quadrant(growth, inflation),
            "growth_yoy": round(float(growth), 4),
            "inflation_yoy": round(float(inflation), 4),
            "available_on": available_on.isoformat(),
        }

    return {
        "ok": True,
        "reason": None,
        "regime": regime,
        "quadrants": quadrants,
        "regime_dates": sorted(regime),
        "quadrant_months": sorted(quadrants),
        "coverage": {
            "vix_days": len(vix),
            "fng_days": len(fng),
            "regime_days": len(regime),
            "quadrant_months": len(quadrants),
            "regime_first": min(regime) if regime else None,
            "regime_last": max(regime) if regime else None,
        },
    }


def _asof_regime(history: dict, moment: datetime) -> dict | None:
    """严格早于 t0 日期的最后一天（避免用当日收盘回填盘中事件）。"""
    target = moment.date().isoformat()
    dates = history["regime_dates"]
    index = bisect.bisect_left(dates, target) - 1
    return history["regime"][dates[index]] if index >= 0 else None


def _asof_quadrant(history: dict, moment: datetime) -> dict | None:
    """发布日 ≤ t0 的最后一个月份象限。"""
    day = moment.date().isoformat()
    chosen = None
    for month in history["quadrant_months"]:
        item = history["quadrants"][month]
        if item["available_on"] <= day:
            chosen = item
        else:
            break
    return chosen


def _enrich(rows: list[dict], history: dict) -> tuple[list[dict], dict, dict]:
    enriched: list[dict] = []
    coverage = dict.fromkeys(REGIME_KEYS, 0)
    regime_counts: dict[str, int] = {}
    quadrant_counts: dict[str, int] = {}
    for row in rows:
        item = copy.deepcopy(row)
        moment = _parse_ts(item.get("ts"))
        regime = _asof_regime(history, moment) if moment else None
        quadrant = _asof_quadrant(history, moment) if moment else None
        label = regime["label"] if regime and regime.get("available") else "neutral"
        quad = quadrant["quadrant"] if quadrant else None
        extras = {
            "regime_code": REGIME_CODES.get(label, 1.0),
            "quadrant_code": QUADRANT_CODES.get(str(quad).lower(), 1.0) if quad else 1.0,
            "regime_risk_on": 1.0 if label == "risk_on" else 0.0,
            "regime_mult": strength_multiplier(label, quad),
        }
        evidence = dict(item.get("evidence_features") or {})
        evidence.update(extras)
        item["evidence_features"] = evidence
        enriched.append(item)
        if regime and regime.get("available"):
            regime_counts[label] = regime_counts.get(label, 0) + 1
            coverage["regime_code"] += 1
            coverage["regime_risk_on"] += 1
            coverage["regime_mult"] += 1
        if quad:
            quadrant_counts[quad] = quadrant_counts.get(quad, 0) + 1
            coverage["quadrant_code"] += 1
    total = len(enriched) or 1
    coverage = {key: round(count / total, 4) for key, count in coverage.items()}
    distribution = {"regime": regime_counts, "quadrant": quadrant_counts}
    return enriched, coverage, distribution


def _pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 1e-15 or syy <= 1e-15:
        return 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    return sxy / math.sqrt(sxx * syy)


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _redundancy(rows: list[dict]) -> dict[str, dict]:
    """候选特征与 40 维基线的 Pearson r；额外点名 mv_vol_regime / mv_trend_regime。"""
    _patch_feature_names(())
    try:
        existing = m1.build_feature_rows(rows)
    finally:
        _restore_feature_names()
    extras = {
        key: [_to_float((row.get("evidence_features") or {}).get(key)) for row in rows]
        for key in REGIME_KEYS
    }
    names = list(ORIG_FEATURE_NAMES)
    out: dict[str, dict] = {}
    for key, values in extras.items():
        best_name, best_r = None, 0.0
        for name in names:
            column = [_to_float(row.get(name)) for row in existing]
            r = _pearson(values, column)
            if abs(r) > abs(best_r):
                best_name, best_r = name, r
        vs: dict[str, float] = {}
        for name in ("mv_vol_regime", "mv_trend_regime"):
            column = [_to_float(row.get(name)) for row in existing]
            vs[name] = round(_pearson(values, column), 4)
        out[key] = {"max_abs_r": round(best_r, 4), "closest": best_name, "vs": vs}
    return out


def _metrics(result: dict) -> dict:
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics") or {}
    out = {key: metrics.get(key) for key in METRIC_KEYS}
    out["balanced_acc_test"] = metrics.get("balanced_accuracy")
    out["shadow_allowed"] = bool((manifest.get("gate") or {}).get("shadow_allowed", False))
    out["trained"] = bool(result.get("trained"))
    return out


def _event_cutoffs(rows: list[dict], fractions: list[float]) -> list[tuple[float, datetime]]:
    times: dict[str, datetime] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = _parse_ts(row.get("ts"))
        if not event_id or moment is None:
            continue
        if event_id not in times or moment < times[event_id]:
            times[event_id] = moment
    ordered = sorted(times, key=lambda eid: (times[eid], eid))
    total = len(ordered)
    cutoffs: list[tuple[float, datetime]] = []
    for fraction in fractions:
        index = min(total, max(1, int(round(total * fraction))))
        cutoffs.append((fraction, times[ordered[index - 1]]))
    return cutoffs


def _summary(values: list[float | None]) -> dict:
    clean = [float(v) for v in values if isinstance(v, (int, float))]
    if not clean:
        return {"mean": None, "std": None, "n": 0}
    return {
        "mean": round(statistics.fmean(clean), 6),
        "std": round(statistics.pstdev(clean), 6) if len(clean) > 1 else 0.0,
        "n": len(clean),
    }


def run(
    rows: list[dict], history: dict, fractions: list[float], embargo_days: int, label_horizon: str
) -> dict:
    enriched, coverage, distribution = _enrich(rows, history)
    redundancy = _redundancy(enriched)
    cutoffs = _event_cutoffs(rows, fractions)

    windows: list[dict] = []
    series: dict[str, dict[str, list]] = {"base": {key: [] for key in METRIC_KEYS}}
    for group in GROUPS:
        series[group] = {key: [] for key in METRIC_KEYS}
    deltas: dict[str, dict[str, list[float]]] = {
        group: {"delta_improvement": [], "delta_brier_cal": []} for group in GROUPS
    }

    for index, (fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in enriched if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        split = event_level_split(window_rows, embargo_days=embargo_days)
        entry: dict[str, Any] = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "events": len(split.get("train", []))
            + len(split.get("valid", []))
            + len(split.get("test", [])),
            "groups": {},
        }
        for group, extra in (("base", ()), *GROUPS.items()):
            _patch_feature_names(extra)
            try:
                result = train_m1(
                    copy.deepcopy(window_rows),
                    model_dir=None,
                    embargo_days=embargo_days,
                    label_horizon=label_horizon,
                )
            finally:
                _restore_feature_names()
            metrics = _metrics(result)
            entry["groups"][group] = metrics
            for key in METRIC_KEYS:
                series[group][key].append(metrics.get(key))
            if group != "base":
                base_imp = entry["groups"]["base"].get("improvement")
                base_cal = entry["groups"]["base"].get("brier_m1_cal")
                if isinstance(base_imp, (int, float)) and isinstance(
                    metrics.get("improvement"), (int, float)
                ):
                    deltas[group]["delta_improvement"].append(metrics["improvement"] - base_imp)
                if isinstance(base_cal, (int, float)) and isinstance(
                    metrics.get("brier_m1_cal"), (int, float)
                ):
                    deltas[group]["delta_brier_cal"].append(base_cal - metrics["brier_m1_cal"])
        windows.append(entry)

    summary: dict[str, Any] = {"base": {key: _summary(series["base"][key]) for key in METRIC_KEYS}}
    for group in GROUPS:
        summary[group] = {key: _summary(series[group][key]) for key in METRIC_KEYS}
        summary[group]["delta_improvement"] = _summary(deltas[group]["delta_improvement"])
        summary[group]["delta_brier_cal"] = _summary(deltas[group]["delta_brier_cal"])
        better = sum(
            1
            for window in windows
            if (window["groups"][group].get("improvement") or -1.0)
            > (window["groups"]["base"].get("improvement") or -1.0)
        )
        summary[group]["better_windows"] = better

    group = "regime"
    mean_delta = summary[group]["delta_improvement"]["mean"]
    better = summary[group]["better_windows"]
    total_windows = len(windows)
    include = bool(better >= 3 and total_windows >= 4 and mean_delta is not None and mean_delta > 0)
    verdict = {
        "decision": "include" if include else "exclude",
        "rule": "≥3/4 窗口 improvement 更优且 Δimprovement 均值>0",
        "better_windows": better,
        "total_windows": total_windows,
        "mean_delta_improvement": mean_delta,
    }

    return {
        "status": "OK",
        "dataset": "xasset",
        "label_horizon": label_horizon,
        "embargo_days": embargo_days,
        "base_feature_count": len(ORIG_FEATURE_NAMES),
        "fractions": fractions,
        "candidate_keys": {key: list(value) for key, value in GROUPS.items()},
        "history_source": {
            "snapshot_db": str(DEFAULT_SNAPSHOT_DB),
            "regime_module": str(REGIME_MODULE),
            "quadrant_module": str(QUADRANT_MODULE),
            "regime_inputs": ["mm_metrics.VIXCLS", "mm_metrics.crypto_fear_greed"],
            "quadrant_inputs": ["mm_metrics.INDPRO", "mm_metrics.CPIAUCSL"],
            "regime_days": history["coverage"]["regime_days"],
            "regime_first": history["coverage"]["regime_first"],
            "regime_last": history["coverage"]["regime_last"],
            "quadrant_months": history["coverage"]["quadrant_months"],
        },
        "assumptions": {
            "regime_as_of": "取严格早于 t0 日期的最后一个日终 RegimeSchema（不用当日收盘）",
            "quadrant_as_of": f"月度宏观按月末+{QUADRANT_RELEASE_LAG_DAYS}天估算发布日，只取发布日<=t0",
            "missing_slope": "快照无 VIX3M/VVIX/put_call，slope 缺失；confidence=0.6（level+fng），仍>=0.5 可用",
            "revision": "宏观为快照内的最终值（无 vintage 回溯），象限仅月度粒度，偏差有限",
        },
        "coverage": coverage,
        "distribution": distribution,
        "redundancy": redundancy,
        "windows": windows,
        "summary": summary,
        "verdict": verdict,
    }


def blocked_report(reason: str, checks: dict, rows_path: Path) -> dict:
    return {
        "status": "BLOCKED",
        "reason": reason,
        "samples": str(rows_path),
        "checks": checks,
        "missing": [
            "48/runtime/regime 无历史文件（load_latest_regime 只取最后一天）",
            "本地 18-数据获取中心/data_center.db 不存在，无法走 regime.py 的原生 load_rows 链路",
        ],
        "minimal_backfill_plan": [
            "① 以只读快照 19-数据访问层/data/dreambuddy_core.db 的 mm_metrics(VIXCLS, crypto_fear_greed) 为输入，"
            "按日调用 48 metrics/regime.build_regime_schema 重算历史 RegimeSchema（或在云端跑 regime.py --write-history 落 runtime/regime/）",
            "② 以 mm_metrics(INDPRO, CPIAUCSL) 月度水平值调用 40 p2_asset_rotation.clock_quadrant 重算历史象限",
            "③ 按 t0 严格取前一日 regime 与已发布月份象限，禁止用当前值回填",
        ],
        "verdict": {"decision": "needs_backfill", "rule": "历史序列不可得，不做硬造"},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 域 regime/象限特征增益消融")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--snapshot-db", default=str(DEFAULT_SNAPSHOT_DB))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--embargo-days", type=int, default=EMBARGO_DAYS)
    parser.add_argument("--fractions", default=",".join(str(v) for v in DEFAULT_FRACTIONS))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        print(f"[exp] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[exp] 样本为空：{path}", file=sys.stderr)
        return 2

    snapshot = Path(args.snapshot_db)
    history = build_history(snapshot)
    checks = {
        "samples_exists": path.is_file(),
        "snapshot_db_exists": snapshot.is_file(),
        "regime_module_exists": REGIME_MODULE.is_file(),
        "quadrant_module_exists": QUADRANT_MODULE.is_file(),
        "runtime_regime_dir": str(ROOT / "48-涌现架构" / "runtime" / "regime"),
        "runtime_regime_dir_exists": (ROOT / "48-涌现架构" / "runtime" / "regime").is_dir(),
    }
    if not history.get("ok"):
        report = blocked_report(str(history.get("reason")), checks, path)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[exp] BLOCKED({history.get('reason')}) → {out}", file=sys.stderr)
        return 0

    fractions = [float(value) for value in str(args.fractions).split(",") if value.strip()]
    report = run(rows, history, fractions, args.embargo_days, args.label_horizon)
    report["checks"] = checks
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[exp] rows={len(rows)} → {out}")
    print(
        f"  coverage regime={report['coverage']['regime_code']:.3f} "
        f"quadrant={report['coverage']['quadrant_code']:.3f}"
    )
    for key, item in report["redundancy"].items():
        print(
            f"  r({key}) max|r|={item['max_abs_r']:+.3f} vs {item['closest']} | mv_vol={item['vs']['mv_vol_regime']:+.3f} mv_trend={item['vs']['mv_trend_regime']:+.3f}"
        )
    summ = report["summary"]["regime"]
    print(
        f"  regime Δimp={summ['delta_improvement']['mean']:+.6f} "
        f"Δcal={summ['delta_brier_cal']['mean']:+.6f} "
        f"better={summ['better_windows']}/{len(report['windows'])} "
        f"hit={summ['hit_rate']['mean']:.4f} shadow={summ['shadow_allowed']['mean']:.1f} "
        f"→ {report['verdict']['decision']}"
    )
    pair = report["summary"]["regime_pair"]
    print(
        f"  pair   Δimp={pair['delta_improvement']['mean']:+.6f} "
        f"better={pair['better_windows']}/{len(report['windows'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
