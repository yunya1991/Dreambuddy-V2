# DESIGN-62-N2 · 架构链路图（Mermaid）

> SPEC：[SPEC-62-四周期嵌套融合-v0.1.md](../SPEC-62-四周期嵌套融合-v0.1.md)（v0.7）
> 前端设计图：[DESIGN-62-cycle-tabs-frontend.html](./DESIGN-62-cycle-tabs-frontend.html)（v0.5，目标态）
> 数据消费图：[DESIGN-62-N2-data.md](./DESIGN-62-N2-data.md)
> 范围：N1 已产出 `nesting_view`；本图只画 N2（API 白名单 + 前端两子页）。**资产配额 Tab / 太阳黑子 Tab 不在 N2**。

## 一 · 调用链

```mermaid
flowchart TB
  subgraph READ["只读输入（本次不改）"]
    DAL[("19 DAL · mm_metrics<br/>本地只读镜像")]
    CON["62 theory_contract.v1.json<br/>（N-AC9：零改动）"]
    PAR["40 config/theory_cycle_params.json<br/>nesting_view 阈值段（N1 已加）"]
  end

  subgraph P1B["40 p1b_theory_cycle.py（N1 已完成 · 本次不改）"]
    KD["kondratieff_layer<br/>读契约 phase_table"]
    BP["bandpass_layer<br/>kuznets / juglar"]
    KI["kitchin_layer<br/>库存·销售四阶段"]
    HV["halving 分支<br/>cycle4y_theory"]
    NV["build_nesting_view<br/>layers / resonance / constraint / ratio_check"]
  end

  ART[["40 theory_cycle.json<br/>顶层新增 nesting_view"]]

  subgraph FRONT_API["3.1 前端 API（本次改）"]
    RT["src/app/api/cycle/theory/route.ts<br/>+ pickNestingView 白名单"]
  end

  subgraph FRONT_UI["3.1 前端 UI（本次改）"]
    HK["useTheoryCycle.ts<br/>+ NestingView 类型"]
    WS["CycleWorkspace.tsx<br/>Tab 更名为「四周期嵌套理论」<br/>+ 子页状态 sub=curves|nesting"]
    CC["CycleCurves.tsx（子页 A · 改造）<br/>康波相位带（保留可点）<br/>+ 四张周期卡<br/>+ 减半并入基钦（子分支）"]
    NS["CycleNestingSystem.tsx（子页 B · 新增）<br/>M1 相位条 4 轨 / M2 4×4 矩阵<br/>M3 约束条 / M4 双口径徽标<br/>+ V1/V2 占位"]
  end

  DAL --> KD & BP & KI
  CON --> KD
  PAR --> NV
  KD & BP & KI --> NV
  HV --> ART
  NV --> ART
  ART --> RT
  RT --> HK
  HK --> WS
  WS --> CC
  WS --> NS

  classDef touch fill:#1e293b,stroke:#f59e0b,stroke-width:1.5px,color:#fde68a
  classDef noop fill:#0f172a,stroke:#334155,stroke-dasharray:4 3,color:#94a3b8
  class RT,HK,WS,CC,NS touch
  class DAL,CON,PAR,KD,BP,KI,HV,NV,ART noop
```

## 二 · 边界与越界点

| 边界 | 规则 | 本 Plan 处置 |
|---|---|---|
| p1b → 前端 | 只经 `theory_cycle.json` 与 `/api/cycle/theory` | 不新增直连，不读 DAL |
| 前端 → 契约 | `CycleCurves` 直读契约只为康波相位表 | 保持现状（N-AC9 不改契约） |
| `nesting_view` → 计权 | **禁止**进入任何权重/门禁/信号 | route 与组件均不暴露 `direction` 非空值 |
| 40 其他产物 | `halving` / `cycles` 原字段不动 | 只新增 `nesting_view` 透传，旧字段逐一保留 |
| Tab 清单 | N2 维持 4 Tab；6 Tab 属 N3/N4 | `CycleWorkspace` 断言 `TABS.length === 4` |

## 三 · 不动清单（虚线）

- `p1b_theory_cycle.py` 四层计算与写盘（N1 已交付）；
- `theory_contract.v1.json`（N-AC9，`git diff` 必须为空）；
- `/api/cycle/state|halving|strategy|execution`；
- `CycleOverview.tsx` / `CycleThinkingPanel.tsx` / `TheoryContractPanel`；
- 资产配额、太阳黑子（N3 / N4）。
