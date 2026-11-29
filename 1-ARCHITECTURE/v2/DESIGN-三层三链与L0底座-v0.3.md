# DESIGN — 三层 × 三链与 L0 底座（新架构主文档）

> **版本**: v0.3（2026-11-28：按架构评审补齐 DSH 七层映射、运行时状态、G0–G4 阶段轴、C-L0W/C-D/trace/kind 契约、链级治理与切流；同日含 LLM Wiki 知识底座）
> **定位**: 新架构设计的唯一主文档。legacy `SYSTEM_ARCHITECTURE_OVERVIEW.md` 只描述现行运行架构并留指针，不再承载本设计。
> **章节号说明**: 本文 §1.0 / §1.9–§1.12 沿用剥离前在 SSoT 中的编号，便于对照历史记录；后续修订在本文内独立演进。
> **关联**: [SPEC-20261127-三层契约内核与L0基础闭环-v0.3.md](./SPEC-20261127-三层契约内核与L0基础闭环-v0.3.md) · [SPEC-20261128-三链装配设计包-v0.1.md](./SPEC-20261128-三链装配设计包-v0.1.md)

---

### 0.1 旧实现 / 新架构 / 运行时状态

> 新架构 = **SACG（L2-K 编排）+ DSH（L2-E 执行）**。DreamOS 只提供 SACG 概念；`1-ARCHITECTURE/dreamos/` 的 A 链是旧实现，仍在服务 `/api/v1`，**不是新架构**。

| 概念 / 实现 | 旧实现（`dreamos/`） | 新架构（SACG + DSH） | 运行时状态 | 处置 |
|---|---|---|---|---|
| **L2-K 编排** | A 链 `GraphPlanner` + `STANDARD_CHAINS["A"]` | SACG：`34/core/sacg_orchestrator.py`，C 段委托 `CDriveV3Router` | 旧 `/api/v1` 生产运行；SACG 有前端组件与集成测试，生产入口待确认 | 新架构逐步接管，旧内核 P4 退役 |
| **L2-E 执行** | 无 DSH，`GraphPlanner` 顺序执行 | DSH ④ Worker：`34/core/router_loop.py` + Ticket/Mandate/Shell/Worker + `46-DSH架构` | `router_loop` 默认 false/shadow，部署开关待核 | 作为新架构执行底座 |
| **A 系列三环** | 执行/情报/治理三环 + A1–A9 节点 | 无：SACG 不 import `GraphPlanner`/`node_registry` | 旧内核生产运行 | 不迁移，随旧内核退役 |
| **S/C/F** | 不在旧内核 | 保留为 `l2/kernel` 技能选择（v0.12） | `experiments/ab-trading` + 3.1 路由 | 迁移为内核内部框架，不做链 |
| **D/Z/E** | 不在旧内核 | 不在内核 | `3-CHAIN-DEVELOPMENT` + 3.1 `dev-chain` + 6-TRADING | 保留为独立开发流程 |
| **LLM Wiki（跨层知识底座）** | `2-KNOWLEDGE/wiki` 已有 22 页 + lint | 编译 `wiki_ingest` / `wiki_compiler.py`（L2-G 生成）；存储/索引/检索归 L0-K | 22 页（sources 8 / concepts 8 / syntheses 5 / entities 1）；health 86、orphan 7；Chroma collection `dreambuddy_knowledge` 存在但 embeddings=0 → `wiki_query` 0 命中 | 纳入 L0-K 闭环；P1 建索引、清 orphan；不新增第四条链 |

> 判定规则：**「已移除」必须同时满足「无运行进程 + 无 import + 无生产入口」**；否则只能写「设计上移除、运行时待退役」。`dreamos/README.md` 虽标「已归档 2026-10-16」，代码仍由 `apps/api_server.py → TradingAgent → GraphPlanner` 提供服务。
>
> **「只读」口径**：旧 DreamOS 未发现写 42/50/13/16/22/11、不下单；它会注入 Freqtrade 信号并落本地 GraphStore 快照。因此「只读」指**不写交易链**，不表示不产出分析结论。

