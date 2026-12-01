"""N1 到期分层评测工具单测（SPEC-29 §17.9）。"""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from pm_n1_evaluate import bucket_for_hours, news_rule_label, spearman_ic  # noqa: E402


def test_bucket_for_hours_uses_fixed_edges():
    assert bucket_for_hours(None) == "unknown"
    assert bucket_for_hours(24.0) == "short"
    assert bucket_for_hours(168.0) == "mid"
    assert bucket_for_hours(719.9) == "mid"
    assert bucket_for_hours(720.0) == "long"


def test_news_rule_label_threshold_actions():
    assert (
        news_rule_label(
            news_action="print", news_value=3.2, market_action="above", market_value=3.0
        )
        == 1
    )
    assert (
        news_rule_label(
            news_action="print", news_value=2.9, market_action="above", market_value=3.0
        )
        == 0
    )
    assert (
        news_rule_label(
            news_action="print", news_value=2.9, market_action="below", market_value=3.0
        )
        == 1
    )
    assert (
        news_rule_label(
            news_action="print", news_value=3.0, market_action="exact", market_value=3.0
        )
        == 1
    )
    assert (
        news_rule_label(
            news_action="print",
            news_value=15.0,
            market_action="between",
            market_value=10.0,
            value_hi=20.0,
        )
        == 1
    )
    assert (
        news_rule_label(
            news_action="print",
            news_value=25.0,
            market_action="between",
            market_value=10.0,
            value_hi=20.0,
        )
        == 0
    )


def test_news_rule_label_fed_actions():
    assert (
        news_rule_label(news_action="cut", news_value=50, market_action="cut", market_value=25) == 1
    )
    assert (
        news_rule_label(news_action="hold", news_value=0, market_action="cut", market_value=25) == 0
    )
    assert (
        news_rule_label(news_action="hold", news_value=0, market_action="hold", market_value=0) == 1
    )


def test_spearman_ic_perfect_and_degenerate():
    assert spearman_ic([1, 2, 3, 4, 5], [10, 20, 30, 40, 50]) == 1.0
    assert spearman_ic([1, 2, 3, 4, 5], [50, 40, 30, 20, 10]) == -1.0
    assert spearman_ic([1, 2, 3], [1, 2, 3]) is None  # 样本 <5 不可判定
    assert spearman_ic([1, 1, 1, 1, 1], [1, 2, 3, 4, 5]) is None  # 无方差


def test_spearman_ic_handles_ties():
    ic = spearman_ic([0.5, 0.5, 0.5, 1.0, 1.0], [0, 1, 0, 1, 1])
    assert ic is not None and 0.0 <= ic <= 1.0


def _pair():
    return {
        "score": 0.95,
        "market": {
            "market_uid": "polymarket:504270",
            "question": "Will CPI be above 3.0% in September?",
            "event_title": "CPI September",
            "group_item_title": None,
            "entity": "cpi",
            "action": "above",
            "value": 3.0,
            "value_hi": None,
            "period": "2026-09",
            "kind": "yoy",
            "close_time": "2026-10-15T12:00:00Z",
        },
        "news": {
            "entity": "cpi",
            "action": "print",
            "value": 3.1,
            "period": "2026-09",
            "kind": "yoy",
            "title": "美国9月CPI年率3.1%",
            "published_ms": 1792022400000,
        },
    }


def test_build_link_record_available_at_is_after_resolution_and_id_is_stable():
    from datetime import datetime, timezone

    from pm_proposition_report import build_link_record

    record = build_link_record(_pair())
    close = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)
    # 配对在到期前不可知：available_at 必须落在「发布 vs 到期」的较晚者
    assert record.available_at >= close
    assert record.link_id == build_link_record(_pair()).link_id
    assert record.market_uid == "polymarket:504270"
    assert record.hours_to_expiry is not None


def test_build_link_record_accepts_n1_enrichment_override():
    from decimal import Decimal

    from pm_proposition_report import build_link_record

    record = build_link_record(
        _pair(),
        outcome_label=1,
        news_rule_label=1,
        p_pre=Decimal("0.62"),
        expiry_return=Decimal("0.38"),
        evaluation_bucket="mid",
    )
    assert record.outcome_label == 1
    assert record.p_pre == Decimal("0.62")
    assert record.evaluation_bucket == "mid"


def _primary(short_n=89, short_ic=0.1714, mid_n=3, mid_ic=None):
    return {
        "short": {"n": short_n, "ic": short_ic},
        "mid": {"n": mid_n, "ic": mid_ic},
        "long": {"n": 0, "ic": None},
    }


def test_n1_verdict_passes_with_single_usable_bucket():
    from pm_n1_evaluate import n1_verdict

    verdict, usable = n1_verdict(_primary(), min_n=30, ic_min=0.05)
    assert verdict == "pass"
    assert usable == ["short"]


def test_n1_verdict_insufficient_when_no_bucket_reaches_min_n():
    from pm_n1_evaluate import n1_verdict

    verdict, usable = n1_verdict(_primary(short_n=20), min_n=30, ic_min=0.05)
    assert verdict == "insufficient_sample"
    assert usable == []


def test_n1_verdict_fails_when_ic_below_threshold():
    from pm_n1_evaluate import n1_verdict

    verdict, _ = n1_verdict(_primary(short_ic=0.03), min_n=30, ic_min=0.05)
    assert verdict == "fail"


def test_n1_verdict_multi_bucket_still_uses_absolute_ic():
    from pm_n1_evaluate import n1_verdict

    verdict, usable = n1_verdict(_primary(mid_n=40, mid_ic=-0.2), min_n=30, ic_min=0.05)
    assert verdict == "pass"
    assert usable == ["short", "mid"]
