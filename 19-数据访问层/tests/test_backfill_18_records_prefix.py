# -*- coding: utf-8 -*-
"""18 records → 19 mm_metrics 的多序列指标命名与文本排除测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


backfill = _load("backfill_18_records")


def test_ppi_component_metric_names_are_series_prefixed():
    assert (
        backfill._metric_name("ppi_component", {"key": "WPSFD4"}, "index_level")
        == "WPSFD4.index_level"
    )


def test_china_tsf_metric_names_distinguish_flow_and_stock():
    assert (
        backfill._metric_name("china_tsf", {"key": "actual_flow"}, "value") == "actual_flow.value"
    )
    assert (
        backfill._metric_name("china_tsf", {"key": "actual_stock"}, "growth_yoy_pct")
        == "actual_stock.growth_yoy_pct"
    )


def test_single_series_sub_category_keeps_metric_name():
    assert backfill._metric_name("nfp_vintage", {"key": "PAYEMS"}, "actual") == "actual"


def test_fed_text_is_excluded_from_numeric_metrics():
    assert backfill._is_text_sub_category("fed_text") is True
    assert backfill._is_text_sub_category("ppi_component") is False
