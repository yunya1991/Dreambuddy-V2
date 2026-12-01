"""P3 洗盘资产池：多资产类别覆盖与去重测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "p3_washout_integration.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("p3_washout_integration", _MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_universe_spans_multiple_asset_classes():
    module = _load_module()
    universe = {item["sym"]: item["asset_class"] for item in module.asset_universe()}

    assert universe["BTC/USDT"] == "crypto"
    assert universe["XAU/USDT"] == "precious_metal"
    assert universe["CL/USDT"] == "energy"
    assert universe["US500/USDT"] == "us_index"
    assert universe["NVDA/USDT"] == "us_stock"
    # TLT 在 us_etf 成员里，但 G1 归属 rates_credit 优先
    assert universe["TLT/USDT"] == "rates_credit"
    assert len(set(universe.values())) >= 6


def test_universe_skips_non_okx_classes():
    module = _load_module()
    syms = {item["sym"] for item in module.asset_universe()}
    assert "DXY/USDT" not in syms  # fx 仅宏观序列
    assert "CSI300/USDT" not in syms  # A 股走 cash session，无 OKX 永续


def test_universe_symbols_unique_and_usdt_quoted():
    module = _load_module()
    syms = [item["sym"] for item in module.asset_universe()]
    assert len(syms) == len(set(syms))
    assert all(sym.endswith("/USDT") for sym in syms)
