"""G-11 分事件半衰期 + 时间止损 + 反转退出单元测试。

口径（可计算代理 §5）：
    * 半衰期按事件类型配置（monetary 72h / geopolitical 24h / …），未知回退默认；
    * 时间止损独立于 strength：超过止损窗即使强度仍高也退出；
    * 反向信号 ≥ off 视为反转退出（不能靠 hold 续命）；
    * 所有配置可注入，缺失走默认（FAIL-OPEN）。

本文件为 RED 阶段：分类型配置/时间止损不存在时失败。
"""

from __future__ import annotations  # noqa: I001

from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.direction_strength as m

    return m


def _target(direction="short", strength=1.0, event_ids=("E1",)):
    from event_driven.news_event_source import NewsTarget

    return NewsTarget(
        asset_class="crypto_l1l2",
        direction=direction,
        strength=strength,
        score=-strength if direction == "short" else strength,
        heat=1.0,
        symbols=("BTC",),
        event_ids=event_ids,
    )


def _prev(direction="short", hours_ago=12.0, event_ids=("E1",), elapsed=0.0):
    moment = NOW - timedelta(hours=hours_ago)
    return {
        "state": "active",
        "updated_at": moment.isoformat(),
        "active_since": moment.isoformat(),
        "active_direction": direction,
        "targets": [
            {
                "asset_class": "crypto_l1l2",
                "direction": direction,
                "event_ids": list(event_ids),
                "pulse": {"elapsed_h": elapsed},
            }
        ],
    }


# ================================================================
# A. 半衰期表
# ================================================================


def test_half_life_table():
    m = _mod()
    assert m.half_life_for("monetary_policy") == 72.0
    assert m.half_life_for("geopolitical_conflict") == 24.0
    assert m.half_life_for("unknown_type") == m.DEFAULT_HALF_LIFE_H


def test_half_life_table_overridable():
    m = _mod()
    assert m.half_life_for("custom", overrides={"custom": 5.0}) == 5.0


def test_per_event_decay_differs_in_evaluate():
    m = _mod()
    ds = m.DirectionStrength()
    monetary = ds.evaluate(
        {"crypto_l1l2": _target()},
        previous=_prev(hours_ago=2.0),
        now=NOW,
        event_types={"crypto_l1l2": "monetary_policy"},
    )
    geo = ds.evaluate(
        {"crypto_l1l2": _target()},
        previous=_prev(hours_ago=2.0),
        now=NOW,
        event_types={"crypto_l1l2": "geopolitical_conflict"},
    )
    assert monetary.classes[0].strength > geo.classes[0].strength
    assert monetary.classes[0].half_life_h == 72.0
    assert geo.classes[0].half_life_h == 24.0


# ================================================================
# B. 时间止损
# ================================================================


def test_time_stop_independent_of_strength():
    m = _mod()
    ds = m.DirectionStrength(half_life_by_event={"x": 720.0}, time_stop_by_event={"x": 120.0})
    ev = ds.evaluate(
        {"crypto_l1l2": _target()},
        previous=_prev(hours_ago=150.0),
        now=NOW,
        event_types={"crypto_l1l2": "x"},
    )
    # 半衰期很长 → 衰减后强度仍高，但已超时间止损 → 退出
    assert ev.state == "inactive"
    assert ev.classes == ()


def test_time_stop_does_not_fire_before_window():
    m = _mod()
    ds = m.DirectionStrength(half_life_by_event={"x": 720.0}, time_stop_by_event={"x": 200.0})
    ev = ds.evaluate(
        {"crypto_l1l2": _target()},
        previous=_prev(hours_ago=150.0),
        now=NOW,
        event_types={"crypto_l1l2": "x"},
    )
    assert ev.state == "active"


# ================================================================
# C. 反转退出
# ================================================================


def test_reversal_exits_active_streak():
    m = _mod()
    ds = m.DirectionStrength()
    ev = ds.evaluate(
        {"crypto_l1l2": _target(direction="long", strength=0.9, event_ids=("E2",))},
        previous=_prev(direction="short", hours_ago=1.0),
        now=NOW,
    )
    assert ev.state in {"inactive", "active"}
    # 反向且旧方向不再有 ≥off 信号 → 旧 streak 结束
    assert ev.active_direction in {None, "long"}
    assert ev.state != "hold"
