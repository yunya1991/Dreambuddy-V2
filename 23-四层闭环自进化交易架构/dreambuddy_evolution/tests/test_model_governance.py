"""模型治理设施单测：月度时间门控 + 门禁 FAIL-OPEN."""

from __future__ import annotations

import time

from dreambuddy_evolution.core import model_governance as mg


class TestMonthlyCheckDue:
    def test_due_when_never_run(self):
        assert mg.monthly_check_due(now=time.time(), state={}) is True

    def test_not_due_when_recent(self):
        now = time.time()
        assert mg.monthly_check_due(now=now, state={"last_monthly_check": now}) is False

    def test_due_after_month(self):
        now = time.time()
        last = now - (mg.MONTH_SECONDS + 100)
        assert mg.monthly_check_due(now=now, state={"last_monthly_check": last}) is True


class TestGateFailOpen:
    def test_gate_candidate_fail_open_not_promote(self, monkeypatch):
        from dreambuddy_evolution.scripts import oos_router_ab

        def _boom(args):
            raise RuntimeError("mock backtest failure")

        monkeypatch.setattr(oos_router_ab, "run", _boom)
        res = mg.gate_candidate("candidate.pt", online_ckpt="online.pt")
        assert res["promote"] is False
        assert any("门禁异常" in r for r in res["reasons"])

    def test_run_monthly_check_fail_open(self, monkeypatch, tmp_path):
        from dreambuddy_evolution.scripts import oos_router_ab

        monkeypatch.setattr(mg, "_STATE_PATH", tmp_path / "state.json")

        def _boom(args):
            raise RuntimeError("mock failure")

        monkeypatch.setattr(oos_router_ab, "run", _boom)
        res = mg.run_monthly_check(online_ckpt="online.pt")
        assert res["regressed"] is False
        assert res["needs_retrain"] is False
        # 失败也应写入 last_monthly_check，避免每轮重试
        assert mg._load_state()["last_monthly_check"] > 0


class TestGatePromotionPassthrough:
    def test_gate_returns_promotion(self, monkeypatch, tmp_path):
        from dreambuddy_evolution.scripts import oos_router_ab

        monkeypatch.setattr(mg, "_STATE_PATH", tmp_path / "state.json")

        def _fake_run(args):
            return {
                "promotion": {"promote": True, "reasons": ["ok"]},
                "regression": {"regressed": False, "needs_retrain": False},
            }

        monkeypatch.setattr(oos_router_ab, "run", _fake_run)
        res = mg.gate_candidate("candidate.pt", online_ckpt="online.pt")
        assert res["promote"] is True
