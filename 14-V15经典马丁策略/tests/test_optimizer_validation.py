"""Walk-forward、CSCV/PBO 与参数高原证据计算测试。"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import optimizer_validation as ov  # noqa: E402


def test_walk_forward_windows_are_ordered_with_purge_and_embargo():
    windows = ov.plan_walk_forward_windows(
        n_bars=1200,
        folds=4,
        warmup_bars=200,
        purge_bars=24,
        embargo_bars=6,
    )

    assert len(windows) == 4
    assert windows[0]["test_start_idx"] >= 200
    for prev, nxt in zip(windows, windows[1:], strict=False):
        assert prev["test_end_idx"] <= nxt["test_start_idx"]
        # purge 区间位于 train_end 与 test_start 之间。
        assert nxt["train_end_idx"] + nxt["purge_bars"] == nxt["test_start_idx"]
        assert prev["embargo_bars"] == 6

    evidence = ov.build_walk_forward_evidence(
        [
            {
                "fold_id": w["fold_id"],
                "candidate_score": 1.2,
                "champion_score": 1.0,
                "candidate_trades": 8,
                "champion_trades": 8,
            }
            for w in windows
        ],
        purge_bars=24,
        embargo_bars=6,
        min_folds=3,
    )
    assert evidence["passed"] is True
    assert evidence["folds"] == 4
    assert evidence["purge_bars"] == 24
    assert evidence["embargo_bars"] == 6
    assert evidence["positive_fold_ratio"] == 1.0


def test_walk_forward_fails_when_folds_or_consistency_insufficient():
    evidence = ov.build_walk_forward_evidence(
        [
            {"fold_id": 0, "candidate_score": 1.0, "champion_score": 0.8},
            {"fold_id": 1, "candidate_score": -0.2, "champion_score": 0.1},
        ],
        purge_bars=24,
        embargo_bars=6,
        min_folds=3,
    )
    assert evidence["passed"] is False
    assert "FOLDS_INSUFFICIENT" in evidence["reason_codes"]
    assert "WF_INCONSISTENT" in evidence["reason_codes"]


def test_cscv_pbo_signal_vs_noise_directional():
    blocks = 8
    configs = 8

    signal = []
    for _b in range(blocks):
        row = [0.01 * (j + 1) for j in range(configs)]
        signal.append(row)
    signal_result = ov.compute_cscv_pbo(signal, seed=7)
    assert signal_result["pbo"] < 0.1
    assert signal_result["combinations"] == 70

    rng_rows = []
    import random

    rng = random.Random(11)
    for _b in range(blocks):
        rng_rows.append([rng.gauss(0.0, 1.0) for _j in range(20)])
    noise_result = ov.compute_cscv_pbo(rng_rows, seed=7)
    assert 0.15 < noise_result["pbo"] < 0.8


def test_cscv_marks_sparse_or_zero_active_blocks_as_missing_pbo():
    matrix = [[0.0, 0.0] for _ in range(8)]
    result = ov.compute_cscv_pbo(matrix)
    assert result["pbo"] is None
    assert result["raw_pbo"] is not None
    assert result["active_blocks"] == 0
    assert "CSCV_ACTIVE_BLOCKS_INSUFFICIENT" in result["reason_codes"]


def test_performance_matrix_aggregates_observations_into_time_blocks():
    edges = [0, 1000, 2000, 3000]
    observations = {
        "candidate": [
            {"ts": 100, "return_pct": 1.0},
            {"ts": 200, "return_pct": 2.0},
            {"ts": 1500, "return_pct": -1.0},
        ],
        "champion": [
            {"ts": 120, "return_pct": 0.5},
            {"ts": 1600, "return_pct": 0.2},
        ],
    }
    matrix, labels = ov.build_performance_matrix(observations, edges)
    assert labels == ["candidate", "champion"]
    assert matrix[0] == [3.0, 0.5]
    assert matrix[1] == [-1.0, 0.2]
    assert matrix[2] == [0.0, 0.0]


def test_parameter_plateau_detects_cliff_and_stable_neighborhood():
    center = {"name": "candidate", "score": 3.0, "params": {"x": 1.1}}
    stable_neighbors = [
        {"name": f"n{i}", "score": 2.8 + i * 0.03, "params": {"x": 1.0 + i * 0.02}}
        for i in range(6)
    ]
    stable = ov.build_plateau_evidence(
        center=center,
        neighbors=stable_neighbors,
        min_neighbor_positive_ratio=0.7,
        tolerance_ratio=0.25,
    )
    assert stable["passed"] is True
    assert stable["neighbor_count"] == 6
    assert stable["neighbor_positive_ratio"] >= 0.7

    cliff_neighbors = [
        {"name": "bad1", "score": -2.0},
        {"name": "bad2", "score": -1.5},
        {"name": "ok", "score": 2.9},
        {"name": "ok2", "score": 3.1},
    ]
    cliff = ov.build_plateau_evidence(
        center=center,
        neighbors=cliff_neighbors,
        min_neighbor_positive_ratio=0.7,
        tolerance_ratio=0.25,
    )
    assert cliff["passed"] is False
    assert "PLATEAU_RATIO_LOW" in cliff["reason_codes"]
