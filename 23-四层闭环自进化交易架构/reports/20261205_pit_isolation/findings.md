# WP1.3 PIT 收口报告

- as_of: `2026-12-05`
- 数据源: `/Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/23-四层闭环自进化交易架构/data/factor_panel_v1.db`
- snapshot: `sha256_16=5a3250ba0377144a`
- 只读：未写生产库；扰动仅在内存副本执行

## 1. 异常时间戳隔离

- 负时间戳: **3140**
- 零时间戳: **3**
- 未来时间戳（> as_of）: **9**
- 明细: `quarantine_rows.csv`（3152 行）

按来源统计（前 10）:

| 来源 | 负时间戳 | 零时间戳 | 未来时间戳 |
|---|---:|---:|---:|
| cme | 0 | 0 | 9 |
| fred | 3140 | 3 | 0 |

## 2. PIT 旁路登记

- 已登记因子: **36**
- 现状：DB 只有 `timestamp`，`published_at/available_at/vintage/revision` 全部缺失。
- 旁路口径：`available_at_fallback = observed_at + recommended_lag_days`，置信度 low，且 `pit_grade=D_UNVERIFIED`；不得据此宣称 PIT 严格通过。

| 维度 | 因子 | 来源 | 建议滞后 | 依据 |
|---|---|---|---:|---|
| C1 | etf_total_flow | etf_flow,farside | 1d | etf_daily |
| C1 | funding_rate | okx_derivatives | 0d | crypto_or_unknown |
| C1 | long_short_ratio | binance_futures,long_short_ratio,okx | 0d | crypto_or_unknown |
| C1 | open_interest | panewslab | 0d | crypto_or_unknown |
| C1 | exchange_inflow_24h | panewslab | 0d | crypto_or_unknown |
| C1 | liq_long_24h | panewslab | 0d | crypto_or_unknown |
| C1 | liq_short_24h | panewslab | 0d | crypto_or_unknown |
| C2 | fear_greed | fear_greed | 0d | crypto_or_unknown |
| C2 | fg_momentum | fear_greed_enhanced | 0d | crypto_or_unknown |
| C2 | fg_volatility | fear_greed_enhanced | 0d | crypto_or_unknown |
| C2 | fg_capital_flow | fear_greed_enhanced | 0d | crypto_or_unknown |
| C2 | fg_funding | fear_greed_enhanced | 0d | crypto_or_unknown |
| C3 | active_addresses | blockchain_info | 0d | crypto_or_unknown |
| C3 | tx_count_24h | blockchain_info | 0d | crypto_or_unknown |
| C3 | exchange_balance_chg | panewslab | 0d | crypto_or_unknown |
| C3 | profit_supply_pct | blockchain_info,utxo_age_distribution | 0d | crypto_or_unknown |
| C3 | hashrate | blockchain_info | 0d | crypto_or_unknown |
| C3 | sth_supply_pct | blockchain_info,utxo_age_distribution | 0d | crypto_or_unknown |
| C4 | cpi_z_momentum | fred | 30d | monthly_macro_default |
| C4 | ppi_z_momentum | fred | 30d | monthly_macro_default |
| C4 | fed_hike_prob | cme | 1d | exchange_daily |
| C4 | fed_hold_prob | cme | 1d | exchange_daily |
| C4 | fed_funds | fred | 30d | monthly_macro_default |
| C4 | days_to_fomc | cme | 1d | exchange_daily |
| C6 | mvrv | panewslab | 0d | crypto_or_unknown |
| C6 | nupl | panewslab | 0d | crypto_or_unknown |
| C6 | puell_multiple | panewslab | 0d | crypto_or_unknown |
| C6 | reserve_risk | panewslab | 0d | crypto_or_unknown |
| C7 | btc_dominance | panewslab | 0d | crypto_or_unknown |
| C7 | stablecoin_total | - | 0d | crypto_or_unknown |
| C7 | global_change_24h | panewslab | 0d | crypto_or_unknown |
| C8 | us10y | fred | 30d | monthly_macro_default |
| C8 | dxy_broad | fred | 30d | monthly_macro_default |
| C8 | vix | fred | 30d | monthly_macro_default |
| news | news_count_24h | news_aggregator,social_volume | 0d | crypto_or_unknown |
| news | total_news_records | news_aggregator,social_volume | 0d | crypto_or_unknown |

## 3. 19-DAL vintage 证据

- 库: `/Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/19-数据访问层/data/dreambuddy_core.db`，表: `mm_metric_vintages`
- 有 vintage 记录的因子: **35/36**
- 等级分布: `{"C_BACKFILL": 7, "C_BATCH_OBSERVED": 24, "C_LIVE_OBSERVED": 4, "D_UNVERIFIED": 1}`
- 回填疑似（p50>30d 或 observed_at 取值≤3）: **7**
- 前视记录（observed_at < period_ts）: **0**
- 口径提示: lag=observed_at-period_ts；p50>30d 或 observed_at 取值极少，视为批量回填而非实时 vintage

