#!/usr/bin/env python3
"""P2 消融：预测市场时序特征组对 40 维 M1 基线是否带来增益（SPEC-29 v0.2 §9/§12）。

做法
    * 样本：与 ``exp_29_signal_gain.py`` 同一份 40 维基线；
    * 预测市场特征来源（按优先级）：
        1. ``--pm-fixtures``：JSONL，每行 ``{"event_id", "features", "sample_n", "degraded"}``；
        2. ``--pm-db``：走 19 DAL，按 ``asset_class`` 作 topic 联想，t0 前 14d 1h 蜡烛重算；
      两者都没有 → 覆盖率 0，**不训练、不造数**，只报 base 复现；
    * 复用 base 脚本的 4 扩张窗 / embargo / ``_patch_feature_names``；
    * 分组消融：pm_level / pm_trend / pm_consensus / pm_divergence / pm_implied_dist / pm_all；
    * 额外报告：每个特征覆盖率、与现有 40 维最大 |Pearson r|、「隐含移动 vs 实现移动」偏误。

用法
    cd 29-事件驱动策略系统
    python3 scripts/experiments/exp_29_pm_gain.py                 # 仅复现 base
    python3 scripts/experiments/exp_29_pm_gain.py --pm-db ./data/dreambuddy_core.db
    # 离线研究（历史回填蜡烛 available_at≈今天，严格 PIT 取不到 → 放宽并标记）
    python3 scripts/experiments/exp_29_pm_gain.py --pm-db ./data/dreambuddy_core.db --pm-research-asof
    python3 scripts/experiments/exp_29_pm_gain.py --pm-fixtures ml_data/pm_features.jsonl

输出
    ``ml_data/experiments/exp_29_pm_gain.json``（不写模型、不联网）。
"""

from __future__ import annotations

# ruff: noqa: E402 — 先补齐 sys.path
import argparse
import copy
import json
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

