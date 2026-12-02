#!/usr/bin/env python3
"""离线消融：positioning（G-06 crowd + funding/OI/多空比/ETF）对 M1 的增量与共线性。

用法：
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_positioning_ablation.py

约定：
    * 只读 19 DAL ``mm_metrics``（``mode=ro``），不写生产库、不写模型产物；
    * positioning 统一走 ``event_driven.event_positioning`` 的合成口径：
        - ``crowd`` 由 ``build_positioning`` 按固定权重合成（缺失分量 0.5 中性）；
        - funding / 多空比 / ETF 份额作为独立列；OI 另算 30 期变化；
        - 缺失列按 0（FAIL-OPEN，不造数），并统计各列覆盖率；
    * ``event_positioning`` 默认 loader 的官方源（okx_derivatives / long_short_ratio）
      在样本窗口（2024-11~2025-11）无数据，故 crowd 另用可注入 loader 走 19 DAL
      长历史代理（funding_rate / long_short_ratio_top / etf_flow / open_interest）；
    * 消融与 ``train_m1`` 同一时间切分（70/15/15 + embargo 5d）与同一超参；
    * 仅输出 ``ml_data/experiments/positioning_ablation.json``。
"""

from __future__ import annotations

# ruff: noqa: E402 — 先把 29 根目录加入 sys.path 才能导入 event_driven
import argparse
import bisect
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven import event_positioning as ep  # noqa: E402
from event_driven import m1_model as m1  # noqa: E402
from event_driven.micro_features import MICRO_FEATURE_NAMES  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "positioning_ablation.json"
DB_PATH = BASE_DIR.parent / "19-数据访问层" / "data" / "dreambuddy_core.db"

POS_NAMES: tuple[str, ...] = (
    "pos_crowd",
    "pos_funding",
    "pos_oi_change",
    "pos_long_short",
    "pos_etf_share",
)

# 长历史代理源（覆盖样本窗口）；event_positioning 官方源在窗口内无数据。
_SERIES_SOURCES: dict[str, tuple[str, str]] = {
    "funding": ("funding_rate", "funding_rate_pct"),
    "long_short": ("long_short_ratio", "long_short_ratio_top"),
    "oi": ("open_interest", "open_interest_value_binance"),
    "etf_share": ("etf_flow", "total_flow"),
}

HIGH_CORR = 0.80
DUP_CORR = 0.95
OI_CHANGE_LOOKBACK = 30
ETF_ROLLING_WINDOW = 20


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


