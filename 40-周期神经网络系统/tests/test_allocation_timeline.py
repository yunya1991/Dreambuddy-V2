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
    probability: list[dict] | None = None,
    next_phase: str = "passive_restock",
    conditional_view: dict | None = None,
) -> dict:
    kitchin: dict = {"phase_now": "active_restock"}
    if probability is not None:
        kitchin["turn"] = {"next_phase": next_phase}
        kitchin["probability"] = {"quarter_offset": probability}
    payload = {
        "params_version": params_version,
        "input_fingerprint": "sha256:pred",
        "factors_now": {"composite": composite},
        "predictions": {"kitchin": kitchin},
        "analog_assets": {"US_EQ": {"n": 6}},
    }
    if tilt is not False:
        payload["allocation_tilt"] = {"tilt": TILT if tilt is None else tilt, "w_eff": None}
        if conditional_view is not None:
            payload["allocation_tilt"]["conditional_view"] = conditional_view
    return payload


def _prob(cum_by_q: dict[int, float], p_by_q: dict[int, float] | None = None) -> list[dict]:
    """按 q 构造 kitchin.probability.quarter_offset。"""
    return [
        {"q": q, "p_turn": (p_by_q or {}).get(q, 0.0), "cum_p_turn": cum}
        for q, cum in sorted(cum_by_q.items())
    ]


ZERO_TILT = [
    {
        "asset": "US_EQ",
        "action": "maintain",
        "grade": 0,
        "pp_range": [0.0, 0.0],
        "tier": "insufficient",
    },
    {
        "asset": "GOLD",
        "action": "maintain",
        "grade": 0,
        "pp_range": [0.0, 0.0],
        "tier": "insufficient",
    },
    {
        "asset": "CRYPTO",
        "action": "maintain",
        "grade": 0,
        "pp_range": [0.0, 0.0],
        "tier": "insufficient",
    },
]
COND_VIEW = {"US_EQ": -2, "GOLD": 1, "CRYPTO": -3}


def _write(tmp_path: Path, alloc: dict, predict: dict) -> tuple[Path, Path, Path]:
    alloc_path = tmp_path / "allocation_plan.json"
    predict_path = tmp_path / "cycle_predict.json"
    out_path = tmp_path / "allocation_timeline.json"
    alloc_path.write_text(json.dumps(alloc, ensure_ascii=False), encoding="utf-8")
    predict_path.write_text(json.dumps(predict, ensure_ascii=False), encoding="utf-8")
    return alloc_path, predict_path, out_path


