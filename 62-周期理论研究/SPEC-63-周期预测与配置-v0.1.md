# SPEC：周期预测与配置（Cycle Predict & Allocation）v0.2

> **v0.4 实测修正（2026-12-21，转折链跑通 + 回测后回填；改的是口径实现，不改用户已签决策 P1–P4）**
> 1. **§3.1 事件定义改为「确认转折事件间隔」**：`phase_path` 里 2–5 月的四象限抖动段是噪音（`confirmed=false`），若按「段长」取样本，噪音月被整体丢弃 → 时长短、样本少（实测 in_sample 只剩 10 段、上限 21 月，而当前段已 31 月 → `km_beyond_support`，日期出不来）。改口径：**事件 = confirmed 段起点；时长 = 相邻事件起点之差**（噪音月仍计入时长），与回测同一目标量。
> 2. **§2.3 估计窗口**：holdout 由滚动回测一次性评估后，生产端用**全历史**已观测事件间隔估计（回测每月只用 ≤t 数据，故评估本身无前视）。实测 n=18，支撑上限 64 月，当前 e=31 落在支撑内。
> 3. **§3.2 `residual_months` 语义固定为「自 as_of 起的剩余月数」**，故 §4.2 的组装式修正为 `point_est = phase_since + elapsed_months + residual.p50`（原式漏加 elapsed，会让日期整体提前 elapsed 个月）；季度表同理 `anchor + elapsed + 3(q+1)`。
> 4. **§5.3 降级下限偏离**：`insufficient` 只保留给「样本不足 / 超支撑」这类**无数字可出**的情形；`disagreement_high` 等质量降级只把 `validated` 压到 `experimental`（下限），**不删数字**（依据用户决策 P3「未验证仍可展示但必须标注」；否则 F3 会让口径分歧直接吞掉日期）。
> 5. **§5.1 回测已执行**（`40/docs/BACKTEST-63-cycle-predict-holdout.{json,md}`）：holdout 2015-01→2026-12，逐月 112 观测 / 6 个有效 episode → `coverage_50=0.455`、`coverage_90=0.714`、`MAE=12.27 月`、`brier_skill=−0.586`。结论：**区间可用（50% 带校准良好），12 月转折概率不可用（劣于无条件基率）** → `tier_by_layer.kitchin=insufficient`（`tier_reason=brier_skill_negative`），数字仍展示并强制标注。

> 状态：**draft v0.3**（v0.1 经 [REVIEW-63](./docs/REVIEW-63-周期预测与配置-v0.1.md) 自查 P0×6 / P1×5 / P2×3，v0.2 已全修，判决 CONDITIONAL PASS；**v0.3 修正三处与实测产物不符的设计：①§3.1 拐点来源——`quadrant_path` 是 `cycle_realtime.py:302` 的函数，其 `switches` 当前被丢弃、未落盘（`path, since_idx, _`），本版改为「由 realtime 落盘 `phase_path[]`，predict 只读」；②§3.6 tilt 由「单层」泛化为「merrill/juglar/kitchin 三组共 10 行 `counts_weight=true`」；③新增 BBQ 月度确认参数与小样本措辞纪律（依据 [RESEARCH-64c](./docs/RESEARCH-64c-analog-ensemble成熟做法-v0.1.md)）**）
> 日期：2026-12-21　**定义**：62-周期理论研究　**实现**：40-周期神经网络系统　**展示**：3.1-FRONTEND　**调度**：deploy/systemd
> 上游：[SPEC-62-周期实时引擎 v0.3.2](./SPEC-62-周期实时引擎-v0.1.md)（相位原料）、[SPEC-62-周期预测引擎 v0.2](./SPEC-62-周期预测引擎-v0.1.md)（窗口 SOT）、[SPEC-62-周期资产配置表 v0.1.2](./SPEC-62-周期资产配置表-v0.1.md)（相位→delta 矩阵）
> 一句话：**在既有「相位 + 窗口」之上补出可证伪的预测层——转折日期分布、分季度转折概率、资产方向概率、相位切换节点、配置倾斜档位；全部带样本量与验证分级，全部可回测。日期仍只有一个出口（forecast）。**

---

## 〇 · 为什么重开这一版（用户 2026-12-21 指令）

用户原话：「**前端不需要展示那么复杂**，另外，**需要周期引擎就是要具备预测能力**，重开 Spec 补齐，然后设计前端。」

### 0.1 既有能力缺口（已核实）

| # | 缺口 | 现行口径 | 实测证据 |
|---|---|---|---|
| G1 | **不给日期** | `capability.point_turn="unavailable"`；窗口只给 `from/to` 区间 | `cycle_forecast.json#windows[3]` = `2028-03 → 2031-01`，34 个月宽 |
| G2 | **不给概率** | 窗口无 `p_turn`、无分季度表 | `windows[]` 无任何概率字段 |
| G3 | **不给方向** | `direction` 恒 `null`、`direction_vote="forbidden"` | `cycle_realtime.json#capability.direction="forbidden"` |
| G4 | **不给配置倾斜** | `allocation_driven="forbidden"`；`asset_alloc.py` 零改动 | `allocation_plan.json` 只吃「当期相位」，不吃「即将切换」 |
| G5 | **前端过重** | 首屏 M0-A + M0-1…M0-9 十段明细 | 用户明确「不需要展示那么复杂」 |

