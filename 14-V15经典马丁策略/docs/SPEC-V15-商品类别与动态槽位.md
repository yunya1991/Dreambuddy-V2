# SPEC：V15 大宗商品类别 + 传统资产组动态槽位

> 版本：v0.3（SPEC + 周期参数契约已获用户评审批准；本地 TDD 实现完成）
> 日期：2027-01-02
> 状态：Task 1–7 本地代码、测试与文档已完成；尚未 commit/push/部署，云端验收与部署窗口待用户明确授权。
> 用户决策（2027-01-01）：
> 1. 新增 `commodity` 大宗商品类别，`XAG`、`XCU` 及后续金属/商品归入该类。
> 2. `commodity` 与 `us_stock` **共用传统资产槽位组**，但两类**预算分桶、互不耗尽**。
> 3. 总并发槽位硬上限仍为 `MAX_CONCURRENT_POSITIONS=5`。
> 4. 槽位分配不是永久固定的 `crypto:3 / us_stock:2`；第一版采用“合格信号 + 闲置槽溢出”动态调整。
> 5. 推荐护栏已经用户确认：软配额 `crypto=3 / tradfi=2`，最多溢出 1 槽，组硬上限 `crypto=4 / tradfi=3`，商品预算权重 1，商品风险档取 `XAU/XCU` 更保守者。
> 6. 2027-01-01 用户追加：周期研究与资产趋势推演模块未来要调节资产类别层参数；本期先调研并形成参数化契约、留好接口和文档，**不实际接入自动调参**。已确认本期实现“版本化契约 + 文件 Provider + shadow/enforce seam”，默认 `provider=none`。
> 三图：[arch](./DESIGN-V15-商品类别与动态槽位-arch.md) / [data](./DESIGN-V15-商品类别与动态槽位-data.md) / [frontend](./DESIGN-V15-商品类别与动态槽位-frontend.html)
> 周期参数契约：[CONTRACT-V15-类别参数周期提供方-v1.md](./CONTRACT-V15-类别参数周期提供方-v1.md)

---

## 1. 目标与非目标

### 1.1 目标

1. 把商品资产从预算层的 `crypto` 归一逻辑中拆出，形成独立的 `commodity` 预算桶。
2. 建立**槽位组（slot group）**：
   - `crypto = {crypto}`；
   - `tradfi = {us_stock, commodity}`。
3. 在总槽位 5 的硬约束下，允许一组借用另一组的闲置软配额；溢出必须同时通过全局槽位、组槽位、类别预算、账户保证金和单币 envelope 门。
4. 让 NVDA 的旧仓计划网格 envelope 只占用 `us_stock` 预算线，不耗尽 `commodity` 预算线；当 XAG/XCU 出现合格信号时，可以使用 `tradfi` 组内空闲槽位。
5. 把槽位组、动态预算槽位、溢出状态和类别剩余预算写入日志、`entry_blocks` 与只读状态接口，便于复盘。
6. 保持旧仓不强平、不撤既有网格、不迁移既有 `per_coin_budget`；新口径只作用于后续新开仓。
7. 为未来周期/趋势模块调节类别软配额与预算权重预留版本化 Provider 接口、文件契约、影子校验和审计字段；本期默认关闭，不改变实盘参数。

### 1.2 非目标

- ❌ 本期**不接估值分位或 40 域配比作为实盘槽位自动倾斜信号，也不实现 `allocation_plan.v1 → 槽位数` 的正式映射**。本期只实现通用参数提案契约与 `none/file` Provider seam；现有 BDSM 估值仍为 `shadow + 50` 中性、商品无覆盖，2027-Q4 `allocation_plan.json` 的 `band.status=inside_band、hit=[]`，不满足既有周期系数触发条件。用户关于“加密深跌后处于合理低估位”的判断先作为人工背景，不伪装成已验证机器信号。
- ❌ 不做“借出组出现新候选时召回/强平溢出仓”。槽位溢出只影响新增，已有仓位到期退出后自然释放。
- ❌ 不修改马丁加仓金字塔、入场 confidence/tier、4H 冷却、跌幅过滤、TP/SL、杠杆和 OKX 合约映射。
- ❌ 不修正 NVDA/UNI state 中残留的 `addon4_usd` 或历史 `per_coin_budget`；状态修复需另行 dry-run、备份和用户确认。
- ❌ 不新增前端一级 Tab；前端设计图只定义现有 V15 观测面应展示的字段与空态。是否同步实现观测卡片由评审后 Plan 决定，未列入交易链路硬门禁。
- ❌ 不处理 `EMJ`：OKX `SWAP/SPOT/MARGIN/FUTURES` 暂无该代码，仍不得进入白名单。

---

## 2. 现状与问题证据（2027-01-01 云端只读核查）

云端权益约 `3069–3071 USDT`，`MAX_CONCURRENT_POSITIONS=5`，`V15_MARGIN_TARGET_PCT=0.80`，`V15_COIN_MARGIN_CAP_PCT=0.20`，`V15_RISK_EVALUATOR_MODE=enforce`。

