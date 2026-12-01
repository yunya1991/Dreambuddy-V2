"""exp_29_sector_narrative_gain 门禁工具测试（SPEC-29 赛道层 D12）。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "experiments"
    / "exp_29_sector_narrative_gain.py"
)


def _load_module():
    base = _SCRIPT.parents[1]
    for path in (_SCRIPT.parent, base):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    spec = importlib.util.spec_from_file_location("exp_29_sector_narrative_gain", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_narrative_features_long_capex():
    mod = _load_module()
    feats = mod.narrative_features("AI服务器需求爆发，数据中心资本开支上修，DRAM与HBM供不应求")
    assert feats["narr_any"] == 1.0
    assert feats["narr_ai_memory_hit"] == 1.0
    assert feats["narr_ai_memory_dir"] == 1.0
    assert feats["narr_ai_capex"] == 1.0
    assert feats["narr_mem_tight"] == 1.0


def test_narrative_features_export_control_short():
    mod = _load_module()
    feats = mod.narrative_features("美国收紧对华光刻机出口管制")
    assert feats["narr_equipment_hit"] == 1.0
    assert feats["narr_equipment_dir"] == -1.0
    assert feats["narr_export_control"] == 1.0
    assert feats["narr_ai_memory_hit"] == 0.0


def test_narrative_features_require_product_anchor():
    mod = _load_module()
    feats = mod.narrative_features("AI资本开支上修，数据中心建设加速")
    assert feats["narr_any"] == 0.0


def test_narrative_features_conflicting_direction_has_no_sign():
    mod = _load_module()
    feats = mod.narrative_features("DRAM供不应求，但机构预计合约价走跌")
    assert feats["narr_ai_memory_hit"] == 1.0
    assert feats["narr_ai_memory_dir"] == 0.0


def test_m1_gate_pass_and_fail():
    mod = _load_module()

    def win(base, group):
        return {"groups": {"base": {"brier_m1_cal": base}, "narr_all": {"brier_m1_cal": group}}}

    passed = mod.m1_gate([win(0.30, 0.28), win(0.30, 0.27), win(0.30, 0.29), win(0.30, 0.28)])
    assert passed["verdict"] == "pass"
    assert passed["better_windows"] == 4
    failed = mod.m1_gate([win(0.30, 0.295), win(0.30, 0.30), win(0.30, 0.31), win(0.30, 0.29)])
    assert failed["verdict"] == "fail"


def test_fusion_gate_insufficient_coverage():
    mod = _load_module()
    rows = [
        {
            "evidence_features": {"narr_ai_memory_dir": 1.0},
            "matrix_score": 0.0,
            "stat": {},
            "forward_return_24h": 0.01,
        }
    ] * 10
    assert mod.fusion_gate(rows)["verdict"] == "insufficient_coverage"


def _fusion_rows(narr_sign, matrix_sign, forward_sign):
    rows = []
    for index in range(120):
        rows.append(
            {
                "evidence_features": {"narr_any": 1.0, "narr_ai_memory_dir": narr_sign(index)},
                "matrix_score": matrix_sign(index),
                "stat": {"score": 0.0},
                "forward_return_24h": 0.01 * forward_sign(index),
            }
        )
    return rows


def test_fusion_gate_pass_with_orthogonal_positive_signal():
    mod = _load_module()
    rows = _fusion_rows(
        lambda i: 1.0 if i % 2 == 0 else -1.0, lambda i: 0.0, lambda i: 1.0 if i % 2 == 0 else -1.0
    )
    report = mod.fusion_gate(rows)
    assert report["verdict"] == "pass"
    assert report["max_abs_corr"] == 0.0
    assert report["incremental_brier"] > 0


def test_fusion_gate_fails_on_high_correlation():
    mod = _load_module()
    same = lambda i: 1.0 if i % 2 == 0 else -1.0  # noqa: E731
    rows = _fusion_rows(same, same, lambda i: 1.0 if i % 2 == 0 else -1.0)
    report = mod.fusion_gate(rows)
    assert report["verdict"] == "fail"
    assert report["max_abs_corr"] > mod.MAX_ABS_CORR


def test_attach_features_does_not_mutate_input():
    mod = _load_module()
    rows = [{"title": "DRAM供不应求", "evidence_features": None}]
    enriched = mod.attach_features(rows)
    assert rows[0]["evidence_features"] is None
    assert enriched[0]["evidence_features"]["narr_any"] == 1.0
