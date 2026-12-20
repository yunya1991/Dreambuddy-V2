"""E3：下游消费边界复核（只读治理，零业务代码改动）。

判据（SPEC-62 §5）：
- 23 / 11 / 6-TRADING：禁止 import、读文件、经 API 间接消费引擎产物；
- 15：不接入（已直读 allocation_plan.json）；
- 42 / 43 / 50：禁止直接读取 cycle_forecast.json；
- 引擎与前端适配层：禁止写 macro_constraint.caps。

只扫描代码文件（.py/.ts/.tsx/.js/.sh/unit/yaml），文档叙事不算消费。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[2]

CONSUMER_DIRS = (
    "23-四层闭环自进化交易架构",
    "11-易经推理系统",
    "15-监控告警系统",
    "42-神经网络交易协调层",
    "43-战略承接推演层",
    "50-NN主矛盾评估器",
    "6-TRADING",
)

CODE_SUFFIXES = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".sh",
    ".yaml",
    ".yml",
    ".service",
    ".timer",
}

SKIP_DIR_NAMES = {
    "node_modules",
    ".next",
    "dist",
    "build",
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    "coverage",
    "acceptance_bundles",
}

# 引擎产物/模块/路由的三种引用形态
FORBIDDEN_TOKENS = ("cycle_forecast", "cycle-forecast", "/api/cycle/forecast")

ENGINE_AND_ADAPTER_FILES = (
    "40-周期神经网络系统/scripts/cycle_forecast.py",
    "3.1-FRONTEND/src/lib/cycle-forecast.ts",
    "3.1-FRONTEND/src/components/features/cycle/useForecast.ts",
    "3.1-FRONTEND/src/app/api/cycle/forecast/route.ts",
    "3.1-FRONTEND/src/components/features/cycle/CycleForecast.tsx",
    "3.1-FRONTEND/src/lib/cycle-data.ts",
)


def _iter_code_files(root: Path):
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix not in CODE_SUFFIXES:
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        yield path


def _hits(files, tokens) -> list[str]:
    hits: list[str] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for token in tokens:
            if token in text:
                hits.append(f"{path.relative_to(BASE)}:{token}")
    return hits


@pytest.mark.parametrize("domain", CONSUMER_DIRS)
def test_consumer_domain_zero_engine_reference(domain: str):
    """23/11/6/15/42/43/50 的代码不得引用引擎产物、模块或路由。"""
    root = BASE / domain
    assert root.is_dir(), f"域目录不存在：{domain}"
    hits = _hits(_iter_code_files(root), FORBIDDEN_TOKENS)
    assert hits == [], f"{domain} 不得消费引擎产物，命中：{hits}"


@pytest.mark.parametrize("relative", ENGINE_AND_ADAPTER_FILES)
def test_engine_and_adapter_do_not_write_macro_constraint(relative: str):
    """引擎与其前后端适配层不得写 macro_constraint.caps（硬约束）。"""
    path = BASE / relative
    assert path.is_file(), f"文件不存在：{relative}"
    text = path.read_text(encoding="utf-8")
    assert "macro_constraint" not in text, f"{relative} 不得引用 macro_constraint"
    assert '"caps"' not in text and "'caps'" not in text, f"{relative} 不得出现 caps 写入口"


def test_15_still_reads_allocation_plan_only():
    """15 保持现状：继续直读 allocation_plan.json，不接引擎产物。"""
    script = BASE / "15-监控告警系统" / "scripts" / "alloc_drift_alert.py"
    assert script.is_file(), "15 配额漂移告警脚本缺失"
    text = script.read_text(encoding="utf-8")
    assert "allocation_plan.json" in text
    assert "cycle_forecast" not in text
    assert "/api/cycle/forecast" not in text


def test_15_working_tree_unchanged():
    """E3 门禁：15 域工作区无改动（未接入、未回改）。"""
    git = shutil.which("git")
    if not git:
        pytest.skip("git 不可用")
    result = subprocess.run(
        [git, "-C", str(BASE), "status", "--porcelain", "--", "15-监控告警系统"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "", f"15 域存在改动：\n{result.stdout}"
