# DESIGN-V15-商品类别与动态槽位 · 数据消费图

> 配套 SPEC：[SPEC-V15-商品类别与动态槽位.md](./SPEC-V15-商品类别与动态槽位.md)
> 日期：2027-01-01
> 口径：金额单位均为 **USDT（保证金口径，不是名义价值）**；组持仓与整数配额是槽位数，`budget_weight` / `budget_slots_*` 是允许小数的“槽等价权重”。

## 1 · 数据流总览

```mermaid
flowchart LR
    subgraph SRC["数据源"]
        D1["V15 state.positions<br/>producer=v15-trader<br/>字段：asset_class / per_coin_budget /<br/>planned_margin_total / base+addon层额"]
        D2["云端 env / config<br/>owner=运维配置 + 代码默认值<br/>组、配额、权重、龙头、溢出上限"]
        D3["OKX 账户<br/>producer=OKX<br/>total_eq / avail_eq / 实际持仓"]
        D4["OKX 公共 K 线<br/>producer=OKX<br/>XAU/XCU/SPY/BTC 日周线"]
        D5["SymbolMapper 资产元数据<br/>owner=14-V15<br/>precious/industrial/us_stock/crypto"]
        D6["v15_class_parameters.v1.json<br/>未来周期提供方产物<br/>本期 provider=none；file 仅 shadow 校验"]
    end

    subgraph CALC["纯策略计算（asset_budget_policy + 风险上下文）"]
        E1["canonical class<br/>crypto/us_stock/commodity"]
        E2["summarize_class_usage<br/>类持仓数 + state envelope"]
        E3["summarize_slot_groups<br/>组持仓数"]
        E4["slot capacity<br/>base / overflow / hard cap"]
        E5["leader risk aggregation<br/>商品=XAU|XCU 最保守档"]
        E6["active / prospective budget_slots<br/>active=max(weight,positions)<br/>候选通过组门后 positions+1"]
        E7["class budget line<br/>active/prospective target / used / remaining"]
        E8["ClassParameterProvider<br/>none/file + schema/TTL/hash<br/>shadow 差异或 enforce 覆盖"]
    end

    subgraph EXEC["执行与落盘"]
        F1["资金分配 envelope<br/>producer=capital_manager<br/>consumer=下单模块"]
        F2["entry_blocks[coin]<br/>producer=v15-trader<br/>consumer=API / 日志 / 复盘"]
        F3["v15 日志<br/>producer=v15-trader"]
        F4["state.positions<br/>producer=v15-trader<br/>consumer=下一轮用量汇总"]
        F5["state.class_policy_snapshot<br/>tier/leader/parameter_provider<br/>producer=v15-trader"]
    end

    subgraph API["只读 API（不新增路由）"]
        G1["GET /api/v15-ct/account-overview<br/>slot_groups + class_budget_lines + parameter_provider<br/>producer=v15-api 只读聚合层"]
    end

    subgraph FE["展示"]
        H1["M1 全局/槽位组卡片"]
        H2["M2 类别预算线表格"]
        H3["M3 溢出状态"]
        H4["M4 阻断码 / 空态 / 降级态"]
        H5["M5 周期参数提供方状态<br/>none/shadow/enforce"]
    end

    D5 --> E1
    D1 --> E2
    E1 --> E2
    E1 --> E3
    E2 --> E3
    D2 --> E4
    E3 --> E4
    D4 --> E5
    D2 --> E5
    E4 --> E6
    E2 --> E6
    D2 --> E6
    D6 --> E8
    D2 --> E8
    E8 -.->|"仅 enforce 覆盖"| E4
    E8 -.->|"仅 enforce 覆盖"| E6
    E5 --> E7
    E6 --> E7
    E2 --> E7

    E8 --> F5
    E5 --> F5
    E4 --> F5
    E6 --> F5
    E7 --> F5
    E4 --> F1
    E7 --> F1
    D3 --> F1
    F1 -->|allowed| F4
    F1 -->|blocked| F2
    E4 --> F2
    E7 --> F2
    E4 --> F3
    E7 --> F3
    F4 --> D1

    D1 --> G1
    D3 --> G1
    E3 --> G1
    E4 --> G1
    E7 --> G1
    F2 --> G1
    F5 --> G1
    G1 --> H1
    G1 --> H2
    G1 --> H3
    G1 --> H4
    G1 --> H5
```

