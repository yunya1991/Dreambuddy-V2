# DESIGN-20261127 — 工程级架构与数据流框架（三层 × 三能力链 × 三业务闭环）

> **版本**: v0.12 Proposal
> **日期**: 2026-11-27
> **状态**: **待用户确认（设计阶段；49 契约登记已按 D-21 执行并验证）**
> **v0.12 变更**: D-27/D-28/D-29 已确认——单仓双轨、`release/cloud` + `main`、`origin` 为唯一 canonical；过渡方案见 [PLAN-20261127-TRANSITION-DUAL-TRACK.md](./PLAN-20261127-TRANSITION-DUAL-TRACK.md)。
> **v0.11 变更**: D-22 已确认——AI 对齐主轴按 **A 可读 → B 可调用 → C 可编排 → D 可消费** 推进，映射 S0–S3。
> **v0.9 变更**: D-21 已确认并落地——`final_decision_signal.v1.2` 补登记进 `contract_manifest`、纳入 validate 与 freeze 清单；修正 freeze 脚本默认版本；C-09 关闭。
> **v0.8 变更**: 按四模块代码核验（AUDIT-20261127）修正：路由双词表、54 可见性机制、49 契约版本与 v1.2 未登记；新增 C-08..C-11、D-21 与 §15 代码核验基线。
> **v0.7 变更**: 新增 §14.7 Rust 组件选型与接入点（12 项选型、5 类接入点规格、13 条统一规范、G-RUST-1..6 门禁）。
> **v0.5 变更**: D-12/D-13 已确认——契约预留 + S2 单点 Rust 试点；§14.5 新增四条硬规则（单向/无共享/单一主实现/可单独杀死）。
> **v0.4 变更**: 新增 §14 语言与运行时边界（Rust 调研结论）；新增 D-12..D-16 待确认；配套调研报告 RESEARCH-20261127。
> **v0.3 变更**: 用户确认"最小骨架优先"路线——骨架 = 契约 + 装配 + 门禁三件套；埋点先于迁移；首个最小闭环 = 执行链 L1 直答；横向扩展以 capability 为单位。§11 重写，§13 新增 D-09..D-11（已确认）。
> **定位**: 把 v0.1 的「包骨架 + 单链数据流」升级为**工程级完整框架**：三层能力层（结构）× 三能力链（资产）× 三业务闭环（运行）三者正交，并给出信息数据平面、控制/执行链、契约面、工程门禁与分阶段验收。
> **与 v0.1 的关系**: [DESIGN-20261126-PACKAGE-SKELETON.md](./DESIGN-20261126-PACKAGE-SKELETON.md) 仍是**分包子集**（§9.1 直接引用，不重复）；本文新增运行闭环与数据/契约/门禁部分。两者不冲突，v0.1 的 5 个决策点在本文 §13 收敛。
>
> **设计输入（权威优先级从高到低）**:
> 1. 配置与代码现状（可执行事实）— `22/config/live_symbols.json`、`47/registry/execution_rights.json`、`dreambuddy_l0/envelope.py`、`56/runtime/l2_envelope.py`
> 2. [SYSTEM_ARCHITECTURE_OVERVIEW.md](./SYSTEM_ARCHITECTURE_OVERVIEW.md) v4.2（架构 SSoT）
> 3. [SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md](./SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md) v0.3.5（三业务闭环 SSoT）
> 4. [3+3架构模块映射.md](./3+3架构模块映射.md) v1.2（模块归层/归链）
> 5. [49-交易框架协议/SPEC.md](../49-交易框架协议/SPEC.md) v0.14.2（交易契约）
> 6. `DreamBuddy-一站式AI交易服务平台-项目介绍-2026.pptx`（对外叙事；**营销口径，冲突以 2/3/4 为准**）
>
> **配套图**: [ORTHOGONAL-20261127-3VIEW.svg](./diagrams/ORTHOGONAL-20261127-3VIEW.svg) · [E2E-20261127-DATAFLOW.svg](./diagrams/E2E-20261127-DATAFLOW.svg)

---

## 0. 结论先行

**一句话**：这套系统的工程骨架不是"三层 + 三条链"的加法，而是**三个正交坐标轴**：

| 轴 | 回答 | 落点 | 不许做的事 |
|---|---|---|---|
| **三层** L0/L1/L2 | 这段能力**归谁所有**（是否依赖生成式 LLM） | 代码目录 + 依赖方向 | 不允许按层拆成可独立部署的服务 |
| **三能力链** 交易/训练/产品 | 这份资产**服务于哪条能力资产线** | `composition/` 装配 + 能力包 | 不允许按链复制模块目录 |
| **三业务闭环** 交易/涌现/执行 | 一次业务**怎么跑完并回流进化** | 运行态状态机 + 事件 + 门禁 | 不允许用闭环图代替权限边界 |

由此得到 5 条工程定论（本文的"设计交付物"）：

1. **一份状态**：`trace_id` 是唯一贯穿键；`event_id = sha256(business_key)` 是唯一去重键。请求、交易、训练三张台账都必须能被同一个 `trace_id` 串起来（[SPEC §7.2](./SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md)）。
2. **两套门禁**：**在线门禁**（13 风控 Fail-Closed + live 四闸 + 单出口）与**离线门禁**（45 评测 + 48 裁决 + 独立复核 + 版本发布）。两套门禁的判定主体不同，任何一方都不能代签另一方。
3. **三个平面**：在线服务与执行面、L0 数据/证据/记忆面、离线训练与发布面（[SPEC §3.1](./SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md)）。平面之间只允许"同步调用（只读）/异步事件/版本化发布"三种耦合。
4. **四类契约**：`l0-v1` 信封、`L2Envelope 0.1`、`capability_manifest`（L1 能力唯一事实源）、`chain_event`（跨链信封）。**禁止第五套**；扩展一律走版本升次 + ADR。
5. **链是装配，闭环是运行**：三能力链只允许在 `composition/` 中出现；三业务闭环只在运行态与事件里出现。二者都不产生新的模块副本。
6. **最小骨架 = 契约 + 装配 + 门禁，不是目录树**（v0.3 用户确认）：目录是最容易做、验证价值最低的部分；骨架的验收是"一个真实请求穿过三件套并留下可判定证据"。**埋点先于迁移**——埋点是门禁的数据源，不是事后看板。

**因此"完整骨架"= 层（静态结构）+ 链（资产装配）+ 闭环（动态运行）+ 数据平面（事实与证据）+ 门禁（可判定）**。少任何一项，系统就退化成"一堆能跑的脚本"。

---

## 1. 口径仲裁：设计输入之间的 7 处冲突

工程级架构必须先消灭"同名不同义、同数不同值"。以下为本次调研实际核到的冲突（均给出锚点），处理原则：**配置/代码 > SSoT > 映射 > PPT**；未裁决项列为 §13 决策点，不在本文擅自改口径。

