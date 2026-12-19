# -*- coding: utf-8 -*-
"""4y 减半理论曲线测试（40 唯一计算源）。

覆盖：黄金样本数值、产物红线（无方向量/价格目标）、契约 fail-open、P1b 集成。
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_DOMAIN = Path(__file__).resolve().parents[1]
_SCRIPTS = _DOMAIN / "scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def halving():
    return _load("halving_theory", _SCRIPTS / "halving_theory.py")


@pytest.fixture(scope="module")
def p1b(halving):
    return _load("p1b_theory_cycle", _SCRIPTS / "p1b_theory_cycle.py")


def _contract(tmp_path: Path) -> Path:
    contract = {
        "schema": "theory_contract.v1",
        "version": "0.6.0",
        "reviewed_by": "zhangjiangtao",
        "reviewed_at": "2026-12-19",
        "cycles": {
            "kondratieff": {
                "phase_table_version": "kd.v1",
                "phase_table": {
                    "disputed": True,
                    "phases": [{"phase": "depression", "from": "2019", "to": "2030"}],
                },
            },
            "kuznets": {"compute_policy": {"allowed": ["phase_prior"]}},
            "juglar": {"compute_policy": {"allowed": ["phase_prior"]}},
            "kitchin": {"compute_policy": {"allowed": ["shadow_record_only"]}},
            "halving": {
                "parent_cycle": "kitchin",
                "is_branch": True,
                "canonical_source": {
                    "domain": "40-周期神经网络系统",
                    "module": "scripts/halving_theory.py::cycle4y_theory",
                    "artifact": "40-周期神经网络系统/theory_cycle.json#halving",
                },
            },
        },
    }
    path = tmp_path / "theory_contract.v1.json"
    path.write_text(json.dumps(contract), encoding="utf-8")
    return path


def test_golden_sample_2026_12_19(halving):
    """与 11 旧实现逐点等价（P4 删除前固化的黄金样本）。"""
    block = halving.cycle4y_theory(today="2026-12-19")
    assert block["total_days"] == 1460
    assert block["t_rel_current"] == 973
    assert block["progress"] == 0.6664
    assert block["current_stage_name"] == "恐慌"
    assert -3.3 < block["current_level"] < -3.1
    assert block["computed_by_40"] is True
    assert block["counts_weight"] is False
    assert block["direction"] is None
    assert block["degraded"] is None
    assert len(block["milestones"]) == 11
    assert block["milestones"][0] == {"t_rel": 0, "label": "减半复苏", "date": "2024-04-20"}
    assert len(block["series"]["t_rel"]) == 365
    assert block["series"]["t_rel"][0] == 0
    assert block["series"]["t_rel"][-1] == 1460


def test_no_price_target_or_direction_fields(halving):
    text = json.dumps(halving.cycle4y_theory(today="2026-12-19"), ensure_ascii=False).lower()
    for banned in ("target", "price", "forecast", "direction_vote", "预期收益"):
        assert banned not in text


def test_param_ranges_pchip_anchor_values(halving):
    # 锚点处 level 与 11 旧实现一致（PCHIP 过锚点）
    assert abs(halving.level_at(0) - 0.0) < 1e-6
    assert abs(halving.level_at(480) - 3.8) < 1e-6
    assert abs(halving.level_at(866) - -3.8) < 1e-6


def test_stage_of_level_boundaries(halving):
    stages = halving.load_params()["regime_stages"]
    assert halving.stage_of_level(3.0, stages) == "极端狂热"
    assert halving.stage_of_level(1.3, stages) == "繁荣过热"
    assert halving.stage_of_level(-2.0, stages) == "深度衰退"
    assert halving.stage_of_level(-3.9, stages) == "恐慌"


def test_p1b_halving_layer_computes_and_has_no_direction(p1b, tmp_path):
    contract, reason = p1b.load_contract(_contract(tmp_path), 180)
    assert reason is None
    block = p1b.halving_layer(contract)
    assert block["computed_by_40"] is True
    assert block["mode"] == "shadow_record_only"
    assert block["counts_weight"] is False
    assert block["direction"] is None
    assert block["parent_cycle"] == "kitchin"
    assert block["is_branch"] is True
    assert block["series"]["level"]
    assert block["canonical_source"]["domain"] == "40-周期神经网络系统"


def test_p1b_halving_layer_fail_open_without_contract(p1b):
    block = p1b.halving_layer(None, "contract_missing")
    assert block["computed_by_40"] is False
    assert block["degraded"] == "contract_missing"
    assert block["series"] == {"t_rel": [], "level": []}
    assert block["direction"] is None


def test_p1b_artifact_degrades_halving_when_contract_missing(p1b):
    params = p1b.load_params()
    artifact = p1b.build_artifact(params, None, {}, "contract_missing", {})
    assert artifact["halving"]["computed_by_40"] is False
    assert artifact["halving"]["degraded"] == "contract_missing"
    assert "halving:contract_missing" in artifact["data_quality"]["degraded"]