### 0.2 用户决策（2026-12-21，本轮已签署）

| # | 决策 | 采纳口径 |
|---|---|---|
| P1 | **预测形态全要** | 概率区间 + 单点日期&置信带 + 分季度转折概率表 + 方向概率 + 资产切换与操作建议 |
| P2 | **预测对象全要** | 相位转折时点、资产配置倾斜、资产收益方向/幅度、资产周期切换节点 |
| P3 | **`point_turn` 全面放开** | 不设「未过回测禁止出日期」硬闸；改为**验证分级徽标**（`validated`/`experimental`/`insufficient`），未验证仍可展示但必须标注 |
| P4 | **前端「首屏三段 + 明细全折叠」** | 首屏：四周期位置带 / 预测时间轴（点日期+带+季度概率）/ 配置倾斜条；M0-1…M0-9 与 M2 总表进「审计」折叠区 |

### 0.3 与既有红线的取舍（**显式 supersede**）

| 旧条款 | 出处 | 本 SPEC 处置 |
|---|---|---|
| `capability.point_turn = "unavailable"` | cycle_realtime.json / SPEC-62 realtime §一 | **不再约束本层**。`cycle_realtime.json` 不改（只产原料）；点日期由 `cycle_forecast` v1.2 出口 |
| `direction` 恒 `null` | SPEC-62 realtime/forecast | **旧字段原样保留**（下游零破坏）；方向由**新字段** `direction_probability` 承载 |
| `allocation_driven = "forbidden"` | SPEC-62 realtime §一 | **有条件放开**：只产 `allocation_tilt` 建议产物，**不写回** `allocation_plan.json`，`asset_alloc.py` 仍零改动 |
| 禁词正则 `point_date\|target_price\|expected_return\|next_turn\|position_pct` | SPEC-62 realtime S-AC15 | **按产物分治**：旧正则只作用于 `cycle_realtime.json`/`cycle_forecast.json` 的旧字段；`cycle_predict.json` 用新正则（§6.2） |
| 窗口日期唯一出口 `cycle_forecast` | SPEC-62 realtime Q1 / E-AC15 | **继续有效且扩展到预测日期**：见 §4.3 单向依赖链 |

**单向依赖链（v0.2 硬约束，替代 v0.1 的循环）**

```
cycle_realtime.json ──phase/elapsed──▶ cycle_predict.json ──residual_months/tier──▶ cycle_forecast.json#windows[]  ──▶ 前端
（相位原料，无日期）                    （分布与月数，无日历日期）                   （唯一日期出口：point_est/ci/quarter_table）
```

---

## 一 · 能力边界

| 能力 | 本引擎 | 说明 |
|---|---|---|
| 转折日期点估计 + 置信带 | ✅ | KM 条件生存；**日历日期由 forecast 组装** |
| 分季度转折概率表 | ✅ | 条件生存差分；8–12 个季度；**日历键由 forecast 组装** |
| 资产方向概率 | ⚠️ 分级 | 仅序列覆盖够长的类可 `validated`；无总收益序列 `insufficient` |
| 资产收益幅度分位 | ✅ | p25/p50/p75（不分方向），样本数披露 |
| 相位切换节点 | ✅ | 转移矩阵 + 切换后 H 月统计 |
| 配置倾斜档位 | ✅ | 复用 `matrix` 中 **`counts_weight=true`** 的行，不新造规则 |
| 写回 `allocation_plan.json` / 改 `asset_alloc.py` | ❌ 禁止 | 只产建议产物 |
| 具体价位 / 目标价 / 止损价 | ❌ 永久禁止 | — |
| 杠杆 / 借币 / 逐笔买卖点 / 账户仓位百分比 | ❌ 永久禁止 | 只出「倾斜方向 + pp 区间 + 触发/失效观测项」 |
| 康波自算相位/概率 | ❌ 永久禁止 | 只读 `theory_contract#phase_table`（C 级） |
| 库兹涅茨点日期 | ❌ 本轮禁止 | `display_only`（SPEC-62 Q3） |

**「操作建议」的合法定义**：只允许 `action`（增持/减持/维持）+ `grade`（−2…+2）+ `pp_range`（相对 SAA 的百分点区间）+ `confirm/invalidate_observations`。不允许价格、数量、杠杆、时点指令、收益承诺。

---

## 二 · 输入（只读；实测 2026-12-21）

### 2.1 既有产物

| 来源 | 用途 | 关键字段 |
|---|---|---|
| `40/cycle_realtime.json` | 当期相位、已持续月数、三跑灵敏度、watchlist | `layers.<l>.phase / phase_since / elapsed_months / sensitivity / turn_window` |
| `40/theory_cycle.json` | 历史拐点、投影窗口 | `cycles.<l>.turning_point / projection.window` |
| `40/allocation_plan.json` | SAA 基准 + 相位 delta 矩阵 + 约束 | `target`、`matrix.rows[]`、`constraints`、`band`、`turnover` |

