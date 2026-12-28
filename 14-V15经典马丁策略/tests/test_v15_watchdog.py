"""V15 看门狗单测：心跳年龄、日志关键字窗口统计。"""

import os
import sys
import time
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(BASE, "scripts"), os.path.join(BASE, "core"), os.path.join(BASE, "lib")):
    if p not in sys.path:
        # 理由：14-V15 子目录非合法包名（中文编号），测试按路径导入 scripts/v15_watchdog
        sys.path.insert(0, p)  # noqa: guard-sys-path

import v15_watchdog as wd  # noqa: E402


def test_heartbeat_age_and_threshold(tmp_path):
    state = tmp_path / "v15_state.json"
    state.write_text("{}")
    now = time.time()
    os.utime(state, (now - 8000, now - 8000))
    age = wd.heartbeat_age(state, now=now)
    assert 7990 < age < 8010
    assert age > wd.heartbeat_max_age(3600)  # 8000 > 7800 → 判定停滞


def test_heartbeat_missing_file(tmp_path):
    assert wd.heartbeat_age(tmp_path / "nope.json") is None


def test_count_recent_only_counts_window(tmp_path):
    log = tmp_path / "t.log"
    now = datetime.now()
    fresh = (now - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    old = (now - timedelta(hours=5)).strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"[{fresh}] 下单失败 code=51008 余额不足",
        f"[{fresh}] 下单失败 code=51008 余额不足",
        f"[{old}] 下单失败 code=51008 余额不足",
        f"[{fresh}] 撤单异常 list",
    ]
    log.write_text("\n".join(lines), encoding="utf-8")
    counts = wd.count_recent(log, needles=("51008", "撤单异常"), since_min=120)
    assert counts["51008"] == 2
    assert counts["撤单异常"] == 1


def test_count_recent_missing_log(tmp_path):
    assert wd.count_recent(tmp_path / "nope.log", needles=("51008",)) == {"51008": 0}


def test_chain_record_written_with_margin_util(tmp_path, monkeypatch):
    """每轮链路日志：字段齐全、按天分文件、可被后续统计消费。"""
    import json

    import capital_manager
    import v15_trader as vt

    monkeypatch.setattr(vt, "V15_MONITOR_DIR", tmp_path, raising=False)
    monkeypatch.setattr(vt, "_SIGNAL_PRIORITY_ORDER", ["ZEC", "PUMP"], raising=False)
    monkeypatch.setattr(
        vt,
        "_poll_decisions",
        {
            "ZEC": {"action": "OPEN_BULL", "confidence": 70, "tech_rating": 42.7},
            "PUMP": {"action": "WAIT", "confidence": 62},
        },
        raising=False,
    )
    monkeypatch.setattr(
        vt,
        "_CYCLE_OUTCOMES",
        {"ZEC": {"outcome": "blocked_max_positions", "reason": "5/5"}},
        raising=False,
    )
    monkeypatch.setattr(
        capital_manager,
        "_resolve_capital_budget",
        lambda: {"total_eq": 669.0, "used_margin": 409.0, "avail_balance": 260.0},
    )

    vt._emit_chain_record({"positions": {"BTC": {}, "ETH": {}}})

    files = list(tmp_path.glob("chain_*.jsonl"))
    assert len(files) == 1
    rec = json.loads(files[0].read_text(encoding="utf-8").strip().splitlines()[-1])
    assert rec["margin_util"] == round(409.0 / 669.0, 4)
    assert rec["order"] == ["ZEC", "PUMP"]
    outcomes = {c["c"]: c["outcome"] for c in rec["coins"]}
    assert outcomes["ZEC"] == "blocked_max_positions"
    assert outcomes["PUMP"] == "idle"  # 未 mark 的币默认 idle，由主循环按分支写入真实结局
