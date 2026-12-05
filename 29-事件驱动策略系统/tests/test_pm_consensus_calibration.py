"""四对象共识校准与交叉验证单测（SPEC-29 PM 共识校准 v0.1）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = BASE_DIR / "scripts"
for _path in (BASE_DIR, SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.pm_consensus_calibration import (  # noqa: E402
    benjamini_hochberg,
    direction_agreement,
    disagreement_buckets,
    pairwise_brier,
    three_way_calibration,
)


def test_three_way_calibration_filters_none_per_signal():
    ys = [1, 0, 1, 0]
    signals = {"a": [0.8, 0.2, None, 0.4], "b": [0.6, 0.4, 0.3, 0.7]}
    out = three_way_calibration(signals, ys, bins=5)
    assert out["a"]["n"] == 3
    assert out["b"]["n"] == 4
    assert out["a"]["brier"] == pytest.approx(
        ((0.8 - 1) ** 2 + (0.2 - 0) ** 2 + (0.4 - 0) ** 2) / 3
    )
    assert out["b"]["brier"] == pytest.approx(
        ((0.6 - 1) ** 2 + (0.4 - 0) ** 2 + (0.3 - 1) ** 2 + (0.7 - 0) ** 2) / 4
    )


def test_pairwise_brier_uses_intersection_only():
    ys = [1, 0, 1]
    signals = {"a": [0.8, None, 0.4], "b": [0.6, 0.4, 0.7]}
    out = pairwise_brier(signals, ys)
    block = out["a|b"]
    assert block["n"] == 2
    assert block["brier_a"] == pytest.approx(((0.8 - 1) ** 2 + (0.4 - 1) ** 2) / 2)
    assert block["brier_b"] == pytest.approx(((0.6 - 1) ** 2 + (0.7 - 1) ** 2) / 2)
    assert block["delta"] == pytest.approx(block["brier_a"] - block["brier_b"])


def test_disagreement_buckets_group_and_edge():
    a = [0.5, 0.9, 0.8, 0.2, 0.1]
    b = [0.5, 0.5, 0.5, 0.5, 0.5]
    ys = [1, 1, 1, 1, 1]
    buckets = disagreement_buckets(a, b, ys, edges=(0.05, 0.15, 0.30), bootstrap=0)
    assert [item["n"] for item in buckets] == [1, 0, 0, 4]
    last = buckets[-1]
    assert last["hit_a"] == pytest.approx(0.5)
    assert last["hit_b"] == pytest.approx(1.0)
    assert last["edge"] == pytest.approx(-0.5)
    assert last["brier_a"] == pytest.approx(
        ((0.9 - 1) ** 2 + (0.8 - 1) ** 2 + (0.2 - 1) ** 2 + (0.1 - 1) ** 2) / 4
    )
    assert last["brier_b"] == pytest.approx(0.25)
    assert buckets[0]["edge"] == pytest.approx(0.0)


def test_disagreement_buckets_bootstrap_ci_is_deterministic():
    a = [0.9] * 10 + [0.1] * 10
    b = [0.5] * 20
    ys = [1] * 10 + [0] * 10
    one = disagreement_buckets(a, b, ys, edges=(0.30,), bootstrap=200, seed=7)
    two = disagreement_buckets(a, b, ys, edges=(0.30,), bootstrap=200, seed=7)
    assert one == two
    last = one[-1]
    assert last["n"] == 20
    # a 全对（hit 1.0）；b=0.5 恒判 YES，对 10 条 y=1 命中、10 条 y=0 未中（hit 0.5）
    assert last["edge"] == pytest.approx(0.5)
    assert last["edge_ci"] is not None


def test_direction_agreement_skips_neutral_and_missing():
    a = [1, -1, 0, 1, None]
    b = [1, 1, -1, 1, 1]
    assert direction_agreement(a, b) == {"n": 3, "agreement": pytest.approx(2 / 3)}


def test_benjamini_hochberg_monotone():
    adjusted = benjamini_hochberg({"a": 0.01, "b": 0.04, "c": 0.03})
    assert adjusted == pytest.approx({"a": 0.03, "b": 0.04, "c": 0.04})


def _row(uid, p_pm, p_cons, y, *, entity="nfp", ms=1000, period="2026-01"):
    return {
        "market_uid": uid,
        "entity": entity,
        "period": period,
        "news_published_ms": ms,
        "p_pm": p_pm,
        "p_cons": p_cons,
        "p_hawk_pm": p_pm,
        "outcome_label": y,
        "status": "ok",
        "surprise_z": None,
        "returns": None,
    }


def _write_n4(tmp_path, rows):
    path = tmp_path / "n4.json"
    path.write_text(json.dumps({"rows": rows}, ensure_ascii=False), encoding="utf-8")
    return path


def _run(tmp_path, argv):
    from pm_n5_consensus_calibration import main

    out = tmp_path / "out.json"
    code = main([*argv, "--out", str(out)])
    assert code == 0
    return json.loads(out.read_text(encoding="utf-8"))


def test_mock_p_sys_cannot_pass_gate(tmp_path):
    rows = [_row(f"pm:{i}", 0.7, 0.6, 1) for i in range(5)]
    n4 = _write_n4(tmp_path, rows)
    fixture = tmp_path / "p_sys_fixture.json"
    fixture.write_text(
        json.dumps({"by_market_uid": {f"pm:{i}": 0.65 for i in range(5)}}), encoding="utf-8"
    )
    report = _run(tmp_path, ["--n4", str(n4), "--p-sys-fixture", str(fixture)])
    assert report["p_sys_source"] == "fixture_mock"
    assert report["p_sys_is_real"] is False
    assert "p_sys_not_real" in report["gate"]["reasons"]
    assert report["gate"]["verdict"] != "pm_consensus_calibration_pass"
    assert report["negative_decision"] == "pm_consensus_calibration_not_passed"
    assert report["calibration"]["p_pm"]["n"] == 5
    assert report["calibration"]["p_sys"]["n"] == 5


def test_no_p_sys_degrades_to_two_way(tmp_path):
    rows = [_row(f"pm:{i}", 0.7, 0.6, 1) for i in range(5)]
    n4 = _write_n4(tmp_path, rows)
    report = _run(tmp_path, ["--n4", str(n4)])
    assert report["p_sys_source"] == "none"
    assert "p_sys_unavailable" in report["gate"]["reasons"]
    assert "p_sys" not in report["calibration"]
    assert set(report["calibration"]) >= {"p_pm", "p_cons", "p_mix"}
    assert report["gate"]["verdict"] == "pm_consensus_calibration_not_passed"


def test_direction_only_fixture_is_degraded(tmp_path):
    rows = [_row(f"pm:{i}", 0.7, 0.6, 1) for i in range(5)]
    n4 = _write_n4(tmp_path, rows)
    fixture = tmp_path / "direction.json"
    fixture.write_text(
        json.dumps({"rows": [{"market_uid": f"pm:{i}", "direction": "long"} for i in range(5)]}),
        encoding="utf-8",
    )
    report = _run(tmp_path, ["--n4", str(n4), "--p-sys-fixture", str(fixture)])
    assert report["p_sys_source"] == "direction"
    assert report["p_sys_degraded"] is True
    assert "p_sys_direction_only" in report["gate"]["reasons"]
    assert report["direction_agreement"]["n"] == 5
    assert "p_sys" not in report["calibration"]