> `cycle_forecast.json` **不是**本引擎输入（避免循环依赖），只作为下游消费者。

### 2.2 数据源（`19-数据访问层/data/dreambuddy_core.db` → `mm_metrics`，只读）

序列定位：`source='fred' AND sub_category=<ticker> AND metric_name='value'`；参考行判定沿用 SPEC-62 §2.4，直接 `import cycle_realtime_core`，**不重复实现**。

**资产收益序列可用性矩阵（实测，决定 §5 分级）**

| 资产类 | 代理序列 | 覆盖 | 行数 | 可否做方向概率 |
|---|---|---|---|---|
| US_EQ | `NASDAQCOM`（主）/ `SP500`（对照） | 1962→2026-12 / 2016-11→ | 14894 / 3350 | ✅ 主序列够长 |
| COMM | `DCOILWTICO` | 1986→2026-12 | 10373 | ✅ |
| GOLD | `yfinance GC=F` | 约 3 年 | ~764 | ⚠️ 仅 `experimental` |
| CRYPTO | `yfinance BTC-USD` / `okx BTC` | 约 3 年 | ~764 / 1152 | ⚠️ 仅 `experimental` |
| BOND | **无总收益序列**（只有 `DFII10`/`T10Y2Y` 收益率） | — | — | ❌ `insufficient` |
| CN_EQ / US_SEC | **无代理** | — | — | ❌ `insufficient` |
| CASH | 不适用 | — | — | — 恒「无方向」 |

> 硬规则：**不得**用收益率序列冒充债券总收益；**不得**用 3 年序列估 10 年周期方向并标 `validated`。

### 2.3 样本切分（沿用 SPEC-62 Q4）

```
in_sample   kitchin 2000-01:2014-12 ｜ juglar 1947-01:2014-12（季频）
holdout     2015-01:2026-06（只评估一次，评估后冻结）
```

---

## 三 · 方法

### 3.1 相位段样本（唯一证据基座）

```
每层 in_sample 波段（与 SPEC-62 §3.2 同一 j、同一 wavelet）
 → 拐点：kitchin 用 quadrant_path() 的 switches（cycle_realtime.py:302，confirm_n=2 已在 params）
        juglar 用 bry_boschan(detail, min_sep)
        （禁止第三套拐点检测）
 → 相位段 = 相邻拐点区间；段长 T_i（月）
 → 过滤：T_i < 最短相位（kitchin 6 / juglar 18 月）→ 与相邻段合并（噪音段不单独计样本）
 → 估计样本 S(·) 只含 in_sample 内「已结束」的段
 → 当前段（as_of 所在、未结束）不入估计，只作查询点 e
 → 输出 episode 清单 + censored_count（in_sample 末端的右删失段数）
```

> **v0.3 实测修正（必须先做）**：`quadrant_path()` 虽已返回 `switches: list[(idx, phase)]`，但调用方 `kitchin_phase()` 用 `path, since_idx, _` **把 switches 丢弃了**，产物 `cycle_realtime.json#layers.kitchin` 只有 `phase / phase_since / sensitivity / span`，**没有任何段落历史**。因此本 SPEC 不能假设 `quadrant_path` 可直接消费。
>
> **处置（加性、不破坏下游）**：在 `cycle_realtime.json#layers.kitchin` 新增字段
> ```json
> "phase_path": [
>   {"phase": "passive_destock", "from_month": "2019-03", "to_month": "2020-06", "months": 15, "confirmed": true, "closed": true},
>   {"phase": "active_restock",   "from_month": "2024-05", "to_month": null,      "months": 31, "confirmed": true, "closed": false}
> ]
> ```
> 由 `cycle_realtime.py` 内部生成（`switches` + `labels` 直接可转），`cycle_predict` **只读**该字段。`phase_path` 属加性字段，`cycle_realtime.json` 的禁词正则与 E-AC 不受影响（沿用 `phase_since` 同款日历格式）。

> **BBQ 确认参数（v0.3 新增，禁止搬季度口径）**：月度数据的标准取值是 `min_phase_length = 6`（库兹涅茨/朱格拉按周期长度同比例放大）、`min_cycle_length = 15`、`max_cycles_K = 5`；**不得**沿用季度数据的 `min_phase=2 / min_cycle=5`（会把噪音当拐点）。基钦的 `confirm_n=2` 是四象限翻转确认，与 BBQ 的持续期约束是两件事，二者都保留、不互相替代。

> **为什么当前段不入估计**（REVIEW S-P0-2）：若当前段进入 `S(·)`，就是用「自己还没结束」这一事实去估计自己的结束时间，构成循环论证，且会让 `S(e)` 分母随样本增长而漂移。

### 3.2 转折分布：Kaplan–Meier 条件生存

