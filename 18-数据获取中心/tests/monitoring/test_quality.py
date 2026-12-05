"""M5-T2 Red — QualityChecker 数据质量测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from data_center.core.contract import DataRecord


def _new_record(
    *,
    source="fred",
    category="macro",
    sub_category="FEDFUNDS",
    metrics=None,
    ts=None,
) -> DataRecord:
    # macro 默认 stable_id = sub_category:date，控制 date 即可控制重复
    if metrics is None:
        metrics = {"value": 5.25, "date": "2026-08-24"}
    return DataRecord(
        source=source,
        category=category,
        sub_category=sub_category,
        timestamp=ts or datetime.now(timezone.utc).isoformat(),
        metrics=metrics,
        events=[],
        timeseries=[],
        raw={},
    )


# ---------------------------------------------------------------------------
# 1. EMPTY_RESULT
# ---------------------------------------------------------------------------
def test_empty_records_triggers_empty_result():
    """空列表且非 degraded → EMPTY_RESULT。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    issues = QualityChecker().check_all([], source="fred", category="macro", is_degraded=False)
    codes = [i.code for i in issues]
    assert QualityIssueCode.EMPTY_RESULT in codes


def test_empty_records_degraded_not_trigger():
    """空列表 + is_degraded=True → 不触发 EMPTY_RESULT。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    issues = QualityChecker().check_all([], source="fred", category="macro", is_degraded=True)
    codes = [i.code for i in issues]
    assert QualityIssueCode.EMPTY_RESULT not in codes


def test_empty_records_with_allowlist_not_trigger():
    """空列表 + source 在 allowlist → 不触发 EMPTY_RESULT。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    qc = QualityChecker(allow_empty_degraded_sources=["glassnode"])
    issues = qc.check_all([], source="glassnode", category="chain", is_degraded=False)
    codes = [i.code for i in issues]
    assert QualityIssueCode.EMPTY_RESULT not in codes


# ---------------------------------------------------------------------------
# 2. CONTRACT_INVALID
# ---------------------------------------------------------------------------
def test_invalid_metrics_type_triggers_contract_invalid():
    """metrics 含嵌套 dict/list → CONTRACT_INVALID。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    bad = _new_record(source="tavily", category="news", sub_category="rss", metrics={"a": "ok"})
    bad.metrics = {"nested": {"a": 1}}

    issues = QualityChecker().check_all([bad], source="tavily", category="news")
    codes = [i.code for i in issues]
    assert QualityIssueCode.CONTRACT_INVALID in codes


def test_valid_records_no_contract_issue():
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    issues = QualityChecker().check_all([_new_record()], source="fred", category="macro")
    codes = [i.code for i in issues]
    assert QualityIssueCode.CONTRACT_INVALID not in codes


# ---------------------------------------------------------------------------
# 3. DUPLICATE_DETECTED
# ---------------------------------------------------------------------------
def test_same_dedupe_key_triggers_duplicate():
    """相同 dedupe_key（同 source/category/sub_category + metrics.date 一致）→ 重复。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    common_metrics = {"value": 5.25, "date": "2026-08-24"}
    r1 = _new_record(
        source="fred", category="macro", sub_category="FEDFUNDS", metrics=common_metrics
    )
    r2 = _new_record(
        source="fred", category="macro", sub_category="FEDFUNDS", metrics=common_metrics
    )
    issues = QualityChecker().check_all([r1, r2], source="fred", category="macro")
    codes = [i.code for i in issues]
    assert QualityIssueCode.DUPLICATE_DETECTED in codes


def test_different_keys_no_duplicate():
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    r1 = _new_record(
        source="fred",
        category="macro",
        sub_category="FEDFUNDS",
        metrics={"value": 5.25, "date": "2026-08-23"},
    )
    r2 = _new_record(
        source="fred",
        category="macro",
        sub_category="FEDFUNDS",
        metrics={"value": 5.25, "date": "2026-08-24"},
    )
    issues = QualityChecker().check_all([r1, r2], source="fred", category="macro")
    codes = [i.code for i in issues]
    assert QualityIssueCode.DUPLICATE_DETECTED not in codes