OKX 实际有 4 个 V15 持仓：`BTC`、`UNI`、`AAVE`、`NVDA`；`PANW` 已无持仓、无普通挂单、无 algo 单，state 中也已清除。

### 2.1 美股桶

`SPY` 风险带为 `middle` → 预算档 `neutral`。原口径：

```text
class_target = equity × 40% × 2/5 ≈ 491.4U
NVDA per_coin_budget envelope = 600.72U
class_used = 600.72U（来源 state_budget）
class_budget_remaining = 0
class_positions / quota = 1 / 2
```

因此 SPCX、ANTHROPIC、GEV 只收到 `CLASS_BUDGET_EXHAUSTED`，没有 `CLASS_SLOT_QUOTA_EXCEEDED`。这说明**槽位未满，但旧仓满档网格 envelope 已超过降档后的类别目标**。

### 2.2 加密桶

`BTC` 风险带为 `low` → `risk_on`。原口径：

```text
class_target ≈ 1474U（equity × 80% × 3/5）
state envelope：UNI 1080.38 + BTC 595.06 + AAVE 602.37 ≈ 2277.8U
class_positions / quota = 3 / 3
```

ETH/LINK 同时收到 `CLASS_SLOT_QUOTA_EXCEEDED` 与 `CLASS_BUDGET_EXHAUSTED`。

### 2.3 商品风险档数据

只读评估：

| 标的 | 日线数 | 周线数 | 风险带 | 预算档 |
|---|---:|---:|---|---|
| XAU | 251 | 91 | low | risk_on |
| XAG | 251 | 49 | low | risk_on |
| XCU | 251 | 44 | middle | neutral |

商品内部既有贵金属也有工业金属，单龙头不能代表整个类别；本期采用 `XAU` 与 `XCU` 中**更保守预算档**，当前为 `neutral`。XAG/XCU 日线均已超过 120 根最低窗口；是否产生合格入场信号仍由 V15 原技术门槛与数据质量门决定。

---

## 3. 资产分类与槽位组契约

### 3.1 类别归一

`SymbolMapper` 继续保留细分类：

- `precious_metal`：`XAU`、`XAG` 等；
- `industrial_metal`：`XCU` 等；
- 未来能源、农产品等可继续细分。

预算/风控层的 `canonical_asset_class` 归一为三个一级类：

```text
crypto
us_stock
commodity
```

其中 `commodity` 接受 `commodity`、`precious_metal`、`industrial_metal` 及配置覆盖。未知分类仍回退 `crypto`，保持异常 fail-open，不阻断行情/交易主链路。

`commodity` 的 TP 参数本期沿用现有加密/动态参数（当前实现原本也把这些分类回落为 `crypto`），仅把冻结的 `asset_class` 标签改为 `commodity`；不调整 TP/floor/cap。

### 3.2 槽位组

默认映射：

```text
crypto    -> crypto
us_stock  -> tradfi
commodity -> tradfi
```

默认组软配额（总和 = 全局槽位 5）：

```text
crypto = 3
tradfi = 2
```

默认溢出：

```text
V15_SLOT_OVERFLOW_MAX = 1
crypto hard cap = min(5, 3 + 1) = 4
tradfi hard cap = min(5, 2 + 1) = 3
```

组配额、组映射、硬上限和溢出上限均可通过环境变量覆盖；配置解析必须对非法值、负数、总和不为 5 给出 warning，并采用确定性归一或安全默认。

### 3.3 组槽位判定

对候选类别 `c`、所属组 `g`，读取 V15 `state.positions` 按类别汇总出的 `group_positions[g]`。全局槽位仍由现有 `len(state.positions) >= 5` 硬门拦截，组判定只处理“这一个槽能否给该组”。

规则按顺序：

1. 若 `group_positions[g] >= group_hard_cap[g]`：拒绝，代码 `SLOT_GROUP_HARD_CAP_EXCEEDED`。
2. 若 `group_positions[g] < group_soft_quota[g]`：组内基础槽位可用。
3. 若 `group_positions[g] >= group_soft_quota[g]`，候选属于溢出申请：
   - 当前全账户已经存在的超软配额槽位数 `< V15_SLOT_OVERFLOW_MAX`；
   - 至少存在另一个组 `d != g` 满足 `group_positions[d] < group_soft_quota[d]`，即有闲置软配额；
   - 全局 `len(positions) < 5`；
   - 满足后允许本次溢出，并在审计字段记录借出组与闲置数。
4. 否则拒绝，代码 `SLOT_OVERFLOW_UNAVAILABLE`。

说明：由于软配额总和等于 5、全局持仓硬上限也是 5，任一时刻总溢出槽数天然受全局槽位约束；`V15_SLOT_OVERFLOW_MAX=1` 是额外的组集中度保护。溢出不预占借出组的未来槽位，也不触发平仓。

为兼容现有日志/测试/告警语义，组槽位拒绝时可同时输出旧代码 `CLASS_SLOT_QUOTA_EXCEEDED` 作为别名；新字段以 `slot_group`、`group_*`、`slot_overflow` 为准。

### 3.4 新旧配额配置兼容（单一运行时入口）

