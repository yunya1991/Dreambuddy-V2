# SPEC: 周期三线视图（理论 / 实际 / 校正预测）与跨周期嵌套校正

> 版本：**v0.4.3**（v0.4.2 + [AUDIT](./docs/AUDIT-62-三线-黑子-配置-对齐评估-v0.1.md) 对齐澄清：p1b 改造归属、三线位于 curves 内、新增 AC24；**机制与 AC1–AC23 未变**）（v0.4.1 + 复审 N1–N3 快修；三线核心机制与 AC1–AC20 未变）
> 日期：2026-12-19
> 状态：**定稿（可开工）** — 复审 3 轮通过（v0.3 轻量 / v0.4.1 / 本轮 N1–N3 已修），见 [REVIEW v0.4.1](./docs/REVIEW-SPEC-62-理论实际校正三线-v0.4.1.md)
> 前置：[RESEARCH-理论实际校正三线-v0.1.md](./docs/RESEARCH-理论实际校正三线-v0.1.md)、[RESEARCH-62-天文周期与经济周期对齐-v0.1.md](./docs/RESEARCH-62-天文周期与经济周期对齐-v0.1.md)、[REVIEW v0.1](./docs/REVIEW-SPEC-62-理论实际校正三线-v0.1.md)、[REVIEW v0.2](./docs/REVIEW-SPEC-62-理论实际校正三线-v0.2.md)、[REVIEW v0.3](./docs/REVIEW-SPEC-62-理论实际校正三线-v0.3.md)、[REVIEW v0.4](./docs/REVIEW-SPEC-62-理论实际校正三线-v0.4.md)
> 关联：[SPEC-62-周期理论研究.md](./SPEC-62-周期理论研究.md)、[SPEC-62-减半实际偏差与校准-v0.1.md](./SPEC-62-减半实际偏差与校准-v0.1.md)、[theory_contract.v1.json](./theory_contract.v1.json)

---

## 〇 · v0.2 相对 v0.1 的关键变化（先看这里）

| 变化 | 原因 | 影响 |
|---|---|---|
| 理论线相位锚改读**冻结转折点台账** | 原设计 φ 取自当期 CF 全样本转折点，理论线并不独立 | 新增 `turning_point_ledger.json`；无台账则不画理论线 |
| 评估改为**伪实时滚动 origin**，并区分 `actual_display` 与 `actual_rt(origin)` | 原"样本外"实为样本内 | 门禁数值全部改为滚动均值 |
| 重叠下限改为 **≥1×P_obs**（high 档 ≥2×） | 季频/低频下半个周期拟合不可辨识 | 部分层会明确判 `applied=false`，这是正确结果 |
| 谐波改为**分段（非对称）** | 纯 cos 对称修不了"扩张长/收缩短" | 新增 `P_up/P_down` 先验 |
| 跨周期降级为**探索性分析**，H3 为主、H2 仅描述 | 上下级峰同源于 CF+Bry-Boschan，存在共同方法偏差 | 跨周期不进 `applied` 门禁 |
| **三种失败态禁止输出 forecast** | 原设计会把错误外推 h 期 | `forecast=null` + `degraded` |
| `pit_ks` 改为**分位覆盖率检验** | 无预测分布时 PIT 不成立 | 统计对象纠偏 |
| nesting 越界**先归因再降级** | 契约期望值与实测系统性偏离，归因缺失 | 归因前只展示 |

### 〇.1 v0.3 相对 v0.2 的关键变化

| 变化 | 评审编号 | 影响 |
|---|---|---|
| 覆盖率检验明确为**滚动预测区间**，新增 `coverage_insample` 仅供展示 | R1 | 门禁只认 `coverage_rolling` |
| `theory_vs_zero` 改用 **HAC 标准误**（Newey-West） | R2 | 字段改名 `t_stat_hac` |
| 台账新增 **supersede 结构 + 允许类型 + 单 active 约束** | R3 | 数据修订可纠正锚点，口径变更只能开新版本 |
| 台账写入加**连续 K=3 次运行稳定** + 距上一条 ≥ `min_phase_obs` | R4 | 防过早锁死 |
| `period_check` **三态**（pass/fail/pending）与归因状态一一映射 | R5 | 消除门禁与归因的矛盾 |
| 非对称比 `r` **按层由契约给**，缺省 1.0 | R6 | 不再把"扩张长"强加三层 |
| `clip` 固定 **±3σ** + `clip_hit_ratio` | R7 | 截断可审计 |
| 新增 `ledger_state.json` 与校验和；性能改 benchmark AC | r1/r6 | 台账单点故障与耗时承诺均有验收 |
| **失败运行不计数、不清零**；候选变化才重置 | 自增 a | 日更偶发失败不会让 K=3 永远达不到 |
| **回落态必须落字段**（`eval_mode/n_eval_actual/fallback_reason`）并封顶 credibility | 自增 b | 复盘时能识别"本次是降采样评估" |
| 台账未就绪期间显示进度 `ledger_not_ready(n/3)` | 自增 a 派生 | 部署前 3 天不出现"空白理论线" |

### 〇.2 v0.4 相对 v0.3.1 的关键变化

| 变化 | 原因 | 影响 |
|---|---|---|
| 新增 **§3.10 天文相位背景带**，仅康波层、`display_only`、默认关闭 | 用户提出「经济周期与太阳/天文周期对齐」；调研量化后仅康波 ↔ 60 年行星三合（59.58y）可用 | 康波层多一个外生参照；不进三线、不进 `applied`、不改 `phase_table` |
| 新增 **`rejected_mappings` 否决清单**（3 条映射 + 1 个变体） | 防止后续反复重开已被量化否定的映射 | 每轮漂移 87°–187°，写入文档即封口 |
| 新增 **AC21–AC23** | 天文锚必须可复现、必须标争议、必须证明不改门禁 | 四条均为机器可判定（AC22 拆 a 产物层 / b 展示层） |
| 新增 `scripts/astro_anchor.py` + 预计算相位表兜底 | 避免运行时硬依赖 SPICE | 离线表 + 校验和，同 DE440 版本下确定性 |

> **核心机制不变声明**：§2.3 理论模板、§3.2 台账、§3.3 横向校正、§3.4 滚动评估、§3.5 门禁、§3.6 覆盖率/CW、§3.7 三态禁 forecast、§3.8 跨周期、§3.9 归因 —— 全部与 v0.3.1 一致，**AC1–AC20 的数值语义不变**；§1.2 新增的两条禁止**仅约束天文锚**，不约束既有层（m6）。

---

## 一 · 目标与非目标

### 1.1 目标

1. 库兹涅茨 / 朱格拉 / 基钦 / 减半统一输出并展示**三条线**：
   - **理论 T**：契约先验模板 + 冻结台账锚点，**不使用当期数据**，可预注册；
   - **实际 A**：CF 带通分量（展示用全样本；评估用滚动实时切片）；
   - **校正 C**：`w·(α + β·T(t−δ)) + (1−w)·naive`，δ/β/w 有界，滚动评估通过才生效。
2. 校正线附**残差分位带**；三种失败态下**不输出预测**。
3. 增加**跨周期嵌套探索性分析**（H1–H3），只给时间窗与候选概率，不进计权门禁。
4. 修复两处现状缺陷：触界被当"已生效"；一致性违例不传导（且归因前置）。
5. 康波层增加**外生天文相位背景带**（`display_only`，默认关闭），只作参照，不参与任何门禁。

### 1.2 非目标（硬禁止）

- ❌ 价格目标 / 目标区间 / 收益率预测；
- ❌ 方向票（`direction` 恒 `null`）；
- ❌ 改契约 `allowed/forbidden`；
- ❌ 康波数值曲线（只保留人工相位带）；
- ❌ ML / 大模型预测（样本 <20 轮）；
- ❌ HP 滤波生成理论线（Hamilton 2018）；
- ❌ 前端统计重算；
- ❌ **用天文相位修正库兹涅茨 / 朱格拉 / 基钦三层的相位或周期**（量化否决依据见 §3.10.4）；
- ❌ 用太阳黑子周期（11.06y）、Hale 周期（22y）、Gleissberg（88y）、ENSO 周期当任何一层的锚。

