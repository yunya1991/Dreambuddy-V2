"""命题级配对单测（N0）。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from event_driven.pm_proposition import (
    extract_market_proposition,
    extract_news_propositions,
    match_score,
)


def _dt(y, m, d=1):
    return datetime(y, m, d, tzinfo=timezone.utc)


def test_news_fed_cut_with_month():
    props = extract_news_propositions("美联储9月降息50个基点", published=_dt(2025, 8, 20))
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
    news = extract_news_propositions("美联储12月维持利率不变", published=_dt(2026, 11, 1))[0]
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


def test_cpi_print_below_threshold_is_same_proposition():
    news = extract_news_propositions("美国8月CPI年率2.4%", published=_dt(2025, 9, 12))[0]
    market = extract_market_proposition(
        "Will CPI be above 3.0% in August?", close_time=_dt(2025, 9, 12)
    )[0]
    assert (news.kind, market.kind) == ("yoy", "yoy")
    assert match_score(news, market) > 0.8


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


def test_core_cpi_exact_print_match():
    news = extract_news_propositions("美国10月核心CPI月率0.3%", published=_dt(2026, 11, 13))[0]
    market = extract_market_proposition(
        "Will October 2026 Core CPI MoM be 0.3%?", close_time=_dt(2026, 11, 13)
    )[0]
    assert (news.kind, market.kind, market.action) == ("core_mom", "core_mom", "exact")
    assert match_score(news, market) > 0.8


def test_core_cpi_exact_does_not_match_headline():
    news = extract_news_propositions("美国10月CPI月率0.3%", published=_dt(2026, 11, 13))[0]
    market = extract_market_proposition(
        "Will October 2026 Core CPI MoM be 0.3%?", close_time=_dt(2026, 11, 13)
    )[0]
    assert match_score(news, market) < 0.3


def test_cpi_exact_different_value_is_same_proposition():
    news = extract_news_propositions("美国10月核心CPI月率0.4%", published=_dt(2026, 11, 13))[0]
    market = extract_market_proposition(
        "Will October 2026 Core CPI MoM be 0.3%?", close_time=_dt(2026, 11, 13)
    )[0]
    assert match_score(news, market) > 0.8


@pytest.mark.parametrize(
    ("question", "action", "kind"),
    [
        ("Will Core CPI MoM be 0.0% or less in July?", "below", "core_mom"),
        ("Will Core CPI YoY be 3.0% or higher in July?", "above", "core_yoy"),
    ],
)
def test_core_cpi_ladder_formats(question, action, kind):
    props = extract_market_proposition(question, close_time=_dt(2026, 7, 31))
    assert len(props) == 1
    assert (props[0].action, props[0].kind, props[0].period) == (action, kind, "2026-07")


@pytest.mark.parametrize(
    ("question", "action", "value", "value_hi"),
    [
        ("US jobs added in July: Less than 25k", "below", 2.5, None),
        ("US jobs added in July: At least 150k", "above", 15.0, None),
        ("US jobs added in July: Between 25k and 50k", "between", 2.5, 5.0),
        ("US jobs added in July: 200k-250k", "between", 20.0, 25.0),
    ],
)
def test_jobs_ladder_formats(question, action, value, value_hi):
    props = extract_market_proposition(question, close_time=_dt(2026, 7, 31))
    assert len(props) == 1
    prop = props[0]
    assert (prop.action, prop.value, prop.value_hi, prop.period) == (
        action,
        value,
        value_hi,
        "2026-07",
    )


def test_nfp_print_inside_between_matches():
    news = extract_news_propositions("美国7月非农就业人口录得7.5万人", published=_dt(2026, 8, 7))[0]
    market = extract_market_proposition(
        "US jobs added in July: Between 50k and 100k", close_time=_dt(2026, 8, 7)
    )[0]
    assert match_score(news, market) > 0.8


def test_nfp_print_outside_between_is_same_proposition():
    news = extract_news_propositions("美国7月非农就业人口录得17.5万人", published=_dt(2026, 8, 7))[
        0
    ]
    market = extract_market_proposition(
        "US jobs added in July: Between 50k and 100k", close_time=_dt(2026, 8, 7)
    )[0]
    assert match_score(news, market) > 0.8


def test_cpi_headline_without_unit_defaults_to_annual_rate():
    news = extract_news_propositions("美国8月CPI 2.9%，预期2.8%", published=_dt(2025, 9, 12))[0]
    assert (news.kind, news.value, news.period) == ("yoy", 2.9, "2025-08")
    market = extract_market_proposition(
        "Will CPI be above 3.0% in August?", close_time=_dt(2025, 9, 12)
    )[0]
    assert match_score(news, market) > 0.8


def test_cpi_monthly_headline_does_not_match_annual_market():
    news = extract_news_propositions("美国8月CPI月率0.2%", published=_dt(2025, 9, 12))[0]
    market = extract_market_proposition(
        "Will CPI be above 3.0% in August?", close_time=_dt(2025, 9, 12)
    )[0]
    assert (news.kind, market.kind) == ("mom", "yoy")
    assert match_score(news, market) < 0.5


def test_may_as_modal_verb_does_not_set_period():
    props = extract_market_proposition(
        "Will CPI be above 3.0% in December 2026? It may be close.",
        close_time=_dt(2026, 11, 20),
    )
    assert props[0].period == "2026-12"


def test_multi_month_text_uses_first_mentioned_month():
    props = extract_market_proposition(
        "Will CPI be above 3.0% in December vs January?", close_time=_dt(2026, 11, 20)
    )
    assert props[0].period == "2026-12"


def test_cpi_title_with_mom_and_yoy_emits_both():
    props = extract_news_propositions(
        "美国9月季调后核心CPI月率0.2%，美国9月未季调核心CPI年率3%",
        published=_dt(2025, 10, 15),
    )
    assert {(p.kind, p.value) for p in props} == {("core_mom", 0.2), ("core_yoy", 3.0)}
    assert {p.period for p in props} == {"2025-09"}


def test_grouped_market_title_supplies_strike():
    props = extract_market_proposition(
        "Fed decision in January 2025? 25 bps cut", close_time=_dt(2025, 1, 29)
    )
    assert len(props) == 1
    assert (props[0].action, props[0].value, props[0].period) == ("cut", 25.0, "2025-01")


def test_nfp_negative_value_keeps_sign():
    props = extract_news_propositions(
        "美国2月季调后非农就业人口 -9.2万人，预期5.9万", published=_dt(2025, 3, 7)
    )
    assert len(props) == 1
    assert (props[0].value, props[0].period) == (-9.2, "2025-02")


@pytest.mark.parametrize(
    "title",
    [
        "某账户购入7.46万美元美联储9月将维持利率不变",
        "沃什解释：美联储为何7月维持利率不变后在9月加息",
        "Polymarket上预计美联储1月维持利率不变概率升至99%",
    ],
)
def test_fed_bet_or_commentary_news_is_not_actual(title):
    assert extract_news_propositions(title, published=_dt(2026, 9, 1)) == []


def test_nfp_uses_actual_when_consensus_and_revision_present():
    props = extract_news_propositions(
        "美国9月季调后非农就业人口25.4万人，预期14万人，前值修正为15.9万人",
        published=_dt(2024, 10, 4),
    )
    assert len(props) == 1
    assert (props[0].value, props[0].period) == (25.4, "2024-09")


def test_december_print_in_january_does_not_match_next_year_market():
    news = extract_news_propositions(
        "美国12月非农就业人数增加21.6万人，12月失业率为3.7%", published=_dt(2024, 1, 5)
    )[0]
    market = extract_market_proposition(
        "Will US add between 200k and 250k jobs in December 2024?",
        close_time=_dt(2024, 12, 31),
    )[0]
    assert news.period == "2023-12"
    assert match_score(news, market) == 0.0


def test_fed_cut_basis_points_verb_first():
    props = extract_market_proposition(
        "Fed cuts rates by 75 basis points in September meeting?", close_time=_dt(2024, 9, 18)
    )
    assert len(props) == 1
    prop = props[0]
    assert (prop.entity, prop.action, prop.value, prop.period) == (
        "fed_rate",
        "cut",
        75.0,
        "2024-09",
    )


@pytest.mark.parametrize(
    "question",
    [
        "No change in ECB interest rates after March 2025 meeting?",
        "Will the Bank of Japan make no change to interest rates in March 2025?",
        'Fed Derivative: "25bps cut" Below 80% by December 5?',
        "Will the January 2026 FOMC decision result in a 25bp cut with <2 dissents?",
    ],
)
def test_non_fed_or_meta_market_is_not_fed_proposition(question):
    assert extract_market_proposition(question, close_time=_dt(2025, 3, 20)) == []


@pytest.mark.parametrize(
    "title",
    [
        "美联储1月维持利率不变的概率为99.5%",
        "摩根大通不再预计美联储将在2026年降息，此前预期1月份降息25个基点",
    ],
)
def test_fed_probability_or_forecast_news_is_not_actual(title):
    assert extract_news_propositions(title, published=_dt(2026, 1, 10)) == []


def test_ecb_hold_is_not_fed_proposition():
    title = "消息人士：欧洲央行倾向于维持利率不变，12月成关键窗口"
    assert extract_news_propositions(title, published=_dt(2025, 9, 12)) == []


@pytest.mark.parametrize(
    "title",
    [
        "美国11月和12月非农就业人数合计下修1.7万人",
        "非农前瞻：逾20万的就业增速也难以阻挡美联储12月降息",
        "机构预期今晚美国9月季调后非农就业人口数据汇总：前值+14.2万",
    ],
)
def test_nfp_revision_or_forecast_is_not_actual_print(title):
    assert extract_news_propositions(title, published=_dt(2026, 11, 13)) == []


def test_irrelevant_text_returns_empty():
    assert extract_news_propositions("某代币完成空投快照") == []
    assert extract_market_proposition("Who will win the NFL MVP?") == []
