# WP2.1/2.2 力场、阻力与 pre_path_pc（v2：as-of 对齐 + 量纲归一）

- 全局维度 as-of 连接 + 时效半衰 14 天，age>60 天丢弃。
- R = reverse + |instability_z| + conflict + data_uncertainty（instability 已 z 化，同尺度，无饱和截断）。
- pre_path_pc 只用维度力，不消费路径；consensus/conflict 两态。
- polarity 为诊断先验；donor 禁用；只读不写库。

| 标的 | net_force | direction | R_total | pc_regime | pc 主矛盾 |
|---|---:|---|---:|---|---|
| BTC | +0.4593 | long | 3.7948 | conflict | C1↔C7 |
| ETH | -0.4254 | short | 3.5812 | conflict | C2↔C7 |
| SOL | -0.8113 | short | 3.5140 | conflict | C2↔C7 |
| AVAX | -2.0503 | short | 4.1627 | conflict | C2↔C7 |
| LINK | -1.1897 | short | 3.4700 | conflict | C2↔C7 |
| ADA | +1.5722 | long | 4.1298 | conflict | C1↔C7 |
| DOGE | +0.0706 | wait | 3.6928 | conflict | C1↔C7 |
| PEPE | +0.7205 | long | 1.6019 | conflict | C2↔C7 |
| WIF | +1.3433 | long | 4.2248 | conflict | C1↔C7 |
| BNB | -0.8978 | short | 3.5018 | conflict | C2↔C7 |
| XRP | -0.4698 | short | 3.5724 | conflict | C2↔C7 |
| SUI | +1.5308 | long | 4.1165 | conflict | C1↔C7 |
| APT | -0.3294 | short | 3.6008 | conflict | C1↔C7 |
| DOT | +0.0271 | wait | 3.6821 | conflict | C1↔C7 |
| ATOM | -0.1893 | short | 3.6313 | conflict | C1↔C7 |
| LTC | -1.6576 | short | 3.7529 | conflict | C2↔C7 |
| ARB | -0.9761 | short | 3.4919 | conflict | C2↔C7 |
| OP | -1.9013 | short | 4.0038 | conflict | C2↔C7 |
| UNI | -1.6952 | short | 3.7908 | conflict | C2↔C7 |
| AAVE | +1.2798 | long | 4.0373 | conflict | C1↔C7 |
| NEAR | +0.4310 | long | 3.7871 | conflict | C1↔C7 |
| HYPE | +0.4635 | long | 3.9875 | conflict | C1↔C7 |

## v2 验证与残留限制

- 最新截面维度从 5 个恢复到 **6 个（C1/C2/C3/C4/C7/C8）**，as-of 修复生效；C4 年龄 9.17 天，C7/C8 <0.1 天。
- news 的 polarity=0，**只计入不稳定性、不产生方向力**，不出现在方向维度列表属设计而非缺失。
- **限制**：22/22 全判为 conflict，“存在正负力即冲突”过于平凡；WP2.3 需引入强度阈值与 dominance ratio。
- R_total 大于 net_force 属预期（含 oppose 与 data 项），进 HJB 前仍需权重标定。

只读诊断，未写库、未改生产、未训练。