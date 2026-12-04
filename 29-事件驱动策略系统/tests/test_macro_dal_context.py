"""RED/GREEN: macro_dal_context — FedWatch 概率变化与实际利率的 DAL 上下文。

口径：prob_change_7d = Δhike − Δcut；历史不足不伪造趋势；陈旧数据降级。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from event_driven.macro_calendar_source import MacroCalendarSource, MacroRelease
from event_driven.macro_dal_context import MacroDalContext
from event_driven.macro_event_source import MacroEventSource

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def _mk_db(path, rows, source="cme"):
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE mm_metrics (
            source TEXT, sub_category TEXT, metric_name TEXT,
            metric_value REAL, timestamp INTEGER,
            PRIMARY KEY (source, sub_category, metric_name, timestamp))""")
    conn.executemany(
        "INSERT OR REPLACE INTO mm_metrics VALUES (?,?,?,?,?)",
        [(source, *row) for row in rows],
    )
    conn.commit()
    conn.close()


def _fedwatch(hours_ago: float, hike: float, cut: float):
    ts = int((NOW - timedelta(hours=hours_ago)).timestamp())
    return [
        ("fedwatch", "hike_prob", hike, ts),
        ("fedwatch", "cut_prob", cut, ts),
    ]


def _ctx(db, **kw):
    return MacroDalContext(db_path=db, now_fn=lambda: NOW, **kw)


class TestProbChange:
    def test_hike_expectation_rising(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, _fedwatch(24 * 7, 0.05, 0.40) + _fedwatch(1, 0.25, 0.20))
        out = _ctx(db)(None, "pre_event")
        # Δhike=+0.20，Δcut=−0.20 → +0.40（紧缩预期升温）
        assert out["prob_change_7d"] == pytest.approx(0.40, abs=1e-6)
        assert out.get("degraded") is not True

    def test_cut_expectation_rising_is_negative(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, _fedwatch(24 * 7, 0.0, 0.10) + _fedwatch(1, 0.0, 0.35))
        out = _ctx(db)(None, "pre_event")
        assert out["prob_change_7d"] == pytest.approx(-0.25, abs=1e-6)

    def test_short_history_does_not_fake_trend(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, _fedwatch(2, 0.0, 0.10) + _fedwatch(1, 0.0, 0.60))
        out = _ctx(db)(None, "pre_event")
        assert out["prob_change_7d"] == 0.0
        assert out["prob_history_short"] is True

    def test_stale_fedwatch_degrades(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, _fedwatch(10, 0.0, 0.10))
        out = _ctx(db)(None, "pre_event")
        assert out["degraded"] is True
        assert out["degraded_reason"] == "fedwatch_stale"

    def test_empty_db_is_fail_open(self, tmp_path):
        out = _ctx(tmp_path / "absent.db")(None, "pre_event")
        assert "prob_change_7d" not in out
        assert out.get("degraded") is not True


class TestRealRate:
    def test_dfii10_delta_bp(self, tmp_path):
        db = tmp_path / "m.db"
        rows = _fedwatch(1, 0.2, 0.2)
        for days, value in ((6, 1.80), (0.1, 2.00)):
            ts = int((NOW - timedelta(days=days)).timestamp())
            rows.append(("DFII10", "value", value, ts))
        _mk_db(db, rows)
        out = _ctx(db)(None, "pre_event")
        assert out["dfii10_delta_5d_bp"] == pytest.approx(20.0, abs=1e-6)

    def test_stale_fred_not_used_for_confirmation(self, tmp_path):
        db = tmp_path / "m.db"
        rows = _fedwatch(1, 0.2, 0.2)
        rows.append(("DFII10", "value", 2.0, int((NOW - timedelta(days=20)).timestamp())))
        _mk_db(db, rows)
        out = _ctx(db)(None, "pre_event")
        assert out["dfii10_stale"] is True
        assert "dfii10_delta_5d_bp" not in out
        assert out.get("degraded") is not True  # FRED 陈旧不单独降级整轨


