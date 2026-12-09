"""r5 分段准入：基线=现有事件推演真实输出，pre/post 均需显著更优。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, BASE_DIR / "scripts" / filename)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _repo(tmp_path: Path, *, fusion_correct: bool) -> Path:
    repo = tmp_path / "repo"
    runtime = repo / "29-事件驱动策略系统" / "runtime"
    day = runtime / "history" / "2026-12-01"
    day.mkdir(parents=True)

    signals = []
    targets = []
    cases = []
    for index in range(120):
        phase = "pre" if index < 60 else "post"
        truth_up = phase == "pre"
        fusion_dir = "up" if truth_up else "down"
        if not fusion_correct:
            fusion_dir = "down" if truth_up else "up"
        probability = (
            {"up": 0.95, "down": 0.03, "neutral": 0.02}
            if fusion_dir == "up"
            else {"up": 0.03, "down": 0.95, "neutral": 0.02}
        )
        case_id = f"c{index}"
        bucket = "us_index"
        signals.append(
            {
                "signal_id": f"ef-{index}",
                "direction": "long" if fusion_dir == "up" else "short",
                "confidence": 0.95,
                "payload": {
                    "forecast_id": f"ef-{index}",
                    "event_ids": [case_id],
                    "event_type": "fomc",
                    "bucket": bucket,
                    "phase": phase,
                    "release_at": "2026-12-01T18:00:00+00:00",
                    "direction_prob": probability,
                },
            }
        )
        # 旧事件推演：拦截 fusion 同向，隐含方向即为反向 → 在融合正确时它会错。
        targets.append(
            {
                "asset_class": bucket,
                "direction": "long" if fusion_dir == "up" else "short",
                "strength": 0.9,
                "event_ids": [case_id],
            }
        )
        cases.append(
            {
                "case_id": case_id,
                "bucket": bucket,
                "outcome": {"car_20d": 0.03 if truth_up else -0.03},
            }
        )

    (day / "event_fusion_state.json").write_text(json.dumps({"signals": signals}), encoding="utf-8")
    (day / "event_veto_state.json").write_text(
        json.dumps({"mode": "live", "targets": targets}), encoding="utf-8"
    )
    (day / "event_scenario_evidence.json").write_text(
        json.dumps({"evidence": []}), encoding="utf-8"
    )
    (runtime / "event_cases.jsonl").write_text(
        "\n".join(json.dumps(row) for row in cases) + "\n", encoding="utf-8"
    )
    return repo


def test_gate_blocks_when_no_archive(tmp_path):
    mod = _load("promotion_gate", "check_fusion_promotion_gate.py")

    verdict = mod.evaluate(tmp_path / "empty", tmp_path / "cases.jsonl")

    assert verdict["verdict"] == "BLOCKED"
    assert "no_archived_snapshots" in verdict["reasons"]


def test_gate_requires_both_phases_and_approves_when_fusion_beats_event_gate(tmp_path):
    mod = _load("promotion_gate", "check_fusion_promotion_gate.py")
    repo = _repo(tmp_path, fusion_correct=True)
    runtime = repo / "29-事件驱动策略系统" / "runtime"

    verdict = mod.evaluate(
        runtime / "history", runtime / "event_cases.jsonl", b=200, min_samples=50
    )

    assert verdict["verdict"] == "APPROVED"
    assert set(verdict["phases"]) == {"pre", "post"}
    assert verdict["phases"]["pre"]["metric"]["ci_low"] > 0
    assert verdict["phases"]["post"]["metric"]["ci_low"] > 0


def test_gate_blocks_when_fusion_not_better_than_event_gate(tmp_path):
    mod = _load("promotion_gate", "check_fusion_promotion_gate.py")
    repo = _repo(tmp_path, fusion_correct=False)
    runtime = repo / "29-事件驱动策略系统" / "runtime"

    verdict = mod.evaluate(
        runtime / "history", runtime / "event_cases.jsonl", b=200, min_samples=50
    )

    assert verdict["verdict"] == "BLOCKED"
    assert any("fusion_not_better" in reason for reason in verdict["reasons"])


def test_gate_blocks_when_post_phase_has_no_samples(tmp_path):
    mod = _load("promotion_gate", "check_fusion_promotion_gate.py")
    repo = _repo(tmp_path, fusion_correct=True)
    runtime = repo / "29-事件驱动策略系统" / "runtime"
    cases = [json.loads(line) for line in (runtime / "event_cases.jsonl").read_text().splitlines()]
    (runtime / "event_cases.jsonl").write_text(
        "\n".join(json.dumps(row) for row in cases[60:]) + "\n", encoding="utf-8"
    )

    verdict = mod.evaluate(
        runtime / "history", runtime / "event_cases.jsonl", b=200, min_samples=10
    )

    assert verdict["verdict"] == "BLOCKED"
    assert any(reason.startswith("pre_insufficient") for reason in verdict["reasons"])


def test_report_only_writes_verdict_and_exits_zero(tmp_path):
    mod = _load("promotion_gate", "check_fusion_promotion_gate.py")
    out = tmp_path / "verdict.json"

    code = mod.main(
        [
            "--archive",
            str(tmp_path / "empty"),
            "--cases",
            str(tmp_path / "none.jsonl"),
            "--out",
            str(out),
            "--report-only",
        ]
    )

    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["verdict"] == "BLOCKED"
    assert "no_archived_snapshots" in payload["reasons"]


def test_archive_includes_legacy_event_gate_state(tmp_path):
    mod = _load("archive_snapshot", "archive_fusion_snapshot.py")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "event_fusion_state.json").write_text(json.dumps({"signals": []}), encoding="utf-8")
    (runtime / "event_veto_state.json").write_text(
        json.dumps({"mode": "live", "targets": []}), encoding="utf-8"
    )

    result = mod.archive(runtime_dir=runtime, day="2026-12-09")

    assert "event_veto_state.json" in result["files"]
    assert (runtime / "history" / "2026-12-09" / "event_veto_state.json").is_file()
