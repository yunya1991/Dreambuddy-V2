"""state 持久化加固（P0-1）单测：原子写 + 备份轮转 + 损坏不静默重置 + 受控清冷却。

背景（2026-12-28 云端事故）：
- 旧 ``save_state`` 直接 open(w)，进程中断留下半截 JSON；
- 旧 ``load_state`` 解析失败静默返回默认 state → 48h 冷却/连亏计数/持仓全丢，
  交易随即解冻；且无任何备份与审计。

注意：部分既有用例会 ``del sys.modules["v15_trader"]`` 重建模块，因此本文件
在 fixture 内按 call-time 取模块实例（不要用 import 期的模块对象打补丁）。
"""

import json
import os
import sys
import types

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(BASE, "scripts"), os.path.join(BASE, "core"), os.path.join(BASE, "lib")):
    if p not in sys.path:
        # 理由：14-V15 子目录非合法包名（中文编号），测试按路径导入 core/v15_trader
        sys.path.insert(0, p)  # noqa: guard-sys-path

import clear_cooldown as cc  # noqa: E402
import pytest  # noqa: E402


def _live_trader():
    import importlib

    return importlib.import_module("v15_trader")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """把 state 相关路径全部指到 tmp，并接住告警。"""
    vt = _live_trader()
    sf = tmp_path / "v15_state.json"
    monkeypatch.setattr(vt, "STATE_FILE", sf)
    monkeypatch.setattr(vt, "STATE_BACKUP_FILE", tmp_path / "v15_state.json.bak")
    monkeypatch.setattr(vt, "STATE_CORRUPT_DIR", tmp_path / "state_corrupt")
    monkeypatch.setattr(vt, "_STATE_ALERT_SENT", False)
    alerts = []
    monkeypatch.setattr(
        vt,
        "_feishu_alert_v15",
        lambda alert_type, level, message, details=None: alerts.append(
            {"type": alert_type, "level": level, "msg": message, "details": details}
        ),
    )
    return types.SimpleNamespace(
        vt=vt, state=sf, bak=tmp_path / "v15_state.json.bak", alerts=alerts
    )


def _state(vt, **kw):
    st = vt._default_state()
    st.update(kw)
    return st


def test_save_state_atomic_and_rotates_backup(env):
    env.vt.save_state(_state(env.vt, total_trades=1))
    first = json.loads(env.state.read_text(encoding="utf-8"))
    assert first["total_trades"] == 1
    assert not env.bak.exists()  # 首次保存无上一版

    env.vt.save_state(_state(env.vt, total_trades=2))
    assert json.loads(env.state.read_text(encoding="utf-8"))["total_trades"] == 2
    assert json.loads(env.bak.read_text(encoding="utf-8"))["total_trades"] == 1
    # 不留 .tmp 垃圾文件
    assert [p for p in env.state.parent.iterdir() if p.name.endswith(".tmp")] == []


def test_save_state_does_not_backup_corrupt_current(env):
    env.vt.save_state(_state(env.vt, total_trades=1))
    env.vt.save_state(_state(env.vt, total_trades=2))  # .bak = 上一版（1）
    env.state.write_text("{半截 JSON", encoding="utf-8")
    env.vt.save_state(_state(env.vt, total_trades=3))
    # .bak 仍是可解析的旧内容，而不是损坏内容
    assert json.loads(env.bak.read_text(encoding="utf-8"))["total_trades"] == 1
    assert json.loads(env.state.read_text(encoding="utf-8"))["total_trades"] == 3


def test_load_state_falls_back_to_backup_and_alerts(env):
    good = _state(
        env.vt,
        total_trades=40,
        consecutive_losses=8,
        cooldown_until="2026-12-30T08:06:16+00:00",
        positions={"BTC": {"entry_price": 1.0}},
    )
    env.bak.write_text(json.dumps(good), encoding="utf-8")
    env.state.write_text("{坏", encoding="utf-8")

    st = env.vt.load_state()
    assert st["consecutive_losses"] == 8
    assert st["cooldown_until"] == "2026-12-30T08:06:16+00:00"
    assert "BTC" in st["positions"]
    # 损坏文件留档取证
    assert list((env.state.parent / "state_corrupt").glob("v15_state_corrupt_*.json"))
    assert env.alerts and env.alerts[0]["level"] == "critical"
    assert "回退" in env.alerts[0]["msg"]


def test_load_state_corrupt_without_backup_is_loud_not_silent(env):
    env.state.write_text("not-json", encoding="utf-8")
    st = env.vt.load_state()
    assert st == env.vt._default_state()
    assert env.alerts, "损坏且无备份必须告警，禁止静默重置"
    assert "无可用备份" in env.alerts[0]["msg"]
    # 进程内只告警一次，避免每小时刷屏
    env.vt.load_state()
    assert len(env.alerts) == 1


def test_clear_cooldown_requires_reason(env):
    env.state.write_text(
        json.dumps(
            _state(env.vt, cooldown_until="2026-12-30T08:06:16+00:00", consecutive_losses=8)
        ),
        encoding="utf-8",
    )
    audit = env.state.parent / "audit.jsonl"
    assert cc.main(["--confirm", "--audit-file", str(audit)]) == 2
    assert not audit.exists()
    assert json.loads(env.state.read_text(encoding="utf-8"))["cooldown_until"]


def test_clear_cooldown_writes_audit_and_keeps_backup(env):
    env.state.write_text(
        json.dumps(
            _state(
                env.vt,
                cooldown_until="2026-12-30T08:06:16+00:00",
                cooldown_reason="连亏8笔",
                consecutive_losses=8,
                positions={"BTC": {"entry_price": 1.0}},
            )
        ),
        encoding="utf-8",
    )
    audit = env.state.parent / "audit.jsonl"

    rec = cc.clear_cooldown(
        reason="复盘确认误触发",
        reset_losses=True,
        actor="tester",
        audit_file=audit,
        trader=env.vt,
    )

    assert rec["before"]["cooldown_until"] == "2026-12-30T08:06:16+00:00"
    assert rec["after"]["cooldown_until"] == ""
    assert rec["after"]["consecutive_losses"] == 0
    assert rec["actor"] == "tester" and rec["reason"] == "复盘确认误触发"
    # 审计落盘且只有一行
    rows = [json.loads(x) for x in audit.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(rows) == 1 and rows[0]["before"]["positions"] == ["BTC"]
    # 清除前状态作为 .bak 保留，可回溯
    assert json.loads(env.bak.read_text(encoding="utf-8"))["consecutive_losses"] == 8
    assert json.loads(env.state.read_text(encoding="utf-8"))["cooldown_until"] == ""


def test_clear_cooldown_noop_when_not_in_cooldown(env, capsys):
    env.state.write_text(json.dumps(_state(env.vt)), encoding="utf-8")
    audit = env.state.parent / "audit.jsonl"
    assert cc.main(["--confirm", "--reason", "无关", "--audit-file", str(audit)]) == 0
    assert "无需清除" in capsys.readouterr().out
