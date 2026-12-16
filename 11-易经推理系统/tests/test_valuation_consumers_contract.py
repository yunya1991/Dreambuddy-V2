# -*- coding: utf-8 -*-
"""P0-08：valuation_percentile 消费方清单契约测试。"""

import json
import os

import force_vector.valuation as valuation_pkg

_REPO = os.path.normpath(
    os.path.join(os.path.dirname(valuation_pkg.__file__), "..", "..", "..", "..", "..")
)
_REGISTRY = os.path.join(os.path.dirname(valuation_pkg.__file__), "consumers.json")


def _load():
    with open(_REGISTRY, encoding="utf-8") as handle:
        return json.load(handle)


def test_registry_schema_and_policy():
    payload = _load()
    assert payload["legacy_field"] == "valuation_percentile"
    assert payload["v2_namespace"] == "valuation_v2"
    assert payload["deprecation_policy"]
    assert payload["consumers"]


def test_every_consumer_path_exists_and_reads_legacy_field():
    payload = _load()
    missing = []
    no_field = []
    for item in payload["consumers"]:
        path = os.path.join(_REPO, item["path"])
        if not os.path.exists(path):
            missing.append(item["path"])
            continue
        content = open(path, encoding="utf-8", errors="ignore").read()
        if "valuation_percentile" not in content:
            no_field.append(item["path"])
    assert missing == []
    assert no_field == []


def test_key_cross_domain_consumers_are_listed():
    paths = {item["path"] for item in _load()["consumers"]}
    assert "23-四层闭环自进化交易架构/dreambuddy_evolution/adapters/subsystem_bridge.py" in paths
    assert "42-神经网络交易协调层/adapters/bdsm_state_adapter.py" in paths
    assert "3.1-FRONTEND/src/lib/bdsm-api.ts" in paths
    assert "34-前端应用训练系统/adapters/bdsm_fundamental_collector.py" in paths
    assert "39-金融语义蒸馏系统/scripts/gen_spacetime_events.py" in paths
