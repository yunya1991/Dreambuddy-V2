"""materializer.py 核心测试：PIT 前缀不变（本落地最关键正确性验收）。"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from dreambuddy_evolution.feature_layer import materializer as M
from dreambuddy_evolution.feature_layer import registry as R
from dreambuddy_evolution.feature_layer.contracts import STATUS_DEGENERATE
from dreambuddy_evolution.feature_layer.panel_source import DEFAULT_PANEL_DB


def _seed_db(
    tmp_path: Path,
    n_days: int = 300,
    sub: str = "okx_derivatives",
    metric: str = "funding_rate_pct",
    start_ts: int = 1700000000,
) -> Path:
    db = tmp_path / "panel.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER)"
    )
    rng = np.random.default_rng(7)
    rows = []
    for i in range(n_days):
        v = float(np.sin(i / 7.0) * 0.05 + rng.normal(0, 0.01))
        rows.append((sub, sub, metric, v, start_ts + i * 86400))
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def _points_equal(a, b) -> bool:
    da, db = asdict(a), asdict(b)
    for k in da:
        va, vb = da[k], db[k]
        if va is None and vb is None:
            continue
        if va is None or vb is None:
            return False
        if isinstance(va, float) and isinstance(vb, float):
            if np.isnan(va) and np.isnan(vb):
                continue
            if not np.isclose(va, vb, rtol=1e-9, atol=1e-12):
                return False
        elif va != vb:
            return False
    return True


def test_pit_prefix_invariant_ema(tmp_path):
    """核心：as_of=t0 的物化结果 == 全量物化中 t≤t0 的前缀（逐点逐字段相等）。"""
    db = _seed_db(tmp_path, 300)
    fd = R.get("C1_funding_rate_raw_ema20")
    assert fd is not None
    t0 = 1700000000 + 150 * 86400
    A = M.materialize(db, fd, as_of=t0, min_visual_samples=10)
    B = M.materialize(db, fd, as_of=None, min_visual_samples=10)
    assert len(A) > 0
    b_map = {p.t: p for p in B}
    for p in A:
        assert p.t <= t0, f"A 含未来点 t={p.t} > t0={t0}"
        q = b_map.get(p.t)
        assert q is not None, f"t={p.t} 在全量结果中缺失"
        assert _points_equal(p, q), f"t={p.t} 前缀不一致"
    a_ts = {p.t for p in A}
    for q in B:
        if q.t <= t0:
            assert q.t in a_ts, f"全量 t={q.t}≤t0 但不在前缀结果中"


def test_pit_prefix_invariant_structural_and_statistical(tmp_path):
    """结构锚（常量）与统计锚（扩张中位数）也须前缀不变。"""
    db = _seed_db(tmp_path, 300)
    for fd_id in [
        "C1_funding_rate_raw_struct_funding_rate",
        "C1_funding_rate_raw_expanding_median",
    ]:
        fd = R.get(fd_id)
        assert fd is not None, fd_id
        t0 = 1700000000 + 120 * 86400
        A = M.materialize(db, fd, as_of=t0, min_visual_samples=10)
        B = M.materialize(db, fd, as_of=None, min_visual_samples=10)
        b_map = {p.t: p for p in B}
        for p in A:
            assert _points_equal(p, b_map[p.t]), f"{fd_id} t={p.t}"


def test_insufficient_samples_returns_empty(tmp_path):
    """样本不足 → 返回空（unavailable），不伪造。"""
    db = _seed_db(tmp_path, 50)
    fd = R.get("C1_funding_rate_raw_ema20")
    pts = M.materialize(db, fd, as_of=None, min_visual_samples=250)
    assert pts == []


def test_constant_series_deviation_is_nan_not_zero(tmp_path):
    """常数列 → MAD=0 → deviation 必须全 NaN（不补 0），status=degenerate。"""
    db = tmp_path / "c.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, metric_value REAL, timestamp INTEGER)"
    )
    con.executemany(
        "INSERT INTO mm_metrics VALUES (?,?,?,?,?)",
        [("s", "s", "m", 2.0, 1700000000 + i * 86400) for i in range(300)],
    )
    con.commit()
    con.close()
    fd = R.get("C1_funding_rate_raw_ema20")
    # 注册表里 funding 用 (okx_derivatives, funding_rate_pct)，临时库是 (s,s,m)，查不到 → 空
    # 改为直接用 registry 定义但临时库数据不匹配。所以这个测试用真实可匹配的定义：
    # 构造临时库数据匹配 funding 的取数键
    db2 = tmp_path / "c2.db"
    con = sqlite3.connect(str(db2))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, metric_value REAL, timestamp INTEGER)"
    )
    con.executemany(
        "INSERT INTO mm_metrics VALUES (?,?,?,?,?)",
        [
            ("okx_derivatives", "okx_derivatives", "funding_rate_pct", 2.0, 1700000000 + i * 86400)
            for i in range(300)
        ],
    )
    con.commit()
    con.close()
    pts = M.materialize(db2, fd, as_of=None, min_visual_samples=10)
    assert len(pts) > 0
    # 前 min_samples 个可能 scale 不足；从有 scale 的点开始 deviation 必须 NaN
    dev_vals = [p.deviation for p in pts if p.scale_value is not None]
    assert dev_vals, "应有 scale 计算点"
    assert all(d is None for d in dev_vals), "常数列 deviation 必须为 None（不补 0）"
    statuses = {p.status for p in pts if p.scale_value is not None}
    assert STATUS_DEGENERATE in statuses


def test_available_at_equals_observed_at(tmp_path):
    """决策 1：available_at = observed_at = timestamp（保守口径，不伪造发布滞后）。"""
    db = _seed_db(tmp_path, 300)
    fd = R.get("C1_funding_rate_raw_ema20")
    pts = M.materialize(db, fd, as_of=None, min_visual_samples=10)
    for p in pts:
        assert p.available_at == p.observed_at == p.t


@pytest.mark.skipif(not DEFAULT_PANEL_DB.exists(), reason="local panel db not present")
def test_real_db_funding_materializes_and_prefix_invariant():
    """真实面板冒烟：funding 物化非空，且前缀不变（不依赖临时数据）。"""
    fd = R.get("C1_funding_rate_raw_ema20")
    B = M.materialize(DEFAULT_PANEL_DB, fd, as_of=None, min_visual_samples=10)
    assert len(B) > 100, f"funding 物化点应 >100，实际 {len(B)}"
    t0 = B[len(B) // 2].t
    A = M.materialize(DEFAULT_PANEL_DB, fd, as_of=t0, min_visual_samples=10)
    b_map = {p.t: p for p in B}
    for p in A:
        assert p.t <= t0
        assert _points_equal(p, b_map[p.t])