当前运行时资金层仍读取旧 `V15_CLASS_SLOT_QUOTAS`，且商品缺省配额为 0；若新旧双轨并存，会出现“风险上下文放行、资金层按 0 配额拦截”的双口径。本次必须收敛为 `asset_budget_policy` 的组/权重策略作为唯一纯函数入口：

1. **组配额优先**：显式配置 `V15_SLOT_GROUP_QUOTAS` 时，以其为准。
2. **旧键迁移**：未配置 `V15_SLOT_GROUP_QUOTAS` 但显式配置了 `V15_CLASS_SLOT_QUOTAS` 时，按组归并生成软配额：
   - `crypto` 组取 `crypto` 类配额；
   - `tradfi` 组取组内实际出现类别配额的最大值 `max(us_stock, commodity)`（共享槽口径，不再把两类配额相加）；旧配置缺 `commodity` 时不把预算权重 1 误当成槽位配额参与 max，若 `us_stock` 存在则直接取其值，两者都缺才回退组默认 2；
   - 归并结果写 `quota_source=legacy_class_quotas_derived` 与配置 warning。
3. **预算权重独立迁移**：`V15_CLASS_BUDGET_WEIGHTS` 未显式配置时，`crypto/us_stock` 沿用旧 `V15_CLASS_SLOT_QUOTAS` 数值，`commodity` 使用默认权重 1；这会形成权重和 6，符合 §4.1 的“预算线非加总池”语义。
4. **强制开关兼容**：`V15_CLASS_QUOTA_ENFORCE=false` 同时关闭组槽位硬拦截（组码降级为 warning），但 `V15_CLASS_BUDGET_ENABLED` 仍单独控制预算线强制；全局 5 槽硬门不受这两个开关影响。
5. **接线单一化**：`_build_entry_risk_context` 负责产出组槽位裁决与候选态预算槽位，`calculate_per_coin_allocation` / 运行时 class budget 构造函数只接收这些结果，不得在资金层再次按旧类配额自行推导。直接调用资金函数的测试/脚本可显式传参；缺参时才使用策略默认值。
6. 云端部署时在 `/home/luke/.v15-trader.env` 显式写入新键，避免依赖旧键推导；旧 `V15_CLASS_SLOT_QUOTAS` 保留一个版本作为回滚兼容，不在本期删除。

---

## 4. 分预算与动态预算槽位

### 4.1 预算权重

新增类别预算权重默认：

```text
crypto    = 3
us_stock  = 2
commodity = 1
```

这里的权重是**各类别预算线的风险胃口**，不是要求所有类别权重之和等于全局槽位。`us_stock=2` 保持原口径；`commodity=1` 是新增的独立预算线。因此三类权重之和为 6，在相同 risk-on 档位下各类别 target 的算术和可能超过全局 80% 保证金目标；这不是允许总保证金超过 80%，因为账户级 `V15_MARGIN_TARGET_PCT=0.80`、可用资金、单币 envelope 硬顶和 OKX `51008` 仍构成最终约束。

状态接口必须明确标注：

```text
budget_weights_are_class_lines_not_additive_account_cap = true
account_margin_target_pct = <云端 V15_MARGIN_TARGET_PCT，当前实测 0.80；权益/配置不可用时可为 null>
```

这里有两层比例：类别预算档的 `global_target_pct`（80%/40%/20%，用于类别 target 公式）与账户保证金目标 `V15_MARGIN_TARGET_PCT`（云端当前 0.80，用于账户级 envelope/可用资金约束）；二者数值在 risk-on 档可能相同，但语义和用途不同，前端不得合并成一个字段解释。

禁止把各类别 target 之和误展示为“账户总目标保证金”。

### 4.2 活跃态与候选态预算槽位（禁止混用一个字段）

为避免 API 常态展示和“本次下单候选”使用不同槽位口径，拆成两个字段：

```text
budget_slots_active = min(
    group_hard_cap[group(c)],
    max(budget_weight[c], class_positions[c])
)

budget_slots_prospective =
    仅当本次组槽位裁决允许新增时：
        min(group_hard_cap[group(c)],
            max(budget_weight[c], class_positions[c] + 1))
    否则为 null
```

- `active` 用于状态接口展示当前类别预算线 target；持仓少于基础权重时仍按权重给预算线，保持原有缓冲。
- `prospective` 只在开仓风险上下文/资金分配中使用，表示“若这一候选仓进入后”的预算槽位；组门拒绝时不得扩展。
- 扩展不得超过所属槽位组硬上限。
- 同一轮次每个候选独立计算，不把未成交候选累计进 `class_positions`；只有下单成功并写入 `state.positions` 后，下一候选才能看到新计数，避免预占/重复扩张。

类别 target 与单币标准额：

```text
active_target_margin =
    equity × global_target_pct(budget_tier[c]) × budget_slots_active / 5

prospective_target_margin =
    equity × global_target_pct(budget_tier[c]) × budget_slots_prospective / 5

per_coin_standard =
    equity × global_target_pct(budget_tier[c]) / 5
```

资金分配与 `class_budget_remaining` 在候选路径使用 `prospective_target_margin`；只读 API 的类别预算线默认使用 `active_target_margin`，并可附带 `prospective_*` 字段。

