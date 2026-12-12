"""面板 extras 因子清单：只进展示/健康面板，不进 36 列交叉注意力矩阵。

为什么单独成模块（不要放进 core/exogenous_data_bridge.py）：
  registry 的 torch-free 兜底路径用 AST 只解析 ``CROSS_ATTENTION_FACTOR_METRICS_P0``
  （见 registry._load_p0_via_ast），若 extras 写进 bridge，投影进程（有 torch）
  与健康端点（AST 兜底）会看到两套注册表。本模块**不 import torch**，
  两条路径读到同一份清单。

条目格式与 P0 完全一致：(sub_category, metric_name, factor_name, dimension)。
这些因子强制 usage_scope=visual_only、candidate_eligible=False。
"""

from __future__ import annotations

PANEL_EXTRA_FACTOR_METRICS: list[tuple[str, str, str, str]] = [
    # C2 情绪/叙事扩容（2026-12-12）：DVOL 长历史 + 期权 PCR + 币安榜单 6 快照因子。
    # 注意：这里的 metric_name 是面板指标名，factor_name 是语义/加工登记名（见 SPEC FR-6）。
    ("deribit_dvol", "close", "dvol_btc", "C2"),
    ("options", "opt_put_call_oi_ratio", "opt_put_call_oi_ratio", "C2"),
    ("web3_market", "web3_social_sentiment_btc", "social_sentiment_btc", "C2"),
    ("web3_market", "web3_social_sentiment_breadth", "social_sentiment_breadth", "C2"),
    ("web3_market", "web3_search_attention_med", "search_attention", "C2"),
    ("web3_market", "web3_smart_money_participation", "smart_money_participation", "C2"),
    ("web3_market", "web3_smart_buy_tx_ratio", "smart_buy_tx_ratio", "C2"),
    ("web3_market", "web3_smart_holder_pct_med", "smart_holder_pct", "C2"),
]