| ID | 冲突 | 证据 | 处置 |
|---|---|---|---|
| C-01 | 路由阈值 **0.65（代码）vs 0.7（SSoT）** | `34-前端应用训练系统/core/route_confidence.py` 第 44 行 `THRESHOLD_HIGH = 0.65`；SSoT 第 991/2529 行写 `0.7` | 建议以 **0.65** 为唯一值并回改 SSoT（理由：bge-small 真实相似度分布 0.6–0.7，0.7 会大量误转 L2）；列为 D-04 |
| C-02 | 实盘标的数 **70 / 72 / 73** 三处不一致 | `22/config/live_symbols.json` **v5 / 70 标的 / 9 类**（实测）；映射表第 22 行仍写 "v3：72 标的"；`47/registry/execution_rights.json` v0.9 登记 **73**（70 个 `live:50-bypass` + BTC/ETH/SOL） | 唯一 SSoT = **22 v5（70 标的）**；73 = 70 + 3 独占，是**登记口径**不是标的数；映射 v1.3 修正旧行；列为 D-06 |
| C-03 | 49 被旧文档写成"运行节点" | 48 FULL-CHAIN 旧表述 `48→40→43→49→50`；[三链 SPEC §4.2.1](./SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md) 已判定为历史口径 | 本文统一：**49 是契约层，不在链路上"经过"**；G-BCL-0 已有机器判定 |
| C-04 | 编号 54/55/56/57/59 未入 3×3 映射 | 映射 v1.2 只覆盖 1–53；但 `54-L1架构能力聚合层`、`56-L2架构能力聚合层`、`57-Agent提示词工程`、`59-通用组件管理` 已是运行代码 | 出映射 **v1.3** 补齐（D-05）；本文 §3/§4 已按其实际职责归层归链 |
| C-05 | "三链"三种含义混用 | 能力链（交易/训练/产品）、业务闭环链（交易/涌现/执行）、思维链（S/C/F） | 本文全文强制区分；**凡写"三链"必带限定词**；G-BCL-0 加入命名扫描 |
| C-06 | `L0–L6` 在 11 域内是"七层交易决策栈"，与全局 L0/L1/L2 **同名不同义** | `ARCHITECTURE_MAP.md` §1.2；`11-易经推理系统` TECHNICAL_DESIGN v4.6.1 | 工程上强制命名空间前缀：全局 `SYS.L0/SYS.L1/SYS.L2`，11 域 `11.L0…11.L6`。日志、指标、trace 节点一律带前缀（D-07） |
| C-07 | PPT 营销口径与实现口径偏差 | PPT：58 编号模块、70 标的、56 页面、6 种界面；实际：58 = 1–53 + 54/55/56/57/59 恰好相符；70 与 22 v5 相符；56 页面未逐一核验 | 58 / 70 可采信；"56 页面""六种界面"属产品口径，不入架构约束；PPT 不作为实现依据（已在文首声明） |
| C-08 | 49 版本双写 | `49/SPEC.md:1` 为 **v0.14.2**；`49/contracts/contract_manifest.v1.json:3` 的 `spec_version` 为 **v0.15** | 区分"文档版本"与"契约清单版本"语义；D-21 一并裁决 |
| C-09 | 49 存在未登记契约 | ~~`final_decision_signal.v1.2.json` 未进 manifest~~ | **已关闭（2026-11-27）**：v1.2 已登记并纳入 validate；6 份契约全 frozen，6 examples 通过，7 tests 通过；freeze 脚本默认版本已修正为 v0.15/contract-freeze-v2 |
| C-10 | 路由双词表被混写 | 信封 `trace.route ∈ {L1_DIRECT,L2_HANDOFF}`（`l2_envelope.py:32`）；`decide_cognition_route()` 输出 `cognition_signal.l2_route ∈ {retrieval_augmented,deep_reasoning}`（`l2_route.py:22-24`）；真正的 L1/L2 门控在 `34/core/route_confidence.py:44` | 文档必须分两段写：门控（34）→ L2 子路由（56），不得再用"56 决定 L1/L2" |
| C-11 | 54 可见性机制与文档不符 | 能力条目无 `visibility` 字段；实际是 manifest 级 `visibility_default`（当前 `public`）+ `visibility_internal` 黑名单（`l1agg/capabilities/manifest.py:82-124`），前端 `CapabilityPicker.tsx` 参与拦截 | 改写 §3.2；"per-cap visibility=public" 的说法作废 |

> 另核到一项**文档级错误**：`l0-v1` 信封的错误码是 **9 值枚举**（`not_found/unavailable/conflict/invalid/timeout/degraded/unknown_scope/fetch_error/all_sources_unavailable`，见 `dreambuddy_l0/envelope.py` 第 13–25 行），并非其他文档常说的"六值"。本文 §8.3 以代码为准。

---

## 2. 3×3×3 正交模型

### 2.1 三轴定义

```
                     ┌──────────────── 三能力链（资产视角）────────────────┐
                     │  交易框架链(49)   模型训练链(34+48)   产品能力链(3.1/52/6/7/8/53) │
     ┌───────────────┼──────────────────────────────────────────────────────┤
三层 │  L2 驱动层     │  25/6(研究面)        34/48/32            3.1/52/53/46/24   │
（归属）│  L1 智能层     │  9/10/11/12/14/17/29/40/42/43/50/23/13/16/22/51/26/27/28 │
     │  L0 基础层     │  18/19/20/21/38/39   4/33/2-KNOW/45     47/41/7(索引面)  │
     └───────────────┴──────────────────────────────────────────────────────┘

                     ┌──────────────── 三业务闭环（运行视角）────────────────┐
                     │   交易链（怎么做成）  涌现链（怎么进化）  执行链（怎么跑任务） │
     ┌───────────────┼──────────────────────────────────────────────────────┤
三层 │  L2            │  只读观察              D2/D3 实验与裁决      SACG + DSH 主战场 │
     │  L1            │  决策/风控/执行（热）   只提供评测对象         L1 直答 + 领域能力   │
     │  L0            │  事实/证据/记忆        真值与证据沉淀         fetchContext/settle  │
     └───────────────┴──────────────────────────────────────────────────────┘
```

**读法**：同一模块在三张视图里位置不同，但**只有一个物理实现**。工程上表现为：目录按"层"切，`composition/` 按"能力链"装配，运行态事件按"业务闭环"归类。

### 2.2 正交性验证（互不替代的证明）

| 若混淆 | 会产生什么错误 | 本设计的判定 |
|---|---|---|
| 把能力链当目录 | 11 号同时属于交易链与训练链 → 复制两份，双写漂移 | 链只在 `composition/` 装配（D-02） |
| 把业务闭环当目录 | "交易链服务"里塞进 13/16/22，绕过 L1 热路径 → 撞 H1/H2 红线 | 闭环只存在于运行态与事件 |
| 把思维链 S/C/F 当执行链 | "C 链"与"C-drive"混用 → 编排与思维方法纠缠 | S/C/F 只在 `l2/kernel` 的技能选择中体现 |
| 把 11 域 L0–L6 当全局层 | 日志里 `layer=L0` 既有"战略层"又有"数据层" → 排障不可能 | 强制 `SYS.` / `11.` 前缀（D-07） |
| 把 D1/D2/D3 当开发链 D/Z/E | 涌现维度与开发方法论混号 | D1/D2/D3 只属涌现链 |

### 2.3 归属判据（唯一判据 + 四个灰区）

**唯一判据**：*是否依赖生成式 LLM 推理*。依赖 → L2；不依赖 → L0 或 L1。

灰区规则（沿用映射 §2，本文只做工程化收口）：

1. 本地模型（FinBERT / 嵌入 / KNN / 贝叶斯）→ **L1**；
2. 工具链（pandas / ta-lib / 规则引擎）→ **L0 或 L1**（按其是否产出"金融判断"）；
3. 混合组件按**主体能力**归层，形态可降级、归属不变（例：25 的只读元数据可在 L1 暴露，但主体仍 L2）；
4. 编排 ≠ 生成：GraphExecutor 属机制（L2 内部机制，不算生成），Reflector 的 LLM 部分属 L2；**一次 LLM 调用即 L2**。

---

## 3. 三层能力层（静态结构）

### 3.1 L0 基础能力层 — 事实、经验、证据（零 token，不对外路由）

L0 不是一个"数据目录"，而是**四张面**：

| 面 | 组成 | 职责 | 对外形态 |
|---|---|---|---|
| 数据面 | 18 采集 → 19 DAL → 20 清洗 → 21 特征 → 38 库管 | raw→silver→gold→feature 的单一写入通道 | 只经 DAL 端口暴露 |
| 认知面 | 4 MEMORY（C1–C4）、2-KNOWLEDGE、35 协作规范 | 经验/知识/案例的检索与沉淀 | `recall/record/verify` + `fetchContext/settle` |
| 证据面 | 45 评测、48 实验度量（存储侧）、33 REA、41 索引、39 语义 | 让每个结论可回溯、可回放 | 证据引用 + 哈希 |
| 契约面 | 47 MCP registry（只读事实）、`execution_rights.json` | 能力与权限的登记事实 | 只读查询 |

**L0 不变式**：
- **I-L0-1**：L0 不对外路由；只能被 L1/L2 以 `fetchContext`（前）与 `settle`（后）调用。
- **I-L0-2**：生产数据只有**唯一写入口**（云端，DB 属主 `luke`，写前 `sqlite3 .backup`）；本地只读副本。
- **I-L0-3**：L0 返回的一切结果必须带 `version/source/timestamp/degraded/error_code`（`l0-v1`）。

### 3.2 L1 基础智能层 — 零 token 确定性内核（秒级，热路径 in-process）

| 子层 | 内容 | 硬约束 |
|---|---|---|
| L1-A 意图执行 | 54 `capability_manifest`（唯一能力事实源，实测 94 条）→ 意图注册表 / 路由 / 10 执行器 / 案例沉淀 | 能力可见性由 **manifest 级 `visibility_default` + `visibility_internal` 黑名单** 控制，并做前后端双层拦截（非 per-cap `visibility`） |
| L1-B 交易确定性能能力 | 输入 9/10；宏观 40/43（只产约束）；协调 42；子系统 11/12/14/17/29；决策 50（NN 出口）/23（对照）；执行 13→16→22→51 | **禁止 import L2**；**禁止 MCP**；一标的一出口 |
| L1-C 确定性服务 | 15 监控 / 36 信号总线 / 26–28 策略 / 7 产物中台 / 8 飞书 | 复用型服务，不得反向依赖交易决策 |

