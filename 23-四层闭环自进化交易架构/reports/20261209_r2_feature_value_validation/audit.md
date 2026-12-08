# WP-R2 技术化方法 BTC 分类价值验证

- R2A 冻结提交：`4981338078`
- 方法表哈希：`cb205cf7872f5f076ebda61f60f6e88061cbc4d62021bb12cbf9b7bb455bf883`
- BTC 价格日数：520；价格原始点 16:00 UTC，采用保守非重叠端点。
- 检验：双侧零假设 block bootstrap + 全候选 BH-FDR + 3 折时序稳定性 + 功效/状态质量门禁。
- 本报告仅验证视觉特征的历史关联价值，**不构成交易或生产评分依据**；负结果与样本不足全量公开。

## 状态汇总

| 状态 | 数量 |
|---|---:|
| insufficient | 34 |
| value_rejected | 1 |

## 全量结果

| 因子 | 角色 | 主端点 | n | IC | p | q | MDE | 折 IC | 状态 | 原因 |
|---|---|---|---:|---:|---:|---:|---:|---|---|---|
| etf_total_flow | state | btc_trailing_1d_log_return | 367 | 0.4547 | 0.0010 | 0.0047 | 0.1483 | 0.405/0.575/0.378 | insufficient | mde_above_delta_min |
| funding_rate | state | btc_trailing_1d_log_return | 518 | 0.0939 | 0.0280 | 0.0979 | 0.1203 | 0.105/0.053/0.136 | insufficient | mde_above_delta_min |
| long_short_ratio | state | btc_trailing_1d_log_return | 29 | — | — | — | — | 0.261/-0.576/-0.767 | insufficient | n_below_250 |
| open_interest | state | btc_trailing_1d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| exchange_inflow_24h | state | btc_trailing_1d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| liq_long_24h | state | btc_abs_1d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| liq_short_24h | state | btc_abs_1d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| fear_greed | state | btc_trailing_1d_log_return | 516 | 0.0834 | 0.0569 | 0.1219 | 0.1236 | 0.158/0.093/0.018 | insufficient | mde_above_delta_min |
| fg_momentum | state | btc_trailing_1d_log_return | 33 | — | — | — | — | -0.155/-0.036/-0.218 | insufficient | n_below_250 |
| fg_volatility | state | btc_abs_1d_log_return | 33 | — | — | — | — | 0.255/0.255/0.227 | insufficient | n_below_250 |
| fg_capital_flow | state | btc_trailing_1d_log_return | 33 | — | — | — | — | -0.200/0.073/-0.536 | insufficient | n_below_250 |
| fg_funding | state | btc_trailing_1d_log_return | 33 | — | — | — | — | 0.045/0.036/0.236 | insufficient | n_below_250 |
| active_addresses | state | btc_trailing_30d_log_return | 346 | -0.0307 | 0.3546 | 0.4514 | 0.0943 | 0.013/0.024/-0.074 | value_rejected | primary_endpoint_fdr |
| tx_count_24h | state | btc_abs_1d_log_return | 351 | -0.0697 | 0.1748 | 0.2720 | 0.1443 | -0.074/0.027/-0.157 | insufficient | mde_above_delta_min |
| exchange_balance_chg | state | btc_trailing_30d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| profit_supply_pct | state | btc_trailing_30d_log_return | 21 | — | — | — | — | 0.893/0.214/-0.286 | insufficient | n_below_250 |
| hashrate | state | btc_trailing_30d_log_return | 352 | -0.1735 | 0.0480 | 0.1219 | 0.2380 | 0.006/0.015/-0.475 | insufficient | mde_above_delta_min |
| sth_supply_pct | state | btc_trailing_30d_log_return | 21 | — | — | — | — | 0.893/0.214/-0.286 | insufficient | n_below_250 |
| cpi_z_momentum | state | btc_trailing_30d_log_return | 52 | — | — | — | — | -0.007/-0.189/-0.235 | insufficient | n_below_250 |
| ppi_z_momentum | state | btc_trailing_30d_log_return | 54 | — | — | — | — | -0.086/0.073/-0.245 | insufficient | n_below_250 |
| fed_hike_prob | state | btc_abs_1d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| fed_hold_prob | state | btc_abs_1d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| fed_funds | state | btc_trailing_30d_log_return | 51 | — | — | — | — | -0.368/0.363/-0.657 | insufficient | n_below_250 |
| mvrv | state | btc_trailing_30d_log_return | 489 | -0.0944 | 0.4196 | 0.4519 | 0.3326 | -0.005/-0.113/-0.124 | insufficient | mde_above_delta_min |
| nupl | state | btc_trailing_30d_log_return | 489 | -0.0944 | 0.4196 | 0.4519 | 0.3326 | -0.005/-0.113/-0.124 | insufficient | mde_above_delta_min |
| puell_multiple | state | btc_trailing_30d_log_return | 489 | -0.0849 | 0.1738 | 0.2720 | 0.1747 | -0.066/-0.109/-0.030 | insufficient | mde_above_delta_min |
| reserve_risk | state | btc_trailing_30d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| btc_dominance | state | btc_trailing_30d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| stablecoin_total | forward | btc_forward_7d_log_return | 512 | 0.0302 | 0.5355 | 0.5355 | 0.1315 | -0.006/0.107/-0.003 | insufficient | mde_above_delta_min |
| global_change_24h | state | btc_trailing_1d_log_return | 0 | — | — | — | — | —/—/— | insufficient | n_below_250 |
| us10y | state | btc_trailing_1d_log_return | 363 | -0.1003 | 0.0609 | 0.1219 | 0.1509 | -0.054/-0.107/-0.135 | insufficient | mde_above_delta_min |
| dxy_broad | state | btc_trailing_1d_log_return | 363 | -0.2267 | 0.0010 | 0.0047 | 0.1495 | -0.125/-0.314/-0.239 | insufficient | mde_above_delta_min |
| vix | state | btc_abs_1d_log_return | 373 | 0.0548 | 0.2757 | 0.3860 | 0.1383 | 0.082/0.041/0.041 | insufficient | mde_above_delta_min |
| news_count_24h | state | btc_abs_1d_log_return | 508 | 0.2256 | 0.0010 | 0.0047 | 0.1388 | 0.180/0.270/0.268 | insufficient | mde_above_delta_min |
| total_news_records | state | btc_abs_1d_log_return | 24 | — | — | — | — | 0.286/-0.048/0.310 | insufficient | n_below_250 |

## 结果判读

- 没有技术化方法获准激活；原始轨迹继续保留。
- etf_total_flow：显著关联仍未满足预注册功效门槛，只能列为扩样候选。
- funding_rate：显著关联仍未满足预注册功效门槛，只能列为扩样候选。
- dxy_broad：显著关联仍未满足预注册功效门槛，只能列为扩样候选。
- news_count_24h：显著关联仍未满足预注册功效门槛，只能列为扩样候选。

## 处置

- `state_validated`：仅可声明状态描述价值，不得宣称预测。
- `forward_validated_historical`：仅历史视觉关联，仍需新样本持续确认。
- `value_rejected`：保留原始轨迹，停用技术化特征，不进入 WP-W1。
- `insufficient`：扩展样本或等待新数据，禁止通过调参把不足改成通过。
- 若需替代方法，只能依据传统金融经济逻辑登记新版本，并重新执行全家族验证。
