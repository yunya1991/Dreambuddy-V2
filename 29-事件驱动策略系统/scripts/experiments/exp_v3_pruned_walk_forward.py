#!/usr/bin/env python3
"""v3 联合实验：按 SHAP 删 6 个零贡献列 + 保留 7 维跨资产，跑 walk-forward。

来源
    SHAP 实验（ml_data/experiments/shap_selection.json）建议删除：
    mv_funding_z / mv_oi_change / mv_long_short / mv_trend_regime /
    mv_event_decay / ev_x_corr。

设计
    * 数据：回填后的 ml_data/event_samples_365d_ev_micro_xasset.jsonl（7 维跨资产已非零）；
    * 对比：40 维全量 vs 34 维精简（删 6 列），同一批行、同一窗口、同一超参；
    * 窗口：沿用 exp_walk_forward 的 4 个扩张窗口 + embargo 5 天；
    * 实现：通过临时替换 m1_model.FEATURE_NAMES 控制列集合，不改生产代码；
    * 输出：ml_data/experiments/v3_pruned_walk_forward.json，不写模型、不联网。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根加入 sys.path 才能导入 event_driven
import argparse
import copy
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven import m1_model  # noqa: E402
from event_driven.m1_model import FEATURE_NAMES, event_level_split, train_m1  # noqa: E402
from scripts.eval_cross_asset_features import load_rows  # noqa: E402
from scripts.experiments.exp_walk_forward import (  # noqa: E402
    METRIC_KEYS,
    _event_ids_by_time,
    _metrics,
    _summary,
    _window_rows,
)

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_xasset.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "v3_pruned_walk_forward.json"
DEFAULT_FRACTIONS = (0.55, 0.70, 0.85, 1.00)
DROP_FEATURES = (
    "mv_funding_z",
    "mv_oi_change",
    "mv_long_short",
    "mv_trend_regime",
    "mv_event_decay",
    "ev_x_corr",
)


def _with_feature_names(names: tuple[str, ...]):
    """临时设置模块级 FEATURE_NAMES（上下文式恢复由调用方负责）。"""

    class _Ctx:
        def __enter__(self):
            self._old = m1_model.FEATURE_NAMES
            m1_model.FEATURE_NAMES = names
            return names

        def __exit__(self, *exc):
            m1_model.FEATURE_NAMES = self._old
            return False

    return _Ctx()


def run(rows: list[dict], fractions: list[float], embargo_days: int, label_horizon: str) -> dict:
    full_names = tuple(FEATURE_NAMES)
    pruned_names = tuple(name for name in full_names if name not in DROP_FEATURES)
    event_ids = _event_ids_by_time(rows)
    total_events = len(event_ids)
    event_ts: dict[str, object] = {}
    for row in rows:
        event_id = str(row.get("event_id") or "")
        moment = m1_model._parse_ts(row.get("ts"))
        if event_id and moment is not None:
            current = event_ts.get(event_id)
            if current is None or moment < current:
                event_ts[event_id] = moment

    windows: list[dict] = []
    full_series: dict[str, list] = {key: [] for key in METRIC_KEYS}
    pruned_series: dict[str, list] = {key: [] for key in METRIC_KEYS}
    delta_improvement: list[float] = []
    delta_brier_cal: list[float] = []

    for index, fraction in enumerate(fractions, start=1):
        cutoff_idx = min(total_events, max(1, int(round(total_events * fraction))))
        cutoff_ts = event_ts[event_ids[cutoff_idx - 1]]
        window = _window_rows(rows, cutoff_ts)

        with _with_feature_names(full_names):
            full_result = train_m1(
                copy.deepcopy(window),
                model_dir=None,
                embargo_days=embargo_days,
                label_horizon=label_horizon,
            )
        with _with_feature_names(pruned_names):
            pruned_result = train_m1(
                copy.deepcopy(window),
                model_dir=None,
                embargo_days=embargo_days,
                label_horizon=label_horizon,
            )

        full_metrics = _metrics(full_result)
        pruned_metrics = _metrics(pruned_result)
        split_info = event_level_split(window, embargo_days=embargo_days)
        split_meta = {
            "n_train": len(split_info.get("train") or []),
            "n_valid": len(split_info.get("valid") or []),
            "n_test": len(split_info.get("test") or []),
        }

        for key in METRIC_KEYS:
            value = full_metrics.get(key)
            full_series[key].append(float(value) if isinstance(value, (int, float)) else None)
            value = pruned_metrics.get(key)
            pruned_series[key].append(float(value) if isinstance(value, (int, float)) else None)

        delta_imp = None
        if isinstance(full_metrics.get("improvement"), (int, float)) and isinstance(
            pruned_metrics.get("improvement"), (int, float)
        ):
            delta_imp = round(
                float(pruned_metrics["improvement"]) - float(full_metrics["improvement"]), 6
            )
            delta_improvement.append(delta_imp)
        delta_cal = None
        if isinstance(full_metrics.get("brier_m1_cal"), (int, float)) and isinstance(
            pruned_metrics.get("brier_m1_cal"), (int, float)
        ):
            delta_cal = round(
                float(full_metrics["brier_m1_cal"]) - float(pruned_metrics["brier_m1_cal"]), 6
            )
            delta_brier_cal.append(delta_cal)

        windows.append(
            {
                "window": index,
                "fraction": round(float(fraction), 4),
                "cutoff_ts": cutoff_ts.isoformat(),
                "split": split_meta,
                "full": full_metrics,
                "pruned": pruned_metrics,
                "delta_improvement": delta_imp,
                "delta_brier_cal": delta_cal,
            }
        )

    return {
        "dataset": "xasset",
        "label_horizon": label_horizon,
        "embargo_days": embargo_days,
        "full_features": list(full_names),
        "pruned_features": list(pruned_names),
        "dropped_features": list(DROP_FEATURES),
        "windows": windows,
        "summary": {
            "full": {key: _summary(values) for key, values in full_series.items()},
            "pruned": {key: _summary(values) for key, values in pruned_series.items()},
            "delta_improvement": _summary(delta_improvement),
            "delta_brier_cal": _summary(delta_brier_cal),
        },
        "verdict": {
            "pruned_better_windows": sum(1 for value in delta_improvement if value > 0),
            "windows": len(windows),
            "pruned_shadow_allowed": sum(
                1 for row in windows if row["pruned"].get("shadow_allowed")
            ),
            "full_shadow_allowed": sum(1 for row in windows if row["full"].get("shadow_allowed")),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="v3 精简列 walk-forward")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--embargo-days", type=int, default=5)
    parser.add_argument("--fractions", default=",".join(str(v) for v in DEFAULT_FRACTIONS))
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print("[ERROR] 样本为空", file=sys.stderr)
        return 2
    rows.sort(key=lambda row: str(row.get("ts") or ""))
    fractions = [float(value) for value in args.fractions.split(",") if value.strip()]

    payload = run(rows, fractions, args.embargo_days, args.label_horizon)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload["summary"], ensure_ascii=False, indent=2))
    print(json.dumps(payload["verdict"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
