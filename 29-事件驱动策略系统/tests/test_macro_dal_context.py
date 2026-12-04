"""RED/GREEN: macro_dal_context — FedWatch 概率变化与实际利率的 DAL 上下文。

口径：prob_change_7d = Δhike − Δcut；历史不足不伪造趋势；陈旧数据降级。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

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
