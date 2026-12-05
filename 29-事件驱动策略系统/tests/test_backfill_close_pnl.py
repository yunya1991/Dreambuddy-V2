"""G-12 平仓收益回填脚本测试（scripts/backfill_close_pnl.py）。

口径：
    * 只按 54 K 线 PIT 取价，缺价跳过、不插值；
    * ``would_be_pnl`` >0 表示平仓方向正确（做多平仓后下跌 / 做空平仓后上涨）；
    * shadow 记录无成交价时用平仓时刻覆盖 K 线收盘作参考价；
    * 回填幂等，dry-run 不落盘。
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

HOUR = 3600
BASE = 1_800_000_000 - (1_800_000_000 % HOUR)


def _mod():
    path = Path(__file__).resolve().parents[1] / "scripts" / "backfill_close_pnl.py"
    spec = importlib.util.spec_from_file_location("backfill_close_pnl", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _series(n: int = 30) -> list[tuple[int, float]]:
    return [(BASE + i * HOUR, 100.0 + i) for i in range(n)]


def test_normalize_symbol_variants():
    mod = _mod()
    assert mod.normalize_symbol("BTC-USDT-SWAP") == "BTC"
    assert mod.normalize_symbol("ETH/USDT") == "ETH"
    assert mod.normalize_symbol("SOLUSDT") == "SOL"
    assert mod.normalize_symbol("") == ""


def test_backfill_live_long_marks_close_benefit():
    mod = _mod()
    record = {
        "ts": _iso(BASE),
        "symbol": "BTC-USDT-SWAP",
        "pos_side": "long",
        "close_px": 100.0,
    }
    out = mod.backfill_record(record, hourly_loader=lambda _s, _d: _series())

    assert out["px_1h_later"] == 101.0
    assert out["px_4h_later"] == 104.0
    assert out["px_24h_later"] == 124.0
    # 平多后价格上涨 → 平仓方向错误，反事实收益为负
    assert out["would_be_pnl"] == -0.24
    assert out["would_be_pnl_horizon_h"] == 24
    assert out["pnl_source"]


def test_backfill_short_close_benefit_positive_on_rise():
    mod = _mod()
    record = {
        "ts": _iso(BASE),
        "symbol": "BTC-USDT-SWAP",
        "pos_side": "short",
        "close_px": 100.0,
    }
    out = mod.backfill_record(record, hourly_loader=lambda _s, _d: _series())
    assert out["would_be_pnl"] == 0.24


def test_backfill_shadow_uses_price_at_decision():
    mod = _mod()
    record = {"ts": _iso(BASE), "symbol": "ETH-USDT-SWAP", "pos_side": "long", "shadow": True}
    out = mod.backfill_record(record, hourly_loader=lambda _s, _d: _series())
    assert out["px_at_close"] == 100.0
    assert out["would_be_pnl"] == -0.24


def test_missing_prices_leave_none():
    mod = _mod()
    record = {"ts": _iso(BASE), "symbol": "DOGE-USDT-SWAP", "pos_side": "long"}
    out = mod.backfill_record(record, hourly_loader=lambda _s, _d: [])
    assert out.get("would_be_pnl") is None
    assert out.get("px_1h_later") is None


def test_backfill_is_idempotent_without_force():
    mod = _mod()
    record = {
        "ts": _iso(BASE),
        "symbol": "BTC-USDT-SWAP",
        "pos_side": "long",
        "close_px": 100.0,
        "would_be_pnl": 0.5,
    }
    out = mod.backfill_record(record, hourly_loader=lambda _s, _d: _series())
    assert out["would_be_pnl"] == 0.5


def test_backfill_file_writes_and_dry_run_skips(tmp_path):
    mod = _mod()
    path = tmp_path / "closes.jsonl"
    record = {"ts": _iso(BASE), "symbol": "BTC-USDT-SWAP", "pos_side": "long", "close_px": 100.0}
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    stats = mod.backfill_file(
        path, hourly_loader=lambda _s, _d: _series(), daily_loader=lambda _s, _d: []
    )
    assert stats["filled"] == 1
    written = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert written["would_be_pnl"] == -0.24

    # 再次运行：已回填 → 不重复计数
    stats2 = mod.backfill_file(
        path, hourly_loader=lambda _s, _d: _series(), daily_loader=lambda _s, _d: []
    )
    assert stats2["filled"] == 0

    dry = tmp_path / "dry.jsonl"
    dry.write_text(json.dumps(record) + "\n", encoding="utf-8")
    mod.backfill_file(
        dry,
        dry_run=True,
        hourly_loader=lambda _s, _d: _series(),
        daily_loader=lambda _s, _d: [],
    )
    assert "would_be_pnl" not in json.loads(dry.read_text(encoding="utf-8").splitlines()[0])