### 0.2 DSH 七层 → 3×3 映射（DSH 不是 L2-E 的同义词）

> SACG 是**语义编排模型**（S/A/C/G）；DSH 是同一件事的**运行实现栈**（①–⑦）。DSH 不是 L2-E 的子层，**L2-E 只对应 ④ Worker**。

| DSH 层 | 职责 | 3×3 落点 | 载体 | 运行时（2026-11-28） |
|---|---|---|---|---|
| ① 入口层 | 事件网关、对话入口、三分流 | L2-A / L2-P | `46` 事件网关 · `3.1` / `52` / `53` | 部分（事件网关按开关） |
| ② 编排层 Router | 全局上下文、分派、聚合、能力集路由 | L2-K | `34/core/router_loop.py` · SACG S 入口 | 设计/部分 |
| ③ 契约层 A | OKR→Ticket/Mandate、四态、预算 | L2-K | `okr_*` · `ticket_*` · `mandate_gate.py` | 部分 live |
| ④ 执行层 Worker | 角色池、能力集、执行 | **L2-E** | `router_loop.py` · `worker_launcher_cli.py` | shadow / 默认关 |
| ⑤ 认知层 L0 | `fetchContext` 六维、C1–C4、settle | L0 | recall · DAL · REA · LLM Wiki · 认知壳 | live / 部分断链 |
| ⑥ 验收层 | 45 门禁 + Watchdog | L1 | `45` Gate · Watchdog | 45 已导出，定时待挂 |
| ⑦ 沉淀层 | settle → 五系统 | L0 / L2-G | 收尾 Skill · `wiki_ingest` · 24 压缩 | 部分 |
| 出口（横切） | port(in-process) / MCP(跨端) | L2-P | 47 MCP · 层级壳 | live |
| 观测（横切） | `trace_id` 贯穿 ①→⑦ | cross | `dreamos_sessions/spans` · `dsh_calls` | 部分（ADR-7） |

**读法**：产品链 P2–P7 是这七层在产品链上的投影；`L2-E` 只回答“谁执行”，不回答“怎么验收、怎么沉淀”。

### 0.3 文档唯一事实源

| 问题 | 唯一事实源 |
|---|---|
| 为什么这样分层、DSH 七层怎么映射、运行时状态 | **本文**（DESIGN） |
| C-L0/C-L1/C-L2/C-B 字段、L0 五闸、阶段 G0–G4 | [SPEC-20261127](./SPEC-20261127-三层契约内核与L0基础闭环-v0.3.md) |
| 三链节点表、owner、走查、跨链一致性矩阵 | [SPEC-20261128](./SPEC-20261128-三链装配设计包-v0.1.md) |
| DSH 执行 ADR（trace/settle/mandate/profile） | [46 DSH 架构](../46-DSH架构/docs/tech/DESIGN-DSH-ARCH-UPGRADE-v0.2.md) |
| 当前状态与人侧入口 | [看板](../artifacts/architecture-tracker/index.html) |

> 本文中的表是**摘要**；字段级契约以 SPEC-20261127 为准，节点级 owner 以 SPEC-20261128 为准。

### 1.0 第一性设计：三层 × 三链

> 本系统只有两个**归属维度**：**三层**回答「能力归哪一层、能不能用」，**三链**回答「能力归哪条链、怎么跑」。SACG 是 L2-K 的编排实现，DSH 是 L2-E 的执行底座，二者是层的实现而非第三维度；S/C/F、D/Z/E、A 三环、业务闭环链是**第二性执行拓扑/流程**，各有运行时状态（见 §0.1），不得与归属维度并列。

