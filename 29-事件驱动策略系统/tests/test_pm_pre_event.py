"""test_pm_pre_event.py — PM 事前兜底（隐含值 vs previous / 分类回退）。

用户口径（2026-12-05）：PM 无数据时通胀类只拦多头、增长类只收紧；
有 PM 时用「市场隐含值 vs previous」定方向；只输出方向性 open_block，不产方向 targets。
"""

from __future__ import annotations

from datetime import datetime, timezone

from event_driven.macro_calendar_source import MacroRelease
from event_driven.pm_pre_event import (
    aggregate_groups,
    decide,
    make_pm_pre_event_provider,
    period_from_release,
    select_group,
)
from event_driven.pm_proposition import extract_market_proposition

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _props(questions: dict[str, float], close: datetime) -> list[dict]:
    priced = []
    for question, price in questions.items():
        for prop in extract_market_proposition(question, close_time=close):
            priced.append({"prop": prop, "price": price})
    return priced


_FOMC = {
    "Will the Fed decrease interest rates by 50+ bps after the December 2026 meeting?": 0.001,
    "Will the Fed decrease interest rates by 25 bps after the December 2026 meeting?": 0.003,
    "Will there be no change in Fed interest rates after the December 2026 meeting?": 0.018,
    "Will the Fed increase interest rates by 25 bps after the December 2026 meeting?": 0.966,
    "Will the Fed increase interest rates by 50+ bps after the December 2026 meeting?": 0.013,
}

_CPI_MOM = {
    "Will November 2026 CPI MoM be -0.3% or lower?": 0.067,
    "Will November 2026 CPI MoM be -0.2%?": 0.28,
    "Will November 2026 CPI MoM be -0.1%?": 0.37,
    "Will November 2026 CPI MoM be 0.0%?": 0.24,
    "Will November 2026 CPI MoM be 0.1%?": 0.067,
    "Will November 2026 CPI MoM be 0.2%?": 0.009,
    "Will November 2026 CPI MoM be 0.3%?": 0.001,
    "Will November 2026 CPI MoM be 0.4%?": 0.024,
    "Will November 2026 CPI MoM be 0.5%?": 0.023,
    "Will November 2026 CPI MoM be 0.6% or higher?": 0.02,
}

_CPI_CLOSE = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)
_FOMC_CLOSE = datetime(2026, 12, 9, 23, 59, tzinfo=timezone.utc)


def _release(event_type: str, *, previous=None, title: str, release_at=NOW):
    return MacroRelease(
        event_id=f"{event_type}.test",
        event_type=event_type,
        subtype=event_type,
        release_at=release_at,
        title=title,
        previous=previous,
    )


# ── 聚合 / 判定纯函数 ────────────────────────────────────────────────


def test_fed_implied_bps_and_hike_blocks_long():
    groups = aggregate_groups(_props(_FOMC, _FOMC_CLOSE))
    group = select_group(groups, "fomc", None, "2026-12")
    assert group is not None
    assert group["implied"] > 20.0  # 市场隐含加息 ~25bp
    decision = decide("fomc", None, group["implied"], kind="bps")
    assert decision["mode"] == "long"
    assert decision["reason"] == "pm_hike_expected"


def test_cpi_bucket_mean_below_previous_blocks_short():
    groups = aggregate_groups(_props(_CPI_MOM, _CPI_CLOSE))
    group = select_group(groups, "cpi", 0.4, "2026-11")
    assert group is not None
    assert group["implied"] < 0.0  # 分桶隐含为负（通缩）
    decision = decide("cpi", 0.4, group["implied"], kind=group["kind"])
    assert decision["mode"] == "short"
    assert decision["reason"] == "pm_below_previous"


def test_inflation_without_pm_blocks_long_only():
    decision = decide("cpi", None, None)
    assert decision["mode"] == "long"
    assert decision["source"] == "fallback"


def test_growth_without_pm_tightens_only():
    decision = decide("nfp", None, None)
    assert decision["mode"] == "tighten"
    assert decision["source"] == "fallback"


def test_period_mismatch_returns_no_group():
    groups = aggregate_groups(_props(_CPI_MOM, _CPI_CLOSE))
    # 市场是 2026-11，事件期次 2026-10 → 禁止混用
    assert select_group(groups, "cpi", 0.4, "2026-10") is None


def test_price_sum_out_of_range_is_degraded():
    thin = {k: v * 0.2 for k, v in list(_CPI_MOM.items())[:3]}  # 概率和仅 0.14
    groups = aggregate_groups(_props(thin, _CPI_CLOSE))
    assert groups and groups[0]["degraded"] is True
    assert select_group(groups, "cpi", 0.4, "2026-11") is None


def test_period_from_release_prefers_title():
    release = _release("cpi", title="Consumer Price Index for November 2026")
    assert period_from_release(release) == "2026-11"


# ── Provider 武装门控 ───────────────────────────────────────────────


def _fetcher(priced: list[dict]):
    def _fn(event_type, now):
        return priced

    return _fn


def test_provider_shadow_computes_but_does_not_apply():
    provider = make_pm_pre_event_provider(
        mode="shadow", pricing_fetcher=_fetcher(_props(_CPI_MOM, _CPI_CLOSE))
    )
    release = _release("cpi", previous=0.4, title="Consumer Price Index for November 2026")
    plan = provider(release, "pre_event", NOW)
    assert plan["mode"] == "short"
    assert plan["apply"] is False  # shadow 只审计
    assert plan["source"] == "pm"


def test_provider_enforce_blocked_without_allow():
    provider = make_pm_pre_event_provider(
        mode="enforce",
        allow_enforce=False,
        pricing_fetcher=_fetcher(_props(_CPI_MOM, _CPI_CLOSE)),
    )
    release = _release("cpi", previous=0.4, title="Consumer Price Index for November 2026")
    plan = provider(release, "pre_event", NOW)
    assert plan["gate_blocked"] is True
    assert plan["apply"] is False


def test_provider_enforce_applies_direction():
    provider = make_pm_pre_event_provider(
        mode="enforce",
        allow_enforce=True,
        pricing_fetcher=_fetcher(_props(_CPI_MOM, _CPI_CLOSE)),
    )
    release = _release("cpi", previous=0.4, title="Consumer Price Index for November 2026")
    plan = provider(release, "pre_event", NOW)
    assert plan["apply"] is True
    assert plan["mode"] == "short"


def test_provider_off_returns_empty():
    provider = make_pm_pre_event_provider(mode="off")
    release = _release("cpi", title="Consumer Price Index for November 2026")
    assert provider(release, "pre_event", NOW) == {}


def test_provider_no_pm_data_falls_back_inflation_long():
    provider = make_pm_pre_event_provider(
        mode="enforce", allow_enforce=True, pricing_fetcher=_fetcher([])
    )
    release = _release("cpi", title="Consumer Price Index for November 2026")
    plan = provider(release, "pre_event", NOW)
    assert plan["mode"] == "long"
    assert plan["source"] == "fallback"
    assert plan["apply"] is True  # 通胀兜底只拦多头也允许武装
