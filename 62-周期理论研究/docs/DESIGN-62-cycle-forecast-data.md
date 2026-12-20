# DESIGN — 周期预测引擎 · 数据消费图（v0.2）

> 对应 SPEC：[SPEC-62-周期预测引擎-v0.2](../SPEC-62-周期预测引擎-v0.1.md)
> 原则：每个产物键有唯一 producer；前端零重算；缺输入走 fail-open，不补造；窗口 SOT 唯一在引擎。

```mermaid
flowchart LR
  subgraph DS["数据源"]
    DS1["62 契约 phase_table / asset_mapping<br/>人工版本化 · 证据 C"]
    DS2["FRED HOUST / GPDI / BUSINV / ISRATIO<br/>18 采集 → 19 DAL（已入仓）"]
    DS3["INDPRO / CPI<br/>美林代理口径（proxy=true）"]
    DS4["减半日期<br/>协议事实 A 级"]
    DS5["人工预注册窗口<br/>（N7 未落地 · 可缺）"]
  end

  subgraph CALC["既有计算（本次不改 · producer）"]
    P1["p1b_theory_cycle.py<br/>owner=40"]
    P2["merrill 双跑<br/>owner=40"]
    P3["asset_alloc.py<br/>owner=40"]
  end

  subgraph ART1["既有产物"]
    A1["theory_cycle.json#cycles<br/>phase: string / direction: 恒 null<br/>as_of_period / data_lag_months"]
    A2["theory_cycle.json#nesting<br/>ratio / consistent / violations<br/>nesting_view 兼容"]
    A3["theory_cycle.json#cycles.*.projection.window<br/>[from,to] YYYY-MM"]
    A4["runtime/merrill_dual_run_*.json<br/>quadrant: 枚举 / agree: bool"]
    A6["allocation_plan.json<br/>saa/target/deltas: % 与 pp<br/>constraints / run_hash"]
  end

  subgraph ENGINE["引擎（E1 新增 · producer）"]
    G1["cycle_forecast.py<br/>owner=40"]
    G2["规则台账读取<br/>owner=62 → L0 门禁"]
  end

  subgraph ART2["新产物（唯一 keys）"]
    F1["phases[]<br/>含 as_of_period / data_lag_months"]
    F2["nesting{}"]
    F3["clock{}<br/>含 modified_merrill=unresolved"]
    F4["windows[]<br/>SOT · kind/quality/status/granularity"]
    F5["asset_map[]<br/>claim_origin / class_mapping_origin"]
    F6["allocation{}<br/>含 kondratieff_constraint"]
    F7["capability{} / gaps[] / stale_inputs[] / stale_reasons[]"]
    F8["status: ok|degraded|stale<br/>not_a_forecast=true"]
  end

  subgraph SERVE["服务层"]
    V1{"读时校验<br/>schema / run_hash / 180 天"}
    S1["/api/cycle/forecast<br/>白名单只读<br/>owner=3.1"]
  end

  subgraph UI["前端消费（零重算）"]
    U1["M1 能力与状态条<br/>含 改造美林 未复原"]
    U2["M2 窗口总表<br/>单位: YYYY-MM / 个月 / open|expired"]
    U3["M3 资产映射表<br/>类归属: 本仓映射"]
    U4["M4 配比摘要<br/>单位: % / pp"]
    U5["M5 规则与缺口<br/>effective / unresolved / rejected"]
    U6["视觉: curves 第三子页（Tab 仍 6）"]
  end

  subgraph EXISTING["既有消费（不经引擎）"]
    E1["15 alloc_drift_alert.py<br/>直读 allocation_plan.json"]
  end

  T1["dreambuddy-cycle-forecast.timer<br/>季度触发（新增·唯一）"] --> G1

  DS1 --> G2
  DS1 --> P1
  DS1 --> G1
  DS2 --> P1
  DS3 --> P2
  DS4 --> P1
  DS5 -. "可缺" .-> G1

  P1 --> A1 --> G1
  P1 --> A2 --> G1
  P1 --> A3 --> G1
  P2 --> A4 --> G1
  P3 --> A6 --> G1
  G2 --> G1

  G1 --> F1
  G1 --> F2
  G1 --> F3
  G1 --> F4
  G1 --> F5
  G1 --> F6
  G1 --> F7
  G1 --> F8

  F1 --> OUT1["cycle_forecast.json"]
  F2 --> OUT1
  F3 --> OUT1
  F4 --> OUT1
  F5 --> OUT1
  F6 --> OUT1
  F7 --> OUT1
  F8 --> OUT1

  OUT1 --> V1
  V1 -->|"通过"| S1
  V1 -->|"hash 不一致 / 超期"| DG6

  S1 --> U1
  S1 --> U2
  S1 --> U3
  S1 --> U4
  S1 --> U5
  S1 --> U6

  A6 -. "既有直读" .-> E1

  subgraph DEG["降级 / fail-open 分支"]
    DG1["theory_cycle 缺失 → phases=[]<br/>status=degraded"]
    DG2["nesting_view 缺失 → nesting.unavailable<br/>clock.phase_tag=null"]
    DG3["merrill 缺失 → clock.merrill=null<br/>不沿用旧象限"]
    DG4["allocation 缺失 → allocation.unavailable<br/>不重算 / 不补造"]
    DG5["windows.json 缺失 → preregistered_available=false"]
    DG6["run_hash 不一致 / 输入超期<br/>status=stale<br/>usable_for_engine_context=false"]
    DG7["规则台账缺失 → rules_missing<br/>不得代码内硬编码顶替"]
    DG8["产物缺失 / schema 不符 / 超 180 天<br/>API not_ready → 前端「未就绪」"]
  end

  DG1 -.-> G1
  DG2 -.-> G1
  DG3 -.-> G1
  DG4 -.-> G1
  DG5 -.-> G1
  DG7 -.-> G1
  DG8 -.-> V1
```

