# DESIGN-V15-商品类别与动态槽位 · 架构链路图

> 配套 SPEC：[SPEC-V15-商品类别与动态槽位.md](./SPEC-V15-商品类别与动态槽位.md)
> 日期：2027-01-01
> 图内约定：`[新增]` 本期新增能力；`[扩展]` 在既有结构上增加字段；`[本次不改]` 仅作为上下游存在。
> 设计门禁依据：命中「修改计权逻辑 / 修改响应契约字段」，强制出三图。

## 1 · 开仓轮询主链路

```mermaid
flowchart TD
    T["v15-trader 轮询入口<br/>systemd 常驻进程 / 定时轮询<br/>[本次不改进程形态]"] --> S["读取 V15 state.positions<br/>全局持仓数 = N"]

    CFG["类别与槽位配置<br/>组映射 / 软配额 / 硬上限<br/>溢出上限 / 预算权重 / 商品龙头<br/>[新增配置键，默认值内置]"] --> POLICY

    MAP["资产分类器<br/>crypto / us_stock / commodity<br/>[扩展：商品不再回落 crypto 预算桶]"] --> USAGE

    S --> USAGE["类别与槽位组用量汇总<br/>持仓数 + state 计划保证金 envelope<br/>[扩展组维度汇总]"]
    MAP --> USAGE

    USAGE --> SLOT["槽位组裁决<br/>crypto 组 / tradfi 组<br/>软配额、硬顶、闲置槽溢出<br/>[新增纯策略]"]
    CFG --> SLOT

    LEADER["类别龙头风险评估<br/>BTC / SPY / XAU+XCU<br/>OKX 公共 K 线只读<br/>[扩展商品多龙头聚合]"] --> TIER["类别预算档<br/>risk_on / neutral / defensive"]
    CFG --> LEADER

    SLOT --> GATE{"槽位组允许新增？"}
    TIER --> BUDGET["类别预算线计算<br/>active / prospective budget_slots<br/>target / used / remaining<br/>[扩展计权]"]
    USAGE --> BUDGET
    CFG --> BUDGET

    GATE -->|否| BLOCK["写入 entry_blocks + 日志<br/>GROUP/SLOT/BUDGET 原因码<br/>[扩展审计字段]"]
    GATE -->|是| BUDGET
    BUDGET --> FUND["资金分配与 envelope 夹紧<br/>账户 80% 总目标 / 单币 20% 硬顶<br/>接收 risk context 的 prospective 槽位<br/>资金层不再按旧类配额二次裁决"]

    FUND -->|不满足| BLOCK
    FUND -->|通过| OPEN["市价底仓 + 加仓网格 + 退出 algo<br/>[本次不改下单/网格/TP/SL]"]
    OPEN --> WRITE["更新 state.positions<br/>记录 asset_class / budget 审计字段<br/>[扩展可选字段]"]
    WRITE --> LOG["v15 日志<br/>组槽位 / 类别预算 / 溢出状态"]
    BLOCK --> LOG
```

## 2 · 只读观测链路与域边界

```mermaid
flowchart LR
    subgraph D14["14-V15 经典马丁策略（本期唯一代码域）"]
        STATE["data/v15_state.json<br/>positions / entry_blocks / class_policy_snapshot"]
        LOGS["logs/v15/v15_YYYYMMDD.log"]
        API["v15-api<br/>account-overview 响应扩展<br/>[不新增路由]"]
        PURE["类别/槽位/预算纯策略模块<br/>[新增组与动态预算槽位口径]"]
        TRADER["v15-trader 开仓与持仓管理"]
        WEB["现有 V15 监控页 / 前端设计稿<br/>M1-M5 观测模块<br/>[本期前端实现可选]"]
        PROVIDER["ClassParameterProvider seam<br/>none/file + shadow/enforce<br/>[新增契约，默认 none]"]
    end

    subgraph OKX["OKX / 交易执行边界"]
        MKT["公共行情：K线、合约规格<br/>[只读]"]
        ACCT["账户权益 / 持仓 / 挂单<br/>[只读 + 既有下单路径]"]
        ORDER["订单、网格、止盈止损<br/>[本次不改]"]
    end

    subgraph EXT["其他业务域（本期不调用写入）"]
        D40["40/62 域周期配比与趋势产物<br/>[本期不做槽位映射；未来经 v15_class_parameters 契约]"]
        D11["11 域估值快照<br/>[本期不接入自动槽位]"]
    end

    TRADER --> PURE
    TRADER --> PROVIDER
    PROVIDER -.->|"shadow 只审计；enforce 才提供配额/权重覆盖"| PURE
    D40 -.->|"未来发布版本化 JSON；本期无运行时 import"| PROVIDER
    PURE --> MKT
    TRADER --> ACCT
    TRADER --> ORDER
    TRADER --> STATE
    TRADER --> LOGS
    STATE --> API
    ACCT --> API
    PURE -.->|"只读计算结果/配置"| API
    API --> WEB
    D11 -.->|"未来估值驱动另立 SPEC"| PURE
```

