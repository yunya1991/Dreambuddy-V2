"""M-B1 宏观门禁历史回放标定脚本测试（scripts/calibrate_macro_gate.py）。

口径（SPEC-29 §5.4 / §7 M-B1）：
    * 历史 surprise → surprise_z（σ 只用发布日之前的历史，禁止未来数据）
    * evaluate_macro(phase=repricing) → 方向/强度/置信度
    * 前向收益只取信号时刻及之后的报价；未来报价缺失即跳过，不插值不伪造
    * 阈值网格 on/close 的覆盖率、方向正确率、误判率
    * 样本不足 → status=blocked_insufficient_data，不编造数值

本文件为 RED 阶段：脚本不存在时失败。
"""

from __future__ import annotations  # noqa: I001

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest


def _mod():
    path = Path(__file__).resolve().parents[1] / "scripts" / "calibrate_macro_gate.py"
    spec = importlib.util.spec_from_file_location("calibrate_macro_gate", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------ 前向收益
def test_forward_return_basic():
    mod = _mod()
    series = [(0.0, 100.0), (3600.0, 101.0), (4 * 3600.0, 105.0)]
    assert mod.forward_return(series, 0.0, 1.0) == pytest.approx(0.01)
    # 信号时刻前最近一个报价作为入场价，禁止使用信号之后的报价入场
    series2 = [(0.0, 100.0), (1800.0, 101.0), (5400.0, 102.0)]
    assert mod.forward_return(series2, 1800.0, 1.0) == pytest.approx(102.0 / 101.0 - 1.0)


def test_forward_return_no_lookahead():
    mod = _mod()
    # 只有未来报价：无入场价 → None
    assert mod.forward_return([(3600.0, 101.0)], 0.0, 1.0) is None
    # 只有过去报价：无出场价 → None（不得拿最后价外推）
    assert mod.forward_return([(0.0, 100.0)], 0.0, 1.0) is None


def test_forward_return_rejects_stale_exit():
    mod = _mod()
    # 目标 +1h，但唯一未来报价在 5 天后 → 超容忍窗口，跳过
    series = [(0.0, 100.0), (5 * 86400.0, 200.0)]
    assert mod.forward_return(series, 0.0, 1.0) is None


# ------------------------------------------------------------------ σ 口径
def test_zscore_uses_prior_samples_only():
    mod = _mod()
    prior = [1.0, 2.0, 3.0]
    z = mod.zscore(9.0, prior, window=12, min_samples=3)
    assert z is not None and z == pytest.approx(9.0 / 1.0, rel=1e-6)
    # 历史不足 → None（不标准化，不伪造）
    assert mod.zscore(9.0, [1.0, 1.0], min_samples=3) is None
    # σ=0 → None
    assert mod.zscore(9.0, [2.0, 2.0, 2.0], min_samples=3) is None


# ------------------------------------------------------------------ 方向语义
def test_evaluate_events_policy_dominant_mapping():
    mod = _mod()
    events = [
        {
            "event_id": "nfp:2026-01-02",
            "event_type": "nfp",
            "release_at": "2026-01-02T13:30:00+00:00",
            "surprise_z": 1.2,
        }
    ]
    out = mod.evaluate_events(events, regime="policy_dominant")
    assert out[0]["direction"] == "short"  # 数据强 → 紧缩预期 → 风险资产承压
    assert out[0]["strength"] >= 0.75
    assert out[0]["open_block"] == "none"


# ------------------------------------------------------------------ 阈值网格
def _grid_rows():
    return [
        {"horizon_h": 24.0, "strength": 0.90, "direction": "short", "aligned": 0.02},
        {"horizon_h": 24.0, "strength": 0.90, "direction": "short", "aligned": -0.01},
        {"horizon_h": 24.0, "strength": 0.60, "direction": "long", "aligned": -0.03},
        {"horizon_h": 24.0, "strength": 0.55, "direction": "long", "aligned": 0.01},
    ]


def test_grid_coverage_accuracy_and_status():
    mod = _mod()
    result = mod.grid_calibrate(
        _grid_rows(),
        on_grid=(0.75,),
        close_grid=(0.85,),
        horizons=(24.0,),
        min_events=2,
    )
    assert result["status"] == "calibrated"
    horizon = result["horizons"][0]
    assert horizon["n_events"] == 4
    on = horizon["on_grid"][0]
    assert on["threshold"] == pytest.approx(0.75)
    assert on["covered"] == 2
    assert on["coverage"] == pytest.approx(0.5)
    assert on["accuracy"] == pytest.approx(0.5)
    assert on["false_block_rate"] == pytest.approx(0.5)
    close = horizon["close_grid"][0]
    assert close["covered"] == 2


def test_grid_insufficient_sample_status():
    mod = _mod()
    result = mod.grid_calibrate(
        _grid_rows()[:1],
        on_grid=(0.75,),
        close_grid=(0.85,),
        horizons=(24.0,),
        min_events=10,
    )
    assert result["status"] == "blocked_insufficient_data"
    assert result["horizons"][0]["n_events"] == 1


# ------------------------------------------------------------------ CLI 端到端
def _make_db(path: Path, *, events: int = 6) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE mm_metrics (timestamp INTEGER, sub_category TEXT, "
            "metric_name TEXT, metric_value REAL, source TEXT)"
        )
        base = 1767225600  # 2026-01-01T00:00:00Z
        rows = []
        for index in range(events):
            release_ts = base + index * 30 * 86400
            surprise = float(index + 1)
            rows.append((release_ts, "forexfactory", "us_nfp_surprise", surprise, "forexfactory"))
            # 信号日与次日各一个 SP500 报价（供 +24h 前向收益）
            rows.append((release_ts, "SP500", "value", 100.0 + index, "local"))
            rows.append((release_ts + 86400, "SP500", "value", 101.0 + index, "local"))
        conn.executemany(
            "INSERT INTO mm_metrics (timestamp, sub_category, metric_name, metric_value, source) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def test_cli_writes_report(tmp_path):
    mod = _mod()
    db = tmp_path / "snapshot.db"
    _make_db(db, events=6)
    out_json = tmp_path / "calib.json"
    out_md = tmp_path / "calib.md"
    code = mod.main(
        [
            "--db",
            str(db),
            "--out",
            str(out_json),
            "--out-md",
            str(out_md),
            "--min-events",
            "2",
            "--horizons",
            "24",
        ]
    )
    assert code == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["status"] == "calibrated"
    assert payload["inputs"]["events"] >= 2
    assert out_md.exists()


def test_cli_missing_db_returns_error(tmp_path):
    mod = _mod()
    code = mod.main(["--db", str(tmp_path / "missing.db"), "--out", str(tmp_path / "x.json")])
    assert code == 2