**L1 不变式**：
- **I-L1-1**：交易热路径（判定/下单/止损）必须 in-process，永不 MCP。
- **I-L1-2**：13 风控 Fail-Closed **优先于**一切宏观约束与参数；L1 其他环节 FAIL-OPEN 不得覆盖风控失败。
- **I-L1-3**：L2 对 L1 **只读**；L2 不得经 L1 触发信号或下单。
- **I-L1-4**：同标的同时刻只允许一个执行出口（`execution_rights` 唯一裁决）。

### 3.3 L2 大模型驱动层 — token，生成与编排

| 子层 | 内容 | 说明 |
|---|---|---|
| L2 边界（56） | 定义 `L2Envelope 0.1` 与 `trace.route` 词表（`L1_DIRECT | L2_HANDOFF`）；`decide_cognition_route()` 只决定 **L2 内部子路由**（`retrieval_augmented | deep_reasoning`） | 已冻结出口契约；L1/L2 门控不在 56，在 34 |
| L2-K 内核 | 新 SACG：S 规划 / A OKR 验收 / C 执行驱动 / G 压缩沉淀 + Registry/Evolution/Budget | 编排机制，不等于生成 |
| L2-E 执行编排 | 46 DSH：常驻 Router + Worker 角色池（≤10 工具/角色）+ Ticket/Mandate | Worker 默认只读，编排侧统一 settle |
| L2-G 生成式 | 34 训练 / 48 涌现 / 32 辩论 / 25 策略生成 | **不进入交易写路径** |
| L2-P 协议 | 52 LobeHub / 53 Cordis / 24 图压缩 | 对外协议与上下文压缩 |
| L2-A 应用 | 3.1 主前端 BFF / 6 交易中台 | 研究分析第一选择，但不是交易第一入口 |
| L2 横切 | 57 提示词宪法 + registry | `E_PROPHECY` 等门禁单点实现 |

**L2 不变式**：
- **I-L2-1**：`model="none"` ⇒ `tokens_used=0`（纯编排不产生 token）；`tokens_used` 与 `budget_remaining` 必须同源（同一 `BudgetSnapshot`）。
- **I-L2-2**：`ok=true` 不得带 `error_code`；`ok=false` 必须带 `error_code`（禁止用成功结构掩盖失败）。
- **I-L2-3**：L2 生成的任何交易结论只能作为"研究建议"，必须转入 L1 权威链才可能成交。
- **I-L2-4**：L2 的写工具（训练/认知写入）必须 Mandate + 预算 + trace + 45 门禁。

### 3.4 层间依赖（机器可判定）

```
composition ──► l2 ──► l1 ──► l0 ──► ports ──► core
     │             │       │
     └─────────────┴───────┴──────► shared（叶子，不得反向 import 任何层）
legacy ──✗──► packages（禁止反向依赖；仅 adapters 白名单可临时 import legacy）
```

门禁实现见 v0.1 §7（import-linter Layers 契约 + G-SYSPATH / G-DB / G-HOTPATH 三条棘轮），本文不重复。

---

## 4. 三能力链（资产视角）

> 铁律：**链是装配，不是目录**。三链的全部"实体"都在 §3 的层里；`composition/` 只做接线、契约注入和运行时开关。

### 4.1 交易框架链（49 契约 · 双决策出口）

```
[输入/L0] 18→19→20→21→38 ｜ 39 语义 ｜ 9 基本面
[宏观/L1] 40 周期NN → 43 战略承接           （只产弹性约束，不出信号）
[协调/L1] 42 插件总线                        （汇聚/归一化/参数治理，不做判断）
[子系统/L1] 10/11/12/14/17/29               （传感器 + 候选信号源）
[决策/L1] 50 NN 主矛盾（NN 出口） ｜ 23 自进化（独立对照，不串行）
[执行/L1] 13 风控(Fail-Closed) → 16 调控/离场 → 22 执行引擎 → 51 OKX / 11 执行器
[反馈/L0] 成交/PnL/chain_event → 48 归因 → 训练建议 → 40/50 各自门禁
```

契约与权限（不重定义，只引用）：`FinalDecisionSignal`、`MacroElasticConstraint`、`execution_rights`、`live_symbols` 均以 49/22/47 为准。

**链级不变式**：
- 42 是唯一汇聚节点，绕过 42 直连 50 视为违约；
- 40/43 只产约束；50 不训练自身；23 与 50 不互相 import；
- 23 域实盘走 11 raw 通道（`tag=evo23`），13 只做只读影子校验（`shadow_only=true/executed=false`），不得阻断。

### 4.2 模型训练链（34 执行 · 48 度量 · 门禁决定上线）

```
34 训练执行（主动采集 + 被动辅导）
48 涌现：D1 交易 / D2 架构 / D3 意图 → 实验设计 / 判据 / 度量 / candidate 裁决
45 与独立人工复核 → 发布依据
Registry → 已批准版本 + 证据引用 + 回滚信息
```

**核心原则**：**生成者不自证，评价者不直接上线，发布必须可追溯。**
训练产物**不带自动上线权限**；采纳权在 40/50 各自的训练门禁，且需审批、版本、回滚三件套。

### 4.3 产品能力链（六个界面 · 一套底座）

```
3.1 主前端（SACG 意图路由）
 ├─ 52 LobeHub（模型路由 + MCP + PlanCard）
 ├─ 6 交易中台（A0–A9 研究流水线，研究域）
 ├─ 7 产物中台（产物索引/进度）
 ├─ 8 飞书（人机协作）
 └─ 53 Cordis（插件生态：先消费→再封装→后治理）
底座：46 DSH（执行协议） + 47 MCP（能力面，配额 L0:60/L1:30/L2:30）
```

**链级不变式**：六个界面共享同一套意图路由、权限、trace、计费；**不得各自建路由**；6 是研究入口，不是交易入口。

### 4.4 链能力包（`capability_packages.yaml`）

每条链/子链必须有一份机器可读描述（[三链 SPEC §8.1](./SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md)）：

```yaml
chain_id: trading.nn        # 或 emergence.d1 / execution.general
version: v1
status: draft|candidate|verified|approved|published|retired|rolled_back
entry: 50.FinalDecisionSignal
nodes: [{id, version}]
contracts: {inputs, outputs, feedback}
authority: {decision, execution, publish}   # 具名到域，不具名到人
gates: [G-BCL-1, G-BCL-4, G-BCL-5]
observability: {trace_id: required, evidence}
slo: ...
exposure: {internal: in-process|ipc, mcp: readonly-observe|control|not-exposed}
rollback: ...
```

承载：`1-ARCHITECTURE/registry/capability_packages.yaml`（方案 B：编排层独立登记，47 校验器做 V8 交叉引用）。**禁止**写入 47 `mcp_capabilities.yaml`（会把"MCP 暴露清单"与"业务链编排"混为一谈）。

---

## 5. 三业务闭环（运行视角）

### 5.1 交易链闭环（在线快环 + 离线慢环 + 观测环）

```
在线（同步、in-process、毫秒~秒）
  40 → 43 → 42 (+子系统) → 50 FinalDecisionSignal
    → execution_rights 单出口裁决 → 13 风控(Fail-Closed) → 16 定容/离场
    → 22 / 11 已授权出口 → 交易所（OKX / Hyperliquid）
离线（异步、不阻塞交易）
  成交/拒单/委托/PnL/约束/版本 → TrainingEvent → L0
    → 48 归因/实验 → 训练建议 → 40/50 门禁（采纳 or 拒绝）→ 版本化发布/回滚
观测（准实时）
  chain_event（trace_id + decision_id + order_id + fill_id）→ 45 统计检验 → verdict
```

**状态机（D1 交易实体）**：
`decision_created → risk_approved | risk_rejected → order_submitted → order_acked | order_rejected → fill_partial | fill_full → pnl_settled → training_event_emitted`

每个转移都必须落一条 `chain_event`；`join_coverage ≥ 0.95`、可回放 `n ≥ 100`（G-BCL-1）。

**失败语义**：

| 场景 | 行为 | 是否阻塞 | 证据 |
|---|---|---|---|
| 13 风控数据不足/校验失败 | Fail-Closed 拒绝 | 是 | `chain_event(risk_rejected)` |
| `execution_rights` 冲突 | 禁止执行，保留冲突证据 | 是 | 冲突快照 |
| 50 未获 live 授权 | 仅 shadow/paper | 是（不下单） | `mode=paper` |
| kill-switch 打开 | 全部新开仓拒绝 | 是 | 熔断事件 |
| 交易所超时 | 状态置 `unknown`，**不重试下单**，走对账 | 是 | 对账记录 |

