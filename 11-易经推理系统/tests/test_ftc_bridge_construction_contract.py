"""FR-8：11 旧入口不得再向 FTCEvolutionBridge 传不存在的构造参数。"""

from __future__ import annotations

import ast
from pathlib import Path


def test_polling_trader_ftc_bridge_uses_public_constructor():
    path = Path(__file__).resolve().parents[1] / "scripts" / "memory_l4" / "polling_trader.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "FTCEvolutionBridge"
    ]

    assert len(calls) == 1
    keywords = {keyword.arg for keyword in calls[0].keywords}
    assert "orchestrator" in keywords
    assert "ftc_orchestrator" not in keywords
    assert "path_library" not in keywords

    settlements = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "on_trade_settlement"
    ]
    assert len(settlements) == 1
    settlement_keywords = {keyword.arg for keyword in settlements[0].keywords}
    assert "event_key" in settlement_keywords
