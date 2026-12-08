# A1 维度运动学可算性审计（WP-F1 / Stage 0）

> 生成：2026-12-08T15:41:48.983545+00:00 · 面板库：`/Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/23-四层闭环自进化交易架构/data/factor_panel_v1.db` · 全局截至：2026-12-08
> 口径：日末对齐 · 因果 robust-z(窗60/最小20) · as-of 最大陈旧 60.0d(半衰期 14.0d) · 评估窗 ≤730d
> 严格 A1 门槛：历史跨度≥365d · 覆盖≥0.8 · 中位贡献因子≥2 · 直接观测覆盖≥0.5 · std>0
> 极性：provisional_all_plus_1（A1 只测可算/聚合/平稳/冗余，符号不影响 |corr|/ADF）

## 结论

**严格 A1 PASS** — 聚合达标 5/5：C1, C3, C4, C6, C8；可算（宽松）8 维：C1, C2, C3, C4, C6, C7, C8, news

## 逐维概览

| 维度 | 状态 | 因子 | 跨度d | 窗d | 覆盖(asof) | 覆盖(obs) | 中位贡献 | std | ADF p(lvl) | 可算 | 聚合 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| C1 | available | 7 | 2501 | 730 | 1.00 | 1.00 | 2.0 | 2.132 | 0.0 | ✓ | ✓ |
| C2 | available | 5 | 3233 | 730 | 1.00 | 1.00 | 1.0 | 3.086 | 0.000199 | ✓ | ✗ |
| C3 | available | 6 | 6549 | 730 | 1.00 | 0.88 | 3.0 | 3.770 | 0.00146 | ✓ | ✓ |
| C4 | available | 5 | 41615 | 730 | 1.00 | 0.96 | 3.0 | 1.131 | NA | ✓ | ✓ |
| C6 | available | 4 | 5001 | 730 | 1.00 | 1.00 | 3.0 | 3.423 | 0.033977 | ✓ | ✓ |
| C7 | available | 3 | 1223 | 730 | 1.00 | 1.00 | 1.0 | 2.382 | 0.007469 | ✓ | ✗ |
| C8 | available | 3 | 23717 | 730 | 1.00 | 0.72 | 3.0 | 1.184 | 0.002587 | ✓ | ✓ |
| news | available | 2 | 1439 | 730 | 1.00 | 0.99 | 1.0 | 4.831 | 2.6e-05 | ✓ | ✗ |

## 运动学与水平冗余度（窗内 |corr|，越低越有增量空间）

| 维度 | corr(vel,lvl) | corr(acc,lvl) | corr(curv,lvl) | corr(agree,lvl) |
|---|---|---|---|---|
| C1 | 0.506 | 0.298 | 0.070 | -0.081 |
| C2 | 0.206 | 0.048 | 0.067 | 0.020 |
| C3 | 0.694 | 0.402 | -0.005 | -0.027 |
| C4 | NA | NA | NA | NA |
| C6 | 0.246 | -0.052 | 0.043 | -0.020 |
| C7 | 0.108 | -0.038 | -0.125 | 0.118 |
| C8 | 0.217 | 0.031 | 0.184 | 0.257 |
| news | 0.686 | 0.319 | -0.017 | 0.007 |

## 阻断项与数据债（来自 notes）

- **C2**：中位贡献因子 1.0 < 2，实为单因子
- **C7**：中位贡献因子 1.0 < 2，实为单因子
- **news**：中位贡献因子 1.0 < 2，实为单因子

## 因子明细

### C1 · 7 因子 · 窗 2024-12-09→2026-12-08

| 因子 | sub_category | metric | raw_n | first | last | z非空 |
|---|---|---|---|---|---|---|
| etf_total_flow | etf_flow | total_flow | 1123 | 2024-01-11 | 2026-12-08 | 1023 |
| funding_rate | okx_derivatives | funding_rate_pct | 3459 | 2020-02-03 | 2026-12-08 | 2866 |
| long_short_ratio | long_short_ratio | long_short_ratio | 1422 | 2026-10-05 | 2026-12-08 | 1403 |
| open_interest | derivatives_spot | fut_open_interest_usd | 231 | 2026-11-05 | 2026-12-08 | 212 |
| exchange_inflow_24h | exchanges_whales | ex_summary_inflowUsd24h | 231 | 2026-11-05 | 2026-12-08 | 212 |
| liq_long_24h | derivatives_spot | fut_liq_long_24h_usd | 231 | 2026-11-05 | 2026-12-08 | 212 |
| liq_short_24h | derivatives_spot | fut_liq_short_24h_usd | 231 | 2026-11-05 | 2026-12-08 | 212 |

### C2 · 5 因子 · 窗 2024-12-09→2026-12-08

