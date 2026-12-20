"""T1.1 RED：coin_ranker 纯函数单测（SPEC §5.3 / §5.6，AC-A2/A3）。

先跑必须全红（ModuleNotFoundError），实现后转绿。
"""

from __future__ import annotations

import pytest


# ── AC-A2①：重复调用稳定 ──────────────────────────────────────────────
def test_rank_is_deterministic_across_10_runs():
    from lib.coin_ranker import rank_coins

    coins = ["BTC", "ETH", "SOL", "UNI", "LINK", "ZEC", "HYPE"]
    v = {
        "BTC": 0.10,
        "ETH": 0.62,
        "SOL": 0.75,
        "UNI": 0.55,
        "LINK": 0.90,
        "ZEC": 0.94,
        "HYPE": -0.21,
    }
    tiers = dict.fromkeys(coins, "L0.5")

    first = rank_coins(coins, v, tiers)
    for _ in range(10):
        assert rank_coins(coins, v, tiers) == first


# ── AC-A2②：L1 低分必须排在 L0.5 高分之前（组间不比分数）────────────
def test_l1_low_score_beats_l05_high_score():
    from lib.coin_ranker import rank_coins

    coins = ["BTC", "ZEC"]
    v = {"BTC": 0.10, "ZEC": 0.94}
    tiers = {"BTC": "L1", "ZEC": "L0.5"}

    assert rank_coins(coins, v, tiers) == ["BTC", "ZEC"]


# ── AC-A2③：同组内 V 严格降序 ────────────────────────────────────────
def test_within_group_descending():
    from lib.coin_ranker import rank_coins

    coins = ["A", "B", "C"]
    v = {"A": 0.20, "B": 0.90, "C": 0.50}
    tiers = dict.fromkeys(coins, "L0.5")

    assert rank_coins(coins, v, tiers) == ["B", "C", "A"]


# ── AC-A2④：tier=None 组保持输入顺序 ─────────────────────────────────
def test_none_group_keeps_input_order():
    from lib.coin_ranker import rank_coins

    coins = ["BTC", "ETH", "SOL"]
    v = {"BTC": None, "ETH": None, "SOL": None}
    tiers = dict.fromkeys(coins)

    assert rank_coins(coins, v, tiers) == ["BTC", "ETH", "SOL"]


def test_none_group_always_last():
    from lib.coin_ranker import rank_coins

    coins = ["BTC", "ETH", "SOL"]
    v = {"BTC": None, "ETH": -0.9, "SOL": None}
    tiers = {"BTC": None, "ETH": "L0.5", "SOL": None}

    # 有值的 ETH 在前（即使 V 为负），无值组保持原序
    assert rank_coins(coins, v, tiers) == ["ETH", "BTC", "SOL"]


def test_all_four_tiers_ordered():
    from lib.coin_ranker import rank_coins

    coins = ["C_L3", "A_L1", "D_NONE", "B_L05"]
    v = {"C_L3": 0.99, "A_L1": 0.01, "D_NONE": None, "B_L05": 0.99}
    tiers = {"C_L3": "L3", "A_L1": "L1", "D_NONE": None, "B_L05": "L0.5"}

    assert rank_coins(coins, v, tiers) == ["A_L1", "B_L05", "C_L3", "D_NONE"]


# ── AC-A3：k_coin 边界 0.8 / 1.2 ──────────────────────────────────────
@pytest.mark.parametrize(
    "v,expected",
    [
        (1.0, 1.2),
        (-1.0, 0.8),
        (0.0, 1.0),
        (0.5, 1.1),
        (2.0, 1.2),  # 越界夹紧
        (-2.0, 0.8),
    ],
)
def test_budget_multiplier_bounds(v, expected):
    from lib.coin_ranker import budget_multiplier

    assert budget_multiplier(v, k_class=1.0) == pytest.approx(expected, abs=1e-9)


def test_budget_multiplier_none_v_is_neutral():
    from lib.coin_ranker import budget_multiplier

    assert budget_multiplier(None, k_class=1.0) == pytest.approx(1.0)


def test_budget_multiplier_includes_k_class_and_global():
    from lib.coin_ranker import budget_multiplier

    # (1 + 0.2*0.5) * 1.2167 * 0.7
    assert budget_multiplier(0.5, k_class=1.2167, k_global=0.7) == pytest.approx(
        1.1 * 1.2167 * 0.7, abs=1e-9
    )


# ── §5.6：整体高估收缩 ────────────────────────────────────────────────
def test_overall_guard_triggers_below_threshold():
    from lib.coin_ranker import overall_guard

    k, codes = overall_guard({"A": -0.4, "B": -0.3, "C": -0.25})
    assert k == pytest.approx(0.7)
    assert "overall_expensive" in codes


def test_overall_guard_not_triggered_above_threshold():
    from lib.coin_ranker import overall_guard

    k, codes = overall_guard({"A": -0.1, "B": -0.2, "C": 0.1})
    assert k == pytest.approx(1.0)
    assert "overall_expensive" not in codes


def test_overall_guard_requires_three_valued_coins():
    from lib.coin_ranker import overall_guard

    # 只有 2 个有值：不触发，且记 insufficient_for_mean
    k, codes = overall_guard({"A": -0.9, "B": -0.9, "C": None})
    assert k == pytest.approx(1.0)
    assert "insufficient_for_mean" in codes


# ── AC-A22：签名不得接受 tech_conf ────────────────────────────────────
def test_ranker_api_has_no_tech_conf():
    import inspect

    from lib import coin_ranker

    for fn_name in ("rank_coins", "budget_multiplier"):
        sig = inspect.signature(getattr(coin_ranker, fn_name))
        assert "tech_conf" not in sig.parameters, f"{fn_name} 不得接受 tech_conf（AC-A22）"