| | ① 交易框架链（49） | ② 模型训练链（34+48+45） | ③ 产品链（L2 核心执行链） | 运行时（2026-11-28） |
|---|---|---|---|---|
| **L2-K 编排（SACG + DSH ②③）** | 只读观察 | —（训练编排在 34，不是 SACG） | ★ SACG：S 规划 / A 验收 / C 驱动 / G 沉淀 | 旧 A 链 live；SACG 设计/待接线 |
| **L2-E 执行（DSH ④）** | 只读观察 | —（训练执行在 34 / L1） | ★ DSH：Router / Worker / Ticket / Mandate | shadow / 默认关 |
| **L2-G 生成** | —（不供给交易决策） | 48 生成部分（Reflector）+ `wiki_ingest` 编译 | 32 / 34 / 48 / 25 / 30 + `wiki_ingest` | 部分 live（32/34/48） |
| **L1 统计能力** | ★ 40/43/42/50/23 | ★ 34 编排 + 45 裁决 | 54/42/50 只读供给 | live；45 定时待挂 |
| **L0 事实底座** | ★ 18–21 / 38 / 49 | ★ 样本 / 特征 / 48 metrics / Wiki 素材 | ★ recall / REA / DAL / **LLM Wiki（22 页 + 索引）** | live；Chroma 0 / 48 停更 |

`★` = 该链的主承载层；其余为引用。**三链都跨越三层**，不存在「一条链等于一层」。L2 拆成 K/E/G 三个子层，是 56 SPEC 的既有口径，不新增层。**LLM Wiki 是跨层知识底座**：编译/页面生成归 L2-G，落盘/索引/检索归 L0-K，检索结果供 L1/L2 只读；它不是第四条链。

**三链定义**：

| 链 | 定位 | 核心资产 | 运行证据 |
|---|---|---|---|
| ① 交易框架链 | 结果链：唯一真实盈亏 | 49 契约 + 40/43/42/50/23 | 信号生命周期、45 裁决 |
| ② 模型训练链 | 进化链：沉淀→反思→进化→涌现 | 34 编排 + 45 门禁 + 48 度量 | verdict、metrics、48→40 回流 |
| ③ 产品链 | 动作链：意图→动作→产物 | **SACG（编排）+ DSH（执行）** + L1/L0 只读 | `L2Envelope`、Ticket、trace |

**第一性 vs 第二性**（不允许再竞争「三链/三环」这个词）：

| 名称 | 性质 | 运行时载体 | 处置 |
|---|---|---|---|
| 三条能力链（交易/训练/产品） | **第一性：能力资产归属** | 本文 §1.0/§1.9、3+3 映射 | 主口径 |
| S/C/F | 第二性：**新内核内部思维框架**（技能选择），不是执行链 | 设计在 `l2/kernel`；现状在 `experiments/ab-trading` + 3.1 路由 | 迁移为内核内部框架，不做链 |
| D/Z/E | 第二性：**独立开发流程**（代码落地） | `3-CHAIN-DEVELOPMENT` + 3.1 `dev-chain` + 6-TRADING | 保留，不进内核 |
| A 系列三环 | 第二性：**旧 DreamOS 内核执行分组** | `dreamos/core/arrange/types.py` + A1–A9 + `GraphPlanner` | 不迁移，随旧内核退役 |
| 业务闭环链（交易/涌现/执行） | 第二性：**运行态闭环**（事件/状态机） | 交易/涌现/执行运行态 | 保留为运行视图 |

> SACG 与 DSH 不在本表：它们是 L2-K / L2-E 的实现，不是第二性拓扑。旧 `dreamos/` 的 A 链才是「已被新架构取代但仍在运行」的旧实现。

**监控落格**：`15/config/domains.yaml` 直接按本矩阵的 3 层 × 3 链 + `cross` 建格，文档口径与运行口径同源。

**术语配套口径**（自 SSoT §1.2/§1.3/§1.4/§2 剥离）：

- 同名异义第 6 组：**三条能力链** = 交易框架链 / 模型训练链 / 产品链（第一性归属维度）——不是 S/C/F 思维链，也不是 D/Z/E 开发链或业务闭环链；出现「三链」而未加限定词时，**默认指本条**。
- 读图口径：legacy 整体架构图是**能力分层视图**（L0/L1/L2 + SACG）；三条能力链跨层装配，不在该图展开，以本文 §1.0 的 3×3 矩阵与 §1.9 为准。
- 「三大核心闭环」正名为 **A 系列三环（旧内核执行分组）**：属旧 `dreamos/`，新 SACG 不含；S/C/F 属新内核 `l2/kernel` 技能选择，不是能力链。

