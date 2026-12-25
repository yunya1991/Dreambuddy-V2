import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "audit_news_inventory.py"


def test_inventory_keeps_hints_and_unmapped_separate(tmp_path):
    path = tmp_path / "events.jsonl"
    rows = [
        {"event_id": "a", "event_type": "fiscal_policy"},
        {"event_id": "a", "event_type": "fiscal_policy"},
        {"event_id": "b", "event_type": "opaque"},
        {"event_id": "c", "event_type": "macro_data"},
        {"event_id": "c", "event_type": "fiscal_policy"},
        {"event_type": "macro_data"},
    ]
    content = "\n".join(map(json.dumps, rows)) + "\ninvalid\n"
    path.write_text(content)
    run = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--source29", str(path)],
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)["29"]
    assert result["events"] == 3
    assert result["candidate_counts"]["macro_policy"] == 1
    assert result["candidate_counts"]["tech_innovation"] == 0
    assert result["unmapped"] == result["conflicting"] == 1
    assert result["missing_id"] == result["invalid_rows"] == 1
    assert set(result["rights"].values()) == {"unknown"}
    assert path.read_text() == content


def test_inventory_reports_source39_reference_coverage(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text(
        json.dumps(
            {
                "trace_id": "a",
                "event": {"type": "macro_data"},
                "raw": "headline",
                "body_ref": "bodies.jsonl#1",
                "timestamp": "2026-12-25T00:00:00+00:00",
            }
        )
        + "\n"
    )
    run = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--source39", str(path)],
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)["39"]
    assert result["candidate_counts"]["macro_data"] == 1
    assert result["text_events"] == result["body_ref_events"] == 1
    assert result["reported_time_min"] == "2026-12-25T00:00:00+00:00"
    assert result["explicit_available_time_events"] == 0
