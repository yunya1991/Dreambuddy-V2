# -*- coding: utf-8 -*-
"""ctVal 登记表契约：`ctVal != 1` 的标的必须登记，否则名义与 40 配额按 10~100 倍虚高。"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

_22_DIR = Path(__file__).resolve().parents[1]
if str(_22_DIR) not in sys.path:
    sys.path.insert(0, str(_22_DIR))  # noqa: guard-sys-path — 22 域非包化，测试需直插模块目录

import position_ledger as pl  # noqa: E402

CONFIG = _22_DIR / "config" / "instrument_ct_val.json"


def test_config_schema_and_verified_values():
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert data["schema"] == "instrument_ct_val/v1"
    syms = data["symbols"]
    # 2026-12-12 用 OKX /api/v5/public/instruments 实测确认
    assert syms["ETH-USDT-SWAP"] == 0.1
    assert syms["BTC-USDT-SWAP"] == 0.01
    assert syms["BNB-USDT-SWAP"] == 0.01
    assert syms["XAU-USDT-SWAP"] == 0.001
    assert all(float(v) > 0 for v in syms.values())


def test_ledger_ct_val_reads_config_case_insensitive():
    assert pl.ct_val("ETH-USDT-SWAP") == 0.1
    assert pl.ct_val("eth-usdt-swap") == 0.1
    assert pl.ct_val("MU-USDT-SWAP") == 1.0


def test_eth_notional_is_not_10x_inflated():
    """回归：旧实现缺 ETH 登记，1.53 张 × 1468.3 得 2246U（真实 224.6U）。"""
    notional = pl.notional_usdt("ETH-USDT-SWAP", 1.53, 1468.3)
    assert 224.0 < notional < 225.0


def test_unknown_symbol_warns_once(caplog):
    pl._CT_VAL_WARNED.discard("ZZZ-USDT-SWAP")
    with caplog.at_level(logging.WARNING, logger="position_ledger"):
        assert pl.ct_val("ZZZ-USDT-SWAP") == 1.0
        assert pl.ct_val("ZZZ-USDT-SWAP") == 1.0
    hits = [r for r in caplog.records if "ZZZ-USDT-SWAP" in r.getMessage()]
    assert len(hits) == 1


def test_stock_contract_no_warning(caplog):
    """股票/指数类合约 ctVal 恒为 1，缺登记不告警（避免重启刷屏）。"""
    with caplog.at_level(logging.WARNING, logger="position_ledger"):
        assert pl.ct_val("MU-USDT-SWAP") == 1.0
    assert not [r for r in caplog.records if "MU-USDT-SWAP" in r.getMessage()]