### 1.9 层 × 链口径（v5.0 · 2026-11-27 收敛）

> 本节是对分层的**执行口径**补充，不改变 L0/L1/L2 判据；与 legacy `3+3架构模块映射.md` 同源。

**三条能力链**（模块归属视角）：

- **① 交易框架链（49）**：路径 A = `40 → 43 → 42 → 50 → 13 → 16 → 22 → 11 → 48 → 40`；路径 B = `23 → 11`（自进化对照，带 `23域/evo23` 标签，13 只读影子，禁走 16/22）。
- **② 模型训练链（34 + 48 + 45）**。
- **③ 产品链（L2 核心执行链）**：**SACG 编排（`34/core/sacg_orchestrator.py`：S 规划 / A 验收 / C 驱动 / G 沉淀）+ DSH 执行（`46-DSH架构` + `34/core`：Router/Worker/Ticket/Mandate）+ L1 只读 + L0 供给**；DreamOS 仅提供 SACG 概念，旧 `dreamos/` A 链是 legacy；3.1 / 6 / 7 / 8 / 52 / 53 是**入口与出口**，不是链核心。

**交易链两条路径互不调用运行时模块**：路径 A 经 42 总线与 50 决策出口；路径 B 由 23 独立决策、仅经 11 下单。`experiments/ab-trading` 的 Agent A/B/C 与三屏马丁属 2026-07 早期 AB 实验，**不是主干**。

**LLM WIKI（跨层知识底座）**：`2-KNOWLEDGE/wiki/` 是编译式知识层——研究/调研产出经 `wiki_ingest` 编译为 `sources / entities / concepts / syntheses` 交叉引用网络，再由 RAG、认知记忆（`source=wiki-compiler`）、知识图谱三路供给 L0/L1 复用。**归属**：编译与页面生成依赖生成式 LLM（L2-G）；落盘、索引、检索为确定性过程（L0-K），检索结果只读供给 L1/L2。**accountable owner：L0-K（索引/检索与健康度）**；编译 owner：L2-G。**现状（2026-11-28 实测）**：22 页（sources 8 / concepts 8 / syntheses 5 / entities 1），`wiki_lint` health 86、orphan 7、broken 0；Chroma collection `dreambuddy_knowledge` 存在但 **embeddings=0**，`wiki_query` 0 命中。**退出闸**：health ≥ 90、orphan = 0、索引 embeddings > 0、top-5 命中率 ≥ 80%。

### 1.10 人机双消费者与推进工作量监控（2026-11-27）

> 本节只补「同一架构如何同时服务机器与人」，不改变分层判据与 §1.9 链口径。

**双消费者契约**：层对机器回答「能不能读 / 调 / 驱动」，对人回答「能不能监控 / 索引 / 定位 / 复用」。

| 层 | 机器侧入口 | 人侧入口 | 当前短板 |
|---|---|---|---|
| **L0** | `recall` / `unified_search` · 33-REA · 19-DAL 只读 · 48 emergence metrics | 记忆树 / 树梢痕迹池 · Wiki 页 · 文档索引 | Chroma=0、无 Whoosh → `wiki_query` 0 命中，人机两侧同时断 |
| **L1** | 54 `capability_manifest` 94 条按 id 调 · 42 SignalBus · 50 FinalDecisionSignal v1 · 47 MCP | capability 卡片目录 · 42 registry.yaml · 49 协议 SPEC | 94 条能力只有 YAML，缺人读卡片/清单 |
| **L2** | `L2Envelope`（result/meta/trace/budget）· `l2.*.mcp` 14 工具 · DSH Ticket/Mandate | 架构看板 · 飞书日报 · RepairLedger 台账 | 已收口：旧 DreamOS 12 端点 + 5 壳统一 `L2Envelope`（56 v1.28）；新 SACG 出口待接线 |