`global_target_pct` 三档维持 `risk_on=0.80`、`neutral=0.40`、`defensive=0.20`；单币保证金硬顶维持 `0.20 / 0.10 / 0.05`。

`class_used_margin` 继续取 state 的保守 envelope：

```text
max(per_coin_budget, planned_margin_total, sum(base + addon1..4))
```

本次不切换为交易所实时保证金，避免同时改变“满档网格冻结口径”和类别会计口径。交易所类别保证金映射可作为后续增强；当前 `exchange_used_by_class` 缺省为空，`used_source` 保持 `state_budget`。

### 4.3 当前场景的预期行为

以 2027-01-01 数据为例：

- `tradfi` 组持仓 = `NVDA 1`，软配额 2，组槽位允许一个商品候选。
- 商品 `class_positions=0`、`budget_weight=1`、`budget_slots_active=1`、`budget_slots_prospective=1`。
- 商品档位 `neutral`，active/prospective target 约 `3071 × 40% × 1/5 ≈ 245.7U`，已用 0，剩余约 245.7U。
- NVDA 的 600.72U 只计入 `us_stock`，不会把商品**类别预算线剩余**压成 0。
- 但账户级可用资金、OKX 挂单冻结/真实保证金、账户 80% 总目标是所有类别共享的资金门；若这些门不足，商品仍可能被账户级资金门或 `51008` 拦截。本需求只保证它不被 NVDA 的 `us_stock` 类别线连带拦截，不承诺账户层面一定有足够保证金。
- XAG/XCU 只有在自身 `confidence/tier`、数据质量门、账户可用保证金、最低 envelope 与 OKX 下单规则均通过后才会真正开仓；预算允许不等于触发信号。

---

## 5. 龙头风险档与降级

### 5.1 商品多龙头聚合

`V15_BUDGET_LEADERS` 扩展支持一个类别配置多个龙头，分隔符使用 `|`：

```text
crypto:BTC,us_stock:SPY,commodity:XAU|XCU
```

聚合规则：

1. 分别取得各龙头的有效 `risk_band`。
2. 按 `risk_on < neutral < defensive` 的风险方向取**最保守档**。
3. 任一龙头失败但至少一个有效时，采用有效龙头中的最保守档，并记录 `CLASS_LEADER_PARTIAL_UNAVAILABLE`。
4. 全部失败时，按现有降级口径：`V15_BUDGET_TIER_DEFAULT` / 静态档生效，并写 `CLASS_LEADER_UNAVAILABLE` 或 `CLASS_LEADER_RISK_UNAVAILABLE_FALLBACK`。
5. 多龙头评估沿用 TTL 缓存，避免每轮重复请求。
6. **配置按类合并而非整串替换**：`V15_BUDGET_LEADERS` 中显式配置的类别覆盖内置默认，但未出现的类别必须继承 `asset_budget_policy.DEFAULT_BUDGET_LEADERS`（特别是 `commodity:XAU|XCU`）。这避免旧 env 只有 `crypto/us_stock` 两类时把商品龙头清空。
7. **全失败保守兜底**：商品多龙头全部不可用时，预算档不得静默落到 `risk_on`；统一使用 `V15_BUDGET_TIER_DEFAULT` 的安全默认。本期将该默认从现行代码中的 `risk_on` 对齐为 `defensive`（与 `budget_tier_for_risk_band(unknown)`、未知风险保守原则一致）；云端若显式设置该键则以 env 为准。`us_stock/crypto` 同样适用该兜底默认变更，上线说明需明确“龙头接口失败时会更保守”。

`crypto` 与 `us_stock` 的默认龙头不变。`V15_CYCLE_PROVIDER_CLASSES` 默认仍只覆盖 `crypto`；商品与美股继续按现有“无 6T 覆盖”规则记录，不伪造周期覆盖。

### 5.2 配置默认值统一

当前代码存在默认值漂移，必须在 PLAN 中一并收敛，但不得覆盖云端显式 env：

- `V15_BUDGET_TIER_MODE`：资金层 fallback 默认 `static`，风险上下文默认 `leader`；统一为 `leader`（云端当前未显式设置，实际风险上下文已按 leader 运行）。
- `V15_BUDGET_TIER_DEFAULT`：两处现行默认均为 `risk_on`，与“未知/失败保守”原则不一致；统一为 `defensive`。仅在 leader/static 评估不可用或显式 static 模式使用；云端未显式设置该键，因此云端故障兜底行为会变保守，正常 leader 评估成功时不变。
- `MAX_CONCURRENT_POSITIONS`：trader 侧代码默认 3、capital manager 侧代码默认 6；统一策略常量为 **5**。云端 `/home/luke/.v15-trader.env` 已显式为 5，因此云端行为不变；本地/测试缺省值需同步。
- `V15_MARGIN_TARGET_PCT`：capital manager 模块默认 0（关闭 envelope v2），云端显式为 `0.80`；代码默认统一为 `0.80`，依赖旧默认 0 的测试必须显式设置 env，避免测试隐式依赖生产缺省。**云端以 env=0.80 为准**，不在本期修改云端数值。
- 类别、组、权重、龙头、溢出默认映射统一收敛到 `asset_budget_policy.py` 常量；环境变量仍可覆盖。
- 启动日志必须打印实际生效的 `total_slots / group_quotas / hard_caps / budget_weights / tier_mode / quota_source`，便于发现默认值或旧键推导问题。