---

## 二 · 口径

### 2.1 尺度与振幅标定（拆成两步，不能只用 z-score）

v0.1 只做 z-score，评审指出这不等价于"同振幅"。v0.2 分两步：

```
① 标准化：z_t = (c_t − mean(c)) / sd(c)          # CF 带通分量 → 均值 0、sd 1
② 振幅标定：T̂(t) = T(t) · (sd(A) / sd(T)) = T(t)   # 两者 sd 均为 1，比值恒 1
             β 只承担"当期实测振幅 vs 先验振幅"的偏差，不承担口径差
```

- 理论模板幅度恒 1.0σ（**不读当期**）；
- β 的 OLS 点估计保留原值输出（`beta_ols_raw`），裁剪值另存（`beta_clipped`）；
- `beta_ols_raw ∉ [0.5, 2.0]` → `shape_mismatch=true`，文案为「模板形状与实现不匹配」，**不是**「校准无效」；
- 前端图例固定：`单位：z（带通分量标准差）`。

### 2.2 三层定义

| 线 | 计算主体 | 输入 | 读当期？ | 生效条件 |
|---|---|---|---|---|
| T | `theory_template()` | 契约 band + **台账锚点** | **否** | 契约有效 + 台账非空 |
| A | `bandpass_display()` | DAL 全样本 | 是 | 现有 gate |
| A_rt(τ) | `bandpass_rt(τ)` | DAL 截至 τ−h | 是 | 仅评估用 |
| C | `calibrate()` | T、A_rt、naive | 是 | §3.5 门禁 |
| F | `forecast()` | C、残差 | 是 | §3.7 三项都不得触发 |

### 2.3 理论模板（分段谐波，非对称）

```
P      = (band[0] + band[1]) / 2                    # 年，契约给
r      = P_up / P_down                              # 按层取 cycles.<layer>.asymmetry_prior
                                                    # 契约缺失 → 1.0（对称，不引入方向假设）
P_up   = P · r / (1 + r)                            # 上升段（谷→峰）
P_down = P / (1 + r)                                # 下降段（峰→谷）

T(t) = cos(π · ((t − φ) mod P) / P_up)              if 相位 ∈ [0, P_up)
     = cos(π · (P − ((t − φ) mod P)) / P_down)      otherwise
```

- 幅度恒 1，**不使用任何当期观测**；
- `r` **必须按层配置**，禁止全局默认非对称值；缺省 1.0 并在产物写 `asymmetry_source ∈ {contract, default_symmetric}`；
- `φ` 只从台账取（§3.2），谷位相位 0、峰位相位 `P_up`；
- **T2 对照模板**（P2 起）：NBER 九阶段平均形态（reference-cycle pattern），z 标准化后与 T1 并列输出，页面默认 T1，节点可切换；
- 台账为空 → `theory.degraded="no_ledger"`，不画理论线（**禁止**退回用当期 CF 转折点代替）。

---

## 三 · 算法

### 3.1 理论模板生成

见 §2.3。要求：同一 `ledger_version` 下，理论线**逐点可复现**（哈希写入产物 `theory.hash`）。

### 3.2 冻结转折点台账（新增，M1）

文件：`40-周期神经网络系统/config/turning_point_ledger.json`

```json
{
  "schema": "turning_point_ledger.v1",
  "version": 3,
  "frozen_at": "2026-12-18",
  "entries": [
    { "layer": "juglar", "t": "2020-04", "type": "trough",
      "confirmed_at": "2020-11", "source": "p1b_bandpass", "source_version": "0.7.0" }
  ]
}
```

规则：

- **只增不改（值不可改，状态可演进）**：已写入的 `<layer,t,type>` 不可修改或删除；
- **supersede 结构**（修正必须走这条，不能原地改）：

```json
{ "layer": "juglar", "old_t": "2020-04", "new_t": "2020-07", "type": "trough",
  "reason": "data_revision", "superseded_at": "2026-12-19",
  "approved_by": "zhangjiangtao", "note": "GPDI 年度修订导致谷位后移" }
```

- **允许 supersede 的类型只有两类**：`data_revision`（数据源修订导致日期更正）、`error`（录入/口径错误）；
- **`method_change` 禁止 supersede**：必须新建台账版本（`version+1`），旧版本归档只读，产物记录 `ledger_version` 以便回溯；
- **单 active 约束**：每层同一时刻最多一条 `status=active`，由 `version` 单调约束（单测校验）；
- **写入时机（双条件，R4）**：① 已确认观测数 ≥ `confirm_obs`；② 该确认状态**连续 K=3 次运行保持不变**；另需新条目与上一条 active 的间隔 ≥ `min_phase_obs`（防峰谷过密）；
- **运行态**：`data/ledger_state.json` 记录 `{layer, candidate_t, type, stable_runs, last_run_id, ledger_checksum}`：
  - **只统计成功运行**：仅当该次 P1b `exit 0` 且产物写入成功时 `stable_runs += 1`；**失败运行不计数、也不清零**（避免日更偶发失败导致 K=3 永远达不到）；
  - 候选发生变化（`candidate_t` 或 `type` 改变）→ `stable_runs` 重置为 1；
  - `stable_runs ≥ K(3)` 才允许追加台账，追加后归零并更新校验和；
  - 校验和不匹配 → `degraded="ledger_checksum_mismatch"`，不追加、不重置；
  - **未就绪披露**：首次部署后需连续 3 次成功日更才写入首条台账，期间 `theory.degraded="ledger_not_ready(n/3)"`，页面显示进度，不显示空白曲线。
- 理论线只取**该层最新一条 `status=active`** 的转折点作为 φ；
- 台账与产物分离，避免被原子写覆盖（Minor m3 同时约束 `revision_log`）。

### 3.3 横向校正（同期相位 + 幅度 + 组合）

```
naive(t)  = A_rt(t − P_obs)               # 季节朴素；历史不足则 0
T_cal(t)  = α + β_ols · T(t − δ)          # β_ols 为解析 OLS 点估计
C(t)      = w · clip(T_cal(t), −3, +3)    # z 空间 3σ 截断，边界固定不可配
```

| 参数 | 搜索范围 | 步长 | 备注 |
|---|---|---|---|
| 相位 δ | `±P_obs/8` | 1 观测 | 边界即 `at_bound_phase` |
| 幅度 β | OLS 点估计；裁剪到 `[0.2, 5.0]` | — | 另报 `beta_ols_raw`；越 `[0.5,2.0]` 置 `shape_mismatch` |
| 权重 w | `[0.5, 1.0]` | 0.05 | 边界即 `at_bound_weight` |

拟合窗口：`W = min(3 × P_obs, 可用观测)`，且**剔除训练切片末端 6 期**（避免用滤波端点拟合自己）。

截断可审计（R7）：`clip_bounds` 固定 `[−3.0, +3.0]`（z 空间），产物输出 `clip_hit_ratio`（被截断点占比）；`> 5%` → 写 `degraded="clip_saturation"` 且 `credibility` 封顶 `medium`。

### 3.4 伪实时滚动评估（M3，替换原"样本外"）

```
h       = min(P_obs / 4, 60)                     # 外推长度
τ_k     ∈ [T − N_eval + 1, T]                    # 滚动 origin（按观测步进）
每个 τ_k：
  1. 训练切片 = 观测 t ≤ τ_k − h
  2. 在该切片上重跑 CF 带通 → A_rt(τ_k)，并按 §3.3 拟合 δ/β/w
  3. 预测 τ_k − h + 1 .. τ_k 的 C 与 naive
  4. 记录 e_C = A_rt(τ_k) − C，e_T = A_rt(τ_k) − T，e_naive = A_rt(τ_k) − naive
评估指标 = 最后 N_eval 个 origin 的 MAE 均值：
  N_eval = min(24, 可用 origin 数)
```

