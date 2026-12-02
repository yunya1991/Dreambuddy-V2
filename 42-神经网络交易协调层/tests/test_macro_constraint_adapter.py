#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0-4：40 全局宏观约束 Publisher 契约测试。

覆盖：
- registry.yaml 条目字段完整（role=constraint / family=40-family / horizon=days）；
- run_bus 默认白名单包含 40-macro-constraint；
- 文件缺失/损坏/schema 非法 fail-safe（unavailable，不抛错）；
- 信号携带 role/family，direction 恒 neutral（不产方向票）；
- 约束过期不发布；stale 标记透传；
- main 正常发布到总线，ENFORCE 开关控制 shadow。
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest
import yaml

_42_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ADAPTERS = os.path.join(_42_ROOT, "adapters")
for _p in (_42_ROOT, _ADAPTERS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import macro_constraint_adapter as mca  # noqa: E402
import run_bus  # noqa: E402
import signal_bus  # noqa: E402

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)


def make_constraint(**overrides):
    data = {
        "schema": "macro_constraint.v1",
        "generated_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(hours=30)).isoformat(),
        "source_version": "40-p1p4",
        "regime": {
            "real_cycle_state": "cutting",
            "merrill_phase": "RECOVERY",
            "confidence": "medium",
            "sector_regime": "bull_trend",
            "btc_ma200_above": True,
        },
        "caps": {
            "gross_exposure_pct": 0.5,
            "per_class_pct": {"crypto_usdt": 0.35},
            "per_symbol_pct": 0.08,
            "leverage_cap": 2.5,
            "concentration_cap": 0.35,
        },
        "direction_bias_range": {"crypto_usdt": [-0.2, 0.3]},
        "confidence": 0.6,
        "stale": False,
        "degraded": [],
        "constraint_state": "neutral",
    }
    data.update(overrides)
    return data


# ── 1. registry / whitelist 接入 ─────────────────────────────────


def test_registry_entry_fields():
    with open(os.path.join(_42_ROOT, "registry.yaml"), encoding="utf-8") as f:
        reg = yaml.safe_load(f)
    entry = next(s for s in reg["subsystems"] if s["name"] == "40-macro-constraint")
    assert entry["publisher"] == "adapters/macro_constraint_adapter.py"
    assert entry["role"] == "constraint"
    assert entry["family"] == "40-family"
    assert entry["horizon"] == "days"
    assert entry["enabled"] is True
    assert os.path.exists(os.path.join(_42_ROOT, entry["publisher"]))


def test_default_whitelist_includes_macro_constraint():
    assert "40-macro-constraint" in run_bus.DEFAULT_WHITELIST
    names = [s["name"] for s in run_bus.select_subsystems()]
    assert "40-macro-constraint" in names


# ── 2. fail-safe 加载 ───────────────────────────────────────────


def test_load_missing_file_unavailable(tmp_path):
    result = mca.load_constraint(str(tmp_path / "absent.json"))
    assert result["available"] is False
    assert "不存在" in result["note"]


def test_load_corrupt_file_unavailable(tmp_path):
    path = tmp_path / "macro_constraint.json"
    path.write_text("{not-json", encoding="utf-8")
    assert mca.load_constraint(str(path))["available"] is False


def test_load_invalid_schema_unavailable(tmp_path):
    path = tmp_path / "macro_constraint.json"
    path.write_text(json.dumps({"schema": "other.v1", "caps": {}}), encoding="utf-8")
    assert mca.load_constraint(str(path))["available"] is False


def test_load_valid_file_returns_data(tmp_path):
    path = tmp_path / "macro_constraint.json"
    path.write_text(json.dumps(make_constraint()), encoding="utf-8")
    data = mca.load_constraint(str(path))
    assert data["schema"] == "macro_constraint.v1"
    assert data["caps"]["gross_exposure_pct"] == 0.5


# ── 3. 信号形态：约束不产方向票 ──────────────────────────────────


