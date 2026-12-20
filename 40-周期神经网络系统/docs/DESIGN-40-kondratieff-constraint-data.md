# 数据消费图 · 康波约束层（DESIGN-40-kondratieff-constraint-data）

> 对应 SPEC：`SPEC-KONDRATIEFF-CONSTRAINT-v0.1.md` §5（契约）/ §6（顺序）/ §8（降级）
> 单位约定：份额 `%`（Σ=100）；偏移 `pp`；漂移 `pp`；状态为枚举字符串。

```mermaid
flowchart LR
  subgraph SRC["数据源（producer / owner）"]
    TC["theory_cycle.json<br/>cycles[kondratieff].phase<br/>owner: 40/p1b · C 级"]
    APARAM["alloc_params.v2.json<br/>λ = 美林 .47 / 朱格拉 .29 / 基钦 .24 / 康波 0<br/>owner: 40（不动）"]
    KCFG["kondratieff_constraint.v1.json<br/>caps / floors（相对 SAA，pp）<br/>risk_budget_pp · enabled<br/>owner: 40（新增）"]
    SAA["SAA 先验表<br/>份额 %（不动）"]
  end

  subgraph CALC["计算（40 / asset_alloc）"]
    TAA["TAA 权重 %<br/>（康波 λ=0，不参与）"]
    KCL["约束层<br/>cap = SAA + x<br/>floor = SAA − y<br/>四类风险合计 ≤ 4pp"]
    NORM["归一化 Σ=100<br/>被动漂移 ≤ 1pp 否则放弃"]
  end

  subgraph STORE["产物（producer: 40 asset_alloc）"]
    AP[("allocation_plan.json<br/>target % · deltas pp<br/>kondratieff_constraint{<br/>status · phase · rules_hit[] ·<br/>risk_budget · normalize_drift_pp · note}")]
  end

  subgraph CONS["消费（只读）"]
    API["/api/cycle/allocation<br/>白名单透传"]
    FE["资产配额卡说明行<br/>表 B 注记（hit=true 才显示）<br/>零重算"]
    AL["15 域漂移告警<br/>只读 target/deltas"]
  end

  subgraph DEG["降级 / fail-open 分支"]
    D1["相位缺失<br/>status=degraded<br/>target = 未约束 TAA"]
    D2["配置缺失/损坏<br/>status=config_missing"]
    D3["归一化漂移 >1pp<br/>放弃本期约束"]
    D4["旧产物无字段<br/>前端显示「未启用」"]
  end

  TC --> KCL
  KCFG --> KCL
  SAA --> TAA
  APARAM --> TAA
  TAA --> KCL --> NORM --> AP
  AP --> API --> FE
  AP --> AL

  TC -. 缺失 .-> D1
  KCFG -. 缺失 .-> D2
  NORM -. 漂移 .-> D3
  AP -. 旧版本 .-> D4
  D1 --> AP
  D2 --> AP

  classDef src fill:#0d2233,stroke:#38bdf8,color:#e0f2fe
  classDef calc fill:#1b2f1f,stroke:#34d399,color:#d1fae5
  classDef store fill:#241a35,stroke:#a78bfa,color:#ede9fe
  classDef cons fill:#1e293b,stroke:#64748b,color:#cbd5e1
  classDef deg fill:#2a1f0b,stroke:#f59e0b,stroke-dasharray:4 3,color:#fde68a
  class TC,APARAM,KCFG,SAA src
  class TAA,KCL,NORM calc
  class AP store
  class API,FE,AL cons
  class D1,D2,D3,D4 deg
```

## 字段契约（新增字段）

| 字段 | 类型 | 单位 | 缺失值 | 说明 |
|---|---|---|---|---|
| `kondratieff_constraint.schema` | string | — | `kondratieff_constraint.v1` | 版本 |
| `.status` | enum | — | `config_missing` | `applied / not_applied / degraded / config_missing` |
| `.phase` | enum | — | `—` | `recovery / prosperity / recession / depression` |
| `.literature_evidence` | string | — | `C` | 固定 C 级 |
| `.rules_hit[]` | array | pp | `[]` | `{rule, class, limit_pp, before_pp, after_pp, hit}`，按 class 字母序 |
| `.risk_budget` | object | pp | `—` | `{limit_pp, observed_pp, hit}` |
| `.normalize_drift_pp` | number | pp | `0` | 归一化被动偏移 |
| `.note` | string | — | 固定文案 | 「文献先验（C），仅作约束，不构成方向判断」 |

## producer / consumer 矩阵

| 数据 | producer | consumer | 是否重算 |
|---|---|---|---|
| 康波相位 | 40/p1b | 约束层 | 否（只读） |
| 约束规则 | 40 配置 | 约束层 | 否 |
| `target` / `deltas` | 40 asset_alloc | API、前端、15 告警 | 否（前端零重算） |
| `kondratieff_constraint` | 40 asset_alloc | API、前端 | 否 |

## 与 SPEC 对应

- SPEC §5.1 配置键 ↔ `KCFG` 节点（caps/floors/risk_budget_pp/enabled）。
- SPEC §5.2 产物字段 ↔ `AP` 节点与字段契约表一一对应。
- SPEC §8 四种降级 ↔ `D1–D4`。
- SPEC §12 三图清单第 2 项。

## 自检（数据图 ↔ SPEC）

| 检查 | 结果 |
|---|---|
| 每个产物键都有 producer 与 consumer | ✅（`kondratieff_constraint`、`target`、`deltas`） |
| 无「前端重算」路径 | ✅（FE 只渲染） |
| 降级 / fail-open 分支存在 | ✅（D1–D4） |
| 字段与单位齐（% / pp） | ✅（字段契约表） |
