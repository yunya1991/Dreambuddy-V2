# 云端 G1 审计结果（2026-12-05，最终）

> 执行位置：云端 `43.160.201.117`。
> 数据源：`19-数据访问层/data/dreambuddy_core.db`。
> 结论：**CONDITIONAL_PASS**，阻塞门禁为空。

## 记分卡

| 门禁 | 状态 | 证据 |
|---|---|---|
| G1-U1 标的池 | PASS | crypto members=22，G1 anchors 6 个 |
| G1-U2 逐标的 OHLCV | **PASS** | DAL，22/22 标的达标 |
| G1-U3 C1 微观结构 | **PASS** | 5/5 表有数据，总行数 11,168 |
| G1-U4 市场级八维因子 | **PASS** | 36 因子中 34 可训练；无观测 `stablecoin_total` |
| G1-U5 PIT | **PASS** | DAL 5/5 表 `published_at/available_at/revision_id` 全覆盖 |
| G1-U6 donor/补维拒绝 | PARTIAL | 策略已定，逐标的补维统计与消融未做（非阻塞） |
| G1-U7 唯一计权台账 | **PASS** | 6 组件唯一 owner；13 个唯一计权字段；禁止二次乘权已登记 |
| G1-U8 未来扰动 | PASS | 3 个切点 PASS，负控可检出 |
| G1-U9 只读基线 | PASS | 仅读 |

## 本轮关闭动作

1. **U5**：`migrate_mm_derivatives_pit.py` 为 5 张 `mm_*` 表增加并回填 `published_at/available_at/revision_id`，`pit_null_rows=0`。
   - 滞后口径：funding/liquidation=0s；oi/long_short/taker=86400s（日线桶收盘后可用）。
   - 写前小口径备份：`backups/mm_derivatives_pre_pit_20261205_162803.sql.gz`。
   - `backfill_okx_history.py` 已同步改为直接写这三列。
2. **U7**：新增 [WEIGHT-LEDGER-v0.1.md](../../docs/WEIGHT-LEDGER-v0.1.md) 与 [weight_ledger.json](../../docs/weight_ledger.json)，登记 F/R/HJB/N5/ESS/d_star 唯一 owner 与禁止二次乘权规则。
3. **U4**：本地 `coverage_report.json` 已同步云端，34/36 因子可训练。

## 仍需注意

- `revision_id` 是由 `(symbol,timestamp,payload)` 派生的哈希，**不是上游真实修订号**；`mm_*` 尚无 `mm_metric_vintages` 级 vintage。
- `mm_liquidation` 来自 OKX 最近强平窗口，历史覆盖有限。
- `stablecoin_total` 本地快照无观测，C7 仅 2/3 因子可用。
- U6 的逐标的 donor 统计与消融仍是 Phase 1 后续工作。

## 22 标的回填量

| 表 | 行数 |
|---|---:|
| `mm_funding_rate` | 2,200 |
| `mm_open_interest` | 2,200 |
| `mm_long_short_ratio` | 3,960 |
| `mm_taker_volume` | 1,584 |
| `mm_liquidation` | 1,224 |
| `mm_metrics`（source=okx） | 113,524 |