### 5.3 周期参数提供方契约（本期只留 seam，不接实盘映射）

完整字段与未来接入路径见 [CONTRACT-V15-类别参数周期提供方-v1.md](./CONTRACT-V15-类别参数周期提供方-v1.md)。本期落地边界如下：

1. 新增版本化提案 schema `v15_class_parameters.v1`，只接受两类结构参数：
   - `slot_group_quotas`：`crypto/tradfi` 软配额，整数、范围 `0..5`、合计等于 5，且不得超过运行时组硬顶（默认 `4/3`）；
   - `classes.*.budget_weight_multiplier`：类别基础权重乘数，夹紧在 `[0.7, 1.3]`。
2. 新增 `ClassParameterProvider` 协议与两个实现：
   - `none`（默认）：零文件 IO，effective policy 完全来自代码默认/静态 env；
   - `file`：读取版本化 JSON，执行 schema、PIT、TTL、hash、配额和权重校验。
3. 新增模式开关 `V15_CLASS_PARAM_MODE=off|shadow|enforce`，默认 `shadow`；当 `V15_CLASS_PARAM_PROVIDER=none` 时不读取文件。`shadow` 只把校验结果和“若生效会改成什么”写入 snapshot/日志/API，不改变运行时配额；只有显式切到 `enforce` 且对应参数段有效时才覆盖该段。配额段与权重段采用段级隔离（段内原子校验，权重段不逐类部分应用），顶层状态必须区分 `applied`、`partial_applied`、`validated_shadow`、`validated_shadow_partial`；两段同坏为 `invalid_parameters`。
4. Provider 不能修改全局 5 槽、组硬顶、溢出上限、账户 80% 保证金目标、单币 20% 硬顶、风险档、6T gate、白名单、杠杆、网格和信号阈值。
5. 提案缺失、过期、schema 错误、配额非法或读取异常时，未应用段回退静态配置，并在 `parameter_provider.status/segments/warnings` 留痕；不得阻断交易主循环。
6. 现有 `allocation_reader.k_class` 路径保持原样。provider `enforce` 命中 `V15_SELECT_MODE=on` + `V15_CYCLE_ALLOC_ENABLED=true` 时默认 fail-closed，状态为 `blocked_double_count`，除非显式设置 `V15_CLASS_PARAM_ALLOW_K_CLASS_OVERLAP=true` 承担双重计权风险；本期默认两边均不形成实盘叠加（`V15_CLASS_PARAM_PROVIDER=none`，`V15_CYCLE_ALLOC_ENABLED=false`）。
7. 40/62 域当前没有可直接映射为 5 个槽位的整数配额产物；未来优先由上游发布 `v15_class_parameters.v1.json`，或另立 SPEC 实现并回测 `allocation_plan.v1 → 组配额/权重乘数` 的 adapter。本期不 import 40 域 `scripts/` 或内部模块。

---

## 6. 状态、日志与接口契约

### 6.1 `entry_blocks[COIN]` 新增字段（增量、向后兼容）

风险上下文/资金门产生的 `entry_blocks[COIN]` 新增字段（均为可选，全局槽门提前返回时允许缺失组/预算字段）：

```text
asset_class
slot_group
group_positions
group_soft_quota
group_hard_cap
slot_overflow_allowed       # 仅指本次候选是否可走溢出槽
slot_donor_group            # 被借用闲置软配额的组（如 crypto 借 tradfi 槽，则为 tradfi）
budget_weight
budget_slots_active
budget_slots                # 本次候选实际使用的 prospective 槽位（组门通过时存在）
budget_tier
class_positions
class_slot_quota            # 兼容别名 = budget_slots（候选态）
class_budget_remaining_usd  # 候选路径的 prospective remaining；只读 API 另给 active/prospective 双值
used_source
reason_codes
ts
```

槽位拒绝代码：

```text
GLOBAL_SLOT_CAP_EXCEEDED     # 新增；全局 5 槽满
SLOT_GROUP_HARD_CAP_EXCEEDED
SLOT_OVERFLOW_UNAVAILABLE
CLASS_SLOT_QUOTA_EXCEEDED    # 组槽位拒绝时的兼容别名
```

预算拒绝代码不变：

```text
CLASS_BUDGET_EXHAUSTED
```

当前全局槽门只写 outcome/log、不写 `entry_blocks`；本期补齐为在全局满时写入：

```text
source=global_slots
reason_codes=["GLOBAL_SLOT_CAP_EXCEEDED"]
global_positions=<state 持仓数>
global_cap=5
ts=<epoch seconds>
```

成功开仓后删除该币旧的 `entry_blocks[coin]`，避免“已开仓但阻断块仍在”；未成交的旧阻断块不物理清理，API 根据 `ts` 与 `state.last_poll` 标记 `stale`，前端显示“最近一次阻断”而非“本轮阻断”。

