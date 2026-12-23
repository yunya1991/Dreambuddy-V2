"""T4 RED — 29 域对拍与 adapter 契约测试（先红后绿）。

对拍分两件事，不许混为一谈：
1) 指标口径：同一批 prob/label 喂 29 与 64 两套实现，差异必须 ≤1e-6；
2) 切分协议：29 是 70/15/15 holdout，64 是 walk-forward，**索引不必相同**，
   只校验各自隔离带成立，差异归因为协议不同。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

EMBARGO_DAYS = 5


def _rows(n: int = 90, spacing_days: int = 1) -> list[dict]:
    start = datetime(2020, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(n):
        moment = start + timedelta(days=index * spacing_days)
        rows.append(
            {
                "event_id": f"e{index:04d}",
                "ts": moment.isoformat(),
                "forward_return_excess": 0.01 if index % 2 == 0 else -0.01,
                "stat": {"zscore": float((index % 7) - 3)},
            }
        )
    return rows


# ---------------------------------------------------------------- 对拍报告


def test_report_has_required_sections(parity_mod):
    report = parity_mod.run_parity(_rows(), embargo_days=EMBARGO_DAYS, n_windows=3)
    for key in (
        "sample_count",
        "probability_source",
        "metric_parity",
        "metric_max_abs_diff",
        "split_29",
        "split_64_folds",
        "leakage",
        "conclusion",
    ):
        assert key in report, f"报告缺字段: {key}"


def test_metric_parity_within_tolerance(parity_mod):
    report = parity_mod.run_parity(_rows(), embargo_days=EMBARGO_DAYS, n_windows=3)
    assert report["metric_max_abs_diff"] <= 1e-6
    assert report["conclusion"] == "aligned"


def test_metric_parity_covers_three_subsets(parity_mod):
    report = parity_mod.run_parity(_rows(), embargo_days=EMBARGO_DAYS, n_windows=3)
    assert set(report["metric_parity"]) >= {"train", "valid", "test"}


def test_leakage_flags_all_true(parity_mod):
    report = parity_mod.run_parity(_rows(), embargo_days=EMBARGO_DAYS, n_windows=3)
    assert report["leakage"], "必须有隔离带校验结果"
    assert all(report["leakage"].values()), f"存在隔离带失效: {report['leakage']}"


def test_report_is_json_serializable(parity_mod):
    report = parity_mod.run_parity(_rows(), embargo_days=EMBARGO_DAYS, n_windows=3)
    json.dumps(report, ensure_ascii=False)


# ---------------------------------------------------------------- 切分


def test_split_29_is_three_way(parity_mod):
    report = parity_mod.run_parity(_rows(), embargo_days=EMBARGO_DAYS, n_windows=3)
    split = report["split_29"]
    assert split["n_train"] > 0 and split["n_valid"] > 0 and split["n_test"] > 0


def test_split_64_folds_respect_embargo(parity_mod):
    report = parity_mod.run_parity(_rows(), embargo_days=EMBARGO_DAYS, n_windows=3)
    folds = report["split_64_folds"]
    assert len(folds) == 3
    for fold in folds:
        assert fold["gap_days"] >= EMBARGO_DAYS, f"fold 隔离带不足: {fold}"
        assert fold["n_train"] > 0 and fold["n_test"] > 0


def test_probe_probabilities_in_unit_interval(parity_mod):
    probs = parity_mod.probe_probabilities(_rows(10))
    assert len(probs) == 10
    assert all(0.0 <= p <= 1.0 for p in probs)
    assert parity_mod.PROBABILITY_SOURCE.startswith("probe:")


# ---------------------------------------------------------------- adapter 契约


def test_adapter_requires_context_declaration(adapter_mod):
    class Incomplete:
        domain = "29"
        adapter_id = "adapter.29.event"

        def prepare(self, spec):
            return spec

        def train(self, spec, dataset):
            return {}

        def predict(self, artifact, rows):
            return []

        def evaluate(self, predictions, labels):
            return {}

    with pytest.raises(ValueError):
        adapter_mod.validate_adapter(Incomplete())


def test_complete_adapter_passes(adapter_mod):
    class Complete:
        domain = "29"
        adapter_id = "adapter.29.event"
        requires_context = ("regime",)

        def prepare(self, spec):
            return spec

        def train(self, spec, dataset):
            return {"artifact_uri": "x", "artifact_format": "lgbm_txt"}

        def predict(self, artifact, rows):
            return [0.5 for _ in rows]

        def evaluate(self, predictions, labels):
            return {"primary": "brier", "primary_value": 0.0}

    adapter_mod.validate_adapter(Complete())


def test_requires_context_must_be_strings(adapter_mod):
    class BadContext:
        domain = "23"
        adapter_id = "adapter.23.evolution"
        requires_context = (1, 2)

        def prepare(self, spec):
            return spec

        def train(self, spec, dataset):
            return {}

        def predict(self, artifact, rows):
            return []

        def evaluate(self, predictions, labels):
            return {}

    try:
        adapter_mod.validate_adapter(BadContext())
    except ValueError:
        return
    raise AssertionError("requires_context 含非字符串必须被拒")