**推进工作量四类指标**（由 15 承载，另加一类交易链健康）：

| 类别 | 指标 | 数据源 |
|---|---|---|
| 交付 | SPEC 🟢/🟡/🔴 分布 · G-L2-1~11 门禁通过率 · TDD 红绿 · RepairLedger 修复率/回归通过率/单任务 token | 各 SPEC 头 · `validate_contracts.py` · pytest · IF-5 台账 |
| 漂移 | 层归属越界数 · 契约自检结果 · 42 测试失败数 · DEBT_INDEX 滞后 · 未轮转大文件 | `--self-test` · pytest · DEBT_INDEX |
| 知识回灌 | `wiki_lint` health/orphan/断链 · 认知 record/verify 数 · 记忆漂移清理 · D0–D4 命中率 | wiki lint-reports · cognitive DB |
| 交易链健康 | 23 信号生命周期 8 步 · 断链/恒值检测 · 50/23 决策分布 · 40/43 约束消费率 | 15 exporter probes · 23 trace |

**监控唯一入口**：`15-监控告警系统/config/domains.yaml`（3 层 × 3 链 + `cross`），四标签 `chain / layer / cell / module`；新增覆盖 = 改注册表 + 加探针，不改告警代码。人侧入口为 `artifacts/architecture-tracker/index.html` §06/§08。

**修正结论**：分层判据不改，54/56/15 归属正确；需修正的是工程契约——P0 已完成：`L2Envelope` 收口（2026-11-27）；P0 待办：Wiki 检索断链；P1：47 MCP 账本未纳入 L1/L2 壳、49 宏观约束「注入但零消费」且缺全局 `trace_id/chain_id`、15 缺「推进工作量」维度。

### 1.11 两条侧链的层×链装配口径（2026-11-27）

> 交易主链（§1.9）已拆到节点级；本节把②模型训练链、③产品链按**同一模板**装配，不新增分层、不改主链结构与门禁。
>
> **口径修正（2026-11-28）**：产品链的核心**不是** 3.1/6/7/8/52/53，而是 **L2 执行链**——**SACG 编排 + DSH 执行** + L1 只读 + L0 供给；前者只是入口与出口。DreamOS 只提供 SACG 概念，旧 `dreamos/` A 链是 legacy。训练链的定位是**沉淀 → 反思 → 进化 → 涌现**（架构终极目的），其产物回流交易链与产品链。

**共用装配模板（六要素）**：节点表（层/节点/入口/owner）→ 契约（先冻结再改行为）→ 门禁（45 裁决 PASS/BLOCK/INCONCLUSIVE + eval_id 凭证 7 天）→ 监控格（domains.yaml 每链 L0/L1/L2 三格）→ 回流（显式路径，禁隐式写）→ 红线（不改主链、不绕过 45、不直连 live）。

**② 模型训练链（34 + 48 + 45）**

```
L0 样本与特征：18→20→19→21→38；48 events/training_samples（p3a 634 / p3b 500）；39 语义 + 9 域 DimensionContext
      ↓
L1 训练编排：34/core/dual_mode_orchestrator.py（主动 TrainingDataProvider→Executor；被动 33-REA→cases→增量）
      ↓
L1 评测裁决：45 Gate（硬性项零失败 + 加权项 CI 下界 ≥ 阈值；storage/repo.py 为 PgRepo）
      ↓
L2 涌现与进化：48 metrics/emergence_metrics.jsonl + D1/D2/D3
      ↓
L2 回流主链：48→40 网关 refresh_48_feedback.py → 40 五层 → 50 overlay（shadow→live 须 45 PASS）
反向：49 反馈契约 → TrainingEvent 落盘 → 48 D3 做梦/反思 → 训练建议回灌
```

**③ 产品链（L2 核心执行链：SACG 编排 + DSH 执行 + L1 + L0）**

