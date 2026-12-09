# 时序融合预测与 42/50、22 双通道技术设计

> 版本：v0.1
> 日期：2026-12-08
> 状态：独立复审通过（2026-12-08）
> 类型：跨系统棕色字段扩展，HLD + 接口设计
> 范围：29 事件驱动、42 神经网络交易协调层、50 NN 主矛盾评估器、22 执行引擎

## 1. 设计范围与约束

29 已有两类来源不同、可独立进化的预测能力。analog 从历史事件、事件结果和后续真实收益中估计条件分布；实时事件推演从当前事实、consensus、预测市场和事件落地结果中估计场景。两者保留各自的训练、校准、样本和版本，融合层只读取带 `as_of` 的不可变快照。[Data-backed]

融合结果经 42 发布到 50，由 50 在 NN 闭环链内综合裁决。23 是独立对照系统，不 import、不读取其运行时状态，也不在 29→42→50 链中。22 继续只读 `event_veto_state.json`，仅消费达到独立门禁阈值的投影。[Data-backed]

本期只落地 shadow。不得写 18/19 生产表，不得自动晋升模型，不得改变现有 live 门禁结果；场景证据不足时不生成融合方向。[Data-backed]

## 2. 系统结构

```mermaid
graph LR
    H[历史真实事件与后续收益] --> A[29 analog 独立预测]
    F[当前事实与预测市场] --> R[29 实时事件推演独立预测]
    A --> X[29 时序交叉验证与场景混合]
    R --> X
    X --> S[event_signal.v1 全量影子信号]
    X --> V[event_veto_state 达标门禁投影]
    S --> B[42 SignalBus]
    B --> N[50 NN 综合裁决]
    V --> E[22 拦截或平仓]
    P[事件落地与后续真实收益] --> Q[分源校准与融合评分]
    Q --> A
    Q --> R
    Q --> X
```

analog 和实时事件推演只向融合层提供证据，不能互相写入对方的训练状态。50 只读 42 总线，新增 payload 不改变其执行权、风控和单标的单出口约束。22 与 42 共享同一个 `forecast_id` 用于审计，但字段和准入规则独立。[Expert judgment]

## 3. 时序与场景模型

### 3.1 两类预测对象

场景集合固定为 `above / in_line / below`，表示事件实际值相对当期 consensus 的位置。资产预测对象仍为 `up / down / neutral` 方向及 1d、5d、20d、60d 收益分布。场景概率不能直接当作资产方向概率。[Expert judgment]

对历史案例，只有 `actual` 和 `consensus` 同时存在时才生成场景标签：`surprise > 0` 为 above，`< 0` 为 below，数值容差 `1e-12` 内为 in_line。已有 `surprise` 可作为差值来源，但不得用实际值正负代替相对预期场景。缺失时标记 `scenario_unlabeled`。[Expert judgment]

### 3.2 事前预测

实时事件推演向融合层提供场景概率 `P(S=s | F_t, PM_t)`、证据时间和来源。analog 在相同事件类型、资产桶及相似邻居内，分别估计各场景下的历史资产响应。融合分布按场景概率加权的经验混合分布计算：[Expert judgment]

\[
P(R_h\mid D_t)=\sum_s P(S=s\mid F_t,PM_t)\,P(R_h\mid S=s,H_t)
\]

方向概率由混合后的历史样例权重计算；区间从混合样本重新求加权分位数，不能直接平均各场景分位数。任一正概率场景缺少历史响应时，本次融合为 unavailable，不得丢弃该场景后把剩余概率归一化成确定答案。[Expert judgment]

### 3.3 事件落地与事后校验

事件落地后，真实场景由 actual 与 consensus 确定，可形成 one-hot 场景证据；资产后续收益到达后，再分别评价场景预测、analog 条件响应和融合预测。所有评价使用同一 `forecast_id`，按 1d、5d、20d、60d 成熟度分段入库，禁止在结果未成熟时提前计分。[Expert judgment]

当前真实 `event_cases.jsonl` 有 2520 行，但 consensus 覆盖为 0，pm_implied_bps 覆盖也为 0。因此本期真实 shadow 运行允许全部输出 `scenario_evidence_unavailable`；这表示输入缺口，不得用合成概率填补生产产物。[Data-backed]

