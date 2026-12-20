# DESIGN-62-N2 · 数据消费图（Mermaid）

> 配套：[架构链路图](./DESIGN-62-N2-arch.md) · [前端设计图](./DESIGN-62-cycle-tabs-frontend.html)
> 原则：**producer 唯一、consumer 只读、前端零重算**；缺数据走降级，不补造。

## 一 · 血缘

```mermaid
flowchart LR
  subgraph SRC["数据源（本次不新增采集）"]
    M1[("mm_metrics<br/>GPDI / BUSINV / ISRATIO / HOUST")]
    M2["契约 phase_table（康波人工分期）"]
    M3["params nesting_view 阈值<br/>pos_gap_strong=0.15<br/>ratio_tolerance=0.40<br/>selfcheck_tolerance=0.35"]
  end

  subgraph P["producer · 40 p1b_theory_cycle.py"]
    C1["cycles.kondratieff|kuznets|juglar|kitchin<br/>phase / phase_deg / 转折点"]
    C2["build_nesting_view()"]
  end

  ART[["theory_cycle.json#nesting_view"]]

  subgraph A["API · route.ts white-list"]
    W1["pickNestingView()<br/>逐键裁剪 + 数组 map"]
  end

  subgraph U["consumer · 前端（只渲染）"]
    U1["useTheoryCycle<br/>NestingView 类型"]
    U2["CycleCurves · 子页 A<br/>康波相位带 / 四周期卡 / 减半子分支"]
    U3["CycleNestingSystem · 子页 B<br/>M1 / M2 / M3 / M4"]
    U4["V1 龙头资产 · V2 新闻<br/>（N2 仅占位，不取数）"]
  end

  M1 --> C1 --> C2
  M2 --> C2
  M3 --> C2
  C2 --> ART --> W1 --> U1
  U1 --> U2
  U1 --> U3
  U4 -.占位.-> U3
```

## 二 · 字段契约（`nesting_view.v1` → API → 组件）

| 产物键 | 类型 / 单位 | API 是否透传 | 消费组件 | 空/降级表现 |
|---|---|---|---|---|
| `schema` | string | ✅ | 全局 | 非 `nesting_view.v1` → 整块灰显 |
| `display_only` / `not_for_execution` | bool（恒 true） | ✅ | 页脚徽标 | 缺失按 true 处理但不伪造 |
| `degraded` | string \| null | ✅ | 顶部提示条 | 非空 → 琥珀降级条，隐藏 M2/M4 数值 |
| `layers[]` | 4 条 | ✅ 逐键 | 子页 A 四周期卡 + M1 相位条 | 缺层 → 该卡「未生成」 |
| `layers[].phase_deg` | 0–360 deg | ✅ | 相位条位置 / 距段末 | null → 不画游标 |
| `layers[].phase_half` | `first`/`second` | ✅ | 相位条分段 | 缺 → 按 `phase_deg < 180` 显示但标「推定」 |
| `layers[].direction` | **恒 null** | ✅（仅 null） | — | 出现非 null → 测试失败（N-AC2） |
| `layers[].period_years` | 年 | ✅ | 卡片「周期长度」 | null → 显示 `—` |
| `layers[].source` / `credibility` / `disputed` | enum / string / bool | ✅ | 卡片脚注 | 缺 → 不显示该行 |
| `resonance.pairs` | 恰 6 条 | ✅ | M2 4×4 矩阵 | 条数 ≠ 6 → 整块灰显 + 告警 |
| `pairs[].pos_gap` | 0–1 | ✅ | 矩阵单元格 | — |
| `pairs[].label` | 强共位/同段/异段 | ✅ | 单元格配色 | — |
| `dominance_by_horizon` | `{1y,3y,10y,30y}` | ✅ | M2 表头注 | 缺 → 隐藏该注 |
| `constraint.tier` | strong/medium/weak | ✅ | M3 条配色 | 缺 → 灰色「未生成」 |
| `constraint.note` | 固定文案 | ✅ | M3 正文 | 缺 → 隐藏正文，不生成文案 |
| `constraint.historical_n` / `evidence_level` | int / C | ✅ | M3 脚注 | — |
| `ratio_check.ratio_observed` | 0–1 | ✅ | M4 | null → 「未计算」 |
| `ratio_check.verdict_by_6` / `by_9` | pass/violation | ✅ | M4 双口径 | — |
| `ratio_check.ratio_verdict` | 四态 | ✅ | M4 主徽标 | — |
| `ratio_check.ratio_verdict_raw` | 四态 | ✅ | M4 次行（降级前原判） | 仅当 `verdict_stable=false` 显示 |
| `ratio_check.sensitivity` | `{verdict_stable, flip_at_years, r_range}` | ✅ | M4 提示 | `verdict_stable=false` → 「结论不稳」优先于四态徽标 |
| `ratio_check.selfcheck` | 3 层 dev / margin | ✅ | M4 表 | 缺 → 隐藏表 |
| `windows` | 数组（N2 恒 `[]`） | ✅ | —（N3 使用） | 空数组正常 |
| `tech_regime` | `{current, cluster, next_candidate, evidence_level}` | ✅ | 子页 B 底部注 | 缺 → 隐藏 |

## 三 · 降级 / fail-open 路径

| 场景 | producer | API | 前端 |
|---|---|---|---|
| p1b 计算 `nesting_view` 异常 | `degraded` 写原因，其余键不变，`exit 0` | 照常返回 `degraded` | 顶部琥珀条 + 隐藏 M2/M4 数值，不抛错 |
| `theory_cycle.json` 缺失/损坏 | — | `success:false, degraded:true, hint` | 整页灰显（现有行为） |
| `nesting_view` 键缺失（旧产物） | — | `data.nesting_view = null` | 子页 B 显示「产物未包含 nesting_view，请重跑 p1b」 |
| `pairs` 条数 ≠ 6 | 不产出（degraded） | 原样返回 | 矩阵整块灰显 |

## 四 · 禁止项（图中已固化）

- 前端**不重算** `pos_gap` / `phase_half` / `ratio_observed`；
- 前端**不加**汇总分（无 `score` 字段）；
- API **不暴露** `direction` 的非 null 值（白名单强制 `null`）；
- 组件**不调用** p1b、不读 DAL、不读契约相位表以外的契约字段。