```
P0 入口：3.1 前端(3001) / 52 LobeHub(/api/agent/plan) / 53 DSH 插件 / 8 飞书 / CLI（受 53 白名单 + 47 mandate）
      ↓
P1 路由：L1 意图先行（阈值 0.65）→ 未命中 L2_HANDOFF；56/runtime/l2_route.py 定 retrieval_augmented | deep_reasoning
      ↓
P2 S 规划：SACG S + DSH ② Router（34/core/sacg_orchestrator.py：recall 先验 + LLM Wiki 检索 + 33-REA + 开工 Skill → Spec/Plan）
      ↓
P3 A 验收：SACG A + DSH ③ Ticket/Mandate（okr_nodes.py / okr_acceptance.py / okr_ticket_bridge.py；verify 三值）
      ↓
P4 C 执行：SACG C 委托 `CDriveV3Router` → DSH ④ Worker（`router_loop.py` + `ticket_*` + `mandate_gate.py` + `shell_handles.py` + `worker_launcher_cli.py`；Router/Worker ≤10 工具/角色；Reflector 的 LLM 部分归 L2-G）
      ↓
P5 能力调用：DSH ⑤ fetchContext（L1 只读 54/42/50 + L0 recall / DAL / REA / LLM Wiki）
      ↓
P6 G 沉淀：DSH ⑦ settle + 24 图压缩（compressor.ts）+ GraphStore/Checkpointer + 收尾 Skill 四分流 + `wiki_ingest` 回灌
      ↓
P7 出口：DSH 出口（port / MCP）+ 56 `runtime/l2_envelope.py`（ok/result/meta/trace/quality）+ 7 产物中台 + 8 飞书

> **编号纪律**：P0–P7 只表示**产品链节点**；L0 推进阶段改用 **G0–G4**（见 §1.12），禁止再用 P 表示阶段。
```

契约：IF-1 route_signal / IF-2 OKR node / IF-3 L2Envelope / IF-4 Ticket·Mandate / IF-7 stop_reason·tool_set·span·plan_handoff；门禁 G-L2-1~11。

**跨链只允许三处接口**：①训练→交易 仅经 `48→40` 网关与 50 overlay；②交易→训练 经 49 反馈契约→`TrainingEvent`→48 D3；③产品→交易 3.1 只读、L2 编排受 `13 Fail-Closed` + 47 `execution_rights` + 49 契约约束。

**当前缺口（P0）**：① 45 判定导出已落地（`45/scripts/export_verdicts.py` → `runtime/verdicts.jsonl`，15 采集 `gate_verdict_total` / `gate_verdict_age_seconds`），待云端挂定时并注入 `EVAL_PG_DSN`；② 48 涌现指标流末条停留在 2026-11-11（exporter 已可测 `emergence_metrics_age_seconds`，实测 17 天，截至 11-28）；③ 产品链无执行链探针——`L2.product` 仍 M0，探针应改为 `trace_completeness / tokens_used / stop_reason / ticket` 而非页面可用率。**P1**：L0.train 三探针（sample freshness / label join / feature drift）未实现；54 能力与 52/53 插件缺人读索引且未并入 47 registry。

**已收口（2026-11-27）**：P7 `L2Envelope` 在旧 DreamOS（legacy）12 个 `/api/v1/*` 端点与 5 个 `l2.*` MCP 壳统一出现——`ok + result(业务体) + meta{layer/capability_id/run_id/model/tokens_used/budget_remaining/latency_ms/degraded/needs_review} + trace{route/reasons/sagc/nodes} + quality{evidence/caveat}`；tokens 与 budget 同源，`model=none ⇒ tokens=0`。（56 TECHNICAL_DESIGN v1.28）新 SACG 出口复用同一契约，接线验证列入 G3 产品链阶段。

### 1.12 L0 底座与三层契约接缝（2026-11-27）

> 详细方案：[SPEC-20261127-三层契约内核与L0基础闭环-v0.3.md](./SPEC-20261127-三层契约内核与L0基础闭环-v0.3.md)。本节只登记结论，不重复契约字段。