### 6.2 运行日志

每轮候选拒绝日志必须能区分：

- 全局 5 槽满；
- 槽位组硬顶；
- 无闲置软配额可借；
- 类别预算不足；
- 账户级资金不足。

建议统一输出：`group=tradfi group_pos=1/2(hard3) class=commodity slots_active=1 slots_prospective=1 used=0 remain=245.7 overflow=false`。全局满日志使用 `global_positions/global_cap`，不得与组槽位码混淆。

### 6.3 只读状态接口

扩展 `GET /api/v15-ct/account-overview`（该接口已返回 `positions_detail` 与 `entry_blocks`），新增 `slot_accounting`、`slot_groups`、`class_budget_lines` 与策略元信息：

```text
slot_accounting:
  source = "v15_state"          # 门控口径；现有 open_positions 仍保留 OKX/本地展示口径
  global_positions: int         # len(state.positions)
  global_cap: int               # MAX_CONCURRENT_POSITIONS
  global_slots_remaining: int
  exchange_positions: int|null  # OKX 持仓数；live_ok=false 时为 null
  state_last_poll: str|null   # 取 state.last_poll
  state_updated_at: str|null  # 取 v15_state.json 文件 mtime（ISO8601），不新增 state 键

slot_groups[]:
  group: crypto|tradfi
  positions: int                # 按 state + canonical class 汇总
  soft_quota: int
  hard_cap: int
  overflow_used: int            # max(0, positions-soft_quota)
  new_slot_available: bool      # 综合软配额、闲置借出组、溢出上限、全局槽与 quota_enforce
  global_slot_available: bool   # global_positions < global_cap
  donor_groups: list[str]

class_budget_lines[]:
  asset_class: crypto|us_stock|commodity
  slot_group: crypto|tradfi
  budget_tier: risk_on|neutral|defensive
  leader: str
  leader_status: ok|partial|unavailable|static_fallback
  budget_weight: number
  budget_slots_active: number
  budget_slots_prospective: number|null
  prospective_slot_allowed: bool
  positions: int
  used_margin_usd: number
  active_target_margin_usd: number
  prospective_target_margin_usd: number|null
  active_remaining_margin_usd: number
  prospective_remaining_margin_usd: number|null
  used_source: state_budget|exchange_margin|none

budget_policy_schema = "class_budget_pool.v2"
quota_source: default|legacy_class_quotas_derived|env_group_quotas|provider_enforce
static_quota_source: default|legacy_class_quotas_derived|env_group_quotas
config_warnings: list[str]
account_margin_target_pct: number|null
budget_weights_are_class_lines_not_additive_account_cap = true
budget_error: str|null
snapshot_fresh: bool
snapshot_stale: bool
snapshot_age_sec: number|null

parameter_provider:
  name: none|file
  mode: off|shadow|enforce
  status: disabled|no_proposal|validated_shadow|validated_shadow_partial
          |applied|partial_applied|blocked_double_count
          |source_missing|bad_json|schema_mismatch|expired|not_yet_available
          |invalid_quota|invalid_weights|invalid_parameters|error
  schema: "v15_class_parameters.v1|null"
  as_of: str|null
  generated_at: str|null
  source_hash: str|null
  source_idempotency_key: str|null
  segments:
    slot_group_quotas: {present, valid, applied, value, errors}
    budget_weights: {present, valid, applied, value, errors}
  static_quota_source: default|legacy_class_quotas_derived|env_group_quotas
  proposed_slot_group_quotas: object|null
  proposed_budget_weight_multipliers: object|null
  effective_slot_group_quotas: object
  effective_budget_weights: object
  warnings: list[str]
  evaluated_at: str|null
```

`budget_tier/leader_status` 由 trader 周期评估并写入 `state.class_policy_snapshot`；API 不主动请求 OKX K 线。snapshot 缺失、缺少 `evaluated_at_ms` 或超过 `V15_CLASS_POLICY_SNAPSHOT_MAX_AGE_SEC`（默认 7200 秒，匹配默认 3600 秒主轮询；允许 300 秒时钟偏移）时，API 使用保守配置档、把 `leader_status` 标为 `unavailable/static_fallback`、输出 `snapshot_stale=true`，且不采用 snapshot 中 Provider 的 `effective_*` 参数。该 TTL 独立于 `entry_blocks` 的 1800 秒窗口。

`global_positions` 与组持仓必须以 **V15 state** 为门控口径；既有顶层 `open_positions` 保持“OKX 实时持仓，失败回退本地仓”的展示兼容语义，前端 M1 的 `x/5` 必须使用 `slot_accounting.global_positions/global_cap`，不能用可能包含外部仓或对账延迟的 `open_positions`。

该对象由服务端根据 V15 state、配置和实时权益计算，前端不得重算。OKX 权益不可用时，`*_margin_usd` 与 `account_margin_target_pct` 可为 `null`，但组槽位计数仍可由 state 生成；若 state 也不可读，则 `slot_accounting=null` 并返回 `budget_error`，不得用硬编码 260U 权益或 5 槽默认值伪造实时状态。接口整体失败时保持现有响应字段可用，不得影响持仓与 `entry_blocks` 返回。

