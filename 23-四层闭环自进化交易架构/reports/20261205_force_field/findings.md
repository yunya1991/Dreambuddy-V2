# WP2.1 力场与阻力只读计算

- 标的：22；polarity 为诊断先验，未经 WP2.4 验证。
- quality 仅在 effective_quality 计权一次；R 拆为 reverse/instability/conflict/data_uncertainty。
- donor 禁用；C3 仅 leader_public；C6 unavailable。

| 标的 | net_force | direction | R_total | R_data |
|---|---:|---|---:|---:|
| BTC | +0.5981 | long | 3.6643 | 0.2000 |
| ETH | -0.2866 | short | 3.5043 | 0.2000 |
| SOL | -0.6725 | short | 3.3221 | 0.2000 |
| AVAX | -1.9115 | short | 4.0365 | 0.2000 |
| LINK | -1.0509 | short | 3.2844 | 0.2000 |
| ADA | +1.7110 | long | 4.0082 | 0.2000 |
| DOGE | +0.2094 | long | 3.6410 | 0.2000 |
| PEPE | +0.5802 | long | 1.6737 | 0.2000 |
| WIF | +1.4821 | long | 3.9313 | 0.2000 |
| BNB | -0.7590 | short | 3.2980 | 0.2000 |
| XRP | -0.3309 | short | 3.4056 | 0.2000 |
| SUI | +1.6696 | long | 4.2128 | 0.2000 |
| APT | -0.1906 | short | 3.4780 | 0.2000 |
| DOT | +0.1659 | long | 3.7520 | 0.2000 |
| ATOM | -0.0505 | wait | 3.5287 | 0.2000 |
| LTC | -1.5188 | short | 3.5477 | 0.2000 |
| ARB | -0.8373 | short | 3.3052 | 0.2000 |
| OP | -1.7625 | short | 3.8444 | 0.2000 |
| UNI | -1.5564 | short | 3.8129 | 0.2000 |
| AAVE | +1.4186 | long | 3.9811 | 0.2000 |
| NEAR | +0.5698 | long | 3.7395 | 0.2000 |
| HYPE | +0.6023 | long | 3.7763 | 0.2000 |

## 已知问题（WP2.2 前必须处理）

1. **时间戳对齐**：全局维度当前按精确 ts 对齐，最新截面仅 C1/C2/C3/C4/C8 命中，C7/news 因时间戳不一致而缺位。需改为 as-of 连接（取 ≤t 的最近观测）+ 时效衰减。
2. **量纲未统一**：R_total≈3.3–4.0 而 net_force≈0.2–1.9，conflict/instability 与 force 不同尺度，**禁止直接送入 HJB**；需归一化与非饱和诊断。
3. polarity 是诊断先验，方向分布（10 long / 11 short / 1 wait）不构成任何交易建议。

只读诊断，未写库、未改生产、未训练。