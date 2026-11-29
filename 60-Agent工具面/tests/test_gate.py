# -*- coding: utf-8 -*-
"""60-Agent工具面 · 能力决策门禁 RED→GREEN 测试。

断言：L1 优先原则（即使 L2 开启）、L2 关闭兜底、L1 不足/未知的 FAIL-OPEN，
以及 registry 工具卡（JEV/LLM Wiki）登记完整。
"""

import os
import sys

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import gate  # noqa: E402


def test_l1_probe_true_routes_l1_even_if_l2_enabled():
    d = gate.route("BTC 价格", l2_enabled=True, l1_probe=lambda q: True)
    assert d["route"] == "L1"
    assert d["reason"] == "l1_first"
    assert d["l1_checked"] is True


def test_l1_probe_false_with_l2_routes_l2():
    d = gate.route("复杂多步推理", l2_enabled=True, l1_probe=lambda q: False)
    assert d["route"] == "L2"
    assert d["reason"] == "l1_insufficient"


def test_l2_disabled_always_routes_l1():
    d = gate.route("x", l2_enabled=False, l1_probe=lambda q: False)
    assert d["route"] == "L1"
    assert d["reason"] == "l2_disabled"
    assert d["l2_enabled"] is False


def test_unknown_sufficiency_is_fail_open_and_structured():
    d = gate.route("x", l2_enabled=True, l1_probe=None)
    assert d["route"] in ("L1", "L2")
    assert set(d.keys()) >= {"route", "reason", "l1_checked", "l2_enabled", "jev"}


def test_route_always_returns_jev_key():
    for probe in (lambda q: True, lambda q: False, None):
        d = gate.route("q", l2_enabled=True, l1_probe=probe)
        assert "jev" in d


def test_registry_has_jev_and_llm_wiki():
    import yaml

    path = os.path.join(_ROOT, "registry", "agent_tools.yaml")
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    ids = {t["id"] for t in data["tools"]}
    assert {"JEV_GATE", "LLM_WIKI"} <= ids
    kinds = {t["id"]: t["kind"] for t in data["tools"]}
    assert kinds["JEV_GATE"] == "decision_gate"
    assert kinds["LLM_WIKI"] == "knowledge_tool"


def test_registry_skills_index_present():
    import yaml

    path = os.path.join(_ROOT, "registry", "agent_tools.yaml")
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    skill_ids = {s["id"] for s in data["skills"]}
    assert {"superpowers", "research"} <= skill_ids