def test_build_signal_role_family_and_neutral_direction():
    sig = mca.build_signal(make_constraint(), now=NOW)
    assert sig["source"] == "40-macro-constraint"
    assert sig["role"] == "constraint"
    assert sig["family"] == "40-family"
    assert sig["direction"] == "neutral"
    assert sig["horizon"] == "days"
    assert sig["symbol"] == "MACRO"
    assert sig["payload"]["constraint_ref"] == "macro_constraint.v1@{}".format(NOW.isoformat())
    assert sig["payload"]["caps"]["gross_exposure_pct"] == 0.5
    assert sig["payload"]["stale"] is False
    assert sig["payload"]["fresh"] is True


def test_build_signal_expired_returns_none():
    c = make_constraint(expires_at=(NOW - timedelta(hours=1)).isoformat())
    assert mca.build_signal(c, now=NOW) is None


def test_build_signal_stale_flag_preserved():
    sig = mca.build_signal(make_constraint(stale=True), now=NOW)
    assert sig["payload"]["stale"] is True
    assert sig["payload"]["fresh"] is False


# ── 4. main 发布到总线 ──────────────────────────────────────────


@pytest.fixture()
def bus_path(monkeypatch, tmp_path):
    path = str(tmp_path / "bus.json")
    monkeypatch.setattr(signal_bus, "_BUS_STATE_PATH", path)
    monkeypatch.setenv("SIGNAL_BUS_PERSIST", "1")
    monkeypatch.delenv("SIGNAL_BUS_METRICS", raising=False)
    return path


def test_main_publishes_to_bus(monkeypatch, tmp_path, bus_path, capsys):
    path = tmp_path / "macro_constraint.json"
    path.write_text(json.dumps(make_constraint()), encoding="utf-8")
    monkeypatch.setenv("MACRO_CONSTRAINT_ENABLED", "1")
    monkeypatch.setenv("MACRO_CONSTRAINT_PATH", str(path))
    monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)

    rc = mca.main()
    assert rc == 0

    state = json.loads(open(bus_path, encoding="utf-8").read())
    sigs = [s for s in state["signals"] if s["source"] == "40-macro-constraint"]
    assert len(sigs) == 1
    assert sigs[0]["role"] == "constraint"
    assert sigs[0]["family"] == "40-family"
    assert sigs[0]["direction"] == "neutral"
    assert sigs[0]["shadow"] is True
    assert "40-macro-constraint" in state["sources"]


def test_main_enforce_turns_off_shadow(monkeypatch, tmp_path, bus_path):
    path = tmp_path / "macro_constraint.json"
    path.write_text(json.dumps(make_constraint()), encoding="utf-8")
    monkeypatch.setenv("MACRO_CONSTRAINT_ENABLED", "1")
    monkeypatch.setenv("MACRO_CONSTRAINT_PATH", str(path))
    monkeypatch.setenv("MACRO_CONSTRAINT_ENFORCE", "1")

    assert mca.main() == 0

    state = json.loads(open(bus_path, encoding="utf-8").read())
    sig = next(s for s in state["signals"] if s["source"] == "40-macro-constraint")
    assert sig["shadow"] is False


def test_main_missing_file_writes_no_bus(monkeypatch, tmp_path, bus_path, capsys):
    monkeypatch.setenv("MACRO_CONSTRAINT_ENABLED", "1")
    monkeypatch.setenv("MACRO_CONSTRAINT_PATH", str(tmp_path / "absent.json"))
    assert mca.main() == 0
    assert not os.path.exists(bus_path)
    assert "unavailable" in capsys.readouterr().out


def test_main_disabled_writes_no_bus(monkeypatch, tmp_path, bus_path, capsys):
    path = tmp_path / "macro_constraint.json"
    path.write_text(json.dumps(make_constraint()), encoding="utf-8")
    monkeypatch.delenv("MACRO_CONSTRAINT_ENABLED", raising=False)  # 默认关闭
    monkeypatch.setenv("MACRO_CONSTRAINT_PATH", str(path))
    assert mca.main() == 0
    assert not os.path.exists(bus_path)
    assert "disabled" in capsys.readouterr().out
