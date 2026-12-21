# DESIGN-64 · 多维评分与案例类比推演 · 架构链路图

> 对应 SPEC：[SPEC-64-多维评分与案例类比推演-v0.1](../SPEC-64-多维评分与案例类比推演-v0.1.md)
> 日期：2026-12-21　口径：入口 → 三层（数据/理论/案例）→ 调用方向 → 域边界 → 写盘产物

---

## 1. 三层主链路

```mermaid
flowchart TD
    subgraph SCHED["调度（deploy/systemd）"]
        T0["dreambuddy-cycle-pipeline.timer<br/>（既有日更）"]
        T1["dreambuddy-cycle-predict.timer<br/>（SPEC-63）"]
        T2["dreambuddy-cycle-analog.timer<br/>【新增】季度为主 + 日兜底"]
    end

    subgraph L1["L1 多维数据层（推演基础）"]
        D1[("19 DAL · mm_metrics<br/>fred / okx / yfinance<br/>fear_greed / social_volume / etf_flow")]
        M1["标准化<br/>滚动 z → tanh"]
        M2["去重<br/>|ρ|>0.80 保留长序列"]
        M3["五维分 S_d ∈ [−1,1]<br/>cycle/fund/tech/sent/macro"]
    end

    subgraph L2["L2 周期框架层（周金涛四周期嵌套）"]
        R1["cycle_realtime.json<br/>（既有，只读）"]
        M4["相位组合 phase_key<br/>+ elapsed_months"]
        M5["层强度三分位分层<br/>layer_effect 实测<br/>（不用阶段标签）"]
    end

    subgraph L3["L3 案例类比层（历史经验库）"]
        C1["案例库<br/>in_sample 2000-01..2014-12"]
        C2["相似度检索<br/>cos + elapsed + phase硬过滤"]
        C3["top-k=8 同年去重"]
        C4["强度分档<br/>强/中/弱/负/无方向"]
    end

    subgraph SYN["合成"]
        S1["grade_analog ∈ −1..+2"]
        S2["cycle_predict.json<br/>（SPEC-63，只读）<br/>residual_months / p_turn"]
        S3["allocation_tilt 合成<br/>双确认取小 / 冲突归零"]
        S4["allocation_timeline<br/>季度快照 append-only"]
    end

    subgraph OUT["产物 + 展示"]
        O1[("cycle_analog.json")]
        O2[("allocation_timeline.json")]
        O3[("cycle_predict.json<br/>allocation_tilt")]
        AP["/api/cycle/analog【新增】"]
        FE["curves 页 M0-A3 倾斜条<br/>+ 类比卡 + 季度时间线"]
    end

    T0 --> D1
    T2 --> M1
    D1 --> M1 --> M2 --> M3
    R1 --> M4
    M3 --> C2
    M4 --> M4b["硬过滤：kitchin 同相位"]
    M4b --> C2
    C1 --> C2 --> C3 --> C4
    C4 --> S1
    S1 --> S3
    M5 --> S3
    S2 --> S3
    S3 --> O1
    S3 --> O3
    S3 --> S4 --> O2
    M3 --> O1
    C3 --> O1
    O1 --> AP --> FE
    O2 --> AP
    O3 --> AP
```

---

## 2. 计算顺序（严格串行，防循环）

```mermaid
flowchart LR
    A["cycle_realtime.json"] --> B["cycle_analog.py<br/>L1→L2→L3→cycle_analog.json"]
    B --> C["cycle_predict.py<br/>（SPEC-63）"]
    C --> D["cycle_forecast.py<br/>组装日历"]
    D --> E["前端"]
    B --> F["allocation_timeline.json<br/>季度追加"]
```

> 依赖方向：`realtime → analog → predict → forecast → 前端`。`analog` **不读** `predict`/`forecast`，避免 SPEC-63 已修的循环重演。

---

## 3. 域边界与越界点

| 边界 | 允许 | 禁止 | 风险 |
|---|---|---|---|
| 62 → 40 | 契约、schema、权重表 | 62 内写计算 | — |
| 40 → 19 | 只读 `mm_metrics` | 写 DAL、补造序列 | — |
| 40 → 18 | **新增 yfinance 标的配置**（10 行业 ETF + 14 龙头 + COPX） | 改采集框架 | ⚠️ **R1 新外部数据源** |
| 40 → `asset_alloc.py` | 无 | 任何改动 | ⛔ 零改动 |
| `allocation_plan.json` | 只读 | 写回 | ⛔ 零改动 |
| 产物间 | `analog → predict` 单向 | `analog` 读 `predict` | ⚠️ **R2 循环** |
| 前端 | 只渲染 | 重算分数/档位 | ⚠️ **R3** |
| 板块/龙头 | `mode=cross_section` 截面排序 | 用 2000-2014 案例库硬套（数据不存在） | ⚠️ **R4 方法可行性** |