## 2 · 字段契约表

### 2.1 配置输入

| 键 | producer / owner | consumer | 类型与单位 | 默认值 | 非法/缺失处理 |
|---|---|---|---|---|---|
| `V15_SLOT_GROUP_MAP` | 运维 env / 代码默认 | 槽位组策略 | `class:group,...` | `crypto:crypto,us_stock:tradfi,commodity:tradfi` | 未知类按 canonical；解析失败回退默认并 warning |
| `V15_SLOT_GROUP_QUOTAS` | 同上 | 槽位组策略 | `group:整数槽,...`；软配额和=5 | `crypto:3,tradfi:2` | 非负整数归一；总和不为 5 记 `quota_sum_mismatch_normalized` |
| `V15_SLOT_OVERFLOW_MAX` | 同上 | 溢出裁决 | 整数槽 | `1` | 非法值回退 1；负数钳为 0 |
| `V15_SLOT_GROUP_HARD_CAPS` | 同上 | 槽位组策略 | `group:整数槽,...` | `crypto:4,tradfi:3`（软配额+1，并受 5 槽限制） | 小于软配额时钳到软配额；大于 5 时钳到 5 |
| `V15_CLASS_BUDGET_WEIGHTS` | 同上 | 预算线 | `class:权重,...` | `crypto:3,us_stock:2,commodity:1` | 缺失类用安全默认；解析失败回退默认 |
| `V15_BUDGET_LEADERS` | 同上 | 风险档评估 | `class:A|B`；多龙头用 `|` | `crypto:BTC,us_stock:SPY,commodity:XAU|XCU` | 龙头失败走降级；不阻断行情主链路 |
| `V15_BUDGET_TIER_MODE` | 同上 | 风险上下文/资金层 | `leader` / `static` / `risk` | 统一为 `leader` | 非法值按 `leader`，并记录配置 warning |
| `V15_CLASS_SLOT_QUOTAS` | 旧版 env，兼容迁移 | 组配额适配器 / 预算权重迁移 | `class:整数,...` | 旧默认 `crypto:3,us_stock:2` | 仅在新组配置缺失时派生；`tradfi=max(us_stock,commodity)`，不得把同类组配额相加 |
| `V15_CLASS_QUOTA_ENFORCE` | 旧版 env，兼容开关 | 组槽位门 | bool | `true` | `false` 时组码降级 warning；不影响全局 5 槽和预算强制 |
| `MAX_CONCURRENT_POSITIONS` | env / 代码默认 | 全局槽门、`slot_accounting` | 整数槽 | 代码默认统一为 `5`；云端 env=5 | 非法值回退 5并记 config warning；trader 与 capital manager 不得各用不同默认 |
| `V15_MARGIN_TARGET_PCT` | env / 代码默认 | 账户级 envelope 与可用资金约束 | 比例（0–1） | 代码默认统一为 `0.80`；云端 env=0.80 | 非法/缺失回退 0.80 并记 warning；这是账户总保证金层，不等同于类别档位的 `global_target_pct` |
| `V15_BUDGET_TIER_DEFAULT` | env / 代码默认 | 龙头全失败/static 档 | enum | 代码默认统一为 `defensive` | 非法值回退 defensive；云端未显式设置时故障兜底趋严 |
| `V15_CLASS_PARAM_PROVIDER` | env / 代码 | 参数提供方选择 | `none` / `file`；未来可扩展 | `none` | 未知 provider 回退 none 并记 warning；none 时零提案 IO |
| `V15_CLASS_PARAM_MODE` | env / 代码 | 提案生效模式 | `off` / `shadow` / `enforce` | `shadow` | shadow 只审计差异；enforce 才覆盖软配额/权重乘数；off 不读取 |
| `V15_CLASS_PARAM_PROPOSAL_PATH` | 运维 env / 未来上游产物 | file provider | 路径 | 无生产默认文件 | 文件缺失/坏 schema/过期均降级静态配置并写 status |
| `V15_CLASS_PARAM_MAX_AGE_DAYS` | env / 代码 | TTL 兜底 | 天 | `100`（与季度 allocation_reader 窗口一致） | 提案自带 `ttl_seconds` 时优先 |
| `V15_CLASS_PARAM_ALLOW_K_CLASS_OVERLAP` | env / 代码 | 双重计权显式豁免 | bool | `false` | 仅在 `SELECT_MODE=on` + `CYCLE_ALLOC_ENABLED=true` + provider enforce 时相关；true 时保留高风险 warning |

