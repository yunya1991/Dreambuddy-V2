"""超额收益标签（P0 标签口径）测试。

背景见 docs/DIAGNOSIS-29-M1训练效果与特征诊断-v0.1.md §4：
绝对收益标签混入样本期单边行情，训练目标应以同期超额收益替代。
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    # 29 域根目录含中文，非合法包名；与同目录既有测试一致（B-003 可审计豁免）
    sys.path.insert(0, str(BASE))  # noqa: guard-sys-path

from event_driven.abc_sample_builder import attach_excess_labels  # noqa: E402
from event_driven.m1_model import _labels  # noqa: E402

TS = "2026-01-01T10:00:00+00:00"


def _row(fwd: float, *, asset: str = "crypto_l1l2", ts: str = TS) -> dict:
    return {"ts": ts, "asset_class": asset, "forward_return_24h": fwd}


def test_same_direction_group_is_stripped_to_zero():
    """同小时同桶全为 +5%：组内均值等于自身，超额应约等于 0（漂移被剥离）。"""
    rows = [_row(0.05) for _ in range(4)]
    counts = attach_excess_labels(rows)
    assert counts.get("same_hour") == 4
    for row in rows:
        assert abs(row["forward_return_excess_24h"]) < 1e-9


def test_relative_signal_is_preserved():
    """组内相对强弱保留：+6% 与 0/0 同组，第一条超额为 +6%。"""
    rows = [_row(0.06), _row(0.0), _row(0.0)]
    attach_excess_labels(rows)
    assert abs(rows[0]["forward_return_excess_24h"] - 0.06) < 1e-9
    assert rows[0]["excess_base_kind_24h"] == "same_hour"


def test_small_group_falls_back_to_all_period():
    rows = [_row(0.03), _row(-0.01)]
    attach_excess_labels(rows)
    assert all(row["excess_base_kind_24h"] == "all_period" for row in rows)
    # 全期均值 = 0.01，两条超额符号相反
    assert rows[0]["forward_return_excess_24h"] > 0 > rows[1]["forward_return_excess_24h"]


def test_different_bucket_not_used_as_base():
    rows = [_row(0.05, asset="crypto_l1l2"), _row(0.05, asset="us_stock")]
    attach_excess_labels(rows)
    assert all(row["excess_base_kind_24h"] == "all_period" for row in rows)


def test_missing_label_skipped():
    rows = [{"ts": TS, "asset_class": "crypto_l1l2"}]
    attach_excess_labels(rows)
    assert "forward_return_excess_24h" not in rows[0]


def test_m1_label_mode_switch():
    row = {"forward_return_24h": 0.01, "forward_return_excess_24h": -0.01}
    assert _labels([row], "24h", "raw") == [1]
    assert _labels([row], "24h", "excess") == [0]
    # 缺超额字段时按 0 处理（不臆造为正）
    assert _labels([{"forward_return_24h": 0.01}], "24h", "excess") == [0]


def test_4h_channel_labels_excess():
    row = {"forward_return_4h": 0.02, "forward_return_excess_4h": -0.02}
    assert _labels([row], "4h", "raw") == [1]
    assert _labels([row], "4h", "excess") == [0]
