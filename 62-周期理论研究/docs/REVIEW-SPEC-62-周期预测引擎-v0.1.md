# REVIEW — SPEC-62-周期预测引擎 v0.1 + 三图

> 评审对象：[SPEC-62-周期预测引擎-v0.1](../SPEC-62-周期预测引擎-v0.1.md)、[架构图](./DESIGN-62-cycle-forecast-arch.md)、[数据图](./DESIGN-62-cycle-forecast-data.md)、[前端图](./DESIGN-62-cycle-forecast-frontend.html)
> 日期：2026-12-21　评审方式：作者自审（逐条对照现有产物与代码事实）+ 三图交叉核对
> 独立性声明：本报告由 SPEC 作者自审，独立性有限；P0 项建议在 Plan 前做一次交叉复核（可由另一 Agent 只读复核）
> 结论：**不放行进入 Plan**。P0 × 6、P1 × 11、P2 × 8；其中 P0-1（调度前提）、P0-2（窗口双实现）、P0-3（假借原文）必须先修。

---

## 一 · 结论摘要

| 维度 | 判定 | 说明 |
|---|---|---|
| 能力边界诚实性 | 基本通过 | §0 表与 `point_turn=unavailable` 明确；但「改造美林」在 capability 中缺独立项（P1-4） |
| 与既有契约一致 | 部分通过 | 康波/基钦/减仓红线未见违反；但 `asset_mapping` 类归属被写成"原文"（P0-3） |
| 产物契约完整性 | 不通过 | 缺 `run_hash` 校验、缺 per-cycle `as_of`、缺 API 字段白名单（P0-6 / P1-2 / P1-5） |
| 窗口层逻辑 | 不通过 | 窗口起止可早于当期、状态枚举缺 `open/expired`、年→月换算未声明（P1-1/3） |
| 下游治理 | 部分通过 | 白名单方向正确；但 15 已直读 allocation_plan，新增消费无收益（P0-5） |
| 调度可行性 | 不通过 | 仓库内不存在"季度配额任务"，§6 前提不成立（P0-1） |
| 三图一致性 | 不通过 | 图缺 `contract.phase_table → L4` 边；前端缺「改造美林未复原」展示（P1-9、图↔SPEC 清单） |
| 验收可执行性 | 部分通过 | E-AC 覆盖较全；E-AC9 与 §1 规则状态自相矛盾（P0-4） |

**通过的项（保留，不要改坏）**

1. 14 条规则三分类结构清晰，拒绝项（R06/R07/R11/R12）没有被包装成可计算。
2. 禁止键（`point_date`/`next_turn`/`target_price`/`expected_return`）与 `direction=null` 的硬约束完整。
3. 「窗口不进配比」在架构图与 SPEC 中一致（L4 与 L6 无连线）。
4. 配比「逐字段相等」（E-AC4）方向正确，能防第二套计算源。
5. 资产映射与配比「不互相推导」的原则写清楚了。
6. 图的门禁意识正确：Tab 仍 6、子页新增、无新 timer 的意图正确（但前提需修，见 P0-1）。

---

## 二 · P0（阻断，必须修后才能进 Plan）

### P0-1 调度前提不成立：「现有季度配额任务」不存在

- **证据**：SPEC §6 写「新增：季度 资产配额任务尾部 → `cycle_forecast.py --write`」；但 `deploy/systemd/` 中与周期相关的只有 `dreambuddy-alloc-drift-alert.{service,timer}` 与 `dreambuddy-event-cycle.{service,timer}`，**没有** `asset_alloc` 的季度任务；`asset_alloc.py` 也未发现被任何 timer 调用。
- **影响**：E1 的"链在现有任务尾部"无法落地；若为此新建 timer，直接违反 E-AC11「不新增 timer」，形成自相矛盾。
- **修法（二选一，必须写死）**：
  - A（推荐）：本期**只提供 CLI**，由人工季度执行；SPEC §6 删去"尾部调用"，E-AC11 改为「`deploy/systemd` 零改动」。
  - B：新建季度 timer，但需用户明确批准，并删除"不新增 timer"表述与 E-AC11 相应条款。