### 2.2 内存裁决与 `entry_blocks`

| 字段 | producer | consumer | 类型/单位 | 示例（示例值，非实盘） |
|---|---|---|---|---|
| `asset_class` | 分类器 | 日志/API/复盘 | enum | `commodity` |
| `slot_group` | 组映射 | 日志/API | enum | `tradfi` |
| `group_positions` | 用量汇总 | 门控/API | 个 | `1` |
| `group_soft_quota` | 配置 | 门控/API | 个 | `2` |
| `group_hard_cap` | 配置 | 门控/API | 个 | `3` |
| `slot_overflow_allowed` | 槽位裁决（仅本次候选） | 审计/API | bool | `false`（组内仍有基础空槽时不是溢出） |
| `slot_donor_group` | 槽位裁决 | 审计/API | 被借用的 group / null | `null`；crypto 借 tradfi 闲置槽时为 `tradfi` |
| `budget_weight` | 配置 | 预算计算 | 权重（槽等价） | `1` |
| `budget_slots_active` | 纯策略：`max(weight, positions)` 并受硬顶 | API 当前预算线 | 槽等价 | `1` |
| `budget_slots` / `budget_slots_prospective` | 风险上下文在组门通过后计算 | target 公式/envelope | 槽等价 / null | `1`；组门拒绝时 `null` |
| `budget_tier` | 龙头风险聚合 | 资金计算 | enum | `neutral` |
| `class_positions` | 用量汇总 | 预算公式 | 个 | `0` |
| `class_used_margin_usd` | state envelope 汇总 | 预算计算/API | USDT 保证金 | `0.0` |
| `active_target_margin_usd` / `prospective_target_margin_usd` | 预算计算 | API 当前线 / envelope 候选路径 | USDT 保证金 | `245.7 / 245.7` |
| `active_remaining_margin_usd` / `prospective_remaining_margin_usd` | 预算计算 | API / envelope 夹紧 | USDT 保证金 | `245.7 / 245.7` |
| `used_source` | 用量汇总 | API/复盘 | enum | `state_budget` |
| `global_positions` / `global_cap` | 全局槽门 | state/API | 个 | `4` / `5` |
| `reason_codes` | 全局+组槽位+预算+资金门 | state/API/告警 | list[str] | `["CLASS_BUDGET_EXHAUSTED"]` |

兼容字段：`class_slot_quota` 保留为候选路径 `budget_slots` 的别名；`CLASS_SLOT_QUOTA_EXCEEDED` 仅作为组槽位拒绝时的旧码别名，新主码为 `GLOBAL_SLOT_CAP_EXCEEDED`、`SLOT_GROUP_HARD_CAP_EXCEEDED` / `SLOT_OVERFLOW_UNAVAILABLE`。全局槽满由现有前置槽门写入 `source=global_slots` 的阻断块。

