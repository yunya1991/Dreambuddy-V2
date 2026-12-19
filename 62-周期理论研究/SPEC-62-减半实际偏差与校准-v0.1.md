# SPEC: 减半理论 vs 实际 — 偏差披露与有界校准（Fed 预期管理口径）

> 版本：v0.1
> 日期：2026-12-19
> 状态：已落地（40 计算 / 62 定口径 / 前端只读展示）
> 关联：[SPEC-62-减半宏观迁移-40域-v0.1.md](./SPEC-62-减半宏观迁移-40域-v0.1.md)、[theory_contract.v1.json](./theory_contract.v1.json) `cycles.halving`

## 一 · 问题

PCHIP 理论曲线把「恐慌底」定在 `t_rel=866`（2026-09-03），但实际收盘最低出现在 `t_rel≈959`（2026-12-05，本地 DAL 截至 12-16；云端截至 12-18/19 会更新）。只画一条理论线会让读者误以为底部已确认，**且无法判断理论是否失真**。

需要三条曲线 + 修正处理：

1. **理论曲线**：预注册 PCHIP（保持不变，可审计）；
2. **实际曲线**：减半以来真实收盘的形态；
3. **偏差曲线**：实际 − 理论；
4. **校准曲线**：按实际滞后做**有界**平移/幅度修正（不重写理论、不外推）。

## 二 · 调研：美联储「实际 vs 预期管理」

| 机制 | 结论 | 对本项目的映射 |
|---|---|---|
| SEP 点阵图是**条件预测，不是承诺**；市场只**部分、渐进**地靠拢（NY Fed SR1204；Chicago Fed Letter 527） | 理论路径与市场定价会长期存在 gap；gap 本身是信息 | 理论曲线不动，另列实际/偏差，不把 gap 藏起来 |
| 滞后 SEP 投影对预期形成有**独立增量解释力**（Fed FEDS 2026-026） | 旧指引是独立参照点 | 理论曲线版本化，偏差按同一锚点计算 |
| 缺少解释框架的投影会**反向锚定**预期（St. Louis Fed 2026） | 必须同时披露可信度/误差 | 输出 `credibility`、`mae_raw`、相位滞后 |
| 用**规则路径 vs 实际路径**的偏离评估政策（Chicago Fed WP2016-07） | 评估的是偏离，而不是改写规则 | 校准只做有界调整，原理论留档 |
| 「connect the dots」把投影与结果绑定（Cleveland Fed 2024） | 投影必须可对账 | 每个里程碑可对照实际路径 |

设计原则（硬约束）：

1. 理论曲线**只增不改**，校准结果另列 `calibrated_series`；
2. 校准是**部分调整**：相位 δ ∈ [−120, +120] 天、幅度 β ∈ [−0.15, +0.15]，步长 5 天；
3. 生效门槛：校准后 MAE 至少改善 10%，且重叠样本 ≥120 天；否则 `applied=false`；
4. 触界必须标记 `at_bound=true`（避免把"顶到上限"误读为收敛）；
5. 校准**不外推**、不输出未来价格、不产生方向票；`direction` 恒 `null`。

## 三 · 口径

```
窗口：t_rel ∈ [0, t_now]（减半日 → 数据截止）
理论 u(t) = minmax( PCHIP_level(t) ) ∈ [0,1]
实际 u(t) = minmax( ln close(t) ) ∈ [0,1]
偏差 g(t) = 实际 u(t) − 理论 u(t)        （正=实际强于理论）
校准 u'(t) = 理论 u(t − δ) + β           （δ 有界；β 有界）
评估：最近 180 天 MAE；可信度阈值 0.15
```

- 实际数据源：19 DAL `mm_metrics`，`sub_category=BTC/USDT`、`metric_name=close_1d`，只读、无网络。
- 数据不足（<120 天）→ `actual.degraded=insufficient_price_history`，理论曲线照常输出。
- 实际最高/最低均按**收盘价**；明确「截至 as_of、未确认」。

## 四 · 产物字段（`theory_cycle.json.halving`）

| 字段 | 内容 |
|---|---|
| `actual` | `as_of / n_days / base_close / last_close / peak / trough / drawdown_from_peak_pct / current_drawdown_pct / series{t_rel,close,norm}` |
| `deviation` | `align=minmax_log_norm_0_1 / series{t_rel,theory,actual,gap} / current_gap / mae / max_abs_gap` |
| `calibration` | `phase_shift_days / level_offset / mae_raw / mae_calibrated / improvement_pct / applied / at_bound / credibility / theory_trough / actual_trough / phase_lag_days / calibrated_series` |

## 五 · 验收

- **AC1** 理论曲线逐点不变（与 ⚠️ 0.6.0 产物一致）；
- **AC2** `actual` 覆盖减半日至数据截止，`peak/trough` 可复核；
- **AC3** 校准参数不越界，触界置 `at_bound=true`；MAE 改善不足 10% 时 `applied=false`；
- **AC4** 产物无 `price_target/forecast/direction` 字段；`direction=null`；
- **AC5** DAL 缺失/锁定 → `actual.degraded`，理论仍输出，P1b `exit 0`；
- **AC6** 前端只读透传，零重算；缺数据灰显。

## 六 · 回滚

删除 `actual/deviation/calibration` 三个块即可恢复 0.6.0 展示；无需迁移数据。

## 七 · 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-19 | 初稿并落地：Fed 预期管理调研、min-max 形态对齐、有界部分调整校准、AC1–AC6 |
