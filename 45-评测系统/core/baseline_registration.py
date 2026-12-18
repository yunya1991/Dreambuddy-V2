# -*- coding: utf-8 -*-
"""baseline_registration.py — 真实基线登记的防伪与口径选择
=========================================================
为什么单独成模块：登记脚本 import 本模块即可，避免测试会话里
`scripts` 被其他域同名包劫持；同时把“占位成交不得登记”的门禁
放在可单测的纯函数里。

拒登记判据（任一命中即拒绝，宁可无基线也不登记假基线）：
- 无成交记录；
- 全部成交 `entry_price=0`（模拟/测试账本典型特征，PnL 再大也不是真实收益）；
- 收益率与绝对盈亏全为 0（零信息量，无法形成 floor）。
"""

from __future__ import annotations

from typing import Any

SPACES: dict[str, dict[str, Any]] = {
    "pnl_pct": {
        "unit": "fraction",
        "directions": {"sharpe": "gte", "max_drawdown": "lte", "total_return": "gte"},
    },
    "pnl": {
        "unit": "USDT",
        "directions": {
            "sharpe_pnl": "gte",
            "max_drawdown_usdt": "lte",
            "total_pnl": "gte",
        },
    },
}


def detect_placeholder(rows: list[dict[str, Any]]) -> None:
    """占位/模拟成交直接拒绝登记（真实成交必有非零成交价）。"""
    if not rows:
        raise ValueError("占位数据：无成交记录，禁止登记基线")
    priced = [row for row in rows if float(row.get("entry_price") or 0.0) != 0.0]
    if not priced:
        raise ValueError(
            "占位数据：全部成交 entry_price=0（模拟/测试账本特征），禁止登记为真实基线"
        )


def pick_space(value_field: str, returns: list[float], pnls: list[float]) -> str:
    """auto：优先收益率口径；收益率为空（真实账本常见）时退回绝对 PnL 口径。"""
    if value_field in SPACES:
        return value_field
    if any(value != 0 for value in returns):
        return "pnl_pct"
    if any(value != 0 for value in pnls):
        return "pnl"
    raise ValueError("真实样本 pnl_pct 与 pnl 全为 0，无法登记基线（不得伪造指标）")


__all__ = ["SPACES", "detect_placeholder", "pick_space"]