- **展示用实际线** `actual_display` 是全样本 CF（标注 `real_time`）；
- **评估用实际线** `actual_rt` 是逐 origin 重跑（不展示，只进指标）；
- 严禁用全窗口样本内 MAE 作为门禁依据；
- **性能与回落（r1）**：目标 P95 < 8s（三层）；超时则 `N_eval` 回落至 12，并**强制记录** `eval_mode="fallback"`、`n_eval_actual`、`fallback_reason`；`eval_mode="fallback"` 时 `credibility` 封顶 `medium`，页面标注「降采样评估」——禁止静默回落。

### 3.5 生效门禁（全部满足才 `applied=true`）

| 条件 | 阈值 | 说明 |
|---|---|---|
| 滚动 MAE 改善（vs T） | ≥ 10% | 用 §3.4 滚动均值 |
| 滚动 MAE 改善（vs naive） | ≥ 0% | 不允许比朴素更差 |
| 重叠观测 | **≥ 1 × P_obs**（high 档 ≥ 2 × P_obs） | 半个周期以下不可辨识 |
| 周期长度 | `period_check == "pass"`（三态，映射见 §3.9） | `pending` 不阻断，但 `credibility` 封顶 `medium` |
| 无触界 / 无形状不匹配 | `at_bound*=false` 且 `shape_mismatch=false` | 触界≠收敛 |
| 多重检验后仍显著 | Bonferroni 或 BH-FDR，`q < 0.10` | 三层 × 三参数 × 两模板 = 18 组搜索 |

> 触界处置：`at_bound*=true` → `applied=false`、`credibility="low"`，页面文案固定「触界＝模板与实际错位，非收敛」，**禁止**出现"校准已生效/理论被验证"。

### 3.6 可信度分档与检验

| 档位 | 条件 |
|---|---|
| `high` | `applied=true` + 覆盖率检验通过 + `clark_west_p < 0.05` + 重叠 ≥2×P_obs |
| `medium` | `applied=true` + 覆盖率检验通过 + `clark_west_p < 0.10` |
| `low` | 其余（含触界、形状不匹配、改善不足、样本不足） |

**覆盖率检验（滚动口径，R1）**

检验对象必须是**滚动 origin 的预测区间**，不是全样本拟合残差：

```
对每个 origin τ ∈ [T − N_eval + 1, T]：
  仅用 t ≤ τ − h 的数据生成 τ−h+1 .. τ 的 p10/p25/p75/p90
  把该段实际值 A_rt 逐点与区间比对
n = N_eval × h
coverage_rolling.p10_90 = #{ y ∈ [p10, p90] } / n     期望 0.80
coverage_rolling.p25_75 = #{ y ∈ [p25, p75] } / n     期望 0.50
二项检验：H0: p = 名义覆盖率，alpha = 0.10（双侧）
coverage_pass = 两个检验都不拒绝 H0
```

- `coverage_insample`（全样本拟合残差分位）**只作展示**，`display_only=true`，**禁止**参与门禁；
- 产物缺 `coverage_rolling` → 视为 `coverage_pass=false`。

**模型比较（Clark-West 修正）**

- 比较对象是**嵌套**模型（T ⊂ C），标准 DM 在零假设附近有偏，改用 Clark-West 统计量；
- 输出 `clark_west_p`；`p ≥ 0.10` 不得给 `credibility=high`。

### 3.7 预测与"禁止输出预测"（M6）

```
forecast = null   当且仅当以下任一成立：
  · credibility == "low"
  · at_bound_phase || at_bound_weight || shape_mismatch
  · applied == false
```

- 否则：`F(t+h) = C(t+h)`（模板外延，非价格），叠加残差 10/25/50/75/90 分位；
- `horizon_obs = min(P_obs/4, 60)`，`counts_weight=false` 恒真；
- 页面：无 `forecast` 时只画历史段三线，并显示禁用原因（不显示空 fan 带）。

### 3.8 跨周期嵌套（**探索性分析**，M5）

**定位调整**：整节标 `exploratory=true`，**不进入 `applied` 门禁**，只作页面辅助信息。原因：上下级转折点同源于 CF + Bry-Boschan，存在共同方法偏差。

**度量独立性要求**：下级峰必须使用**未经 CF 的原始序列极值**（如 `BUSINV` 同比的局部极大，窗口 ±3 个月），与上级（CF 派生）形成独立度量；同时保留"同滤波器"口径做对照，两者命中率差必须一并报告。

| 假设 | 表述 | 检验 | 定位 |
|---|---|---|---|
| H1 数量嵌套 | 一轮内下级峰数均值 ∈ [2,4] | 简单计数 | 描述性 |
| H2 峰值对齐 | 上级峰落在下级峰之一，命中率 > 1/3 | bootstrap（**仅描述，不做显著性判定**） | 描述性 |
| H3 相位锁定 | Δθ = θ_up − θ_low/n 圆分布集中度 R 显著 | Rayleigh 检验，`p < 0.10` | **主判据** |

候选概率（仅在 H3 通过且 `exploratory=true` 时输出）：

```
score[s] = w1·|slot_center − mean_expected|/P_up
         + w2·(1 − normalized_amplitude[s])
         + w3·|Δθ_residual[s]|/2π
p[s]     = softmax(−score[s]/τ)        # τ 由 bootstrap 标定
```

窗口收缩：每确认一个下级转折点，已过去且未被选中的槽位置零并重归一。输出 `window`、`candidates[]`、`tests{}`、`exploratory=true`。

**红线**：只给时间窗与概率；不改上级 `counts_weight`；不做康波。

### 3.9 一致性：先归因，再降级（M8）

`nesting.expected_cycle_years`（20/10/3.33）与实测（16.08/8.38/5.62）**三层系统性偏离**，不能单方判某一层错。

归因前置：输出 `nesting_attribution` 三个口径的轮次与均长——

1. (a) 原始同比序列相位；
2. (b) CF 带通分量相位（现行）；
3. (c) 派生序列相位（如基钦用销售同比）。

映射到 `period_check` 三态（与 §3.5 门禁同一状态机，R5）：

| 归因状态 | `period_check` | 对 `applied` | 对 `credibility` | 页面 |
|---|---|---|---|---|
| 未完成 / 三口径矛盾 | `pending` | **不阻断** | 封顶 `medium` | 标「口径待归因」 |
| 完成且一致越界（偏差 > 60%） | `fail` | `applied=false` | `low` | 标「周期长度越界」 |
| 完成且未越界 | `pass` | 正常 | 正常 | 无标记 |

`nesting.violations` 在任何状态下都**照常展示**（信息不隐藏），只是降级动作按上表分流。

### 3.10 天文相位背景带（v0.4 新增，`display_only`）

**定位**：只给**康波层**一个外生参照。不进三线结构、不进 `applied` 门禁、不产数值曲线、不改 `phase_table`、不产 forecast。

**依据**：[RESEARCH-62-天文周期与经济周期对齐-v0.1.md](./docs/RESEARCH-62-天文周期与经济周期对齐-v0.1.md) §2.2 相位漂移表。可用门槛为**每 1 个经济周期漂移 ≤ 45°**（等价周期误差 ≤ 12.5%）：

| 候选 | 天文周期 | 实测经济周期 | 每轮漂移 | 结论 |
|---|---|---|---|---|
| **康波 ↔ Jupiter–Saturn 三合** | **59.58y** | 52.5y | **43°** | ✅ 唯一可用 |
| 康波 ↔ Gleissberg | 88y | 52.5y | 145° | ❌ 否决 |
| 库兹涅茨 ↔ Hale | 22.0y | 16.08y | 97° | ❌ 否决 |
| 朱格拉 ↔ Schwabe | 11.06y | 8.38y | 87° | ❌ 否决 |
| 基钦 ↔ ENSO | 3.7–4.0y | 5.62y | 146°–187° | ❌ 否决 |

