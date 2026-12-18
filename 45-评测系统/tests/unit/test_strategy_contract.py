# -*- coding: utf-8 -*-
"""SES 跨项目策略契约：部署必须显式提交独立门禁 eval_id。"""

from __future__ import annotations

from core.strategy_contract import StrategyContract


class CompleteStrategy:
    def diagnose_data(self) -> dict:
        return {"data_hash": "hash", "trades": 100}

    def get_config(self) -> dict:
        return {"baseline_run_id": "RUN-BASE"}

    def backtest(self, config: dict) -> dict:
        return {"run_id": "RUN-CANDIDATE", "metrics": {}}

    def deploy(self, config: dict, *, eval_id: str) -> dict:
        return {"eval_id": eval_id}

    def observe(self) -> dict:
        return {"slippage": 0.0}


class IncompleteStrategy:
    def backtest(self, config: dict) -> dict:
        return {}


def test_strategy_contract_requires_full_lifecycle_surface() -> None:
    assert isinstance(CompleteStrategy(), StrategyContract)
    assert not isinstance(IncompleteStrategy(), StrategyContract)
