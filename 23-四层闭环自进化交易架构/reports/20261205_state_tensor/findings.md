# WP1.6 八维动态状态与运动学只读诊断

- snapshot_id: `state-20261205-b67071bd1a64` · as_of: 2026-12-05
- 标的：22/22 有 C1 状态；JSONL 行数 21120
- 口径：z-score 用过去 60 观测（不含当日），EMA 因果平滑；v/a/κ 由平滑值差分。
- 全局维度已映射：['C2', 'C3', 'C4', 'C7', 'C8', 'news']（source=global/leader_public）；C6 无估值序列保持 unavailable。
- 只读，未写生产库；产物供图表/回放按同一 snapshot_id 消费。

| 标的 | 日线天数 | C1 天数 | 组件 | 覆盖率 | 质量 |
|---|---:|---:|---|---:|---:|
| BTC | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| ETH | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| SOL | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| AVAX | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| LINK | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| ADA | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| DOGE | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| PEPE | 520 | 160 | funding,long_short,oi,taker | 0.3077 | 0.293 |
| WIF | 520 | 396 | funding,long_short,oi,taker | 0.7615 | 0.7253 |
| BNB | 520 | 386 | funding,long_short,oi,taker | 0.7423 | 0.707 |
| XRP | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| SUI | 300 | 300 | funding,long_short,oi,taker | 1.0 | 0.9524 |
| APT | 300 | 300 | funding,long_short,oi,taker | 1.0 | 0.9524 |
| DOT | 300 | 300 | funding,long_short,oi,taker | 1.0 | 0.9524 |
| ATOM | 300 | 300 | funding,long_short,oi,taker | 1.0 | 0.9524 |
| LTC | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| ARB | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| OP | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| UNI | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| AAVE | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| NEAR | 520 | 393 | funding,long_short,oi,taker | 0.7558 | 0.7198 |
| HYPE | 397 | 391 | funding,long_short,oi,taker | 0.9849 | 0.938 |