- **复审判据**：SPEC §6 与 E-AC11 不得再出现"现有季度任务"这一不存在的前提。

### P0-2 窗口双实现：前端已有一套窗口算术，引擎再算一套

- **证据**：`3.1-FRONTEND/src/lib/cycle-window.ts:2` 自述「来源：40 theory_cycle.projection.window（三层转折窗）+ 62 契约康波 phase_table + allocation_plan 表 A」，并被 `CycleAllocation.tsx` 使用；本 SPEC L4 又要"归一化窗口"。同一产物将存在两个 SOT。
- **影响**：前端"资产配额"页与"引擎输出"页可能显示不同窗口；用户无法判断哪个为准；后续改口径会双改。
- **修法**：
  1. 明确 **`cycle_forecast.windows` 为唯一窗口 SOT**；
  2. `cycle-window.ts` 降级为「仅旧页面兼容的展示适配器」，并在文件头标注 `deprecated: 口径以 cycle_forecast 为准`；或
  3. 本期引擎窗口只做"分类与标注"，不改变数值，前端旧页继续用旧函数，但必须在两处页面显示同一口径说明。
- **复审判据**：SPEC 增加一节「窗口 SOT 归属」，并在 E-AC 中新增断言：两处窗口数值一致，或旧实现被显式标记为兼容层。

### P0-3 `asset_map.asset` 类归属是新增映射，却标成 `mapping_origin="原文"`

- **证据**：契约 `asset_mapping` 条目只有 `claim`（如「大宗商品牛市」「现金/债券占优」），**没有** `asset` 类字段；SPEC §4 示例给出 `"asset": "CASH"` 且 `mapping_origin="原文"`。把"现金/债券占优"归到 `CASH` 类是本仓动作，不是原文。
- **影响**：违反"不得假借权威"的既有纪律（与 `±6 个月` 被标 `本仓推断` 同一条原则）；下游可能读成"周金涛说配置 CASH 18%"。
- **修法**：
  - 拆两个字段：`claim_origin ∈ {原文, 本仓推断}`（claim 文本的来源）与 `class_mapping_origin: "本仓映射"`（claim → 8 类的映射）；
  - 所有 5 条 `asset_map` 的 `class_mapping_origin` 必须为 `本仓映射`；`mapping_origin` 只描述 claim；
  - 前端 M3 增加一列/徽标「类归属：本仓映射」。
- **复审判据**：E-AC3 增断言：`class_mapping_origin` 必填且不得为"原文"。

### P0-4 规则状态枚举不自洽，E-AC9 必然失败

- **证据**：
  - §1 R06 状态「拒绝」但落层写「L4 仅预注册」；E-AC9 要求「`rejected` 的 `landing_layer=null`」→ 直接冲突；
  - §1 出现「部分可计算」（R08）、「可计算但已否证」（R13），而 §1 统计只给 5 类（可计算/部分/仅展示/未复原/拒绝），未定义机器枚举；
  - 若 E0 的 `cycle_engine_rules.v1.json` 用 5 值枚举，R08/R13 无法入表。
- **影响**：E0 交付物无法通过自身验收；规则台账与 SPEC 表格会漂移。
- **修法**：
  - 定义 6 值枚举：`computable | partial | shadow_only | display_only | unresolved | rejected`；
  - 增加 `surrogate` 字段：R06 `engineering_status="rejected"` + `landing_layer=null` + `surrogate="L4.preregistered"`；R11/R12 无 surrogate；
  - §1 统计改为按 6 值重算（computable 2 = R01/R14；shadow_only 1 = R13；partial 1 = R08；display_only 4；unresolved 1；rejected 5）；
  - E-AC9 改为「`rejected` 的 `landing_layer=null`，允许 `surrogate` 非空」。
- **复审判据**：用 6 值枚举跑 schema，14 条全部通过。

### P0-5 15 告警已是 allocation_plan 的直接消费者，新增引擎消费无收益

- **证据**：`15-监控告警系统/scripts/alloc_drift_alert.py:5` 明写「只读：40-周期神经网络系统/allocation_plan.json + weights_history.json」，并直接读 `target`。
- **影响**：
  - 若 E3 让 15 改读 `cycle_forecast.allocation`，等于把告警依赖加在引擎上，引擎 stale 时告警链被牵连，违反 fail-open；
  - 若 15 同时读两者，则出现两个 target 来源，漂移风险叠加。
