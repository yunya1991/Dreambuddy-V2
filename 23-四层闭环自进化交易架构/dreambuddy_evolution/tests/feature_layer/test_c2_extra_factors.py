"""T6：C2 扩容 8 因子的注册完整性 + 1 天门槛 + warming_up 自检。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dreambuddy_evolution.feature_layer import day_agg_registry as D
from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import panel_extra_factors as E
from dreambuddy_evolution.feature_layer import processing_registry as PR
from dreambuddy_evolution.feature_layer import registry as R

DAY = 86400
DAY0 = 1700000000 - 1700000000 % DAY

C2_FACTORS = {e[2] for e in E.PANEL_EXTRA_FACTOR_METRICS}


def _seed(tmp_path: Path, sub: str, metric: str, n_days: int) -> Path:
    db = tmp_path / "panel.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    rows = [(sub, sub, metric, 0.5 + 0.01 * i, DAY0 + i * DAY) for i in range(n_days)]
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def _primary_fd(sub: str, metric: str):
    defs = R.definitions_for_factor(sub, metric)
    assert defs, f"{(sub, metric)} 未注册"
    by_type = {d.anchor.anchor_type: d for d in defs}
    return by_type.get("dynamic") or defs[0]


def _as_of_end(n_days: int) -> int:
    """日聚合到 23:59:59，as_of 取第 n 天的日末才能看见当天观测。"""
    return DAY0 + n_days * DAY - 1


def test_registration_chain_complete_for_all_extras():
    assert len(E.PANEL_EXTRA_FACTOR_METRICS) == 8
    for sub, metric, factor_name, dim in E.PANEL_EXTRA_FACTOR_METRICS:
        assert dim == "C2"
        assert PR.get_processing(factor_name) is not None
        assert D.get_day_aggregation(sub, metric) is not None
        defs = R.definitions_for_factor(sub, metric)
        assert defs, f"{factor_name} 无 definition"
        assert all(fd.input_schema["candidate_eligible"] is False for fd in defs)
        assert all(fd.metric_name == factor_name for fd in defs)


@pytest.mark.parametrize(
    "entry",
    [e for e in E.PANEL_EXTRA_FACTOR_METRICS if e[2] != "dvol_btc"],
)
def test_single_observation_available_and_warming_up(tmp_path, entry):
    sub, metric, _factor, _dim = entry
    db = _seed(tmp_path, sub, metric, n_days=1)
    fd = _primary_fd(sub, metric)
    meta = M.materialize_with_metadata(db, fd, as_of=_as_of_end(1)).metadata
    assert meta["min_calendar_days"] == 1
    assert meta["status"] == "available", meta
    assert meta["warming_up"] is True
    assert meta["n_calendar_days"] == 1


def test_warming_up_clears_after_90_days(tmp_path):
    db = _seed(tmp_path, "web3_market", "web3_social_sentiment_btc", n_days=90)
    fd = _primary_fd("web3_market", "web3_social_sentiment_btc")
    as_of = _as_of_end(90)
    meta = M.materialize_with_metadata(db, fd, as_of=as_of).metadata
    assert meta["n_calendar_days"] == 90
    assert meta["warming_up"] is False
    assert meta["status"] == "available"


def test_no_observation_is_unavailable_not_fabricated(tmp_path):
    db = _seed(tmp_path, "web3_market", "web3_smart_holder_pct_med", n_days=0)
    fd = _primary_fd("web3_market", "web3_smart_holder_pct_med")
    meta = M.materialize_with_metadata(db, fd, as_of=_as_of_end(1)).metadata
    assert meta["status"] == "unavailable"
    assert meta["unavailable_reason"] == "no_data"


def test_dvol_keeps_250_day_threshold(tmp_path):
    """DVOL 可回填长历史，不参与「1 天门槛」豁免。"""
    db = _seed(tmp_path, "deribit_dvol", "close", n_days=1)
    fd = _primary_fd("deribit_dvol", "close")
    meta = M.materialize_with_metadata(db, fd, as_of=_as_of_end(1)).metadata
    assert meta["min_calendar_days"] == M.DEFAULT_MIN_CALENDAR_DAYS
    assert meta["status"] == "unavailable"
    assert meta["unavailable_reason"] == "insufficient_calendar_days"
