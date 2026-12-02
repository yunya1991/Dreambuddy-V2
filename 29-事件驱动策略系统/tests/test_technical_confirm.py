"""技术确认过滤器测试：事件后首根 bar 入场、MA20/量能、PIT 与门禁口径。"""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
for path in (BASE, BASE / "scripts" / "experiments"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from event_driven.technical_confirm import confirm_event  # noqa: E402

_SCRIPT = BASE / "scripts" / "experiments" / "exp_29_technical_confirm.py"
_UTC = timezone.utc


def _module():
    spec = importlib.util.spec_from_file_location("exp_29_technical_confirm", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _series(n: int = 120, price: float = 100.0, volume: float = 10.0):
    start = datetime(2026, 1, 1, tzinfo=_UTC)
    times = [start + timedelta(hours=i) for i in range(n)]
    closes = [price] * n
    volumes = [volume] * n
    return times, closes, volumes


def test_entry_is_first_bar_after_event():
    times, closes, volumes = _series()
    t0 = times[50]
    closes[50] = 90.0
    closes[51] = 105.0
    volumes[51] = 20.0
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["available"] is True
    assert result["entry_ts"] == times[51].isoformat()
    assert result["confirmed"] is True


def test_volume_confirmation_requires_expansion():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[50] = 105.0
    volumes[50] = 10.0  # 1.0x，不足 1.5x
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["available"] is True
    assert result["vol_ratio"] == 1.0
    assert result["confirmed"] is False


def test_short_confirmation_requires_below_ma():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[50] = 95.0
    volumes[50] = 20.0
    assert (
        confirm_event("crypto_l1l2", t0, -1, series=(times, closes, volumes))["confirmed"] is True
    )
    assert (
        confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))["confirmed"] is False
    )


def test_forward_return_uses_entry_to_horizon_end():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[50] = 100.0
    closes[53] = 102.0
    closes[54] = 200.0
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["exit_ts"] == times[53].isoformat()
    assert round(result["forward_return"], 6) == 0.02


def test_no_post_event_bar_is_unavailable():
    times, closes, volumes = _series()
    t0 = times[-1] + timedelta(minutes=30)
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["available"] is False
    assert result["confirmed"] is False


def test_insufficient_history_is_unavailable():
    times, closes, volumes = _series()
    result = confirm_event("crypto_l1l2", times[5], 1, series=(times, closes, volumes))
    assert result["available"] is False


def test_unknown_bucket_fails_open():
    result = confirm_event("us_index", datetime(2026, 6, 1, tzinfo=_UTC), 1)
    assert result["available"] is False
    assert result["confirmed"] is False


def _record(ts: datetime, correct: bool, confirmed: bool, ret: float) -> dict:
    return {
        "ts": ts,
        "correct": correct,
        "confirmed": confirmed,
        "forward_return": ret if correct else -abs(ret),
    }


def test_gate_passes_when_confirmed_improves_hit_net_and_coverage():
    module = _module()
    start = datetime(2026, 1, 1, tzinfo=_UTC)
    records = []
    for index in range(400):
        confirmed = index % 5 < 2  # 40% 覆盖
        records.append(
            _record(
                start + timedelta(hours=index), correct=confirmed, confirmed=confirmed, ret=0.01
            )
        )
    report = module.run(records, (0.25, 0.50, 0.75, 1.00))
    assert report["gate"]["hit_gate_passed"] is True
    assert report["gate"]["net_ge_rule"] is True
    assert report["gate"]["coverage_gate_passed"] is True
    assert report["gate"]["passed"] is True


def test_gate_rejects_when_confirmed_net_below_rule():
    module = _module()
    start = datetime(2026, 1, 1, tzinfo=_UTC)
    records = []
    for index in range(400):
        confirmed = index % 5 < 2
        # 确认组全对但只有 40%，未确认组也全对 → 总净收益确认组更低
        records.append(
            _record(start + timedelta(hours=index), correct=True, confirmed=confirmed, ret=0.02)
        )
    report = module.run(records, (0.25, 0.50, 0.75, 1.00))
    assert report["gate"]["hit_gate_passed"] is False  # 命中率相同，不算提升
    assert report["gate"]["passed"] is False


def test_confirm_outputs_separate_impact_and_direction_flags():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[50] = 105.0
    closes[53] = 110.0
    volumes[50] = 20.0
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["impact_confirmed"] is True
    assert result["direction_confirmed"] is True
    assert result["market_direction"] == 1
    assert result["timing_ok"] is True
    assert result["confirmed"] is True


def test_confirm_outputs_market_direction_negative_on_adverse_move():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[50] = 105.0
    closes[53] = 95.0
    volumes[50] = 20.0
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["direction_confirmed"] is True
    assert result["market_direction"] == -1


def test_confirm_unavailable_resets_new_flags():
    result = confirm_event("us_index", datetime(2026, 6, 1, tzinfo=_UTC), 1)
    assert result["market_direction"] == 0
    assert result["impact_confirmed"] is False
    assert result["direction_confirmed"] is False
    assert result["timing_ok"] is False


def test_timing_rejects_late_entry_across_data_gap():
    times, closes, volumes = _series()
    # 制造 5 小时数据缺口：事件发生后下一根 bar 来得太晚（滞后 4.5h）。
    shifted = [
        time if index < 50 else time + timedelta(hours=4) for index, time in enumerate(times)
    ]
    t0 = shifted[49] + timedelta(minutes=30)
    closes[50] = 105.0
    volumes[50] = 20.0
    result = confirm_event("crypto_l1l2", t0, 1, horizon_h=6, series=(shifted, closes, volumes))
    assert result["available"] is True
    assert result["timing_ok"] is False
    # 时效只作为独立字段，不改变既有 confirmed 语义。
    assert result["confirmed"] is True


def test_timing_rejects_exhausted_pre_move():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[46] = 100.0
    closes[49] = 104.0  # 事件前 3h 已走 4% → 追高
    closes[50] = 104.0
    volumes[50] = 20.0
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["impact_confirmed"] is True
    assert result["timing_ok"] is False


def test_timing_ok_when_entry_prompt_and_not_exhausted():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[50] = 101.0
    volumes[50] = 20.0
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["timing_ok"] is True


def test_quality_weight_bounded_and_rewards_confirmation():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[50] = 101.0
    closes[51] = closes[52] = closes[53] = 101.0
    volumes[50] = 20.0
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert 0.0 <= result["quality_weight"] <= 1.0
    assert result["quality_weight"] > 0.8
    assert result["impact_score"] == 1.0
    assert result["direction_score"] == 1.0


def test_quality_weight_penalizes_wrong_direction():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[50] = 99.0
    closes[51] = closes[52] = closes[53] = 99.0
    volumes[50] = 20.0
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["direction_confirmed"] is False
    assert result["quality_weight"] <= 0.35


def test_quality_weight_penalizes_bad_timing():
    times, closes, volumes = _series()
    t0 = times[49] + timedelta(minutes=30)
    closes[46] = 100.0
    closes[49] = 104.0
    closes[50] = 104.0
    closes[51] = closes[52] = closes[53] = 104.0
    volumes[50] = 20.0
    result = confirm_event("crypto_l1l2", t0, 1, series=(times, closes, volumes))
    assert result["timing_ok"] is False
    assert result["quality_weight"] < 0.8
