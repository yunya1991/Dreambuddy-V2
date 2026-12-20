# 架构链路图 · 康波约束层（DESIGN-40-kondratieff-constraint-arch）

> 对应 SPEC：`SPEC-KONDRATIEFF-CONSTRAINT-v0.1.md`（v0.1 draft）
> 本图只画调用方向与域边界，不含文件:行与函数实现（实现细节留给 Plan）。

```mermaid
flowchart TD
  subgraph ENTRY["入口"]
    CLI["CLI / 调度<br/>asset_alloc（--as-of 必填）"]
    API["/api/cycle/allocation<br/>只读白名单透传"]
  end

  subgraph F40["40 周期神经网络系统（本次改）"]
    P1B["p1b 相位产物<br/>theory_cycle.json<br/>（只读消费）"]
    CFG["康波约束配置<br/>kondratieff_constraint.v1.json<br/>（新增）"]
    SAA["SAA 文献先验<br/>（不动）"]
    TAA["TAA 计权<br/>美林 .47 / 朱格拉 .29 / 基钦 .24<br/>康波 0.0（不动）"]
    KC["康波约束层<br/>cap / floor / 风险预算<br/>只收紧（新增）"]
    CLAMP["既有 clamp<br/>±5pp · rel 50% · crypto 20 · cash 8<br/>（不动）"]
    BT["band / turnover<br/>（不动）"]
    OUT[("allocation_plan.json<br/>+ kondratieff_constraint")]
  end

  subgraph NOCHG["本次不改（域边界）"]
    P40R["40 其它产物<br/>nesting / solar / rotation"]
    P15["15 域漂移告警<br/>只读消费 allocation_plan"]
    P23["23 域门禁 / 交易链路"]
    P62["62 前端<br/>Tab 总数 6 · 子页不变"]
  end

  CLI --> SAA --> TAA --> KC --> CLAMP --> BT --> OUT
  P1B -. 只读相位 .-> KC
  CFG -. 只读规则 .-> KC
  OUT --> API
  OUT -. 只读 .-> P15

  KC -. 禁止调用 .-> P23
  KC -. 禁止写 .-> P40R
  API -. 禁止写 .-> OUT
  P62 -. 禁止重算 .-> OUT

  classDef newc fill:#1b2f1f,stroke:#34d399,stroke-width:1.5px,color:#d1fae5
  classDef nochange fill:#1e293b,stroke:#475569,color:#94a3b8
  classDef store fill:#0f2438,stroke:#38bdf8,color:#e0f2fe
  classDef entry fill:#241a35,stroke:#a78bfa,color:#ede9fe
  class KC,CFG newc
  class SAA,TAA,CLAMP,BT,P1B,P40R,P15,P23,P62 nochange
  class OUT store
  class CLI,API entry
```

## 越界点（红线）

| 越界方向 | 判定 | 说明 |
|---|---|---|
| 约束层 → 23 域门禁 / 交易链路 | 禁止 | 约束层只产出份额字段，不产方向、不进交易 |
| 约束层 → 其它 40 产物 | 禁止写 | 只读相位，不反写 `theory_cycle` / `nesting` |
| 前端 → 产物重算 | 禁止 | 前端只渲染 `kondratieff_constraint`，零重算 |
| 15 域 → 40 调用 | 禁止 | 15 域只读产物做告警，不回调 40 |

## 与 SPEC 对应

- SPEC §6 计算顺序（SAA → TAA → 约束层 → clamp → band/turnover → 产物）↔ 图中主链一致。
- SPEC §8 降级（相位缺失 / 配置缺失 / 归一化漂移）不改变链路，仅影响 KC 节点内部状态，详见数据图。
- SPEC §12 三图清单第 1 项。

## 自检（链路图 ↔ SPEC）

| 检查 | 结果 |
|---|---|
| SPEC 提到的入口（CLI / API）都在图里 | ✅ |
| SPEC 提到的新增模块（约束层、配置）都在图里 | ✅ |
| 图里没有 SPEC 未授权的调用（如约束层写其它产物） | ✅（已用禁止线标注） |
| 不动项已标注（SAA/λ/clamp/band/15/23/62） | ✅ |
