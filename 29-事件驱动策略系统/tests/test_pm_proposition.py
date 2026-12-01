"""命题级配对单测（N0）。"""

from __future__ import annotations

from datetime import datetime, timezone

from event_driven.pm_proposition import (
    extract_market_proposition,
    extract_news_propositions,
    match_score,
)


def _dt(y, m, d=1):
    return datetime(y, m, d, tzinfo=timezone.utc)


def test_news_fed_cut_with_month():
    props = extract_news_propositions("美联储9月降息50个基点概率为6.6%", published=_dt(2025, 8, 20))
    assert len(props) == 1
    p = props[0]
    assert (p.entity, p.action, p.value, p.period) == ("fed_rate", "cut", 50.0, "2025-09")


def test_market_fed_cut_with_close_time():
    props = extract_market_proposition(
        "Fed decision in December: 50+ bps decrease", close_time=_dt(2026, 12, 9)
    )
    assert len(props) == 1
    p = props[0]
    assert (p.entity, p.action, p.value, p.period) == ("fed_rate", "cut", 50.0, "2026-12")


def test_fed_same_proposition_scores_one():
    news = extract_news_propositions("美联储12月降息50个基点", published=_dt(2026, 11, 20))[0]
    market = extract_market_proposition(
        "Fed decision in December: 50+ bps decrease", close_time=_dt(2026, 12, 9)
    )[0]
    assert match_score(news, market) == 1.0


def test_fed_different_period_scores_zero():
    news = extract_news_propositions("美联储9月降息50个基点", published=_dt(2026, 8, 20))[0]
    market = extract_market_proposition(
        "Fed decision in December: 50+ bps decrease", close_time=_dt(2026, 12, 9)
    )[0]
    assert match_score(news, market) == 0.0


def test_fed_hold_news_matches_unchanged_market():
    news = extract_news_propositions(
        "美联储12月维持利率不变的概率为91.7%", published=_dt(2026, 11, 1)
    )[0]
    market = extract_market_proposition(
        "Fed decision in December: No change", close_time=_dt(2026, 12, 9)
    )[0]
    assert news.action == "hold"
    assert match_score(news, market) == 1.0


def test_cpi_print_vs_above_threshold_consistent():
    news = extract_news_propositions(
        "美国8月季调后CPI月率0.4%，预期0.30%", published=_dt(2025, 9, 12)
    )[0]
    assert (news.entity, news.action, news.value, news.kind) == ("cpi", "print", 0.4, "mom")
    market = extract_market_proposition(
        "Will CPI be above 0.3% in August?", close_time=_dt(2025, 9, 12)
    )[0]
    assert match_score(news, market) > 0.8


def test_cpi_print_below_threshold_rejected():
    news = extract_news_propositions("美国8月CPI月率0.4%", published=_dt(2025, 9, 12))[0]
    market = extract_market_proposition(
        "Will CPI be above 3.0% in August?", close_time=_dt(2025, 9, 12)
    )[0]
    assert match_score(news, market) < 0.3


def test_nfp_print_vs_market_threshold():
    news = extract_news_propositions(
        "美国8月季调后非农就业人口录得7.5万人", published=_dt(2025, 9, 6)
    )[0]
    assert (news.entity, news.value) == ("nfp", 7.5)
    market = extract_market_proposition(
        "Nonfarm payrolls above 70k in August?", close_time=_dt(2025, 9, 6)
    )[0]
    assert market.value == 7.0
    assert match_score(news, market) > 0.8


def test_irrelevant_text_returns_empty():
    assert extract_news_propositions("某代币完成空投快照") == []
    assert extract_market_proposition("Who will win the NFL MVP?") == []
