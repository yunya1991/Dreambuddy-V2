"""渲染功能测试：data.js 输出、占位符替换、校验报告。"""

import json
import os
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, SCRIPTS_DIR)

import build_arch_tracker as bat  # noqa: E402


def test_render_data_js_starts_with_window_assignment_and_is_parseable():
    """data.js 必须以 window.__ARCH_DATA__ = 开头，且 JSON 体可解析。"""
    metrics = {"capability_count": 94, "memory_total": 317785}
    validation = [
        {"field": "capability_count", "claimed": 94, "actual": 94, "status": "ok", "message": ""}
    ]
    modules = [{"id": "49", "name": "契约"}]
    out = bat.render_data_js(metrics, validation, modules)
    assert out.strip().startswith("window.__ARCH_DATA__ = ")
    # 提取 JSON 体（去掉前缀和末尾分号）
    body = out.strip()
    body = body[len("window.__ARCH_DATA__ = ") :].rstrip(";").strip()
    parsed = json.loads(body)
    assert parsed["metrics"]["capability_count"] == 94
    assert parsed["modules"][0]["id"] == "49"
    assert parsed["validation"][0]["status"] == "ok"


def test_render_data_js_replaces_metric_placeholders_in_modules():
    """模块字段里的 {{metric.xxx}} 占位符必须被实测值替换。"""
    metrics = {"ml_trade_service_lines": 232826, "capability_count": 94}
    modules = [
        {
            "id": "10",
            "drift": "{{metric.ml_trade_service_lines}} 行单体未拆完",
            "audit": "能力 {{metric.capability_count}} 条",
        }
    ]
    out = bat.render_data_js(metrics, [], modules)
    body = out.strip()[len("window.__ARCH_DATA__ = ") :].rstrip(";").strip()
    parsed = json.loads(body)
    assert "232826 行单体未拆完" in parsed["modules"][0]["drift"]
    assert "能力 94 条" in parsed["modules"][0]["audit"]


def test_render_validation_report_marks_mismatch():
    """校验报告里 mismatch 项必须有醒目标记（🔴 或 mismatch），ok 项不标红。"""
    validation = [
        {
            "field": "registry_sources",
            "claimed": 12,
            "actual": 10,
            "status": "mismatch",
            "message": "声明 12 ≠ 实测 10",
        },
        {"field": "capability_count", "claimed": 94, "actual": 94, "status": "ok", "message": ""},
    ]
    report = bat.render_validation_report(validation)
    assert "registry_sources" in report
    assert ("🔴" in report) or ("mismatch" in report.lower())
    # ok 项不应带 mismatch 标记
    ok_line = [line for line in report.splitlines() if "capability_count" in line][0]
    assert "mismatch" not in ok_line.lower() and "🔴" not in ok_line


def test_replace_placeholders_supports_nested_path():
    """占位符支持点路径嵌套：{{metric.wiki_pages_by_dir.sources}} → 8。"""
    metrics = {"wiki_pages_by_dir": {"sources": 8, "entities": 1}}
    out = bat._replace_placeholders("sources {{metric.wiki_pages_by_dir.sources}}", metrics)
    assert out == "sources 8"


def test_replace_placeholders_replaces_dict_keys():
    """dict 的 key 也应被占位符替换（如「接入源（12）」→「接入源（10）」）。"""
    metrics = {"registry_sources": 10}
    out = bat._replace_placeholders({"接入源（{{metric.registry_sources}}）": "list"}, metrics)
    assert "接入源（10）" in out
    assert "接入源（{{metric.registry_sources}}）" not in out


def test_replace_placeholders_leaves_unknown_placeholder_intact():
    """未命中的占位符保留原样（不变成空字符串）。"""
    out = bat._replace_placeholders("a {{metric.nonexistent}} b", {"x": 1})
    assert out == "a {{metric.nonexistent}} b"


def test_validate_summary_counts():
    """辅助函数应返回 mismatch/ok 计数。"""
    validation = [
        {"status": "mismatch"},
        {"status": "ok"},
        {"status": "mismatch"},
    ]
    s = bat.validation_summary(validation)
    assert s["mismatch"] == 2
    assert s["ok"] == 1
    assert s["total"] == 3


def test_stamp_index_html_adds_version_query_when_absent():
    """index.html 中 data.js 无 ?v= 时， stamp 应追加 ?v=<version>。"""
    html = '<script src="data.js"></script>\n<script src="assets/interactions.js"></script>'
    out = bat.stamp_index_html(html, "abc12345")
    assert 'src="data.js?v=abc12345"' in out
    # 其他 script 不受影响
    assert 'src="assets/interactions.js"' in out


def test_stamp_index_html_updates_existing_version_query():
    """已有 ?v=old 时应替换为新 version，不残留旧值。"""
    html = '<script src="data.js?v=oldhash"></script>'
    out = bat.stamp_index_html(html, "abc12345")
    assert "data.js?v=abc12345" in out
    assert "oldhash" not in out


def test_stamp_index_html_is_idempotent_for_same_version():
    """相同 version 重复 stamp 结果不变（避免无意义 diff）。"""
    html = '<script src="data.js?v=abc12345"></script>'
    assert bat.stamp_index_html(html, "abc12345") == html


def test_stamp_index_html_unchanged_when_no_data_js_tag():
    """没有 data.js 引用时原文返回。"""
    html = '<script src="assets/charts.js"></script>'
    assert bat.stamp_index_html(html, "abc12345") == html


def test_stable_version_excludes_generated_at():
    """仅 generated_at 不同时版本号不变——避免每次重跑都产生无意义 diff/缓存失效。"""
    m_a = {"capability_count": 94, "generated_at": "2026-11-29T10:00:00+00:00"}
    m_b = {"capability_count": 94, "generated_at": "2026-11-29T11:00:00+00:00"}
    assert bat._stable_version(m_a, [], []) == bat._stable_version(m_b, [], [])


def test_stable_version_changes_when_metric_changes():
    """真实指标变化时版本号必须变化（触发破缓存）。"""
    assert bat._stable_version({"capability_count": 94}, [], []) != bat._stable_version(
        {"capability_count": 95}, [], []
    )