> 比较必须用**本仓实测周期**（16.08 / 8.38 / 5.62，来自 CF 带通 + Bry-Boschan），**禁止**改用契约名义中点（20 / 9 / 4）——后者会人为缩窄频带、造成"映射成立"的自我实现（RESEARCH §2.3）。

#### 3.10.1 计算

```
P_astro = 59.58                          # 5:2 木星/土星共振 → 3 × 19.86y 三合
t0      = 固定 epoch（默认 2020-12-21 木星–土星赤经合），一次性写入 config
          t0_policy = "fixed_epoch"       # 只增不改；升级须新 ephemeris_version
θ(t)    = (360 · (t − t0) / P_astro) mod 360      # 随时间单调推进，过合不归零
days_since_conjunction = ((t − t0) mod P_astro) × 365.2425   # 派生字段，不影响 phase_deg
phase_quadrant(t) = Q1 / Q2 / Q3 / Q4             # 纯几何四分位，不映射任何经济阶段
```

- `t0` **必须固定**（M2）：若每次重算"最近一次合"，`phase_deg` 会在过合时归零、hash 每次变化，AC21 不可满足；
- 需要"距上次合多少天"时用派生字段 `days_since_conjunction`，**禁止**用它改写 `phase_deg`；
- `phase_quadrant` 只表达行星几何位置（0–90° / 90–180° / 180–270° / 270–360°），**禁止**命名为"扩张段/收缩段"（M3/M6，见 §3.10.6）；
- 历表版本固定 `DE440`；升级历表须新版本号（`ephemeris_version` 单调），旧版本归档只读；
- **兜底**：运行时允许只查离线表 `config/astro_phase_table.csv`（1900–2100 逐月相位，由 DE440 一次性生成），避免运行时硬依赖 SPICE；表与历表版本必须同号，且写入文件校验和；
- 输出仅 `phase_deg`、`phase_quadrant`、`days_since_conjunction`，**不输出**任何"应该涨/应该跌"的推断；
- **敏感性（m3）**：`P_astro` 取 60.0 而非 59.58 时，52.5 年内的相位差仅 **2.2°**，结论对该参数不敏感——该数字须写入 `astro_anchor` 的说明文档，作为"不是精调出来的"证据；
- **取数方式（m2）**：SPICE 内核（`de440.bsp`，百 MB 量级）**只在离线生成时使用一次**，不入仓库、不入镜像；仓库只提交 `astro_phase_table.csv` + 校验和 + 生成脚本版本号；
- **越界（m5）**：`t` 落在表覆盖区间（1900–2100）外 → `present=false` + `degraded="astro_table_out_of_range"`，**禁止**外推。

#### 3.10.2 开关与默认值

| 项 | 值 |
|---|---|
| 配置项 | `three_line_params.json → astro_anchor.enabled` |
| 默认 | **`false`**（默认关闭，行为与 v0.3.1 完全一致） |
| 打开后产物 | `astro_anchor.present=true`，且必须写完整字段 |
| 关闭时产物 | `astro_anchor.present=false`，**不写** `phase_deg / phase_quadrant / days_since_conjunction`（避免误读） |

#### 3.10.3 硬约束

1. **挂载路径固定为 `cycles.kondratieff.astro_anchor`（顶层键，不在任何 `three_line` 块内）**（M1）：康波按契约只产出 `background_label`、**没有** `three_line`，因此不得把该字段塞进 `three_line`；`three_line.astro_anchor` 出现即 schema 校验失败；其他 `cycles.<layer>` 出现同样失败；
2. `disputed=true` 恒定（行星驱动太阳活动为争议假说，见 RESEARCH §4.3），页面必须显示「争议假说·非共识」标识；**升级路径（m1）**：争议若日后形成共识，只能通过"新 `ephemeris_version` + 人工 PR + 契约 `reviewed_by`"放开，**禁止**代码层开关或配置项；
3. **禁止**由 `astro_anchor` 修改 `theory.anchor_turning_point`、`phase_table`、`asymmetry_prior`；
4. **禁止**由 `astro_anchor` 影响 `applied / credibility / period_check`（AC23 用开关对照证明）；
5. 康波本就无 forecast（契约只允许 `background_label`），本节省略 forecast 相关约束；
6. 同一 `ephemeris_version` 下相位**逐点可复现**，哈希写入 `astro_anchor.hash`（AC21）。

#### 3.10.4 `rejected_mappings` 否决清单（封口，禁止重开）

以下映射已被量化否定，任何后续提案必须引用本表并给出**推翻 §2.2 漂移计算**的证据，否则不予受理：

| 映射 | 否决理由 | 证据 |
|---|---|---|
| 康波 ↔ 太阳黑子（55–60y） | 黑子主周期 **11.06y**，与 45–60y 差 4.7 倍；**事实错误** | RESEARCH §1.1（S1–S3） |
| 康波 ↔ Gleissberg（88y） | 每轮漂移 **145°**；且 Gleissberg 是 60–140y 频带，非严格周期 | RESEARCH §1.1 / §2.2 |
| 库兹涅茨 ↔ Hale（22y） | 每轮漂移 **97°**；Hale 为磁极性翻转，与地产/人口无任何已证物理通道；未检索到任何 A/B 级文献提出该对应 | RESEARCH §1.2 / §2.2 |
| 朱格拉 ↔ Schwabe（11y） | 每轮漂移 **87°**；Schwabe 周期本身在 9–14y 变化，非周期钟 | RESEARCH §2.2 |
| 基钦 ↔ ENSO（4y） | 每轮漂移 **146°–187°**；ENSO 为 2–7y 不规则耦合振荡，无固定相位，春季可预报性障碍 | RESEARCH §1.3 |

> **允许保留的唯一用法**：ENSO 作为**状态变量/短领先指标**（商品通胀，IMF 证据），与库存/销售同比口径并列，**不得**标为"4 年周期锚"。

#### 3.10.5 与三线的隔离证明

| 开关状态 | 必须相同 | 检验 |
|---|---|---|
| `enabled=false` vs `true`，同一输入 | `theory.series / theory.hash / calibration.applied / credibility / period_check` | AC23 单测 |

#### 3.10.6 相位映射禁令（M3 / M6）

**问题**：§2.2 的 43°/轮只证明**周期长度**可用，**没有**证明"康波谷位"与"J-S 合"存在已知偏移 φ₀。在仅 3–4 个经济轮次下 φ₀ **不可辨识**，任意取值都能凑出"看起来对"的对应。

因此 `phase_deg / phase_quadrant` 必须按**纯天文几何量**处理：

| 禁止 | 说明 |
|---|---|
| ❌ 命名为「扩张段 / 收缩段 / 繁荣 / 衰退 / 复苏 / 萧条」 | 经济措辞＝隐含方向票，违反 `direction=null` |
| ❌ 由相位推断康波阶段、拐点位置、配置含义 | 未识别的 φ₀ 上做阶段判断属过拟合 |
| ❌ 把 `phase_quadrant` 与 `phase_table` 的任何分期对齐展示 | 两张表并列即暗示映射 |
| ✅ 允许 | 显示相位本身、`days_since_conjunction`、以及"与经济阶段无映射"的说明文案 |

**若将来确需映射**，必须同时满足：

1. 新增预注册字段 `phase_offset_prior`（含 φ₀ 点估计、置信区间、样本轮数 n、可辨识性说明）；
2. 单独评审（不得夹在版本升级里顺带放开）；
3. 缺 `phase_offset_prior` 时 schema 强制 `astronomy_only=true`，且前端禁止出现任何经济阶段字样。

