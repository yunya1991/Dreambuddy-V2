"""abc_sample_builder 单元测试（SPEC-29 §9 P1-7 样本回填）。

覆盖：
* 宏观过滤 + 去重口径；
* 前瞻收益严格取 t0 之后的 bar（禁止未来数据）；
* 统计基线只用事件时点之前的历史（自身结果不得进入自身统计）；
* 缺价 / 缺前瞻的样本丢弃并计入 coverage；
* CLI 在归档缺失时直接报错（不造合成数据）。
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from event_driven.abc_sample_builder import (
    CLOSE_COST_BPS,
    DEFAULT_CLOSE_COST_BPS,
    build_samples,
    close_cost_for,
    dedup_events,
    entry_forward_return,
    forward_return,
    history_stats,
    trailing_zscore,
)
from event_driven.event_asset_matrix import sign

_29_DIR = Path(__file__).resolve().parents[1]
_UTC = timezone.utc


def _series(prices: list[float], start: datetime = datetime(2025, 9, 1, tzinfo=_UTC)):
    return [(start + timedelta(days=i), float(px)) for i, px in enumerate(prices)]


# ── 1. 宏观过滤 + 去重 ────────────────────────────────────────────


def test_build_samples_dual_horizons():
    start = datetime(2025, 9, 1, tzinfo=_UTC)
    series = [(start + timedelta(hours=i), 100.0 + i) for i in range(72)]
    events = [
        {
            "ts": (start + timedelta(hours=2)).isoformat(),
            "event_type": "monetary_policy",
            "title": "美联储降息落地",
        }
    ]
    result = build_samples(events, {"crypto_l1l2": series}, forward_h=24, horizons=(4, 24))
    row = result["samples"][0]
    assert row["forward_return"] == row["forward_return_24h"]
    assert row["forward_return_4h"] is not None
    assert row["forward_return_4h"] != row["forward_return_24h"]
    assert {"vol20", "mom20", "ma_dist", "dd60"} <= set(row["features"])


def test_dedup_keeps_macro_and_removes_duplicate_headline():
    items = [
        {
            "ts": "2025-09-01T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        },
        {
            "ts": "2025-09-01T11:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        },
        {
            "ts": "2025-09-02T10:00:00+00:00",
            "event_type": "regulation_enforcement",
            "title": "某交易所被起诉",
        },
        {
            "ts": "2025-09-03T10:00:00+00:00",
            "event_type": "macro_data",
            "title": "美国8月CPI低于预期",
        },
    ]
    events = dedup_events(items)
    assert [e["event_type"] for e in events] == ["monetary_policy", "macro_data"]
    assert events[0]["title"] == "美联储宣布降息25个基点"


def test_dedup_accepts_ms_timestamp_and_drops_bad_rows():
    ms = int(datetime(2025, 9, 1, 10, tzinfo=_UTC).timestamp() * 1000)
    items = [
        {"ts": ms, "event_type": "fomc", "title": "美联储维持利率不变"},
        {"ts": "not-a-time", "event_type": "monetary_policy", "title": "坏时间"},
        {"event_type": "monetary_policy", "title": "缺时间"},
    ]
    events = dedup_events(items)
    assert len(events) == 1
    # fomc 是 legacy 类型，应归一化为 monetary_policy
    assert events[0]["event_type"] == "monetary_policy"


def test_dedup_derives_actor_and_credibility_from_title():
    events = dedup_events(
        [
            {
                "ts": "2025-09-01T10:00:00+00:00",
                "event_type": "geopolitical_conflict",
                "title": "白宫宣布中东冲突全面升级",
            }
        ]
    )
    assert events[0]["actor"] == "白宫"
    assert events[0]["credibility"] >= 0.4
    assert events[0]["source_count"] == 1


def test_dedup_detects_multi_source_phrase():
    events = dedup_events(
        [
            {
                "ts": "2025-09-01T10:00:00+00:00",
                "event_type": "geopolitical_conflict",
                "title": "多家媒体综合报道：中东冲突升级",
            }
        ]
    )
    assert events[0]["source_count"] == 2
    assert events[0].get("actor") is None


def test_dedup_defaults_single_source_without_actor():
    events = dedup_events(
        [
            {
                "ts": "2025-09-01T10:00:00+00:00",
                "event_type": "monetary_policy",
                "title": "美联储降息25个基点",
            }
        ]
    )
    assert events[0]["actor"] == "美联储"
    assert events[0]["source_count"] == 1


def test_source_fields_propagate_to_samples():
    """来源门字段（actor/credibility/source_count）必须透传到样本行。"""
    start = datetime(2025, 9, 1, tzinfo=_UTC)
    series = [(start + timedelta(hours=i), 100.0 + i) for i in range(72)]
    items = [
        {
            "ts": (start + timedelta(hours=2)).isoformat(),
            # 2026-12-22：geopolitical_conflict 已改为只收紧、不产样本方向；
            # 本用例只验证来源门字段透传，故换用宏观白名单内仍有方向的货币收紧。
            "event_type": "macro.monetary.rate_decision",
            "title": "美联储宣布加息50个基点并暗示继续收紧",
            "actor": "白宫",
            "credibility": 0.95,
            "source_count": 3,
        }
    ]
    events = dedup_events(items)
    assert events[0]["actor"] == "白宫"
    assert events[0]["source_count"] == 3
    result = build_samples(events, {"crypto_l1l2": series}, forward_h=24, horizons=(4, 24))
    row = result["samples"][0]
    assert row["actor"] == "白宫"
    assert row["credibility"] == 0.95
    assert row["source_count"] == 3


def test_dedup_propagates_sentiment_to_polarity():
    """归档情绪经 dedup → build_samples 后必须写入 event_polarity。"""
    start = datetime(2025, 9, 1, tzinfo=_UTC)
    series = [(start + timedelta(hours=i), 100.0 + i) for i in range(72)]
    items = [
        {
            "id": "news-1",
            "ts": (start + timedelta(hours=2)).isoformat(),
            "event_type": "monetary_policy",
            "title": "美联储降息落地",
            "sentiment": {
                "score": 0.8,
                "confidence": 0.7,
                "scale": "minus_one_to_one",
                "source": "finbert_backfill",
            },
        }
    ]
    events = dedup_events(items)
    assert events[0]["sentiment"]["score"] == 0.8
    result = build_samples(events, {"crypto_l1l2": series}, forward_h=24, horizons=(4, 24))
    row = result["samples"][0]
    assert row["event_polarity"]["score"] == pytest.approx(0.9)
    assert row["event_polarity"]["label"] == "bullish"
    assert row["event_polarity"]["source"] == "finbert_backfill"
    assert row["type_polarity_consistency"] == "aligned"


# ── 2. 前瞻收益 ───────────────────────────────────────────────────


def test_forward_return_uses_only_bar_after_t0():
    series = _series([100, 110, 121])
    t0 = datetime(2025, 9, 1, 1, tzinfo=_UTC)
    assert forward_return(series, t0, 24.0) == pytest.approx(0.1)

    t1 = datetime(2025, 9, 2, 1, tzinfo=_UTC)
    assert forward_return(series, t1, 24.0) == pytest.approx(0.1)


def test_forward_return_none_when_no_new_bar_or_before_series():
    series = _series([100, 110, 121])
    assert forward_return(series, datetime(2025, 9, 3, 0, tzinfo=_UTC), 24.0) is None
    assert forward_return(series, datetime(2025, 8, 31, tzinfo=_UTC), 24.0) is None
    assert forward_return([], datetime(2025, 9, 1, tzinfo=_UTC), 24.0) is None


def test_entry_forward_return_excludes_pre_event_bar():
    """G1：entry 必须严格取 t0 之后第一根 bar，不能用 t0 前最后一根。"""
    start = datetime(2025, 9, 1, tzinfo=_UTC)
    times = [start + timedelta(hours=i) for i in range(6)]
    closes = [100.0, 110.0, 121.0, 121.0, 121.0, 121.0]
    t0 = start + timedelta(minutes=30)
    legacy = forward_return(list(zip(times, closes, strict=True)), t0, 2.0)
    entry, entry_ts = entry_forward_return(list(zip(times, closes, strict=True)), t0, 2.0)
    assert legacy == pytest.approx(0.21)
    assert entry == pytest.approx(0.1)
    assert entry_ts == times[1].isoformat()


def test_build_samples_emits_entry_labels():
    """样本必须携带 entry_ts 与 forward_return_confirm_*，供 G1/G2 使用。"""
    start = datetime(2025, 9, 1, tzinfo=_UTC)
    series = [(start + timedelta(hours=i), 100.0 + i) for i in range(72)]
    events = [
        {
            "ts": (start + timedelta(minutes=30)).isoformat(),
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        }
    ]
    result = build_samples(events, {"crypto_l1l2": series}, forward_h=24, horizons=(4, 24))
    row = result["samples"][0]
    assert row["entry_ts"] == series[1][0].isoformat()
    assert row["forward_return_confirm"] == pytest.approx(row["forward_return_confirm_24h"])
    assert row["forward_return_confirm_4h"] is not None


# ── 3. zscore 无未来数据 ──────────────────────────────────────────


def test_trailing_zscore_ignores_bars_after_t0():
    series = _series([float(100 + i) for i in range(20)])
    t0 = series[-1][0] + timedelta(hours=1)
    z = trailing_zscore(series, t0, window=20)
    assert z is not None and z > 0

    polluted = series + [(series[-1][0] + timedelta(days=1), 100000.0)]
    assert trailing_zscore(polluted, t0, window=20) == pytest.approx(z)


def test_trailing_zscore_none_when_window_incomplete():
    series = _series([100.0] * 5)
    assert trailing_zscore(series, series[-1][0] + timedelta(hours=1), window=20) is None


# ── 4. 历史统计只用 t0 之前 ────────────────────────────────────────


def test_history_stats_requires_two_points():
    assert history_stats([]) is None
    assert history_stats([0.01]) is None
    mean, t_value = history_stats([0.01, 0.02])
    assert mean == pytest.approx(0.015)
    assert t_value > 0


# ── 5. 事件极性/一致性写入样本 ────────────────────────────────────


def test_sample_writes_event_polarity_and_consistency():
    start = datetime(2025, 9, 1, tzinfo=_UTC)
    series = [(start + timedelta(hours=i), 100.0 + i) for i in range(72)]
    events = [
        {
            "ts": (start + timedelta(hours=2)).isoformat(),
            "event_type": "monetary_policy",
            "title": "美联储降息落地",
            "sentiment": {
                "score": 0.9,
                "confidence": 0.8,
                "scale": "zero_to_one",
                "source": "unit-test",
            },
        }
    ]
    result = build_samples(events, {"crypto_l1l2": series}, forward_h=24, horizons=(4, 24))
    row = result["samples"][0]
    assert row["event_polarity"]["label"] == "bullish"
    assert row["event_polarity"]["confidence"] == 0.8
    assert row["type_polarity_consistency"] == "aligned"
    assert row["polarity_market_consistency"] == "aligned"
    assert row["market_direction"] == 1


def test_sample_without_sentiment_writes_unknown():
    start = datetime(2025, 9, 1, tzinfo=_UTC)
    series = [(start + timedelta(hours=i), 100.0 + i) for i in range(72)]
    events = [
        {
            "ts": (start + timedelta(hours=2)).isoformat(),
            "event_type": "monetary_policy",
            "title": "美联储降息落地",
        }
    ]
    result = build_samples(events, {"crypto_l1l2": series}, forward_h=24, horizons=(4, 24))
    row = result["samples"][0]
    assert row["event_polarity"]["label"] == "unknown"
    assert row["event_polarity"]["confidence"] == 0.0
    assert row["type_polarity_consistency"] == "unknown"
    assert row["polarity_market_consistency"] == "unknown"


def test_build_samples_stat_excludes_own_outcome():
    series = _series([100, 110, 120, 130, 140, 150])
    events = [
        {
            "ts": "2025-09-01T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        },
        {
            "ts": "2025-09-02T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储再降息25个基点",
        },
        {
            "ts": "2025-09-03T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储降息落地",
        },
    ]
    result = build_samples(events, {"crypto_l1l2": series})
    samples = result["samples"]
    assert len(samples) == 3

    assert samples[0]["stat"]["history_n"] == 0
    assert samples[0]["stat"]["usable"] is False
    assert samples[1]["stat"]["history_n"] == 1
    assert samples[1]["stat"]["usable"] is False

    prior = [samples[0]["forward_return"], samples[1]["forward_return"]]
    expected = sum(prior) / 2.0
    assert samples[2]["stat"]["history_n"] == 2
    assert samples[2]["stat"]["usable"] is True
    assert samples[2]["stat"]["car"] == pytest.approx(round(expected, 6))
    # 自身结果不得进入自身统计
    assert samples[2]["stat"]["car"] != pytest.approx(
        round((sum(prior) + samples[2]["forward_return"]) / 3.0, 6)
    )


# ── 5. 样本字段与费用 ─────────────────────────────────────────────


def test_build_samples_fields_and_llm_absent():
    series = _series([100, 110, 120])
    events = [
        {
            "ts": "2025-09-01T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        }
    ]
    result = build_samples(events, {"crypto_l1l2": series})
    row = result["samples"][0]
    assert row["asset_class"] == "crypto_l1l2"
    assert row["matrix_score"] == pytest.approx(
        sign("monetary_policy", "easing", "crypto_l1l2") / 2.0
    )
    assert row["forward_return"] == pytest.approx(0.1)
    assert row["llm"] is None
    assert row["close_cost"] == pytest.approx(CLOSE_COST_BPS["crypto_l1l2"] / 10000.0)
    assert row["event_type"] == "monetary_policy"
    assert row["sub_type"] == "easing"


def test_close_cost_defaults():
    assert close_cost_for("crypto_l3l4") == pytest.approx(CLOSE_COST_BPS["crypto_l3l4"] / 10000.0)
    assert close_cost_for("us_index") == pytest.approx(DEFAULT_CLOSE_COST_BPS / 10000.0)


# ── 6. 缺价 / 缺前瞻丢弃并计入 coverage ───────────────────────────


def test_build_samples_drops_missing_price_and_forward():
    series = _series([100, 110, 120])
    events = [
        {
            "ts": "2025-09-01T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        },
        {
            "ts": "2025-09-05T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储降息但已无后续行情",
        },
    ]
    result = build_samples(events, {"crypto_l1l2": series})
    cov = result["coverage"]
    assert len(result["samples"]) == 1
    assert cov["dropped_no_series"] > 0  # 其余 10 个桶无价格
    assert cov["dropped_no_forward"] == 1  # 第二条事件超出价格末尾
    assert cov["llm_available"] is False


def test_build_samples_no_target_bucket_is_skipped():
    events = [
        {
            "ts": "2025-09-01T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "市场静待美联储决议",
        }
    ]
    result = build_samples(events, {"crypto_l1l2": _series([100, 110])})
    assert result["samples"] == []
    assert result["coverage"]["skipped_no_target"] == 1


# ── 7. 54 证据特征（可选，默认关闭，FAIL-OPEN）────────────────────


def test_build_samples_with_evidence_provider():
    series = _series([100, 110, 120, 130, 140, 150])
    events = [
        {
            "ts": "2025-09-01T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        }
    ]
    calls: list[dict] = []

    def provider(*, event_type, sub_type, t0, targets, prior_event_dates):
        calls.append(
            {
                "event_type": event_type,
                "t0": t0,
                "targets": dict(targets),
                "prior": list(prior_event_dates),
            }
        )
        return {bucket: {"ev_car": 0.01, "ev_usable_n": 1.0} for bucket in targets}

    result = build_samples(events, {"crypto_l1l2": series}, evidence_provider=provider)
    row = result["samples"][0]
    assert row["evidence_features"]["ev_car"] == pytest.approx(0.01)
    assert result["coverage"]["evidence_enabled"] is True
    assert result["coverage"]["evidence_events_ok"] == 1
    assert calls and calls[0]["event_type"] == "monetary_policy"


def test_build_samples_evidence_prior_dates_accumulate():
    series = _series([100, 110, 120, 130, 140, 150, 160, 170])
    events = [
        {
            "ts": "2025-09-01T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        },
        {
            "ts": "2025-09-04T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储再降息25个基点",
        },
    ]
    seen: list[int] = []

    def provider(*, event_type, sub_type, t0, targets, prior_event_dates):
        seen.append(len(prior_event_dates))
        return {}

    build_samples(events, {"crypto_l1l2": series}, evidence_provider=provider)
    assert seen == [0, 1]


def test_build_samples_without_evidence_keeps_legacy_shape():
    series = _series([100, 110, 120])
    events = [
        {
            "ts": "2025-09-01T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        }
    ]
    result = build_samples(events, {"crypto_l1l2": series})
    assert "evidence_features" not in result["samples"][0]
    assert result["coverage"]["evidence_enabled"] is False


def test_build_samples_evidence_failure_is_fail_open():
    series = _series([100, 110, 120])
    events = [
        {
            "ts": "2025-09-01T10:00:00+00:00",
            "event_type": "monetary_policy",
            "title": "美联储宣布降息25个基点",
        }
    ]

    def provider(**kwargs):
        raise RuntimeError("54 unavailable")

    result = build_samples(events, {"crypto_l1l2": series}, evidence_provider=provider)
    assert result["samples"]
    assert result["samples"][0]["evidence_features"] == {}
    assert result["coverage"]["evidence_failed_events"] == 1


# ── 8. CLI 归档缺失硬报错 ─────────────────────────────────────────


def test_cli_missing_archive_returns_error(tmp_path):
    script = _29_DIR / "scripts" / "build_event_samples.py"
    spec = importlib.util.spec_from_file_location("build_event_samples", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    code = module.main(
        [
            "--archive",
            str(tmp_path / "missing.jsonl.gz"),
            "--out",
            str(tmp_path / "samples.jsonl"),
        ]
    )
    assert code == 2
    assert not (tmp_path / "samples.jsonl").exists()
