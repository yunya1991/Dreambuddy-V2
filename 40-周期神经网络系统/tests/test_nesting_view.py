# -*- coding: utf-8 -*-
"""nesting_view（62 SPEC-62-四周期嵌套融合 v0.7 §3.2）验收测试。

覆盖 N-AC2 / N-AC3 / N-AC4 / N-AC5 / N-AC11 / N-AC11b 与 fail-open 口径。
全部使用合成数据，不依赖真实 19 DAL（本地无全量镜像）。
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
def p1b():
    _load("halving_theory", _SCRIPTS / "halving_theory.py")
    return _load("p1b_theory_cycle", _SCRIPTS / "p1b_theory_cycle.py")


@pytest.fixture()
def params(p1b):
    return p1b.load_params()


@pytest.fixture()
def contract():
    return {
        "schema": "theory_contract.v1",
        "version": "0.7.0",
        "reviewed_at": "2026-12-19",
        "nesting": {"ratio": "1:3:6:18"},
        "cycles": {
            "kondratieff": {
                "definition": {"length_years": [45, 60]},
                "phase_table_version": "kd.v1",
                "phase_table": {
                    "disputed": True,
                    "phases": [
                        {"phase": "recovery", "from": "1982", "to": "1991"},
                        {"phase": "prosperity", "from": "1991", "to": "2004"},
                        {"phase": "recession", "from": "2005", "to": "2019"},
                        {"phase": "depression", "from": "2019", "to": "2030"},
                    ],
                },
            }
        },
    }


def _full_layers() -> dict:
    """四层齐备的合成层（相位 + 均长 + 轮数 + 跨度）。"""
    return {
        "kondratieff": {
            "phase": "depression",
            "phase_from": "2019",
            "phase_to": "2030",
            "disputed": True,
            "confidence": "background_only",
        },
        "kuznets": {
            "phase": "contraction",
            "last_confirmed_phase": "contraction",
            "mean_cycle_years": 16.0,
            "months_since_turn": 40,
            "n_cycles": 3,
            "confidence": "medium",
            "as_of_period": "2026-09",
            "series": [{"t": "1959-09"}, {"t": "2026-09"}],
        },
        "juglar": {
            "phase": "contraction",
            "last_confirmed_phase": "contraction",
            "mean_cycle_years": 8.5,
            "months_since_turn": 20,
            "n_cycles": 8,
            "confidence": "medium",
            "as_of_period": "2026-09",
            "series": [{"t": "1947-03"}, {"t": "2026-09"}],
        },
        "kitchin": {
            "phase": "active_restock",
            "phase_months": 3,
            "mean_cycle_years": 5.0,
            "n_cycles": 6,
            "confidence": "low",
            "as_of_period": "2026-09",
            "series": [{"t": "1992-01"}, {"t": "2026-09"}],
        },
    }


def _walk_keys(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield key
            yield from _walk_keys(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_keys(item)


# ── N-AC2：layers 与三线一致、direction 恒 null ──────────────────


def test_layers_mirror_cycles_and_never_carry_direction(p1b, contract, params):
    layers = _full_layers()
    view = p1b.build_nesting_view(layers, contract, params, generated_at="2026-12-20T00:00:00")

    assert view["schema"] == "nesting_view.v1"
    assert view["display_only"] is True
    assert view["not_for_execution"] is True
    assert [item["cycle"] for item in view["layers"]] == [
        "kondratieff",
        "kuznets",
        "juglar",
        "kitchin",
    ]
    for item in view["layers"]:
        source = layers[item["cycle"]]
        assert item["phase"] == source["phase"]
        assert item["direction"] is None  # 红线：不得出现 "up"/"down"
        assert item["phase_deg"] is not None
        assert 0.0 <= item["phase_deg"] < 360.0
        # phase_half 必须与 phase_deg 自洽（契约无 asymmetry_prior → 分界 0.5）
        expected = "first" if item["phase_deg"] / 360.0 < 0.5 else "second"
        assert item["phase_half"] == expected

    # 康波萧条期落在自身周期后半段（270°–360°）
    kd = view["layers"][0]
    assert kd["phase_half"] == "second"
    assert kd["disputed"] is True
    assert kd["period_years"] == pytest.approx(52.5)


# ── N-AC3：恰 6 对、无汇总分 ────────────────────────────────────


def test_resonance_has_exactly_six_pairs_without_summary_score(p1b, contract, params):
    view = p1b.build_nesting_view(_full_layers(), contract, params)
    resonance = view["resonance"]

    assert resonance["metric_kind"] == "geometric"
    assert resonance["threshold_source"] == "convention"
    pairs = resonance["pairs"]
    assert len(pairs) == 6
    seen = set()
    for pair in pairs:
        assert set(pair) == {"a", "b", "same_half", "pos_gap", "label"}
        key = frozenset((pair["a"], pair["b"]))
        assert key not in seen
        seen.add(key)
        assert pair["label"] in ("强共位", "同段", "异段")
        if pair["label"] == "强共位":
            assert pair["same_half"] is True
            assert pair["pos_gap"] < 0.15
        if pair["label"] == "异段":
            assert pair["same_half"] is False

    halves = {item["cycle"]: item["phase_half"] for item in view["layers"]}
    for pair in pairs:
        assert pair["same_half"] is (halves[pair["a"]] == halves[pair["b"]])

    keys = set(_walk_keys(view))
    assert "score" not in keys  # v0.5 删除汇总分
    assert "align" not in keys  # v0.4 改名 same_half


# ── N-AC4：约束档无任何系数 ─────────────────────────────────────


def test_constraint_is_tier_only_without_coefficients(p1b, contract, params):
    view = p1b.build_nesting_view(_full_layers(), contract, params)
    constraint = view["constraint"]

    forbidden = ("factor", "multiplier", "cap_pct", "amplitude_scale")
    for name in forbidden:
        assert name not in constraint
    assert constraint["tier"] == "strong"
    assert constraint["source_cycle"] == "kondratieff"
    assert constraint["source_phase"] == "depression"
    assert constraint["evidence_level"] == "C"
    assert isinstance(constraint["historical_n"], int)
    assert "萧条" in constraint["note"]
    assert "证据 C" in constraint["note"]
    for word in ("必然", "一定", "将会涨", "目标价"):
        assert word not in constraint["note"]


def test_constraint_tier_map_follows_kondratieff_phase(p1b, contract, params):
    layers = _full_layers()
    layers["kondratieff"]["phase"] = "recovery"
    assert p1b.build_nesting_view(layers, contract, params)["constraint"]["tier"] == "medium"
    layers["kondratieff"]["phase"] = "prosperity"
    assert p1b.build_nesting_view(layers, contract, params)["constraint"]["tier"] == "weak"


# ── N-AC11：均长比四态 + 敏感性降级 ─────────────────────────────


@pytest.mark.parametrize(
    ("juglar_mean", "expected"),
    [
        (0.13 * 52.5, "inconclusive"),
        (0.20 * 52.5, "supports_6"),
        (0.08 * 52.5, "supports_9"),
        (0.30 * 52.5, "both_violation"),
    ],
)
def test_ratio_check_four_states(p1b, contract, params, juglar_mean, expected):
    layers = {"juglar": {"mean_cycle_years": juglar_mean}}
    check = p1b.build_nesting_view(layers, contract, params)["ratio_check"]

    assert check["basis"] == "mean_period_ratio"
    assert check["ratio_observed"] == pytest.approx(juglar_mean / 52.5, rel=1e-6)
    assert check["ratio_verdict"] == expected
    assert check["sensitivity"]["verdict_stable"] is True
    assert "ratio_ambiguous" not in check


def test_ratio_check_real_point_estimate_is_downgraded(p1b, contract, params):
    """实测 juglar=8.38 → 原始 supports_6，但敏感性翻转 → 最终 inconclusive。"""
    layers = {"juglar": {"mean_cycle_years": 8.38}}
    check = p1b.build_nesting_view(layers, contract, params)["ratio_check"]

    assert check["ratio_observed"] == pytest.approx(0.1596, abs=5e-4)
    assert check["verdict_by_6"] == "pass"
    assert check["verdict_by_9"] == "violation"
    assert check["ratio_verdict_raw"] == "supports_6"
    assert check["sensitivity"]["verdict_stable"] is False
    assert check["sensitivity"]["flip_at_years"] == pytest.approx(53.9, abs=0.2)
    assert check["ratio_verdict"] == "inconclusive"
    assert check["sensitivity"]["denominator_range"] == [45.0, 60.0]
    assert "ratio_ambiguous" not in check


# ── N-AC11b：层内自洽三档 ───────────────────────────────────────


def _selfcheck_case(layers: dict, p1b, contract, params) -> dict:
    return p1b.build_nesting_view(layers, contract, params)["ratio_check"]["selfcheck"]


def test_selfcheck_dev_is_counts_times_mean_over_span(p1b, contract, params):
    layers = _full_layers()
    selfcheck = _selfcheck_case(layers, p1b, contract, params)

    assert set(selfcheck) == {"kuznets", "juglar", "kitchin"}
    for name, entry in selfcheck.items():
        source = layers[name]
        implied = source["n_cycles"] * source["mean_cycle_years"]
        span = entry["span_years"]
        assert entry["counts"] == source["n_cycles"]
        assert entry["implied_years"] == pytest.approx(implied, abs=0.01)
        assert entry["dev"] == pytest.approx(abs(implied - span) / span, abs=1e-3)
        assert entry["margin"] == pytest.approx(0.35 - entry["dev"], abs=2e-3)
        assert entry["near_threshold"] is (0.30 < entry["dev"] <= 0.35)
        assert entry["suspicious"] is (entry["dev"] > 0.35)


def test_selfcheck_flags_near_threshold_and_suspicious(p1b, contract, params):
    near = {
        "kitchin": {
            "n_cycles": 4,
            "mean_cycle_years": 16.0,  # 4×16=64 vs 跨度 94 → dev 0.319
            "as_of_period": "2026-09",
            "series": [{"t": "1932-09"}],
        }
    }
    entry = _selfcheck_case(near, p1b, contract, params)["kitchin"]
    assert entry["near_threshold"] is True
    assert entry["suspicious"] is False

    bad = {
        "kitchin": {
            "n_cycles": 8,
            "mean_cycle_years": 16.0,  # 8×16=128 vs 跨度 94 → dev 0.362
            "as_of_period": "2026-09",
            "series": [{"t": "1932-09"}],
        }
    }
    entry = _selfcheck_case(bad, p1b, contract, params)["kitchin"]
    assert entry["suspicious"] is True
    assert entry["near_threshold"] is False


# ── N-AC5：关闭时产物逐字节相同 ─────────────────────────────────


def test_disabled_nesting_keeps_artifact_identical(p1b, contract, params, monkeypatch):
    off = json.loads(json.dumps(params))
    off["nesting_view"]["enabled"] = False
    without = p1b.build_artifact(off, contract, {}, None, {})
    with_view = p1b.build_artifact(params, contract, {}, None, {})

    assert "nesting_view" not in without
    assert "nesting_view" in with_view

    stripped = {k: v for k, v in with_view.items() if k != "nesting_view"}
    without["generated_at"] = "T"
    stripped["generated_at"] = "T"
    assert stripped == without


# ── fail-open ───────────────────────────────────────────────────


def test_nesting_view_degrades_without_raising(p1b, params):
    """无契约 / 空层 / 脏数据都必须降级返回，不得抛异常。"""
    view = p1b.build_nesting_view({}, None, params)
    assert view["schema"] == "nesting_view.v1"
    assert view["degraded"].startswith("insufficient_layers")
    assert view["constraint"] is None
    assert view["resonance"]["pairs"] == []
    assert view["ratio_check"]["degraded"] == "insufficient_means"

    dirty = {
        "kondratieff": {"phase": "not-a-phase", "phase_from": "x", "phase_to": None},
        "kuznets": {"phase": None, "mean_cycle_years": "nan", "n_cycles": None},
        "juglar": {"phase": "contraction", "mean_cycle_years": None},
        "kitchin": {"phase": "active_restock", "phase_months": None},
    }
    view = p1b.build_nesting_view(dirty, {}, params)
    assert view["degraded"]
    for item in view["layers"]:
        assert item["direction"] is None


def test_artifact_without_dal_still_emits_nesting_view(p1b, contract, params):
    artifact = p1b.build_artifact(params, contract, {}, None, {})
    view = artifact["nesting_view"]
    assert view["schema"] == "nesting_view.v1"
    assert view["degraded"], "无数据时必须显式降级"
    assert artifact["degraded"] is True


def test_artifact_without_contract_still_exits_zero(p1b, params, tmp_path):
    out = tmp_path / "theory_cycle.json"
    rc = p1b.run(
        dal_path=tmp_path / "no-such.db",
        out_path=out,
        params_path=_DOMAIN / "config" / "theory_cycle_params.json",
        contract_path=tmp_path / "no-such-contract.json",
    )
    assert rc == 0
    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert artifact["nesting_view"]["degraded"]
