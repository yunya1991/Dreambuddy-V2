# -*- coding: utf-8 -*-
"""前瞻研究报告必须保留完整假设、风险与边界。"""

from force_vector.forward_valuation.calculator import calculate_forecast
from force_vector.forward_valuation.report import render_markdown
from test_forward_valuation_calculator import _payload


def test_markdown_contains_audit_trail_and_no_trade_action():
    result = calculate_forecast(_payload())
    markdown = render_markdown(result)

    assert "# XMP_HYPOTHETICAL 前瞻情景估值" in markdown
    assert "2026-12-18" in markdown and "2027-12-31" in markdown
    assert "assumption-001" in markdown
    assert "recomputed" in markdown and "subjective" in markdown
    assert "概率状态" in markdown and "uncalibrated" in markdown
    assert "非 Sharpe" in markdown and "非 ES" in markdown
    assert "不是统计置信区间" in markdown
    assert "证伪" in markdown and "复核" in markdown
    assert "买入" not in markdown and "卖出" not in markdown
    assert "目标价承诺" in markdown


def test_markdown_shows_missing_values_as_unavailable_not_zero():
    payload = _payload()
    payload["scenarios"][0]["probability"] = None
    result = calculate_forecast(payload)
    markdown = render_markdown(result)

    assert "不可用" in markdown
    assert "预期价格回报" in markdown