| 维度 | 因子 | 匹配 | vintage 行 | 不同 observed_at | p50 滞后 | p90 滞后 | 等级 |
|---|---|---|---:|---:|---:|---:|---|
| C1 | etf_total_flow | exact | 45 | 45 | 0.02 | 0.03 | C_LIVE_OBSERVED |
| C1 | funding_rate | exact | 831 | 444 | 0.04 | 17.79 | C_LIVE_OBSERVED |
| C1 | long_short_ratio | exact | 1687 | 542 | 1.74 | 16.25 | C_BATCH_OBSERVED |
| C1 | open_interest | exact | 135 | 24 | 7.2 | 19.35 | C_BATCH_OBSERVED |
| C1 | exchange_inflow_24h | exact | 137 | 26 | 6.63 | 19.02 | C_BATCH_OBSERVED |
| C1 | liq_long_24h | exact | 135 | 24 | 7.2 | 19.35 | C_BATCH_OBSERVED |
| C1 | liq_short_24h | exact | 135 | 24 | 7.2 | 19.35 | C_BATCH_OBSERVED |
| C2 | fear_greed | exact | 4812 | 637 | 817.21 | 2741.21 | C_BACKFILL |
| C2 | fg_momentum | exact | 383 | 79 | 5.71 | 19.54 | C_BATCH_OBSERVED |
| C2 | fg_volatility | exact | 383 | 79 | 5.71 | 19.54 | C_BATCH_OBSERVED |
| C2 | fg_capital_flow | exact | 383 | 79 | 5.71 | 19.54 | C_BATCH_OBSERVED |
| C2 | fg_funding | exact | 383 | 79 | 5.71 | 19.54 | C_BATCH_OBSERVED |
| C3 | active_addresses | exact | 553 | 160 | 4.75 | 19.25 | C_BATCH_OBSERVED |
| C3 | tx_count_24h | exact | 535 | 141 | 5.12 | 19.33 | C_BATCH_OBSERVED |
| C3 | exchange_balance_chg | exact | 137 | 26 | 6.63 | 19.02 | C_BATCH_OBSERVED |
| C3 | profit_supply_pct | exact | 111 | 24 | 6.16 | 19.37 | C_BATCH_OBSERVED |
| C3 | hashrate | exact | 551 | 157 | 4.79 | 19.25 | C_BATCH_OBSERVED |
| C3 | sth_supply_pct | exact | 111 | 24 | 6.16 | 19.37 | C_BATCH_OBSERVED |
| C4 | cpi_z_momentum | exact | 1036 | 80 | 9222.21 | 18445.21 | C_BACKFILL |
| C4 | ppi_z_momentum | exact | 1442 | 77 | 9253.21 | 18445.21 | C_BACKFILL |
| C4 | fed_hike_prob | exact | 91 | 91 | 0.02 | 0.04 | C_LIVE_OBSERVED |
| C4 | fed_hold_prob | exact | 91 | 91 | 0.02 | 0.04 | C_LIVE_OBSERVED |
| C4 | fed_funds | exact | 951 | 83 | 9161.21 | 18445.21 | C_BACKFILL |
| C4 | days_to_fomc | none | 0 | 0 | None | None | D_UNVERIFIED |
| C6 | mvrv | exact | 130 | 23 | 7.2 | 19.02 | C_BATCH_OBSERVED |
| C6 | nupl | exact | 130 | 23 | 7.2 | 19.02 | C_BATCH_OBSERVED |
| C6 | puell_multiple | exact | 130 | 23 | 7.2 | 19.02 | C_BATCH_OBSERVED |
| C6 | reserve_risk | exact | 130 | 23 | 7.2 | 19.02 | C_BATCH_OBSERVED |
| C7 | btc_dominance | exact | 130 | 23 | 7.36 | 19.19 | C_BATCH_OBSERVED |
| C7 | stablecoin_total | metric_only | 115 | 24 | 6.66 | 19.54 | C_BATCH_OBSERVED |
| C7 | global_change_24h | exact | 130 | 23 | 7.36 | 19.19 | C_BATCH_OBSERVED |
| C8 | us10y | exact | 16286 | 84 | 10331.21 | 18696.21 | C_BACKFILL |
| C8 | dxy_broad | exact | 5313 | 82 | 3786.21 | 6894.21 | C_BACKFILL |
| C8 | vix | exact | 9396 | 80 | 6676.21 | 12125.21 | C_BACKFILL |
| news | news_count_24h | exact | 571 | 183 | 4.37 | 19.16 | C_BATCH_OBSERVED |
| news | total_news_records | exact | 568 | 180 | 4.46 | 19.16 | C_BATCH_OBSERVED |

- `C_LIVE_OBSERVED` 才接近实时 vintage；`C_BATCH_OBSERVED/C_BACKFILL` 不能当作真实发布延迟。
- 即便有 observed_at，`published_at/revision_id` 仍缺失，PHASE 1 不得宣称 PIT 严格通过。

## 4. 未来扰动不变性测试

| as_of | 因子数 | 过滤后不变 | 负控可检出 | 负时间戳泄漏 | 结论 |
|---|---:|---|---|---|---|
| 2026-06-30 | 36 | True | True | 0 | **PASS** |
| 2026-09-30 | 36 | True | True | 0 | **PASS** |
| 2026-12-05 | 36 | True | True | 0 | **PASS** |

## 5. 结论与剩余 P0

- 异常时间戳已隔离到独立清单，未删除、未改写生产库。
- 未来扰动在 `as_of` 过滤后不改变序列摘要，负控证明测试可检出泄漏。
- 19-DAL 已有 `period_ts/observed_at`，但仅覆盖 12/36 因子，且滞后呈批量入库特征；仍不足以判定真实发布延迟。
- **仍未关闭**：真实 `published_at/available_at/vintage/revision` 缺失；建议滞后为低置信默认值，需按数据源逐一核实。
- **仍未关闭**：逐标的 own 覆盖与跨资产语义映射（见跨资产评估文档与加密 G1 审计）。