## 4. 模块设计

| 模块 | 责任 | 输入 | 输出 | 明确边界 |
|---|---|---|---|---|
| `analog_forecast` | 在现有 analog 邻居内增加分场景真实响应 | as-of 合格历史案例、目标事件、资产桶 | 原有 analog 字段 + `scenario_distributions`、`scenario_reasons`、`scenario_coverage` | 不读取实时场景概率，不改原 analog 结果 |
| `event_scenario_fusion` | 校验场景证据并计算经验混合分布 | analog 快照、场景概率、融合 as_of | 融合方向、概率、分位、证据血缘、降级原因 | 不训练模型，不修改两个来源 |
| `event_fusion_signal` | 把可用融合结果映射为 `event_signal.v1` | 融合预测、有效期、shadow 模式 | 42 可消费信号 | 不直接下单，不把概率伪装成门禁强度 |
| `build_event_fusion` | 编排只读快照和原子落盘 | `cycle_forecasts.json`、可选场景证据文件 | `event_fusion_state.json` | 无证据时保留审计，不生成方向 |
| 42 `event_fusion_adapter` | 以独立 source 发布融合信号 | `event_fusion_state.json` | `source=29-event-fusion` 的 SignalSchema | 不合并或覆盖旧 `29-event`，不写回 29，不做门禁 |
| 50 `bus_reader` | 将融合信号识别为候选证据 | 42 信号 | `event_forecast` 或 `opening_veto` 角色 | 不读 23，不直接执行；live 排除 shadow 融合证据 |
| 22 既有 veto 消费 | 执行达标的门禁投影 | 既有 VetoState | 拦截或平仓意图 | 不读融合原始概率，不消费低于阈值的信号 |

依赖方向保持 `29 → 42 → 50` 与 `29 → 22`，29 不 import 42/50/22。[Data-backed]

## 5. 数据与接口契约

### 5.1 场景证据 `event_scenario_evidence.v1`

场景证据由实时事件推演或事后结果投影提供，当前没有标准化 PM→三场景映射，因此调用方必须显式提供，不得由融合层猜测。[Data-backed]

| 字段 | 类型 | 约束 |
|---|---|---|
| `schema_version` | string | 固定 `event_scenario_evidence.v1` |
| `event_id` | string | 与目标 case_id 或登记的事件 ID 对齐 |
| `event_type` | string | `cpi/fomc/nfp` 等已登记类型 |
| `release_at` | ISO8601 | 与目标事件发布时间一致 |
| `as_of` | ISO8601 | 不得晚于融合 as_of |
| `phase` | string | `pre / release / post` |
| `scenario_probabilities` | object | 键限 above/in_line/below；值有限且非负；总和必须大于 0，归一化结果需留审计 |
| `source` | string | 例如 prediction_market、macro_actual；不得缺省 |
| `observed_scenario` | string/null | 仅事件落地后由真实 actual/consensus 推导 |
| `degraded` | string[] | 缺共识、市场低流动性等来源降级原样保留 |

证据时间晚于融合 as_of、事件标识不一致、概率含负数/NaN，分别返回 `future_scenario_evidence`、`event_identity_mismatch`、`invalid_scenario_probabilities`，不产出融合方向。[Expert judgment]

### 5.2 analog 分场景响应

`scenario_distributions` 以 above/in_line/below 为键。每项包含 `n`、`n_eff`、`direction_prob`、`horizons` 和 `samples`。每个 sample 必须含 `case_id`、场景内归一化 `weight`、以及 `returns={1d,5d,20d,60d}`。距离只用于现有邻居选择；场景内权重严格沿用现有 `time_weight`：`w(i,s)=time_weight(i)/Σtime_weight(j,s)`，融合权重为 `scenario_probability(s) × w(i,s)`，再计算混合方向与分位。缺少任一场景时该项为 null，并在所属 analog 结果中通过 `scenario_reasons` 记录原因（缺数据场景为 `scenario_unlabeled`，有数据场景为 null）；`scenario_coverage` 汇总被标注与未标注的邻居数（`labeled/unlabeled`），用于一眼判断 consensus 覆盖缺口。原有 `direction_prob/horizons/neighbors` 保持原值。[Data-backed]

