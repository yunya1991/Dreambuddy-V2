"""V15 离场影子检查测试（Task 6-A）
====================================
验证 `_shadow_check_exit`：接入 13 域 check_exit，**只记录决策、绝不驱动真实平仓**。

覆盖：
  - 开关关闭 → 不调用引擎
  - 引擎不可用 / 价格非法 → fail-open 返回 None 不抛错
  - 决策为 CLOSE 时不触发任何平仓/减仓函数
  - PositionState 字段与 pnl 正确构造，exit_regime 透传
  - 空单方向符号正确
  - 影子状态（mfe/armed/trailing/px_window）回写
  - 配置含 trend/chop regime 覆盖层（trend 用 chandelier）
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent  # 14-V15经典马丁策略
REPO_ROOT = BASE_DIR.parent
V13_ROOT = REPO_ROOT / "13-通用风控模块"

sys.path.insert(0, str(BASE_DIR / "lib"))
sys.path.insert(0, str(BASE_DIR / "core"))
# 置顶 13 域根目录，并清理 pytest 可能已注册的 14 域 namespace `core`，
# 确保 `core.context` / `core.regime_adapter` 解析到 13 域（生产环境无 14 域根在 path，无此冲突）。
for _m in [m for m in list(sys.modules) if m == "core" or m.startswith("core.")]:
    del sys.modules[_m]
sys.path.insert(0, str(V13_ROOT))
import core.context  # noqa: E402,F401
from config_loader import load_config  # noqa: E402

load_config("v15")

import v15_trader  # noqa: E402


class _FakeAction:
    def __init__(self, value):
        self.value = value


class _FakeResult:
    def __init__(self, action, reason="fake"):
        self.action = _FakeAction(action)
        self.reason = reason


class _FakeEngine:
    def __init__(self, result=None, recorder=None):
        self._result = result or _FakeResult("hold")
        self._recorder = recorder
        self.calls = []

    def check(self, position, market=None, context=None, exit_regime=None):
        self.calls.append({"position": position, "regime": exit_regime})
        if self._recorder:
            self._recorder(position)
        return self._result


def _pos(**kw):
    base = {
        "inst_id": "BTC-USDT-SWAP",
        "direction": "LONG",
        "entry_price": 100.0,
        "open_time": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        "atr_pct": 0.02,
        "leverage": 1.0,
        "shadow_px_window": [100.0, 105.0],
        "shadow_mfe_pnl_pct": 0.03,
        "shadow_trailing_armed": False,
        "shadow_trailing_stop": 0.0,
    }
    base.update(kw)
    return base


def test_disabled_skips_engine(monkeypatch):
    engine = _FakeEngine()
    monkeypatch.setattr(v15_trader, "V15_EXIT_SHADOW_ENABLED", False)
    monkeypatch.setattr(v15_trader, "_get_exit_shadow_engine", lambda: engine)

    res = v15_trader._shadow_check_exit("BTC", _pos(), 110.0)

    assert res is None
    assert engine.calls == []


def test_engine_unavailable_fail_open(monkeypatch):
    monkeypatch.setattr(v15_trader, "V15_EXIT_SHADOW_ENABLED", True)
    monkeypatch.setattr(v15_trader, "_get_exit_shadow_engine", lambda: None)

    assert v15_trader._shadow_check_exit("BTC", _pos(), 110.0) is None


def test_invalid_price_fail_open(monkeypatch):
    engine = _FakeEngine()
    monkeypatch.setattr(v15_trader, "V15_EXIT_SHADOW_ENABLED", True)
    monkeypatch.setattr(v15_trader, "_get_exit_shadow_engine", lambda: engine)

    assert v15_trader._shadow_check_exit("BTC", _pos(), 0.0) is None
    assert engine.calls == []


def test_close_decision_never_executes(monkeypatch):
    engine = _FakeEngine(result=_FakeResult("close", "最大亏损止损"))
    monkeypatch.setattr(v15_trader, "V15_EXIT_SHADOW_ENABLED", True)
    monkeypatch.setattr(v15_trader, "_get_exit_shadow_engine", lambda: engine)

    executed = []
    monkeypatch.setattr(
        v15_trader, "_execute_close_position", lambda *a, **k: executed.append("close")
    )
    monkeypatch.setattr(
        v15_trader, "_execute_reduce_position", lambda *a, **k: executed.append("reduce")
    )

    pos = _pos()
    res = v15_trader._shadow_check_exit("BTC", pos, 90.0)

    assert res is not None and res.action.value == "close"
    assert executed == []  # 关键：影子决策绝不触发真实平仓/减仓
    assert pos["shadow_last_action"] == "close"


def test_position_built_and_regime_passed(monkeypatch):
    engine = _FakeEngine()
    monkeypatch.setattr(v15_trader, "V15_EXIT_SHADOW_ENABLED", True)
    monkeypatch.setattr(v15_trader, "_get_exit_shadow_engine", lambda: engine)

    v15_trader._shadow_check_exit("BTC", _pos(), 110.0)

    assert len(engine.calls) == 1
    p = engine.calls[0]["position"]
    assert p.coin == "BTC"
    assert p.entry_price == 100.0
    assert p.current_price == 110.0
    assert abs(p.unrealized_pnl_pct - 0.10) < 1e-9
    assert 3500 < p.position_age_sec < 3700
    assert engine.calls[0]["regime"] in {"trend", "chop", "default"}


def test_short_direction_sign(monkeypatch):
    engine = _FakeEngine()
    monkeypatch.setattr(v15_trader, "V15_EXIT_SHADOW_ENABLED", True)
    monkeypatch.setattr(v15_trader, "_get_exit_shadow_engine", lambda: engine)

    v15_trader._shadow_check_exit("ETH", _pos(direction="SHORT"), 90.0)

    p = engine.calls[0]["position"]
    assert abs(p.unrealized_pnl_pct - 0.10) < 1e-9


def test_shadow_state_persisted(monkeypatch):
    def mutate(position):
        position.mfe_pnl_pct = 0.05
        position.trailing_armed = True
        position.trailing_stop_price = 105.0
        position.metadata.setdefault("_px_window", []).append(position.current_price)

    engine = _FakeEngine(result=_FakeResult("hold"), recorder=mutate)
    monkeypatch.setattr(v15_trader, "V15_EXIT_SHADOW_ENABLED", True)
    monkeypatch.setattr(v15_trader, "_get_exit_shadow_engine", lambda: engine)

    pos = _pos(shadow_px_window=[100.0])
    v15_trader._shadow_check_exit("BTC", pos, 110.0)

    assert pos["shadow_mfe_pnl_pct"] == 0.05
    assert pos["shadow_trailing_armed"] is True
    assert pos["shadow_trailing_stop"] == 105.0
    assert pos["shadow_px_window"] == [100.0, 110.0]
    assert pos["shadow_last_action"] == "hold"
    assert pos["shadow_exit_regime"] in {"trend", "chop", "default"}


def test_config_has_regime_overlays():
    cfg = v15_trader._EXIT_SHADOW_CONFIG
    assert "trend" in cfg["exit_regimes"] and "chop" in cfg["exit_regimes"]
    assert cfg["exit_regimes"]["trend"]["trailing_stop"]["trailing_method"] == "chandelier"


# ── Task 10：13 域离场实盘钩子 + kill switch ──


def _live_pos():
    return _pos()


def test_live_disabled_never_closes(monkeypatch):
    monkeypatch.setattr(v15_trader, "V15_EXIT_LIVE_ENABLED", False)
    executed = []
    monkeypatch.setattr(
        v15_trader, "_execute_close_position", lambda *a, **k: executed.append("close")
    )
    res = _FakeResult("close", "最大亏损止损")
    out = v15_trader._apply_live_exit(None, "BTC", _live_pos(), {"positions": {}}, 90.0, res)
    assert out is False
    assert executed == []


def test_live_close_executes_once(monkeypatch, tmp_path):
    monkeypatch.setattr(v15_trader, "V15_EXIT_LIVE_ENABLED", True)
    monkeypatch.setattr(v15_trader, "_V15_EXIT_KILL_FILE", tmp_path / "absent_kill")
    calls = []

    def fake_close(client, coin, pos, state, reason="", exit_price=None):
        calls.append({"coin": coin, "reason": reason, "exit_price": exit_price})
        return True

    monkeypatch.setattr(v15_trader, "_execute_close_position", fake_close)
    res = _FakeResult("close", "跟踪止损")
    out = v15_trader._apply_live_exit(None, "BTC", _live_pos(), {"positions": {}}, 90.0, res)
    assert out is True
    assert len(calls) == 1
    assert calls[0]["coin"] == "BTC"
    assert "13" in calls[0]["reason"] and "跟踪止损" in calls[0]["reason"]
    assert calls[0]["exit_price"] == 90.0


def test_live_hold_is_noop(monkeypatch, tmp_path):
    monkeypatch.setattr(v15_trader, "V15_EXIT_LIVE_ENABLED", True)
    monkeypatch.setattr(v15_trader, "_V15_EXIT_KILL_FILE", tmp_path / "absent_kill")
    executed = []
    monkeypatch.setattr(
        v15_trader, "_execute_close_position", lambda *a, **k: executed.append("close")
    )
    out = v15_trader._apply_live_exit(
        None, "BTC", _live_pos(), {"positions": {}}, 110.0, _FakeResult("hold")
    )
    assert out is False
    assert executed == []


def test_live_kill_file_blocks(monkeypatch, tmp_path):
    monkeypatch.setattr(v15_trader, "V15_EXIT_LIVE_ENABLED", True)
    kill = tmp_path / "V15_EXIT_LIVE_KILL"
    kill.write_text("stop", encoding="utf-8")
    monkeypatch.setattr(v15_trader, "_V15_EXIT_KILL_FILE", kill)
    executed = []
    monkeypatch.setattr(
        v15_trader, "_execute_close_position", lambda *a, **k: executed.append("close")
    )
    out = v15_trader._apply_live_exit(
        None, "BTC", _live_pos(), {"positions": {}}, 90.0, _FakeResult("close")
    )
    assert out is False
    assert executed == []


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
