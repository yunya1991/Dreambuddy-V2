"""allocation_timeline.v1：append-only / 幂等 / rev 递增 / 缺字段不补造（SPEC-64 §6.2、DESIGN-64 §5.1）。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_MOD_PATH = Path(__file__).resolve().parents[1] / "scripts" / "allocation_timeline.py"
_spec = importlib.util.spec_from_file_location("allocation_timeline", _MOD_PATH)
atl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(atl)

TILT = [
    {
        "asset": "COMM",
        "action": "overweight",
        "grade": 2,
        "pp_range": [2.0, 3.0],
        "tier": "experimental",
    },
    {
        "asset": "GOLD",
        "action": "maintain",
        "grade": 0,
        "pp_range": [0.0, 0.0],
        "tier": "experimental",
    },
    {
        "asset": "CRYPTO",
        "action": "underweight",
        "grade": -1,
        "pp_range": [-2.0, -1.0],
        "tier": "experimental",
    },
]


def _alloc(quarter: str = "2026-Q4") -> dict:
    return {
        "as_of_quarter": quarter,
        "run_hash": "sha256:alloc",
        "phases": [
            {"cycle": "kitchin", "phase": "active_restock"},
            {"cycle": "juglar", "phase": "contraction"},
        ],
    }


def _predict(
    *,
    composite: float = 0.3447,
    params_version: str = "cycle_predict_params.v1",
    tilt: list[dict] | None | bool = None,
) -> dict:
    payload = {
        "params_version": params_version,
        "input_fingerprint": "sha256:pred",
        "factors_now": {"composite": composite},
        "predictions": {"kitchin": {"phase_now": "active_restock"}},
        "analog_assets": {"US_EQ": {"n": 6}},
    }
    if tilt is not False:
        payload["allocation_tilt"] = {"tilt": TILT if tilt is None else tilt}
    return payload


def _write(tmp_path: Path, alloc: dict, predict: dict) -> tuple[Path, Path, Path]:
    alloc_path = tmp_path / "allocation_plan.json"
    predict_path = tmp_path / "cycle_predict.json"
    out_path = tmp_path / "allocation_timeline.json"
    alloc_path.write_text(json.dumps(alloc, ensure_ascii=False), encoding="utf-8")
    predict_path.write_text(json.dumps(predict, ensure_ascii=False), encoding="utf-8")
    return alloc_path, predict_path, out_path


def _run(alloc_path: Path, predict_path: Path, out_path: Path) -> int:
    return atl.main(
        ["--alloc", str(alloc_path), "--predict", str(predict_path), "--out", str(out_path)]
    )


def test_first_write_single_current_quarter_row(tmp_path: Path) -> None:
    paths = _write(tmp_path, _alloc(), _predict())
    assert _run(*paths) == 0
    got = json.loads(paths[2].read_text(encoding="utf-8"))
    assert got["schema"] == "allocation_timeline.v1"
    assert got["as_of_quarter"] == "2026-Q4"
    assert got["params_version"] == "cycle_predict_params.v1"
    assert len(got["rows"]) == 1
    row = got["rows"][0]
    assert row["quarter"] == "2026-Q4"
    assert row["rev"] == 1
    assert row["supersedes_rev"] is None
    assert row["run_hash"].startswith("sha256:")
    assert row["phase_key"] == "kitchin:active_restock / juglar:contraction"
    assert row["composite"] == 0.3447
    assert row["grades"] == {"COMM": 2, "GOLD": 0, "CRYPTO": -1}
    assert row["actions"] == {"COMM": "add", "GOLD": "maintain", "CRYPTO": "reduce"}
    assert row["pp_range"]["COMM"] == [2.0, 3.0]
    assert row["pp_range"]["CRYPTO"] == [-2.0, -1.0]
    assert row["tier"] == "experimental"
    assert row["analog_included"] is True
    assert row["note"].startswith("历史季度未回溯")
    assert row["written_at"]
    assert got["policy"]["append_only"] is True


def test_same_run_hash_is_noop(tmp_path: Path) -> None:
    paths = _write(tmp_path, _alloc(), _predict())
    assert _run(*paths) == 0
    first = paths[2].read_text(encoding="utf-8")
    assert _run(*paths) == 0
    assert paths[2].read_text(encoding="utf-8") == first
    got = json.loads(first)
    assert len(got["rows"]) == 1
    assert got["rows"][0]["rev"] == 1


def test_rev_increments_and_supersedes_previous(tmp_path: Path) -> None:
    paths = _write(tmp_path, _alloc(), _predict())
    assert _run(*paths) == 0
    paths[1].write_text(
        json.dumps(_predict(params_version="cycle_predict_params.v2"), ensure_ascii=False),
        encoding="utf-8",
    )
    assert _run(*paths) == 0
    rows = json.loads(paths[2].read_text(encoding="utf-8"))["rows"]
    assert [r["rev"] for r in rows] == [1, 2]
    assert rows[0]["params_version"] == "cycle_predict_params.v1"
    assert rows[1]["params_version"] == "cycle_predict_params.v2"
    assert rows[1]["supersedes_rev"] == 1
    assert rows[0]["run_hash"] != rows[1]["run_hash"]


def test_append_only_keeps_historical_quarter(tmp_path: Path) -> None:
    paths = _write(tmp_path, _alloc(), _predict())
    history = {
        "schema": "allocation_timeline.v1",
        "generated_at": "2026-10-01T00:00:00+00:00",
        "as_of_quarter": "2026-Q3",
        "params_version": "cycle_predict_params.v1",
        "policy": atl.POLICY,
        "rows": [
            {
                "quarter": "2026-Q3",
                "rev": 1,
                "run_hash": "sha256:old",
                "params_version": "cycle_predict_params.v1",
                "supersedes_rev": None,
                "phase_key": "kitchin:active_restock / juglar:contraction",
                "composite": 0.19,
                "grades": {"COMM": 1},
                "actions": {"COMM": "add"},
                "pp_range": {"COMM": [1.0, 2.0]},
                "tier": "experimental",
                "analog_included": True,
                "note": atl.NOTE,
                "written_at": "2026-10-01T00:00:00+00:00",
            }
        ],
    }
    paths[2].write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")
    assert _run(*paths) == 0
    rows = json.loads(paths[2].read_text(encoding="utf-8"))["rows"]
    assert [r["quarter"] for r in rows] == ["2026-Q3", "2026-Q4"]
    assert rows[0] == history["rows"][0]
    assert rows[1]["rev"] == 1
    assert rows[1]["supersedes_rev"] is None


def test_missing_tilt_and_fields_are_not_fabricated(tmp_path: Path) -> None:
    paths = _write(tmp_path, _alloc(), _predict(tilt=False))
    assert _run(*paths) == 0
    row = json.loads(paths[2].read_text(encoding="utf-8"))["rows"][0]
    assert row["grades"] == {}
    assert row["actions"] == {}
    assert row["pp_range"] == {}
    assert row["tier"] is None
    assert "allocation_tilt" in row["note"]

    # 有 tilt 但单个资产缺 grade/pp_range/action → 不补造档位语义
    paths[1].write_text(
        json.dumps(_predict(tilt=[{"asset": "US_EQ", "tier": "insufficient"}]), ensure_ascii=False),
        encoding="utf-8",
    )
    paths[2].unlink()
    assert _run(*paths) == 0
    row = json.loads(paths[2].read_text(encoding="utf-8"))["rows"][0]
    assert row["grades"] == {"US_EQ": 0}
    assert row["pp_range"] == {"US_EQ": [0.0, 0.0]}
    assert row["actions"] == {"US_EQ": None}
    assert row["tier"] == "insufficient"