### 3.11 可变周期时钟（口径澄清，v0.4 增补；不改任何判据）

**澄清对象**：用户提案「不要用固定周期假设，要用真实观测的周期变化」——该内核**本 SPEC 已实现**，本节把它显式化，避免被误读为"还没做"。

| 环节 | 现行做法 | 对应"固定周期假设"的替代 |
|---|---|---|
| 周期长度 | 契约 `band` 只作为**先验幅度与搜索范围**，不当作真值 | ✔ 已不是"常数 P 当真值" |
| 相位推进 | 由**台账确认转折点**决定（`φ` 取该层最新 active 条目），谷位相位 0、峰位 `P_up` | ✔ 逐轮实测 + 累积，而非"从 1947 年起每 9 年一个峰" |
| 轮次长度差异 | 每轮由相邻两次确认转折点自然产生不同长度，无平滑、无平均 | ✔ 允许 9–14 式的离散度 |
| 新增轮次 | K=3 稳定 + 间隔 ≥ `min_phase_obs` 才入账 | ✔ 观测驱动，非日历驱动 |

**与太阳黑子的差别只在锚的来源**：太阳侧的"黑子极小期"是可直接观测的天文事件；经济侧的等价物是**我们自己确认的转折点**，两者不可互换（同窗口节点数差 1–3 个，康波 ×4.8，见 RESEARCH §9.2）。

**相关实验**：[EXPERIMENT-62-E1（预注册）](./docs/EXPERIMENT-62-E1-周期长度共变-预注册-v0.1.md) 只检验"两层周期**长度序列**是否共变"，`exploratory=true`，**不进** `applied / credibility`，不写台账。

**约束**：本节为口径说明，**不新增/修改任何字段、判据、AC**；若实现与上表不符，以实现为准并回改本节（属 bug 而非口径变更）。

---

## 四 · 产物契约（`theory_cycle.json.cycles.<layer>.three_line`）

```json
{
  "schema": "three_line.v1",
  "scale": "zscore_cf_component",
  "data_cutoff": "2026-12",
  "theory": {
    "method": "asymmetric_harmonic_prior",
    "period_years": 9.0, "period_obs": 36,
    "period_up_years": 5.4, "period_down_years": 3.6, "up_down_ratio": 1.5,
    "asymmetry_source": "contract",
    "anchor_turning_point": "2020-04", "anchor_type": "trough",
    "ledger_version": 3, "preregistered": true, "hash": "sha256:…",
    "series": [{ "t": "1947-01", "v": 0.31 }],
    "counterpart": { "method": "nber_reference_pattern", "series": [] },
    "degraded": null
  },
  "actual": {
    "method": "cf_bandpass",
    "display": { "real_time": true, "vintage": "as_of 2026-12",
                 "endpoint_low_conf_obs": 6,
                 "series": [{ "t": "1947-01", "v": -0.12 }] },
    "rt_eval": { "n_origins": 24, "n_eval_actual": 24, "horizon_obs": 9,
                 "eval_mode": "full", "fallback_reason": null,
                 "recomputed_per_origin": true, "note": "评估专用，不展示" }
  },
  "calibration": {
    "method": "bounded_phase_amplitude_weight",
    "phase_shift_obs": -2, "beta_ols_raw": 1.13, "beta_clipped": 1.13, "weight": 0.85,
    "bounds": { "phase_shift_obs": 5, "amplitude": [0.2, 5.0], "weight": [0.5, 1.0] },
    "fit_window_obs": 108, "fit_excludes_endpoint": true, "overlap_obs": 108,
    "clip_bounds": [-3.0, 3.0], "clip_hit_ratio": 0.0,
    "mae_rolling": { "calibrated": 0.71, "theory": 0.88, "naive": 1.02 },
    "improvement_vs_theory_pct": 19.3, "improvement_vs_naive_pct": 30.4,
    "clark_west_p": 0.04,
    "coverage_rolling": { "p10_90": 0.78, "p25_75": 0.49, "n": 216, "pass": true },
    "coverage_insample": { "p10_90": 0.81, "p25_75": 0.52, "n": 108, "display_only": true },
    "period_check": "pass",
    "multiple_testing": { "method": "bh_fdr", "q": 0.06, "pass": true },
    "applied": true,
    "at_bound_phase": false, "at_bound_weight": false, "shape_mismatch": false,
    "credibility": "medium",
    "series": [{ "t": "1947-01", "v": -0.05 }],
    "forecast": {
      "horizon_obs": 9,
      "t": ["2027-01"],
      "p10": [-1.2], "p25": [-1.0], "p50": [-0.8], "p75": [-0.6], "p90": [-0.4],
      "counts_weight": false,
      "basis": "template_extension_plus_residual_quantiles",
      "note": "外推不超过 P/4；非价格、非方向"
    }
  },
  "distinguishability": {
    "theory_vs_zero": { "mae": 0.95, "t_stat_hac": 2.31, "hac_lag": 4, "pass": true },
    "calibrated_vs_theory": { "delta_mae_pct": 19.3, "clark_west_p": 0.04, "pass": true },
    "calibrated_vs_naive": { "delta_mae_pct": 30.4, "clark_west_p": 0.03, "pass": true }
  },
  "cross_scale": {
    "exploratory": true,
    "supported": null,
    "supported_semantics": "null=未评估；true ⇔ candidates 非空；false=H3 未通过",
    "tests": { "H1": null, "H2": null, "H3": null },
    "independent_measure": "raw_yoy_local_extrema",
    "candidates": [], "window": null,
    "degraded": "not_evaluated"
  },
  "direction": null,
  "degraded": null
}
```

约束：

- 缺 `three_line` → 前端回退现状，fail-open；
- schema 层禁止 `price_target / target_price / forecast_price`；
- `theory.preregistered=true` 且 `ledger_version` 必填，供审计；
- `forecast` 与 `credibility` 必须满足 §3.7 的互斥关系（产物层强校验）；
- 门禁只认 `coverage_rolling`，`coverage_insample` 带 `display_only=true`，缺 `coverage_rolling` 即 `coverage_pass=false`；
- `period_check` 必须是 `pass / fail / pending` 之一，与 §3.5、§3.9 同一状态机；
- `ledger_version` 与 `theory.hash` 必填，供 AC1 审计。

**康波层附加字段（挂载路径：`cycles.kondratieff.astro_anchor` **顶层键**，不在 `three_line` 内；§3.10 / M1）**

```json
{
  "astro_anchor": {
    "present": true,
    "source": "jpl_de440",
    "ephemeris_version": "DE440",
    "period_years": 59.58,
    "t0": "2020-12-21",
    "t0_policy": "fixed_epoch",
    "t0_basis": "jupiter_saturn_ra_conjunction",
    "phase_deg": 36.3,
    "phase_quadrant": "Q1",
    "days_since_conjunction": 2192,
    "astronomy_only": true,
    "phase_offset_prior": null,
    "evidence_level": "C",
    "disputed": true,
    "dispute_ref": "Holm 2015 vs Scafetta 2014",
    "usage": "display_only",
    "counts_weight": false,
    "affects_gate": false,
    "fallback_table": "config/astro_phase_table.csv",
    "hash": "sha256:…"
  }
}
```

约束补充：

- **挂载路径（M1）**：`cycles.kondratieff.astro_anchor` 为顶层键；`cycles.<layer>.three_line.astro_anchor` 出现即**失败**（康波无 `three_line`）；其他层的 `astro_anchor` 同样失败；
- `present=false` 时不得出现 `phase_deg / phase_quadrant / days_since_conjunction`；
- `t0_policy` 必须为 `fixed_epoch`；`t0` 变更须先升级 `ephemeris_version`（M2）；
- `astronomy_only` 必须为 `true`；`phase_offset_prior` 缺省为 `null`，非 null 才允许经济阶段映射（§3.10.6，M3/M6）；
- `disputed` 必须为 `true`（写死，不可配）；`usage` 必须为 `display_only`；`affects_gate` 必须为 `false`；
- `ephemeris_version` + `hash` 必填，供 AC21 复现审计；
- schema 层继续禁止 `price_target / target_price / forecast_price`，`astro_anchor` 不构成例外。

