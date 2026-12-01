"""预测市场历史回填分窗测试。

背景：Polymarket data-api 单请求 ``start``→``end`` 最多跨 15 天
（90d 一次请求实测 400: "'start' to 'end' must span at most 15 days"），
脚本必须把长窗口切成 ≤14 天的小窗口逐段回填。
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_prediction_market_history.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("pm_backfill_script", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_windows_split_90d_into_contiguous_14d_chunks():
    mod = _load_module()
    end = datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc)
    windows = mod._windows(90, end)

    assert len(windows) == 7  # 6×14 + 6
    assert windows[-1][1] == end
    assert windows[0][0] == end - timedelta(days=90)
    # 相邻窗口首尾相接，无空洞无重叠
    for prev, nxt in zip(windows, windows[1:], strict=False):
        assert prev[1] == nxt[0]
    # 每窗不超过平台上限 15 天
    for start, window_end in windows:
        assert window_end - start <= timedelta(days=15)


def test_windows_short_range_single_window():
    mod = _load_module()
    end = datetime(2026, 12, 1, tzinfo=timezone.utc)
    windows = mod._windows(7, end)

    assert windows == [(end - timedelta(days=7), end)]


def test_windows_30d_puts_remainder_in_last_window():
    mod = _load_module()
    end = datetime(2026, 12, 1, tzinfo=timezone.utc)
    windows = mod._windows(30, end)

    assert [w[1] - w[0] for w in windows] == [
        timedelta(days=2),
        timedelta(days=14),
        timedelta(days=14),
    ]
