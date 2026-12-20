"""阶段 1 步1：23 域金额翻倍灰度探针（只算不下单）。

用法（须在 23 域目录执行，包路径才可解析）：
    cd 23-四层闭环自进化交易架构
    PYTHONPATH=. python3 diagnostics/stage1_sizing_probe.py

输出各场景的 notional / 保证金 / SL-TP，用于确认：
1. 预算 4000、地板 400、按类上限 1500/1000/500 生效；
2. probe 档低于地板时被拦（不会静默缩量成单）；
3. 探索币 300U×3 保证金上限仍优先于按类上限生效。
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock

# env 必须在导入 entry_loop 前设置（模块导入期读取）
os.environ["EVOLUTION_BUDGET_PER_COIN"] = "4000"
os.environ["EVOLUTION_MIN_NOTIONAL"] = "400"
os.environ["EVOLUTION_MIN_NOTIONAL_PROBE"] = "400"
os.environ["EVOLUTION_MAX_NOTIONAL_CRYPTO_USDT"] = "1500"
os.environ["EVOLUTION_MAX_NOTIONAL_US_STOCK"] = "1000"
os.environ["EVOLUTION_MAX_NOTIONAL_PRECIOUS_METAL"] = "500"

from dreambuddy_evolution.execution.decision_signal import compute_sl_tp_pct  # noqa: E402
from dreambuddy_evolution.execution.entry_loop import EvolutionEntryLoop  # noqa: E402


def _loop(asset_class: str, equity: float = 2000.0) -> EvolutionEntryLoop:
    return EvolutionEntryLoop(
        gateway=MagicMock(),
        log_fn=lambda msg, level="INFO": None,
        authority_fn=lambda tag: True,
        has_position_fn=lambda sym: False,
        cooldown_fn=lambda sym, direction: False,
        subpool_fn=lambda: {},
        equity_fn=lambda: equity,
        track_mult_fn=lambda kline: 1.0,
        asset_class_fn=lambda sym: asset_class,
        used_notional_fn=lambda: {},
        min_sz_fn=lambda inst_id: 0.0,
        price_fn=lambda inst_id: 100.0,
    )


def _ctx(symbol: str, scale_class: str, tier: str, u_open: float) -> dict:
    return {
        "symbol": symbol,
        "inst_id": f"{symbol}-USDT-SWAP",
        "tier": tier,
        "direction": "long",
        "u_open": u_open,
        "layered_pos_mult": 1.0,
        "kline": {"scale_class": scale_class, "close": [100.0] * 20},
        "signal": {"px": 100.0},
        "chain_id": "",
        "trace_id": "",
    }


CASES = [
    ("BTC", "crypto_usdt", "Classical", "standard", 1.0),
    ("BTC", "crypto_usdt", "Classical", "standard", 0.5),
    ("BTC", "crypto_usdt", "Classical", "probe", 0.05),
    ("CVX", "crypto_usdt", "Quantum", "standard", 1.0),
    ("AAPL", "us_stock", "Classical", "standard", 1.0),
    ("GLD", "precious_metal", "Classical", "standard", 1.0),
]

print(
    f"{'symbol':<6}{'class':<16}{'tier':<10}{'u_open':<8}{'status':<10}{'notional':<10}{'lev3_margin':<13}{'lev7_margin':<13}"
)
for symbol, asset_class, scale, tier, u_open in CASES:
    report = _loop(asset_class)._size(_ctx(symbol, scale, tier, u_open))
    notional = float(report.get("notional_usdt") or 0.0)
    status = report.get("status", "?")
    print(
        f"{symbol:<6}{asset_class:<16}{tier:<10}{u_open:<8}{status:<10}"
        f"{notional:<10.0f}{notional / 3:<13.1f}{notional / 7:<13.1f}"
    )
    if status != "sized":
        print(f"       gate={report.get('gate')} reason={report.get('reason')}")

print("\nSL/TP（ATR 1%，当前倍数 vs 阶段1 目标倍数 4.5/5.0/5.5）：")
for tier in ("probe", "standard", "trend"):
    sl, tp = compute_sl_tp_pct(tier, 0.01)
    print(f"  {tier:<9} 当前 sl={sl:.3f} tp={tp:.3f}")
calc = {"probe": 4.5, "standard": 5.0, "trend": 5.5}
for tier, mult in calc.items():
    print(f"  {tier:<9} 目标 sl≈{max(0.05, mult * 0.01):.3f}（地板 5%）")
