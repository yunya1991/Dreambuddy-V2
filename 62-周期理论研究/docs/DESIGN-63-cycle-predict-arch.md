# DESIGN-63 · 周期预测与配置 · 架构链路图

> 对应 SPEC：[SPEC-63-周期预测与配置-v0.1](../SPEC-63-周期预测与配置-v0.1.md)
> 日期：2026-12-21　口径：入口 → 模块 → 调用方向 → 域边界 → 写盘产物
> 图例：实线 = 本次新增；虚线 = 只读复用（不改）；灰底 = **本次不改**

---

## 1. 主链路（调度 → 引擎 → 产物 → API → 前端）

```mermaid
flowchart TD
    subgraph Sched["调度层（deploy/systemd）"]
        T1["dreambuddy-cycle-realtime.timer<br/>（既有，SPEC-62 V5）"]
        T2["dreambuddy-cycle-predict.timer<br/>【新增】事件驱动 + 每日兜底"]
    end

    subgraph WO["62-周期理论研究（定义域，只读）"]
        C1["theory_contract.v1.json"]
        C2["schemas/cycle_predict.v1.schema.json<br/>【新增】"]
    end

    subgraph W40["40-周期神经网络系统（实现域）"]
        E0["cycle_realtime.py<br/>（既有，不改）"]
        E1["cycle_forecast.py<br/>（既有，v1.2 仅加性字段）"]
        E2["cycle_predict.py<br/>【新增】"]
        E3["cycle_predict_core.py<br/>【新增：KM / Beta / BH / 转移矩阵】"]
        E4["cycle_realtime_core.py<br/>（既有，被 import，不改）"]
        E5["asset_alloc.py<br/>（既有，零改动）"]
        P0[("cycle_realtime.json")]
        P1[("cycle_forecast.json")]
        P2[("cycle_predict.json<br/>【新增】")]
        P3[("allocation_plan.json")]
    end

    subgraph DAL["19-数据访问层（只读）"]
        D1[("dreambuddy_core.db<br/>mm_metrics")]
    end

    subgraph FE["3.1-FRONTEND"]
        A1["/api/cycle/realtime（既有）"]
        A2["/api/cycle/forecast（既有）"]
        A3["/api/cycle/predict<br/>【新增】"]
        V1["curves 页首屏三段<br/>#realtime"]
        V2["＜details＞ 审计折叠区"]
    end

    T1 --> E0
    T2 --> E2
    E0 --> P0
    E1 --> P1
    E2 --> P2

    E2 -.->|import| E3
    E3 -.->|import| E4
    E2 -.->|只读| P0
    E2 -.->|只读| P3
    E0 -.->|只读| D1
    E2 -.->|只读| D1
    E1 -.->|只读| P0

    C2 -.->|校验| P2
    C1 -.->|只读 phase_table| E2
    E5 -.->|产出| P3
    P2 ==>|residual_months + tier<br/>单向：predict → forecast| E1

    P0 --> A1
    P1 --> A2
    P2 --> A3
    A1 --> V1
    A2 --> V1
    A3 --> V1
    A1 --> V2
    A2 --> V2
    A3 --> V2
```

---

## 2. 计算链（引擎内部 8 步）

```mermaid
flowchart LR
    S1["S1 载入<br/>realtime / forecast / allocation"] --> S2["S2 相位段样本<br/>bry_boschan / quadrant_path"]
    S2 --> S3["S3 KM 条件生存<br/>S(t|e)"]
    S3 --> S4["S4 点日期 + ci50/ci90<br/>+ 三口径分歧"]
    S3 --> S5["S5 分季度概率表<br/>8–12 季"]
    S2 --> S6["S6 转移矩阵<br/>P(from→to)"]
    S6 --> S7["S7 方向概率<br/>Beta 后验 + BH 校正"]
    S4 --> S8["S8 配置倾斜<br/>tilt = w × matrix.delta"]
    S6 --> S8
    S7 --> S8
    S8 --> OUT[("cycle_predict.json")]
    S5 --> OUT
    S4 --> OUT
    S7 --> OUT
```

---

## 3. 域边界与越界点

| 边界 | 允许 | 禁止 | 本次状态 |
|---|---|---|---|
| 62 → 40 | 契约、schema、params 版本 | 62 内写计算 | ✅ 只在 62 写 schema/SPEC |
| 40 → 19 | 只读 `mm_metrics` | 写 DAL、补造序列 | ✅ 只读 |
| 40 → 62 | 只读 `theory_contract` | 写理论结论 | ✅ 只读 |
| 40 内部 | `cycle_predict.py` → `cycle_predict_core.py` → `cycle_realtime_core.py` | 第三套拐点检测实现 | ⚠️ **风险点 R1** |
| 预测 → 配比 | 产 `allocation_tilt` 建议（`applied=false`） | 写 `allocation_plan.json`、改 `asset_alloc.py` | ⛔ 本次不碰 |
| 预测 → 窗口 | 产 `residual_months`（相对锚**月数**，无日历串） | 自出 `from/to` 或 `YYYY-MM` 日历 | ✅ 日历由 forecast 组装 |
| **依赖方向** | `realtime → predict → forecast → 前端` 单向 | `predict` 读 `cycle_forecast.json`（会成环） | ✅ R1-修复：predict 不读 forecast |
| 前端 | 只渲染、不重算 | 日期加减 / 比例乘法 | ⚠️ **风险点 R2** |

---

## 4. 阻塞与回滚

| 场景 | 处置 |
|---|---|
| `cycle_predict.json` 生成失败 | forecast 退 v1.1（无预测字段），前端三段中第二段显示「预测不可用」，位置带与倾斜条仍可用 |
| `cycle_realtime.json` 过期 > 1 月 | 整份 `status=degraded`，不出点日期，只保留方向概率 |
| holdout 未跑 | 全层 tier 上限 `experimental`，前端统一「未验证」徽标 |
| 配比口径争议 | `allocation_tilt` 整段置 `null`，前端回退到「读 allocation_plan.json」 |

**回滚粒度**：新产物与新增 API 均可独立删除，既有 `cycle_realtime.json` / `cycle_forecast.json` 契约不破（加性字段删掉即回到 v1.1）。

---

## 5. 本次不改清单（防越界）

- `40-周期神经网络系统/scripts/asset_alloc.py` —— 零改动
- `40-周期神经网络系统/allocation_plan.json` —— 只读
- `40-周期神经网络系统/scripts/cycle_realtime.py` —— 零改动
- `62-周期理论研究/theory_contract.v1.json` —— 只读
- `19-数据访问层/**` —— 只读
- `cycle_forecast.json` 的既有 E-AC1–17 字段语义 —— 不动，只加字段