### 5.3 融合状态 `event_fusion_state.json`

| 字段 | 含义 |
|---|---|
| `schema_version` | `event_fusion.v1` |
| `updated_at / mode` | 快照时间；本期固定 shadow |
| `signals` | 仅包含通过全部校验的 `event_signal.v1` |
| `unavailable` | 每个未融合目标的 `event_id/bucket/reason` |
| `counts` | available、unavailable、degraded 数量 |
| `input_summary` | 输入侧可观测性：`as_of`、`evidence_count`、`scenario_evidence_sources`、`analog_scenario_coverage`(labeled/unlabeled)、`analog_labeled_targets` |
| `source_versions` | analog、场景证据及融合算法版本 |

每个可用信号的 payload 至少携带 `forecast_id`、原始 analog 摘要、场景证据摘要、`scenario_probabilities`、`evidence_as_of`、`fusion_as_of`、`quantiles`、`degraded`、`veto_active=false` 和 `gate_mode=shadow`。原始证据字段不得被融合值覆盖。[Expert judgment]

### 5.4 42→50 契约

42 继续使用现有 SignalSchema，但融合流使用独立 `source=29-event-fusion`，与旧 `29-event` 同时存在，避免总线按 `(source,symbol)` 去重时互相覆盖。新 source 需登记 registry、运行白名单和 50 映射；新增内容放在 payload，不要求 50 新增必填顶层字段。融合信号顶层 `direction ∈ long/short/neutral`，`confidence` 为融合方向概率，`horizon=days`；`direction_bias` 取 `P(up)-P(down)`，`risk_exposure_hint` 不超过 `abs(direction_bias)`。[Expert judgment]

50 仅对 `source=29-event-fusion` 且显式 `veto_active=false` 的非零信号标记 `decision_role=event_forecast`、`affects_decision=true`。旧流角色真值表固定如下，避免 shadow VetoState 投影发生迁移回归：[Data-backed]

| source | veto_active | 非零 bias 的 50 角色 |
|---|---|---|
| `29-event` | 缺失 / true / false | 均保持现状 `opening_veto` |
| `29-event-fusion` | false | `event_forecast` |
| `29-event-fusion` | true | `opening_veto`，本期不会产生 |

50 live 输入必须排除 `gate_mode!=live` 的融合证据，shadow 输入可消费并标记。fusion 在 50 使用 `external / 11-family / C7 / days / event_shock` 映射，shadow 初始 raw weight 为 0.15，TTL 为 24h；该权重不加入 legacy `EXTERNAL_SOURCES` 与目标权重集合，不得改变旧源权重归一化基线。同 symbol 已产生 fusion path 时，旧 `29-event` 与 `11-event-arbitrage` path 让位，避免事件双票；只过滤合成结果，不删除或改写输入 evidence，其他 symbol 不受影响。并存、乱序、总线重载、融合过期不删除旧信号和 legacy 三种 veto_active 取值均需测试。[Expert judgment]

### 5.5 22 门禁投影

> 本节的门禁合成、阶段窗口、PM 质量门槛、语义校验与上线准入已细化为独立契约：
> [`SPEC-融合门禁分层与上线准入-v1.0.md`](./SPEC-融合门禁分层与上线准入-v1.0.md)。如有冲突，以该 SPEC 为准。

22 的接口和文件不变。现有参考默认值为开仓 0.75、平仓 0.85，但它们是旧门禁强度阈值，不是融合概率阈值。[Data-backed]

本期不自动生成新的 live VetoState。后续若申请启用，必须提供独立校准后的 `gate_score`，满足 `0 ≤ gate_score ≤ 1`、方向非 neutral、证据新鲜、模式 live，且开仓或平仓分别达到对应阈值。普通低置信和证据分歧只影响 42 信号；是否保留独立硬风险双禁需另列策略，不得与低置信自动双禁混用。[Expert judgment]

## 6. 运行、失败与可观测性

融合编排为只读、幂等、原子写。缺文件、损坏 JSON、非法概率、未来证据、场景响应不完整均只影响对应目标，不阻断其他目标，也不覆盖既有 `event_signal_state.json` 或 `event_veto_state.json`。[Expert judgment]

