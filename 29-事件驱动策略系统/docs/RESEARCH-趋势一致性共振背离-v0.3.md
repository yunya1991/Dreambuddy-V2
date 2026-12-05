# RESEARCH — 趋势一致性共振与背离（v0.3）

> 日期：2026-12-02　版本：v0.3（生产基线校正稿，基于 v0.2 与 2026-12-02 代码复核）
> 用途：探讨在 29 域事件驱动研究中，用 40 域（三屏融合编码器趋势判别）或 43 域（战略承接多周期融合）替换/补强弹性机制的趋势方向侧，与 29 事件方向做共振/背离对比
> 结论：**方向可继续，但必须先以「23 ESS 方向」为真实生产基线（A0）；40 的 B 组受 E3 shadow 未通过阻塞、43 的 C 组完全不可跑。当前只建议做 Stage 0 只读测量，不做生产接入。**

---

## 0. v0.3 相对 v0.2 的关键修正

| # | v0.2 | v0.3 修正 | 依据 |
|---|---|---|---|
| 1 | 基线 A = close 20 周期斜率，视为“当前生产” | **新增 A0 = 23 域 `ess_top_direction`（真实生产优先源）**；斜率降级为 A（兜底基线） | [data_pipeline.py:L245-254](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/23-四层闭环自进化交易架构/dreambuddy_evolution/adapters/data_pipeline.py#L245-L254)、[event_driven_strategy.py:L541-558](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/event_driven_strategy.py#L541-L558) |
| 2 | 43 路径写作 `40-周期神经网络系统/43-战略承接推演层/...` | 修正为根目录 `43-战略承接推演层/strategic_extension/cycle_state_adapter.py` | 实际目录结构 |
| 3 | B 组“走 12 ensemble 接口” | 明确 **12 域 `ml/algo_ensemble.py` 目前未注册 40 编码器候选**（仅 LightGBM），B 只能探索性直连并标注偏差 | [algo_ensemble.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/12-三屏趋势系统/ml/algo_ensemble.py) |
| 4 | C 组“43 就绪后跑” | 明确 **43 `load_encoder_outputs()` 恒返回 `{}`，C 组当前不可跑**，仅登记为后续条件项 | [cycle_state_adapter.py:L92-98](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/43-战略承接推演层/strategic_extension/cycle_state_adapter.py#L92-L98) |
| 5 | 准入判据只要求 B > A | 改为 **B > A0**（真实生产基线），并把 A0 vs A 列为必报基线质量指标 | 决策相关性 |
| 6 | 未评估弹性通道收益上限 | 新增：弹性只调仓位 0.79–1.30，收益上限有限，需与 29 其他优化方向比优先级 | `position_scale = 1 + elasticity × 0.3` |

---

## 1. 背景与动机

29 域事件驱动策略的核心假设是「事件 → 方向」。单看事件方向会遗漏一个关键维度：**事件方向与当前市场趋势是否一致**。

- 事件方向与趋势**共振**（顺势事件）→ 趋势延续性强，仓位可放大
- 事件方向与趋势**背离**（逆势事件）→ 延续性弱，更可能被均值回复吸收，仓位应缩小

29 已预留 `ELASTICITY_TREND_FOLLOW=1.0 / ELASTICITY_MEAN_REVERT=-0.7` 与仓位修正 `1.0 + elasticity × 0.3`，但**趋势方向侧取决于上游传入的信号质量**，这是本研究要评估的对象。

**收益上限提示（v0.3 新增）**：弹性通道只影响仓位 ±30%（0.79–1.30），不改变开仓方向与是否开仓。即使 40 信号显著更好，其增量收益也受此上限约束——应与 29 近期其他优化（tier4 校准、技术确认软权重、M1 模型）比较优先级，不宜默认排最前。

---

## 2. 29 域现状与真实基线（v0.3 重写）

趋势方向判定逻辑（[_detect_trend_direction](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/event_driven_strategy.py#L541-L558)）为三级优先：

| 优先级 | 基线 | 来源 | 说明 |
|---|---|---|---|
| **1（生产主路径）** | **A0：`ess_top_direction`** | 23 域 `ESSDirectionProvider.get_top_direction()` → [data_pipeline.py:L245-254](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/23-四层闭环自进化交易架构/dreambuddy_evolution/adapters/data_pipeline.py#L245-L254) 写入 `kline_data` | 由 23 演化系统 ESS 基因/动作分数得出；`self._ess is None` 或异常时置 `""` |
| 2（兜底） | A：close 20 周期首尾差 | `kline_data["close"][-20:]`，`recent[-1]` vs `recent[0]` | 注意：是首尾比较，**不是线性回归斜率**（注释与实现不一致） |
| 3 | neutral | 数据不足 20 根 | 弹性返回 0（不受影响） |

**因此**：

- v0.2 把「20 周期斜率」当生产基线是**错的**；它只是 ESS 缺失时的兜底。
- 若 ESS 输出覆盖率高，则 40 的真正竞争对象是 **ESS 方向（A0）**，不是斜率。
- 若 ESS 输出稀疏，则生产实际大量走斜率兜底——这本身就是一个可观测的基线缺口，需先用数据量化（§5 Step -1）。

弹性映射（[_compute_elasticity](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/event_driven_strategy.py#L513-L539)）：

| 事件 | 趋势 | elasticity | 仓位 |
|---|---|---|---|
| long | long | +1.0 | ×1.30 |
| short | short | +1.0 | ×1.30 |
| long | short | −0.7 | ×0.79 |
| short | long | −0.7 | ×0.79 |
| 任一 neutral | — | 0.0 | ×1.00 |

---

## 3. 40 / 43 信号盘点与可用性（v0.3 修正）

### 3.1 40 域 P6 编码器

| 项 | 内容 |
|---|---|
| 形态 | 周/日/1H 三屏 token 拼接 + 时间框架位置编码 → Encoder（2 层 / d_model=64 / 105,795 参数）→ 池化 + MLP → `UP / DOWN / NEUTRAL` + 校准概率（**三屏融合全局判别，不是单屏 1h 方向**） |
| 标签窗口 | 周 4 bar / 日 7 bar / 1H 24 bar，阈值 ±0.75%–7% |
| 状态 | E2 通过同口径基线（WF acc 0.364 / IC 0.150 vs 0.342 / −0.008）；**E3 shadow 未通过**：`ready=false`、`n_predictions=9`、`span_weeks=0`、需 ≥4 周、PSI 未达标 |
| 质量风险 | holdout（n=461）acc 0.330 ≈ 随机 0.333；类别 UP 307 / DOWN 39 / NEUTRAL 115，**DOWN 仅 8.5%** |
| 接入路径 | SPEC 定位应经 **12-三屏趋势系统/ml/algo_ensemble.py**；**实测该文件当前只封装 LightGBM，无 40 编码器候选** → B 组只能探索性直连 `encoder_trend_model.pt` |
| 入口 | [SPEC_encoder_trend_classifier.md](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/40-周期神经网络系统/docs/SPEC_encoder_trend_classifier.md)、`40/scripts/p6_e3_shadow_run.py` |

### 3.2 43 域战略承接推演层（路径修正）

| 项 | 内容 |
|---|---|
| 形态 | 消费 40 P6 输出 + 多周期融合 + 战略层承接（长周期视角） |
| 状态 | [cycle_state_adapter.py:L92-98](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/43-战略承接推演层/strategic_extension/cycle_state_adapter.py#L92-L98)：`load_encoder_outputs()` **恒返回 `{}`**，注释明确「P6 E3 跑通后再接入」 |
| 结论 | **C 组当前不可跑**，仅登记为条件项 |

### 3.3 可用性矩阵（v0.3 新增）

| 实验组 | 依赖 | 当前状态 | 可否执行 |
|---|---|---|---|
| A0（ESS） | 23 `ess_top_direction` | 生产在跑，需量化覆盖率 | ✅ 只读 |
| A（斜率） | close 序列 | 现成 | ✅ 只读 |
| B（40） | E3 shadow 通过 + 12 注册（或直连） | **未通过 / 未注册** | ⚠️ 仅探索性 |
| B'（五档） | B | 同 B | ⚠️ 仅探索性 |
| C（43） | 43 接入编码器 | **恒空** | ❌ 不可跑 |
| D（交叉确认） | A0 + B | B 阻塞 | ⚠️ 条件性 |

---

## 4. 接入方案（研究阶段，离线不动生产）

```
        event_direction (29 域，不变)
                  │
                  ▼
     ┌────────────────────────────┐
     │  _compute_elasticity()     │  (纯函数拷贝，不 import 生产模块)
     └─────────────┬──────────────┘
                   │ trend_direction 来源（可切换）
     ┌─────────────┼──────────────┬──────────────┐
     ▼             ▼              ▼              ▼
 A0. ESS 方向   A. 20期首尾差   B. 40 编码器   C. 43 融合
 (生产主路径)    (生产兜底)     (直连，探索)   (不可跑)
     └─────────────┴──────────────┴──────────────┘
                   ▼
              elasticity → position_scale = 1 + e·0.3
```

- 不修改 `event_driven_strategy.py`；离线脚本拷贝纯函数版逻辑。
- B 组若直连模型，必须在报告中标注「绕过 12 集成校准，与生产正确路径可能偏差」。
- C 组在 43 接入前不实现（避免造伪数据）。

---

## 5. 实验设计

### 5.0 前置核查（v0.3 重排，顺序不可跳过）

**Step -1 — 生产基线可得性（新增，最高优先）**
- 统计历史事件切片中 `ess_top_direction ∈ {long, short}` 的覆盖率（非空率）
- 覆盖率 ≥ 60%：A0 为有效生产基线；< 60%：说明生产大量依赖斜率兜底，需同时报 A 的占比与 A0≈A 的差异
- 覆盖率 < 20%：本研究应转为「先修趋势源可得性」，而不是比较 40

**Step 0 — 40 自身有效性**
- 在 29 事件切片上评估 40 holdout accuracy / direction_ic / DOWN 召回率
- 不通过（acc ≤ 0.333 或 direction_ic < 0.1 或 DOWN 召回 < 30%）→ B 组结论归因「40 信号质量不足」，不否定共振/背离思路

**Step 0.5 — 时标对齐 & 共线性**
- 时标：同一时刻 40 三屏融合判别 vs 29 事件方向的一致率、与前瞻 N bar 收益方向的一致率
- 共线性：`event_direction` 与 A0 / A / B 的一致率矩阵；任一路 > 80% 则共振/背离区分度不足
- neutral 事件：主分析排除；另设「无方向对照组」看前瞻收益绝对值（衡量弹性对波动的预测力）

### 5.1 对比矩阵（v0.3 修正）

| 组 | 趋势源 | 弹性 | 目的 | 状态 |
|---|---|---|---|---|
| **A0** | 23 `ess_top_direction` | 三档 | **真实生产基线** | 必跑 |
| A | close 20 期首尾差 | 三档 | 兜底基线；量化 A0 vs A 差距 | 必跑 |
| B | 40 编码器（直连，探索） | 三档 | 是否优于 A0 | Step 0 通过后跑 |
| B' | 40 校准概率五档 | 五档 | 连续弹性是否优于三档 | B 后按需 |
| C | 43 融合 | 三档 | 融合是否优于 40 | ❌ 不可跑 |
| D | A0 与 B 一致采信、冲突降级中性 | 三档 | 交叉确认是否降噪 | B 后可跑 |

**主分析（唯一准入依据）**：**B vs A0 at N=4**。
**必报基线质量**：`A0 vs A` 的 IC 差与一致率——若两者接近，说明 ESS 未生效，先修可得性。

### 5.2 样本、功效与实现要点

- 数据：29 历史 event_context + kline + **同刻 `ess_top_direction`**（A0 必需，历史样本需含该字段或可从 23 产物回填）
- 样本量：≥1000 事件切片；功效（α=0.05、power=0.8、双侧）：n=500→最小可检测 IC 0.087；n=1000→0.061；n=2000→0.043
- 不足 1000：回放补并标注实际功效；<500 标记「探索性，不可做准入推断」
- 前瞻窗口 N=1/2/**4（主）**/8；收益 `log(close[t+N]/close[t])`，按事件方向取符号
- B' 五档：按 40 校准概率**等频五分位**，阈值样本内拟合后冻结（防前视）
- 实现注意：A 是「首尾差」而非回归斜率，离线复刻必须与生产完全一致，否则基线不可比

### 5.3 衡量指标

| 指标 | 计算 | 判定 |
|---|---|---|
| IC / Spearman | elasticity vs 前瞻收益 | B 需优于 **A0** |
| 共振组 vs 背离组收益差 | 分组均值差 + 检验 | 背离组 n<30 用 bootstrap 95% CI |
| 胜率分层 | 按 elasticity 分桶 | 单调性；每组 n<30 合并桶 |
| 连续背离段 MDD | `1 + elasticity×0.3` 模拟，各路径同口径 | 不劣于 A0 |

### 5.4 准入判据（研究阶段）

**同时满足**：
1. Step -1 通过（A0 覆盖 ≥60%，或已明确 A0≈A 的替代口径）
2. Step 0 通过（40 自身有效）
3. **B 的 IC > A0 的 IC**，相对改善 ≥5% 且绝对 |IC| ≥0.05
4. 共振−背离收益差 ≥ 成本阈值（滑点+手续费核定）且显著
5. 连续背离段 MDD ≤ A0
6. 报告中必须附 `A0 vs A` 基线质量对照

**不满足** → 维持现状，记录负向结论并区分归因（40 模型质量 / 思路无效 / ESS 可得性）。

其余分析（B' / D / N=1,2,8）为探索性，仅报告效应量。

---

## 6. 研究问题（v0.3）

1. **基线质量（新增前置）**：23 ESS 方向在当前事件样本上的覆盖率与预测力如何？A0 相比斜率 A 是否有实质优势？
2. **有效性（主问题）**：40 三屏融合判别是否**优于 A0**，更能预测事件后趋势延续性（elasticity IC）？
3. **互补性**：A0 与 40 一致/冲突时，收益是否有可分离差异（D 组）？
4. **粒度**：三档是否足够，还是 40 校准概率五档更好（B' 组）？
5. **时标**：43 战略层（就绪后）是否比 40 更适配 29 事件半衰期（C 组，当前不可跑）？

结论只回答这些问题，不推导生产上线方案。

---

## 7. 风险与边界（v0.3 增补）

| 风险 | 说明 | 应对 |
|---|---|---|
| **基线错配（v0.3 新增，最高）** | v0.2 用斜率当生产基线，会高估 40 的增益 | 以 A0 为主基线；必报 A0 vs A |
| **ESS 覆盖稀疏（v0.3 新增）** | `ess_top_direction` 可能大量为空，生产实际走斜率 | Step -1 先量化；<20% 先修可得性 |
| 40 信号质量弱 | holdout acc≈随机、DOWN 8.5%、E3 未过 | Step 0 硬门禁；不通过归因模型质量 |
| 12 未注册 40 | B 直连非生产路径 | 结论标注探索性；接入前需 12 侧改造 |
| 43 恒空 | C 组不可跑 | 不实现、不造数据；登记条件项 |
| 长时间背离 → 逆势开仓 | −0.7 弹性 | 专测连续背离段 MDD；恶化则加背离持续度熔断 |
| 时标错配 | 40 为周/日/1H 融合，事件为小时级 | Step 0.5 一致率 + 前向命中率 |
| 前视泄漏 | 推理/训练两侧 | t 时刻切窗；冻结权重与阈值；确认 40 训练 embargo |
| 样本不足/不平衡 | <1000；背离组 n 小 | 功效表标注；bootstrap；下采样对照 |
| 多重比较 | 多组×多 N | 预指定 B vs A0 at N=4 唯一主分析 |
| **弹性收益上限** | 只影响仓位 0.79–1.30 | 与 29 其他优化方向比优先级，不默认最高 |

---

## 8. 执行步骤与产出（v0.3）

> **Stage 0 已执行（2026-12-02）**：A'（mom20 代理）IC≈−0.02、组差 CI 跨 0；A0/A_exact/B/C 均因数据缺失阻塞。结果见 [实验报告 v0.1](./RESEARCH-趋势一致性共振背离-实验报告-v0.1.md)。主分析仍不可做，下一步是 ESS 快照与 symbol/close 回连。

**Stage 0（现在可做，只读）**：
1. 编写 `29/scripts/research_trend_consistency.py`（纯函数弹性 + A0/A/B 三路 + 指标）
2. 跑 Step -1（ESS 覆盖率）、Step 0（40 有效性）、Step 0.5（时标/共线性）
3. 产出测量报告：**A0 vs A vs B 的 IC / 分组收益 / 一致率矩阵**

**Stage 1（低成本）**：若 A 明显弱于 A0 但 A0 覆盖不足，先修趋势源可得性；若 A0 覆盖良好但 IC 低，再考虑升级趋势源（多周期 EMA/ADX/ATR 归一），未必需要 40。

**Stage 2（条件性）**：40 E3 shadow 通过 + 12 注册候选（或评审通过直连）后，跑 B 组正式对比。

**Stage 3**：43 接入编码器后再评估 C。

**产出**：`29/docs/RESEARCH-趋势一致性共振背离-实验报告-v0.1.md`（Stage 0 结果 + 归因 + 是否进入 Stage 2 的建议）。
**不包含**：生产接入方案、部署与上线时间线。

---

## 9. 版本与评审记录

| 项 | 内容 |
|---|---|
| v0.1 | 2026-12-02 初稿 |
| v0.2 | 2026-12-02 按 `REVIEW-RESEARCH-趋势一致性共振背离-v0.1.md` 修 P0/P1/P2 |
| **v0.3** | 2026-12-02 生产基线校正：新增 A0（23 ESS）、修正 43 路径、标明 B/C 阻塞、准入改为 B vs A0、新增收益上限与 Stage 0 优先 |
| 核查依据 | `23/adapters/data_pipeline.py`、`29/event_driven_strategy.py`、`12/ml/algo_ensemble.py`、`43/strategic_extension/cycle_state_adapter.py`、`40/e2_training_report.json`、`40/shadow_status.json` |

**本文档定位**：纯研究探讨，不修改生产代码、不影响 29 现有运行。
