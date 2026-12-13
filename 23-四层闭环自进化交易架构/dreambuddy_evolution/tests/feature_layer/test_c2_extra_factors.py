"""T6：C2 扩容 8 因子的注册完整性 + 1 天门槛 + warming_up 自检。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import day_agg_registry as D
from dreambuddy_evolution.feature_layer import factor_semantics as S
from dreambuddy_evolution.feature_layer import force_layer as F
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


def _single_value_force(factor_name: str, values: list[float]) -> F.FactorForce:
    timestamps = [DAY0 + i * DAY + DAY - 1 for i in range(len(values))]
    return F.evaluate_factor_force(
        values,
        timestamps,
        semantics=S.get_semantics(factor_name),
        native_frequency="1d",
        agg_semantic="stock",
        metadata={
            "status": "available",
            "pit_unsafe": False,
            "degenerate_ratio": 0.0,
            "n_points": len(values),
            "coverage_ratio": 1.0,
        },
    )


@pytest.mark.parametrize(
    ("factor_name", "value", "expected"),
    [
        ("social_sentiment_btc", -1.0, -1.0),
        ("social_sentiment_breadth", 0.384615, -1.0),
        ("smart_buy_tx_ratio", 0.724704, 1.0),
        ("opt_put_call_oi_ratio", 0.791591, 1.0),
    ],
)
def test_single_observation_uses_semantic_level_direction(factor_name, value, expected):
    ff = _single_value_force(factor_name, [value])
    assert ff.direction[-1] == expected
    # 首值只给金融语义方向；统计强度和力量不得随之伪造。
    assert np.isnan(ff.strength[-1])
    assert np.isnan(ff.force[-1])


def test_non_directional_single_observation_is_explicitly_neutral():
    ff = _single_value_force("search_attention", [30.0])
    assert ff.direction[-1] == 0.0
    assert np.isnan(ff.force[-1])


@pytest.mark.parametrize("factor_name", ["smart_money_participation", "smart_holder_pct"])
def test_unanchored_single_observation_participates_as_neutral(factor_name):
    """无零轴因子也必须参与：默认中性 0，不伪造多空，强度仍缺失。"""
    ff = _single_value_force(factor_name, [100.0])
    assert ff.direction[-1] == 0.0
    assert np.isnan(ff.force[-1])


@pytest.mark.parametrize(
    "factor_name", ["fg_momentum", "fg_volatility", "fg_capital_flow", "fg_funding"]
)
def test_fg_components_available_from_first_observation(tmp_path, factor_name):
    """情绪四分量不再等 250 天：有观测即可用，历史不足只标 warming_up。"""
    metric = {
        "fg_momentum": "momentum",
        "fg_volatility": "volatility",
        "fg_capital_flow": "capital_flow",
        "fg_funding": "funding",
    }[factor_name]
    db = _seed(tmp_path, "fear_greed_enhanced", metric, n_days=1)
    fd = _primary_fd("fear_greed_enhanced", metric)
    meta = M.materialize_with_metadata(db, fd, as_of=_as_of_end(1)).metadata
    assert meta["min_calendar_days"] == 1, meta
    assert meta["status"] == "available", meta
    assert meta["warming_up"] is True


@pytest.mark.parametrize(
    ("factor_name", "values", "expected"),
    [
        ("fg_momentum", [5.0], 1.0),
        ("fg_capital_flow", [-3.0], -1.0),
        ("fg_funding", [0.01], 1.0),
        ("fg_volatility", [42.0], 0.0),
    ],
)
def test_fg_components_first_value_direction(factor_name, values, expected):
    ff = _single_value_force(factor_name, values)
    assert ff.direction[-1] == expected


def test_cold_start_direction_keeps_history_prefix_invariant():
    one = _single_value_force("social_sentiment_breadth", [0.6])
    two = _single_value_force("social_sentiment_breadth", [0.6, 0.7])
    assert one.direction[0] == two.direction[0] == 1.0
