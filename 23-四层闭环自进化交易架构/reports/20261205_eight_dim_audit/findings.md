# 八维真实覆盖只读审计（WP1.1 / WP1.2，部分 WP1.3）

- as_of: `2026-12-05`
- 数据源: `/Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/23-四层闭环自进化交易架构/data/factor_panel_v1.db`
- snapshot: `db_sha256_16=5a3250ba0377144a`，code_HEAD=`883c8c686784`
- 口径: market_proxy (mm_metrics 无 symbol 列，逐标的覆盖未验证)
- 只读: 是；禁止写库/训练/部署/替换 ckpt/promote

## 汇总

- 维度 8，因子 36
- 可用于训练（非零观测 ≥ 50）: 34
- 无任何观测: 1
- 零占位风险因子: 1
- DB 异常时间戳: 负 3140 / 未来 9

## 维度覆盖

| 维度 | 因子数 | 有观测 | 可训练 | 最差覆盖 |
|---|---:|---:|---:|---|
| C1 | 7 | 7 | 7 | etf_total_flow 0.6934 |
| C2 | 5 | 5 | 5 | fg_capital_flow 0.651 |
| C3 | 6 | 6 | 6 | profit_supply_pct 0.919 |
| C4 | 6 | 6 | 5 | days_to_fomc 0.0209 |
| C6 | 4 | 4 | 4 | mvrv 0.9332 |
| C7 | 3 | 2 | 2 | stablecoin_total 0.0 |
| C8 | 3 | 3 | 3 | us10y 0.6844 |
| news | 2 | 2 | 2 | news_count_24h 0.9069 |

## P0 发现（未关闭）

- **[PIT-TS-ANOMALY]** mm_metrics 存在负时间戳或晚于 as_of 的时间戳，当前口径会把脏时间当历史样本
  - 处理: WP1.3 先隔离异常时间戳并按 source 追溯，修复前不得用于回放结论
- **[PIT-FIELDS-MISSING]** mm_metrics 只有 timestamp，没有事件/观测/发布/入库/可用时间及 vintage/revision
  - 处理: WP1.3 需扩展或旁路登记 PIT 字段，并做未来扰动不变性测试
- **[PANEL-NO-TIMESTAMP]** exogenous_factors_36.json 是无时间列矩阵，无法单独绑定 as_of/snapshot
  - 处理: 图表与回放必须经 DB→面板重建并携带 timestamps，禁止直接消费该 JSON 充当历史状态
- **[DIM-UNAVAILABLE]** 以下因子在 as_of 前没有任何非零观测：stablecoin_total
  - 处理: 对应维度标记 unavailable/Shared 回退，禁止用 0 冒充观测
- **[ZERO-PLACEHOLDER]** 以下因子零值占比≥50%，无法区分真实零与占位零：fed_hold_prob
  - 处理: WP1.2 需数据源提供 observed 标记；在此之前不得作为有效覆盖
- **[SYMBOL-SCOPE]** mm_metrics 无 symbol 列，只有市场级口径；BTC/ETH/SOL 逐标的覆盖未被证明
  - 处理: WP1.2 需逐标的 own/peer/leader/global 台账；C3/C6 不得由市场值代填

## 结论

本审计只证明市场级面板在 as_of 前的原始观测与异常分布；不证明逐标的覆盖、PIT 版本或可交易性。
P0 收紧项未关闭前，不进入 Phase 2 力场/路径诊断，也不得据此训练或接入生产。