- **修法**：**E3 删除**，明确「15 保持现状，不消费引擎产物」；§5 表格中 15 一行改为「不接入（已直读 allocation_plan）」；若未来确需窗口上下文，只能以"人工通知"形式，不进告警链。
- **复审判据**：E-AC8 增断言「15 对 `cycle_forecast` 的引用为 0」。

### P0-6 配比快照无 `run_hash` 校验，下游可读到最长 130 天的旧 target

- **证据**：SPEC §4 含 `allocation.run_hash`，但 §8 降级表只按"输入年龄 >130 天"判 stale；未定义「引擎内嵌 `run_hash` ≠ 当前 `allocation_plan.run_hash`」时怎么办。若季度中途重跑 allocation，引擎快照仍会显示旧 target。
- **影响**：下游（尤其前端）会把旧配比当当期；比"过期 130 天"更隐蔽。
- **修法**：
  - `/api/cycle/forecast` 读取时比对：产物 `allocation.run_hash` 与当前 `allocation_plan.json#run_hash` 不等 → 返回 `status="stale"`、`stale_reasons=["allocation_hash_mismatch"]`，前端灰显；
  - 引擎生成本身也做同样校验，不一致时 `status="stale"` 并在 `stale_inputs` 写两项 hash；
  - 数据图补一条 `run_hash 不一致` 分支。
- **复审判据**：新增 E-AC：构造 hash 不一致 → API 返回 stale，且 `target` 不被标记为可告警。

---

## 三 · P1（应在 Plan 前修，或写入 Plan 的必做项）

### P1-1 窗口状态缺 `open/expired`，且窗口可早于当期

- **证据**：库兹涅茨 `projection.window = 2025-05 → 2033-06`，而 `as_of` 为 2026-12；窗口已开始 19 个月。SPEC §3.4 `status` 枚举只有 `not_scored/pending/hit/miss`，没有"进行中/已过期"。
- **影响**：前端"窗口总表"会把已开始的窗口显示成"未来窗口"；也无法判断哪个窗口已失效。
- **修法**：`status` 增 `open | expired`（按 `as_of` 与 `from/to` 派生）；`horizon_months` 保留总量，另加 `months_remaining`（派生，不落盘或落盘均可，但需定义）；前端 M2 增"状态"列。

### P1-2 单一 `data_cutoff` 掩盖周期数据滞后

- **证据**：`theory_cycle.json` 中基钦 `as_of_period="2026-10"`、`data_lag_months=2`；库兹涅茨/朱格拉也有各自 `as_of_period`。SPEC §4 只给顶层 `data_cutoff="2026-12"`，`phases[]` 未透传 `as_of_period`。
- **影响**：下游会把基钦相位当成 2026-12 的实况，实际是 2026-10 且滞后 2 个月。
- **修法**：`phases[]` 每条增 `as_of_period` 与 `data_lag_months`（有则透传）；顶层 `data_cutoff` 改为"最旧输入"或保留并注明"非逐层截止"。

### P1-3 康波年→月换算是本仓动作，`method_source="原文"` 不准确

- **证据**：契约 `phase_table` 只有年份（`"2019"`/`"2030"`）；SPEC 输出 `2019-01 → 2030-12`，起止月是本仓约定。
- **修法**：窗口增 `granularity`（`year` 原文 / `year_to_month` 本仓换算），或 `method_source="原文"` + `granularity="year_to_month"` 并在 note 说明；前端标注「月为展示粒度」。

### P1-4 capability 缺「改造美林」独立项

- **证据**：§0 表把「美林基线」与「改造美林」分开；§4 `capability` 只有 `clock: available_proxy`，`modified_merrill` 只在 `clock` 内。
- **影响**：M1 能力条无法显示"改造美林未复原"，与 §0 的诚实表不一致。
- **修法**：`capability` 增 `modified_merrill: "unavailable"`；前端 M1 增对应 pill（或 M5 已有，但 M1 也应有）。

