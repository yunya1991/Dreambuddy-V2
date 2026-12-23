"""29 域对拍：切分协议差异 + 指标口径一致性（只读）。

归属（SPEC §18 / C25–C26）：
- 本脚本是 **64 的对拍工具**，不是 64 的运行时依赖；
- 29 源码与样本路径一律参数化，默认值只为便利；
- AST 抽取是**过渡手段**，终态由 P1 任务 T4b 让 29 反向依赖通用实现。

对拍分两件事，不许混：
1) 指标口径：同一批 prob/label 分别喂 29 与 64 两套实现，差异必须 ≤1e-6；
2) 切分协议：29 是 70/15/15 holdout，64 是 walk-forward，索引**不必**相同，
   只校验各自的隔离带成立，差异归因为协议不同而非缺陷。
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from importlib import util as import_util
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

BASE = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE.parent
DEFAULT_SOURCE = REPO_ROOT / "29-事件驱动策略系统" / "event_driven" / "m1_model.py"
DEFAULT_SAMPLES = REPO_ROOT / "29-事件驱动策略系统" / "ml_data" / "event_samples_365d_excess.jsonl"
DEFAULT_OUT = BASE / "docs" / "reports" / "parity_29_report.json"

REF_FUNCTIONS = (
    "_parse_ts",
    "_event_times",
    "event_level_split",
    "_brier",
    "_balanced_accuracy",
)
PROBABILITY_SOURCE = "probe:sigmoid(stat.zscore)"
TOLERANCE = 1e-6
METRIC_THRESHOLD = 0.5
TRAIN_RATIO = 0.70


def _load_local(module_name: str, relpath: str):
    path = BASE / relpath
    if not path.is_file():
        raise FileNotFoundError(f"模块不存在: {path}")
    spec = import_util.spec_from_file_location(module_name, path)
    module = import_util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _load_reference(source_path: Path) -> dict:
    source_path = Path(source_path)
    if not source_path.is_file():
        raise FileNotFoundError(f"29 源码不存在: {source_path}")
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    picked = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in REF_FUNCTIONS
    ]
    absent = set(REF_FUNCTIONS) - {node.name for node in picked}
    if absent:
        raise RuntimeError(f"29 源码缺少函数，无法对拍: {sorted(absent)}")
    # 函数默认参数可能引用模块级常量（如 EMBARGO_DAYS），只搬运纯常量赋值
    constants = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and all(isinstance(target, ast.Name) for target in node.targets)
    ]
    namespace: dict[str, Any] = {
        "datetime": datetime,
        "timezone": timezone,
        "timedelta": timedelta,
        "Mapping": Mapping,
        "Iterable": Iterable,
        "Any": Any,
        "Sequence": Sequence,
    }
    module = ast.Module(body=[*constants, *picked], type_ignores=[])
    exec(compile(module, str(source_path), "exec"), namespace)
    return namespace


def load_samples(path: Path) -> list[dict]:
    rows = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def probe_probabilities(rows: Iterable[Mapping[str, Any]]) -> list[float]:
    """确定性探针概率：sigmoid(stat.zscore)。

    只为比较两套指标实现，**不代表模型质量**；负向缺失时退化为 0.5。
    """
    probabilities = []
    for row in rows:
        zscore = 0.0
        stat = row.get("stat")
        if isinstance(stat, Mapping):
            value = stat.get("zscore")
            if isinstance(value, (int, float)):
                zscore = float(value)
        zscore = max(-60.0, min(60.0, zscore))
        probabilities.append(1.0 / (1.0 + math.exp(-zscore)))
    return probabilities


def label_of(row: Mapping[str, Any]) -> int:
    value = row.get("forward_return_excess")
    try:
        return 1 if float(value) > 0 else 0
    except (TypeError, ValueError):
        return 0


def _metric_block(reference: dict, metrics_mod, rows: Sequence[Mapping[str, Any]]) -> dict:
    probabilities = probe_probabilities(rows)
    labels = [label_of(row) for row in rows]
    brier_29 = reference["_brier"](probabilities, labels)
    brier_64 = metrics_mod.brier(probabilities, labels)
    balanced_29 = reference["_balanced_accuracy"](probabilities, labels, METRIC_THRESHOLD)
    balanced_64 = metrics_mod.balanced_accuracy(probabilities, labels, METRIC_THRESHOLD)
    return {
        "n": len(rows),
        "brier_29": brier_29,
        "brier_64": brier_64,
        "brier_diff": abs(brier_29 - brier_64),
        "balanced_accuracy_29": balanced_29,
        "balanced_accuracy_64": balanced_64,
        "balanced_accuracy_diff": abs(balanced_29 - balanced_64),
    }


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def run_parity(
    rows: Sequence[Mapping[str, Any]],
    *,
    embargo_days: int = 5,
    n_windows: int = 3,
    source_path: Path | str = DEFAULT_SOURCE,
    sample_path: Path | str | None = None,
    tolerance: float = TOLERANCE,
) -> dict:
    if not rows:
        raise ValueError("样本为空，无法对拍")

    reference = _load_reference(Path(source_path))
    split_mod = _load_local("db64_split", "pipeline/split.py")
    metrics_mod = _load_local("db64_metrics", "pipeline/metrics.py")

    split_29 = reference["event_level_split"](rows, embargo_days=embargo_days)
    metric_parity = {
        name: _metric_block(reference, metrics_mod, split_29[name])
        for name in ("train", "valid", "test")
    }
    max_diff = max(
        max(block["brier_diff"], block["balanced_accuracy_diff"])
        for block in metric_parity.values()
    )

    times_map = reference["_event_times"](rows)
    ordered = sorted(times_map.items(), key=lambda item: (item[1], item[0]))
    times = [moment for _, moment in ordered]
    min_train = max(1, int(len(times) * TRAIN_RATIO))
    folds = split_mod.make_folds(
        times,
        protocol="event_purged",
        n_windows=n_windows,
        embargo=embargo_days,
        embargo_unit="days",
        min_train_size=min_train,
    )
    fold_report = [
        {
            "index": fold.index,
            "n_train": fold.train_size,
            "n_test": fold.test_size,
            "train_end_time": _iso(fold.train_end_time),
            "test_start_time": _iso(fold.test_start_time),
            "gap_days": (fold.test_start_time - fold.train_end_time).days,
        }
        for fold in folds
    ]

    leak_tolerance = timedelta(days=embargo_days)
    leakage: dict[str, bool] = {}
    for left_key, right_key, flag in (
        ("train_last_ts", "valid_first_ts", "29_train_valid_gap"),
        ("valid_last_ts", "test_first_ts", "29_valid_test_gap"),
    ):
        left, right = split_29.get(left_key), split_29.get(right_key)
        if left is not None and right is not None:
            leakage[flag] = (right - left) >= leak_tolerance
    leakage["64_fold_gap"] = all(item["gap_days"] >= embargo_days for item in fold_report)

    aligned = max_diff <= tolerance and all(leakage.values())
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sample_path": str(sample_path) if sample_path else "inline",
        "sample_count": len(rows),
        "n_events": len(times_map),
        "embargo_days": embargo_days,
        "n_windows": n_windows,
        "probability_source": PROBABILITY_SOURCE,
        "metric_parity": metric_parity,
        "metric_max_abs_diff": max_diff,
        "tolerance": tolerance,
        "split_29": {
            "n_train": len(split_29["train"]),
            "n_valid": len(split_29["valid"]),
            "n_test": len(split_29["test"]),
            "train_last_ts": _iso(split_29.get("train_last_ts")),
            "valid_first_ts": _iso(split_29.get("valid_first_ts")),
            "valid_last_ts": _iso(split_29.get("valid_last_ts")),
            "test_first_ts": _iso(split_29.get("test_first_ts")),
        },
        "split_64_folds": fold_report,
        "leakage": leakage,
        "protocol_note": (
            "29=70/15/15 holdout，64=walk-forward；索引不对齐属预期，" "只校验隔离带与指标口径"
        ),
        "conclusion": "aligned" if aligned else "mismatch",
        "root_cause": (
            None if aligned else "指标差异超限或隔离带失效，见 metric_parity / leakage 明细"
        ),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 域切分/指标对拍（只读）")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--embargo-days", type=int, default=5)
    parser.add_argument("--n-windows", type=int, default=3)
    args = parser.parse_args(argv)

    rows = load_samples(Path(args.samples))
    report = run_parity(
        rows,
        embargo_days=args.embargo_days,
        n_windows=args.n_windows,
        source_path=Path(args.source),
        sample_path=args.samples,
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[parity] samples={report['sample_count']} "
        f"max_diff={report['metric_max_abs_diff']:.3e} "
        f"conclusion={report['conclusion']} → {out_path}"
    )
    return 0 if report["conclusion"] == "aligned" else 1


if __name__ == "__main__":
    raise SystemExit(main())
