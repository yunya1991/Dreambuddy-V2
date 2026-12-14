"""UTXOAgeDistributionCollector — UTXO 年龄分布采集器。

数据源:
  - blockchain.info UTXO count (https://api.blockchain.info/charts/utxo-count)
  - 本地 DB panewslab.cycle_signals.bottom_profit-supply_value（盈利供应占比）

由于免费 API 不直接提供 UTXO 年龄分桶（CryptoQuant 需 key），
采用 profit-supply 派生法:
  - profit-supply 越高 → 短期持有者(盈利)占比越高
  - profit-supply 越低 → 长期 hodler 占比越高

产出: short_term / mid_term / long_term holder supply 百分比 + hodl_waves_1y_plus

FAIL-OPEN 铁律: API 异常 → 返回空列表不阻塞。
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

logger = logging.getLogger(__name__)


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


class UTXOAgeDistributionCollector(BaseCollector):
    """UTXO 年龄分布采集器（blockchain.info + profit-supply 派生）。"""

    source = "blockchain_info"
    category = "chain"

    def is_available(self) -> bool:
        return True

    def fetch(self, params: dict) -> list[DataRecord]:
        """采集 UTXO 年龄分布。

        Args:
            params: {} （无参数，固定 BTC）

        Returns:
            list[DataRecord] — 含 utxo_count + 三档持有占比 + hodl_waves。
        """
        try:
            utxo_count = self._fetch_utxo_count()
            profit_supply_pct = self._fetch_profit_supply()
            return self._build_records(utxo_count, profit_supply_pct)
        except Exception as e:
            logger.debug("UTXOAgeDistributionCollector FAIL-OPEN: %s", e)
            return []

    @staticmethod
    def _fetch_utxo_count() -> int:
        r = requests.get(
            "https://api.blockchain.info/charts/utxo-count",
            params={"format": "json", "timespan": "1days"},
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()
        vals = data.get("values", [])
        return int(vals[-1]["y"]) if vals else 0

    @staticmethod
    def _fetch_profit_supply() -> float | None:
        """读取最新合法盈利供给；缺失、异常或越界时返回 None，绝不伪造 50。"""
        try:
            from data_center.storage.sink_postgres import get_sink

            sink = get_sink()
            for rec in sink.query_records(source="panewslab", limit=50):
                if rec.sub_category != "cycle_signals":
                    continue
                value = rec.metrics.get("bottom_profit-supply_value")
                try:
                    parsed = float(value)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(parsed) and 0.0 <= parsed <= 100.0:
                    return parsed
        except Exception:
            pass
        return None

    def _build_records(self, utxo_count: int, profit_supply_pct: float | None) -> list[DataRecord]:
        try:
            profit_supply_pct = float(profit_supply_pct)
        except (TypeError, ValueError):
            return []
        if not math.isfinite(profit_supply_pct) or not 0.0 <= profit_supply_pct <= 100.0:
            logger.warning("UTXO profit supply missing/invalid; skip synthetic age buckets")
            return []

        # 仅在真实盈利供给存在时生成明确标注的粗粒度代理，不冒充独立年龄观测。
        short_term = round(_clamp(profit_supply_pct * 0.55, 10, 70), 1)
        long_term = round(_clamp(100 - short_term - 25, 15, 70), 1)
        mid_term = round(100 - short_term - long_term, 1)

        rec = DataRecord(
            source=self.source,
            category=self.category,
            sub_category="utxo_age_distribution",
            timestamp=datetime.now(timezone.utc).astimezone().isoformat(),
            metrics={
                "utxo_count": utxo_count,
                "profit_supply_pct": round(profit_supply_pct, 2),
                "short_term_holder_supply_pct": short_term,
                "mid_term_holder_supply_pct": mid_term,
                "long_term_holder_supply_pct": long_term,
                "hodl_waves_1y_plus_pct": long_term,
            },
            events=[],
            timeseries=[],
            raw={
                "source": "blockchain.info + panewslab",
                "derived": True,
                "derivation": {
                    "short_term_holder_supply_pct": "clamp(profit_supply_pct * 0.55, 10, 70), rounded to 0.1",
                    "mid_term_holder_supply_pct": "residual after fixed 25% mid-term assumption",
                    "long_term_holder_supply_pct": "clamp(100 - short_term - 25, 15, 70)",
                    "hodl_waves_1y_plus_pct": "same as long_term_holder_supply_pct",
                    "not_independent": True,
                    "notice": "All age buckets are coarse formula-derived proxies from profit supply, not observed holder-age cohorts.",
                },
                "profit_supply_pct": profit_supply_pct,
            },
        )
        validate_record(rec)
        return [rec]