```
S(t)          = KM 估计（已结束段，含右删失处理）
查询点 e      = layers.<l>.elapsed_months
S(t|e)        = S(t)/S(e)，t ≥ e
residual p50  = argmin_t |S(t|e) − 0.5|
residual p25/p75 = S⁻¹(0.75|e) / S⁻¹(0.25|e)
residual p05/p95 = S⁻¹(0.95|e) / S⁻¹(0.05|e)
输出          = turn.residual_months = {p05,p25,p50,p75,p95}   ← 只出月数，不出日历
```

**三口径分歧披露（硬规则）**

| 口径 | 来源 | 参与方式 |
|---|---|---|
| A `km` | 本节 | 决定 `p50` |
| B `circular_residual` | `layers.<l>.turn_window.composed`（既有圆周残余） | 只做分歧计算，不改结论 |
| C `sensitivity_span` | `layers.<l>.sensitivity.{A,B,C}` 的 `phase_since` 跨度 | 只做分歧计算 |

`disagreement_months = max − min`（三口径 p50）。若 `> 0.5 × residual_p50` → **tier 降一级** + `warnings += "disagreement_high"`。

### 3.3 分季度概率（同源派生）

```
e_q       = 该季度末相对 anchor 的月数（anchor = phase_since）
p_turn(q) = S(e_q−1|e) − S(e_q|e)
cum_p(q)  = 1 − S(e_q|e)
p_turn_in_12m = 1 − S(e+12|e)        ← 必须与季度表同源
```

**一致性断言（REVIEW S-P1-2）**：`|p_turn_in_12m − Σ_{q 覆盖未来 12 个月} p_turn(q)| ≤ 0.02`，单测强制。

季度键 `YYYY-Qn` 的**日历化**由 forecast 完成（§4.2）；本层只产 `quarter_offset`（相对 anchor 的季度序号）与概率。

### 3.4 资产方向概率与幅度

```
资产类 a、层 l、持有期 H ∈ {3,6,12} 月：
  样本 = 历史 episode 内「相位进入后 H 月」的 log 收益；每个 episode 只用一次（不重叠）
  n     = 有效 episode 数（≤ episode 总数）
  p_up  = Beta(1+k, 1+n−k) 后验均值；ci80 = Beta 分位 [0.1, 0.9]
  幅度  = 经验分位 p25/p50/p75（全样本，不分方向）
  tier  : n ≥ 6 且覆盖 ≥ 25 年 → 候选 validated（还须 §5.2 全部达标）
          n ≥ 3 且覆盖 ≥ 10 年 → experimental
          n < 3                → insufficient（只出幅度，不出 p_up）
```

**多重比较**：8 类 × 3 层 × 3 期限 → 报 Benjamini–Hochberg q 值；`validated` 要求 `q < 0.10`。

**小样本措辞纪律（v0.3 新增，硬约束）**：`n < 15` 时，字段名可以仍叫 `p_up`，但**产物文案与前端标签禁止**出现「概率 / 置信度 / 胜率」，必须显示为「案例占比（n=6）」；`ci80` 必须标注 `interpretation="后验区间，基于 n=6 个不重叠 episode，非频率派置信区间"`。依据：[RESEARCH-64c](./docs/RESEARCH-64c-analog-ensemble成熟做法-v0.1.md) §4 —— 8 个成员的集成离散度不能当置信区间，spread 与真实误差的相关性在如此小的成员数下不成立。

> 门槛为何不设 `n ≥ 30`（REVIEW S-P0-5）：不重叠采样下每层最多 6–9 个 episode，`30` 永不可达，等于把门槛做成装饰。`n ≥ 6` 是我们真实能达到且仍有统计意义的上限，配合 `q < 0.10` 控制假阳性。

### 3.5 相位切换节点

```
转移矩阵 P(from→to) = 历史 episode 频次 / 行和（拉普拉斯平滑 α=0.5）
切换节点 = {cycle, from_phase, to_phase, residual_months, p_transition, tier}
切换后表现 = 该 to_phase 历史 H=3/6/12 月：各资产中位收益 + 胜率 + 样本数 n
historically_favored / hurt = 按中位收益排序取前/后 2 类（只列名与分位，不给价位）
```

### 3.6 配置倾斜（修正符号 + 排除不计权行 + **三层组展开**）

**v0.3 实测修正**：`allocation_plan.json#matrix.rows` 共 14 行，`counts_weight=true` 的是 **10 行、三组**（不是只有基钦）：

| 组 | 行 | counts_weight |
|---|---|---|
| `merrill` | recovery / overheat / stagflation / reflation | ✅ 4 |
| `juglar` | expansion / contraction | ✅ 2 |
| `kitchin` | active_restock / passive_restock / passive_destock / active_destock | ✅ 4 |
| `kondratieff` | prosperity / recession / depression / recovery | ❌ 4（`excluded_rows`） |