---

## 五 · 引擎改造（40 域）

| 文件 | 改动 |
|---|---|
| `scripts/three_line.py`（新增） | `theory_template / asymmetric_harmonic / load_ledger / append_ledger / bandpass_rt / calibrate / rolling_eval / coverage_test / clark_west / cross_scale / attribution` 纯函数 |
| `config/three_line_params.json`（新增） | 边界、步长、`N_eval`、`h`、门禁阈值、`w1/w2/w3`、`τ`、FDR q；预注册 |
| `config/turning_point_ledger.json`（新增） | 冻结台账；只增不改，修正走 supersede |
| `data/ledger_state.json`（新增） | 连续稳定计数（K=3）与台账校验和，防过早写入（R4） |
| `data/revision_log.json`（新增，**独立文件**） | 修订记录，避免被产物原子写覆盖 |
| `scripts/astro_anchor.py`（新增，P9） | 纯几何：`jupiter_saturn_conjunction_t0() / phase_deg() / phase_quadrant() / days_since_conjunction()`；只读历表或离线表，不读任何经济数据 |
| `config/astro_phase_table.csv`（新增，P9） | DE440 一次性生成的 1900–2100 逐月相位（含校验和），运行时兜底，免 SPICE 硬依赖 |
| `scripts/p1b_theory_cycle.py` | 挂 `three_line`；`check_nesting()` 增加归因；`halving_layer()` 一次性迁移到 `three_line.v1`（旧 `deviation/calibration` 双写保留一个版本） |
| `tests/test_three_line.py`（新增） | 见 §八 |

**配置加载优先级**（Minor m4）：`three_line_params.json` 覆盖 `theory_cycle_params.json` 中的同名键；冲突时启动打印一条 diff 日志，避免静默漂移。

**失败隔离**：任一层异常 → 该层 `three_line.degraded=<reason>`，其余照常，`exit 0`。

**与其他产物的边界（v0.4.3，AUDIT P0-4）**：`solar` 由独立 `p1c_solar.py` 写独立文件 `solar_cycle.json`；`allocation` 由独立 `asset_alloc.py` 写 `allocation_plan.json`。**本 SPEC 独占 `p1b_theory_cycle.py` 的改造权**，另两者不得改 p1b。

---

## 六 · 前端（3.1-FRONTEND）

> **位置澄清（v0.4.3）**：三线位于 `curves` Tab **内部**（`CycleMacroRows`），**不是**独立 Tab。`/dashboard/cycle` 的统一 Tab 清单为 `overview / curves / allocation / solar / evidence / research`（6 个，见 AUDIT D3）。本 SPEC **不新增 Tab**，只在 `curves` 内增三线区。

| 文件 | 改动 |
|---|---|
| `src/app/api/cycle/theory/route.ts` | `pickLayer()` 增白名单透传 `three_line`（逐字段取值，不计算） |
| `src/components/features/cycle/CycleMacroRows.tsx` | 三线 + fan + 校准节点 + 禁用原因 + 归因提示 |
| `src/components/features/cycle/cycle-nodes.test.tsx` | 三线节点、触界、forecast 为 null、回退断言 |

**康波层天文背景带**（P9，§3.10）：康波卡片右侧加一条竖排相位带（`Q1–Q4` 四档单色深浅，`slate` 系列、非红绿），叠「争议假说·非共识」灰色徽标；图例固定文案 `天文相位 = 行星几何位置，与经济阶段无映射（非因果、不计权）`；`present=false` 时整块不渲染（不显示占位）；**禁止**旁列人工分期表或任何经济阶段字样（§3.10.6 / M6）。

**视觉规范（跨层统一）**

| 元素 | 样式 |
|---|---|
| 理论 T | `#94a3b8` 虚线 `4 3` |
| 实际 A | `#38bdf8` 实线 `1.4px`（**替换现有 `slate-200`**，Minor m2） |
| 校正 C | `#f59e0b` 点线 `1 3` |
| 预测 fan | `amber-500/10~25` 逐层 |
| 端点低置信 | `slate-400/10` 竖带 |
| 触界 | 玫瑰徽标「触界·非收敛」 |
| 形状不匹配 | 琥珀徽标「模板形状不匹配」 |
| forecast 禁用 | 灰色徽标「预测已禁用：<原因>」 |

**图例固定文案（不可裁切）**

```
理论 = 契约先验模板（不看当期数据）｜实际 = CF 带通（实时口径，端点低置信）
校正 = 相位/幅度有界校正后的形态预测（不外推价格、不计权）
```

**节点**：`calibration` 节点展示 δ / `beta_ols_raw` / `beta_clipped` / w、滚动 MAE 三值、Clark-West p、覆盖率、FDR q、可信度、触界与形状标记、`overlap_obs`。

**布局与可访问性**（Minor r4/m7）：三线图与节点层**分离渲染**（SVG 高 ≥140px，节点叠层独立），避免 100px 内堆 3 线 + fan + 5 类节点；fan 带与徽标均需 `aria-label`；节点键盘可达；不只靠颜色区分三线（虚线型差异）。

**体积**（Minor r5）：先实测再定阈值，不预设 420KB；前端 `no-store` 拉取，首屏仅渲染当前 Tab，fan 点降采样至 ≤120 点；实测增量 > 250KB 时再引入分层裁剪。

---

## 七 · 云端

| 环节 | 口径 |
|---|---|
| 数据产物 | 40 日更 cron（`2 0 * * *`，属主 `luke`）跑 `run_daily_pipeline_cron.sh`；18 DAL 刷新（`20 23 * * *`）必须早于它 |
| 台账/修订日志 | 随代码仓库同步（走 GitHub），**不进**产物原子写路径 |
| 代码同步 | 本地 → GitHub → 云端 `git pull --ff-only`；禁止 rsync/scp 直传代码 |
| 前端发布 | `dreambuddy-frontend@3001.service`；改码必须 `pnpm build` 后 restart |
| 验收工具 | 浏览器验收用 `agent-browser`；同时核对 `nginx` 反代域名与 `:3001` 直连结果一致（Minor m6） |
| 差异披露 | 页面显示 `data_cutoff` + 产物滞后天数；云端与本地截止不一致以云端为准 |

> 待核（P0）：云端产物版本、契约版本、`data_cutoff`、`halving.calibration.at_bound` 现状。

---

## 八 · 验收标准

