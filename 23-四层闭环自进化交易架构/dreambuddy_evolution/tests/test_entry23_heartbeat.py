"""entry23 独立心跳契约（S1：与 29 影子状态解耦）。

背景：15 监控的 `entry23_heartbeat` 原读 23 `event_driven_state.json`；
该文件是 29 影子注入残留，本次清理后由独立心跳文件替代。

契约：
    * `EventReceiver.write_heartbeat(symbol)` 每次 K 线收盘写
      `runtime/entry23_heartbeat.json`（可用 `ENTRY23_HEARTBEAT_PATH` 覆盖）；
    * 内容含 `updated_at` / `symbol` / `mode`，原子写（无 .tmp 残留）；
    * 任何异常 FAIL-OPEN：不抛、不影响主链路。

RED 阶段：`write_heartbeat` 尚不存在 → AttributeError。
"""

from __future__ import annotations  # noqa: I001

import json

from dreambuddy_evolution.engines.event_receiver import EventReceiver


class _FakeRouter:
    def get_event_driven_strategy(self):  # pragma: no cover - 心跳不应触碰 29
        raise AssertionError("heartbeat must not touch EventDrivenStrategy")


def _receiver() -> EventReceiver:
    return EventReceiver(router=_FakeRouter())


def test_heartbeat_written_atomically(tmp_path, monkeypatch):
    path = tmp_path / "entry23_heartbeat.json"
    monkeypatch.setenv("ENTRY23_HEARTBEAT_PATH", str(path))

    _receiver().write_heartbeat("BTC-USDT-SWAP")

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["symbol"] == "BTC-USDT-SWAP"
    assert payload["mode"] == "MVP"
    assert payload["updated_at"]
    assert not list(tmp_path.glob("*.tmp"))


def test_heartbeat_creates_parent_dir(tmp_path, monkeypatch):
    path = tmp_path / "nested" / "entry23_heartbeat.json"
    monkeypatch.setenv("ENTRY23_HEARTBEAT_PATH", str(path))

    _receiver().write_heartbeat("ETH-USDT-SWAP")

    assert path.exists()


def test_heartbeat_failure_is_fail_open(tmp_path, monkeypatch):
    path = tmp_path / "entry23_heartbeat.json"
    monkeypatch.setenv("ENTRY23_HEARTBEAT_PATH", str(path))

    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("dreambuddy_evolution.engines.event_receiver.os.replace", _boom)

    _receiver().write_heartbeat("BTC-USDT-SWAP")  # 不抛即通过

    assert not path.exists()