```
输入：allocation_plan.json#target、matrix.rows（仅 counts_weight=true）、
      predictions.<g>.phase_now、symbol 目标相位、p_turn_g(12m)

对每个组 g ∈ {merrill, juglar, kitchin}：
  w_eff_g    = p_turn_g(12m)                    ← merrill 用象限转移矩阵，juglar/kitchin 用 KM
  delta_cur_g= g 组「当前相位」行的 delta（pp）
  delta_tgt_g= g 组「下一相位」行的 delta（pp）
  tilt_g     = w_eff_g × (delta_tgt_g − delta_cur_g)     ← REVIEW S-P0-3 修正

tilt(asset) = Σ_g tilt_g(asset)                 ← 三组叠加（组间不加权，避免再发明系数）
若全部 w_eff_g < 0.20 → 全部 action="maintain", grade=0

排除：rows 中 counts_weight=false（kondratieff.*，evidence C）→ 写 excluded_rows（必须 4 行全覆盖）
档位：|tilt| < 1pp → 维持；1–2pp → ±1 档；> 2pp → ±2 档
约束：单类 |tilt| ≤ 3pp；总换手 ≤ 10pp/季；CASH 下限 8pp；budget_neutral=absolute_pp
```

**预算中性投影（v0.4 补齐，2026-12-22 用户裁决：CASH 吸收差额）**

matrix 行的 `delta` 本身不是零和（kitchin 当前行合计 +1、目标行合计 +7，条件差 −6pp），
若直接 `tilt = w_eff × 条件差`，则 `Σtilt` 系统性偏离 0，倾斜后配置合计 ≠ 100%。因此定稿顺序为：

```
① conditional_raw = delta_tgt − delta_cur
② conditional     = project_tilt_cash(conditional_raw)   # CASH -= Σconditional_raw → Σconditional = 0
③ tilt            = w_eff × conditional
④ tilt            = clamp_tilt_cash(tilt)                # 单类 |tilt| ≤ 3pp，超顶回填 CASH
⑤ 舍入到 3 位小数，再把舍入尾差收回 CASH → 输出 Σtilt 精确为 0
```

- **为什么是 CASH 吸收而不是等额分摊**：等额分摊（`Δ − mean(Δ)`）会把「降风险资产、加现金」的轮动信号
  按 8 类均摊稀释（实测 w_eff=0.3333 时最大 |tilt| 从 2.67pp 掉到 0.92pp，全部跌破 1pp 档位阈值 → 全表维持，
  信号被抹平）。CASH 是残差/融资资产，差额与超顶都应由它承接；CASH 不在资产集时才退化为等额分摊。
- 产物新增 `allocation_tilt.budget_neutral_method="cash_absorb"`、`tilt_sum_pp`、`conditional_raw`（投影前，
  供审计）；`conditional_view` 改为**投影后**口径（即实际参与 tilt 的值）。
- 验收：`abs(Σ tilt_pp) < 1e-9`（3 位小数定稿后精确为 0）；`Σ|tilt_pp| ≤ 10`；单类 `|tilt_pp| ≤ 3`；
  `target.CASH + tilt_pp(CASH) ≥ cash_floor`。单测 `tests/test_cycle_predict_tilt_budget.py`。
