# 宏观门禁历史回放标定（M-B1）

- 生成时间：2026-12-05T02:03:25.140017+00:00
- 数据源：`/home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db`
- 状态：**blocked_insufficient_data**
- 事件：26（可定向 19）
- 价格桶：crypto_l1l2, precious_metal, us_etf, us_index, us_stock

## 样本分布

| 事件类型 | 事件数 | 可定向 |
|---|---|---|
| cpi | 8 | 4 |
| nfp | 9 | 9 |
| ppi | 9 | 6 |

## 事后分支（post_event）

| 期限 | n | baseline 正确率 | baseline 同向收益 | on=0.75 覆盖/正确率/收益 | close=0.85 覆盖/正确率/收益 |
|---|---|---|---|---|---|
| 1.0h | 19 | 0.4211 | 0.000243 | 0.5263/0.5/0.00462 | 0.3158/0.5/0.008202 |
| 4.0h | 0 | None | None | 0.0/None/None | 0.0/None/None |
| 24.0h | 19 | 0.4737 | -0.003251 | 0.5263/0.6/0.001544 | 0.3158/0.6667/0.004431 |
| 72.0h | 19 | 0.6316 | 0.005185 | 0.5263/0.7/0.008171 | 0.3158/0.8333/0.012677 |

## 说明

- pre_event：not_calibrated_by_this_script（pre_event 需要历史 FedWatch 7d 基线与 cross_asset 快照，本脚本暂未实现；FedWatch 跨度 36.29 天）。
- 出场价必须真实存在且落在 `目标期限 + slack` 内，否则该事件在该期限跳过。
- 样本不足（< min_events）时状态为 `blocked_insufficient_data`，不据此替换线上先验。
