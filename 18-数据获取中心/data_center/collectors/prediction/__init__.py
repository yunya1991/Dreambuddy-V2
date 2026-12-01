"""预测市场公共数据采集器。"""

from data_center.collectors.prediction.kalshi_collector import KalshiCollector
from data_center.collectors.prediction.polymarket_collector import PolymarketCollector

__all__ = ["PolymarketCollector", "KalshiCollector"]