输出：action / grade / pp_range / driver[]（**必须逐组列出三组各自贡献**）/ confirm_obs / invalidate_obs
```

> **为什么必须三组叠加**：`allocation_plan.json` 的 `raw_delta` 本来就是 `lambda × Σ_g delta_g`（`asset_alloc.py:153-226`）。若 tilt 只算基钦一组，就与 SAA 的构造口径不一致——会出现「SAA 认为滞胀要减股票、tilt 却说加股票」而不自知。`driver[]` 逐组列出，才能看清是哪个周期在推动。

**零写回**：`allocation_plan.json` 与 `asset_alloc.py` **零改动**；`applied` 恒 `false`。

---

## 四 · 产物契约

### 4.1 `cycle_predict.v1`（**不含任何日历日期**）

落盘：`40-周期神经网络系统/cycle_predict.json`　schema：`62-周期理论研究/schemas/cycle_predict.v1.schema.json`

```json
{
  "schema": "cycle_predict.v1",
  "engine_version": "cycle_predict.v1.0",
  "params_version": "cycle_predict_params.v1",
  "generated_at": "2026-12-21T00:00:00+00:00",
  "as_of_month": "2026-12",
  "data_cutoff": "2026-10",
  "mode": "live",
  "status": "ok",
  "input_fingerprint": "sha256:...",
  "capability": {
    "point_turn_distribution": "available",
    "turn_probability": "available",
    "direction_probability": "partial",
    "asset_switch": "available",
    "allocation_tilt": "available",
    "target_price": "forbidden",
    "trade_instruction": "forbidden",
    "kondratieff_selfcomputed": "forbidden"
  },
  "validation": {
    "holdout_window": "2015-01:2026-06",
    "evaluated_at": null,
    "metrics": {
      "kitchin": { "coverage_50": null, "coverage_90": null, "brier_skill": null, "mae_months": null, "n_episodes": 6, "censored_count": 1 }
    },
    "tier_by_layer": { "kitchin": "experimental", "juglar": "experimental", "kuznets": "insufficient", "kondratieff": "insufficient" }
  },
  "predictions": {
    "kitchin": {
      "phase_now": "active_restock",
      "phase_since": "2024-05",
      "elapsed_months": 31,
      "turn": {
        "next_phase": "passive_restock",
        "residual_months": { "p05": 10, "p25": 16, "p50": 22, "p75": 34, "p95": 55 },
        "method": "km_conditional",
        "n_episodes": 6,
        "censored_count": 1,
        "tier": "experimental",
        "disagreement_months": 18,
        "warnings": ["disagreement_high"]
      },
      "probability": {
        "quarter_offset": [
          { "q": 0, "p_turn": 0.03, "cum_p_turn": 0.03 },
          { "q": 1, "p_turn": 0.04, "cum_p_turn": 0.07 }
        ],
        "p_turn_in_12m": 0.31,
        "hazard": { "h3": 0.06, "h6": 0.14, "h12": 0.31 }
      }
    }
  },
  "asset_view": {
    "US_EQ": {
      "proxy_series": "NASDAQCOM",
      "coverage_years": 64,
      "direction": {
        "h12": { "p_up": 0.71, "ci80": [0.55, 0.84], "n": 6, "q_value": 0.09, "tier": "experimental" }
      },
      "magnitude": { "h6": { "p25": -0.04, "p50": 0.05, "p75": 0.14, "n": 6 } },
      "driver": [ { "cycle": "kitchin", "phase": "active_restock", "weight": 0.7 } ]
    },
    "BOND": {
      "proxy_series": null, "coverage_years": 0,
      "direction": null, "magnitude": null,
      "driver": [ { "cycle": "juglar", "phase": "contraction", "weight": 1.0 } ],
      "tier": "insufficient", "reason": "no_total_return_series"
    }
  },
  "switch_nodes": [
    {
      "cycle": "kitchin", "from_phase": "active_restock", "to_phase": "passive_restock",
      "residual_months": { "p50": 22 }, "p_transition": 0.83, "tier": "experimental",
      "post_switch": { "h6": { "GOLD": { "median": 0.06, "win_rate": 0.60, "n": 5 } } },
      "historically_favored": ["GOLD", "CASH"], "historically_hurt": ["CRYPTO", "COMM"]
    }
  ],
  "allocation_tilt": {
    "base_ref": "allocation_plan.json#target",
    "base_as_of": "2026-Q4",
    "w_eff": 0.31,
    "excluded_rows": ["kondratieff.prosperity", "kondratieff.recession", "kondratieff.depression"],
    "tilt": [
      {
        "asset": "GOLD", "action": "overweight", "grade": 1, "pp_range": [1.0, 2.5],
        "driver": [ { "cycle": "juglar", "phase": "contraction", "weight": 0.6 },
                    { "cycle": "kitchin", "phase": "passive_restock", "weight": 0.4 } ],
        "confidence": "low", "tier": "experimental",
        "confirm_observations": ["W1"], "invalidate_observations": ["W2"]
      }
    ],
    "constraints": { "max_single_tilt_pp": 3.0, "max_total_turnover_pp": 10.0, "cash_floor_pp": 8.0, "budget_neutral": "absolute_pp" },
    "applied": false
  },
  "quality": { "episodes_by_layer": { "kitchin": 6, "juglar": 8 }, "warnings": [] },
  "data_gaps": [],
  "disclaimer": "预测为概率陈述，非交易指令；tier=experimental 表示未通过 holdout 门槛，仅供参考；不构成投资建议"
}
```

### 4.2 `cycle_forecast` v1.1 → v1.2（**日期出口在这里**，仅加性）

| 字段 | 类型 | 组装规则 |
|---|---|---|
| `windows[].point_est` | `YYYY-MM` | `phase_since + residual_months.p50`，**夹在 `from/to` 内** |
| `windows[].ci50 / ci90` | `[YYYY-MM, YYYY-MM]` | `phase_since + p25/p75` / `p05/p95`，同样夹在 `from/to` 内 |
| `windows[].p_turn_in_12m` | number | 直引 `predictions.<l>.probability.p_turn_in_12m` |
| `windows[].quarter_table` | array | `quarter_offset` → `YYYY-Qn` 日历化 |
| `windows[].prediction_tier` | enum | `validated`/`experimental`/`insufficient` |
| `windows[].prediction_status` | enum | `scheduled` / `pending_confirmation` / `consistency_violation` |
| `windows[].prediction_ref` | string | `cycle_predict.json#predictions.<l>.turn` |

**组装铁律**

- `point_est` **必须**落 `[from, to]`；越界 → 取夹值、`prediction_status="consistency_violation"`、tier 降一级、`warnings` 披露（REVIEW S-P0-6）。
- `point_est < as_of` → `prediction_status="pending_confirmation"`（转折已过但未确认，前端显示「待确认」而非日期）。
- 无 `cycle_predict.json` 或该层 `insufficient` → 六字段全部缺省，forecast 退回 v1.1 行为。
- 其余字段与 E-AC1–17 **不动**。

### 4.3 字段铁律

