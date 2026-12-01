"""生成器 build_arch_tracker 的 RED→GREEN 测试。

断言：生成器能从仓库各真实数据源采集到架构看板所需的可量化指标，
且数值与当前仓库实际状态一致（不是随机数、不是硬编码过时值）。
"""

import os
import sys
from datetime import datetime

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, SCRIPTS_DIR)

import build_arch_tracker as bat  # noqa: E402

# ── 采集函数：稳定值精确断言 ──────────────────────────────────


def test_count_capabilities_equals_manifest_94():
    """54 capability_manifest.yaml 的 capabilities 列表长度 = 94。"""
    assert bat.count_capabilities() == 94


def test_count_frozen_contracts_equals_6():
    """49 contracts/ 下的 schema 契约文件数（不含 examples）= 6。"""
    assert bat.count_frozen_contracts() == 6


def test_count_decisions_confirmed_and_pending():
    """DECISIONS.md：已确认 11 / 待确认 18。"""
    confirmed, pending = bat.count_decisions()
    assert (confirmed, pending) == (11, 18)


def test_count_registry_sources_equals_10():
    """42 registry.yaml 的 subsystems 数量 = 10（看板标 12 是错的）。"""
    assert bat.count_registry_sources() == 10


def test_bus_state_signal_and_reject_counts():
    """50 runtime/bus_state.json：17 信号 / 0 拒绝。"""
    state = bat.get_bus_state()
    assert state["signal_count"] == 17
    assert state["rejected_count"] == 0


def test_ml_trade_service_lines_equals_232826():
    """10 域 ml_trade_service.py 实际行数 = 232826（看板 187K 已过时）。"""
    assert bat.count_ml_trade_service_lines() == 232826


def test_wiki_pages_total_16():
    """2-KNOWLEDGE/wiki 内容页（sources+entities+concepts+syntheses）= 16。"""
    pages = bat.count_wiki_pages()
    assert pages["total"] == 16
    assert pages["by_dir"] == {"sources": 6, "entities": 1, "concepts": 6, "syntheses": 3}
    assert pages["total"] == sum(pages["by_dir"].values())


# ── 采集函数：动态值断言类型与合理性 ──────────────────────────


def test_memory_total_is_positive_int():
    """cognitive_memory.db memories 表条数为正整数（会随时间增长，不断言精确值）。"""
    total = bat.count_memory_total()
    assert isinstance(total, int) and total > 300_000


def test_memory_quality_distribution_has_five_levels():
    """质量分布应含 S/A/B/C/D 五级且合计等于 total。"""
    dist = bat.count_memory_quality_distribution()
    assert set(dist.keys()) == {"S", "A", "B", "C", "D"}
    assert sum(dist.values()) == bat.count_memory_total()


def test_emergence_metrics_last_ts_is_iso_and_stale_days_positive():
    """48 emergence_metrics.jsonl 末条 ts 可解析为 ISO，停更天数 ≥ 0。"""
    info = bat.get_emergence_metrics_info()
    ts = datetime.fromisoformat(info["last_ts"])
    assert ts.tzinfo is not None
    assert isinstance(info["stale_days"], int) and info["stale_days"] >= 0


# ── 聚合：collect_metrics 结构完整 ────────────────────────────


def test_collect_metrics_contains_all_fields():
    """collect_metrics 返回的 dict 含看板所需全部字段。"""
    m = bat.collect_metrics()
    required = {
        "capability_count",
        "frozen_contracts",
        "decisions_confirmed",
        "decisions_pending",
        "registry_sources",
        "signal_count",
        "rejected_count",
        "bus_state_generated_at",
        "ml_trade_service_lines",
        "wiki_pages",
        "wiki_pages_by_dir",
        "memory_total",
        "memory_quality_dist",
        "emergence_last_ts",
        "emergence_stale_days",
    }
    assert required.issubset(m.keys())


# ── 一致性校验：能检出声明与实测不符 ──────────────────────────


def test_validate_detects_known_mismatches():
    """校验器应检出当前已知的失真：10域行数声明≠实测、42源数声明≠实测。"""
    m = bat.collect_metrics()
    # 注入已知的错误声明（模拟看板里的过时值），校验器必须标红
    claimed = {
        "ml_trade_service_lines": 187255,  # 看板写的 187K
        "registry_sources": 12,  # 看板写的 12
    }
    results = bat.validate(m, claimed)
    mismatch = {r["field"] for r in results if r["status"] == "mismatch"}
    assert "ml_trade_service_lines" in mismatch
    assert "registry_sources" in mismatch
    # 正确的声明应为 ok
    claimed_ok = {"ml_trade_service_lines": m["ml_trade_service_lines"]}
    results_ok = bat.validate(m, claimed_ok)
    assert all(r["status"] == "ok" for r in results_ok)
