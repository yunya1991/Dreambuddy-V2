# -*- coding: utf-8 -*-
"""SES 能力输出层的跨项目策略契约。

适配器可以结构性实现本协议，无需 import 策略项目内部模块。候选指标沿用
``BaselineFloorRegistry`` 的 candidate schema；本模块只定义边界，不重复裁决。
"""

from __future__ import annotations

from typing import Any, Mapping, Protocol, TypedDict, runtime_checkable


class MetricEvidence(TypedDict):
    """单项回测指标及其统计证据。"""

    value: float
    ci_lower: float
    ci_upper: float
    n: int


class CandidateEvidence(TypedDict):
    """45 GR-F3 value-gate 的标准候选输入。"""

    run_id: str
    metrics: dict[str, MetricEvidence]


@runtime_checkable
class StrategyContract(Protocol):
    """外部交易策略接入 SES 七步闭环的最小生命周期接口。"""

    def diagnose_data(self) -> Mapping[str, Any]:
        """返回数据哈希、窗口、样本、成本与策略诊断，不修改策略状态。"""
        ...

    def get_config(self) -> Mapping[str, Any]:
        """返回当前基线配置快照与 baseline_run_id。"""
        ...

    def backtest(self, config: Mapping[str, Any]) -> CandidateEvidence:
        """在同数据、同窗口、同成本下运行候选并返回统计证据。"""
        ...

    def deploy(self, config: Mapping[str, Any], *, eval_id: str) -> Mapping[str, Any]:
        """凭独立 SES PASS eval_id 申请部署；非 PASS 不得进入本步骤。"""
        ...

    def observe(self) -> Mapping[str, Any]:
        """只读回收影子/实盘冷数据，供反思与下一轮诊断。"""
        ...