| # | 规则 | 校验 |
|---|---|---|
| F1 | `cycle_predict.json` 内**禁止**出现任何 `YYYY-MM` / `YYYY-Qn` 日历串（**白名单三字段**：`as_of_month`、`data_cutoff`、`phase_since`；其余一律禁止） | 正则 + 单测 |
| F2 | `turn.residual_months` 必含 p05≤p25≤p50≤p75≤p95 | schema + 单测 |
| F3 | `tier="insufficient"` → `direction=null` 且 `residual_months=null` | 单测 |
| F4 | `allocation_tilt.applied` 恒 `false` | 单测 |
| F5 | `excluded_rows` 必须覆盖 `matrix` 中全部 `counts_weight=false` 的行 | 单测 |
| F6 | `warnings` 取值闭集：`disagreement_high` / `consistency_violation` / `censored_heavy` / `weak_band` | schema enum |
| F7 | `p_turn_in_12m` 与季度表累计差 ≤ 0.02 | 单测 |
| F8 | 单位：`pp_range` 百分点、`magnitude` log 收益小数、`residual_months` 月 | schema pattern |

---

## 五 · 回测与验证分级

### 5.1 流程（一次性）

```
1. in_sample 估 KM / Beta / 转移矩阵（参数冻结，写 params + run_hash）
2. holdout 滚动走查：每月只用 ≤t 数据重估（禁止全样本一次性拟合）
3. 评分 → 写 BACKTEST-63-cycle-predict-{in_sample,holdout}.json/.md
4. 按分数定 tier，写回 cycle_predict.validation
```

### 5.2 指标与门槛

| 指标 | 定义 | `validated` 门槛 | `experimental` 门槛 |
|---|---|---|---|
| `coverage_50` | 真值落在 ci50 的比例 | 0.40–0.60 | 0.30–0.70 |
| `coverage_90` | 真值落在 ci90 的比例 | 0.80–0.97 | 0.70–0.99 |
| `brier_skill` | 1 − Brier/Brier_基准（基准=无条件历史基率） | ≥ 0.05 | ≥ 0 |
| `mae_months` | 点估计绝对误差（月） | 只披露，不设门槛 | 同 |
| `direction_skill` | 方向 Brier skill 且 `n ≥ 6`、覆盖 ≥ 25 年、`q < 0.10` | ≥ 0.05 | ≥ 0 |
| `tilt_ir` | 倾斜组合相对 SAA 信息比率（季度不重叠） | ≥ 0.30 | ≥ 0 |

`n_episodes < 4` → **强制 `insufficient`**；`4 ≤ n_episodes < 8` → 上限 `experimental`。

### 5.3 tier 合并优先级（REVIEW S-P1-4）

```
tier_final = min( tier_门槛, tier_降级 )
降级来源：disagreement_high / consistency_violation / weak_band / censored_heavy
排序：validated > experimental > insufficient
```

### 5.4 首版预期（实测后回填，非承诺）

| 层 | 预期 tier | 依据 |
|---|---|---|
| 基钦 | `experimental` | in_sample 20 年内 switches 约 5–7 段，`n_episodes < 8` |
| 朱格拉 | `experimental` | BB 拐点约 7–9 个峰，季频密度低 |
| 库兹涅茨 | `insufficient` | `display_only`（SPEC-62 Q3） |
| 康波 | `insufficient` | 文献 `phase_table`（C 级） |

---

## 六 · 红线

### 6.1 禁止输出

| 禁项 | 说明 |
|---|---|
| `target_price` / 入场价 / 止损价 | 任何形式的价格数字 |
| 杠杆 / 借币 / 逐笔买卖点 | 交易执行层 |
| 账户仓位百分比（`position_pct`） | 只允许相对 SAA 的 pp 偏离 |
| 收益承诺 / 年化预期 | `magnitude` 只能是历史分位且带 `n` |
| 康波自算相位或概率 | 只读契约 |
| 写回 `allocation_plan.json` / 改 `asset_alloc.py` | `applied=false` 恒真 |

### 6.2 机器校验正则（仅作用于 `cycle_predict.json`）

```
forbidden_keys = target_price|entry_price|exit_price|stop_loss|take_profit|leverage|position_pct|position_size
forbidden_calendar = \b(19|20)\d{2}-(0[1-9]|1[0-2])\b   # 仅允许出现在 phase_since / as_of_month
```

旧正则继续只作用于 `cycle_realtime.json` / `cycle_forecast.json` 的旧字段。

### 6.3 免责（产物 + 前端双写）

> 预测为概率陈述，非交易指令；`tier=experimental` 表示未通过 holdout 门槛，仅供参考；`insufficient` 不出数字。所有比例为相对 SAA 的偏离建议，不构成投资建议。

---

## 七 · 降级路径

| 触发 | 降级 |
|---|---|
| 某层 `n_episodes < 4` | `tier=insufficient`，`turn=null`，前端「样本不足，不出预测」 |
| 资产无总收益序列 | `direction=null`、`tier=insufficient`，前端灰显「无代理序列」 |
| `band_share < 阈值`（SPEC-62 标定） | `weak_band=true` → tier 降一级 |
| 三口径 `disagreement_months > 0.5×` | tier 降一级 + `warnings` |
| `point_est` 越出 `windows` 区间 | 夹值 + `consistency_violation` + tier 降一级 |
| `point_est < as_of` | `pending_confirmation` |
| `cycle_realtime.json` 缺失/过期 > 1 月 | `status="degraded"`，不出预测，只保留方向概率 |
| holdout 未跑 | `evaluated_at=null`，全层上限 `experimental`，前端「未验证」徽标 |