class TestPostEventActual:
    """事后重定价：actual 只在公布后消费（H8），surprise_z 由历史 surprise σ 标准化。"""

    _SURPRISES = (10, -10, 20, -20, 30, -30, 40, -40, 50, -50, 0, 0)

    def _release(self, **over):
        base = {
            "event_id": "nfp.today",
            "event_type": "nfp",
            "subtype": "employment_situation",
            "release_at": NOW - timedelta(minutes=30),
            "title": "Non-Farm Employment Change",
            "expected": 92.0,
            "previous": 165.0,
        }
        base.update(over)
        return MacroRelease(**base)

    def _surprise_rows(self):
        rows = []
        for index, value in enumerate(self._SURPRISES, 1):
            ts = int((NOW - timedelta(days=30 * index)).timestamp())
            rows.append(("us_macro_calendar", "us_nfp_surprise", float(value), ts))
        return rows

    def test_post_release_computes_surprise_z_from_history(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._surprise_rows(), source="forexfactory")
        out = _ctx(db)(self._release(actual=200.0), "repricing")
        assert out["actual"] == 200.0
        # σ = stdev(±10,±20,±30,±40,±50,0,0) ≈ 31.62；z=(200-92)/σ ≈ 3.42
        assert out["surprise_z"] == pytest.approx(108.0 / 31.6228, abs=0.02)

    def test_actual_falls_back_to_metrics_on_release_date(self, tmp_path):
        db = tmp_path / "m.db"
        rows = self._surprise_rows()
        rows.append(
            (
                "us_macro_calendar",
                "us_nfp_actual",
                200.0,
                int(self._release().release_at.timestamp()) + 5400,
            )
        )
        _mk_db(db, rows, source="forexfactory")
        out = _ctx(db)(self._release(), "release")
        assert out["actual"] == 200.0
        assert "surprise_z" in out

    def test_pre_phase_never_consumes_actual(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._surprise_rows(), source="forexfactory")
        out = _ctx(db)(self._release(actual=200.0), "pre_event")
        assert "actual" not in out
        assert "surprise_z" not in out

    def test_short_history_keeps_actual_without_z(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._surprise_rows()[:2], source="forexfactory")
        out = _ctx(db)(self._release(actual=200.0), "repricing")
        assert out["actual"] == 200.0
        assert "surprise_z" not in out