### 5.2 涌现链（D1/D2/D3，三条维度不得混用真值）

| 维度 | 真值 | 统计单元 | 输出 | 禁止 |
|---|---|---|---|---|
| D1 交易涌现 | 决策/拒单/成交/PnL | 交易决策、实验窗口 | 模型/参数/策略候选 | 用 shadow 结果宣称 live 有效 |
| D2 架构涌现 | AST/import/门禁/需求解决/人工盲评 | 模块、工程缺口 | 架构修复、代码候选 | 用 AI 盲评替代人工终审 |
| D3 意图涌现 | 用户接受/修改/拒绝/后续行为 | 会话、任务 | 意图先验、SKILL 候选 | 把 task_type 当真实意图 |

**生命周期**：`observed → candidate → verified → approved → published → retired|rolled_back`，另可进 `falsified|inconclusive|insufficient_data`。
**禁止**用调参或换口径隐藏失败结论；被 falsified 的结论不得在后续版本删除。

### 5.3 执行链（通用任务从入口到沉淀）

```
请求 → L1 意图 → L0 fetch/recall → 命中则 L1 直答（0 token）
                                 └ 未命中 → L2：S 规划 → A OKR → C 驱动（DSH） → G 沉淀
五阶段 trace 台账：created → route → execute → accept → settle
```

**硬约束**（来自认知库硬约束 VM-1794577953694-bceb4e85）：
`trace_id` 由入口统一生成一次（`generateTraceId('FE')`），L1/L2 原样透传；**禁止**用 `task_id` 冒充 `trace_id`，**禁止** L2 侧重新生成，**禁止**第二套格式；同任务只允许一个 trace（G-BCL-3）。

### 5.4 链间耦合只允许三种

| 耦合 | 形态 | 例子 | 禁止 |
|---|---|---|---|
| 同步只读调用 | in-process / IPC | L2 经端口读 L1 状态 | L2 写 L1、L2 触发下单 |
| 异步事件 | `chain_event` + `dedupKey` | 成交 → TrainingEvent | 事件直接改生产权重 |
| 版本化发布 | Registry + 门禁 + 回滚 | 40/50 新版本上线 | 实验产物自动上线 |

---

## 6. 信息与数据平面

### 6.1 数据分层（L0 数据面）

```
raw（原始抓取，18 采集）
 → silver（清洗标准化，20）
 → gold（业务化口径，19 DAL 提供）
 → feature（21 FeatureHub 9 大模块）
 → evidence（证据包：input_snapshot + capability_versions + payload_hash）
 → insight（结论/报告，含 method_id、样本量、降级原因、时间戳、血缘）
```

**规则**：
- 每层单向流动，禁止跨层回写（feature 不得写 raw）；
- 每个 gold 表必须有唯一属主域与唯一写入口；
- 一切对外结论必须能回溯到 `evidence`（合规要求：附 method_id、样本量、降级原因、时间戳、血缘）。

### 6.2 认知与知识面

- `4-MEMORY`：C1 知识供给 / C2 案例 / C3 匹配度 / C4 预测误差；三形态（指针/联想/零记忆）与分级 TTL 只引用 `CLAUDE.md` 与 `SPEC-ResidualMemory-Admission.md`，本文不重定义。
- `2-KNOWLEDGE`、`33 REA`、`41 索引`、`45 评测` 是 L0 的"检索与检验"能力，按需参与，不是所有请求的强制跳点。

### 6.3 事件与证据面（跨链信封）

最小字段（[三链 SPEC §7.2](./SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md)）：

```
schema_version, event_id, event_type, occurred_at, source_module,
trace_id, task_id/session_id, decision_id, order_id/fill_id,
requirement_id/gap_id, input_snapshot_version, capability_versions,
provenance, evidence_ref, payload_hash
```

去重规则（已裁决，不得两套）：

```
business_key = source_module + ":" + event_type + ":" + <业务主键>
event_id     = sha256(business_key)
dedupKey     = event_id
occurred_at 不参与 event_id 计算（否则补录会产生新 ID）
```

`event_type ↔ SignalType` 映射表由 **36 域**维护，跨链信封不重复定义枚举、不重复定义 `severity/dispatch_channel`。

### 6.4 数据一致性与保留（提议，待评审）

| 项 | 提议 |
|---|---|
| 单写者 | 每个业务实体一个写入主体；跨主体只发事件不改表 |
| 跨端同步 | 本地开发 → GitHub → 云端（禁止 rsync 代码）；DB 只读副本镜像 |
| 热/温/冷 | 在线表 ≤90 天热存；证据包按实验周期温存；审计与 PnL 冷存不删 |
| 迟到事件 | 默认 24h 乱序窗口，超窗进 `late` 队列并计数，禁止静默丢弃 |
| 证据不可删 | 回滚只新增版本，不删除失败证据（G-BCL-5） |

---

## 7. 控制流与执行链（最关键的工程部分）

### 7.1 请求控制流（带判据）

```
入口（3.1 / API / CLI / 8 飞书 / 外部 Agent）
  → 统一生成 trace_id + idempotency_key
  → 门控（34/core/route_confidence.py，θ=0.65）：读 L0 cognition_signal（C3 匹配度 + C4 预测误差）
       route_confidence ≥ θ  → L1_DIRECT
       否则                  → L2_HANDOFF（携带 l1_intent_hint）
  ├─ L1_DIRECT
  │    l1/capability.resolve(capability_id)  # 可见性：visibility_default + visibility_internal 黑名单
  │    → 意图执行器 / 服务执行器
  │    → l0.fetch_context(scope) → l0-v1
  │    → 返回；异步 settle
  └─ L2_HANDOFF
       34 attach_cognition_route → 56 decide_cognition_route()
            → cognition_signal.l2_route ∈ {retrieval_augmented, deep_reasoning}
       S：recall + REA + 调研 → Spec/Plan
       A：OKR 节点 + 每节点验收标准
       C：DSH Worker / GraphExecutor（节点只读 L1/L0）
       G：图压缩 + settle 四分流（案例/认知/流程/文档）
       → L2Envelope 0.1{ok,result,meta,trace{route,S,A,C,G},quality}
```

θ 取值见 C-01 / D-04，**全系统只允许一个值**（代码实测 `route_confidence.py:44` 与 `l2_route.py:22` 均为 0.65）。

### 7.2 交易在线控制流（逐节点契约）

| # | 节点 | 输入 | 输出 | 失败语义 |
|---|---|---|---|---|
| 1 | 40 周期NN | 19/21 特征 | `cycle_state/strategy_mapping` | 缺失 → 降级为"无周期约束"，记 degraded |
| 2 | 43 战略承接 | 40 输出 + 宏观 | `MacroElasticConstraint`（四档） | 缺失 → 不放松风控，记 degraded |
| 3 | 42 协调 | 43 约束 + 子系统候选 | 归一化信号 + 参数 | 冲突 → 拒绝该轮，不猜 |
| 4 | 子系统 | 42 参数 | 候选信号（带 provenance） | 单子系统失败 → 跳过并计数 |
| 5 | 50 决策 | 42 汇聚结果 | `FinalDecisionSignal` | 无信号 → 不交易 |
| 6 | 执行权裁决 | decision + 标的 | 唯一出口 | 冲突 → 禁止执行 |
| 7 | 13 风控 | decision + 账户/持仓 | 放行/拒绝 | **Fail-Closed** |
| 8 | 16 定容/离场 | 风控结果 | 数量/离场计划 | 失败 → 不下单 |
| 9 | 22 引擎 | 定容结果 | 委托 | 超时 → `unknown` + 对账，不重试下单 |
| 10 | 51/11 出口 | 委托 | 成交回报 | 失败 → 回滚状态机 |

### 7.3 live 四闸与单出口

```
可下单 ⇔ 22 live_symbols.json 命中标的
        ∧ 47 execution_rights 显式授权（70 个 live:50-bypass / 23 独占 BTC·ETH·SOL）
        ∧ Mandate 有效（额度·期限）
        ∧ kill-switch 关闭
        ∧ 该标的当前无持仓冲突（先到先得、已有持仓即拒）
```

任一不满足 → 拒绝执行并留证。**实盘链路永不出现在 MCP 暴露面**。

### 7.4 降级矩阵（在线）