# ---------------------------------------------------------------------------
# 4. TIMESTAMP_FRESHNESS
# ---------------------------------------------------------------------------
def test_old_timestamp_triggers_freshness():
    """最老记录超过 freshness_threshold → FRESHNESS issue。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    old_ts = datetime.now(timezone.utc) - timedelta(days=5)
    r = _new_record(source="fred", category="macro", ts=old_ts.isoformat())
    qc = QualityChecker(freshness_threshold=timedelta(hours=48))
    issues = qc.check_all([r], source="fred", category="macro")
    codes = [i.code for i in issues]
    assert QualityIssueCode.TIMESTAMP_FRESHNESS in codes


def test_fresh_timestamp_no_freshness_issue():
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    now = datetime.now(timezone.utc).isoformat()
    r = _new_record(source="fred", category="macro", ts=now)
    qc = QualityChecker(freshness_threshold=timedelta(hours=48))
    issues = qc.check_all([r], source="fred", category="macro")
    codes = [i.code for i in issues]
    assert QualityIssueCode.TIMESTAMP_FRESHNESS not in codes


# ---------------------------------------------------------------------------
# 5. check_all 聚合：空列表产生多条 issue 场景
# ---------------------------------------------------------------------------
def test_check_all_returns_list_of_quality_issues():
    from data_center.monitoring.quality import QualityChecker, QualityIssue

    issues = QualityChecker().check_all([], source="s", category="c")
    assert isinstance(issues, list)
    if issues:
        for i in issues:
            assert isinstance(i, QualityIssue)


# ---------------------------------------------------------------------------
# 日历类 sub_category freshness 豁免
# FIXLIST-cross-validation-mult-degraded-20261202 #2：
# fomc_calendar 的 rec.timestamp 是会议决议日（含 2021 年起历史会议），
# 不是采集时间；freshness 按「最老记录距当前 ≤2 天」判定对日历数据不适用，
# 导致每天整批 53 条被 Silver 门禁拦截、19-DAL 永远 0 行。
# ---------------------------------------------------------------------------
def test_calendar_subcategory_exempt_from_freshness():
    """日历类记录 timestamp 为历史事件日期 → 不报 TIMESTAMP_FRESHNESS。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    old = (datetime.now(timezone.utc) - timedelta(days=2133)).isoformat()
    rec = _new_record(
        source="cme",
        sub_category="fomc_calendar",
        metrics={"timestamp": 123.0, "date": "2021-01-27"},
        ts=old,
    )
    issues = QualityChecker().check_all([rec], source="cme", category="macro")
    codes = [i.code for i in issues]
    assert (
        QualityIssueCode.TIMESTAMP_FRESHNESS not in codes
    ), f"日历类数据被 freshness 误伤: {codes}"


def test_historical_series_subcategories_exempt_from_freshness():
    """NFP vintage / ADP 的 timestamp 是数据月或发布日，不是采集时间 → 豁免 freshness。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    old = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
    for source, sub_category in (("alfred", "nfp_vintage"), ("adp", "adp_ner")):
        rec = _new_record(
            source=source,
            sub_category=sub_category,
            metrics={"actual": 1.0},
            ts=old,
        )
        issues = QualityChecker().check_all([rec], source=source, category="macro")
        codes = [i.code for i in issues]
        assert (
            QualityIssueCode.TIMESTAMP_FRESHNESS not in codes
        ), f"{sub_category} 被 freshness 误伤: {codes}"


def test_non_calendar_old_record_still_flagged():
    """非日历类老记录仍报 TIMESTAMP_FRESHNESS（门禁效力不回退）。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    rec = _new_record(sub_category="FEDFUNDS", ts=old)
    issues = QualityChecker().check_all([rec], source="fred", category="macro")
    codes = [i.code for i in issues]
    assert QualityIssueCode.TIMESTAMP_FRESHNESS in codes


def test_treasury_auction_exempt_from_freshness():
    """treasury_auction 的 rec.timestamp 是拍卖事件日（90 天窗口含历史拍卖），
    不是采集时间；freshness 不应拦截，否则定时增量整批被 Silver 门禁丢弃。"""
    from data_center.monitoring.quality import QualityChecker, QualityIssueCode

    old = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    rec = _new_record(
        source="treasury",
        sub_category="treasury_auction",
        metrics={"tail_bp": 6.8, "bid_to_cover": 2.43, "date": "2026-09-05", "key": "91282CRX1"},
        ts=old,
    )
    issues = QualityChecker().check_all([rec], source="treasury", category="macro")
    codes = [i.code for i in issues]
    assert (
        QualityIssueCode.TIMESTAMP_FRESHNESS not in codes
    ), f"treasury_auction 被 freshness 误伤: {codes}"


def test_spec29_subcategory_whitelists():
    """新宏观 sub_category 必须豁免 freshness、跳过 cleaners；原文类绕 Silver。"""
    from data_center.monitoring.quality import (
        EVENT_DATE_SUB_CATEGORIES,
        HETEROGENEOUS_MACRO_SUB_CATEGORIES,
        TEXT_SUB_CATEGORIES,
    )

    expected = {"nfp_vintage", "adp_ner", "china_tsf", "ppi_component", "fed_text"}
    assert expected <= set(EVENT_DATE_SUB_CATEGORIES)
    # nfp/adp/社融/PPI 属历史序列，已整体 bypass Silver（CALENDAR 集合），无需再进 HETERO。
    assert {"treasury_auction"} <= set(HETEROGENEOUS_MACRO_SUB_CATEGORIES)
    assert TEXT_SUB_CATEGORIES == frozenset({"fed_text"})
