"""荐币三组件单测（T3 五维打分 / 归一 / 门槛 / 配额）。

运行：python3 -m pytest 1-ARCHITECTURE/dreamos/tests/test_pick_ranking.py -q
"""

import importlib.util
import json
from pathlib import Path

import pytest

_MODULE_PATH = Path(__file__).resolve().parents[2] / "dreamos" / "cli" / "pick_ranking.py"


def _load():
    spec = importlib.util.spec_from_file_location("pick_ranking_for_test", _MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


pr = _load()


# ── 五维打分边界 ─────────────────────────────────────────────────
def test_macro_commodity_stagflation_is_two():
    assert pr.score_macro("commodity", {"quadrant": "stagflation"})[0] == 2


def test_macro_index_recession_is_zero():
    assert pr.score_macro("index", {"quadrant": "recession"})[0] == 0


def test_macro_missing_quadrant_is_none():
    score, reason = pr.score_macro("crypto", {})
    assert score is None and "缺失" in reason


def test_event_high_impact_is_zero():
    news = {"AMD": [{"date": "2026-12-22", "name": "财报", "impact": "高"}]}
    assert pr.score_event("AMD", news, False)[0] == 0


def test_event_quiet_is_one():
    assert pr.score_event("AMD", {"AMD": []}, False)[0] == 1


def test_event_no_snapshot_is_none():
    assert pr.score_event("AMD", {}, False)[0] is None


def test_sector_top_third_is_two():
    universe = {
        "commodity": [],
        "index": ["AAA", "BBB", "CCC", "DDD"],
        "us_stock": [],
        "crypto": [],
    }
    matrix = {
        "AAA": {"momentum_3m_pct": 30.0},
        "BBB": {"momentum_3m_pct": 20.0},
        "CCC": {"momentum_3m_pct": 10.0},
        "DDD": {"momentum_3m_pct": -5.0},
    }
    assert pr.score_sector("AAA", "index", matrix, universe)[0] == 2
    assert pr.score_sector("DDD", "index", matrix, universe)[0] == 0


def test_sector_missing_matrix_is_none():
    universe = {"commodity": [], "index": [], "us_stock": [], "crypto": []}
    assert pr.score_sector("AMD", "index", {}, universe)[0] is None


def test_earnings_crypto_is_none():
    universe = {"commodity": [], "index": ["AMD"], "us_stock": ["AMD"], "crypto": []}
    assert pr.score_earnings("BTC", "crypto", universe, {})[0] is None


def test_earnings_us_stock_out_of_window_is_one():
    universe = {"commodity": [], "index": ["AMD"], "us_stock": ["AMD"], "crypto": []}
    score, reason = pr.score_earnings(
        "AMD", "index", universe, {"AMD": {"in_window": False, "next_date": "2027-01-28"}}
    )
    assert score == 1 and "窗口外" in reason


def test_earnings_index_etf_is_none():
    universe = {"commodity": [], "index": ["SPY", "AMD"], "us_stock": ["AMD"], "crypto": []}
    assert pr.score_earnings("SPY", "index", universe, {})[0] is None


def test_tech_three_hits_is_two():
    tech = {"AMD": {"above_ma20": True, "above_ma200": True, "mom30_pct": 12.0}}
    assert pr.score_tech("AMD", tech)[0] == 2


def test_tech_breakdown_is_zero():
    tech = {"AMD": {"above_ma20": False, "above_ma200": False, "mom30_pct": -8.0}}
    assert pr.score_tech("AMD", tech)[0] == 0


def test_tech_missing_is_none():
    assert pr.score_tech("AMD", {})[0] is None


# ── 归一 / 门槛 / 星级 ───────────────────────────────────────────
def _candidate(symbol="AMD", category="index"):
    return {
        "items": [
            {
                "symbol": symbol,
                "category": category,
                "sources": ["asset_pool"],
                "subsystem_votes": [],
                "price": 1.0,
            }
        ]
    }


def _contexts(macro=None, matrix=None, tech=None, earnings=None, news=None):
    return {
        "universe": {"commodity": [], "index": ["AMD"], "us_stock": ["AMD"], "crypto": []},
        "macro": macro if macro is not None else {"quadrant": "reflation"},
        "news": news if news is not None else {"AMD": []},
        "calendar_high": False,
        "matrix": matrix or {},
        "earnings": (
            earnings
            if earnings is not None
            else {"AMD": {"in_window": False, "next_date": "2027-01-28"}}
        ),
        "tech": (
            tech
            if tech is not None
            else {"AMD": {"above_ma20": True, "above_ma200": True, "mom30_pct": 12.0}}
        ),
    }


def test_missing_dim_normalizes_to_ten_scale():
    # 宏观 2 + 事件 1 + 赛道 None + 财报 1 + 技术 2 = 6/8 → 7.5
    result = pr.evaluate(_candidate(), _contexts())
    item = result["items"][0]
    assert item["missing_dims"] == ["sector"]
    assert item["raw_score"] == 6 and item["max_score"] == 8
    assert item["norm_score"] == pytest.approx(7.5)
    assert item["stars"] == 4.0
    assert item["signal_strength"] == 75


def test_norm_formula_five_of_eight():
    # 宏观 1 + 事件 1 + 赛道 None + 财报 None + 技术 1 = 3/6 → 5.0（低于门槛）
    ctx = _contexts(macro={"quadrant": "unknown"}, earnings=None)
    ctx["universe"]["us_stock"] = []
    ctx["news"] = {"AMD": [{"impact": "高"}]}
    result = pr.evaluate(_candidate(), ctx)
    assert result["items"][0]["max_score"] == 6


def test_insufficient_when_less_than_two_dims():
    ctx = _contexts()
    ctx["macro"] = {}
    ctx["news"] = {}
    ctx["earnings"] = {}
    ctx["tech"] = {}
    result = pr.evaluate(_candidate("BTC", "crypto"), ctx)
    assert result["items"] == []
    assert result["insufficient"][0]["symbol"] == "BTC"


@pytest.mark.parametrize(
    "score,expected",
    [
        (9.0, 5.0),
        (8.1, 4.5),
        (8.0, 4.5),
        (7.9, 4.0),
        (6.0, 3.0),
        (5.99, 2.5),
        (4.99, 2.0),
        (3.0, 1.5),
        (1.0, 0.5),
    ],
)
def test_star_cuts(score, expected):
    assert pr.stars_for(score) == expected


# ── 配额 ────────────────────────────────────────────────────────
def _scored(symbol, category, norm):
    return {"symbol": symbol, "category": category, "norm_score": norm}


def test_quota_is_six_two_two():
    items = [_scored(f"I{i}", "index", 9.0 - i * 0.1) for i in range(8)]
    items += [_scored(f"C{i}", "crypto", 8.0 - i * 0.1) for i in range(4)]
    items += [_scored("NG", "commodity", 6.5)]
    ranked = pr.apply_quota(items)
    counts = {}
    for item in ranked:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
    # 正式席 index6/crypto2/commodity1，空席由补齐位顶上（共 10 条）
    assert counts == {"index": 7, "crypto": 2, "commodity": 1}
    assert len(ranked) == 10
    # 补齐位那条是 8.4 分（高于门槛），不应标 below_threshold
    assert sum(1 for item in ranked if item["below_threshold"]) == 0


def test_backfill_marks_low_scores():
    items = [_scored("A", "index", 7.0), _scored("B", "crypto", 6.5)]
    items += [_scored(f"L{i}", "crypto", 2.0 - i * 0.1) for i in range(10)]
    ranked = pr.apply_quota(items)
    assert len(ranked) == 10
    assert sum(1 for item in ranked if item["below_threshold"]) == 8
    assert all(item["below_threshold"] for item in ranked[-8:])


def test_backfill_never_invents_symbols():
    items = [_scored("A", "index", 7.0), _scored("B", "crypto", 6.5)]
    assert len(pr.apply_quota(items)) == 2


def test_quota_ranked_by_norm_desc():
    items = [
        _scored("A", "index", 7.0),
        _scored("B", "crypto", 9.0),
        _scored("C", "commodity", 8.0),
    ]
    assert [item["symbol"] for item in pr.apply_quota(items)] == ["B", "C", "A"]


def test_quota_dedupes_symbol():
    items = [_scored("AMD", "index", 9.0), _scored("AMD", "index", 8.0)]
    assert len(pr.apply_quota(items)) == 1


# ── 商品赛道放宽 + 决策器 ────────────────────────────────────────
def test_sector_commodity_two_peers_is_enough():
    universe = {"commodity": ["NG", "XPT"], "index": [], "us_stock": [], "crypto": []}
    matrix = {"NG": {"momentum_3m_pct": 30.0}, "XPT": {"momentum_3m_pct": -12.0}}
    assert pr.score_sector("NG", "commodity", matrix, universe)[0] == 2


# ── 做空方向 ────────────────────────────────────────────────────
def test_macro_short_flips_risk_off_to_two():
    assert pr.score_macro("index", {"quadrant": "stagflation"}, "short")[0] == 2
    assert pr.score_macro("index", {"quadrant": "reflation"}, "short")[0] == 0


def test_macro_long_unchanged():
    assert pr.score_macro("index", {"quadrant": "reflation"}, "long")[0] == 2


def test_tech_short_rewards_breakdown():
    tech = {"XAG": {"above_ma20": False, "above_ma200": False, "mom30_pct": -8.0}}
    score, reason = pr.score_tech("XAG", tech, "short")
    assert score == 2 and "做空顺风" in reason
    assert pr.score_tech("XAG", tech, "long")[0] == 0


def test_sector_short_rewards_laggard():
    universe = {
        "commodity": [],
        "index": ["AAA", "BBB", "CCC", "DDD"],
        "us_stock": [],
        "crypto": [],
    }
    matrix = {
        "AAA": {"momentum_3m_pct": 30.0},
        "BBB": {"momentum_3m_pct": 20.0},
        "CCC": {"momentum_3m_pct": 10.0},
        "DDD": {"momentum_3m_pct": -5.0},
    }
    assert pr.score_sector("DDD", "index", matrix, universe, "short")[0] == 2
    assert pr.score_sector("AAA", "index", matrix, universe, "short")[0] == 0


def test_infer_direction_from_hint_and_tech():
    tech = {"ETH": {"above_ma20": False, "above_ma200": False, "mom30_pct": -9.0}}
    assert pr.infer_direction({"symbol": "ETH", "direction_hint": "long"}, tech) == "long"
    assert pr.infer_direction({"symbol": "ETH"}, tech) == "short"
    assert pr.infer_direction({"symbol": "AMD"}, {}) == "long"


def test_short_threshold_is_five():
    assert pr.SHORT_MIN_SCORE == 5.0
    assert pr.min_score_for({"direction_hint": "short"}) == 5.0
    assert pr.min_score_for({"direction_hint": "long"}) == 6.0
    assert pr.min_score_for({}) == 6.0


def test_short_five_score_passes_long_does_not():
    assert pr.stars_for(5.0) == 2.5
    assert pr.stars_for(4.99) == 2.0
    assert pr.stars_for(1.0) == 0.5


def test_short_candidate_gets_short_signal(tmp_path, monkeypatch):
    monkeypatch.setattr(pr, "DECISION_CARD_FILE", tmp_path / "none.json")
    monkeypatch.setattr(pr, "NEWS_FILE", tmp_path / "none2.json")
    ranked = [
        {
            "rank": 1,
            "symbol": "ETH",
            "category": "crypto",
            "norm_score": 8.0,
            "stars": 4.5,
            "signal_strength": 80,
            "dims": {"macro": 2, "event": 1, "sector": 2, "earnings": None, "tech": 2},
            "missing_dims": ["earnings"],
            "dimReasons": {"macro": "逆风（做空视角）", "tech": "做空顺风"},
            "subsystem_votes": [],
            "direction_hint": "short",
            "price": 2800.0,
        }
    ]
    item = pr.decide(ranked, offline=True)["items"][0]
    assert item["direction"] == "short" and item["signal"] == "STRONG_SELL"


def test_sector_index_two_peers_still_insufficient():
    universe = {"commodity": [], "index": ["AMD", "AAPL"], "us_stock": [], "crypto": []}
    matrix = {"AMD": {"momentum_3m_pct": 30.0}, "AAPL": {"momentum_3m_pct": 5.0}}
    assert pr.score_sector("AMD", "index", matrix, universe)[0] is None


def test_consensus_majority():
    votes = [{"direction": "long"}, {"direction": "long"}, {"direction": "short"}]
    direction, ratio, conflict = pr.consensus_direction(votes)
    assert direction == "long" and ratio == pytest.approx(0.6667) and conflict is False


def test_consensus_split_is_hold_with_conflict():
    direction, ratio, conflict = pr.consensus_direction(
        [{"direction": "long"}, {"direction": "short"}]
    )
    assert direction == "hold" and conflict is True


def test_direction_signal_prefers_direction():
    assert pr._direction_signal(8.0, "short") == "STRONG_SELL"
    assert pr._direction_signal(8.0, "long") == "STRONG_BUY"
    assert pr._direction_signal(6.0, "hold") == "NEUTRAL"
    assert pr._direction_signal(5.0, "long") == "WEAK_BUY"


def test_align_card_clears_levels_on_conflict():
    decision = {"entry": {"price": 100.0}, "stopLoss": 90.0, "takeProfit": [120.0, 130.0]}
    pr._align_card(decision, "long", "short")
    assert decision["stopLoss"] is None
    assert decision["takeProfit"] == []
    assert decision["directionConflict"] is True
    assert decision["warnings"]


def test_decide_shape(tmp_path, monkeypatch):
    cards_file = tmp_path / "ranking_decision_cards.json"
    news_file = tmp_path / "ranking_news.json"
    now = pr._now().isoformat()
    cards_file.write_text(
        json.dumps(
            {
                "generated_at": now,
                "items": {
                    "AMD": {
                        "entry": {"price": 100.0, "range": [95.0, 105.0]},
                        "stopLoss": 90.0,
                        "takeProfit": [120.0],
                        "direction": "short",
                        "riskLevel": "中等",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    news_file.write_text(
        json.dumps(
            {
                "generated_at": now,
                "by_symbol": {"AMD": [{"date": "2026-12-21", "name": "发布会", "impact": "中"}]},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(pr, "DECISION_CARD_FILE", cards_file)
    monkeypatch.setattr(pr, "NEWS_FILE", news_file)

    ranked = [
        {
            "rank": 1,
            "symbol": "AMD",
            "category": "index",
            "norm_score": 8.0,
            "stars": 4.5,
            "signal_strength": 80,
            "dims": {"macro": 2, "event": 1, "sector": 2, "earnings": 1, "tech": 2},
            "missing_dims": [],
            "dimReasons": {"macro": "顺风", "tech": "站上均线"},
            "subsystem_votes": [{"direction": "long"}, {"direction": "long"}],
            "price": 100.0,
        }
    ]
    out = pr.decide(ranked, offline=False)
    item = out["items"][0]
    assert item["signal"] == "STRONG_BUY" and item["direction"] == "long"
    assert item["decisionCard"]["stopLoss"] is None  # 卡片 short 与榜单 long 冲突 → 清空价位
    assert item["decisionCard"]["invalidLevel"] is None
    assert item["decisionCard"]["directionConflict"] is True
    assert item["decisionCard"]["events"][0]["name"] == "发布会"
    assert item["decisionCard"]["logic"]["confidence"] == 0.8
    assert out["source"] == "pick_ranking"