| 场景 | 行为 | 阻塞 | 记录 |
|---|---|---|---|
| L0 recall/settle 失败 | FAIL-OPEN，继续响应 | 否 | `degraded=true` + reason |
| L1 路由失败 | 转 L2，携带意图先验 | 否 | route reason |
| DSH Worker 失败 | 编排侧记失败，Worker 不得自证 | 是（该节点） | node failed |
| 13 风控失败 | Fail-Closed | 是 | risk_rejected |
| 训练/涌现失败 | 不影响在线交易 | 否 | offline failure |
| MCP 外部失败 | 壳返回标准错误，不绕内部链重试写 | — | error_code |

### 7.5 并发与幂等

- **同一标的串行化**：以标的主键加锁，避免双开；
- **订单幂等**：`idempotency_key = hash(decision_id + symbol + side + qty + client_oid)`；
- **事件幂等**：`dedupKey` 唯一索引，重复写入计数必须为 0（G-BCL-1/2）；
- **任务幂等**：同 `task_id` 只允许一个 `trace_id`。

---

## 8. 契约面（四类契约 + 三份配置事实）

### 8.1 契约总表

| 契约 | 版本 | 冻结位置 | 变更方式 |
|---|---|---|---|
| `l0-v1` 信封 | l0-v1 | `dreambuddy_l0/envelope.py` | 新增字段需 ADR + 版本升次 |
| `L2Envelope` | 0.1 | `56-L2架构能力聚合层/runtime/l2_envelope.py` | ADR-03 升次版本，禁止各壳私加 |
| `capability_manifest` | 现行 | `54-L1架构能力聚合层/capability_manifest.yaml` | 新增能力必须过 `manifest.validate()` |
| `chain_event` 跨链信封 | v1（提议） | [三链 SPEC §7.2](./SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md) | 新增字段须登记，不私冻枚举 |
| 交易契约 | v0.14.2（SPEC）/ v0.15（manifest `spec_version`） | `49-交易框架协议/contracts`：**6 份全部冻结**（含 v1.2）；C-09 已关闭 | 49 owner + freeze/validate 脚本（默认版本已修正） |
| `execution_rights` | v0.9 | `47-MCP管理系统/registry/execution_rights.json` | 47 owner 审批 |
| `live_symbols` | v5 | `22-执行引擎中心/config/live_symbols.json` | 22 owner，须评审 |

### 8.2 版本策略

- 信封版本 ≠ 领域 payload 版本，**禁止复用版本号**；
- 向后兼容优先：只加字段不删字段；破坏性改动升主版本并双写过渡；
- 同一 `chain_id` 历史版本不覆盖，只能新增 `version` 并把上一版标 `retired`。

### 8.3 错误码（以代码为准）

`l0-v1` 九值：`not_found / unavailable / conflict / invalid / timeout / degraded / unknown_scope / fetch_error / all_sources_unavailable`。
禁止自由文本 `reason` 直出（`reason` 只放 `meta`）。L2 失败统一 `ok=false + error_code`。

### 8.4 契约测试

- Schema 校验（正向 + 负向用例）；
- Golden 用例（固定输入 → 固定输出，含 degraded 分支）；
- 回放测试（用 `input_snapshot_version` 复现历史决策）；
- 门禁脚本：`bcl_gate_check.py`（G-BCL-0..5）、`validate_mcp_registry.py`（V1..V8）。

---

## 9. 工程级要求

### 9.1 包骨架与依赖门禁

直接采用 v0.1 的 `packages/dreambuddy/{core,ports,l0,l1,l2,composition,shared,legacy}` 与 import-linter 契约，本文不重复。**新增一条**：`composition/` 是唯一允许"跨层组合"的包，且它只能被入口（`__main__` / HTTP app / MCP 壳）引用，不得被任何层反向 import。

### 9.2 可观测性（三张台账 + 一套指标）

| 台账 | 内容 | 归属 |
|---|---|---|
| 请求执行台账 | created/route/execute/accept/settle 五阶段 | 执行链（G-BCL-3） |
| 交易证据台账 | decision→order→fill→pnl→training_event | 交易链（G-BCL-1） |
| 训练采纳台账 | 建议→门禁→采纳/拒绝→版本 | 涌现链（G-BCL-2） |

指标（每节点）：时延 P50/P95、失败率、降级率、门禁通过率、token 消耗、预算余量、队列积压。
告警分级：P0（实盘链路断/风控失效/kill-switch 异常）、P1（门禁 FAIL/证据缺口）、P2（降级率上升）。

### 9.3 部署拓扑

```
本地（开发 + 评审 + 只读副本）
   ⇄ GitHub（唯一代码中转，CI 校验门禁）
        ⇄ 云端 43.160.201.117（唯一生产写入口，systemd 常驻）
              ├─ 在线服务（L1/L2/HTTP）
              ├─ 调度（训练/涌现，离线）
              └─ DB（属主 luke，写前 backup 到 19/data/backups/）
```

硬约束：**禁止本地 rsync/scp 直传代码到云端**；rsync 仅用于数据只读镜像。

### 9.4 测试策略

| 层 | 必测 |
|---|---|
| 契约 | schema / golden / 负向 / 回放 |
| L1 | 每节点单测 + 交易链回放（历史 K 线 → 决策序列） |
| L2 | SACG 四阶段状态机 + 预算同源 + 降级 |
| 端到端 | S1/S2/S3 三场景（§10） |
| 韧性 | kill-switch 演练、交易所超时对账、Worker 崩溃 |

### 9.5 安全与合规

- 最小权限：L1 热路径永不 MCP、实盘永不 MCP、L2 对 L1 只读；
- 事实与生成隔离：外部输入先清洗与权限校验，再进生成层；
- 输出合规：只输出事实与计算，附 `method_id/样本量/降级原因/时间戳/血缘`，不承诺收益；
- 密钥与凭据不入库不入日志；审计留存不可删。

### 9.6 发布与回滚

能力包版本化 → 门禁 → Registry 发布 → 消费；回滚回上一批准版本，**保留失败证据**；90 天内至少一次回滚演练（G-BCL-5）。

---

## 10. 端到端走查（三个场景）

### S1 — L1 直答（0 token）

1. 入口生成 `trace_id`；2. 34 门控 `route_confidence ≥ θ` → `L1_DIRECT`（L2_HANDOFF 时由 56 再决定 `l2_route`）；3. manifest 解析能力；4. 执行器读 L0（`l0-v1`）；5. 返回；6. settle 异步写回；7. 台账记 `route=L1_DIRECT, tokens=0`。
**验收**：`tokens_used=0`、`error_code=""`、settle 不阻塞响应。

### S2 — L2 研究报告（SACG + DSH）

1. 路由 `< θ` → `L2_HANDOFF`；2. S：recall + REA 产出 Spec/Plan；3. A：OKR 节点与验收；4. C：DSH Worker 只读 L1/L0 执行节点；5. G：压缩 + settle 四分流；6. `L2Envelope` 返回，`quality.evidence=partial|full`、`caveat` 必填。
**验收**：S/A/C/G 四阶段状态齐全、`tokens_used` 与 `budget_remaining` 同源、`trace.nodes` 非空、同任务单一 trace。

### S3 — 一笔实盘（全链路）

1. 40/43 产约束（degraded 可接受）；2. 42 汇聚 + 子系统候选；3. 50 出 `FinalDecisionSignal`；4. `execution_rights` 单出口裁决；5. 13 风控放行；6. 16 定容；7. 22 下单（四闸全过）；8. 成交回报 → order/fill 事件；9. PnL → TrainingEvent；10. 48 归因 → 训练建议 → 门禁；11. 版本化发布/回滚。
**验收**：`decision_id → order_id → fill_id → pnl → training_event_id` 全链可 join；`execution_rights` 冲突数 0；回放抽样成功；kill-switch 演练可即时停机。

---

## 11. 路线：最小骨架 → 埋点 → 最小闭环 → 横向扩展（2026-11-27 用户确认）

### 11.0 已确认的三项边界

| 项 | 结论 | 影响 |
|---|---|---|
| 首个最小闭环 | **执行链 L1 直答**（entry → 56 路由 → 54 manifest → L0 → settle） | 零 token、零市场依赖，最快证明三件套成立；交易链推迟到 S2 只读 shadow |
| 埋点粒度 | **三台账 + 节点事件**（不建大盘） | 埋点在 S0 交付，作为门禁数据源 |
| 骨架边界 | **契约 + 装配 + 门禁三件套**（不先建全目录树） | 层内目录随切片生长，避免空壳返工 |

### 11.1 骨架三件套（S0 的准确范围）

