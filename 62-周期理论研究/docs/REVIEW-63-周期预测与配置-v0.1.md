# REVIEW · SPEC-63 周期预测与配置 v0.1

> 评审对象：[SPEC-63-周期预测与配置-v0.1.md](../SPEC-63-周期预测与配置-v0.1.md)
> 评审输入：SPEC + [架构图](./DESIGN-63-cycle-predict-arch.md) + [数据图](./DESIGN-63-cycle-predict-data.md) + [前端图](./DESIGN-63-cycle-predict-frontend.html)
> 日期：2026-12-21　结论：**不通过**（P0×6 / P1×5 / P2×3）→ 已修，见 §4「修正对照」，判决改为 **CONDITIONAL PASS（v0.2）**

---

## 1. SPEC 自身问题

### P0（阻断，必须修）

| # | 问题 | 证据 | 后果 |
|---|---|---|---|
| **S-P0-1** | **循环依赖**：SPEC §4.2 让 `cycle_forecast` 从 `cycle_predict` 取 `point_est`，而 §2.1 又让 `cycle_predict` 从 `cycle_forecast` 取窗口 → 两个产物互为上游，谁先跑都错 | §2.1 表 + §4.2 表 | 产物永远有一方读到旧值；`input_fingerprint` 抖动，幂等失效 |
| **S-P0-2** | **KM 样本口径未定义**：§3.1 说「右删失记 censored」，但没说 **当前未结束段（as_of 所在段）是否入估计**。若入，`S(e)` 分母含当前段 → 用自己的未完成段估自己，循环论证 | §3.1 vs §3.2 | 点估计系统性偏短；不可证伪 |
| **S-P0-3** | **`tilt` 公式符号错误**：§3.6 写 `tilt = w × delta`，`delta` 是「目标相位」相对 SAA 的偏移。当目标相位对某资产利空（delta<0）而当前相位利多时，按 `w×delta` 会把「未来的减仓」错误地当成「现在的减仓」，方向与语义都对不上 | §3.6 | 倾斜方向可能整体反号；这是最严重的口径错误 |
| **S-P0-4** | **康波重新入配比**：`allocation_plan.json#matrix` 含 `kondratieff.*` 行，其 `counts_weight=false`、`evidence_level=C`（既有硬约束「康波不计权」）。§3.6 说「复用 matrix 的 delta」但没排除这些行 | §3.6 + 实测 matrix rows | 把已被排除的 C 级证据重新引入配比，违反 SPEC-62 用户决策 Q3 与 `counts_weight` 语义 |
| **S-P0-5** | **方向概率门槛不可达**：§3.4 定义样本「同段只用一次，不重叠」→ 每层 n ≤ episode 数（实测 6–9）。§5.2 却要求 `n ≥ 30` 才 `validated` | §3.4 vs §5.2 | 所有方向概率永远停在 `experimental`，门槛成装饰 |
| **S-P0-6** | **点日期与窗口区间无一致性约束**：§3.2 的 KM 中位数与 `compose_window.v1`（圆周残余）是两个独立口径，SPEC 没规定两者矛盾时以谁为准 | §3.2 三口径表 | 前端会出现「点日期 2027-12 落在窗口 2028-03→2031-01 之外」的自相矛盾 |

### P1（必须修，不阻断评审）

| # | 问题 | 修法 |
|---|---|---|
| S-P1-1 | `point_est` 可能早于 `as_of`（朱格拉示例 2026-11 = 当期），未定义语义 | 新增 `status="pending_confirmation"`，前端显示「待确认」而非日期 |
| S-P1-2 | `quarter_table` 与 `p_turn_in_12m` 未规定同源；示例里 41% 与热力累计 31% 不一致 | 强制同源派生，单测断言 |
| S-P1-3 | `asset_view.<a>.driver_cycle` 只允许单值，但倾斜可能同时受两层驱动 | 改为 `driver:[{cycle,phase,weight}]` |
| S-P1-4 | 未定义 `validation.tier_by_layer` 与 `predictions.<l>.turn.tier` 的优先级 | 规定：产物 tier = min(层门槛 tier, 一致性降级后的 tier) |
| S-P1-5 | `quality.warnings` 无枚举，无法测试 | 给定闭集（`disagreement_high` / `consistency_violation` / `censored_heavy` / `weak_band`） |

### P2（记录，可 Plan 后处理）

| # | 问题 |
|---|---|
| S-P2-1 | `magnitude` 只给分位，未给均值；长期看分位足够，Plan 阶段再定 |
| S-P2-2 | 未规定季度表最长覆盖（8 vs 12 季），示例 14 格 |
| S-P2-3 | 未定义 `switch_nodes` 最大条数上限 |

---

## 2. 图 ↔ SPEC 不一致（单列）

