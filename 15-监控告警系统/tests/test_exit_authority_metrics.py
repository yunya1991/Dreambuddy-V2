"""exit_authority_metrics：22 离场权威修复面的只读观测。

覆盖本轮修复的静默失效模式：
- 真实 ATR「看似启用实则一直 0.02」→ atr_source 分布 + fallback 归因；
- 平仓执行失败（风险未释放）与费用 join 缺失；
- 保本 guard 失效（多/空双向，从 state 直接探针）。
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from exporter.business_metrics_exporter import Collector  # noqa: E402


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _collector(repo: Path) -> Collector:
    collector = Collector.__new__(Collector)
    collector.repo = repo
    return collector


def _write(repo: Path, rows: list[dict], state: dict) -> None:
    audit_dir = repo / "22-执行引擎中心/audit"
    runtime_dir = repo / "22-执行引擎中心/runtime"
    audit_dir.mkdir(parents=True, exist_ok=True)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / "exit_authority.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    (runtime_dir / "exit_authority_state.json").write_text(json.dumps(state), encoding="utf-8")


def test_exit_authority_metrics_end_to_end(tmp_path: Path) -> None:
    now = time.time()
    rows = [
        {
            "ts": _iso(now - 30),
            "event": "summary",
            "positions": 2,
            "decisions": 2,
            "live": True,
            "real_atr_enabled": True,
        },
        {
            "ts": _iso(now - 100),
            "event": "decision",
            "action": "close",
            "executed": True,
            "atr_source": "okx_4h_atr14_sma",
            "net_pnl_after_fee": -0.5,
        },
        {
            "ts": _iso(now - 90),
            "event": "decision",
            "action": "close",
            "executed": True,
            "atr_source": "default_constant_2pct",
            "net_pnl_after_fee": None,
        },
        {
            "ts": _iso(now - 80),
            "event": "decision",
            "action": "reduce",
            "executed": False,
            "atr_source": "default_constant_2pct",
        },
        {"ts": _iso(now - 70), "event": "atr_fallback", "reason": "http_error:Timeout"},
        {"ts": _iso(now - 60), "event": "atr_fallback", "reason": "insufficient_candles"},
        # 超过 1h 窗口的旧决策不应计入
        {"ts": _iso(now - 7200), "event": "decision", "action": "close", "executed": True},
    ]
    state = {
        "positions": {
            "ARB-USDT-SWAP|long": {
                "entry_price": 100.0,
                "trailing_armed": True,
                "trailing_stop_price": 104.0,
                "atr_pct": 0.013,
                "atr_source": "okx_4h_atr14_sma",
            },
            # 多头止损价低于入场价 → 保本违规
            "UNI-USDT-SWAP|long": {
                "entry_price": 100.0,
                "trailing_armed": True,
                "trailing_stop_price": 99.5,
                "atr_pct": 0.02,
                "atr_source": "default_constant_2pct",
            },
            # 空头止损价高于入场价 → 保本违规
            "BTC-USDT-SWAP|short": {
                "entry_price": 100.0,
                "trailing_armed": True,
                "trailing_stop_price": 101.0,
                "atr_pct": 0.02,
                "atr_source": "default_constant_2pct",
            },
        }
    }
    _write(tmp_path, rows, state)

    out = "\n".join(_collector(tmp_path).exit_authority_metrics())

    assert "dreambuddy_exit_authority_real_atr_enabled 1" in out
    assert "dreambuddy_exit_authority_live 1" in out
    assert "dreambuddy_exit_authority_decisions_1h 3" in out  # 旧决策被窗口排除
    assert "dreambuddy_exit_authority_close_failed_1h 1" in out
    assert "dreambuddy_exit_close_total_1h 2" in out
    assert "dreambuddy_exit_close_fee_missing_1h 1" in out
    assert 'dreambuddy_exit_atr_source_1h{source="okx_4h_atr14_sma"} 1' in out
    assert 'dreambuddy_exit_atr_source_1h{source="default_constant_2pct"} 2' in out
    assert "dreambuddy_exit_atr_real_ratio_1h 0.3333" in out
    assert 'dreambuddy_exit_atr_fallback_1h{reason="http_error:Timeout"} 1' in out
    assert 'dreambuddy_exit_atr_fallback_1h{reason="insufficient_candles"} 1' in out
    assert "dreambuddy_exit_breakeven_violation 2" in out
    assert "dreambuddy_exit_positions_trailing_armed 3" in out
    assert 'inst_id="ARB-USDT-SWAP",source="okx_4h_atr14_sma"} 0.013' in out


def test_exit_authority_close_failed_ignores_skipped_decisions(tmp_path: Path) -> None:
    """锁存去重和不足一手均未提交失败，不应触发 P0。"""
    now = time.time()
    rows = [
        {
            "ts": _iso(now - 30),
            "event": "decision",
            "action": "reduce",
            "executed": False,
            "skipped": "signal_latched",
        },
        {
            "ts": _iso(now - 20),
            "event": "decision",
            "action": "reduce",
            "executed": False,
            "skipped": "below_lot_size",
            "reason_code": "SZ_BELOW_LOT_SIZE",
        },
    ]
    _write(tmp_path, rows, {})

    out = "\n".join(_collector(tmp_path).exit_authority_metrics())

    assert "dreambuddy_exit_authority_close_failed_1h 0" in out


def test_empty_inputs_fail_open_and_no_ratio_without_samples(tmp_path: Path) -> None:
    """无 audit/state 文件：FAIL-OPEN 输出基线，且无样本时不输出比率（防误报）。"""
    out = "\n".join(_collector(tmp_path).exit_authority_metrics())
    assert "dreambuddy_exit_authority_heartbeat_age_seconds 86400" in out
    assert "dreambuddy_exit_authority_real_atr_enabled 0" in out
    assert "dreambuddy_exit_atr_real_ratio_1h" not in out
    assert "dreambuddy_exit_breakeven_violation 0" in out
