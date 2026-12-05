# WP1.6 八维动态状态与运动学只读诊断

- snapshot_id: `state-20261205-1262d8a683c4` · as_of: 2026-12-05
- 标的：22/22 有 C1 状态；JSONL 行数 21120
- 口径：z-score 用过去 60 观测（不含当日），EMA 因果平滑；v/a/κ 由平滑值差分。
- 仅 C1 有逐标序列；其余维度 availability=0 并注明原因，C3/C6 禁止 donor 代填。
- 只读，未写生产库；产物供图表/回放按同一 snapshot_id 消费。

| 标的 | 日线天数 | C1 天数 | 组件 | 覆盖率 | 质量 |
|---|---:|---:|---|---:|---:|
| BTC | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| ETH | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| SOL | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| AVAX | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| LINK | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| ADA | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| DOGE | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| PEPE | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| WIF | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| BNB | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| XRP | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| SUI | 300 | 160 | funding,long_short,oi,taker | 0.5333 | 0.5079 |
| APT | 300 | 160 | funding,long_short,oi,taker | 0.5333 | 0.5079 |
| DOT | 300 | 160 | funding,long_short,oi,taker | 0.5333 | 0.5079 |
| ATOM | 300 | 160 | funding,long_short,oi,taker | 0.5333 | 0.5079 |
| LTC | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| ARB | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| OP | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| UNI | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| AAVE | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| NEAR | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| HYPE | 397 | 160 | funding,long_short,oi,taker | 0.403 | 0.3838 |