| # | 图 | 不一致点 | 判定 |
|---|---|---|---|
| **D-1** | 架构图 | 画了 `P2 -.-> E1`（predict → forecast 回填），与 S-P0-1 的循环同源；且没画 `forecast` 依赖 `realtime` 的三角关系 | **P0** |
| **D-2** | 架构图 | §3「域边界」写「不做第三套拐点检测」，但 §2 计算链 S2 未标注必须 `import` 既有实现 | P1 |
| **D-3** | 数据图 | 字段表把 `point_est` 归 producer=`cycle_predict`，与 S-P0-1 修法（归 forecast）冲突 | **P0** |
| **D-4** | 数据图 | 未画 `status=degraded` 的产物状态位，§7 降级表无法落地 | P1 |
| **D-5** | 前端图 | A2 时间轴示例：基钦点估计 **2027-12** 落在 M2 窗口 **2028-03→2031-01** 之外，图本身自相矛盾 | **P0** |
| **D-6** | 前端图 | A3 里 `US_EQ` 同时标「维持」与 `insufficient` 徽标，读者无法判断是「无信号」还是「建议不动」 | P1 |
| **D-7** | 前端图 | 季度热力图示例：基钦未来 12 个月累计 31%，与 SPEC 示例 `p_turn_in_12m=0.41` 不符 | P1 |
| **D-8** | 前端图 | 热力表 14 列只有 Q1–Q4 循环标签，跨年歧义 | P2 |
| **D-9** | 前端图 | 未展示 `pending_confirmation`（S-P1-1）的态 | P2 |

---

## 3. 三图逐图评分

### 3.1 架构链路图

| 级别 | 条目 |
|---|---|
| P0 | D-1 循环依赖未消除（与 S-P0-1 同源） |
| P1 | 缺 `predict` 失败时的 fail-open 路径（§7 有、图无）；缺 `status=degraded` 状态位 |
| P2 | 调度层只画 timer，未画与既有 `run_daily_pipeline.sh` 的顺序约束 |

### 3.2 数据消费图

| 级别 | 条目 |
|---|---|
| P0 | D-3 日期 producer 归属错误 |
| P1 | D-4 缺 degraded 位；字段表缺 `tier` 与 `n_episodes` 两列 |
| P2 | 未标「季度热力由 forecast 组装」 |

### 3.3 前端设计图

| 级别 | 条目 |
|---|---|
| P0 | D-5 点日期落在窗口外，图自证矛盾 |
| P1 | D-6 US_EQ 语义冲突；D-7 数字不一致；A2 未标「未验证」时的虚线规则实现方式 |
| P2 | D-8 跨年标签；D-9 缺 pending 态 |

---

## 4. 修正对照（v0.1 → v0.2，已全部应用）

| 原问题 | 修法 | 落点 |
|---|---|---|
| S-P0-1 循环依赖 | **单一日期出口**：`cycle_predict.json` **只写相对锚的月数** `residual_months`，**不写任何日历日期**；`cycle_forecast` v1.2 读月数 + realtime anchor，组装 `windows[].point_est/ci50/ci90/quarter_table`。依赖链成为 `realtime → predict → forecast → 前端` 单向 | SPEC §4 / §4.2；架构图 §1；数据图 §2 |
| S-P0-2 KM 样本口径 | 明确：**估计样本只含 in_sample 内已结束段**；当前段只作查询点 `e`，不入 `S(·)`；新增 `censored_count` 披露 | SPEC §3.1 / §3.2 |
| S-P0-3 tilt 符号 | 改为 `tilt = w_eff × (delta_target − delta_current)`，`w_eff = p_turn(12m)`；`p_turn(12m) < 0.20` → 直接「维持」 | SPEC §3.6 |
| S-P0-4 康波入配比 | tilt **只取 `counts_weight=true` 的 matrix 行**，`kondratieff.*` 行强制排除并写 `excluded_rows` | SPEC §3.6 + P-AC17 |
| S-P0-5 门槛不可达 | 方向概率 `validated` 改为 `n ≥ 6 且覆盖 ≥ 25 年且 q < 0.10 且 skill > 0.05`；`n < 3` → `insufficient` | SPEC §3.4 / §5.2 |
| S-P0-6 日期区间冲突 | 新增一致性条款：`point_est` 必须夹在 `windows[].from/to` 内；越界则 `status="consistency_violation"`、取夹值、tier 降一级并披露 | SPEC §3.2 + P-AC16 |
| S-P1-1 过去日期 | 新增 `status ∈ {scheduled, pending_confirmation, consistency_violation}` | SPEC §4 |
| S-P1-2 概率同源 | `p_turn_in_12m` 由同一 `S(t\|e)` 派生，单测断言与季度表累计一致 | SPEC §3.3 + F7 |
| S-P1-3 多驱动 | `driver` 改为数组 | SPEC §4 |
| S-P1-4 tier 优先级 | `tier = min(门槛 tier, 降级 tier)`，公式写死 | SPEC §5.3 |
| S-P1-5 warnings 枚举 | 给定闭集 | SPEC §4.1 |
| D-1/D-3 | 图与 SPEC 同步改为单向依赖 | 架构图 / 数据图 |
| D-5 | 前端示例改为点日期 **2028-09**（落在 2028-03→2031-01 内），置信带同步 | 前端图 A2 |
| D-6 | `US_EQ` 改为「维持 · 无方向信号」，去掉 insufficient 徽标；`BOND` 保留 insufficient | 前端图 A3 |
| D-7 | 热力累计与 12 个月概率统一为 **31%** | 前端图 A2 + SPEC 示例 |
| D-8 | 热力表加年份分组表头 | 前端图 A2 |
| D-9 | 新增「待确认」态到 M0-D | 前端图 M0-D |

---

## 5. 判决

- **v0.1：不通过**（P0×6 阻断）。
- **v0.2（修正后）：CONDITIONAL PASS** —— 允许进入 Plan，但 Plan 的 V1 必须先落 3 项机器门禁：`date_single_exit`（P-AC15）、`tilt_formula`（P-AC18）、`counts_weight_filter`（P-AC17）。
- 遗留到 Plan 阶段：`magnitude` 是否加均值、季度表最长覆盖、`switch_nodes` 条数上限。