`/api/v15-ct/status` 当前是 CapitalManagerEngine 的精简状态；如无必要不在本期扩展，避免扩大契约面。

### 6.4 前端观测设计图

前端设计图定义现有 V15 观测面中的 5 个模块：

- M1 全局槽位与槽位组：使用 `slot_accounting.global_positions/global_cap` 展示 `x/5`，并展示 crypto、tradfi（美股 + 商品）的 state 持仓、软/硬上限与 `new_slot_available`。
- M2 类别预算线：美股、商品、加密的 tier、`budget_slots_active/prospective`、used、active/prospective target、remaining、来源；明确“类别线不可加总”。
- M3 动态溢出状态：本次候选是否可溢出、借用/借出组、`overflow_used`、软/硬上限；区分“组内基础槽”和“溢出槽”。
- M4 阻断原因与空态/降级态：全局槽满、组硬顶、无闲置槽、类别预算耗尽、OKX 不可用、预算计算失败、旧数据缺字段、过期阻断块。
- M5 周期参数提供方：展示 `name/mode/status/as_of/source_hash`、shadow 提案与生效值差异、校验告警；`none/off` 时明确“未接入自动调参”，不得展示成已生效的周期信号。

本期可以只交付设计稿与 API/日志，不新增前端 Tab；若 Plan 决定实现，只在现有 V15/监控页面增加观测卡片，不做交易操作按钮。

---

## 7. 测试与验收

### 7.1 纯策略单测（必须先 RED）

新增或更新 `tests/test_v15_asset_budget_policy.py`，至少覆盖：

1. `XAG/XCU/XAU` 归一为 `commodity`，`SPY/QQQ` 为 `us_stock`，`BTC` 为 `crypto`。
2. `tradfi` 组同时统计 NVDA + XAG，组槽位 2 的硬/软逻辑正确。
3. NVDA 的美股 envelope 不影响商品 `used_margin` 与 `remaining`。
4. 商品首个候选的 `budget_slots_active=1`、`budget_slots_prospective=1`、target 与 standard 数值正确。
5. 商品已有 1 仓、组内美股为 0 时，active=1、候选第二个商品的 prospective=2。
6. crypto 3 仓、tradfi 1 仓时，crypto 的组门允许借 tradfi 闲置槽，且 prospective=4；但当 crypto envelope 已超过 prospective target 时预算门仍可拒绝（槽位可借不等于预算可过）。
7. crypto 4 仓或组硬顶到达后，即使全局槽未满也拒绝，且 `budget_slots_prospective=null`、不扩展预算。
8. 两个组都达到软配额且全局满时，不产生溢出。
9. 旧仓超过类别 target 时只阻止新增，不修改旧仓、不产生平仓/撤单动作。
10. 多龙头风险聚合取最保守档；部分失败与全部失败的 warning/fallback 正确；`V15_BUDGET_LEADERS` 只覆盖显式类别、缺失类别继承内置默认；全部失败时默认落到 defensive，不允许商品静默 risk_on。
11. 配置非法、总和不为 5、未知类别覆盖时的确定性 fallback/warning。
12. 旧 `V15_CLASS_SLOT_QUOTAS` 到组配额/预算权重的迁移、`quota_source`、`V15_CLASS_QUOTA_ENFORCE=false` 降级为 warning 的行为。
13. 同一轮次中未成交候选不累计 class/group positions；只有 state 写入后才影响下一仓。
14. `entry_blocks` 全局满新写入、成功开仓后清除该币阻断块、`stale` 判定。
15. 响应/审计字段序列化不包含 OKX 密钥等敏感信息。
16. `ClassParameterProvider`：默认 `none` 零 IO；合法文件提案在 shadow 下只产出差异不改变 effective policy，enforce 下才覆盖；坏 schema/过期/未可用/配额和不为 5/乘数越界分别返回确定状态；同一文件 hash 与规范化结果幂等；provider 异常不影响开仓主链路。
17. 若旧 `k_class` 开关与新 provider enforce 同时开启，审计中必须出现“双重周期计权待裁决”警告；本期默认配置不得触发该叠加。

### 7.2 接线与回归

- 资金分配测试：确认 risk context 传入的 `budget_slots_prospective` / 组字段真正进入 envelope 与 `class_room` 计算，资金层不再用旧 `V15_CLASS_SLOT_QUOTAS` 二次裁决。
- 入场风险上下文测试：确认商品候选拿到独立预算与组槽位结果，`entry_blocks` 写入新字段；组门拒绝时 target 不做候选扩展。
- API 测试：用固定 state/权益验证 `slot_accounting`、`slot_groups`、active/prospective 预算行、`quota_source`、`config_warnings`；覆盖 OKX 失败、state 缺失和旧字段缺省。
- 全局槽门测试：满 5 仓时写入 `GLOBAL_SLOT_CAP_EXCEEDED` 且不进入下单；开仓成功后清除对应阻断块。
- TP profile 测试更新：XAG/XCU 的类别标签变为 `commodity`，但 TP 参数与原 crypto 回落口径一致；旧仓 `asset_class` 字段优先于 mapper。
- 运行 V15 全量 `pytest`，不得引入 `sys.path.insert` 新违规；测试文件沿用既有 `# noqa: guard-sys-path` 兼容写法。
- 本地不得修改生产 state 或真实下单；如需真实行情只读验证，可在云端执行只读脚本。