## 字段契约（名称与单位）

| 产物键 | producer | 单位/取值 | consumer | 说明 |
|---|---|---|---|---|
| `phases[].phase` | p1b | 枚举（四阶段/扩张收缩/库存四态） | 引擎→前端 | 原样透传 |
| `phases[].direction` | p1b | **恒 `null`** | 引擎 | 出现非空即判上游缺陷 |
| `phases[].as_of_period` | p1b | `YYYY-MM` | 引擎→前端 | 逐层截止，顶层 `data_cutoff` 取最旧 |
| `phases[].data_lag_months` | p1b | 月（整数或 null） | 引擎→前端 | 基钦为 2 |
| `as_of_month` | 引擎 | `YYYY-MM`（生成当月） | 前端 | `months_remaining` 的基准 |
| `data_cutoff` | 引擎 | `YYYY-MM`（最旧层截止） | 前端 | 保守口径，非逐层截止 |
| `nesting.ratio/consistent` | p1b | 比例字符串 / bool | 引擎→前端 | 比例校验；`nesting_view` 存在时透传 pairs |
| `clock.merrill.quadrant` | 美林双跑 | 枚举 4 象限 | 引擎→前端 | `proxy=true` |
| `clock.modified_merrill.status` | 引擎 | 恒 `unresolved` | 前端 | 原书规则未取得 |
| `windows[].from/to` | 引擎归一化 | `YYYY-MM`（月） | 前端 | 不出现具体日 |
| `windows[].granularity` | 引擎 | `year / year_to_month / month / day` | 前端 | 康波为 `year_to_month` |
| `windows[].horizon_months` | 引擎 | 月（窗口总月数） | 前端 | 与 from/to 月差自洽 |
| `windows[].months_remaining` | 引擎 | 月（相对 as_of_month） | 前端 | 已结束为 0 |
| `windows[].offset_days` | 引擎 | `[min,max]` 天 | 前端 | 仅 `historical_cluster`；此时 `from/to=null` |
| `windows[].window_quality` | 引擎 | `calendar_only / duration_frequency / historical_cluster / preregistered` | 前端 | 来源质量 |
| `windows[].status` | 引擎 | `open / expired / pending / hit / miss / not_scored` | 前端 | 与 quality 正交 |
| `asset_map[].claim` | 契约 | 文本 | 前端 | `display_only` |
| `asset_map[].claim_origin` | 引擎 | `原文 / 本仓推断` | 前端 | claim 文本来源 |
| `asset_map[].class_mapping_origin` | 引擎 | 恒 `本仓映射` | 前端 | claim→8 类归属 |
| `allocation.saa/target` | asset_alloc | `%`（Σ=100） | 引擎→前端 | 逐字段透传 |
| `allocation.deltas` | asset_alloc | `pp` | 引擎→前端 | `target−saa` |
| `allocation.constraints` | asset_alloc | `pp` / 计数 | 引擎→前端 | 完整透传（含 iterations 等） |
| `allocation.run_hash` | asset_alloc | `sha256:…` | API 校验 | 与当前 plan 比对，不一致即 stale |
| `status` | 引擎 | `ok / degraded / stale` | 全部 | API 另有 `not_ready` 态 |
| `stale_reasons[]` | 引擎/API | `allocation_hash_mismatch / artifact_expired` | 前端 | 可消费性判定 |

## 双源 / 多源声明

| 数据 | 是否双源 | 口径 |
|---|---|---|
| 美林象限 | 是（r40 / r29 双跑） | 采用 r40（`indpro_cpi_proxy`）；`dual_run_agree` 随产物 |
| 基钦相位 | 否（US 口径） | 明确 `proxy_domain="US"`，禁止与中国口径混用 |
| 康波相位 | 否（人工分期） | 两版分期并存，`disputed=true` |
| 窗口 | 多源但**不融合**，SOT 在引擎 | 四类 kind 并列；不做加权投票；前端旧算术降为布局 |
| 配比 | 单源 | 只读 `allocation_plan.json`，`run_hash` 校验 |

## 降级与 not_run 路径

```
任一上游缺失/损坏
  → 引擎 exit 0
  → 对应块 status=degraded + 原因码（含 rules_missing）
  → 其余块照常输出
  → 前端灰显原因码（不显示空表冒充正常）

allocation.run_hash 与当前 plan 不一致 / 输入超期
  → 产物与 API status=stale + stale_reasons
  → usable_for_engine_context=false
  → 15 仍按既有 allocation_plan 告警（不依赖引擎）

产物不存在 / schema 不符 / generated_at 超 180 天
  → /api/cycle/forecast 返回 not_ready
  → 前端「引擎未就绪」
  → 下游保持未接入行为（fail-open）
```

## 明确禁止的数据路径

- 前端由 `windows` 与 `deltas` 推导"该买什么"（零重算 + 无因果拼接）。
- 前端再从 `projection.window` 做窗口日期算术（E-AC15；旧函数只做布局裁剪）。
- 15 读取引擎产物作为告警依赖或触发条件。
- 引擎回写 `theory_cycle.json` / `allocation_plan.json`（只读）。
- 引擎向 `macro_constraint.caps` 写入任何值。
- 规则台账缺失时用代码内硬编码规则顶替。
