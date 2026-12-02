# -*- coding: utf-8 -*-
"""43 逐币发布证据接线（E4）。

把 E1/E2/E3 采集器与 `EvidenceProvider` 接入逐币发布：
- 道/天/地：`MacroEvidenceCollector` 逐币采集（18 价格/宏观 + 11 洗盘）
- 将/法：`SystemEvidenceCollector` / `StrategyEvidenceCollector` 按资产类采集一次，
  经 `EvidenceProvider` 显式复制到每个币的 `system_state`
- 逐币 MA200 保留 `PerTokenDataBuilder` 本地计算（SPEC §17.4 决策）

发布走 `signal_publisher.publish_per_token(datas=..., system_states=...)`，
沿用既有闸门（default_ratio ≤0.40、shadow、JSONL）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from strategic_extension.evidence_provider import EvidenceProvider
from strategic_extension.macro_collector import MacroEvidenceCollector
from strategic_extension.per_token_data import PerTokenDataBuilder
from strategic_extension.strategy_collector import StrategyEvidenceCollector
from strategic_extension.system_collector import SystemEvidenceCollector


class IntegratedPerTokenBuilder:
    """逐币数据 + 证据装配（类级证据缓存，一次采集多币复制）。"""

    def __init__(
        self,
        data_builder: Optional[Any] = None,
        macro_collector: Optional[Any] = None,
        system_collector: Optional[Any] = None,
        strategy_collector: Optional[Any] = None,
        provider: Optional[Any] = None,
        now: Optional[datetime] = None,
    ) -> None:
        self.now = now or datetime.now(timezone.utc)
        self.data_builder = data_builder or PerTokenDataBuilder(now=self.now)
        self.macro_collector = macro_collector or MacroEvidenceCollector(now=self.now)
        self.system_collector = system_collector or SystemEvidenceCollector(now=self.now)
        self.strategy_collector = strategy_collector or StrategyEvidenceCollector(now=self.now)
        self.provider = provider or EvidenceProvider(now=self.now)
        self._class_payloads: Dict[str, Dict[str, Any]] = {}

    def build(self, symbol: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        base = self.data_builder.build(symbol)
        asset_class = base.get("asset_class") or "unknown"

        macro = self.macro_collector.collect(symbol, asset_class) or {}
        payloads = dict(macro.get("source_payloads") or {})
        payloads.update(self._get_class_payloads(asset_class))

        coin = dict(macro.get("coin_data") or {})
        base_coin = base.get("coin_data") if isinstance(base.get("coin_data"), dict) else {}
        if "ma200_distance_percentile" in base_coin:  # 本地 MA200 优先
            coin["ma200_distance_percentile"] = base_coin["ma200_distance_percentile"]

        evidence = self.provider.assemble(
            symbol,
            asset_class,
            coin_data=coin,
            source_payloads=payloads,
        )
        coin_out = evidence.get("coin_data") or {}
        data = dict(base)
        data["coin_data"] = coin_out

        inputs = dict(base.get("inputs") or {})
        has_ma200 = "ma200_distance_percentile" in coin_out
        has_regime = "regime" in coin_out
        if has_ma200:
            inputs["ma200"] = {"available": True, "source": "43-evidence"}
        if has_regime:
            inputs["washout"] = {
                "available": True,
                "source": "11-bcrm2",
                "regime": coin_out["regime"],
            }
        data["inputs"] = inputs
        if data.get("skipped_reason") and (has_ma200 or has_regime):
            data["skipped_reason"] = None
        return data, evidence.get("system_state") or {}

    def _get_class_payloads(self, asset_class: str) -> Dict[str, Any]:
        cached = self._class_payloads.get(asset_class)
        if cached is not None:
            return cached
        merged: Dict[str, Any] = {}
        for collector in (self.system_collector, self.strategy_collector):
            try:
                merged.update(collector.collect().get("source_payloads") or {})
            except Exception:  # noqa: BLE001  单类采集失败不阻断发布
                continue
        self._class_payloads[asset_class] = merged
        return merged


def publish_per_token_with_evidence(
    symbols: Optional[List[str]] = None,
    output_path: Optional[str] = None,
    skipped_output_path: Optional[str] = None,
    now: Optional[datetime] = None,
    builder: Optional[Any] = None,
    constraint: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """证据接线后的逐币发布（CLI/生产入口）。"""
    from strategic_extension.signal_publisher import publish_per_token
    from strategic_extension.token_universe import get_universe

    if symbols is None:
        symbols = get_universe().get("symbols") or []
    b = builder or IntegratedPerTokenBuilder(now=now)
    datas: List[Dict[str, Any]] = []
    states: List[Dict[str, Any]] = []
    for symbol in symbols:
        data, state = b.build(symbol)
        datas.append(data)
        states.append(state)
    return publish_per_token(
        datas=datas,
        system_states=states,
        output_path=output_path,
        skipped_output_path=skipped_output_path,
        now=now,
        constraint=constraint,
    )