| 件 | 最小内容 | 明确不包含 | 验收（机器可判定） |
|---|---|---|---|
| 契约面 | 4 份契约：`l0-v1` / `L2Envelope 0.1` / `capability_manifest` / `chain_event` + JSON Schema | 不写业务字段、不定领域枚举 | schema 正向 + 负向用例全部通过 |
| 装配面 | 1 个 `composition` 入口 + manifest 中 **1 条真实能力** + 路由分叉 | 不做三链完整装配 | 伪造请求能被正确路由到该能力 |
| 门禁面 | 1 个 `gate_check.py`，输出 `{gate_id, verdict, value, threshold, evidence_ref, checked_at}` | 不做全部门禁 | 故意造一条违规，必须判 `FAIL` |

> 判据的核心是"**能 FAIL**"。一个永远 PASS 的门禁等于没有门禁。

### 11.2 四段路线

| 阶段 | 交付 | 出口判据 | 禁止 | 对应原 D 阶段 |
|---|---|---|---|---|
| **S0 骨架 + 埋点** | 三件套 + trace 五阶段 + 节点事件 + 1 组 golden + 3 条 P0 告警定义 | 伪造请求：五阶段台账齐全；事件含 `layer/version/status/latency/degraded/error_code`；gate 能 FAIL；golden 哈希可复算 | 不接任何真实业务域 | D0–D2 |
| **S1 单垂直切片** | 执行链 L1 直答真实跑通（entry → 56 → 54 → L0 → settle） | 真实请求 `tokens_used=0`；settle 异步不阻塞；台账可按 `trace_id` join；降级必带 `reason`；P50/P95 有记录 | 不做 L2、不做交易 | D3（单切片） |
| **S2 最小闭环迁移** | 交易链**只读 shadow**：40→43→42→50→13 影子判定，不接单 | shadow 与 legacy 一致率 ≥ 阈值（按域定义）；13 只写审计 `shadow_only=true/executed=false`；一键回退演练成功 | 不开 live、不接 22、不改 13 行为 | D4–D5 |
| **S3 横向扩展** | 按域迁移，一次一个；manifest 逐条增补 | 每域 DoD 四项全过；manifest 新增条目通过 `validate()`；新增 `sys.path` = 0；gate 全绿 | 不批量搬、不改契约版本 | D6 |

### 11.3 每域迁移 DoD（四项，缺一不算迁移完成）

1. **台账可见**：该域事件能在三台账中按 `trace_id` 查到；
2. **shadow 一致率**：与 legacy 输出一致率达到该域阈值（阈值随域定义，不设全局默认）；
3. **gate PASS**：相关门禁全部 `PASS`（`not_evaluated` 不得当 PASS）；
4. **回退演练**：一键回退成功，且失败证据保留。

> 反模式：**先接模块、后补埋点** → 永远无法证明"迁移没有改变行为"。

### 11.4 埋点最小包（S0 交付，先于任何迁移）

| 类别 | 最小内容 | 被谁消费 |
|---|---|---|
| 请求执行台账 | created / route / execute / accept / settle 五阶段 | G-BCL-3、S1 判据 |
| 交易证据台账 | decision → order → fill → pnl → training_event | G-BCL-1、S2 判据 |
| 训练采纳台账 | 建议 → 门禁 → 采纳/拒绝 → 版本 | G-BCL-2、S3 判据 |
| 节点事件 | `node_id / layer / version / status / latency / degraded / error_code` | 所有 gate 的 evidence_ref |
| 四类指标 | 路由分布、L1 命中率、降级率、settle 时延 | 告警与 SLO |
| 三条 P0 告警 | 热路径断、风控失效、kill-switch 异常 | 运维，先只这三条 |
| golden 1 组 | 固定输入 → 固定输出哈希 | 回归与回放 |

**纪律**：每条埋点必须被一个 gate 或一个 DoD 消费；**没有消费者的埋点不埋**，否则三个月后就是一堆没人看的表。

### 11.5 横向扩展准入（单位是 capability，不是 module）

```
新增一个能力 = manifest 1 条 + adapter 1 个 + golden 1 组 + 台账 1 类事件
```

扩展时**不触碰**：层边界、契约版本、门禁逻辑。
**禁止**：新能力直连 DB、绕过 manifest、L1 import L2、新能力自建路由。
这样"横向可扩展"才有边界——否则扩展三次就会出现第二套事实源。

### 11.6 No-Go

- S0 的 gate 无法判 FAIL → 停；
- S1 真实请求无法留全五阶段台账 → 停；
- S2 的 shadow 一致率未定义或无法计算 → 不进入 S3；
- 任一阶段出现"用 `not_evaluated` 当 PASS" → 立即回退。

---

## 12. 风险与未决项

| ID | 风险 | 影响 | 对策 |
|---|---|---|---|
| R-01 | 五处包搬迁导致 import 断裂 | 高 | 先薄壳 re-export + 全量冒烟；一次只搬一个 |
| R-02 | 层内仍可 sys.path 穿透 | 高 | G-SYSPATH + Layers 双门禁 |
| R-03 | 能力表出现第二份事实源 | 高 | 只认 `capability_manifest.yaml` |
| R-04 | 阈值/标的数三处口径 | 高 | D-04/D-06 裁定后全仓单值化 |
| R-05 | 双轨编排（SACG vs 旧 planner）长期并存 | 中 | 以 SACG 为目标态，旧轨 FAIL-OPEN 回退并记降级 |
| R-06 | PPT 营销口径被误当实现依据 | 中 | 文首声明 + 映射为唯一模块口径 |
| R-07 | 11 域 L0–L6 与全局层同名 | 中 | 强制命名空间前缀（D-07） |
| R-08 | 事件/证据面缺失导致"假闭环" | 高 | 门禁只认 join 覆盖率与回放成功率 |

---

## 13. 决策点（索引）

> 决策全文已迁至 [DECISIONS.md](./DECISIONS.md)（11 已确认 / 18 待确认）。本节只保留引用，避免双份漂移。

- **已确认**：D-09 / D-10 / D-11 / D-12 / D-13 / D-21 / D-22 / D-26 / D-27 / D-28 / D-29
- **待确认**：D-01..D-08、D-14..D-20、D-23..D-25

规则：任何新增或变更决策只改 `DECISIONS.md`；设计文档不复制结论，只引用 ID。

---

## 14. 语言与运行时边界（2026-11-27 调研结论，待决策）

> 依据：[RESEARCH-20261127-AI-NATIVE-ARCH-AND-RUST.md](./RESEARCH-20261127-AI-NATIVE-ARCH-AND-RUST.md)

### 14.1 结论

**不做整体 Rust 化，做"Python 大脑 + Rust 肌肉 + 语言无关契约"。** 2026 年大厂案例（Bun / GitHub Copilot / Cloudflare / Discord / Android）证明 Rust 的收益集中在内存安全、尾延迟、嵌入分发；同时反例（Bun 19 个回归、GitHub "回归全部能编译"、Ubuntu 审计）证明 **Rust 不修逻辑错误**，收益上限取决于验收体系。

**已确认落地口径（D-12/D-13）**：S0/S1 纯 Python，只做语言无关契约；S2 只引入**一个** Rust sidecar（事件台账写入 或 指标计算，二选一），验证"可单独 kill + 一键回退"；不通过即退回纯 Python，契约不改。

### 14.2 分层建议

| 位置 | 语言 | 理由 |
|---|---|---|
| L0 数据面（采集归一化/清洗/特征/指标/回测/事件台账） | **Rust 强候选** | CPU/IO 密集、长期常驻、需单二进制部署 |
| L1-B 交易边界（行情归一化/下单网关/风控前置） | 可 Rust | 尾延迟收益最大；模型推理仍留 Python |
| L1-A/C、L2 全部 | **Python** | LLM 与统计生态、迭代速度是核心竞争力 |
| 47 MCP 网关 | Rust 候选（排后） | 并发连接多，但当前规模不紧迫 |

### 14.3 先决条件：契约必须语言无关

1. schema 不依赖 Python 类型（JSON Schema / Protobuf），禁止把 `dataclass` 当跨进程契约；
2. 列式数据走 **Arrow IPC**，不用 pickle 传参；
3. 进程内才用 **PyO3**，只允许值语义，禁止跨语言共享可变引用；
4. 同一能力双实现时**共享同一组 golden**，否则 shadow 无意义。

### 14.4 迁移纪律（借用 GitHub 实证）

- 逐能力/逐 PR 迁移，不做大爆炸重写；
- **oracle（golden/断言）不得由 AI 编辑**；
- **先翻译、后重构**：第一版保持行为等价；
- 新增门禁 **G-LANG**：跨语言契约出现 Python 专有类型 → 阻断；新增 `unsafe` → 登记评审。

### 14.5 四条硬规则（防止"夹杂变乱"）

