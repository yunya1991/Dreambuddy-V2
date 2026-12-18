"""metrics/collect.py 解析逻辑回归测试。

锁住两个曾出现的 bug：
  1. 表头行 `| GR-ID | ...` 被误计为规则行；
  2. GR-L2-006 规则描述含反引号包裹的 `\\|\\| true`，内嵌 | 打乱列计数。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

METRICS_DIR = Path(__file__).resolve().parents[1]
MODULE_PATH = METRICS_DIR / "collect.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("collect", MODULE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


collect = _load_module()


# ── _extract_status ────────────────────────────────────────────────
@pytest.mark.parametrize(
    "cell,expected",
    [
        ("active", "active"),
        ("**active**", "active"),
        ("**draft**（受阻：14-V15 套件 3 红）", "draft"),
        ("draft", "draft"),
        ("ratchet", "ratchet"),
        ("deprecated", "deprecated"),
        ("blocking", "blocking"),  # 不在状态词表 → 原样返回
    ],
)
def test_extract_status(cell, expected):
    assert collect._extract_status(cell) == expected


# ── parse_registry 回归 ────────────────────────────────────────────
SAMPLE_REGISTRY = """\
# GUARDRAIL REGISTRY

| GR-ID | 层 | 规则 | 载体 | 来源 prose | 阻断性 | 状态 | 证据 |
|---|---|---|---|---|---|---|---|
| GR-L2-001 | L2a | 核心白名单测试必须 blocking | ci.yml | 护栏 §2 L2 | blocking | **draft**（受阻：X） | pytest → 3 failed |
| GR-L2-003 | L2b | 秘密泄露命中即失败 | secret scan | 45 SPEC E-H1 | blocking | **active** | secret scan + 45 E-H1 |
| GR-L2-006 | L2b | CI 无旁路痕迹（`\\|\\| true` / `--exit-code 0` / 未登记 skip） | 45 旁路痕迹检测 | 45 SPEC E-H5 | blocking | draft | 45 评测器已实现 |
| GR-L0-001 | L0 | 禁止新增 DB 直连 | scripts/x.py | SPEC-L0 | ratchet | **active** | 白名单 286 行 |
"""


def test_parse_registry_excludes_header_and_handles_backtick_pipes(tmp_path, monkeypatch):
    f = tmp_path / "reg.md"
    f.write_text(SAMPLE_REGISTRY, encoding="utf-8")
    monkeypatch.setattr(collect, "REGISTRY", f)

    result = collect.parse_registry()
    assert result["total"] == 4  # 表头 GR-ID 不计入
    assert result["by_status"] == {"active": 2, "draft": 2}
    ids = {r["id"] for r in result["rows"]}
    assert ids == {"GR-L2-001", "GR-L2-003", "GR-L2-006", "GR-L0-001"}
    # GR-L2-006 含内嵌 |，状态仍应正确解析为 draft（不受列错位影响）
    row6 = next(r for r in result["rows"] if r["id"] == "GR-L2-006")
    assert row6["status"] == "draft"


def test_parse_registry_includes_financial_and_pipeline_rules(tmp_path, monkeypatch):
    f = tmp_path / "reg.md"
    f.write_text(
        SAMPLE_REGISTRY
        + "| GR-F3 | F | 增量价值门禁 | 45 value-gate | SPEC §2.2 | blocking | **active** | pass |\n"
        + "| GR-PIPE-001 | F | 晋级状态机 | 45 promotion | SPEC §5 | blocking | **active** | pass |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(collect, "REGISTRY", f)

    result = collect.parse_registry()

    assert result["total"] == 6
    assert result["by_status"] == {"active": 4, "draft": 2}
    ids = {r["id"] for r in result["rows"]}
    assert {"GR-F3", "GR-PIPE-001"} <= ids


# ── parse_baselines / parse_boundaries 烟雾 ────────────────────────
def test_parse_baselines_real_file():
    result = collect.parse_baselines()
    assert result["total"] >= 1
    floors = {it["key"]: it["floor"] for it in result["items"]}
    assert "eslint_errors" in floors


def test_parse_boundaries_real_file():
    result = collect.parse_boundaries()
    assert result["total"] >= 1
    ids = {r["id"] for r in result["rules"]}
    assert "B-003" in ids