| 编号 | 验收 | 方式 |
|---|---|---|
| AC1 | **契约不变 + 台账不变 → 理论线逐点不变**（屏蔽当期数据后重建，`theory.hash` 相同） | 单测（改 DAL 切片 + 比对 hash；契约 `reviewed_at` 需在有效期内，否则属"整块缺失"不属 hash 变化） |
| AC2 | 三层三线同尺度：z 均值≈0、sd≈1（理论 1.0） | 单测 |
| AC3 | δ/β/w 不越界；越界 `at_bound*=true` 且 `applied=false` | 单测 |
| AC4 | 门禁使用**滚动 origin** MAE（非样本内）；构造"样本内好、滚动差"的序列必须 `applied=false` | 单测（重点） |
| AC5 | `overlap_obs ≥ 1×P_obs`；不足即 `applied=false` 且 `degraded="insufficient_span_for_calibration"` | 单测 |
| AC6 | `beta_ols_raw ∉ [0.5,2.0]` → `shape_mismatch=true`；触界/低可信/形状不匹配 → `forecast=null` | 单测 + 产物校验 |
| AC7 | `credibility=low` 时页面只显示「预测已禁用」，不出现 fan 带 | 组件测试 |
| AC8 | 覆盖率字段命名正确：产物无 `pit_ks`，必有 `coverage_rolling` 与 `coverage_insample(display_only)`；`coverage_rolling` 不通过 → 不给 high | 单测 |
| AC9 | 嵌套测试：H2 不参与显著性判定；H3 为 `p<0.10`；`exploratory=true`；不涉及 `applied` | 单测（随机序列 → `supported=false`） |
| AC10 | nesting 归因未完成时**不降级**，只展示；三口径一致时按 §3.9 降档 | 单测 |
| AC11 | 产物无 `direction/price_target`；基钦/减半 `counts_weight=false` 透传 | schema 断言 |
| AC12 | 缺 `three_line` 时前端回退现状且不报错 | 组件测试 |
| AC13 | 季频（GPDI）/ 年频边界：`periods_per_year` 正确折算，`P_obs` 与重叠下限一致 | 单测 |
| AC14 | 云端 `/api/cycle/theory` 三层含 `three_line`，指定 `agent-browser` 实测三线可见、`:3001` 与 nginx 一致 | 云端实测 |
| AC15 | 覆盖率只认滚动口径：构造"样本内覆盖好、滚动覆盖差"的序列 → `coverage_rolling.pass=false` 且 `credibility≠high`；`coverage_insample` 不得参与门禁 | 单测（重点） |
| AC16 | `theory_vs_zero` 用 HAC：自相关序列上 `t_stat_hac` 明显低于朴素 t（构造 AR(1) 验证） | 单测 |
| AC17 | 台账生命周期：`method_change` 无法 supersede；同层 active 唯一；`K=3` 未满不写入；间隔 < `min_phase_obs` 拒绝写入；校验和不匹配 → 不追加 | 单测（4 条） |
| AC18 | `period_check` 三态：pending 不阻断 applied 但 credibility ≤ medium；fail → applied=false；pass → 正常 | 单测 + 产物断言 |
| AC19 | `clip_bounds=[-3,3]` 固定；`clip_hit_ratio>5%` → `degraded="clip_saturation"`；性能 benchmark P95 < 8s（超时回落 `N_eval=12`） | 单测 + benchmark |
| AC20 | 运行态语义：失败运行不计数不清零、候选变化重置、`stable_runs≥3` 才写台账、未就绪时 `degraded="ledger_not_ready(n/3)"`；`eval_mode="fallback"` 时 `credibility≤medium` 且 `n_eval_actual/fallback_reason` 齐全 | 单测（模拟失败运行 + 超时） |
| AC21 | 天文锚**可复现**：同一 `ephemeris_version` 下重算 `phase_deg` 逐点一致（`hash` 相同）；**只在那张表的网格点上比对**（不插值），容差 `1e-6`；评估粒度固定为**月**，与 `data_cutoff` 对齐；表外时点 `degraded="astro_table_out_of_range"` 且 `present=false`；`days_since_conjunction` 为**展示用派生值**，不受月粒度约束 | 单测（历表直算 vs 查表网格点比对 + 越界用例） |
| AC22a | 天文锚**必标争议（产物层）**：`disputed=true`、`usage=display_only`、`affects_gate=false`、`astronomy_only=true`、`phase_offset_prior=null`；`present=false` 时无 `phase_deg`；`phase_quadrant` 取值 ∈ {Q1,Q2,Q3,Q4} 且不得含经济阶段字样 | 单测 + 产物断言（P9 可独立验收） |
| AC22b | 天文锚**必标争议（展示层）**：前端渲染「争议假说·非共识」徽标；图例文案与 §六 逐字一致；`present=false` 时整块不渲染 | 组件测试（随 P4 验收） |
| AC23 | 天文锚**不改门禁**：同一输入下 `enabled=false/true` 两版产物的 `theory.series / theory.hash / calibration.applied / credibility / period_check` **逐字段相同**（用 AC1 的同一 hash 比对器做双产物 diff，m4）；且 `astro_anchor` 出现在非康波层或 `three_line` 内时 schema 校验失败 | 单测（开关对照 + 越层/越界断言） |
| AC24 | Tab 清单一致性：`CycleTab` 联合类型与 AUDIT 的 6 项清单（`overview / curves / allocation / solar / evidence / research`）逐一对应；三线渲染只出现在 `curves` 内，不得出现在其他 Tab | 类型断言 + 组件快照 |

---

## 九 · 分期

| 阶段 | 内容 | 依赖 | 改码 |
|---|---|---|---|
| P0 | 本 v0.2 复审 + 云端现状核查 | — | 否 |
| P1 | 台账机制 + 分段谐波 + `three_line.py` + 库兹涅茨/朱格拉三线 + **滚动评估** | P0 | 是（40） |
| P2 | 门禁与失败态（触界/形状/低可信 → 禁 forecast）+ 覆盖率检验 + FDR/Clark-West | P1 | 是（40） |
| P3 | 基钦 shadow 三线 + nesting 归因报告 | P2 | 是（40） |
| P4 | 前端三线渲染 + 禁用原因 + 归因提示 + 可访问性 | P1/P2 | 是（3.1） |
| P5 | 跨周期探索性分析（独立度量 + H3 主判据 + 候选概率） | P3 | 是（40） |
| P6 | 减半迁移到 `three_line.v1`（旧字段双写一个版本后删除） | P1 | 是（40/3.1） |
| P7 | 云端部署（build→restart）+ AC14 | P4 | 否（部署） |
| P8 | （可选）契约新增 `three_line_protocol`，人工 PR | P7 | 是（62） |
| P9 | 天文相位背景带（§3.10）：`astro_anchor.py` + 离线相位表 + 康波层字段 + 前端背景带与争议徽标 | **P1 + P4**（AC22a 随 P9 验收；AC22b 随 P4 验收） | 是（40/3.1） |

---

## 十 · 风险与回滚

| 风险 | 处置 |
|---|---|
| 理论线被读成"应该值/承诺" | 图例固定文案；节点显示 `ledger_version` 与模板方法；禁止出现在结论句 |
| 小样本过拟合 | 台账冻结 + 滚动 origin + ≥1 周期重叠 + 有界参数 + FDR + Clark-West |
| 触界被误读 | 触界即 `applied=false` + 禁 forecast + 玫瑰徽标 |
| 跨周期被当结论 | 标 `exploratory=true`；H2 仅描述；不进门禁；页面标"未通过检验" |
| 天文相位被读成"科学背书" | 恒定 `disputed=true` + 「争议假说·非共识」徽标 + 图例写明"行星几何位置，与经济阶段无映射（非因果、不计权）"；`affects_gate=false` 由 AC23 机器保证；`rejected_mappings` 写死否决 |
| 波形标定仍不匹配 | `shape_mismatch` 显式诊断，禁止包装成"校准生效" |
| 台账误写/分叉 | 只增不改 + `version` + `superseded` 机制 + 单测校验单调性 |
| 云端数据滞后 | 显示 `data_cutoff` 与滞后天数；跨端不合并 |
| 日更拖慢 | 滚动评估三层 < 4s；失败隔离，`exit 0` |
| 回滚 | 删除 `three_line` 块即恢复现状；台账与修订日志独立文件可保留；前端 fail-open |

---

## 十一 · 评审意见处置对照