42 对两个 source 分别执行 `(source, symbol)` 最新值去重；融合状态由夜间任务每日刷新，文件级最大年龄为 25h，单条信号仍严格要求 `expires_at` 在未来。融合状态缺失、过期或无有效信号时只停止新融合信号发布，不删除既有 `29-event`，也不触碰既有总线文件。50 对新增 payload 做宽容读取，但 `event_signal.v1` 既有的方向、偏置、有效期校验继续执行。[Expert judgment]

每次 shadow 运行记录可用/不可用数量、原因分布、场景概率来源、analog 样本量和输入 as_of，统一写入 `input_summary`：`evidence_count` 与 `scenario_evidence_sources` 暴露证据侧缺口，`analog_scenario_coverage` 与 `analog_labeled_targets` 暴露 analog 侧 consensus 覆盖缺口。不得把 unavailable 计成 neutral 预测，也不得把无信号解释为零风险。[Expert judgment]

## 7. 独立进化与评分

analog 可独立调整相似度、时间衰减、邻居选择和响应分布；实时事件推演可独立调整预测市场校准、事实映射和场景概率。两者版本均写入融合血缘，融合层只更新混合与校准逻辑。[Expert judgment]

场景预测使用 Brier/log loss，相对真实 above/in_line/below 结果评分。资产方向使用三分类 Brier/log loss，区间使用 CRPS 和覆盖率。融合必须分别与 analog-only、实时场景-only 对照，并按事件簇做配对 bootstrap；事件落地前的快照与后续成熟结果按 forecast_id 对齐。[Research-backed：Gneiting & Raftery 的严格适当评分规则]

42 信号晋升与 22 门禁晋升分开。22 额外要求误拦、误平和成本后结果不恶化；既有 29 的 Brier 改善至少 5%、shadow 30 天要求继续适用。阈值不得根据同一评估集事后挑选。[Data-backed]

## 8. 验收标准

| ID | 类型 | 验收条件 |
|---|---|---|
| AC-1 | rule | analog 原输出逐字段不变，新增场景分布只读历史且通过 as-of 防未来测试 |
| AC-2 | rule | actual/consensus 缺失时不生成场景标签；actual 正负不能替代 surprise |
| AC-3 | rule | 场景概率非法、身份不一致或来自未来时无融合信号，并返回确定原因 |
| AC-4 | rule | 混合方向概率与分位由加权样本计算；正概率场景缺失时不得静默归一化 |
| AC-5 | rule | 融合 payload 同时保留 analog 与实时证据血缘，原始字段不可被覆盖 |
| AC-6 | rule | 未达 22 阈值的可用信号仍可经 42 到 50，且 `veto_active=false` |
| AC-7 | rule | 50 将非门禁融合信号识别为 `event_forecast`，23 无运行时依赖 |
| AC-8 | rule | 融合失败不改变既有 event_signal 或 VetoState，22 文件字节不变 |
| AC-9 | rule | 无场景证据的真实 shadow 运行断言 `signals=[]`，逐 target 原因与 counts 一致，且既有 event_signal/VetoState 哈希不变；已知答案的隔离 fixture 另行验证混合与双通道 |
| AC-10 | rubric | 29、42、50 相关测试通过，真实冒烟和依赖方向可由产物复核 |
| AC-11 | rule | `29-event` 与 `29-event-fusion` 在并存、乱序、重载和融合过期时互不覆盖；旧流缺失 veto_active 的角色不变 |

## 9. 变更与回退

新增代码和测试优先，既有 analog 字段、42 总线 schema、50 执行契约、22 VetoState 均不破坏。需要修改的既有行为仅限：42 新增独立只读融合 publisher；50 仅对新 source 按显式 `veto_active` 区分预测证据与开仓否决，并在 live 排除 shadow 融合证据。旧信号兼容测试必须先于修改失败，再完成实现。[Expert judgment]

回退时停止融合编排并移除 42 的融合状态输入即可，既有事件信号与 22 门禁独立运行。本期不提交、不推送、不部署、不重启云端服务，除非用户另行确认。[Data-backed]