### 2.3 API 新增只读对象

`GET /api/v15-ct/account-overview` 响应新增：

```text
slot_accounting:
  source: "v15_state"
  global_positions: int
  global_cap: int
  global_slots_remaining: int
  exchange_positions: int | null
  state_last_poll: string | null   # state.last_poll
  state_updated_at: string | null  # v15_state.json 文件 mtime，由 API 读取，不新增 state 键

slot_groups:
  - group: crypto|tradfi
    positions: int
    soft_quota: int
    hard_cap: int
    overflow_used: int
    new_slot_available: bool
    global_slot_available: bool
    donor_groups: list[string]

class_budget_lines:
  - asset_class: crypto|us_stock|commodity
    slot_group: crypto|tradfi
    budget_tier: risk_on|neutral|defensive
    budget_weight: number
    budget_slots_active: number
    budget_slots_prospective: number | null
    prospective_slot_allowed: bool
    positions: int
    used_margin_usd: number
    active_target_margin_usd: number
    prospective_target_margin_usd: number | null
    active_remaining_margin_usd: number
    prospective_remaining_margin_usd: number | null
    used_source: state_budget|exchange_margin|none
    leader: string
    leader_status: ok|partial|unavailable|static_fallback

budget_policy_schema: "class_budget_pool.v2"
quota_source: default|env_group_quotas|legacy_class_quotas_derived|provider_enforce
static_quota_source: default|env_group_quotas|legacy_class_quotas_derived
config_warnings: list[string]
account_margin_target_pct: number | null
budget_weights_are_class_lines_not_additive_account_cap: true
budget_error: string | null
snapshot_fresh: bool
snapshot_stale: bool
snapshot_age_sec: number | null

parameter_provider:
  name: none|file
  mode: off|shadow|enforce
  status: disabled|no_proposal|validated_shadow|validated_shadow_partial
          |applied|partial_applied|blocked_double_count
          |source_missing|bad_json|schema_mismatch|expired|not_yet_available
          |invalid_quota|invalid_weights|invalid_parameters|error
  schema: string|null
  as_of: string|null
  generated_at: string|null
  source_hash: string|null
  source_idempotency_key: string|null
  segments:
    slot_group_quotas: {present: bool, valid: bool, applied: bool, value: object|null, errors: list[string]}
    budget_weights: {present: bool, valid: bool, applied: bool, value: object|null, errors: list[string]}
  static_quota_source: default|env_group_quotas|legacy_class_quotas_derived
  proposed_slot_group_quotas: object|null
  proposed_budget_weight_multipliers: object|null
  effective_slot_group_quotas: object
  effective_budget_weights: object
  warnings: list[string]
  evaluated_at: string|null
```

`tier/leader_status/parameter_provider` 的 producer 是 trader 写入的 `state.class_policy_snapshot`；API 只读取并结合实时权益计算金额，不主动请求周期文件或 K 线。

`slot_accounting.global_positions` 与 `slot_groups[].positions` 必须使用 V15 state（与交易门同一数据源）；既有顶层 `open_positions` 保持 OKX 实时/本地回退的展示口径，两者不一致时前端可提示“交易所持仓与 V15 状态待对账”，但不得用 OKX 仓数计算槽位门。

以上数值由 v15-api 用同一份纯策略口径和实时权益/state 计算；前端只渲染与格式化，不做配额推导或金额重算。`new_slot_available` 是 API 对“当前是否还能给该组任一候选分配新槽”的状态判断；`entry_blocks.slot_overflow_allowed` 只描述对应币种候选在当轮的裁决，两者不得混用。

## 3 · 降级与异常分支