BASE_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = BASE_DIR / "scripts"
for path in (str(BASE_DIR), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import event_driven.m1_model as m1  # noqa: E402
import exp_29_signal_gain as base_exp  # noqa: E402
from eval_cross_asset_features import load_rows  # noqa: E402
from event_driven.m1_model import _parse_ts, train_m1  # noqa: E402
from event_driven.prediction_market_features import (  # noqa: E402
    PMSeriesPoint,
    compute_features,
)

DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "exp_29_pm_gain.json"

# 40 维基线复现目标（SPEC §12）。
BASE_TARGETS = {
    "improvement": 0.347294,
    "brier_m1_cal": 0.257349,
    "hit_rate": 0.564649,
}

GROUPS: dict[str, tuple[str, ...]] = {
    "pm_level": (
        "pm_p_mid",
        "pm_p_cal",
        "pm_p_conviction",
        "pm_p_extreme",
        "pm_spread",
    ),
    "pm_trend": (
        "pm_ma_6h",
        "pm_ma_24h",
        "pm_ma_7d",
        "pm_ma_cross",
        "pm_slope_24h",
        "pm_slope_z",
        "pm_mom_1h",
        "pm_mom_6h",
        "pm_mom_24h",
        "pm_mom_7d",
        "pm_accel",
        "pm_vol_24h",
        "pm_z_7d",
    ),
    "pm_consensus": (
        "pm_consensus_shift_24h",
        "pm_consensus_velocity",
        "pm_trend_flip",
        "pm_cross_market_disp",
    ),
    "pm_divergence": (
        "pm_news_divergence",
        "pm_news_align",
        "pm_priced_in_ratio",
        "pm_news_lead",
        "pm_implied_move",
        "pm_expected_reaction",
    ),
    "pm_implied_dist": (
        "pm_implied_mean",
        "pm_implied_p10",
        "pm_implied_p50",
        "pm_implied_p90",
        "pm_implied_skew",
        "pm_ladder_buckets",
    ),
}
GROUPS["pm_all"] = tuple(sorted({key for keys in GROUPS.values() for key in keys}))


# --------------------------------------------------------------------- features
def _load_fixtures(path: Path) -> dict[str, dict]:
    mapping: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        event_id = str(item.get("event_id") or "")
        features = item.get("features")
        if event_id and isinstance(features, dict):
            mapping[event_id] = {key: float(value) for key, value in features.items()}
    return mapping


def _load_from_dal(
    rows: list[dict], db_path: str, max_rows: int, *, research_asof: bool = False
) -> dict[str, dict]:
    """FAIL-OPEN：无 pm 数据 / DAL 不可用 → 返回空映射（覆盖率 0）。

    ``research_asof=True`` 为离线研究模式（PIT 放宽）：19 ``load_outcome_history``
    强制 ``available_at <= as_of``，而 18 历史回填按 SPEC §7.7 把 ``available_at``
    记为采集时刻（≈今天），历史 as_of 永远看不到。研究模式下改用 as_of=now 拉取
    全量，再在本地按 ``source_ts <= t0`` 截断，结果标记 ``pit_relaxed``，
    禁止用于 live / 生产决策。
    """
    import os

    os.environ["DAL_DB_PATH"] = db_path
    dal_root = base_exp.BASE_DIR.parent / "19-数据访问层"
    if dal_root.is_dir() and str(dal_root) not in sys.path:
        sys.path.insert(0, str(dal_root))
    try:
        from dreambuddy_dal import get_prediction_market_query_service, get_prediction_market_repo
        from dreambuddy_dal.models.prediction_market import (
            MarketSearchQuery,
            OutcomeHistoryQuery,
        )
    except Exception as exc:
        print(
            f"[exp] DAL 不可用（FAIL-OPEN，覆盖率 0）：{type(exc).__name__}: {exc}", file=sys.stderr
        )
        return {}
    service = get_prediction_market_query_service()
    repo = get_prediction_market_repo()
    now = datetime.now(timezone.utc)
    mapping: dict[str, dict] = {}
    for row in rows[:max_rows]:
        event_id = str(row.get("event_id") or "")
        t0 = _parse_ts(row.get("ts"))
        topic = str(row.get("asset_class") or "")
        if not event_id or t0 is None or event_id in mapping or not topic:
            continue
        asof = now if research_asof else t0
        try:
            result = service.search(
                MarketSearchQuery(topic=topic, active_only=False, limit=3, as_of=asof)
            )
            if not result.items or not result.items[0].outcome_uid:
                continue
            outcome_uid = result.items[0].outcome_uid
            window_start = t0 - timedelta(days=14)
            by_ts: dict[object, float] = {}
            # Polymarket 仅最近 90d 提供 1h，更早区间只有 720m（12h）粒度：
            # 先取粗粒度，再用 1h 覆盖重叠段（同一 bucket 以 1h 为准）。
            for interval in ("720m", "1h"):
                for point in repo.load_outcome_history(
                    OutcomeHistoryQuery(
                        outcome_uid=outcome_uid,
                        start=window_start,
                        end=t0,
                        as_of=asof,
                        interval=interval,
                    )
                ):
                    if point.close is None or not point.is_complete or point.source_ts > t0:
                        continue
                    by_ts[point.source_ts] = float(point.close)
        except Exception:
            continue
        points = [PMSeriesPoint(ts, close) for ts, close in sorted(by_ts.items())]
        if not points:
            continue
        feature_result = compute_features(points, as_of=t0)
        if feature_result.features:
            mapping[event_id] = feature_result.features
    return mapping


def _attach(rows: list[dict], mapping: dict[str, dict]) -> tuple[list[dict], dict[str, int]]:
    coverage: dict[str, int] = {}
    enriched: list[dict] = []
    for row in rows:
        item = copy.deepcopy(row)
        features = mapping.get(str(item.get("event_id") or ""))
        if features:
            evidence = dict(item.get("evidence_features") or {})
            evidence.update(features)
            item["evidence_features"] = evidence
            for key in features:
                coverage[key] = coverage.get(key, 0) + 1
        enriched.append(item)
    total = len(enriched) or 1
    return enriched, {key: round(count / total, 4) for key, count in sorted(coverage.items())}


def _redundancy(rows: list[dict], keys: Iterable[str]) -> dict[str, dict]:
    base_exp._patch_feature_names(())
    existing = m1.build_feature_rows(rows)
    base_exp._restore_feature_names()
    out: dict[str, dict] = {}
    for key in keys:
        values = [base_exp._to_float((row.get("evidence_features") or {}).get(key)) for row in rows]
        if not any(abs(value) > 1e-12 for value in values):
            continue
        best_name, best_r = None, 0.0
        for name in base_exp.ORIG_FEATURE_NAMES:
            column = [base_exp._to_float(row.get(name)) for row in existing]
            r = base_exp._pearson(values, column)
            if abs(r) > abs(best_r):
                best_name, best_r = name, r
        out[key] = {"max_abs_r": round(best_r, 4), "closest": best_name}
    return out


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = average
        i = j + 1
    return ranks


def _implied_vs_realized(rows: list[dict]) -> dict:
    """复核「隐含 vs 实现」口径。

    ``pm_implied_move = κ·vol·√(τ/24)`` 是**概率单位**（概率变化的标准差），
    而 ``forward_return_24h`` 是**收益单位**；直接相减/比大小是量纲错误，
    这也是「实现>隐含 67.7%」与文献相反的根因，不是市场真的更波动。

    这里按资产桶做一次过原点最小二乘 ``realized ≈ κ·implied`` 把概率折算成
    收益单位，再给出可比的高估比例与秩相关。κ 只影响**度量口径**：树模型对
    特征常数缩放不敏感，故该校正不改变任何模型指标。
    """
    pairs: list[tuple[str, float, float]] = []
    for row in rows:
        feature = (row.get("evidence_features") or {}).get("pm_implied_move")
        forward = row.get("forward_return_24h")
        if feature is None or forward is None:
            continue
        pairs.append((str(row.get("asset_class") or ""), abs(float(feature)), abs(float(forward))))
    if not pairs:
        return {
            "n": 0,
            "mean_implied": None,
            "mean_realized": None,
            "realized_gt_implied_share": None,
        }
    kappa: dict[str, float] = {}
    buckets = {bucket for bucket, _i, _r in pairs}
    for bucket in buckets:
        xs = [i for b, i, _r in pairs if b == bucket]
        ys = [r for b, _i, r in pairs if b == bucket]
        denom = sum(x * x for x in xs)
        kappa[bucket] = (sum(x * y for x, y in zip(xs, ys, strict=False)) / denom) if denom else 1.0
    implied = [i for _b, i, _r in pairs]
    realized = [r for _b, _i, r in pairs]
    fitted = [kappa[b] * i for b, i, _r in pairs]
    rank_ic = base_exp._pearson(_ranks(implied), _ranks(realized))
    return {
        "n": len(pairs),
        "mean_implied": round(statistics.fmean(implied), 6),
        "mean_realized": round(statistics.fmean(realized), 6),
        "kappa_by_bucket": {k: round(v, 4) for k, v in sorted(kappa.items())},
        "mean_implied_return_units": round(statistics.fmean(fitted), 6),
        "realized_gt_implied_share": round(
            sum(1 for i, r in zip(implied, realized, strict=False) if r > i) / len(implied), 4
        ),
        "realized_gt_implied_fitted_share": round(
            sum(1 for i, r in zip(fitted, realized, strict=False) if r > i) / len(fitted), 4
        ),
        "rank_ic": round(rank_ic, 4) if rank_ic is not None else None,
        "note": "κ 为概率→收益的最小二乘斜率（口径校正，非模型改动；树模型对常数缩放不变）",
    }


def _normalize_by_bucket(rows: list[dict]) -> int:
    """按资产桶对 PM 特征做 z-score（P1 验收项；全样本统计，研究口径）。"""
    from event_driven.prediction_market_features import PM_FEATURE_NAMES

    grouped: dict[tuple[str, str], list[float]] = {}
    for row in rows:
        evidence = row.get("evidence_features") or {}
        bucket = str(row.get("asset_class") or "")
        for name in PM_FEATURE_NAMES:
            value = evidence.get(name)
            if isinstance(value, (int, float)):
                grouped.setdefault((bucket, name), []).append(float(value))
    stats: dict[tuple[str, str], tuple[float, float]] = {}
    for key, values in grouped.items():
        if len(values) < 2:
            continue
        stdev = statistics.pstdev(values)
        if stdev > 0:
            stats[key] = (statistics.fmean(values), stdev)
    changed = 0
    for row in rows:
        evidence = row.get("evidence_features")
        if not evidence:
            continue
        bucket = str(row.get("asset_class") or "")
        for name in list(evidence):
            key = (bucket, name)
            if key in stats and isinstance(evidence[name], (int, float)):
                mean, stdev = stats[key]
                evidence[name] = (float(evidence[name]) - mean) / stdev
                changed += 1
    return changed


_AMPLITUDE_SIGNALS = ("pm_mom_1h", "pm_trend_flip", "pm_implied_move", "pm_ma_6h")


def _amplitude_eval(rows: list[dict], fractions: list[float]) -> dict:
    """H1 检验：PM 信号对 |24h 前向收益|（**幅度**）的样本外秩相关。

    方向型消融（brier/improvement）考核的是涨跌方向，而 SPEC 的 H1 是
    「预期差 → 波动放大」，目标应为幅度。这里按同一时间切分，在每个扩张窗口
    取后 30% 作为留出段，计算 Spearman IC（不做任何拟合）。
    """
    parsed = [(row, _parse_ts(row.get("ts"))) for row in rows]
    parsed = [(row, ts) for row, ts in parsed if ts is not None]
    parsed.sort(key=lambda item: item[1])
    ordered = [row for row, _ts in parsed]
    cutoffs = base_exp._event_cutoffs(ordered, fractions)
    out: dict[str, dict] = {}
    for index, (_fraction, cutoff) in enumerate(cutoffs):
        window = [row for row, ts in parsed if ts <= cutoff]
        if len(window) < 50:
            continue
        holdout = window[int(len(window) * 0.7) :]
        entry: dict = {"rows": len(window), "holdout": len(holdout)}
        for name in _AMPLITUDE_SIGNALS:
            pairs: list[tuple[float, float]] = []
            for row in holdout:
                value = (row.get("evidence_features") or {}).get(name)
                forward = row.get("forward_return_24h")
                if isinstance(value, (int, float)) and isinstance(forward, (int, float)):
                    pairs.append((float(value), abs(float(forward))))
            if len(pairs) < 50:
                continue
            ic = base_exp._pearson(_ranks([p[0] for p in pairs]), _ranks([p[1] for p in pairs]))
            entry[name] = round(ic, 4) if ic is not None else None
        out[f"w{index + 1}"] = entry
    return out


def _ic_eval(rows: list[dict]) -> dict:
    """P0 前置诊断：PM 特征与 4h/24h 前向收益绝对值的 Spearman 相关。"""
    from event_driven.prediction_market_features import PM_FEATURE_NAMES

    out: dict[str, dict[str, float]] = {}
    for horizon in ("forward_return_4h", "forward_return_24h"):
        for name in PM_FEATURE_NAMES:
            pairs: list[tuple[float, float]] = []
            for row in rows:
                value = (row.get("evidence_features") or {}).get(name)
                forward = row.get(horizon)
                if isinstance(value, (int, float)) and isinstance(forward, (int, float)):
                    pairs.append((float(value), abs(float(forward))))
            if len(pairs) < 50:
                continue
            ic = base_exp._pearson(_ranks([p[0] for p in pairs]), _ranks([p[1] for p in pairs]))
            if ic is not None:
                out.setdefault(horizon, {})[name] = round(ic, 4)
    return out


# ----------------------------------------------------------------------- ablation
def run(
    rows: list[dict],
    mapping: dict[str, dict],
    fractions: list[float],
    embargo_days: int,
    label_horizon: str,
    *,
    normalize: str = "none",
    allowed_groups: set[str] | None = None,
) -> dict:
    enriched, coverage = _attach(rows, mapping)
    normalized_cells = _normalize_by_bucket(enriched) if normalize == "bucket" else 0
    covered_keys = set(coverage)
    groups = {
        name: tuple(key for key in keys if key in covered_keys) for name, keys in GROUPS.items()
    }
    if allowed_groups:
        groups = {name: keys for name, keys in groups.items() if name in allowed_groups}
    trainable = {name: keys for name, keys in groups.items() if keys}
    redundancy = _redundancy(enriched, GROUPS["pm_all"])
    cutoffs = base_exp._event_cutoffs(rows, fractions)

    windows: list[dict] = []
    series: dict[str, dict[str, list]] = {"base": {k: [] for k in base_exp.METRIC_KEYS}}
    for name in trainable:
        series[name] = {k: [] for k in base_exp.METRIC_KEYS}
    deltas: dict[str, dict[str, list[float]]] = {
        name: {"delta_improvement": [], "delta_brier_cal": []} for name in trainable
    }

    for index, (fraction, cutoff) in enumerate(cutoffs, start=1):
        window_rows = [row for row in enriched if (_parse_ts(row.get("ts")) or cutoff) <= cutoff]
        entry: dict[str, Any] = {
            "window": index,
            "fraction": fraction,
            "cutoff_ts": cutoff.isoformat(),
            "rows": len(window_rows),
            "groups": {},
        }
        for name, extra in (("base", ()), *trainable.items()):
            base_exp._patch_feature_names(extra)
            try:
                result = train_m1(
                    copy.deepcopy(window_rows),
                    model_dir=None,
                    embargo_days=embargo_days,
                    label_horizon=label_horizon,
                )
            finally:
                base_exp._restore_feature_names()
            metrics = base_exp._metrics(result)
            entry["groups"][name] = metrics
            for key in base_exp.METRIC_KEYS:
                series[name][key].append(metrics.get(key))
            if name != "base":
                base_imp = entry["groups"]["base"].get("improvement")
                base_cal = entry["groups"]["base"].get("brier_m1_cal")
                if isinstance(base_imp, (int, float)) and isinstance(
                    metrics.get("improvement"), (int, float)
                ):
                    deltas[name]["delta_improvement"].append(metrics["improvement"] - base_imp)
                if isinstance(base_cal, (int, float)) and isinstance(
                    metrics.get("brier_m1_cal"), (int, float)
                ):
                    deltas[name]["delta_brier_cal"].append(base_cal - metrics["brier_m1_cal"])
        windows.append(entry)

    summary: dict[str, Any] = {
        "base": {key: base_exp._summary(series["base"][key]) for key in base_exp.METRIC_KEYS}
    }
    for name in trainable:
        summary[name] = {key: base_exp._summary(series[name][key]) for key in base_exp.METRIC_KEYS}
        summary[name]["delta_improvement"] = base_exp._summary(deltas[name]["delta_improvement"])
        summary[name]["delta_brier_cal"] = base_exp._summary(deltas[name]["delta_brier_cal"])
        summary[name]["better_windows"] = sum(
            1
            for window in windows
            if (window["groups"][name].get("improvement") or -1.0)
            > (window["groups"]["base"].get("improvement") or -1.0)
        )

    base_repro = {
        key: {
            "target": target,
            "observed": summary["base"][key]["mean"],
            "abs_diff": (
                None
                if summary["base"][key]["mean"] is None
                else round(abs(summary["base"][key]["mean"] - target), 6)
            ),
        }
        for key, target in BASE_TARGETS.items()
    }

    return {
        "dataset": "xasset",
        "label_horizon": label_horizon,
        "embargo_days": embargo_days,
        "base_feature_count": len(base_exp.ORIG_FEATURE_NAMES),
        "fractions": fractions,
        "pm_rows_with_features": sum(
            1 for row in enriched if mapping.get(str(row.get("event_id")))
        ),
        "coverage": coverage,
        "trained_groups": {name: list(keys) for name, keys in trainable.items()},
        "skipped_groups": [name for name in GROUPS if name not in trainable],
        "redundancy": redundancy,
        "implied_vs_realized": _implied_vs_realized(enriched),
        "pm_normalize": normalize,
        "pm_normalized_cells": normalized_cells,
        "ic_eval": _ic_eval(enriched),
        "amplitude_eval": _amplitude_eval(enriched, fractions),
        "base_reproduction": base_repro,
        "windows": windows,
        "summary": summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="预测市场时序特征分组消融（P2）")
    parser.add_argument("--samples", default=str(base_exp.DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--pm-fixtures", default="")
    parser.add_argument("--pm-db", default="")
    parser.add_argument("--pm-max-rows", type=int, default=500)
    parser.add_argument(
        "--pm-research-asof",
        action="store_true",
        help="离线研究模式：as_of=now 拉全量后按 t0 截断（PIT 放宽，禁止用于 live）",
    )
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument(
        "--pm-normalize",
        default="none",
        choices=["none", "bucket"],
        help="P1：按资产桶对 PM 特征做 z-score（研究口径，全样本统计）",
    )
    parser.add_argument(
        "--pm-groups",
        default="",
        help="P1：只跑指定分组（逗号分隔，如 pm_divergence,pm_all）；留空跑全部",
    )
    parser.add_argument("--embargo-days", type=int, default=m1.EMBARGO_DAYS)
    parser.add_argument("--fractions", default=",".join(str(v) for v in base_exp.DEFAULT_FRACTIONS))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[exp] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[exp] 样本为空：{path}", file=sys.stderr)
        return 2
    fractions = [float(value) for value in str(args.fractions).split(",") if value.strip()]

    mapping: dict[str, dict] = {}
    if args.pm_fixtures:
        fixture_path = Path(args.pm_fixtures)
        if fixture_path.is_file():
            mapping = _load_fixtures(fixture_path)
    elif args.pm_db:
        mapping = _load_from_dal(
            rows, args.pm_db, args.pm_max_rows, research_asof=args.pm_research_asof
        )
    if not mapping:
        print("[exp] 预测市场特征覆盖 0（FAIL-OPEN）：仅复现 base，不造数", file=sys.stderr)

    allowed_groups = {name.strip() for name in str(args.pm_groups).split(",") if name.strip()}
    report = run(
        rows,
        mapping,
        fractions,
        args.embargo_days,
        args.label_horizon,
        normalize=args.pm_normalize,
        allowed_groups=allowed_groups or None,
    )
    if args.pm_db and args.pm_research_asof:
        report["pit_relaxed"] = True
        report["pit_note"] = "离线研究：as_of=now 拉取后按 source_ts<=t0 截断，禁止用于 live"
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[exp] rows={len(rows)} pm_rows={report['pm_rows_with_features']} → {out}")
    for key, item in report["base_reproduction"].items():
        print(f"  base {key}: observed={item['observed']} target={item['target']}")
    for name, item in report["summary"].items():
        if name == "base":
            continue
        imp = item["delta_improvement"]["mean"]
        cal = item["delta_brier_cal"]["mean"]
        if imp is None or cal is None:
            print(f"  {name:16s} Δimp=n/a Δcal=n/a（窗口/样本不足，见 JSON）")
            continue
        print(
            f"  {name:16s} Δimp={imp:+.6f} Δcal={cal:+.6f} "
            f"better={item['better_windows']}/{len(report['windows'])}"
        )
    for window_name, entry in (report.get("amplitude_eval") or {}).items():
        parts = [f"{key}={value:+.3f}" for key, value in entry.items() if isinstance(value, float)]
        if parts:
            print(f"  [amplitude {window_name}] " + " ".join(parts))
    if not report["trained_groups"]:
        print("  [skip] 所有 PM 分组覆盖为 0，未训练")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