### 7.3 云端上线验收（代码合并后，另行确认部署窗口）

1. 云端备份 `/home/luke/.v15-trader.env` 与 `data/v15_state.json`。
2. 代码走 `GitHub → 云端 git pull --ff-only`，禁止直传代码。
3. 在 `/home/luke/.v15-trader.env` 显式写入新配置（`MAX_CONCURRENT_POSITIONS=5`、组映射、组软配额、硬顶、溢出上限、预算权重、商品多龙头、tier mode），重启 `v15-trader` 与 `v15-api`。
4. 启动日志确认：`quota_source=env_group_quotas`、三类预算行、`tradfi` 组 `NVDA 1/2(hard3)`、商品 `used=0`、`tier=neutral`、全局 `4/5`。
5. 等待一轮扫描，确认 XAG/XCU 若未达信号门槛会显示原技术等待原因；若通过信号门，则不得因 NVDA 的 `us_stock` **类别预算线**被错误拦截。若被账户可用保证金/挂单冻结/`51008` 拦截，属于账户级共享资金门，需按资金实际情况处理，不能解读为类别分桶失效。
6. 检查 `entry_blocks` 新字段与 `/api/v15-ct/account-overview` 的 `slot_accounting/slot_groups/class_budget_lines`；确认现有持仓管理、挂单和 algo 单不受影响。
7. 上线前用只读脚本复核 `total_eq`、`avail_eq`、各标的挂单冻结与 state envelope；若出现 `51008` 或保证金不足，按既有流程下调 `V15_MARGIN_TARGET_PCT` / envelope，不临时取消账户级硬顶。

### 7.4 回滚

- 代码回滚到上一 commit 并重启；新增 state/API 字段为增量字段，旧代码忽略未知字段。
- 环境变量恢复备份；不迁移、不删除 `v15_state.json`。
- 商品类别会随旧代码重新归一/回落为 `crypto` 预算桶；state 中已冻结的 `asset_class="commodity"` 原始标签可能仍被旧 API/明细直接展示，形成“标签为 commodity、预算桶为 crypto”的回滚期口径差异；已有持仓与网格不做改动，回滚说明中必须提示该差异。

---

## 8. 风险与待评审决策

1. **预算权重之和为 6 而非 5**：类别线不是账户总资金分配表；必须在接口和前端明确“不可加总为账户目标”。若评审认为这会误导，备选是严格归一权重到 5，但会稀释美股/加密单币标准额，需要重新评估 envelope 与现有仓兼容性。
2. **动态槽位的路径依赖**：先到先得可能让 crypto 借走 tradfi 闲置槽，随后商品信号出现时无全局槽。本期靠既有信号遍历/优先级决定顺序，不做跨类别候选组合优化；若评审要求“同一轮按信号强度分配最后槽位”，需追加轮次预扫描与槽位预留设计。
3. **旧仓 envelope 高估占用**：NVDA/UNI 的旧 `addon4` 字段会继续让类别预算偏保守。状态校正不纳入本期，但应另出 dry-run 修复方案。
4. **商品龙头代表性**：XAU 偏贵金属、XCU 偏工业周期；多龙头取最保守档可降低单龙头误判，但未来能源商品加入后可能需要按商品子类别分桶，而不是无限扩大单个 `commodity` 类。
5. **周期驱动的映射与双重计权风险**：`allocation_plan.v1` 是大类组合权重且当前带宽未触发，不能直接换算为槽位。v1 Provider 只接收已映射的软配额和权重乘数；未来接入前必须完成映射函数、PIT/TTL、滞回/最短保持期、影子对照和 `k_class` 双重计权审查。若“深跌低估→给加密更多槽位”需要独立估值信号，还须修复 BDSM 覆盖或引入可验证的回撤/均线/价格分位，并另立回测/对照实验，不能把人工判断直接固化为自动权重。

---

## 9. 评审检查清单

- [ ] 架构图中的入口、模块、配置、state/API 产物与本 SPEC 一致，且标出本次不改的交易/OKX 模块。
- [ ] 数据图中每个新增字段均有 producer、consumer、单位、降级路径；前端不重算。
- [ ] 前端图包含 M1–M5、空态/降级态、单位与“示例值”标识，不新增一级 Tab。
- [ ] 评审明确接受“预算权重和为 6、类别线不可加总”或要求改为严格归一。
- [ ] 评审明确接受第一版“候选顺序驱动溢出”而非跨类别最优分配。
- [ ] 评审确认周期 Provider 本期只做契约、文件读取和 shadow seam，不接 40/62 映射、不改变实盘参数。
- [ ] 评审确认 `budget_tier` 不开放给周期提案覆盖，未来如需开放应升级契约版本。
- [ ] 评审通过后进入 PLAN；PLAN 必须引用本 SPEC、周期参数契约与三图路径。
