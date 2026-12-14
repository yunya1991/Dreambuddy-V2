"""projection.py 测试：payload 结构、缺失诚实、展示/训练隔离。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dreambuddy_evolution.feature_layer import projection as P
from dreambuddy_evolution.feature_layer.contracts import projection_has_formula_fields
from dreambuddy_evolution.feature_layer.panel_source import DEFAULT_PANEL_DB


def _seed_matched_db(tmp_path: Path) -> Path:
    """构造匹配 funding / fear_greed 取数键的临时库，避免依赖真实 DB。"""
    db = tmp_path / "panel.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    rows = []
    base = 1700000000
    for i in range(300):
        rows.append(
            (
                "okx_derivatives",
                "okx_derivatives",
                "funding_rate_pct",
                float((i % 7) * 0.01),
                base + i * 86400,
            )
        )
        rows.append(
            (
                "crypto_fear_greed",
                "crypto_fear_greed",
                "value",
                float(40 + (i % 20)),
                base + i * 86400,
            )
        )
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def test_payload_structure_with_temp_db(tmp_path):
    db = _seed_matched_db(tmp_path)
    payload = P.build_eight_dim_payload(db, as_of=None, symbols=["BTC"], min_visual_samples=10)
    assert set(payload.keys()) >= {
        "as_of",
        "dimensions",
        "matrix",
        "table",
        "state_layer",
        "unavailable",
    }
    assert len(payload["dimensions"]) == 8
    assert payload["state_layer"]["available"] is False  # Phase 1e 未开放
    # C1 funding 应有数据
    c1 = next(d for d in payload["dimensions"] if d["dimension"] == "C1")
    funding = next(f for f in c1["factors"] if f["factor_name"] == "funding_rate")
    assert funding["status"] == "available"
    # as_of 是最后一条日内原始时间，尚未到当日 23:59:59 UTC，故只物化前 299 个完整日。
    assert funding["n"] == 299
    assert funding["latest"] is not None


def test_isolation_no_formula_fields_temp_db(tmp_path):
    """展示/训练隔离：payload 不得含窗口/阈值/公式字段。"""
    db = _seed_matched_db(tmp_path)
    payload = P.build_eight_dim_payload(db, as_of=None, symbols=["BTC"], min_visual_samples=10)
    assert P.assert_payload_isolation(payload) == []
    for vp in P.build_visual_projections(payload):
        assert projection_has_formula_fields(vp) == []


def test_unavailable_factor_series_empty_not_faked(tmp_path):
    """缺失诚实：不可用因子 series=[]，不补 0。"""
    db = tmp_path / "empty.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, metric_value REAL, timestamp INTEGER)"
    )
    con.commit()
    con.close()
    payload = P.build_eight_dim_payload(db, as_of=None, symbols=["BTC"], min_visual_samples=10)
    for d in payload["dimensions"]:
        for f in d["factors"]:
            if f["status"] == "unavailable":
                assert f["series"] == []
                assert f["latest"] is None


def _seed_c7_short_history_db(tmp_path: Path) -> Path:
    """C7 两个 4h 因子仅覆盖 10 天，模拟 panewslab 真实短历史。"""
    db = tmp_path / "c7-short-history.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    day0 = 1700000000 - (1700000000 % 86400)
    rows = []
    for day in range(10):
        for slot in range(6):
            ts = day0 + (day * 24 + slot * 4) * 3600
            rows.append(("panewslab", "overview_market", "btc_dominance_pct", 52.0 + day * 0.1, ts))
            rows.append(
                (
                    "panewslab",
                    "overview_market",
                    "global_change24_pct",
                    float(((day + slot) % 7) - 3) * 0.25,
                    ts,
                )
            )
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def test_c7_short_history_visible_in_display_payload(tmp_path):
    """有真实观测的 C7 短历史因子应在八维展示中立即可见并标记积累中。"""
    db = _seed_c7_short_history_db(tmp_path)
    as_of = 1700000000 - (1700000000 % 86400) + 12 * 86400
    payload = P.build_eight_dim_payload(db, as_of=as_of, symbols=["BTC"], force_dimensions=("C7",))
    c7 = next(d for d in payload["dimensions"] if d["dimension"] == "C7")
    factors = {f["factor_name"]: f for f in c7["factors"]}

    for name in ("btc_dominance", "global_change_24h"):
        factor = factors[name]
        assert factor["status"] == "available"
        assert factor["series"], f"{name} 有观测时不得返回空序列"
        assert factor["latest"] is not None
        assert factor["min_calendar_days"] == 1
        assert factor["warming_up"] is True
        assert 0 < factor["n_calendar_days"] < 90


def test_c7_short_history_keeps_training_calendar_gate(tmp_path):
    """展示豁免不得泄漏到训练/价值校验：默认物化仍要求 250 个日历日。"""
    from dreambuddy_evolution.feature_layer import materializer as M
    from dreambuddy_evolution.feature_layer import registry as R

    db = _seed_c7_short_history_db(tmp_path)
    as_of = 1700000000 - (1700000000 % 86400) + 20 * 86400
    definitions = [
        fd for fd in R.list_definitions(dimension="C7") if fd.metric_name == "btc_dominance"
    ]
    assert definitions
    result = M.materialize_with_metadata(db, definitions[0], as_of=as_of)
    assert result.metadata["status"] == "unavailable"
    assert result.metadata["unavailable_reason"] == "insufficient_calendar_days"
    assert result.metadata["min_calendar_days"] == 250


@pytest.mark.skipif(not DEFAULT_PANEL_DB.exists(), reason="local panel db not present")
def test_real_db_calendar_availability():
    """真实面板：长历史 C6/C7 放行；C1 衍生品有观测即展示（2026-12-11 用户裁决）。"""
    payload = P.build_eight_dim_payload(DEFAULT_PANEL_DB, as_of=None, symbols=["BTC"])
    c6 = next(d for d in payload["dimensions"] if d["dimension"] == "C6")
    assert c6["status"] == "available"
    c7 = next(d for d in payload["dimensions"] if d["dimension"] == "C7")
    stable = next(f for f in c7["factors"] if f["factor_name"] == "stablecoin_total")
    assert stable["status"] == "available"
    c1 = next(d for d in payload["dimensions"] if d["dimension"] == "C1")
    oi = next(f for f in c1["factors"] if f["factor_name"] == "open_interest")
    # 「今天积累就展示今天」：不再因 <250 天整段判死，且带 warming_up 标记。
    assert oi["status"] == "available"
    assert oi["min_calendar_days"] == 1
    assert "warming_up" in oi
    assert 0 < oi["n_calendar_days"] < 250
    assert oi["series"], "C1 衍生品有观测就必须展示序列"
    # 金融语义方向直接给出（1 多 / -1 空 / 0 中性），不等长周期验证。
    assert any(p.get("dir") in (-1, 0, 1) for p in oi["series"]), "C1 衍生品必须带多空方向"
    # 至少 C1/C8 应有数据
    for dim in ("C1", "C8"):
        d = next(x for x in payload["dimensions"] if x["dimension"] == dim)
        assert any(f["status"] == "available" for f in d["factors"]), dim


@pytest.mark.skipif(not DEFAULT_PANEL_DB.exists(), reason="local panel db not present")
def test_real_db_isolation():
    payload = P.build_eight_dim_payload(DEFAULT_PANEL_DB, as_of=None)
    assert P.assert_payload_isolation(payload) == []