| 规则 | 内容 | 违反后果 |
|---|---|---|
| R1 单向 | 同一进程只允许 Python → Rust；Rust 侧禁止反向回调 Python | 依赖成环、调试栈跨两套运行时 |
| R2 无共享 | 跨语言只传值（Arrow IPC / JSON），禁止共享可变内存、全局句柄、pickle 对象 | 所有权不清、崩溃点不可定位 |
| R3 单一主实现 | 每个能力只有一个主实现；另一侧只能是薄适配器；双实现仅限 shadow 期且必须限期清理 | 两套行为/两套 bug/两套配置 |
| R4 可单独杀死 | Rust 组件必须能单独 kill、单独回退到 Python；做不到就不许引入 | 一个组件故障拖垮整条链 |

> 判断标准一句话：**这个 Rust 组件能不能被单独拔掉而不影响其他部分**。能，就不乱；不能，就别加。

### 14.6 AI 侧 Rust 趋势的三条落地结论（补充调研）

> 依据：[RESEARCH-20261127-RUST-AI-ARCH-TRENDS.md](./RESEARCH-20261127-RUST-AI-ARCH-TRENDS.md)

1. **边界不变**：2026 年 Rust 已在推理与 Agent 层生产可用，但训练仍在 Python。我们的"Python 大脑 + Rust 肌肉"结论不需要改。
2. **不自研检索与格式**：向量检索用 Qdrant（服务端）或 Chroma（嵌入式）评估；列式格式 S0 只锁 Arrow IPC，Lance/Vortex 进 S3 评估。自研索引/列存 ROI 极低。
3. **协议与沙箱是新边界**：47 网关可评估官方 `rmcp`；53 插件优先 WASM Component 沙箱（deny-by-default），不再进程内 import。注意沙箱自身也有 CVE（Wasmtime 2026），需最小权限 + 及时升级。

### 14.7 Rust 组件选型与接入点（细化）

> 原则：**只经 Port 接入，调用方不感知语言**；每个组件必须满足 §14.5 四条硬规则与 §14.7.G 的统一规范。
> 现状锚点：`dreambuddy_l0/ports/event.py::EventPort`（现有实现 `adapters/jsonl.py::JsonlEvent`）、`dreambuddy_l0/ports/search.py::SearchPort`、`42-神经网络交易协调层/chain_events.py::emit_stage`（`chain_event.v1`）。

#### A. 选型总表

| # | 候选 | 形态 | 接入点（现有/提案） | 线上接口 | 阶段 | 结论 |
|---|---|---|---|---|---|---|
| R1 | 事件台账 writer | sidecar | `dreambuddy_l0/ports/event.py::EventPort`（新增 Rust adapter；生产方 `42/chain_events.py`） | stdio/gRPC + JSON 行 | **S2** | **入选（首选试点）** |
| R2 | 指标计算 | 库或 sidecar | 提案 `l0/ports/compute.py::ComputePort`（L1 输入/特征侧调用） | Arrow IPC | **S2** | **备选（与 R1 二选一）** |
| R3 | MCP 网关 `rmcp` | sidecar | `47-MCP管理系统` 网关壳；**禁止进入 L1 热路径** | MCP stdio/HTTP | S3 | 观察（S2 第三候选） |
| R4 | 向量检索 Qdrant | 服务端 | `dreambuddy_l0/ports/search.py::SearchPort`（现有 `search/backends.py` 多后端） | HTTP/gRPC | S3 | **入选（不自研）** |
| R5 | 嵌入式向量库 Chroma | 嵌入式 | 同上 `SearchPort` | 进程内/HTTP | S3 | 备选（与 R4 二选一） |
| R6 | 列式契约 Arrow IPC | 契约 | 所有跨语言边界 | 文件/流 | **S0** | **入选（现在锁）** |
| R7 | Lance / Vortex | 存储格式 | 19 DAL 冷存 / 特征快照 | 文件 | S3 | 观察 |
| R8 | WASM 沙箱 Wasmtime | 运行时 | `59-通用组件管理/kernel` 或 components loader（53 插件） | WASM Component + WASI | S3 | 观察（评估） |
| R9 | 小型模型推理 Candle/ort | 库 | L1 模型 adapter（FinBERT 类） | 进程内/FFI | S3 | 观察（仅当延迟/部署面成瓶颈） |
| R10 | Burn / CubeCL | 训练/推理 | 不接入 | — | — | **不选**（训练留 Python） |
| R11 | TensorZero | 网关 | 不接入 | — | — | **不选**（项目风险 + 与 47 职责重叠） |
| R12 | Rig / Goose / ADK-Rust | Agent 框架 | 不接入（只借鉴设计） | — | — | **不选**（DSH 已是编排层） |

#### B. 接入点 R1：事件台账（S2 首选）

```
42/43 emit_stage ──► EventPort.publish(event_type,payload,trace_id)
                         │  DREAMBUDDY_EVENT_SINK=python|rust|shadow
                         ├─ python → adapters/jsonl.py::JsonlEvent（现状，保底）
                         ├─ rust   → RustEventSidecar（stdio/gRPC，单向）
                         └─ shadow → 双写 + 按 event_id/payload_hash 比对
```

| 项 | 规格 |
|---|---|
| 接口 | 保持 `EventPort.publish/consume` 签名不变；`publish` 只入有界缓冲（默认 10k），后台批量 flush |
| 线上格式 | 每行一个 `chain_event.v1` JSON；不复用 Python 对象、不传 pickle |
| 幂等 | `event_id = sha256(source_module:event_type:business_key)`；重复写入必须返回 duplicate 计数 |
| 失败 | sidecar 不可用/缓冲满 → `publish=False`，调用方按现有 FAIL-OPEN 落 JSONL；主链不受影响 |
| 观测 | 同一 `trace_id`；节点事件字段 `layer=SYS.L0 / version / status / latency / degraded / error_code` |
| 回退 | 环境变量切回 `python`；JSONL 与 Rust 台账双向可读，不做破坏性格式变更 |
| DoD | kill -9 零丢失（按 fsync 策略验证）；重复率 0；P99 append < 5ms；golden 1k 事件 parity 100% |
| 非目标 | 不做查询分析、不做 schema 演进、不做跨域 join（只 append + replay） |

#### C. 接入点 R2：指标计算（S2 备选）

- **端口提案**：`ComputePort.compute(spec_id, spec_version, table) -> table`，入参与出参均为 Arrow Table；调用方只依赖 Port。
- **确定性**：同输入必须同输出哈希；浮点固定归约顺序，容差 `1e-9`；达不到就改定点/整数实现，不允许"差不多"。
- **失败**：异常或超时 → 回退 Python 实现，结果标 `source=python`，并记 `degraded`。
- **DoD**：100 组 golden parity；吞吐 ≥ Python 版 1.5×；内存有上界；指标 spec 版本冻结后才可对比。
- **风险**：浮点差异与指标定义漂移是主要失败源，先冻 spec 再写代码。

#### D. 接入点 R4/R5：检索与向量（S3）

- 只实现 `SearchPort` 的新 adapter（`QdrantSearchAdapter` / `ChromaSearchAdapter`），调用方零改动。
- **选择规则**：单机/离线/嵌入式 → Chroma；云端多实例/需要复杂过滤与运维 → Qdrant。
- **迁移**：双索引并行，`top_k` 重合率 ≥ 95% 且 golden 查询通过后再切；切换开关可即时回退。
- **禁止**：自研 HNSW/量化/倒排；不把向量库当主数据源（主数据仍在 19 DAL）。

#### E. 接入点 R3：MCP 网关（S3）

- 位置只在 `47-MCP管理系统` 的网关壳；L1 热路径永不经过 MCP。
- `rmcp` 目前缺身份透传、工具预算、结构化错误三件，需由我们的 Mandate/预算/九值 `error_code` 补齐后再考虑上线。
- 写工具必须 Mandate + 预算 + trace，缺一不暴露。

#### F. 接入点 R8：插件沙箱（S3）

- 53 组件加载器改为 WASM Component：manifest 声明所需能力（文件/网络/时钟），宿主按 deny-by-default 注入 host functions。
- 限制：CPU/内存/墙钟上限、无隐式网络、只读挂载；Wasmtime 版本锁定并设补丁 SLA。
- 回退：同接口的进程内 Python 插件，标 `isolation=in-process`；高风险插件禁止回退到进程内。

#### G. 统一接入规范（13 条）