---

## 4. 失败与回滚

| 场景 | 处置 |
|---|---|
| yfinance 断供 | 板块/龙头整块 `degraded`，只保留加密+商品；前端灰显 |
| 某维 `coverage_ratio<0.5` | 该维 null，权重重归一化 |
| `n_analogs<5` | `insufficient`，不出方向与档位 |
| 相位与类比冲突 | `grade_final=0` + `reason=signal_conflict` |
| `cycle_realtime` 过期 >1 月 | 整份 `status=degraded` |
| 季度重跑 | 同 `run_hash` no-op；`params_version` 变更则追加 `rev=2`，旧行保留 |

---

## 5. 本次不改清单

- `40/scripts/asset_alloc.py`、`allocation_plan.json`
- `40/scripts/cycle_realtime.py`、`cycle_realtime_core.py`
- `62/theory_contract.v1.json`、`19-数据访问层/**`
- SPEC-63 的 `allocation_tilt` 公式（只新增 `grade_analog` 输入）

---

## 6. 外部数据断供降级路径（P1 补录，2026-12-21）

`yahoo_long` 是非官方接口，限频与断供是**必然事件**而非异常。整块降级不得阻塞主链：

```mermaid
flowchart TD
    A[18 域 yfinance 采集] -->|成功| B[mm_metrics source=yahoo_long]
    A -->|单标的失败| C[degraded: 该标的保留上次快照]
    A -->|连续 3 日全失败| D[degraded_block: 板块/龙头整块不可用]
    B --> E[L1 五维打分]
    C --> E
    D --> F[L3 案例检索改走长序列池]
    F --> F1[NASDAQCOM / DCOILWTICO / XAU<br/>覆盖 28–64 年]
    E --> G[cycle_analog.json]
    G --> H{asset_signals 是否有数}
    H -->|有| I[正常出 pred / n_eff / grade_analog]
    H -->|无| J[tier=insufficient<br/>action=maintain / grade=0]
    F1 --> I
    D -.不影响.-> K[cycle_predict / cycle_forecast<br/>相位与日期链路]
    J --> L[前端倾斜条显示「数据缺失，维持基准」]
```

**三条硬约束**

| # | 约束 |
|---|---|
| D1 | 断供**不得**让 `cycle_predict.json` 失败——相位与日期链路与本图无依赖 |
| D2 | 断供标的必须 `tier=insufficient` 且 `action=maintain`，**禁止**用上一次 `pred` 顶替（会变成静默前视） |
| D3 | 降级事件写入 `cycle_analog.json#degraded_reasons[]`，前端必须可见，不允许只写日志 |

---

## 7. 相似度计算链路（v0.5 重构，2026-12-21）

```mermaid
flowchart TD
    A[cycle_realtime.layers.kitchin] --> A1[period_est_months<br/>实测周期长度]
    A --> A2[elapsed_months<br/>当期已走月数]
    A --> A3[phase_path 已结束段]
    B[18 域 mm_metrics] --> B1[五维指标序列]
    B1 --> B2[滚动稳健 z → tanh]
    B2 --> B3[S_d 五维分]
    B1 --> B4[基钦方向强度 D]
    A3 --> C[案例候选池]
    B4 --> C
    C -->|方向符号相反| X[直接排除<br/>不进权重]
    C -->|方向同号| D[四项相似度]
    B3 --> D
    A1 --> D
    A2 --> D
    D --> E[0.70 五维 + 0.15 环形相位<br/>+ 0.10 方向强度 + 0.05 周期数]
    E --> F[去重：同年同资产留 sim 最高]
    F --> G[核加权 exp − 1−sim / h]
    G --> H{四项标准差均 > 0.01}
    H -->|否| H1[重构失败<br/>禁止调带宽绕过]
    H -->|是| I[n_eff 中位数 ∈ 4,6]
    I -->|是| J[variant=kernel]
    I -->|否| K[variant=equal<br/>h_calibrated=false]
```

**门禁要点**：`H` 与 `I` 是两级串联——先证明四项有方差，再证明 `n_eff` 落带。跳过 `H` 只盯 `I`，就会出现 V2 那种「各项恒定、`n_eff` 恒等于 M」的假通过。
