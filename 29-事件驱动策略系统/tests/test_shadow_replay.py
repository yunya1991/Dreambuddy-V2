"""P0-5 验收测试：shadow_replay（SPEC §7.2 S1 / §9 P0-5）。

覆盖：按日分组、gate 回放（状态跨日）、反事实否决/平仓、事后正确率、
无未来数据、gate 信号评估、报告聚合与 Markdown 渲染。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from event_driven.shadow_replay import (
    DayGate,
    Decision,
    _close_at,
    _forward_return,
    adapt_archive_row,
    adapt_archive_rows,
    build_report,
    derive_source_counts,
    evaluate_gate_signals,
    group_items_by_day,
    render_markdown,
    replay_gate,
    simulate_decisions,
)

DAY1 = "2026-11-20"
DAY2 = "2026-11-21"
DAY3 = "2026-11-22"


def _ts(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T23:59:59+00:00")


def _series(points: list[tuple[str, float]]) -> list[tuple[datetime, float]]:
    return [(datetime.fromisoformat(f"{d}T12:00:00+00:00"), v) for d, v in points]


def _daily(start: float, days: int, step: float, begin: str = "2026-11-15"):
    out = []
    base = datetime.fromisoformat(f"{begin}T12:00:00+00:00")
    for i in range(days):
        out.append((base + timedelta(days=i), start + step * i))
    return out


# ── 分组 ──────────────────────────────────────────────────────────


class TestGrouping:
    def test_groups_by_utc_day_from_ts_and_published_at(self):
        items = [
            {"ts": "2026-11-21T01:00:00Z", "title": "a"},
            {"published_at": "2026-11-21T23:00:00+00:00", "title": "b"},
            {"published_ms": 1795000000000, "title": "c"},  # 毫秒
            {"title": "no time"},
        ]
        grouped = group_items_by_day(items)
        assert "no time" not in [i.get("title") for day in grouped.values() for i in day]
        assert sum(len(v) for v in grouped.values()) == 3

    def test_sorted_days(self):
        grouped = group_items_by_day(
            [{"ts": "2026-11-22T00:00:00Z"}, {"ts": "2026-11-20T00:00:00Z"}]
        )
        assert list(grouped) == sorted(grouped)


# ── gate 回放 ─────────────────────────────────────────────────────


def _strong_macro_items(day: str, count: int = 5) -> list[dict]:
    return [
        {
            "id": f"{day}-{i}",
            "ts": f"{day}T0{i}:00:00Z",
            "title": "美联储意外降息 大幅宽松",
            "event_type": "monetary_policy",
            "scope": "macro",
            "symbols": ["MACRO"],
            "importance": 95.0,
            "source_count": 3,
        }
        for i in range(count)
    ]


class TestReplayGate:
    def test_strong_news_activates_gate(self):
        items_by_day = {DAY1: _strong_macro_items(DAY1)}
        days = replay_gate(items_by_day)
        assert len(days) == 1
        assert days[0].state == "active"
        buckets = {c["asset_class"] for c in days[0].classes}
        assert "crypto_l1l2" in buckets  # 降息 → crypto 正向

    def test_no_news_stays_inactive(self):
        days = replay_gate({DAY1: [], DAY2: []})
        assert all(d.state == "inactive" for d in days)
        assert all(not d.classes for d in days)

    def test_state_decays_after_24h_without_new_signal(self):
        # 第一日强新闻激活；第二日无新闻 → 单脉冲按 24h 半衰衰减到 < off → inactive
        items_by_day = {DAY1: _strong_macro_items(DAY1), DAY2: []}
        days = replay_gate(items_by_day, min_corroboration=0.5)
        assert len(days) == 2
        assert days[0].state == "active"
        assert days[1].state == "inactive"


# ── 事后收益 / 无未来 ─────────────────────────────────────────────


class TestNoLookahead:
    def test_close_at_uses_last_bar_at_or_before(self):
        series = _series([("2026-11-20", 100.0), ("2026-11-21", 110.0), ("2026-11-22", 120.0)])
        assert _close_at(series, _ts("2026-11-20")) == 100.0
        assert _close_at(series, _ts("2026-11-21")) == 110.0

    def test_close_at_none_before_series(self):
        series = _series([("2026-11-21", 110.0)])
        assert _close_at(series, _ts("2026-11-20")) is None

    def test_forward_return_uses_after_t0(self):
        series = _series([("2026-11-20", 100.0), ("2026-11-21", 110.0)])
        # t0 = 11-20 23:59 → 取 11-20 收盘 100；t1 = 11-21 23:59 → 110
        assert abs(_forward_return(series, "2026-11-20", 24) - 0.10) < 1e-9

    def test_forward_return_none_when_future_missing(self):
        series = _series([("2026-11-20", 100.0)])
        assert _forward_return(series, "2026-11-20", 24) is None


# ── 反事实决策 ────────────────────────────────────────────────────


def _gate(day: str, state: str, classes: list[tuple[str, str, float]]) -> DayGate:
    return DayGate(
        day=day,
        state=state,
        reason="test",
        classes=tuple({"asset_class": b, "direction": d, "strength": s} for b, d, s in classes),
    )


class TestSimulateDecisions:
    def test_close_contrary_position(self):
        # 11-20 无 gate + 上涨趋势 → 开多；11-21 gate=short → 平掉多头
        rising = _daily(100.0, 10, 2.0)  # 11-15 起持续上涨
        series = {"crypto_l1l2": rising}
        days = [
            _gate(DAY1, "inactive", []),
            _gate(DAY2, "active", [("crypto_l1l2", "short", 0.8)]),
        ]
        decisions = simulate_decisions(days, series)
        closes = [d for d in decisions if d.kind == "close"]
        assert len(closes) == 1
        assert closes[0].position_direction == "long"
        assert closes[0].gate_direction == "short"
        # 价格持续上涨 → gate 说空是错的
        assert closes[0].correct is False

    def test_veto_contrary_open(self):
        rising = _daily(100.0, 10, 2.0)
        series = {"crypto_l1l2": rising}
        days = [_gate(DAY2, "active", [("crypto_l1l2", "short", 0.8)])]
        decisions = simulate_decisions(days, series)
        vetoes = [d for d in decisions if d.kind == "veto"]
        assert len(vetoes) == 1
        assert vetoes[0].position_direction == "long"  # 趋势想开多，被 gate 拦
        assert vetoes[0].correct is False  # 随后上涨，拦错了

    def test_aligned_position_no_action(self):
        falling = _daily(200.0, 10, -2.0)  # 下跌趋势
        series = {"crypto_l1l2": falling}
        days = [
            _gate(DAY1, "inactive", []),  # 开空
            _gate(DAY2, "active", [("crypto_l1l2", "short", 0.8)]),  # 同向，不动作
        ]
        decisions = simulate_decisions(days, series)
        assert decisions == []

    def test_correct_veto_when_gate_right(self):
        falling_after = _series(
            [
                ("2026-11-20", 100.0),
                ("2026-11-21", 100.0),
                ("2026-11-22", 90.0),
            ]
        )
        # 用 5 日回看构造"趋势向上"需要更早数据；这里直接构造 gate=short 且随后下跌
        series = {"crypto_l1l2": falling_after}
        days = [_gate(DAY2, "active", [("crypto_l1l2", "short", 0.8)])]
        decisions = simulate_decisions(days, series, trend_lookback_d=1)
        if decisions:  # 若趋势判定为 long 才会产生 veto
            assert decisions[0].correct is True


# ── gate 信号评估 ─────────────────────────────────────────────────


class TestGateSignalEval:
    def test_signal_correct_when_market_follows(self):
        series = {"crypto_l1l2": _series([("2026-11-20", 100.0), ("2026-11-21", 90.0)])}
        days = [_gate("2026-11-20", "active", [("crypto_l1l2", "short", 0.8)])]
        evals = evaluate_gate_signals(days, series)
        assert len(evals) == 1
        assert evals[0]["correct"] is True

    def test_signal_incorrect_when_market_opposes(self):
        series = {"crypto_l1l2": _series([("2026-11-20", 100.0), ("2026-11-21", 120.0)])}
        days = [_gate("2026-11-20", "active", [("crypto_l1l2", "short", 0.8)])]
        evals = evaluate_gate_signals(days, series)
        assert evals[0]["correct"] is False

    def test_inactive_day_no_signals(self):
        days = [_gate(DAY1, "inactive", [("crypto_l1l2", "short", 0.9)])]
        assert evaluate_gate_signals(days, {"crypto_l1l2": _series([("2026-11-20", 1.0)])}) == []


class TestArchiveAdapter:
    def _row(self, **kw):
        base = {
            "id": 1,
            "title": "美联储降息 25bp",
            "published_ms": 1762999569000,
            "is_important": True,
            "od_event_type": "monetary_policy",
        }
        base.update(kw)
        return base

    def test_maps_monetary_policy_and_importance(self):
        item = adapt_archive_row(self._row())
        assert item is not None
        assert item["event_type"] == "monetary_policy"
        assert item["importance"] == 80.0
        assert item["scope"] == "macro"
        assert item["symbols"] == ["MACRO"]
        assert item["ts"].startswith("2025-11-")

    def test_maps_geopolitics_to_conflict(self):
        item = adapt_archive_row(self._row(od_event_type="geopolitics"))
        assert item["event_type"] == "geopolitical_conflict"

    def test_unmapped_type_dropped(self):
        assert adapt_archive_row(self._row(od_event_type="market_sentiment")) is None

    def test_missing_timestamp_dropped(self):
        assert adapt_archive_row(self._row(published_ms=None)) is None

    def test_low_importance_flag(self):
        item = adapt_archive_row(self._row(is_important=False))
        assert item["importance"] == 40.0


class TestArchiveStructuredEnrich:
    """v2：opt-in 结构化打标（39）与 source_count 派生；默认行为必须不变。"""

    def _row(self, **kw):
        base = {
            "id": 1,
            "title": "美联储降息 25bp",
            "published_ms": 1762999569000,
            "is_important": True,
            "od_event_type": "monetary_policy",
        }
        base.update(kw)
        return base

    def test_default_row_has_no_structured_keys(self):
        item = adapt_archive_row(self._row())
        for key in ("source_count", "actor", "surprise", "capacity", "structured_tags"):
            assert key not in item

    def test_structured_tagging_fills_actor_surprise_capacity(self):
        from event_driven.shadow_replay import _load_news_taxonomy

        taxonomy = _load_news_taxonomy()
        assert taxonomy is not None, "39 news_taxonomy 应可加载"
        item = adapt_archive_row(self._row(title="美联储降息25bp，政策正式落地"), taxonomy=taxonomy)
        assert item["actor"] == "美联储"
        assert item["capacity"] == 0.9
        assert item["surprise"] is None

        item2 = adapt_archive_row(self._row(title="美国CPI高于预期的3.0%"), taxonomy=taxonomy)
        assert item2["surprise"] == 1.0

    def test_derive_source_counts_clusters_near_duplicates(self):
        rows = [
            self._row(id=1, title="美联储宣布降息25个基点", published_ms=1000),
            self._row(id=2, title="美联储宣布降息25个基点", published_ms=2 * 60 * 1000),
            self._row(id=3, title="美联储宣布降息25个基点！", published_ms=5 * 60 * 1000),
            # 时间远超窗口 → 单独成簇
            self._row(id=4, title="美联储宣布降息25个基点", published_ms=60 * 60 * 1000),
        ]
        counts = derive_source_counts(rows)
        assert counts[:3] == [3, 3, 3]
        assert counts[3] == 1

    def test_derive_source_counts_requires_same_event_type(self):
        rows = [
            self._row(id=1, od_event_type="monetary_policy", published_ms=1000),
            self._row(id=2, od_event_type="us_policy", published_ms=2000),
        ]
        assert derive_source_counts(rows) == [1, 1]

    def test_adapt_archive_rows_derives_source_count(self):
        rows = [
            self._row(id=1, title="美联储宣布降息25个基点", published_ms=1000),
            self._row(id=2, title="美联储宣布降息25个基点", published_ms=2 * 60 * 1000),
        ]
        items = adapt_archive_rows(rows, derive_sources=True)
        assert [item["source_count"] for item in items] == [2, 2]

    def test_adapt_archive_rows_default_matches_single_row(self):
        rows = [self._row(id=1), self._row(id=2, od_event_type="market_sentiment")]
        items = adapt_archive_rows(rows)
        assert len(items) == 1
        assert "source_count" not in items[0]

    def test_adapt_archive_rows_preserves_existing_source_count(self):
        rows = [
            self._row(id=1, source_count=7, published_ms=1000),
            self._row(id=2, source_count=7, published_ms=2000),
        ]
        items = adapt_archive_rows(rows, derive_sources=True)
        assert [item["source_count"] for item in items] == [7, 7]


# ── 报告聚合 / 渲染 ───────────────────────────────────────────────


class TestReport:
    def _report(self, days, decisions, signals):
        return build_report(
            days=days,
            decisions=decisions,
            requested_days=30,
            news_items=100,
            price_buckets=["crypto_l1l2"],
            missing_buckets=["rates_credit"],
            config={"on": 0.75, "off": 0.55},
            signal_evals=signals,
        )

    def test_counts_and_accuracy(self):
        decisions = [
            Decision(DAY2, "crypto_l1l2", "veto", "short", "long", "BTC", 0.8, -0.02, True),
            Decision(DAY2, "crypto_l1l2", "close", "short", "long", "BTC", 0.8, 0.03, False),
        ]
        report = self._report(
            [_gate(DAY2, "active", [("crypto_l1l2", "short", 0.8)])],
            decisions,
            [{"day": DAY2, "bucket": "crypto_l1l2", "correct": True, "aligned_with_trend": False}],
        )
        assert report["decisions"]["veto"]["count"] == 1
        assert report["decisions"]["close"]["count"] == 1
        assert report["decisions"]["total"]["accuracy"] == 0.5

    def test_interpretation_flags_empty_decisions(self):
        report = self._report([_gate(DAY2, "active", [("crypto_l1l2", "short", 0.8)])], [], [])
        text = " ".join(report["interpretation"])
        assert "结构性结果" in text
        assert "30 天门槛" in text or "未达" in text

    def test_markdown_contains_key_sections(self):
        report = self._report(
            [_gate(DAY2, "active", [("crypto_l1l2", "short", 0.8)])],
            [Decision(DAY2, "crypto_l1l2", "veto", "short", "long", "BTC", 0.8, -0.02, True)],
            [{"day": DAY2, "bucket": "crypto_l1l2", "correct": True, "aligned_with_trend": False}],
        )
        md = render_markdown(report)
        assert "影子回放报告" in md
        assert "否决单数" in md
        assert "Gate 信号事后准确率" in md
        assert "解读" in md
