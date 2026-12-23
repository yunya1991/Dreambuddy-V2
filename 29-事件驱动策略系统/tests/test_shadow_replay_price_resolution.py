"""价格分辨率回归测试：``scripts.shadow_replay.load_price_series`` 的尾段/头段拼接。

背景：24h 标签长期由日线 bar 锚定（同日同类别组内收益唯一值比例仅 0.30，低于
0.50 拒训线）。回填 1H 后加载器必须做到两件事，否则不是丢分辨率就是丢早期样本：

1. **分辨率优先**：小时线与日线都「足够新」时选小时线作尾段；
2. **头段拼接**：小时线覆盖起点之前的早期日线点要拼回头部（不丢 2023 年样本）；
3. **陈旧回退**：小时线落后超过 ``FRESH_TOL`` 时退回最新日线源，不用陈旧小时线冒充最新。
"""

from __future__ import annotations

import csv
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
_spec = importlib.util.spec_from_file_location(
    "shadow_replay_loader", _SCRIPTS / "shadow_replay.py"
)
replay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(replay)  # type: ignore[union-attr]


def _write(path, points: list[tuple[datetime, float]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for moment, close in points:
            stamp = moment.isoformat(sep=" ")
            writer.writerow([stamp, close, close, close, close, 1.0])


def _hours(end: datetime, count: int, start_price: float = 100.0):
    return [
        (end - timedelta(hours=count - 1 - index), start_price + index * 0.01)
        for index in range(count)
    ]


def _days(end: datetime, count: int, start_price: float = 50.0):
    return [
        (end - timedelta(days=count - 1 - index), start_price + index * 0.1)
        for index in range(count)
    ]


def _install(monkeypatch, tmp_path, *, hourly: list, daily: list) -> None:
    monkeypatch.setattr(replay, "KLINE_DIR", tmp_path)
    monkeypatch.setattr(replay, "DB_PATH", tmp_path / "missing.db")
    monkeypatch.setattr(replay, "BUCKET_LEADER", {"us_stock": "TEST"})
    monkeypatch.setattr(replay, "BUCKET_DB_SOURCES", {})
    monkeypatch.setattr(replay, "NO_PRICE_BUCKETS", set())
    if hourly:
        _write(tmp_path / "TEST_1H.csv", hourly)
    if daily:
        _write(tmp_path / "TEST_1D.csv", daily)


def test_prefers_hourly_and_stitches_earlier_daily_head(monkeypatch, tmp_path):
    now = datetime(2026, 12, 23, 10, tzinfo=timezone.utc)
    hourly = _hours(now, 48, start_price=200.0)
    daily = _days(now, 400, start_price=100.0)  # 头部更早、分辨率更粗
    _install(monkeypatch, tmp_path, hourly=hourly, daily=daily)

    series, missing = replay.load_price_series()

    assert missing == []
    points = series["us_stock"]
    assert points[0][0] == daily[0][0], "早期日线头段必须保留"
    tail = [moment for moment, _ in points[-2:]]
    assert (tail[1] - tail[0]) == timedelta(hours=1), "尾段应为小时级"
    assert points[-1][1] == hourly[-1][1], "尾段收盘价应来自小时线"


def test_falls_back_to_daily_when_hourly_is_stale(monkeypatch, tmp_path):
    now = datetime(2026, 12, 23, 10, tzinfo=timezone.utc)
    stale_hourly = _hours(now - timedelta(days=30), 48, start_price=200.0)
    fresh_daily = _days(now, 400, start_price=100.0)
    _install(monkeypatch, tmp_path, hourly=stale_hourly, daily=fresh_daily)

    series, _ = replay.load_price_series()

    points = series["us_stock"]
    tail = [moment for moment, _ in points[-2:]]
    assert (tail[1] - tail[0]) == timedelta(days=1), "陈旧小时线不得冒充最新尾段"
    assert points[-1][0] >= now - timedelta(days=1)
