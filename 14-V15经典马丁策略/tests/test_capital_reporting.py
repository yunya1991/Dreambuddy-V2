"""月度资金优化“仅报告 + 监控接收器通知”模式测试。"""

import json

import capital_manager_engine as cme
import capital_reporting as cr


def test_format_monthly_report_marks_report_only_and_contains_key_metrics():
    report = {
        "report_date": "2027-01-01T05:30:00+00:00",
        "apply_mode": "report_only",
        "config_applied": False,
        "optimization_result": {
            "best_score": 47.0,
            "best_params": {
                "max_base_holding_hours": 30.0,
                "golden_window_hours": 11.0,
            },
        },
        "backtest_summary": {
            "total_trades": 30,
            "coin_results": {
                "BTC": {
                    "total_return_pct": -2.1,
                    "max_drawdown_pct": 8.4,
                    "win_rate": 0.54,
                    "total_trades": 30,
                }
            },
        },
        "capital_allocation": {"base_pct": 0.22, "leverage": 5.0},
        "risk_evaluator": {"status": "not_connected"},
    }

    text = cr.format_monthly_report(report, report_file="/tmp/monthly_report_x.json")

    assert "仅报告" in text
    assert "未写入" in text
    assert "47.0" in text
    assert "BTC" in text
    assert "风险评估器" in text
    assert "/tmp/monthly_report_x.json" in text
    assert len(text) <= 3500


def test_post_monitor_notification_uses_receiver_contract(monkeypatch):
    captured = {}

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"ok":true}'

    def fake_urlopen(req, timeout):
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return FakeResponse()

    monkeypatch.setattr(cr.urllib.request, "urlopen", fake_urlopen)

    ok = cr.post_monitor_notification("报告正文", level="P3", endpoint="http://monitor/notify")

    assert ok is True
    assert captured["url"] == "http://monitor/notify"
    assert captured["timeout"] == 8
    assert captured["body"] == {"level": "P3", "text": "报告正文"}


def test_run_optimization_report_only_preserves_active_params_and_config(tmp_path, monkeypatch):
    state_file = tmp_path / "engine_state.json"
    history_file = tmp_path / "optimization_history.json"
    config_file = tmp_path / ".env.v15"
    config_text = "V15_GOLDEN_WINDOW_HOURS=24\n"
    config_file.write_text(config_text, encoding="utf-8")

    monkeypatch.setattr(cme, "STATE_FILE", state_file)
    monkeypatch.setattr(cme, "OPTIMIZATION_HISTORY", history_file)
    monkeypatch.setattr(cme, "CONFIG_FILE", config_file)

    engine = cme.CapitalManagerEngine()
    monkeypatch.setattr(engine, "run_backtest", lambda coins: {})

    import bayesian_optimizer

    class FakeOptimizer:
        best_score = 12.34

        def __init__(self, coins, initial_capital):
            pass

        def iterate_optimize(self, **kwargs):
            return (
                {
                    "trailing_atr_mult": 1.23,
                    "golden_window_hours": 11.1,
                },
                [{"round": 1}],
            )

    monkeypatch.setattr(bayesian_optimizer, "V15CapitalOptimizer", FakeOptimizer)

    result = engine.run_optimization(["BTC"], apply=False)

    assert result["config_applied"] is False
    assert "trailing_atr_mult" not in engine.state["current_params"]
    assert engine.state["last_proposed_params"]["trailing_atr_mult"] == 1.23
    assert engine.state["last_optimization"]["applied"] is False
    assert config_file.read_text(encoding="utf-8") == config_text

    history = json.loads(history_file.read_text(encoding="utf-8"))
    assert history[-1]["applied"] is False
    assert history[-1]["params"]["golden_window_hours"] == 11.1


def test_run_monthly_report_only_writes_latest_and_sends_monitor(tmp_path, monkeypatch):
    state_file = tmp_path / "engine_state.json"
    artifacts_dir = tmp_path / "capital_manager"
    artifacts_dir.mkdir()
    monkeypatch.setattr(cme, "STATE_FILE", state_file)
    monkeypatch.setattr(cme, "ARTIFACTS_DIR", artifacts_dir)

    engine = cme.CapitalManagerEngine()
    monkeypatch.setattr(engine, "run_backtest", lambda coins: {"total_trades": 3})
    monkeypatch.setattr(engine, "check_trend_batch", lambda coins: {})

    apply_calls = []

    def fake_optimization(coins, init_points, iterations, apply):
        apply_calls.append(apply)
        return {"best_params": {"golden_window_hours": 11.1}, "best_score": 9.0}

    monkeypatch.setattr(engine, "run_optimization", fake_optimization)

    notifications = []
    monkeypatch.setattr(
        cme,
        "notify_monthly_report",
        lambda report, report_file: notifications.append((report, report_file)),
    )

    report = engine.run_monthly(["BTC", "NET"], apply=False)

    assert apply_calls == [False]
    assert report["apply_mode"] == "report_only"
    assert report["config_applied"] is False
    assert report["risk_evaluator"]["status"] == "not_connected"
    assert notifications and "仅报告" in notifications[0][0]["summary_text"]
    assert (artifacts_dir / "latest_monthly_report.json").exists()
    assert list(artifacts_dir.glob("monthly_report_*.json"))


def test_capital_rebuild_command_defaults_to_report_only():
    import v15_trader as vt

    cmd = vt._build_capital_rebuild_cmd(["BTC", "NET"])
    assert "--coins" in cmd
    assert "BTC,NET" in cmd
    assert "--apply" not in cmd
