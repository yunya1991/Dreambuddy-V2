"""T7 端到端：build_model_comparison 编排写报告 + 晋升结论，主基线不变。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from event_driven.forecast_calibration import EVAL_PLAN

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "build_model_comparison.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("build_model_comparison", SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_jsonl(path: Path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_build_model_comparison_end_to_end(tmp_path, monkeypatch):
    chal = tmp_path / "chal.jsonl"
    analog = tmp_path / "analog.jsonl"
    scores = tmp_path / "scores.json"
    comp = tmp_path / "comparison.json"
    report = tmp_path / "report.md"

    n = 24
    chal_rows = []
    analog_rows = []
    for i in range(1, n + 1):
        label = ["up", "down", "neutral"][i % 3]
        chal_rows.append(
            {
                "case_id": f"c{i}",
                "event_id": f"e{i}",
                "event_type": "nfp",
                "bucket": "us_index",
                "release_at": f"2021-01-{(i % 28) + 1:02d}T00:00:00+00:00",
                "actual_label": label,
                "predicted_label": "up",
                "direction_prob": {"up": 0.5, "down": 0.3, "neutral": 0.2},
                "quantiles": {
                    "20d": {"p10": -0.02, "p25": -0.01, "p50": 0.0, "p75": 0.01, "p90": 0.02}
                },
                "matrix_direction_prob": {"up": 0.4, "down": 0.35, "neutral": 0.25},
                "actuals": {"20d": 0.001 * i},
                "n_training": 100,
                "degraded": [],
            }
        )
        analog_rows.append(
            {
                "case_id": f"c{i}",
                "event_type": "nfp",
                "bucket": "us_index",
                "release_at": f"2021-01-{(i % 28) + 1:02d}T00:00:00+00:00",
                "actual_label": label,
                "direction_prob": {"up": 0.4, "down": 0.4, "neutral": 0.2},
                "interval_forecast": {
                    "quantiles": {
                        "20d": {"p10": -0.03, "p25": -0.015, "p50": 0.0, "p75": 0.015, "p90": 0.03}
                    }
                },
                "actuals": {"car_20d": 0.001 * i},
                "degraded": [],
            }
        )
    _write_jsonl(chal, chal_rows)
    _write_jsonl(analog, analog_rows)
    scores.write_text(
        json.dumps(
            {
                "overall": {"admitted": False, "shadow_events": 228},
                "groups": [
                    {
                        "event_type": "nfp",
                        "bucket": "us_index",
                        "n": n,
                        "hit_rate": 0.333,
                        "admission": {
                            "admitted": False,
                            "reasons": ["hit_wilson_not_above_50"],
                            "shadow_events": 228,
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    script = _load_script()
    stats = script.build_model_comparison(
        challenger_path=chal,
        analog_pred_path=analog,
        analog_scores_path=scores,
        comparison_path=comp,
        report_path=report,
        b=100,
        seed=42,
        min_clusters=5,
        bootstrap_b=50,
        eval_plan=EVAL_PLAN,
    )
    assert comp.exists() and report.exists()
    comparison = json.loads(comp.read_text(encoding="utf-8"))
    assert "overall" in comparison and "per_group" in comparison
    assert stats["primary_baseline_unchanged"] == "analog"
    assert stats["verdict"] in {"promote", "shadow_only", "reject"}
    text = report.read_text(encoding="utf-8")
    assert "nfp/us_index" in text
    assert "历史校准参考" not in text