class TestEndToEnd:
    def test_macro_source_direction_via_dal_context(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(
            db,
            _fedwatch(24 * 7, 0.05, 0.40)
            + _fedwatch(1, 0.25, 0.20)
            + [
                ("DFII10", "value", 1.8, int((NOW - timedelta(days=6)).timestamp())),
                ("DFII10", "value", 2.0, int((NOW - timedelta(hours=2)).timestamp())),
            ],
        )
        release = NOW + timedelta(hours=3)
        calendar = MacroCalendarSource(
            provider=lambda: [
                {
                    "event_id": "cpi.t",
                    "event_time": release.isoformat(),
                    "event_type": "cpi",
                    "subtype": "cpi",
                    "title": "CPI",
                    "expected": 3.1,
                }
            ]
        )
        source = MacroEventSource(calendar, context_provider=_ctx(db), tracker=None)
        payload = source.evaluate_gate_view(NOW)
        assert payload["component"]["direction"] == "short"
        assert payload["component"]["strength"] >= 0.85  # 概率 + 实际利率双确认
        assert payload["open_block"]["mode"] == "none"
        assert "crypto_l1l2" in payload["view"]


class TestSemanticInjection:
    """B 阶段语义字段：按 event_type 从 mm_metrics 注入，缺数据 fail-open。"""

    @staticmethod
    def _rows(sub_category: str, values: list[float]):
        """values 从旧到新，每周一条（宏观数据足够稀疏，落在 400 天窗口内）。"""
        rows = []
        n = len(values)
        for i, v in enumerate(values):
            ts = int((NOW - timedelta(days=7 * (n - 1 - i))).timestamp())
            rows.append((sub_category, "value", float(v), ts))
        return rows

    def test_nfp_injects_unemployment_and_participation(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(
            db,
            self._rows("UNRATE", [4.0, 4.2]) + self._rows("CIVPART", [61.8, 62.0]),
            source="fred",
        )
        out = _ctx(db)(SimpleNamespace(event_type="nfp"), "pre_event")
        assert out["unemployment_rate"] == 4.2
        assert out["unemployment_rate_prev"] == 4.0
        assert out["participation_rate"] == 62.0
        assert out["participation_rate_prev"] == 61.8

    def test_jobless_claims_injects_four_week_mean(self, tmp_path):
        db = tmp_path / "m.db"
        # 前 4 周=200，后 4 周=240 → avg=240，prev_avg=200
        _mk_db(db, self._rows("ICSA", [200, 200, 200, 200, 240, 240, 240, 240]), source="fred")
        out = _ctx(db)(SimpleNamespace(event_type="jobless_claims"), "pre_event")
        assert out["claims_4w_avg"] == 240.0
        assert out["claims_4w_avg_prev"] == 200.0

    def test_jolts_injects_quit_rate_pair(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._rows("JTSQUR", [2.3, 2.0]), source="fred")
        out = _ctx(db)(SimpleNamespace(event_type="jolts"), "pre_event")
        assert out["quit_rate"] == 2.0
        assert out["quit_rate_prev"] == 2.3

    def test_tga_injects_balance_pair(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._rows("WTREGEN", [600, 800]), source="fred")
        out = _ctx(db)(SimpleNamespace(event_type="tga"), "pre_event")
        assert out["tga_balance"] == 800
        assert out["tga_balance_prev"] == 600

    def test_rrp_injects_balance_pair(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._rows("RRPONTSYD", [300, 0]), source="fred")
        out = _ctx(db)(SimpleNamespace(event_type="rrp"), "pre_event")
        assert out["rrp_balance"] == 0
        assert out["rrp_balance_prev"] == 300

    def test_fail_open_when_series_missing(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, [], source="fred")
        out = _ctx(db)(SimpleNamespace(event_type="nfp"), "pre_event")
        assert "unemployment_rate" not in out
        assert "participation_rate" not in out

    def test_irrelevant_event_type_not_injected(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._rows("UNRATE", [4.0, 4.2]) + self._rows("ICSA", [200, 240]), source="fred")
        out = _ctx(db)(SimpleNamespace(event_type="cpi"), "pre_event")
        for key in (
            "unemployment_rate",
            "claims_4w_avg",
            "quit_rate",
            "tga_balance",
            "rrp_balance",
        ):
            assert key not in out


class TestBatch2SemanticInjection:
    """B 方案 batch-2：retail / gdp / boj / ecb / auction 语义字段注入（fail-open）。"""

    @staticmethod
    def _rows(sub_category: str, values: list[float], metric_name: str = "value"):
        rows = []
        n = len(values)
        for i, v in enumerate(values):
            ts = int((NOW - timedelta(days=7 * (n - 1 - i))).timestamp())
            rows.append((sub_category, metric_name, float(v), ts))
        return rows

    def test_retail_injects_headline_control_and_real_mom(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(
            db,
            self._rows("RSAFS", [100, 100.5])
            + self._rows("RSXFS", [100, 100.8])
            + self._rows("CPIAUCSL", [100, 100.2]),
            source="fred",
        )
        out = _ctx(db)(SimpleNamespace(event_type="retail_sales"), "pre_event")
        assert out["retail_headline"] == 100.5
        assert out["retail_headline_mom"] == pytest.approx(0.5)
        assert out["retail_control_group"] == 100.8
        assert out["retail_control_group_mom"] == pytest.approx(0.8)
        # 实际环比 = 控制组环比 − CPI 环比 = 0.8 − 0.2
        assert out["retail_real_mom"] == pytest.approx(0.6)

    def test_retail_real_mom_absent_without_cpi(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._rows("RSXFS", [100, 100.8]), source="fred")
        out = _ctx(db)(SimpleNamespace(event_type="retail_sales"), "pre_event")
        assert out["retail_control_group_mom"] == pytest.approx(0.8)
        assert "retail_real_mom" not in out

    def test_gdp_injects_growth_and_consumption_annualized(self, tmp_path):
        db = tmp_path / "m.db"
        # GDPC1 100→100.93 ≈ 年化 +3.8%；PCEC 100→100.1 ≈ 年化 +0.4%
        _mk_db(
            db,
            self._rows("GDPC1", [100, 100.93]) + self._rows("PCEC", [100, 100.1]),
            source="fred",
        )
        out = _ctx(db)(SimpleNamespace(event_type="gdp"), "pre_event")
        assert out["gdp_growth_pct"] == pytest.approx(3.8, abs=0.05)
        assert out["gdp_consumption_pct"] == pytest.approx(0.4, abs=0.02)
        # release 无 release_at → 不派生轮次（fail-open）
        assert "gdp_estimate_round" not in out

    def test_gdp_estimate_round_advance(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._rows("GDPC1", [100, 100.93]), source="fred")
        # 2026 Q1 结束于 3-31，4-30 发布 = 30 天 → advance
        rel = SimpleNamespace(
            event_type="gdp", release_at=datetime(2026, 4, 30, tzinfo=timezone.utc)
        )
        assert _ctx(db)(rel, "pre_event")["gdp_estimate_round"] == "advance"

    def test_gdp_estimate_round_second_and_third(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._rows("GDPC1", [100, 100.93]), source="fred")
        rel2 = SimpleNamespace(
            event_type="gdp", release_at=datetime(2026, 5, 30, tzinfo=timezone.utc)
        )
        assert _ctx(db)(rel2, "pre_event")["gdp_estimate_round"] == "second"
        rel3 = SimpleNamespace(
            event_type="gdp", release_at=datetime(2026, 6, 30, tzinfo=timezone.utc)
        )
        assert _ctx(db)(rel3, "pre_event")["gdp_estimate_round"] == "third"

    def test_boj_injects_policy_rate_pair(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._rows("IRSTCI01JPM156N", [0.1, 0.5]), source="fred")
        out = _ctx(db)(SimpleNamespace(event_type="boj"), "pre_event")
        assert out["boj_policy_rate"] == 0.5
        assert out["boj_policy_rate_prev"] == 0.1

    def test_ecb_injects_deposit_rate_pair(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, self._rows("ECBDFR", [4.25, 4.5]), source="fred")
        out = _ctx(db)(SimpleNamespace(event_type="ecb"), "pre_event")
        assert out["ecb_deposit_rate"] == 4.5
        assert out["ecb_deposit_rate_prev"] == 4.25

    def test_auction_injects_tail_and_bid_to_cover(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(
            db,
            self._rows("treasury_auction", [0.5, 2.5], metric_name="tail_bp")
            + self._rows("treasury_auction", [2.2], metric_name="bid_to_cover"),
            source="treasury",
        )
        out = _ctx(db)(SimpleNamespace(event_type="auction"), "pre_event")
        assert out["auction_tail_bp"] == 2.5
        assert out["auction_tail_bp_prev"] == 0.5
        assert out["auction_bid_to_cover"] == 2.2

    def test_fail_open_when_series_missing(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(db, [], source="fred")
        prefixes = ("retail_", "gdp_", "boj_", "ecb_", "auction_")
        for et in ("retail_sales", "gdp", "boj", "ecb", "auction"):
            out = _ctx(db)(SimpleNamespace(event_type=et), "pre_event")
            assert not any(k.startswith(prefixes) for k in out), et

    def test_irrelevant_event_type_not_injected(self, tmp_path):
        db = tmp_path / "m.db"
        _mk_db(
            db,
            self._rows("RSAFS", [100, 100.5])
            + self._rows("GDPC1", [100, 100.93])
            + self._rows("ECBDFR", [4.25, 4.5])
            + self._rows("IRSTCI01JPM156N", [0.1, 0.5])
            + self._rows("treasury_auction", [0.5, 2.5], metric_name="tail_bp"),
            source="fred",
        )
        out = _ctx(db)(SimpleNamespace(event_type="cpi"), "pre_event")
        for key in (
            "retail_headline",
            "retail_real_mom",
            "gdp_growth_pct",
            "gdp_estimate_round",
            "boj_policy_rate",
            "ecb_deposit_rate",
            "auction_tail_bp",
        ):
            assert key not in out