| 类别 | 规则 |
|---|---|
| 契约 | ① 只经 Port 接入，调用方不得 import Rust 实现；② 线上 schema 版本化，禁止 Python 专有类型；③ 列式数据一律 Arrow IPC |
| 进程 | ④ 默认独立 sidecar 二进制，非必要不用 PyO3；⑤ 只允许单向调用，Rust 不回调 Python；⑥ 禁止共享内存、全局句柄、pickle |
| 运行 | ⑦ 同一 `trace_id` 透传，节点事件字段统一；⑧ 内部错误必须映射到九值 `error_code`；⑨ 幂等键统一 `dedupKey`；⑩ 有界队列 + 背压，过载返回 `degraded`；⑪ SIGTERM 先 drain 再退出 |
| 治理 | ⑫ 单一主实现，双实现仅 shadow 期且 ≤1 个迭代清理；⑬ 版本锁定 + `cargo audit/deny` + 回退开关与演练证据 |

#### H. 门禁 G-RUST-1..6（机器可判定）

| ID | 检查 | FAIL 条件 |
|---|---|---|
| G-RUST-1 | 反向依赖扫描 | Rust 二进制/库引用 Python 符号或回调入口 |
| G-RUST-2 | 线上格式扫描 | 契约 schema 出现 Python 类型、pickle、共享内存句柄 |
| G-RUST-3 | 单主实现 | 同一能力存在两个未标记 shadow 的实现，或 shadow 超期 |
| G-RUST-4 | 杀死演练 | 停掉 Rust 组件后主链不可用，或回退开关无效 |
| G-RUST-5 | 一致性 | golden / shadow 未达该组件阈值，或用 `not_evaluated` 冒充 PASS |
| G-RUST-6 | 供应链 | `cargo audit/deny` 存在 high/critical，或版本未锁定 |

#### I. 落地顺序

1. **S2**：R1 事件台账 或 R2 指标计算（二选一）；先 shadow 后切换，切换前必须完成 G-RUST-4 演练。
2. **S3**：R4/R5 检索选型 → R3 MCP 网关 → R8 WASM 沙箱；每项独立开关、独立回退。
3. **不排期**：R9 推理、R10 训练、R11/R12 框架替换——除非出现可量化的瓶颈证据。

---

## 15. 代码核验基线（2026-11-27）

> 详细证据与复现命令见 [AUDIT-20261127-FOUR-MODULE-CODE-ALIGNMENT.md](./AUDIT-20261127-FOUR-MODULE-CODE-ALIGNMENT.md)。

| 模块 | 实测事实 | 校验结果 |
|---|---|---|
| 49 | SPEC `v0.14.2` / manifest `spec_version v0.15`；6 个 schema **全部冻结**（含 v1.2）；`contract-freeze-v2` | `freeze_contracts.py --check` → 6 OK；`validate_contracts.py` → 6 OK；`test_contracts.py` → 7 passed |
| 47 | 19 壳（L0 9 / L1 4 / L2 6）、96 active 工具、配额 60/30/30/120；execution_rights v0.9：73 标的 = 3 gateway + 70 bypass，默认 paper / reject_mcp | `validate_mcp_registry.py` → passed |
| 54 | 94 条能力；字段 `id/intent/mode/data_scope/executor/methods/min_n`；可见性为 manifest 级 default + internal 黑名单；消费方含 3.1 `CapabilityPicker` | `validate_algorithm_registry.py` → ok（16 包/20 方法） |
| 56 | `L2Envelope 0.1`；`trace.route` 2 值、`l2_route` 2 值；θ=0.65；SAGC 4 阶段 | `test_l2_route.py` → 10 passed |

**结论**：三层归属与"49 是契约层"成立；需修订的是"谁做门控/子路由"与"可见性机制"的表述，骨架不变。

---

## 16. AI 对齐分层（四轴 × 三层）

> 详细调研与项目清单见 [RESEARCH-20261127-AI-ALIGNED-LAYERED-ARCHITECTURE.md](./RESEARCH-20261127-AI-ALIGNED-LAYERED-ARCHITECTURE.md)。

**"和 AI 对齐"是四件事，必须分开做**：

| 轴 | AI 角色 | 机制 | 落层 | 阶段 |
|---|---|---|---|---|
| A 可读 | 改仓库 | AGENTS.md 五层 + 可执行检查 | 横切 | S0 |
| B 可调用 | 调能力 | 工具 schema、幂等、dry-run、权限、九值错误码 | L1（少量 L0） | S1 |
| C 可编排 | 跑长流程 | 检查点、人审、类型化事件、结构化输出、eval | L2 | S2 |
| D 可消费 | 读数据 | 指标注册表、血缘、质量、混合检索、只读 MCP resources | L0 | S3 |

**逐层要点**：

- **L0**：AI 拿"认证指标"而不是裸表；口径/权限/质量在语义层统一；向量检索不自研。
- **L1**：54 manifest 补 `tool_schema/side_effect/idempotency/dry_run/cost_hint`；写与 live 必须 Mandate + 预算 + trace；结果带 `evidence`。
- **L2**：耐久执行 + 人审 + 预算熔断 + eval 进 CI；提示词版本化；不把内部热路径做成 MCP。
- **横切**：`AGENTS.md` 只做入口，细节链接到 SSoT；重要期望转成可执行检查；权限在工具层强制。

**硬规则**：每个阶段只加一种对齐轴，验收通过再进下一轴；禁止四轴同时铺开。

---

## 17. 附录：本文引用的文件锚点

| 主题 | 锚点 |
|---|---|
| 三业务闭环 SSoT | [SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md](./SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md) |
| 模块归层/归链 | [3+3架构模块映射.md](./3+3架构模块映射.md) v1.2 |
| 架构 SSoT | [SYSTEM_ARCHITECTURE_OVERVIEW.md](./SYSTEM_ARCHITECTURE_OVERVIEW.md) v4.2 |
| 包骨架 v0.1 | [DESIGN-20261126-PACKAGE-SKELETON.md](./DESIGN-20261126-PACKAGE-SKELETON.md) |
| 工程成熟度基线 | [ASSESSMENT-20261126-ENGINEERING-MATURITY.md](./ASSESSMENT-20261126-ENGINEERING-MATURITY.md) |
| 重构 SPEC | [SPEC-20261126-PACKAGE-STRANGLER-REFACTOR.md](./SPEC-20261126-PACKAGE-STRANGLER-REFACTOR.md) |
| L0 信封实现 | [dreambuddy_l0/envelope.py](../dreambuddy_l0/envelope.py) |
| L2 信封实现 | [l2_envelope.py](../56-L2架构能力聚合层/runtime/l2_envelope.py) |
| L1 能力清单 | [capability_manifest.yaml](../54-L1架构能力聚合层/capability_manifest.yaml) |
| 实盘标的 | [live_symbols.json](../22-执行引擎中心/config/live_symbols.json) |
| 执行权 | [execution_rights.json](../47-MCP管理系统/registry/execution_rights.json) |
| 路由阈值 | [route_confidence.py](../34-前端应用训练系统/core/route_confidence.py) |
| 门禁脚本 | [bcl_gate_check.py](./registry/scripts/bcl_gate_check.py) |
| 能力包登记 | [capability_packages.yaml](./registry/capability_packages.yaml) |
| 语言/Rust 调研 | [RESEARCH-20261127-AI-NATIVE-ARCH-AND-RUST.md](./RESEARCH-20261127-AI-NATIVE-ARCH-AND-RUST.md) · [RESEARCH-20261127-RUST-AI-ARCH-TRENDS.md](./RESEARCH-20261127-RUST-AI-ARCH-TRENDS.md) |
| 事件端口（R1 接入点） | [dreambuddy_l0/ports/event.py](../dreambuddy_l0/ports/event.py) · [adapters/jsonl.py](../dreambuddy_l0/adapters/jsonl.py) |
| 四模块核验证据 | [AUDIT-20261127-FOUR-MODULE-CODE-ALIGNMENT.md](./AUDIT-20261127-FOUR-MODULE-CODE-ALIGNMENT.md) |
| 过渡执行方案（D-27/28/29） | [PLAN-20261127-TRANSITION-DUAL-TRACK.md](./PLAN-20261127-TRANSITION-DUAL-TRACK.md) |
| 热修 SOP | [SKILL: dreambuddy-hotfix-forward-merge](./skills/dreambuddy-hotfix-forward-merge/SKILL.md) |
| 检索端口（R4/R5 接入点） | [dreambuddy_l0/ports/search.py](../dreambuddy_l0/ports/search.py) |
| chain_event v1（R1 线上格式） | [42-神经网络交易协调层/chain_events.py](../42-神经网络交易协调层/chain_events.py#L22) |
| 插件加载器（R8 接入点） | [59-通用组件管理/kernel](../59-通用组件管理/kernel) |