### P1-5 API 字段白名单未列具体字段

- **证据**：§5 只写"白名单 `/api/cycle/forecast`"，E-AC7 要求"与产物字段一一对应"，但没有清单。
- **修法**：在 §5 增白名单表（允许：`schema/engine_version/status/capability/phases/nesting/clock/windows/asset_map/gaps/allocation/disclaimer/stale_*`；禁止：内部 diagnostics、输入绝对路径）。

### P1-6 规则台账缺失时的降级未定义

- **证据**：§8 列了 7 种缺失，但没有 `cycle_engine_rules.v1.json` 缺失。
- **修法**：规则缺失 → `rule_set_version=null`、`degraded:["rules_missing"]`，仍输出其余块；不得用代码内硬编码规则顶替（否则规则台账失去 SSoT 意义）。

### P1-7 约束层字段名与既有 SPEC 不一致

- **证据**：本 SPEC 用 `allocation.constraint`；`SPEC-KONDRATIEFF-CONSTRAINT` 产物字段为 `kondratieff_constraint`（含 `status/phase/rules_hit/...`）。
- **影响**：约束层落地后需要二次改契约。
- **修法**：统一为 `allocation.constraint` 并定义 `source_field="kondratieff_constraint"` 的映射；或在 SPEC 中直接沿用 `kondratieff_constraint` 名称。

### P1-8 `window_quality` 与 `status` 语义重叠

- **证据**：两者都出现 `not_scored`；`calendar_only`/`duration_frequency` 是来源，`not_scored` 是评分状态。
- **修法**：`window_quality ∈ {calendar_only, duration_frequency, historical_cluster, preregistered}`；`status ∈ {open, expired, pending, hit, miss, not_scored}`；两字段正交。

### P1-9 架构图/数据图缺 `contract.phase_table → L4` 边

- **证据**：SPEC §3.4 明确康波窗口 `basis="contract.phase_table(kd.v1)"`；架构图只有 `S1 → L5`，数据图只有 `DS1 → G2/P1`，均无到 L4/G1 的边。
- **修法**：架构图补 `S1 --> L4`；数据图补 `DS1 --> G1`，并标注字段 `phase_table.from/to (year)`。

### P1-10 `gaps` 清单两处不一致

- **证据**：§3.5 提到"中国商品/人民币资产"缺口；§4 `gaps` 示例只有房地产/美元/改造美林/预注册。
- **修法**：统一为 5 条（房地产、美元、中国商品、改造美林、预注册），或删除 §3.5 未落地项。

### P1-11 E-AC2 未覆盖「窗口文本不得出现绝对化措辞」

- **证据**：E-AC2 只 grep 键名；`note`/`disclaimer` 仍可能写入"必然/将会/目标价"等词。
- **修法**：复用既有 N-AC10 词表（必然/一定/将会涨/目标价），对 `windows[].note`、`asset_map[].claim`、`disclaimer` 做 grep。

---

## 四 · P2（可进 Plan 后修）

1. **P2-1** `allocation.constraints` 只保留 5 字段，丢弃 `iterations/clamped/scale_factor/hard_clipped`，未声明"诊断字段不透传"。建议显式白名单，避免下游误以为完整。
2. **P2-2** `usable_for_alert` 命名误导：引擎不决定告警开关。改 `usable_for_engine_context`，并注明 15 不消费。
3. **P2-3** API 的 `not_ready` 未在产物 `status` 枚举中；需在 §5 注明"API 态，不落盘"。
4. **P2-4** `clock.phase_tag` 缺 `effect="tag_only"`，易被读成调制。
5. **P2-5** E-AC12 未断言「拐点预测不可用」徽标在 `degraded/stale` 下仍显示。
6. **P2-6** `CycleSub` 类型需扩 `engine`（Plan 细节，前端改动点需写明）。
7. **P2-7** 窗口起止月粒度、`horizon_months` 定义应进 schema `description`，避免实现者各写一套。
8. **P2-8** §1「覆盖全部可提取主张」应改为「本轮覆盖清单（14 条）」，并附规则→卡号映射；"所有理论"不可证。

---

## 五 · 逐图评审

### A · 架构链路图（arch）

