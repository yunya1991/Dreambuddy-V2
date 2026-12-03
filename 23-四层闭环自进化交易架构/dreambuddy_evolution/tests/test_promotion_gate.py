"""上线门禁 + 月度退化检测 单测."""

from __future__ import annotations

from dreambuddy_evolution.core.promotion_gate import assess_candidate, detect_regression


def _m(mae, sharpe, dd):
    return {"mae_mean": mae, "sharpe_per_step": sharpe, "max_drawdown": dd}


class TestAssessCandidate:
    def test_promote_when_beats_both(self):
        cand = _m(400, 2.5, -0.03)
        online = _m(500, 2.0, -0.04)
        bench = _m(510, 2.08, -0.041)
        res = assess_candidate(cand, online, bench)
        assert res["promote"] is True

    def test_reject_when_not_beat_benchmark_sharpe(self):
        # 优于在线，但夏普未超过基准 → 拒绝
        cand = _m(400, 2.05, -0.03)
        online = _m(500, 2.0, -0.04)
        bench = _m(510, 2.08, -0.041)
        res = assess_candidate(cand, online, bench)
        assert res["promote"] is False
        assert any("benchmark.sharpe" in r for r in res["reasons"])

    def test_reject_when_worse_than_online(self):
        cand = _m(400, 2.5, -0.03)
        online = _m(500, 2.6, -0.04)  # 在线夏普更高
        bench = _m(510, 2.08, -0.041)
        res = assess_candidate(cand, online, bench)
        assert res["promote"] is False

    def test_missing_metrics_reject(self):
        res = assess_candidate({}, _m(500, 2.0, -0.04), _m(510, 2.08, -0.041))
        assert res["promote"] is False


class TestDetectRegression:
    def test_no_regression(self):
        online = _m(500, 2.09, -0.04)
        bench = _m(510, 2.08, -0.041)
        res = detect_regression(online, bench)
        assert res["regressed"] is False
        assert res["needs_retrain"] is False

    def test_regression_on_sharpe(self):
        online = _m(500, 1.5, -0.04)
        bench = _m(510, 2.08, -0.041)
        res = detect_regression(online, bench)
        assert res["regressed"] is True
        assert res["needs_retrain"] is True

    def test_regression_on_mae(self):
        online = _m(800, 2.08, -0.04)
        bench = _m(510, 2.08, -0.041)
        res = detect_regression(online, bench)
        assert res["regressed"] is True