---

## 八 · 验收标准（P-AC）

| # | 断言 |
|---|---|
| P-AC1 | 产物通过 schema 校验，F1–F8 全绿 |
| P-AC2 | episode 段长来自 `cycle_realtime_core` / `bry_boschan`，无第三套拐点检测 |
| P-AC3 | `insufficient` 时 `residual_months`/`direction` 为 `null` |
| P-AC4 | `quarter_offset` ≥ 8 行，`cum_p_turn` 单调不减 |
| P-AC5 | 三口径分歧显式计算，超阈 tier 降级 |
| P-AC6 | 方向概率带 `n/ci80/q_value/tier`，BH 校正后 `validated` 要求 `q<0.10` |
| P-AC7 | 无代理序列的资产 `direction=null` 且 `tier=insufficient` |
| P-AC8 | `applied=false`；`allocation_plan.json` 与 `asset_alloc.py` 哈希与签署前一致 |
| P-AC9 | 禁词正则（§6.2）0 命中 |
| P-AC10 | holdout 只评估一次，同 `params_version` 再跑 no-op |
| P-AC11 | forecast v1.2 缺 `cycle_predict.json` 时退回 v1.1 行为 |
| P-AC12 | 前端首屏无 M0-1…M0-9 明细（全在 `<details>` 内） |
| P-AC13 | 前端零重算：源码 grep 无日期加减 / 比例乘法 / 单位换算 |
| P-AC14 | 每个预测数字带 tier 徽标；`insufficient` 不渲染数字 |
| **P-AC15** | **日期单一出口**：`cycle_predict.json` 无日历串（F1），全部日期在 `cycle_forecast.windows[]` |
| **P-AC16** | `point_est ∈ [from, to]`，越界则夹值并标 `consistency_violation` |
| **P-AC17** | `excluded_rows` 覆盖全部 `counts_weight=false` 行；tilt 计算只用 `counts_weight=true` |
| **P-AC18** | `tilt = w_eff × (delta_tgt − delta_cur)`，`w_eff<0.20` 时全部 `maintain` |
| **P-AC19** | `p_turn_in_12m` 与季度表累计差 ≤ 0.02 |
| **P-AC20** | episode 段落来自 `cycle_realtime.json#layers.kitchin.phase_path[]`（加性字段），`cycle_predict` 内**不得**再调用 `quadrant_path()` 或任何第三种拐点检测（grep 断言） |
| **P-AC21** | `allocation_tilt` 必须三组（merrill/juglar/kitchin）展开，`driver[]` 逐组列出；`excluded_rows` 恰为 4 条 `kondratieff.*` |
| **P-AC22** | `n < 15` 时产物与前端文案 0 命中「概率 / 置信度 / 胜率」正则；`ci80` 带 `interpretation` 字段 |

---

## 九 · 交付物与落盘

| 类型 | 路径 |
|---|---|
| 定义 | 本文件 |
| Schema | `62-周期理论研究/schemas/cycle_predict.v1.schema.json` |
| Params | `40-周期神经网络系统/config/cycle_predict_params.json` |
| 引擎 | `40-周期神经网络系统/scripts/cycle_predict.py` |
| 共享核心 | `40-周期神经网络系统/scripts/cycle_predict_core.py`（KM / Beta / BH / 转移矩阵） |
| 产物 | `40-周期神经网络系统/cycle_predict.json`、`cycle_forecast.json`（v1.2 加性） |
| 回测 | `40-周期神经网络系统/docs/BACKTEST-63-cycle-predict-{in_sample,holdout}.{json,md}` |
| 三图 | `62-周期理论研究/docs/DESIGN-63-cycle-predict-{arch,data,frontend}.{md,html}` |
| 评审 | `62-周期理论研究/docs/REVIEW-63-周期预测与配置-v0.1.md` |
| 前端 | `3.1-FRONTEND` curves 页首屏三段（`#realtime`），明细全折叠 |

---

## 十 · 未决问题（进 Plan 前必须答）

| # | 问题 | 影响 |
|---|---|---|
| U1 | 基钦四象限是否恒为 `active_restock → passive_restock → active_destock → passive_destock`？历史有无跳相 | 影响 `switch_nodes` 与 `p_transition` |
| U2 | 资产类 ↔ 代理序列映射表由谁签署（本 SPEC 暂定 §2.2） | 影响方向概率覆盖 |
| U3 | `tilt` 的上位消费者是谁？是否需先与 14-V15 / 23-四层闭环对齐口径 | 影响是否越界 |
| U4 | 前端 A3 是显示「相对 SAA 的倾斜」还是「绝对比例」 | 影响是否触碰 `asset_alloc` 边界 |
| U5 | `forecast` 组装日期时，`anchor` 取 `phase_since` 还是 `as_of`（legacy 行为） | 决定 `point_est` 是否整体平移 |
