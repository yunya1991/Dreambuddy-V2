# 阶段 2：50 链放大与杠杆开关

日期：2026-12-20

## 1. 改动

### 50 波动率（`50-NN主矛盾评估器/core/volatility.py`）

| 参数 | 旧 | 新 | 约束 |
|---|---|---|---|
| `SL_ATR_MULT` | 2.0 | **2.5** | — |
| `SL_CAP_PCT` | 8.0 | **9.5** | 22 硬边界 `<10`，留 0.5 |
| `TP_CAP_PCT` | 16.0 | **19.0** | 22 硬边界 `<20`，留 1.0 |

### 13 PACA 仓位（`kelly_sizer.py`）

| 参数 | 旧 | 新 |
|---|---|---|
| `min_pct` | 0.03 | **0.06** |
| `max_pct` | 0.25 | **0.50** |
| `default_pct`（冷启动） | 0.10 | **0.20** |

### 22 注册表金额（`config/live_symbols.json`）

| 参数 | 旧 | 新 |
|---|---|---|
| `max_notional_default` | 500 | **1000** |
| `notional_floor_default` | 200 | **400** |
| `min_margin_usdt` | 40 | **80** |
| `max_notional_by_class`（us_index/apac_index/us_etf） | 500 | **1000** |
| `notional_floor_by_class` | 200 | **400** |

### 40 杠杆上限（`macro_constraint_params.json` v1.4.0）

| 状态 | 旧 | 新 |
|---|---|---|
| risk_on `leverage_cap` | 3.0 | **7.0** |
| neutral `leverage_cap` | 3.0 | **7.0** |
| defensive / risk_off | 3.0 / 2.0 | 不变 |

### 杠杆开关（`23-.../deploy/stage1.env`）

`EVOLUTION_SET_LEVERAGE=0 → 1`；档位表已指向 `leverage_tier_map.tiered.json`（probe 3 / low 3 / mid 5 / high 7，p40 .55 / p75 .70，高波动降一档）。

## 2. 关键联动

- 22 `risk_bridge` 实际杠杆 = `min(22_MAX_LEVERAGE, 40 leverage_cap)`。**只改 22 常量不改 40 cap 不会生效**，本批两处同步改为 7。
- 50 的 SL/TP 上限 9.5/19 是给 22 硬边界 `<10` / `<20` 留余量；v0.2 原计划 10/20 会被直接拒单，本批按 9.5/19 落地。
- 13 的 `max_pct=0.50` 与「杠杆联动」公式共同生效：`effective_max_pct = min(0.50, 0.02/(sl_pct×leverage))`，SL 5% × 7x 时实际上限约 5.7%，即高杠杆下单笔自动收窄。

## 3. 回归

| 套件 | 结果 |
|---|---|
| 13 通用风控 | 全绿 |
| 22 执行引擎 | 仅 2 个既有失败（`test_ledger_p2`、`test_task2`）；原 `test_live_order_bridge_moved` 的 300 断言已按新配置更新为 1000，基线失败减少 1 个 |
| 23 自进化 | 仅既有 exit_loop 1 例 |
| 40 周期 | 仅既有 SPX 缺类别 1 例 |
| 50 NN | 仅既有 registry 覆盖 1 例（已 stash 验证与本次无关） |

同步更新的测试：`test_volatility`（6.25/12.5）、`test_run_live`（6.25/12.5）、`test_risk_limits_plan_a`（1000/400/80）、`test_x1_live_executor`（cap 1000 / floor 400 / margin 133.33）、`test_macro_elastic_22`（floor 400）、`test_live_order_bridge_moved`（1000）。

## 4. 生效与回退

部署：`git pull → systemctl daemon-reload → restart dreambuddy-entry23`（50 链服务同批重启）。

回退优先级：

1. 杠杆先回退：`EVOLUTION_SET_LEVERAGE=0`（无需改代码）。
2. 波动率回退：恢复 50 `volatility.py` 三常量。
3. 金额回退：恢复 `live_symbols.json` 与 13 `kelly_sizer` 默认值。

## 5. 灰度观察指标

- `gateway.jsonl` 中 `target_lever` 分布：7x 占比 >30% 时把 p75 上调到 0.75~0.80。
- `invalid_sltp` 拒单数：应为 0（9.5/19 已留余量）。
- 50 链单笔名义分布：应按 PACA 20% 冷启动显著抬升，同时 `SIZING_BELOW_MIN` 不应增加（floor 400 与 cap 1000 匹配）。
- 保证金占用：可用资金不应低于 400U 警戒线。