def _run(alloc_path: Path, predict_path: Path, out_path: Path, *extra: str) -> int:
    return atl.main(
        ["--alloc", str(alloc_path), "--predict", str(predict_path), "--out", str(out_path), *extra]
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


def test_forecast_covers_four_future_quarters_across_year(tmp_path: Path) -> None:
    """未来 4 行季度标签跨年正确：2026-Q4 base → 2027-Q1..Q4（offset 1..4）。"""
    prob = _prob({0: 0.0, 1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0})
    paths = _write(tmp_path, _alloc(), _predict(probability=prob))
    assert _run(*paths) == 0
    got = json.loads(paths[2].read_text(encoding="utf-8"))
    fc = got["forecast"]
    assert fc["horizon_quarters"] == 4
    assert fc["base_quarter"] == "2026-Q4"
    assert fc["w_eff"] is None
    assert "cum_p_turn" in fc["scenario_rule"] and "next_phase" in fc["scenario_rule"]
    assert [r["quarter"] for r in fc["rows"]] == ["2027-Q1", "2027-Q2", "2027-Q3", "2027-Q4"]
    assert [r["offset"] for r in fc["rows"]] == [1, 2, 3, 4]
    # 未达阈值 → 全部维持 phase_now，且不切相位
    assert {r["phase"] for r in fc["rows"]} == {"active_restock"}
    assert not any(r["phase_switched"] for r in fc["rows"])
    assert fc["rows"][0]["cum_p_turn"] == 0.0
    assert fc["rows"][0]["composite"] == 0.3447
    # conditional_view 缺失 → conditional_pp 为 null（不现算 delta）
    assert fc["rows"][0]["conditional_pp"] is None


def test_forecast_phase_switch_when_cum_p_turn_reaches_threshold(tmp_path: Path) -> None:
    """cum_p_turn 在 q=1 达 0.6 → 该行起 phase==next_phase 且 phase_switched=true；未达阈值不切。"""
    prob = _prob({0: 0.0, 1: 0.6, 2: 0.6, 3: 0.6, 4: 0.6}, p_by_q={1: 0.6})
    paths = _write(tmp_path, _alloc(), _predict(probability=prob, next_phase="passive_restock"))
    assert _run(*paths) == 0
    rows = json.loads(paths[2].read_text(encoding="utf-8"))["forecast"]["rows"]
    assert rows[0]["p_turn"] == 0.6 and rows[0]["cum_p_turn"] == 0.6
    assert all(r["phase"] == "passive_restock" and r["phase_switched"] is True for r in rows)
    # q=0（当期）与阈值未达情形都不切
    assert atl.scenario_phase(0.0, "active_restock", "passive_restock") == ("active_restock", False)
    assert atl.scenario_phase(0.49, "active_restock", "passive_restock") == (
        "active_restock",
        False,
    )
    assert atl.scenario_phase(0.6, "active_restock", "passive_restock") == ("passive_restock", True)
    assert atl.scenario_phase(None, "active_restock", "passive_restock") == (
        "active_restock",
        False,
    )


def test_forecast_does_not_fabricate_grades_actions_pp_or_tier(tmp_path: Path) -> None:
    """w_eff=null → 未来行照抄当期档位（全 0/全 maintain/[0,0]），tier 恒 null。"""
    prob = _prob({0: 0.0, 1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0})
    predict = _predict(tilt=ZERO_TILT, probability=prob, conditional_view=COND_VIEW)
    paths = _write(tmp_path, _alloc(), predict)
    assert _run(*paths) == 0
    got = json.loads(paths[2].read_text(encoding="utf-8"))
    current = got["rows"][0]
    for row in got["forecast"]["rows"]:
        assert row["grades"] == {"US_EQ": 0, "GOLD": 0, "CRYPTO": 0}
        assert row["actions"] == {"US_EQ": "maintain", "GOLD": "maintain", "CRYPTO": "maintain"}
        assert row["pp_range"] == {
            "US_EQ": [0.0, 0.0],
            "GOLD": [0.0, 0.0],
            "CRYPTO": [0.0, 0.0],
        }
        assert row["tier"] is None  # 当期 tier=insufficient 也不外推
        # conditional_pp 原样透传（分），未被换算成档位或 pp
        assert row["conditional_pp"] == COND_VIEW
        assert row["grades"] == current["grades"]
        assert row["actions"] == current["actions"]
        assert row["pp_range"] == current["pp_range"]
        assert row["analog_included"] is False
        assert "条件 delta" in row["note"]
    assert current["tier"] == "insufficient"


def test_forecast_missing_probability_keeps_phase_now_with_null_probabilities(
    tmp_path: Path,
) -> None:
    """概率缺 q 行 → p_turn/cum_p_turn 为 null 且相位不切，note 说明概率缺失。"""
    paths = _write(tmp_path, _alloc(), _predict(probability=_prob({0: 0.0})))
    assert _run(*paths) == 0
    fc = json.loads(paths[2].read_text(encoding="utf-8"))["forecast"]
    assert len(fc["rows"]) == 4
    for row in fc["rows"]:
        assert row["p_turn"] is None
        assert row["cum_p_turn"] is None
        assert row["phase"] == "active_restock"
        assert row["phase_switched"] is False
        assert "概率缺失" in row["note"]
    # quarter_offset 整体缺失同样降级
    paths[1].write_text(
        json.dumps(
            {"predictions": {"kitchin": {"phase_now": "active_restock"}}}, ensure_ascii=False
        ),
        encoding="utf-8",
    )
    paths[2].unlink()
    assert _run(*paths) == 0
    fc = json.loads(paths[2].read_text(encoding="utf-8"))["forecast"]
    assert all(r["cum_p_turn"] is None and r["phase"] == "active_restock" for r in fc["rows"])


def test_forecast_not_in_rows_and_refreshes_when_rows_noop(tmp_path: Path) -> None:
    """forecast 不进 rows / 不进 run_hash：rows no-op 时 forecast 仍刷新，rows 长度不变。"""
    prob = _prob({0: 0.0, 1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0})
    paths = _write(tmp_path, _alloc(), _predict(probability=prob))
    assert _run(*paths) == 0
    first = json.loads(paths[2].read_text(encoding="utf-8"))
    assert len(first["rows"]) == 1
    assert first["rows"][0]["quarter"] == "2026-Q4"
    assert all(r["quarter"] != "2026-Q4" for r in first["forecast"]["rows"])
    first_forecast_rows = first["forecast"]["rows"]

    # 只改概率（不进 run_hash）→ rows 完全 no-op，forecast 重建
    prob2 = _prob({0: 0.0, 1: 0.0, 2: 0.7, 3: 0.7, 4: 0.7})
    paths[1].write_text(
        json.dumps(_predict(probability=prob2), ensure_ascii=False), encoding="utf-8"
    )
    assert _run(*paths) == 0
    second = json.loads(paths[2].read_text(encoding="utf-8"))
    assert second["rows"] == first["rows"]
    assert len(second["rows"]) == 1
    assert second["rows"][0]["rev"] == 1
    assert second["forecast"]["rows"] != first_forecast_rows
    assert second["forecast"]["rows"][1]["phase_switched"] is True

    # 输入完全不变 → 整体 no-op（不写盘）
    unchanged = paths[2].read_text(encoding="utf-8")
    assert _run(*paths) == 0
    assert paths[2].read_text(encoding="utf-8") == unchanged


def test_forecast_horizon_clamped_to_max_and_unparsable_base_is_null(tmp_path: Path) -> None:
    """--horizon-quarters 超上限钳到 8；base_quarter 无法解析 → forecast=null，rows 不变。"""
    prob = _prob(dict.fromkeys(range(12), 0.0))
    paths = _write(tmp_path, _alloc(), _predict(probability=prob))
    assert _run(*paths, "--horizon-quarters", "20") == 0
    fc = json.loads(paths[2].read_text(encoding="utf-8"))["forecast"]
    assert fc["horizon_quarters"] == 8
    assert [r["quarter"] for r in fc["rows"]] == [
        "2027-Q1",
        "2027-Q2",
        "2027-Q3",
        "2027-Q4",
        "2028-Q1",
        "2028-Q2",
        "2028-Q3",
        "2028-Q4",
    ]

    paths[0].write_text(json.dumps(_alloc(quarter="2026Q4"), ensure_ascii=False), encoding="utf-8")
    paths[2].unlink()
    assert _run(*paths) == 0
    got = json.loads(paths[2].read_text(encoding="utf-8"))
    assert got["forecast"] is None
    assert len(got["rows"]) == 1
    assert got["rows"][0]["quarter"] == "2026Q4"
