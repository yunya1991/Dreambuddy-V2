"""registry.py 测试：白名单稳定、params_hash 一致、展示/训练隔离。"""

from __future__ import annotations

from dataclasses import replace

from dreambuddy_evolution.feature_layer import contracts as C
from dreambuddy_evolution.feature_layer import registry as R
from dreambuddy_evolution.feature_layer.contracts import ScaleSpec


def test_registry_not_empty_and_visual_only():
    defs = R.list_definitions()
    assert len(defs) >= 30, f"白名单不应为空，实际 {len(defs)}"
    # 全部 visual_only：展示/训练隔离
    assert all(fd.usage_scope == C.USAGE_VISUAL_ONLY for fd in defs)


def test_params_hash_stable_across_rebuild():
    """reset 缓存后重建，相同 fd_id 的 params_hash 不变（白名单可复现）。"""
    before = {fd_id: R.get(fd_id).params_hash for fd_id in R.all_definition_ids()}
    R.reset_cache_for_tests()
    after = {fd_id: R.get(fd_id).params_hash for fd_id in R.all_definition_ids()}
    assert before == after


def test_params_hash_changes_when_scale_window_changes():
    fd = R.get("C1_funding_rate_raw_ema20")
    assert fd is not None
    h0 = fd.params_hash
    fd2 = replace(
        fd, scale=ScaleSpec(scale_type=C.SCALE_ROLLING_MAD, window=90, min_samples=30, ddof=1)
    )
    fd2 = replace(fd2, params_hash=C.compute_params_hash(fd2))
    assert h0 != fd2.params_hash


def test_usage_scope_does_not_change_params_hash():
    fd = R.get("C1_funding_rate_raw_ema20")
    h0 = fd.params_hash
    fd_research = replace(fd, usage_scope=C.USAGE_RESEARCH_CANDIDATE)
    assert C.compute_params_hash(fd_research) == h0


def test_days_to_fomc_has_no_dynamic_or_statistical_anchor():
    """SPEC §4：事件时间 days_to_fomc 禁止做均线/统计锚。"""
    defs = R.definitions_for_factor("fomc_calendar", "timestamp")
    anchor_types = {fd.anchor.anchor_type for fd in defs}
    assert C.ANCHOR_DYNAMIC not in anchor_types
    assert C.ANCHOR_STATISTICAL not in anchor_types


def test_funding_has_structural_anchor_zero():
    defs = R.definitions_for_factor("okx_derivatives", "funding_rate_pct")
    struct = [fd for fd in defs if fd.anchor.anchor_type == C.ANCHOR_STRUCTURAL]
    assert len(struct) == 1
    assert struct[0].anchor.params["constant"] == 0.0


def test_mvrv_has_structural_anchor_one():
    defs = R.definitions_for_factor("cycle_signals", "bottom_mvrv_value")
    struct = [fd for fd in defs if fd.anchor.anchor_type == C.ANCHOR_STRUCTURAL]
    assert struct and struct[0].anchor.params["constant"] == 1.0


def test_registry_exposes_no_write_api():
    """展示/训练隔离：registry 只暴露 get/list/read，不暴露 add/set/delete。"""
    public = [name for name in dir(R) if not name.startswith("_")]
    write_names = {"add", "set", "delete", "remove", "update", "register", "mutate"}
    assert write_names.isdisjoint(set(public)), f"发现疑似写接口: {write_names & set(public)}"


def test_stablecoin_registered_but_will_be_unavailable_at_materialize():
    """C7 stablecoin 本地数据债：定义仍注册（云端可能有数据），物化层按样本数判 unavailable。"""
    defs = R.definitions_for_factor("stablecoin_supply", "total_circulating_usd_bln")
    # 注册表层面不预设 unavailable；由物化器判定
    assert len(defs) >= 2  # 至少动态+统计锚
