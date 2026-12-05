# WP2.3 主矛盾细化 + 情景路径分布

- pc 规则：dominance≥0.65 为 consensus；双方均≥0.15 且 dominance<0.65 为 conflict；总力<0.3 为 balanced。
- pc 分布（BTC/ETH/SOL 全样本）：{'consensus': 242, 'conflict': 105, 'balanced': 13}
- 情景：persistence/reversal/balance/macro_shock/liquidity/divergence，概率由打分 softmax 得到。
- 路径为分位数分布（q05/q25/q50/q75/q95），未压成均值；校准留待 WP2.4。

| 标的 | pc | dominance | 14d q05 | 14d q50 | 14d q95 |
|---|---|---:|---:|---:|---:|
| BTC | conflict | 0.5605 | -0.2128 | -0.0159 | +0.1455 |
| ETH | conflict | 0.5353 | -0.2337 | -0.0152 | +0.2009 |
| SOL | conflict | 0.5915 | -0.2703 | -0.0184 | +0.2213 |

只读诊断，未写库、未改生产、未训练；donor 禁用。