| 级别 | 问题 | 修法 |
|---|---|---|
| P0 | 无 | — |
| P1 | 缺 `S1(contract.phase_table) → L4` 边（康波窗口来源） | 补边并标字段 |
| P1 | 缺 API 读时 `run_hash` 校验节点（P0-6 的落点） | 在 `D1` 前加校验节点与 stale 分支 |
| P1 | 规则台账只连 L7，实际应为所有层的准入依据 | 改为 `S2 --> L1..L7` 或加"规则门禁"汇总节点 |
| P2 | `N4` 箭头方向语义模糊（是"out→N4"还是"U2→N4"） | 统一为 `U2 -. 禁止读取 .-> OUT` 的反向禁止标注 |
| P2 | 入口 E1/E2 与分期 E1–E4 命名冲突 | 图内改 `IN1/IN2` |

### B · 数据消费图（data）

| 级别 | 问题 | 修法 |
|---|---|---|
| P0 | 缺 `DS1 → G1`（phase_table 供 KD 窗口）；缺 `run_hash 不一致` 降级分支 | 补边与分支 |
| P1 | 15 直读 `allocation_plan` 的既有路径未画，导致"引擎是 15 唯一上游"的错觉 | 画 `P3 --> 15` 虚线并标"既有，不经引擎" |
| P1 | `horizon_months` 未进字段契约表 | 补行（月，窗口总月数） |
| P2 | 双源表未列"引擎窗口 vs 前端旧窗口" | 增一行，标 SOT 归属（P0-2） |

### C · 前端设计图（frontend）

| 级别 | 问题 | 修法 |
|---|---|---|
| P0 | 无 | — |
| P1 | M2 无"进行中/已开始/已过期"状态列 | 增状态列，用 P1-1 的 `open/expired` |
| P1 | M3 未标"类归属：本仓映射" | 增列或徽标（P0-3） |
| P1 | M1 无「改造美林 未复原」pill | 增 pill（P1-4） |
| P2 | `asset_map=[]` 的空态未给 | 增空态卡 |
| P2 | M4 的"康波约束层：未实现"未显式对应 `constraint_status` 字段 | 文案与字段绑定 |

---

## 六 · 图 ↔ SPEC 不一致清单（必须逐条闭环）

| # | 图 | 不一致 | SPEC 依据 | 处置 |
|---|---|---|---|---|
| 1 | arch | 无 `contract.phase_table → L4` | §3.4 `basis` | 补边 |
| 2 | data | 无 `DS1 → G1` | §3.4 / §4 | 补边 |
| 3 | arch/data | 无 `run_hash` 校验分支 | §4 `run_hash` + P0-6 | 补节点/分支 |
| 4 | frontend | M1 缺「改造美林 未复原」 | §0 / §3.3 | 先补 SPEC capability，再补图 |
| 5 | frontend | M3 缺「类归属 本仓映射」 | §3.5 | 补列 |
| 6 | arch | 规则台账仅连 L7 | §1 / §2 L0 | 补规则门禁 |
| 7 | frontend | M2 无窗口状态列 | §3.4（修 P1-1 后） | 补列 |
| 8 | data | 15 既有直读路径缺失 | §5（修 P0-5 后） | 补虚线 |

---

## 七 · 复审门槛（Definition of Ready for Plan）

- [ ] P0-1～P0-6 全部修复，且 SPEC/E-AC/三图同步更新；
- [ ] P1-1～P1-11 至少修复 9 项，剩余 2 项写入 Plan 的必做任务并注明理由；
- [ ] 图↔SPEC 8 条不一致全部闭环（改图或改 SPEC，不得只改一处）；
- [ ] 规则台账 6 值枚举跑通 schema（14 条）；
- [ ] 窗口 SOT 归属写死（engine 或旧前端二选一）；
- [ ] 交叉复核（非作者）确认 P0 已无遗漏。

---

## 八 · 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v0.1 | 2026-12-21 | 首轮自审：P0 × 6（调度前提、窗口双实现、假借原文、规则枚举、15 冗余消费、run_hash 缺失）、P1 × 11、P2 × 8；逐图评审；图↔SPEC 不一致 8 条；复审门槛 |
