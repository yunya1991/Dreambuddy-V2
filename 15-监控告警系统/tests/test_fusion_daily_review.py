"""15 融合门禁每日复盘：聚合投影审计、拦截方向与事后表现。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_15_DIR = Path(__file__).resolve().parents[1]
SCRIPT = _15_DIR / "scripts" / "fusion_daily_review.py"


def _load():
    spec = importlib.util.spec_from_file_location("fusion_daily_review", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_render_markdown_puts_anomaly_summary_near_top():
    mod = _load()
    report = {
        "report_date": "2026-12-09",
        "availability": "ok",
        "runs": 1,
        "signals": 0,
        "projected": 0,
        "rejected": 0,
        "calibration": {},
        "phase_decisions": {},
        "promotion": {},
        "health": {
            "ok": False,
            "nodes": [],
            "anomalies": [
                {"code": "history_regulator_all_degraded", "detail": "d1"},
                {"code": "history_regulator_multiplier_stuck", "detail": "d2"},
            ],
        },
        "consistency": {},
        "history": {},
        "case_cycle": {},
        "rejection_reasons": {},
        "blocked_sides": {},
        "post_hoc": [],
        "quality": {},
        "layer_reasons": {},
    }

    markdown = mod.render_markdown(report)

    head = markdown[:600]
    assert "异常摘要" in head
    assert "history_regulator_all_degraded" in head


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def _audit(as_of: str, *, projected: int, reasons: list[str], directions: list[str]) -> dict:
    return {
        "audit_id": f"a-{as_of}",
        "as_of": as_of,
        "mode": "live",
        "counts": {"signals": len(directions) + len(reasons), "projected": projected},
        "rejections": [{"forecast_id": f"r{i}", "reason": r} for i, r in enumerate(reasons)],
        "targets": [
            {"forecast_id": f"t{i}", "direction": d, "strength": 0.8}
            for i, d in enumerate(directions)
        ],
        "calibration_n": 300,
        "coverage": 0.75,
    }


def _case(forecast_id: str, car_20d: float) -> dict:
    return {"case_id": forecast_id, "outcome": {"car_20d": car_20d}}


def test_collect_reports_none_when_no_audit_rows(tmp_path):
    mod = _load()
    repo = tmp_path / "repo"
    (repo / "29-事件驱动策略系统/runtime").mkdir(parents=True)

    report = mod.collect(repo, "2026-12-09")

    assert report["availability"] == "none"
    assert report["runs"] == 0
    assert report["signals"] == 0


def test_collect_aggregates_rejections_targets_and_post_hoc_returns(tmp_path):
    mod = _load()
    runtime = tmp_path / "repo/29-事件驱动策略系统/runtime"
    _write_jsonl(
        runtime / "event_fusion_gate_audit.jsonl",
        [
            _audit(
                "2026-12-09T05:00:00+00:00",
                projected=1,
                reasons=["evidence_stale"],
                directions=["long"],
            ),
            _audit(
                "2026-12-09T17:00:00+00:00",
                projected=0,
                reasons=["evidence_stale", "gate_score_missing"],
                directions=[],
            ),
            _audit(
                "2026-12-08T17:00:00+00:00", projected=2, reasons=[], directions=["short", "short"]
            ),
        ],
    )
    _write_jsonl(runtime / "event_cases.jsonl", [_case("t0", -0.03), _case("t1", 0.02)])
    (runtime / "event_fusion_gate_calibration.json").write_text(
        json.dumps({"n": 300, "coverage": 0.75, "mode": "live", "scores": {"t0": 0.8}}),
        encoding="utf-8",
    )

    report = mod.collect(tmp_path / "repo", "2026-12-09")

    assert report["availability"] == "ok"
    assert report["runs"] == 2
    assert report["signals"] == 4
    assert report["projected"] == 1
    assert report["rejection_reasons"] == {
        "evidence_stale": 2,
        "gate_score_missing": 1,
    }
    assert report["blocked_sides"] == {"long": 1}
    assert report["post_hoc"][0]["forecast_id"] == "t0"
    assert report["post_hoc"][0]["car_20d"] == -0.03
    assert report["post_hoc"][0]["blocked_side"] == "short"
    assert report["post_hoc"][0]["blocked_side_profitable"] is True


def test_collect_attributes_layers_by_phase_and_reads_promotion_verdict(tmp_path):
    mod = _load()
    runtime = tmp_path / "repo/29-事件驱动策略系统/runtime"
    row = _audit("2026-12-09T05:00:00+00:00", projected=1, reasons=[], directions=["long"])
    row["layers"] = {
        "enabled": True,
        "rejected": {"t9": "strength_below_threshold"},
        "decisions": [
            {
                "forecast_id": "t0",
                "phase": "pre",
                "decision": "veto",
                "quality": {"grade": "degraded"},
                "semantic_check": "pass",
            },
            {
                "forecast_id": "t1",
                "phase": "post",
                "decision": "pass",
                "quality": {"grade": "ok"},
                "semantic_check": "fail",
            },
        ],
    }
    _write_jsonl(runtime / "event_fusion_gate_audit.jsonl", [row])
    (runtime / "event_fusion_promotion_verdict.json").write_text(
        json.dumps(
            {
                "verdict": "BLOCKED",
                "reasons": ["post_insufficient_aligned_samples:0<100"],
                "phases": {"pre": {"n": 0, "metric": None}},
            }
        ),
        encoding="utf-8",
    )

    report = mod.collect(tmp_path / "repo", "2026-12-09")

    assert report["phase_decisions"]["pre"] == {"veto": 1}
    assert report["phase_decisions"]["post"] == {"pass": 1}
    assert report["layer_reasons"] == {"strength_below_threshold": 1}
    assert report["quality"]["pm_degraded"] == 1
    assert report["quality"]["semantic_fail"] == 1
    assert report["promotion"]["verdict"] == "BLOCKED"
    markdown = mod.render_markdown(report)
    assert "分段归因" in markdown
    assert "准入进度" in markdown


def test_systemd_units_are_daily_and_pushing():
    root = Path(__file__).resolve().parents[2]
    service = (root / "deploy/systemd/dreambuddy-fusion-review.service").read_text(encoding="utf-8")
    timer = (root / "deploy/systemd/dreambuddy-fusion-review.timer").read_text(encoding="utf-8")

    assert "Type=oneshot" in service
    assert "User=luke" in service
    assert "fusion_daily_review.py" in service
    assert "--push" in service
    assert "OnCalendar=*-*-* 08:30:00" in timer
    assert "Persistent=true" in timer
    assert "Unit=dreambuddy-fusion-review.service" in timer


def test_build_archives_markdown_and_push_failure_is_non_blocking(tmp_path, monkeypatch):
    mod = _load()
    runtime = tmp_path / "repo/29-事件驱动策略系统/runtime"
    _write_jsonl(
        runtime / "event_fusion_gate_audit.jsonl",
        [_audit("2026-12-09T05:00:00+00:00", projected=1, reasons=[], directions=["long"])],
    )
    out_dir = tmp_path / "out"

    def boom(_text):
        raise RuntimeError("feishu down")

    monkeypatch.setattr(mod, "_push", boom)

    result = mod.build(repo=tmp_path / "repo", report_date="2026-12-09", out_dir=out_dir, push=True)

    assert result["written"] is True
    assert result["pushed"] is False
    markdown = (out_dir / "2026-12-09.md").read_text(encoding="utf-8")
    assert "融合门禁每日复盘" in markdown
    assert "2026-12-09" in markdown
    assert json.loads((out_dir / "2026-12-09.json").read_text(encoding="utf-8"))["runs"] == 1


def test_collect_includes_node_health_event_history_and_case_cycle(tmp_path):
    mod = _load()
    runtime = tmp_path / "repo/29-事件驱动策略系统/runtime"
    _write_jsonl(
        runtime / "event_fusion_gate_audit.jsonl",
        [_audit("2026-12-09T05:00:00+00:00", projected=1, reasons=[], directions=["long"])],
    )
    (runtime / "event_cycle_health.json").write_text(
        json.dumps(
            {
                "ok": False,
                "as_of": "2026-12-09T05:45:00+00:00",
                "nodes": [{"name": "fusion", "status": "failed", "exit_code": 1}],
                "anomalies": [
                    {"code": "failed_step", "severity": "high", "detail": "fusion exit=1"}
                ],
            }
        ),
        encoding="utf-8",
    )
    _write_jsonl(
        runtime / "event_history/2026-12.jsonl",
        [
            {"event_id": "c1", "as_of_date": "2026-12-08", "status": "matured"},
            {"event_id": "c1", "as_of_date": "2026-12-09", "status": "matured"},
            {"event_id": "c2", "as_of_date": "2026-12-09", "status": "pending"},
        ],
    )
    (runtime / "event_fusion_consistency.json").write_text(
        json.dumps(
            {
                "conflict": False,
                "summary": {
                    "buckets": 1,
                    "consistent": 1,
                    "conflict": 0,
                    "old_only": 0,
                    "fusion_only": 0,
                },
                "fomc_window": {
                    "active": True,
                    "release_at": "2026-12-11T19:00:00+00:00",
                    "days": 2,
                },
                "buckets": [
                    {
                        "bucket": "crypto_l1l2",
                        "old_blocked": ["long"],
                        "fusion_signal": "long",
                        "fusion_target": None,
                        "verdict": "consistent",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _write_jsonl(
        runtime / "event_cases.jsonl",
        [
            {
                "case_id": "c1",
                "event_type": "fomc",
                "bucket": "crypto_l1l2",
                "outcome": {"label": "up"},
            },
            {"case_id": "c2", "event_type": "fomc", "bucket": "crypto_l3l4", "outcome": None},
        ],
    )

    report = mod.collect(tmp_path / "repo", "2026-12-09")

    assert report["health"]["ok"] is False
    assert report["health"]["nodes"][0]["name"] == "fusion"
    assert report["history"]["rows"] == 3
    assert report["history"]["events"] == 2
    assert report["history"]["matured"] == 1
    assert report["history"]["pending"] == 1
    assert report["history"]["new_today"] == 2
    assert report["case_cycle"]["cases"] == 2
    assert report["case_cycle"]["matured"] == 1
    assert report["case_cycle"]["gaps"] == ["fomc::crypto_l3l4"]

    markdown = mod.render_markdown(report)
    assert "节点健康" in markdown
    assert "事件历史" in markdown
    assert "案例库循环" in markdown
    assert "failed_step" in markdown
    assert "月份=1（2026-12）" in markdown
    assert report["consistency"]["summary"]["consistent"] == 1
    assert "旧新一致性" in markdown
    assert "议息窗口" in markdown