| 评审编号 | 处置位置 | 结论 |
|---|---|---|
| M1 理论线不独立 | §2.3 / §3.2 / AC1 | 已改：台账冻结 |
| M2 z-score≠振幅标定、β 边界误报 | §2.1 / §3.3 / AC6 | 已改：两步标定 + `beta_ols_raw` + `shape_mismatch` |
| M3 样本外未定义 | §3.4 / AC4 | 已改：滚动 origin + `actual_rt` |
| M4 重叠不足半周期 | §3.5 / AC5 | 已改：≥1×P_obs，high ≥2× |
| M5 跨周期共同方法偏差 | §3.8 / AC9 | 已改：独立度量 + H3 主判据 + exploratory |
| M6 低可信仍外推 | §3.7 / AC6/AC7 | 已改：三态禁 forecast |
| M7 PIT 统计对象错 | §3.6 / AC8 | 已改：覆盖率 + 二项检验 |
| M8 nesting 归因缺失 | §3.9 / AC10 | 已改：归因前置，未完成不降级 |
| M9 对称谐波 | §2.3 / §3.1 | 已改：分段非对称谐波 |
| m1 双 schema 拖延 | §九 P6 | 已改：P1 即双写，P6 删除 |
| m2 配色冲突 | §六 视觉规范 | 已改：统一替换并同步图例/快照 |
| m3 revision_log 被覆盖 | §五 独立文件 | 已改 |
| m4 双配置漂移 | §五 加载优先级 | 已改：覆盖 + diff 日志 |
| m5 产物体积 | §六 体积 | 已改：≤420KB + 降采样 |
| m6 验收工具未指定 | §七 / AC14 | 已改：`agent-browser` + nginx/3001 双检 |
| m7 边界与可访问性 | AC13 / §六 | 已改 |
| m8 康波缺来源链接 | §1.2 非目标 | 已改：指向 RESEARCH §2.6 |
| 统计-多重比较 | §3.5 / §3.6 | 已改：BH-FDR + Clark-West |
| 统计-嵌套模型 DM | §3.6 | 已改：Clark-West |
| R1 覆盖率仍可能样本内 | §3.6 / AC15 | 已改：滚动预测区间；insample 仅展示 |
| R2 t 检验未处理自相关 | §3.6 / §四 / AC16 | 已改：HAC |
| R3 台账 supersede 语义 | §3.2 / AC17 | 已改：结构 + 两类允许 + 单 active + 版本号 |
| R4 台账写入过早 | §3.2 / §五 / AC17 | 已改：K=3 稳定 + 间隔校验 + `ledger_state` |
| R5 门禁与归因冲突 | §3.5 / §3.9 / AC18 | 已改：`period_check` 三态 |
| R6 `r` 全局强加 | §2.3 / §四 | 已改：按层配置，缺省 1.0 + `asymmetry_source` |
| R7 `clip` 边界未定义 | §3.3 / §四 / AC19 | 已改：±3σ + `clip_hit_ratio` |
| r1 性能是承诺 | AC19 | 已改：benchmark P95 + 回落 |
| r2 `supported` 语义 | §四 | 已改：三值语义说明 |
| r3 AC1 缺契约前提 | §八 AC1 | 已改：加"契约不变"前提（见 AC1 注） |
| r4 前端可读性 | §六 | 已改：三线图与节点层分离，高度 ≥140px |
| r5 体积估算 | §六 | 已改：实测后再定阈值 |
| r6 台账单点故障 | §3.2 / §五 | 已改：校验和 + 备份 |
| 自增 a 失败运行计数 | §3.2 / AC20 | 已改：只计成功，失败不清零；未就绪披露进度 |
| 自增 b 回落态未记录 | §3.4 / §四 / AC20 | 已改：`eval_mode/n_eval_actual/fallback_reason` + 封顶 medium |
| **M1** astro_anchor 父路径不存在 | §3.10.3(1) / §四 / AC23 | 已改：定为 `cycles.kondratieff.astro_anchor` 顶层键；`three_line.astro_anchor` 出现即失败 |
| **M2** t0 二义 | §3.10.1 / §四 | 已改：`t0_policy="fixed_epoch"`，`t0` 固定；另设派生字段 `days_since_conjunction` |
| **M3** 周期比可用≠相位锚可用 | §3.10.6 / §四 / AC22a | 已改：删经济阶段映射；新增 `phase_offset_prior=null` + `astronomy_only=true`；映射须单独评审 |
| **M4** AC21 容差不可达 | AC21 | 已改：网格点比对 + `1e-6`；评估粒度固定为月；越界即 `present=false` |
| **M5** AC22 依赖未体现 | AC22a/AC22b / P9 | 已改：拆产物层与展示层；P9 依赖改 `P1 + P4` |
| **M6** phase_band 方向语义 | §3.10.1 / §3.10.6 / §四 / §六 | 已改：`phase_quadrant ∈ {Q1..Q4}`；图例"与经济阶段无映射"；禁止经济措辞 |
| m1 disputed 无法升级 | §3.10.3(2) | 已改：新 `ephemeris_version` + 人工 PR + `reviewed_by`，禁代码层开关 |
| m2 SPICE 内核未说明 | §3.10.1 | 已改：内核只在离线生成时用一次，不入库不入镜像；只提交 CSV + 校验和 |
| m3 P_astro 敏感性缺失 | §3.10.1 | 已改：60.0 vs 59.58 在 52.5y 内仅差 2.2°，写入说明 |
| m4 AC23 对比工具未指定 | AC23 | 已改：复用 AC1 的 hash 比对器做双产物 diff |
| m5 表外行为未定义 | §3.10.1 / AC21 | 已改：`degraded="astro_table_out_of_range"` + `present=false`，禁外推 |
| m6 "AC1–AC20 语义不变"表述过宽 | §〇.2 | 已改：改为"数值语义不变；新增禁止仅约束天文锚" |

---

## 十二 · 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-19 | 初稿：三线口径、有界校正、PIT/DM 门禁、跨周期 H1–H3、产物契约、前端/云端、AC1–AC11、P0–P8 |
| v0.1-confirmed | 2026-12-19 | 用户确认三项口径：谐波为主/平均形态对照；跨周期放 P5 默认关闭；触界即降级、违例即降档 |
| v0.2 | 2026-12-19 | 按评审 9 Major + 8 Minor 修订：冻结台账、分段谐波、伪实时滚动评估、≥1 周期重叠、跨周期降为探索性、三态禁 forecast、覆盖率替代 PIT、归因前置、FDR/Clark-West、双 schema 即时迁移 |
| v0.3 | 2026-12-19 | 按复审 7 Major + 6 Minor 修订：覆盖率改滚动预测区间、HAC 标准误、台账 supersede 结构+单 active+K=3 稳定写入、`period_check` 三态、`r` 按层缺省对称、`clip` ±3σ、`ledger_state` 与 benchmark、AC 扩至 19 条 |
| v0.3.1 | 2026-12-19 | 补两处自增机制：失败运行不计数不清零 + 未就绪披露 `ledger_not_ready(n/3)`；回落态强制落字段并封顶 medium；AC 扩至 20 条 |
| v0.4 | 2026-12-19 | 按用户「经济周期与天文周期对齐」调研结论新增 §3.10 天文相位背景带（仅康波层、`display_only`、默认关闭、恒定 disputed）；新增 `rejected_mappings` 否决清单（黑子/Gleissberg/Hale/Schwabe/ENSO 五条，量化依据为每轮相位漂移 87°–187°）；新增 `astro_anchor` 产物字段与 AC21–AC23；新增 P9。三线核心机制与 AC1–AC20 未变 |
| v0.4.2 | 2026-12-19 | 定稿：按 [REVIEW v0.4.1](./docs/REVIEW-SPEC-62-理论实际校正三线-v0.4.1.md) N1–N3 快修 —— 示例数值改 `36.3 / "Q1" / 2192`（原 71.4/Q2/2640 三方不自洽，N1）、§3.10.2 关闭态补全三字段（N2）、AC21 明确 `days_since_conjunction` 不受月粒度约束（N3）。规则文本与 AC1–AC20 未变 |
| v0.4.3 | 2026-12-20 | 对齐澄清（不改机制）：§五 增"产物边界"——`solar` 走 `p1c_solar.py` / `allocation` 走 `asset_alloc.py`，本 SPEC 独占 `p1b` 改造权；§六 明确三线位于 `curves` Tab 内、引用 6 Tab 统一清单；新增 AC24（Tab 清单一致性）。AC1–AC23 数值语义未变 |
