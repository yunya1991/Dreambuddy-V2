"""test_event_source_mode.py — 事件源切换开关对映射层的影响（P2+P3）。"""

from __future__ import annotations

import json

import pytest
from core import mappings
from core.mappings import (
    effective_external_sources,
    effective_self_mirror_sources,
    effective_source_weight,
    effective_target_weights,
    family_of,
    role_of,
)
from core.path_synthesis import allocate_source_shares

_LEGACY_MEMBERS = ["11-bcrm", "11-bdsm", "11-washout", "11-event-arbitrage", "11-bcrm-tactical"]
_EVENT29_MEMBERS = ["11-bcrm", "11-bdsm", "11-washout", "29-event", "11-bcrm-tactical"]


@pytest.fixture(autouse=True)
def _reset_mode_cache(monkeypatch):
    monkeypatch.delenv("EVENT_SOURCE_MODE", raising=False)
    mappings._MODE_CACHE["mtime"] = None
    yield
    mappings._MODE_CACHE["mtime"] = None


def test_legacy_mode_is_default_when_no_switch_file(monkeypatch, tmp_path):
    monkeypatch.setattr(mappings, "_SWITCH_PATH", tmp_path / "missing.json")
    assert mappings.event_source_mode() == "legacy"
    assert role_of("29-event") == "self_mirror"
    assert family_of("29-event") == "unknown"
    assert role_of("11-event-arbitrage") == "external"


def test_event29_mode_via_env():
    import os

    os.environ["EVENT_SOURCE_MODE"] = "event29"
    try:
        assert role_of("29-event") == "external"
        assert family_of("29-event") == "11-family"
        assert role_of("11-event-arbitrage") == "unknown"
        assert effective_source_weight("29-event") == 0.15
        assert effective_source_weight("11-event-arbitrage") == 0.0
        assert "29-event" in effective_external_sources()
        assert "11-event-arbitrage" not in effective_external_sources()
        assert "29-event" not in effective_self_mirror_sources()
        targets = effective_target_weights()
        assert targets["29-event"] == 0.15
        assert targets["11-event-arbitrage"] == 0.0
    finally:
        os.environ.pop("EVENT_SOURCE_MODE", None)


def test_event29_mode_via_switch_file(monkeypatch, tmp_path):
    switch = tmp_path / "event_source_switch.json"
    switch.write_text(json.dumps({"mode": "event29"}), encoding="utf-8")
    monkeypatch.setattr(mappings, "_SWITCH_PATH", switch)
    assert mappings.event_source_mode() == "event29"

    switch.write_text(json.dumps({"mode": "legacy"}), encoding="utf-8")
    mappings._MODE_CACHE["mtime"] = None  # 模拟 mtime 变化后的重读
    assert mappings.event_source_mode() == "legacy"


def test_event29_takes_over_legacy_weight_one_to_one(monkeypatch):
    # 先用 legacy 计算基线（11EA 份额）。
    legacy_raw = {source: effective_source_weight(source) for source in _LEGACY_MEMBERS}
    legacy = allocate_source_shares(_LEGACY_MEMBERS, legacy_raw)

    monkeypatch.setenv("EVENT_SOURCE_MODE", "event29")
    new_raw = {source: effective_source_weight(source) for source in _EVENT29_MEMBERS}
    new = allocate_source_shares(_EVENT29_MEMBERS, new_raw)

    # 1:1 接管：29-event 拿到 11EA 原来的份额，其余源完全不变。
    assert new["29-event"] == pytest.approx(legacy["11-event-arbitrage"])
    for source in ("11-bcrm", "11-bdsm", "11-washout", "11-bcrm-tactical"):
        assert new[source] == pytest.approx(legacy[source])