class CachedSeries:
    """19 DAL 只读序列（一次加载，按 as_of 二分截断）。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.available = db_path.is_file()
        self.data: dict[str, tuple[list[float], list[float]]] = {}
        if self.available:
            for name, (sub_category, metric_name) in _SERIES_SOURCES.items():
                self.data[name] = self._read(sub_category, metric_name)

    def _read(self, sub_category: str, metric_name: str) -> tuple[list[float], list[float]]:
        import sqlite3  # noqa: PLC0415 — 只读路径

        try:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
            try:
                rows = conn.execute(
                    "select timestamp, metric_value from mm_metrics "
                    "where sub_category=? and metric_name=? and metric_value is not null "
                    "order by timestamp",
                    (sub_category, metric_name),
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            return ([], [])
        times: list[float] = []
        values: list[float] = []
        for stamp, value in rows:
            try:
                times.append(float(stamp))
                values.append(float(value))
            except (TypeError, ValueError):
                times.pop()
        return (times, values)

    def tail(self, name: str, cutoff: float, lookback: int = 0) -> list[float]:
        times, values = self.data.get(name, ([], []))
        end = bisect.bisect_right(times, cutoff)
        if end <= 0:
            return []
        window = values[:end]
        return window[-lookback:] if lookback > 0 else window

    def summary(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for name, (times, values) in self.data.items():
            span = {}
            if times:
                span = {
                    "first": datetime.fromtimestamp(times[0], timezone.utc).isoformat(),
                    "last": datetime.fromtimestamp(times[-1], timezone.utc).isoformat(),
                }
            out[name] = {"rows": len(values), **span}
        return out


class CachedPositioningLoader:
    """可注入 loader：与 event_positioning 的 (bucket, as_of) 接口一致。"""

    def __init__(self, series: CachedSeries) -> None:
        self.series = series

    def __call__(self, bucket: str, as_of: datetime) -> Mapping[str, Any] | None:
        if str(bucket) not in ep.CRYPTO_BUCKETS:
            return None
        cutoff = as_of.timestamp()
        components: dict[str, float | None] = {}

        funding = self.series.tail("funding", cutoff)
        if len(funding) >= ep.MIN_OBS:
            window = funding[-90:]
            components["funding"] = ep.percentile_rank(window, window[-1])
        else:
            components["funding"] = None

        long_short = self.series.tail("long_short", cutoff)
        if len(long_short) >= ep.MIN_OBS:
            window = long_short[-90:]
            components["long_short"] = ep.percentile_rank(window, window[-1])
        else:
            components["long_short"] = None

        etf = self.series.tail("etf_share", cutoff, 400)
        rolling = _rolling_sum(etf, ETF_ROLLING_WINDOW)
        components["etf_share"] = ep.percentile_rank(rolling, rolling[-1]) if rolling else None
        components["cot"] = None  # 19 DAL 暂无 COT
        if all(value is None for value in components.values()):
            return None
        return components


def _rolling_sum(values: Sequence[float], window: int) -> list[float]:
    if len(values) < window:
        return []
    total = sum(values[:window])
    sums = [total]
    for index in range(window, len(values)):
        total += values[index] - values[index - window]
        sums.append(total)
    return sums


def _oi_change(series: CachedSeries, cutoff: float) -> float | None:
    window = series.tail("oi", cutoff, OI_CHANGE_LOOKBACK + 1)
    if len(window) < OI_CHANGE_LOOKBACK + 1 or window[0] <= 0:
        return None
    value = (window[-1] - window[0]) / window[0]
    return max(-1.0, min(1.0, value))


def compute_positioning(
    rows: list[dict], series: CachedSeries, loader: CachedPositioningLoader
) -> dict:
    """为每行计算 positioning 列；返回覆盖率统计。"""
    counts = dict.fromkeys(POS_NAMES, 0)
    official = {"funding": 0, "long_short": 0, "etf_share": 0, "cot": 0}
    by_bucket: dict[str, dict[str, int]] = {}

    for row in rows:
        bucket = str(row.get("asset_class") or "")
        t0 = _parse_ts(row.get("ts"))
        values = dict.fromkeys(POS_NAMES, 0.0)
        available = False

        if bucket in ep.CRYPTO_BUCKETS and t0 is not None:
            result = ep.load_positioning(bucket, as_of=t0, loader=loader)
            components = result.get("components") or {}
            values["pos_crowd"] = float(result.get("crowd") or ep.CROWD_NEUTRAL)
            available = bool(result.get("available"))
            for key, column in (
                ("funding", "pos_funding"),
                ("long_short", "pos_long_short"),
                ("etf_share", "pos_etf_share"),
            ):
                component = components.get(key)
                if component is not None:
                    values[column] = float(component)
            oi_change = _oi_change(series, t0.timestamp())
            if oi_change is not None:
                values["pos_oi_change"] = float(oi_change)

            # 官方默认 loader（不加注入）的覆盖情况
            official_result = ep.load_positioning(bucket, as_of=t0)
            for key in official:
                if (official_result.get("components") or {}).get(key) is not None:
                    official[key] += 1
        else:
            # 非加密桶：crowd 保持合成口径的中性 0.5；其余列缺失记 0
            values["pos_crowd"] = ep.CROWD_NEUTRAL

        row["_pos"] = values
        for name in POS_NAMES:
            if name == "pos_crowd" and available:
                counts[name] += 1
            elif name != "pos_crowd" and abs(values[name]) > 1e-12:
                counts[name] += 1

        bucket_stats = by_bucket.setdefault(bucket, {"rows": 0, **dict.fromkeys(POS_NAMES, 0)})
        bucket_stats["rows"] += 1
        for name in POS_NAMES:
            if name == "pos_crowd" and available:
                bucket_stats[name] += 1
            elif name != "pos_crowd" and abs(values[name]) > 1e-12:
                bucket_stats[name] += 1

    total = len(rows) or 1
    return {
        "rows": len(rows),
        "crypto_rows": sum(1 for row in rows if row.get("asset_class") in ep.CRYPTO_BUCKETS),
        "component_coverage": counts,
        "component_ratio": {name: round(count / total, 4) for name, count in counts.items()},
        "official_default_components": official,
        "by_bucket": by_bucket,
        "missing_policy": "独立列缺失记 0；crowd 缺失按 build_positioning 的中性 0.5",
    }


def _feature_matrix(rows: Sequence[Mapping[str, Any]], vocab: Mapping, extra: Sequence[str]):
    """基线特征 + positioning 列（列顺序固定）。"""
    base = m1.build_feature_rows(rows, vocab)
    names = list(m1.FEATURE_NAMES) + list(extra)
    matrix = []
    for row, feature in zip(rows, base, strict=False):
        pos = row.get("_pos") if isinstance(row.get("_pos"), Mapping) else {}
        matrix.append(
            [feature[name] for name in m1.FEATURE_NAMES] + [float(pos.get(n, 0.0)) for n in extra]
        )
    return names, matrix


def run_variant(
    rows: Sequence[Mapping[str, Any]], extra: Sequence[str], label_horizon: str = "24h"
) -> dict:
    """镜像 m1_model.train_m1 的训练/校准/门禁口径（不落盘）。"""
    label_keys = m1._LABEL_KEYS.get(label_horizon, m1._LABEL_KEYS[m1.LABEL_HORIZON])
    kept = [
        row
        for row in rows
        if isinstance(row, Mapping) and any(row.get(key) is not None for key in label_keys)
    ]
    valid, reason = m1.validate_samples(kept)
    if not valid:
        return {"trained": False, "reason": reason}
    times = m1._event_times(kept)
    if len(times) < m1.MIN_EVENTS:
        return {"trained": False, "reason": f"insufficient_events:{len(times)}"}
    split = m1.event_level_split(kept, embargo_days=m1.EMBARGO_DAYS)
    if not split["train"] or not split["valid"] or not split["test"]:
        return {"trained": False, "reason": "insufficient_split_after_embargo"}

    try:
        import lightgbm as lgb  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415
        from sklearn.isotonic import IsotonicRegression  # noqa: PLC0415
    except ImportError:
        return {"trained": False, "reason": "lightgbm_or_sklearn_unavailable"}

    vocab = m1._vocab_from(kept)
    names, train_rows = _feature_matrix(split["train"], vocab, extra)
    _, valid_rows = _feature_matrix(split["valid"], vocab, extra)
    _, test_rows = _feature_matrix(split["test"], vocab, extra)
    x_train = np.asarray(train_rows, dtype=float)
    x_valid = np.asarray(valid_rows, dtype=float)
    x_test = np.asarray(test_rows, dtype=float)
    y_train = np.asarray(m1._labels(split["train"], label_horizon), dtype=int)
    y_valid = np.asarray(m1._labels(split["valid"], label_horizon), dtype=int)
    y_test = np.asarray(m1._labels(split["test"], label_horizon), dtype=int)

    categorical_index = [names.index(name) for name in m1.CATEGORICAL_FEATURES]
    weights, class_weight = m1._balanced_weights(y_train)
    params = {
        "objective": "binary",
        "learning_rate": 0.1,
        "num_leaves": 7,
        "min_data_in_leaf": 10,
        "feature_fraction": 0.9,
        "verbose": -1,
        "seed": 42,
        "num_threads": 2,
    }
    booster = lgb.train(
        params,
        lgb.Dataset(
            x_train,
            label=y_train,
            weight=np.asarray(weights, dtype=float),
            categorical_feature=categorical_index,
        ),
        num_boost_round=30,
    )

    raw_valid = list(booster.predict(x_valid))
    raw_test = list(booster.predict(x_test))
    calibrator = IsotonicRegression(out_of_bounds="clip")
    calibrator.fit(raw_valid, y_valid)
    calibrated_valid = [float(max(0.0, min(1.0, v))) for v in calibrator.predict(raw_valid)]
    calibrated = [float(max(0.0, min(1.0, v))) for v in calibrator.predict(raw_test)]
    threshold = m1._best_threshold(calibrated_valid, y_valid)

    m0 = [(m1._to_float(row.get("matrix_score")) + 1.0) / 2.0 for row in split["test"]]
    brier_m0 = m1._brier(m0, y_test)
    brier_raw = m1._brier(raw_test, y_test)
    brier_cal = m1._brier(calibrated, y_test)
    improvement = float((brier_m0 - brier_cal) / brier_m0 if brier_m0 > 0 else 0.0)
    base_rate = float(sum(int(v) for v in y_test) / len(y_test))
    brier_base = base_rate * (1.0 - base_rate)
    edge_vs_base = float((brier_base - brier_cal) / brier_base if brier_base > 0 else 0.0)
    hit_rate = float(
        sum(
            1
            for probability, label in zip(calibrated, y_test, strict=False)
            if (probability >= threshold) == (label == 1)
        )
        / len(y_test)
    )
    balanced_accuracy = m1._balanced_accuracy(calibrated, y_test, threshold)
    shadow_allowed = bool(
        improvement >= m1.SHADOW_BRIER_GAIN
        and brier_cal < brier_base
        and hit_rate > m1.HIT_RATE_MIN
    )
    return {
        "trained": True,
        "reason": "ok",
        "n_events": len(times),
        "n_samples": len(kept),
        "n_train": len(split["train"]),
        "n_valid": len(split["valid"]),
        "n_test": len(split["test"]),
        "feature_count": len(names),
        "features": names,
        "brier_m0": round(brier_m0, 6),
        "brier_m1_raw": round(brier_raw, 6),
        "brier_m1_cal": round(brier_cal, 6),
        "brier_base": round(brier_base, 6),
        "improvement": round(improvement, 6),
        "edge_vs_base": round(edge_vs_base, 6),
        "hit_rate": round(hit_rate, 6),
        "balanced_accuracy": round(balanced_accuracy, 6),
        "decision_threshold": threshold,
        "shadow_allowed": shadow_allowed,
        "class_weight": class_weight,
    }


def _pearson(a: Sequence[float], b: Sequence[float]) -> float | None:
    import numpy as np  # noqa: PLC0415

    xa = np.asarray(a, dtype=float)
    xb = np.asarray(b, dtype=float)
    if xa.size < 3 or xa.std() < 1e-12 or xb.std() < 1e-12:
        return None
    value = float(np.corrcoef(xa, xb)[0, 1])
    return None if not math.isfinite(value) else value


def _pearson_matrix(columns: Mapping[str, Sequence[float]]) -> dict[str, dict[str, float | None]]:
    names = list(columns)
    return {
        a: {
            b: (None if (r := _pearson(columns[a], columns[b])) is None else round(r, 4))
            for b in names
        }
        for a in names
    }


def _vif(columns: Mapping[str, Sequence[float]]) -> dict[str, float | None]:
    import numpy as np  # noqa: PLC0415

    names = list(columns)
    matrix = np.asarray([columns[name] for name in names], dtype=float).T
    std = matrix.std(axis=0)
    valid = [index for index, value in enumerate(std) if value > 1e-12]
    if len(valid) < 2:
        return dict.fromkeys(names)
    corr = np.corrcoef(matrix[:, valid].T)
    inverse = np.linalg.pinv(corr)
    out: dict[str, float | None] = dict.fromkeys(names, None)
    for position, index in enumerate(valid):
        out[names[index]] = round(float(inverse[position, position]), 4)
    return out


def analyse(rows: list[dict]) -> dict:
    vocab = m1._vocab_from(rows)
    base = m1.build_feature_rows(rows, vocab)
    columns: dict[str, list[float]] = {
        name: [row[name] for row in base] for name in m1.FEATURE_NAMES
    }
    for name in POS_NAMES:
        columns[name] = [float((row.get("_pos") or {}).get(name, 0.0)) for row in rows]

    crypto_index = [i for i, row in enumerate(rows) if row.get("asset_class") in ep.CRYPTO_BUCKETS]
    crypto_columns = {name: [values[i] for i in crypto_index] for name, values in columns.items()}

    full_matrix = _pearson_matrix(columns)
    crypto_matrix = _pearson_matrix(crypto_columns)
    full_vif = _vif(columns)
    crypto_vif = _vif(crypto_columns)
    high_pairs = []
    for pos in POS_NAMES:
        for micro in MICRO_FEATURE_NAMES:
            for scope, matrix in (("crypto", crypto_matrix), ("full", full_matrix)):
                value = matrix.get(pos, {}).get(micro)
                if value is not None and abs(value) > HIGH_CORR:
                    high_pairs.append(
                        {"positioning": pos, "micro": micro, "r": value, "scope": scope}
                    )

    duplicates = sorted(
        {
            pos
            for pos in POS_NAMES
            for micro in MICRO_FEATURE_NAMES
            if (value := crypto_matrix.get(pos, {}).get(micro)) is not None
            and abs(value) >= DUP_CORR
        }
    )

    return {
        "pearson_full": full_matrix,
        "pearson_crypto": crypto_matrix,
        "high_pairs": high_pairs,
        "duplicates_vs_micro": duplicates,
        "vif_full": {name: full_vif[name] for name in POS_NAMES},
        "vif_crypto": {name: crypto_vif[name] for name in POS_NAMES},
    }


def build_conclusion(baseline: dict, plus: dict, dedup: dict, duplicate_cols: list[str]) -> dict:
    if not (baseline.get("trained") and plus.get("trained")):
        return {"verdict": "blocked", "reason": "train_failed"}

    delta_improvement = round(plus["improvement"] - baseline["improvement"], 6)
    delta_edge = round(plus["edge_vs_base"] - baseline["edge_vs_base"], 6)
    delta_hit = round(plus["hit_rate"] - baseline["hit_rate"], 6)
    has_increment = (
        delta_improvement > 0.005 and plus["shadow_allowed"] and not baseline["shadow_allowed"]
    )
    if has_increment:
        verdict = "建议纳入：+positioning 带来 Brier 改善并使 shadow 门禁翻绿"
    elif delta_improvement <= 0.002:
        verdict = "不建议纳入：增量落在噪声带内，且与 mv_* 存在冗余"
    else:
        verdict = "增量有限：Brier 略有改善但未改变 shadow 门禁，建议先剔除重复列后再评估"
    return {
        "delta_improvement": delta_improvement,
        "delta_edge_vs_base": delta_edge,
        "delta_hit_rate": delta_hit,
        "baseline_shadow_allowed": baseline["shadow_allowed"],
        "plus_shadow_allowed": plus["shadow_allowed"],
        "dedup_shadow_allowed": dedup.get("shadow_allowed") if dedup.get("trained") else None,
        "duplicate_columns": duplicate_cols,
        "recommend_drop_duplicates": bool(duplicate_cols),
        "verdict": verdict,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="positioning 特征消融与共线性")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    series = CachedSeries(DB_PATH)
    if not series.available or not any(series.data.get(name, ([], []))[0] for name in series.data):
        payload = {
            "status": "blocked",
            "reason": "19dal_db_missing_or_empty",
            "db_path": str(DB_PATH),
            "db_available": series.available,
            "note": "只读数据源不可用，FAIL-OPEN，不造数",
        }
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 3

    loader = CachedPositioningLoader(series)
    coverage = compute_positioning(rows, series, loader)
    collinearity = analyse(rows)

    baseline = run_variant(rows, (), args.label_horizon)
    plus_all = run_variant(rows, POS_NAMES, args.label_horizon)
    dedup_names = tuple(
        name for name in POS_NAMES if name not in set(collinearity["duplicates_vs_micro"])
    )
    plus_dedup = run_variant(rows, dedup_names, args.label_horizon)

    sanity = m1.train_m1(
        [dict(row) for row in rows], model_dir=None, label_horizon=args.label_horizon
    )
    baseline_reference = (sanity.get("manifest") or {}).get("metrics") or {}

    payload = {
        "status": "ok",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples": str(path),
        "label_horizon": args.label_horizon,
        "db": {
            "path": str(DB_PATH),
            "available": series.available,
            "series": series.summary(),
            "source_note": (
                "event_positioning 默认源 okx_derivatives/long_short_ratio 在样本窗口无数据，"
                "crowd/独立列使用 19 DAL 长历史代理（funding_rate/long_short_ratio_top/"
                "open_interest_value_binance/etf_flow）"
            ),
        },
        "coverage": coverage,
        "collinearity": collinearity,
        "ablation": {
            "baseline": baseline,
            "positioning_all": plus_all,
            "positioning_dedup": plus_dedup,
            "baseline_equals_train_m1": (
                round(baseline.get("improvement", -1), 6)
                == round(float(baseline_reference.get("improvement", -2)), 6)
                and baseline.get("n_test")
                == baseline_reference.get("n_test", baseline.get("n_test"))
            ),
        },
        "conclusion": build_conclusion(
            baseline, plus_all, plus_dedup, collinearity["duplicates_vs_micro"]
        ),
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    b, p, d = baseline, plus_all, plus_dedup
    print(f"[positioning] rows={coverage['rows']} crypto={coverage['crypto_rows']}")
    print(f"  coverage={coverage['component_ratio']}")
    print(
        f"  brier baseline={b.get('brier_m1_cal')} plus={p.get('brier_m1_cal')} "
        f"dedup={d.get('brier_m1_cal')} improvement {b.get('improvement')}->{p.get('improvement')}"
    )
    print(f"  duplicates={collinearity['duplicates_vs_micro']} out={out_path}")
    return 0 if p.get("trained") else 1


if __name__ == "__main__":
    raise SystemExit(main())
