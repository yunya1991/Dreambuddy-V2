# Phase 2 统计协议预注册（WP1.8，v0.2）

> 日期：2026-12-05 · 状态：**已冻结，阈值已由用户确认**
> 机器可读：[stat_protocol.json](./stat_protocol.json)
> 用途：在任何 Phase 2 力场/路径/置信度评估前固定切分、指标与检验，防止事后挑数。

## 1. 冻结原则

1. 本协议冻结后，切分、事件定义、指标公式不得再改；改动必须回到 SPEC 重新评审。
2. 所有评估只使用 `as_of` 可见数据与同一 `snapshot_id`；禁止 wall-clock 与实时网络污染回放。
3. 数据 P0 一律 **FAIL-CLOSED**；禁止 FAIL-OPEN 绕过；禁止自动 promote 与在线改权重。

## 2. 数据与标签

- 标的：40 域 `crypto.members` 22 个。
- 方向标签 horizon：**7 天**；路径评估 horizon：**1/3/7/14 天**。
- 事件：`direction_hit`、`path_coverage`、`production_action`。
- **purge=7d，embargo=7d**；当 horizon>7d 时是否动态放大见「待确认」。

## 3. 切分（嵌套 walk-forward）

| 层 | 用途 | 窗口 |
|---|---|---|
| outer | 泛化评估 | train 365d / valid 90d / test 90d，step 90d，≥4 folds |
| inner | 仅超参与阈值选择 | 3 folds |
| final holdout | 终测 | 最后 180d，**只在最终评估用一次**，已锁定 |

## 4. 指标

- 分布：CRPS、NLL、PIT histogram、50/80/95 覆盖率、variogram score。
- 校准：ECE、Brier。
- 方向：IC、命中率、balanced accuracy。
- 成本后：Sharpe、MDD、换手、净收益；费用 **10/20bp**，并计滑点、资金费、借币费、延迟、容量。
- 生产一致性：action 一致率、WAIT 比例、门禁拒绝率。

## 5. 统计推断

- 区块 bootstrap：block=20d，1000 次，95% CI。
- 多重比较：Benjamini-Hochberg FDR。
- SPA / DSR：启用，**阈值待用户确认**。
- 多 seed：≥5，报告 mean±std，禁止只报最优 seed。

## 6. 消融与基线

一次只改一个变量：`dynamic_state → force_resistance → path_generation → confidence → donor_imputation`。

基线：现有生产链、neutral Shared-only、不补维、纯价格基线。

**donor 补维必须单独消融**，且只在 nested WF + embargo 的留出集上判定；WP1.4 已证明其为同步相关（best_lag=0），不得当作领先证据。

## 7. 用户已确认（2026-12-05）

1. SPA 显著性：**p<0.05**。
2. DSR：**>0**。
3. outer 窗口：标准 **365/90/90**；当前 520 天历史临时 **250/60/60**，历史≥900 天回切。
4. purge/embargo：**动态放大**，`purge=embargo=max(7, horizon_days)`。
5. 费用档：**10/20/30bp**（含 30bp 压力档）。

补充：donor 消融已完成且无稳健增量，**donor 默认禁用**，仅在 regime 分层显著时重新申请。

## 8. 冻结哈希

`stat_protocol.json` sha256 前 16 位：**0ec364a05697b702**（v0.2，2026-12-05，阈值确认后重算）