**决策**：采用「契约内核先行 → L0 闭环在边界内推进」；只冻结 4 个跨层接缝，不冻结 L0 内部实现；契约中立的运维修复（建索引、恢复 48 定时、挂 45 定时任务——导出已落地）可提前做。**三链也提前设计**（只到装配层，设计并行、实施仍按 G1→G4）。

**L0 口径**：1 存储底座（库/时序/向量/图，不单独算闭环）+ 4 闭环 + 进化骨架（跨层）：

| 单元 | 范围 | 退出闸 |
|---|---|---|
| L0-S 存储底座 | 关系/时序/向量/图库；owner 唯一 | 存储清单唯一 |
| L0-D 数据闭环 | 18→20→19→21→38 | 关键表新鲜度 ≤ 1 个更新周期 |
| L0-K 知识闭环 | 文档→`wiki_ingest` 编译→索引→检索→回写（22 页；health 86 / orphan 7 / embeddings 0） | top-5 命中率 ≥ 80%，health ≥ 90，orphan = 0，embeddings > 0 |
| L0-C 认知闭环 | record→recall→verify→TTL→痕迹池 | 非残差率 ≤ 5%，TTL 生效 |
| L0-R 逆向闭环 | REA 解析→快照→证据引用→回写 | 证据引用率 ≥ 90% |
| **进化骨架（跨层）** | L0 机制（48 样本/指标/反馈）+ L2 反思（Reflector）+ 45/40 裁决与回流 | 指标末条 ≤ 24h，48→40 有记录，反思建议可追溯到 verdict |

**索引归属（单点）**：L0-S 只提供索引基础设施；L0-K 拥有 `dreambuddy_knowledge`（wiki collection），L0-C 拥有认知记忆 collection。任何闭环不得自建第二套索引。

边界：48 的**机制**归 L0，其**生成式反思与策略建议**归 L2（Reflector 的 LLM 部分不得下沉）。

**DSH 定位**：DSH 是 L2 的**纵向实现栈**（§0.2 ①–⑦），不是 L2-E 的同义词；L2-E 只对应 ④ Worker。② Router / ③ Ticket·Mandate 属 L2-K，⑤ 属 L0，⑥ 属 L1，⑦ 属 L0/L2-G。DSH 的 Reflector LLM 归 L2-G；不改变 L0 零 LLM、不改变 L1 只读边界。执行侧硬约束以 DSH **ADR-5（Mandate+预算）、ADR-6（验收外置）、ADR-8（profile+开关）** 为准，本文不重复。

**4 个接缝 + 2 个补充**：

① **C-L0 供给契约**（新增）：`fact_id / kind / value / source / as_of / freshness / evidence_id / read_only`。补两条规则：
- **kind 前向兼容**：新增 kind 只能 additive；消费方遇到未知 kind 必须**原样保留 + 告警**，禁止静默丢弃。
- 已确认需增补 `knowledge / sample / label / feature` 四值（知识/训练链需求）。

② **C-L1**：复用 54 `CapabilityResult`，仅补 `evidence_ids / freshness`。

③ **C-L2**：复用 56 `L2Envelope`，补「`trace.nodes` 必须回指 L0 fact/evidence」。

④ **C-B**：跨层边界矩阵（读写、进程内/MCP、热路径禁 MCP、失败形态）。

**补充 A：C-L0W 写回执**（原「L0 不承接写」的落地件，DSH ADR-9）：

```json
{"write_id":"string","owner":"string","command":"string","target":"string",
 "fact_ids":["string"],"acked_at":"ISO-8601","status":"ok|partial|rejected","trace_id":"string"}
```

规则：Worker 只读；写入由编排侧 `settle` 执行并回执；无回执不得宣称沉淀完成。

**补充 B：C-D 领域契约集**（不在 4 接缝内，但必须在 G0 冻结，否则训练链无法验收）：

| 契约 | owner | 冻结阶段 | 唯一性 |
|---|---|---|---|
| 45 verdict（四态 + `eval_id`） | 45 | G0-b | 全系统一份 |
| 48 metrics（D1/D2/D3） | 48 | G0-b | 全系统一份 |
| 样本 schema | 18/21/48 | G0-c | 训练链唯一 |
| `TrainingEvent` | 49/48 | G0-c | 49 事件唯一 |