| 因子 | sub_category | metric | raw_n | first | last | z非空 |
|---|---|---|---|---|---|---|
| fear_greed | crypto_fear_greed | value | 4591 | 2018-02-01 | 2026-12-08 | 4347 |
| fg_momentum | fear_greed_enhanced | momentum | 1411 | 2026-09-28 | 2026-12-08 | 689 |
| fg_volatility | fear_greed_enhanced | volatility | 1411 | 2026-09-28 | 2026-12-08 | 1044 |
| fg_capital_flow | fear_greed_enhanced | capital_flow | 1411 | 2026-09-28 | 2026-12-08 | 516 |
| fg_funding | fear_greed_enhanced | funding | 1411 | 2026-09-28 | 2026-12-08 | 414 |

### C3 · 6 因子 · 窗 2024-12-09→2026-12-08

| 因子 | sub_category | metric | raw_n | first | last | z非空 |
|---|---|---|---|---|---|---|
| active_addresses | btc_basics | active_addresses | 3182 | 2009-01-03 | 2026-12-08 | 2852 |
| tx_count_24h | btc_basics | tx_count_24h | 3313 | 2009-01-17 | 2026-12-08 | 2892 |
| exchange_balance_chg | exchanges_whales | ex_bal_BTC_chg30d_pct | 231 | 2026-11-05 | 2026-12-08 | 212 |
| profit_supply_pct | utxo_age_distribution | profit_supply_pct | 369 | 2026-10-05 | 2026-12-08 | 161 |
| hashrate | btc_basics | hashrate | 3318 | 2009-01-03 | 2026-12-08 | 2848 |
| sth_supply_pct | utxo_age_distribution | short_term_holder_supply_pct | 369 | 2026-10-05 | 2026-12-08 | 161 |

### C4 · 5 因子 · 窗 2024-12-09→2026-12-08

| 因子 | sub_category | metric | raw_n | first | last | z非空 |
|---|---|---|---|---|---|---|
| cpi_z_momentum | CPIAUCSL | value | 1695 | 1947-01-01 | 2026-12-08 | 1011 |
| ppi_z_momentum | PPIACO | value | 2105 | 1913-01-01 | 2026-12-08 | 1422 |
| fed_hike_prob | fedwatch | hike_prob | 769 | 2026-10-29 | 2026-12-08 | 97 |
| fed_hold_prob | fedwatch | hold_prob | 769 | 2026-10-29 | 2026-12-08 | 97 |
| fed_funds | FEDFUNDS | value | 1606 | 1954-07-01 | 2026-12-08 | 935 |

### C6 · 4 因子 · 窗 2024-12-09→2026-12-08

| 因子 | sub_category | metric | raw_n | first | last | z非空 |
|---|---|---|---|---|---|---|
| mvrv | cycle_signals | bottom_mvrv_value | 5233 | 2013-03-31 | 2026-12-08 | 5214 |
| nupl | cycle_signals | bottom_nupl_value | 5233 | 2013-03-31 | 2026-12-08 | 5214 |
| puell_multiple | cycle_signals | bottom_puell-multiple_value | 4869 | 2014-03-30 | 2026-12-08 | 4850 |
| reserve_risk | cycle_signals | bottom_reserve-risk_value | 233 | 2026-11-05 | 2026-12-08 | 214 |

### C7 · 3 因子 · 窗 2024-12-09→2026-12-08

| 因子 | sub_category | metric | raw_n | first | last | z非空 |
|---|---|---|---|---|---|---|
| btc_dominance | overview_market | btc_dominance_pct | 233 | 2026-11-05 | 2026-12-08 | 214 |
| stablecoin_total | stablecoin_supply | total_circulating_usd_bln | 1222 | 2023-08-04 | 2026-12-07 | 1203 |
| global_change_24h | overview_market | global_change24_pct | 233 | 2026-11-05 | 2026-12-08 | 214 |

### C8 · 3 因子 · 窗 2024-12-09→2026-12-08

| 因子 | sub_category | metric | raw_n | first | last | z非空 |
|---|---|---|---|---|---|---|
| us10y | DGS10 | value | 16890 | 1962-01-02 | 2026-12-08 | 16487 |
| dxy_broad | DTWEXBGS | value | 5919 | 2006-01-02 | 2026-12-08 | 5254 |
| vix | VIXCLS | value | 10004 | 1990-01-02 | 2026-12-08 | 9683 |

### news · 2 因子 · 窗 2024-12-09→2026-12-08

| 因子 | sub_category | metric | raw_n | first | last | z非空 |
|---|---|---|---|---|---|---|
| news_count_24h | social_volume | news_count_24h | 34178 | 2022-12-31 | 2026-12-08 | 34123 |
| total_news_records | social_volume | total_news_records | 1313 | 2026-10-05 | 2026-12-08 | 1241 |

> 注：C6/C7/news 历史跨度过短、C1/C2 长历史仅单因子、C4 fed 概率零值语义——均为数据债，不补造。