**越界点约束**：

- 本期不新增对 40/62 域、11 域、22 域 scripts/internal 模块的运行时 import；周期参数只经版本化 JSON 契约进入。
- OKX 仍是唯一交易与账户数据源；V15 `state` 是类别已用 envelope 的记账来源。
- API 只做只读聚合，不提供槽位/配额改写操作；配置变更仍走 GitHub/云端 env/重启流程。

## 3 · 全局槽位与组槽位的关系

```mermaid
flowchart TD
    A["候选币通过技术信号初筛"] --> B{"V15 state 持仓数 < 5？<br/>全局硬上限"}
    B -->|否| Z0["GLOBAL_SLOT_CAP_EXCEEDED<br/>写 entry_blocks（本期补齐）"]
    B -->|是| C{"候选类别所属组"}
    C -->|crypto| D["crypto 组：软 3 / 硬 4"]
    C -->|us_stock 或 commodity| E["tradfi 组：软 2 / 硬 3"]
    D --> HC{"组持仓 >= 硬上限？"}
    E --> HC
    HC -->|是| Z1H["SLOT_GROUP_HARD_CAP_EXCEEDED<br/>prospective_slots=null"]
    HC -->|否| F{"组持仓 < 软配额？"}
    F -->|是| G["使用组内基础槽位"]
    F -->|否| H{"已有溢出槽数 < OVERFLOW_MAX<br/>且存在其他组闲置软配额？"}
    H -->|是| I["允许借用闲置槽<br/>记录借出组与本次 overflow"]
    H -->|否| Z1["SLOT_OVERFLOW_UNAVAILABLE"]
    G --> J["进入类别预算线裁决<br/>prospective_slots=max(weight, positions+1)"]
    I --> J
    J --> K{"类别剩余预算与账户保证金足够？"}
    K -->|类别线不足| Z2["CLASS_BUDGET_EXHAUSTED"]
    K -->|账户资金/冻结不足| Z3["FUNDING_ALLOCATION_BLOCKED / 51008<br/>账户共享资金门"]
    K -->|通过| L["允许进入下单流程"]
```

## 4 · 本次明确不改

| 模块 | 边界原因 |
|---|---|
| 技术指标 / confidence / tier / 冷却 / 跌幅过滤 | 本需求只改资产分类、槽位与预算组织方式 |
| 加仓网格、TP/SL、杠杆、合约张数换算 | 预算额仍通过既有 envelope 与下单换算生效 |
| OKX 订单客户端与 22 域执行网关 | 无新执行链路 |
| 40/62 域 allocation plan、11 域估值快照 | 本期不接自动配额映射；仅实现参数 Provider seam、契约和 shadow 审计结构 |
| 旧仓 `per_coin_budget` / `addon4_usd` | 不迁移、不重算；状态修复另出 dry-run |
| 前端一级 Tab 与交易操作 | 只定义观测字段与设计稿，不做控制面 |
| systemd 服务/定时器数量 | 不新增进程或定时任务，仅重启现有服务加载配置 |

## 5 · 三图自检（出图方）

| 检查 | 结果 | 说明 |
|---|---|---|
| 链路图 ↔ SPEC | 通过 | 入口、分类/用量、组裁决、预算线、龙头降级、state/日志/API 均在图中；未加入 SPEC 外的估值自动驱动或下单改造 |
| 数据图 ↔ SPEC | 通过 | 新增字段均标注 producer/consumer、单位与降级分支；无前端重算路径，详见数据消费图 |
| 前端图 ↔ SPEC | 通过 | M1–M5、空态/降级态、单位、示例标识与 SPEC §6.4 对齐；M5 明确 shadow 提案不是生效值；不新增一级 Tab |
