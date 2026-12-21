# BACKTEST-63 · 周期转折时点（cycle_predict 转折链）

> 生成：2026-12-21T15:14:31+08:00　as_of：2026-12　区间：1992-11 → 2026-12（holdout 自 2015-01）
> 数据源：`40/cycle_realtime.json#layers.kitchin.phase_path`（只读）；不写 DB、不产方向票。

## 口径

- 事件 = confirmed（≥6 月）四象限段起点；事件间隔 = 相邻起点之差。
- 逐月滚动，t 时刻只使用 `s+6≤t` 的已确认事件，禁止前视。
- 查询点 e = t − 最近一次已确认事件起点；残差分位为「自 t 起的剩余月数」。
- KM 超支撑即 skip，不外推；真值 = 下一个 confirmed 事件起点 − t。

## 结论摘要

- holdout 有效 episode：6，逐月观测：112。
- coverage_50 = 0.4554，coverage_90 = 0.7143（门槛 0.40–0.60 / 0.80–0.97 为 validated）。
- MAE = 12.2679 月；Brier skill = -0.586。
- 定档：**insufficient**（n_episodes<8 只允许到 experimental）。

**读法**：50% 带覆盖率落在 validated 区间（区间可用），但 12 月转折占比的 Brier skill < 0
（劣于无条件基率）——**区间能说「大概什么时候」，概率表说不出「未来 12 月会不会转」**。
定档因此取 insufficient，但数字仍展示并强制标注（用户决策 P3）。

## 指标（按区间）

### holdout（验证结论）

| 指标 | 值 |
|---|---|
| 逐月观测数 | 112 |
| 覆盖 episode 数（有效样本） | 6 |
| 超支撑跳过 | 0 |
| 右删失（无后续转折） | 32 |
| coverage_50 | 0.4554 |
| coverage_90 | 0.7143 |
| MAE（月） | 12.2679 |
| 残差 p50 均值（月） | 13.625 |
| 真实转折中位（月） | 11 |
| Brier / 基准 | 0.3903 / 0.2461 |
| Brier skill | -0.586 |
| 12 月基率 | 0.5625 |
| tier | **insufficient** |

### in_sample（仅参照，不作验证结论）

| 指标 | 值 |
|---|---|
| 逐月观测数 | 126 |
| 覆盖 episode 数（有效样本） | 9 |
| 超支撑跳过 | 0 |
| 右删失（无后续转折） | 0 |
| coverage_50 | 0.5079 |
| coverage_90 | 0.6349 |
| MAE（月） | 17.1429 |
| 残差 p50 均值（月） | 24.2381 |
| 真实转折中位（月） | 8 |
| Brier / 基准 | 0.4264 / 0.2074 |
| Brier skill | -1.0559 |
| 12 月基率 | 0.7063 |
| tier | **insufficient** |

## 已知局限

- episode 数少（holdout 6 个），逐月观测高度重叠，有效样本按 episode 计，不按月计。
- 相位起点本身存在三跑分歧（见 `cycle_predict.json#predictions.kitchin.turn.disagreement`），
  回测沿用 B 跑起点，故分歧未被回测覆盖。
- 事件间隔含噪音抖动月，故 p05/p25 可能相等、p75/p95 可能相等（离散事件格点所致，非精度伪造）。