```mermaid
flowchart TD
    A["开始类别/槽位/预算计算"] --> B{"state.positions 可读？"}
    B -->|否| B1["沿现有 state 损坏/备份恢复流程<br/>API 显示 budget_error，不伪造 0 仓"]
    B -->|是| C["分类与用量汇总"]
    C --> D{"组/权重配置合法？"}
    D -->|否| D1["回退内置默认 + config_warning"]
    D -->|是| E["龙头风险评估"]
    E --> F{"商品多龙头全部失败？"}
    F -->|是| F1["使用 static/default tier<br/>leader_status=unavailable/fallback<br/>记录 warning code"]
    F -->|部分失败| F2["取有效龙头中最保守档<br/>leader_status=partial"]
    F -->|成功| G["取最保守档"]
    D1 --> H["槽位组裁决"]
    F1 --> H
    F2 --> H
    G --> H
    H --> I{"槽位允许？"}
    I -->|否| J["不开仓 + entry_blocks"]
    I -->|是| K["预算线计算"]
    K --> L{"权益/账户余额可用？"}
    L -->|否| M["沿用资金门阻断<br/>API live_ok=false 时展示降级态"]
    L -->|是| N["envelope 夹紧并进入下单"]
```

**降级原则**：

- 分类器异常：回退 `crypto`，不得因观测/分类异常阻断行情处理。
- 龙头行情失败：按防御性默认档回退（`V15_BUDGET_TIER_DEFAULT` 默认 `defensive`），并显式标记，不得静默把商品按 `risk_on` 放大。`V15_BUDGET_LEADERS` 按类别与内置默认 merge，旧 env 只配 BTC/SPY 时仍继承 `commodity:XAU|XCU`。
- API 读取 OKX 失败：仍返回 state 中的持仓、阻断原因和预算快照，但实时权益相关字段允许为 `null`，并显示 `live_error`。
- 预算策略本身出现非法配置：回退默认值并在日志/API 暴露 `config_warning`；不得让服务因配置字符串错误进入未定义配额。

## 4 · 数据 owner 与幂等/审计

- **唯一写入方**：`v15-trader` 写 `v15_state.json` 与日志；`v15-api` 与前端只读。
- **配置写入路径**：代码默认值 → GitHub 评审/合并 → 云端 env 备份后更新 → 重启；禁止前端或 API 动态改配额。
- **幂等性**：类别归一、用量汇总、组槽位和预算线均为纯计算；同一 state、权益、配置和风险档重复计算结果一致。
- **旧数据兼容**：旧仓位缺少 `asset_class` 时按 SymbolMapper 解析；缺少新审计字段时 API 显示 `—` 或“旧仓未记录”，不得回填伪造历史。
- **阻断块时效**：`entry_blocks` 按币覆盖、成功开仓后清除；API 用 `ts` 与 `state.last_poll` 计算 `stale`，前端不得把历史阻断一律展示为“本轮仍被拦截”。
- **全局槽口径**：全局满码为 `GLOBAL_SLOT_CAP_EXCEEDED`，`source=global_slots`；不能把现有 outcome 文案 `BLOCKED_MAX_POSITIONS` 误当成已落盘的 `entry_blocks` 键。
- **金额口径**：state 的 `per_coin_budget` 是首单 + 全部启用网格的计划保证金 envelope；不是 OKX 当前逐仓保证金，也不是名义价值。
- **不可加总警示**：`budget_weight` 和为 6，类别 target 之和不是账户总保证金上限；账户级 `V15_MARGIN_TARGET_PCT=0.80` 与可用资金才是总量约束。

## 5 · 前端消费点

- 现有 V15 监控/账户总览消费 `slot_groups`、`class_budget_lines` 与 `entry_blocks`。
- 无新增 API 路由、无新增前端 Tab。
- 前端设计稿见 [DESIGN-V15-商品类别与动态槽位-frontend.html](./DESIGN-V15-商品类别与动态槽位-frontend.html)；其中数值均标“示例”，云端实测值只用于 SPEC 诊断，不在设计稿中伪装成实时接口产物。
