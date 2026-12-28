"""v15_metrics：14-V15 链路日志（margin_util / 信号闸门结局 / 加仓网格缺口）。"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
# 理由：15-监控告警系统 目录名以数字开头非合法包名，测试需按路径导入同级 exporter 包
sys.path.insert(0, str(BASE))  # noqa: guard-sys-path

from exporter.business_metrics_exporter import Collector, _v15_chain_path  # noqa: E402


def _write_chain(tmp_path: Path, rows: list[dict]) -> Path:
    monitor = tmp_path / "14-V15经典马丁策略/data/monitor"
    monitor.mkdir(parents=True, exist_ok=True)
    path = monitor / f"chain_{datetime.now().strftime('%Y%m%d')}.jsonl"
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    return path


def _rec(equity: float, util: float, outcomes: list[str], grid: dict, gap: int) -> dict:
    return {
        "ts": "2026-12-28 19:55:10",
        "equity": equity,
        "used_margin": round(equity * util, 2),
        "avail": 59.52,
        "margin_util": util,
        "positions": ["BTC", "ETH"],
        "grid": grid,
        "grid_gap": gap,
        "coins": [{"c": f"C{i}", "outcome": o} for i, o in enumerate(outcomes)],
    }


def _collector(tmp_path: Path) -> Collector:
    return Collector(tmp_path, BASE / "config/monitoring.yaml", BASE / "config/domains.yaml")


def test_v15_metrics_absent_file(tmp_path: Path) -> None:
    text = "\n".join(_collector(tmp_path).v15_metrics())
    assert "dreambuddy_v15_chain_present 0" in text
    assert "dreambuddy_v15_grid_gap 0" in text


def test_v15_metrics_snapshot_and_gates(tmp_path: Path) -> None:
    grid = {
        "BTC": {"expected": 4, "actual": 4, "missing": 1, "orphan": 0, "dup": 0},
        "ETH": {"expected": 3, "actual": 1, "missing": 0, "orphan": 2, "dup": 0},
    }
    _write_chain(
        tmp_path,
        [
            _rec(665.61, 0.9115, ["blocked_max_positions", "wait"], grid, 3),
            _rec(669.08, 0.9123, ["opened", "wait"], grid, 3),
        ],
    )
    text = "\n".join(_collector(tmp_path).v15_metrics())

    assert "dreambuddy_v15_chain_present 1" in text
    # 快照取最后一行
    assert "dreambuddy_v15_equity 669.08" in text
    assert "dreambuddy_v15_margin_util 0.9123" in text
    assert "dreambuddy_v15_positions 2" in text
    # 闸门结局按当日累计
    assert 'dreambuddy_v15_signal_total{outcome="blocked_max_positions"} 1' in text
    assert 'dreambuddy_v15_signal_total{outcome="opened"} 1' in text
    assert 'dreambuddy_v15_signal_total{outcome="wait"} 2' in text
    # 网格 应挂/实挂/缺口（含逐币）
    assert "dreambuddy_v15_grid_tiers_expected_total 7" in text
    assert "dreambuddy_v15_grid_tiers_actual_total 5" in text
    assert "dreambuddy_v15_grid_gap 3" in text
    assert 'dreambuddy_v15_grid_coin_gap{coin="BTC"} 1' in text
    assert 'dreambuddy_v15_grid_coin_gap{coin="ETH"} 2' in text


def test_v15_metrics_gap_fallback_without_grid_gap_field(tmp_path: Path) -> None:
    grid = {"BTC": {"expected": 2, "actual": 1, "missing": 1, "orphan": 0, "dup": 0}}
    rec = _rec(600.0, 0.5, ["wait"], grid, 0)
    rec.pop("grid_gap")  # 老记录没有该字段 → 按逐币缺口求和
    _write_chain(tmp_path, [rec])
    text = "\n".join(_collector(tmp_path).v15_metrics())
    assert "dreambuddy_v15_grid_gap 1" in text


def test_v15_chain_path_prefers_today(tmp_path: Path) -> None:
    assert _v15_chain_path(tmp_path) is None
    path = _write_chain(tmp_path, [_rec(1.0, 0.1, ["wait"], {}, 0)])
    assert _v15_chain_path(tmp_path) == path