**trace 传递机制**：HTTP 用 `X-Trace-Id`，MCP 用 metadata `trace_id`，进程内用 contextvar；三处共用一个 helper，禁止各壳自造。字段与生命周期以 DSH ADR-7 为准。

**五闸评测方法**（没有评测集的闸门标「不可评估」，不得用主观判断代替）：

| 闸 | 数据集 / 查询集 | 基线（2026-11-28） | owner | 当前可评估 |
|---|---|---|---|---|
| L0-D 新鲜度 | 18/21/38 关键表 lag | 待采集 | 18/21/38 | 部分 |
| L0-K top-5 | `2-KNOWLEDGE/wiki/eval/queries.jsonl`（待建，建议 30 条） | 0 命中（embeddings=0） | 2-KNOWLEDGE | 否（待建集） |
| L0-C 非残差 | 4-MEMORY 随机 200 条 | 98% C 级 | 4-MEMORY | 是 |
| L0-R 证据引用 | 33 REA 输出随机 50 条 | 待测 | 33 | 部分 |
| L0-E 指标时效 | `emergence_metrics.jsonl` | 停更 17 天 | 48 | 是 |

**执行序列（G0–G4）**：G0-a 三链事实需求清单 → G0-b 冻结 C-L0 + C-D（verdict/metrics）→ G0-c 三链装配设计包 + 样本/TrainingEvent schema → G0-d 跨链一致性门禁 + 契约中立修复（建 Chroma、恢复 48 定时、挂 45 定时任务）→ G1 L0 四闭环与五闸 → G2 交易链 → G3 产品链 → G4 训练链落地。设计包见 [SPEC-20261128-三链装配设计包-v0.1.md](./SPEC-20261128-三链装配设计包-v0.1.md)。阶段出口未达标只能带债登记，不得静默推进。

**失效条件**：45 verdict 若依赖交易链 trace 改造，则 G1/G2 交错；48 指标若 G1 无法恢复，训练链设计回退，G4 不得硬推。**归属纪律**：34/45/48 模块归属唯一、链路多重引用，变更窗口串行。

### 1.13 运行时治理与切流（2026-11-28）

**链级责任与草案 SLO**（G1 实测后校准，不把草案当承诺）：

| 链 | accountable owner（角色） | SLO 草案 | 允许能力 | 明确禁止 |
|---|---|---|---|---|
| 交易 | 交易框架 owner（49 契约持有） | 热路径 in-process；45 裁决 ≤ 7 天 | 40/43/42/50/23 + 49/45 只读 | L2 写入交易链；热路径 MCP |
| 产品 | L2-K owner（SACG）+ L2-E owner（DSH） | P7 信封 p95 ≤ 2s（不含 LLM）；trace 完整率 100% | 54 只读 + 42/50 只读 + L0 fetch + 47 工具 | 写 13/16/22/11；写 40/43；绕过壳 |
| 训练 | 34 owner + 45 owner | 作业 timeout ≤ 2h；metrics 末条 ≤ 24h | 18/20/19/21/38/48 + 45 + 34 | 自证验收；未持 `eval_id` 转 live |

**切流规则**：
1. 旧 `dreamos/` A 链继续服务 `/api/v1`；新 SACG/DSH 只在 DSH ADR-8 profile 的 `enable_*` 开关后启用，默认 shadow。
2. 切流门禁：连续 100 次真实请求 0 失败、`trace` 完整率 100%、P7 信封五段齐全、45 裁决可回放；任一不满足不得切。
3. 回滚：关闭开关即回旧 A 链，不需要回滚代码；旧内核在「无进程 + 无 import + 无生产入口」三项同时成立前不得删除。
4. 34 双角色：产品链的 DSH ④ 与训练链的 L1 编排共用同一模块，变更窗口串行，禁止分叉实现。
