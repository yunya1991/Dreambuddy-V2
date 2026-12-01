"""build() 聚合测试：采集→校验→渲染，返回可写盘的产物。"""

import json
import os
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, SCRIPTS_DIR)

import build_arch_tracker as bat  # noqa: E402


def test_build_returns_complete_payload():
    """build() 返回 data_js / validation_report / metrics / validation。"""
    result = bat.build()
    assert {"data_js", "validation_report", "metrics", "validation"}.issubset(result.keys())
    # data_js 是合法的 window 赋值 + 可解析 JSON
    assert result["data_js"].strip().startswith("window.__ARCH_DATA__ = ")
    body = result["data_js"].strip()[len("window.__ARCH_DATA__ = ") :].rstrip(";").strip()
    parsed = json.loads(body)
    assert "metrics" in parsed and "validation" in parsed
    assert parsed["metrics"]["capability_count"] == 94


def test_build_with_default_claimed_is_aligned():
    """看板显示已通过占位符修正为实测值，DEFAULT_CLAIMED 同步对齐后 build 不应再有 mismatch。"""
    result = bat.build()
    mismatch = [r for r in result["validation"] if r["status"] == "mismatch"]
    assert mismatch == [], f"看板声明应与实测对齐，但仍有漂移：{mismatch}"
    actual = {r["field"]: r["actual"] for r in result["validation"]}
    assert actual["registry_sources"] == 10
    assert actual["ml_trade_service_lines"] == 232826


def test_build_detects_drift_when_claimed_stale():
    """显式传入过时声明时，build 仍须检出 mismatch（漂移检出能力不退化）。"""
    result = bat.build(claimed={"registry_sources": 12, "ml_trade_service_lines": 187255})
    mismatch = {r["field"]: r for r in result["validation"] if r["status"] == "mismatch"}
    assert "registry_sources" in mismatch, "应检出 42 接入源声明 12 ≠ 实测 10"
    assert "ml_trade_service_lines" in mismatch, "应检出 10 域行数声明 187255 ≠ 实测 232826"
    assert mismatch["registry_sources"]["actual"] == 10
    assert mismatch["ml_trade_service_lines"]["actual"] == 232826


def test_build_validation_report_is_markdown_with_summary():
    result = bat.build()
    report = result["validation_report"]
    assert report.startswith("# ")
    assert "mismatch" in report.lower() or "🔴" in report
