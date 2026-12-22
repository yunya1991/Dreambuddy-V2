"""test_veto_shadow.py — veto 级影子对照（规则 vs 模型）纯函数契约。

背景（SPEC-29 §7.2 / REVIEW 赛道层 P0）：
    只看方向 Brier 不够。需要在 shadow 阶段记录「规则/模型各自会拦哪一边」，
    再用事后收益算拦截胜率、误拦率、误平成本，才能回答「模型是否真的优于规则」。

契约：
    * ``decide`` 只产出布尔意图，不改任何真实状态；
    * 规则：门禁方向 = 方向，强度 ≥ on 才拦反向仓，强度 ≥ close_on 才平反向仓；
    * 模型：p_up 越过 0.5±margin 才拦，越过 0.5±close_margin 才平；
    * ``compare`` 在给定事后收益下汇总 rule/model/both/either 四套策略。
"""

from __future__ import annotations

from event_driven.veto_shadow import compare, decide


def _record(*, rule_direction, rule_strength, p_up, forward_return, close_cost=0.001):
    return {
        "rule_direction": rule_direction,
        "rule_strength": rule_strength,
        "p_up": p_up,
        "forward_return": forward_return,
        "close_cost": close_cost,
    }


def test_rule_blocks_opposite_side_above_on_only():
    long = decide("crypto_l1l2", rule_direction="long", rule_strength=0.80, p_up=0.50)
    assert long["rule"]["block_short"] is True
    assert long["rule"]["block_long"] is False
    # 0.80 < 0.85 → 不到平仓档
    assert long["rule"]["close_short"] is False

    strong = decide("crypto_l1l2", rule_direction="long", rule_strength=0.90, p_up=0.50)
    assert strong["rule"]["close_short"] is True

    short = decide("crypto_l1l2", rule_direction="short", rule_strength=0.80, p_up=0.50)
    assert short["rule"]["block_long"] is True
    assert short["rule"]["block_short"] is False


def test_model_uses_probability_margins():
    low = decide("crypto_l1l2", rule_direction="long", rule_strength=0.40, p_up=0.30)
    assert low["model"]["direction"] == "short"
    assert low["model"]["block_long"] is True
    assert low["model"]["close_long"] is True
    assert low["model"]["block_short"] is False

    neutral = decide("crypto_l1l2", rule_direction="long", rule_strength=0.40, p_up=0.52)
    assert neutral["model"]["block_long"] is False
    assert neutral["model"]["block_short"] is False
    assert neutral["model"]["close_long"] is False

    high = decide("crypto_l1l2", rule_direction="long", rule_strength=0.40, p_up=0.70)
    assert high["model"]["block_short"] is True
    assert high["model"]["close_short"] is True


def test_compare_reports_hit_rate_false_block_and_close_cost():
    rows = [
        # 规则 long → 拦空；价格下跌，做空本可获利 → 规则误拦
        _record(rule_direction="long", rule_strength=0.80, p_up=0.30, forward_return=-0.02),
        # 规则 long → 拦空；价格上涨，做空会亏 → 规则拦对
        _record(rule_direction="long", rule_strength=0.80, p_up=0.70, forward_return=0.03),
        # 规则 short → 拦多；价格下跌，做多会亏 → 规则拦对
        _record(rule_direction="short", rule_strength=0.90, p_up=0.30, forward_return=-0.01),
    ]
    out = compare(rows)
    rule = out["policies"]["rule"]
    assert rule["block"]["n"] == 3
    assert rule["block"]["hits"] == 2
    assert round(rule["block"]["hit_rate"], 4) == round(2 / 3, 4)
    assert round(rule["block"]["false_block_rate"], 4) == round(1 / 3, 4)
    assert rule["block"]["avg_saved"] == 0.02  # (0.03 + 0.01) / 2
    assert rule["block"]["avg_missed"] == 0.02

    # third row strength 0.9 ≥ close_on → 规则平多，且事后下跌，平对了
    assert rule["close"]["n"] == 1
    assert rule["close"]["hits"] == 1
    assert rule["close"]["cost_paid"] == 0.001
    assert round(rule["close"]["net_after_cost"], 6) == round(0.01 - 0.001, 6)

    model = out["policies"]["model"]
    # 第一行 p=0.30 拦多（对，价格跌）；第二行 p=0.70 拦空（对，价涨）；第三行 p=0.30 拦多（对）
    assert model["block"]["n"] == 3
    assert model["block"]["hits"] == 3

    both = out["policies"]["both"]
    either = out["policies"]["either"]
    assert both["block"]["n"] <= either["block"]["n"]
    assert out["n_rows"] == 3


def test_compare_empty_rows_is_safe():
    out = compare([])
    assert out["n_rows"] == 0
    for policy in ("rule", "model", "both", "either"):
        assert out["policies"][policy]["block"]["n"] == 0
        assert out["policies"][policy]["close"]["n"] == 0


def _block_records(count: int, *, hit: float, block_size: int = 30) -> list[dict]:
    """构造 count 条记录：**每 block_size 条**内 hit 比例「拦对」（预测多头 + 价格上涨）。"""
    rows: list[dict] = []
    for start in range(0, count, block_size):
        size = min(block_size, count - start)
        win = int(round(size * hit))
        for index in range(size):
            rows.append(
                _record(
                    rule_direction="long",
                    rule_strength=0.80,
                    p_up=0.60,
                    forward_return=0.01 if index < win else -0.01,
                )
            )
    return rows


def test_block_stability_passes_on_consecutive_tail_blocks():
    from event_driven.veto_shadow import block_stability

    rows = _block_records(180, hit=0.65)  # 6 块 × 30 条，每块 n=30 达标
    report = block_stability(rows, blocks=6)
    assert report["passed"] is True
    assert report["consecutive_passed"] == 6
    assert all(item["passed"] for item in report["per_block"])


def test_block_stability_fails_when_tail_block_breaks():
    from event_driven.veto_shadow import block_stability

    # 前 4 块达标，尾部 2 块崩掉 → 尾部连续只算 0
    rows = _block_records(120, hit=0.70) + _block_records(60, hit=0.30)
    report = block_stability(rows, blocks=6)
    assert report["passed"] is False
    assert report["consecutive_passed"] == 0


def test_block_stability_passes_on_two_consecutive_blocks():
    from event_driven.veto_shadow import block_stability

    # 2026-12-23 门槛降为 2：最后 2 块达标（前面崩）即可放行
    rows = _block_records(60, hit=0.30) + _block_records(60, hit=0.70)
    report = block_stability(rows, blocks=4)
    assert report["consecutive_passed"] == 2
    assert report["passed"] is True


def test_block_stability_fails_with_single_tail_block():
    from event_driven.veto_shadow import block_stability

    # 仅最后 1 块达标 → 连续 1 < 2，不放行
    rows = _block_records(90, hit=0.30) + _block_records(30, hit=0.70)
    report = block_stability(rows, blocks=4)
    assert report["consecutive_passed"] == 1
    assert report["passed"] is False


def test_block_stability_empty_records_fails_closed():
    from event_driven.veto_shadow import block_stability

    report = block_stability([], blocks=6)
    assert report["passed"] is False
    assert report["consecutive_passed"] == 0
