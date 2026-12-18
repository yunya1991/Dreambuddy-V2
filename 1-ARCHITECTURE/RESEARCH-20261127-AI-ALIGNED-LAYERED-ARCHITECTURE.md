# RESEARCH-20261127 — AI 对齐的分层架构（L0/L1/L2 × 四种对齐）

> **版本**: v0.1
> **日期**: 2026-11-27
> **性质**: 调研 + 设计讨论稿（不含实现代码）
> **服务对象**: [DESIGN-20261127-ENGINEERING-ARCHITECTURE.md](./DESIGN-20261127-ENGINEERING-ARCHITECTURE.md)
> **前置结论**: 三层归属（L0/L1/L2）已由 49/47/54/56 代码核验确认（见 [AUDIT-20261127](./AUDIT-20261127-FOUR-MODULE-CODE-ALIGNMENT.md)），本文不改分层，只回答"每层如何与 AI 对齐"。

---

## 0. 摘要

**"和 AI 对齐"不是一件事，是四件事**，混在一起做必然返工：

| 对齐轴 | AI 的角色 | 架构要提供什么 | 主要落层 |
|---|---|---|---|
| **A 可读**（AI as developer） | AI 来改这个仓库 | 仓库可被读懂、可被验证：AGENTS.md、规格、技能、护栏、记忆五层 | 全仓横切 |
| **B 可调用**（AI as caller） | AI 调用我们的能力 | 类型化工具契约、权限、幂等、dry-run、错误码 | L1（少量 L0） |
| **C 可编排**（AI as runtime） | AI 在我们的系统里跑长流程 | 耐久执行、类型化事件、检查点、人审、预算、评测 | L2 |
| **D 可消费**（AI as analyst） | AI 直接读我们的数据 | 语义层、认证指标、血缘、质量、混合检索 | L0 |

**推荐顺序**：A（S0，最便宜、放大其余三项）→ B（S1）→ C（S2）→ D（S3）。这正好与既有 S0–S3 路线一一对应，不需要新增阶段。

---

## 1. 为什么必须分开

- 把"AI 可调用"做成"给 AI 写一段说明文档" → 没有 schema、没有权限、没有幂等，工具一多就失控。
- 把"AI 可编排"做成"让模型自由调工具" → 没有检查点与评测，失败不可复现、成本不可控。
- 把"AI 可消费"做成"把库表直接开放给模型" → 指标口径漂移、越权、幻觉归因。
- 把"AI 可读"做成"给每个工具各写一份规则" → 换模型就要重写，多工具必然不同步。

四轴各有独立的失败模式，所以要有独立的机制与验收。

---

## 2. 分层对齐矩阵

| 层 | A 可读 | B 可调用 | C 可编排 | D 可消费 |
|---|---|---|---|---|
| **L0 基础能力** | 数据字典/血缘可读；schema 有 owner | 只读 MCP resources；查询工具带行列权限 | 作为 L2 的事实来源（不参与编排） | **语义层 + 认证指标 + 质量标记 + 混合检索** |
| **L1 基础智能** | 能力清单可读（54 manifest） | **能力即工具**：schema、幂等、dry-run、错误码、预算 | 被 L2 只读调用；不反向依赖 | 产出可解释信号（含证据引用） |
| **L2 大模型驱动** | 提示词/技能/评测可读（57） | 对外暴露的 Agent 能力同样走工具契约 | **耐久执行 + 类型化事件 + 检查点 + 人审 + 评测** | 消费 L0 语义层，不直连原始表 |
| **横切** | **AGENTS.md 五层 + 可执行检查** | MCP/OpenAPI 统一网关与审计 | trace/metrics/预算/告警 | 口径与权限在语义层统一 |

---

## 3. 逐层展开

### 3.1 L0：让 AI"消费得懂"，而不是"能连库"

**目标**：AI 拿到的是**有语义、有口径、有权限、有质量标记的数据**，不是裸表。

| 机制 | 说明 |
|---|---|
| 语义层（轻量） | 认证指标注册表：指标名、口径、owner、版本、允许的维度；AI 只能按注册指标查询 |
| 血缘与质量 | 每个数据集/指标带 `source/updated_at/quality_status`；质量不达标显式标记，不静默 |
| 检索 | 混合检索（向量 + 关键词 + 过滤）；向量库不自研（Qdrant/Chroma，见 §14.7 R4/R5） |
| 权限 | 行列级权限在语义层编译期生效；MCP 只读资源，写操作需 Mandate |
| 接口 | SQL/REST 之外提供 **MCP resources**（只读、可发现） |

**成熟项目可借鉴**

| 项目 | 借用点 | 不照搬 |
|---|---|---|
| **Cube Core**（Apache-2.0） | "认证指标 + 编译期权限 + 同一层服务 BI/应用/Agent" | 不引入其完整建模平台；我们先做指标注册表 |
| **dbt MetricFlow**（开源） | 指标定义与语义图分离 | 不引入 dbt 全家桶 |
| **Qdrant / Chroma / LanceDB** | 生产级向量检索与过滤 | 不自研索引（D-17） |
| **OpenLineage / Great Expectations** | 血缘与质量信号的数据模型 | 先落字段，不建平台 |

**我们的落点**：19 DAL 之上加"指标注册表 + 质量字段"；`SearchPort` 接向量库；MCP resources 只读暴露。

**验收**：给定 20 个业务问题，AI 只能通过注册指标回答，口径一致率 100%；越权查询 0 次成功。

---

### 3.2 L1：让 AI"调得动、调得安全"

**目标**：每个能力都是**可被 AI 发现、校验、试跑、追责**的工具。

| 机制 | 说明 |
|---|---|
| 能力即工具 | 54 `capability_manifest` 已是事实源；补齐 `tool_schema`（JSON Schema）、`side_effect`、`idempotency`、`dry_run`、`cost_hint` |
| 权限 | 工具级 `readonly / mutate / live`；写与 live 必须 Mandate + 预算 + trace |
| 安全 | 参数强校验（不把 AI 生成的字符串直接拼 SQL/shell）；限流；审计 |
| 可解释 | 返回 `evidence`（用了哪些数据/版本/规则），不只给结论 |
| 失败语义 | 统一九值 `error_code` + 可重试标记；禁止自由文本错误 |

**成熟项目可借鉴**

| 项目 | 借用点 | 不照搬 |
|---|---|---|
| **MCP 官方 servers / 规范 2026-07-28** | 工具发现、传输中立、最小权限 | 不把内部热路径做成 MCP（H1/H2 红线） |
| **FastMCP / rmcp** | 类型化工具定义与校验 | 网关层用，内核不用 |
| **OpenAPI + Pydantic/Zod** | 参数契约与校验 | 不重复维护两套 schema |

**我们的落点**：54 manifest 增字段；47 网关统一暴露只读工具；L1 内部仍 in-process。

**验收**：AI 在无人工提示下完成 10 个只读任务，参数校验拦截率 100%，越权 0 次；每个结果带 evidence。

---

### 3.3 L2：让 AI"跑得久、跑得可复现"

**目标**：长流程可中断、可恢复、可人审、可评测，而不是"一次对话跑到底"。

| 机制 | 说明 |
|---|---|
| 耐久执行 | 节点状态落盘 + 断点续跑 + 人审节点（借 Temporal/LangGraph 语义，轻量自研） |
| 类型化事件 | 节点进入/退出、工具调用、预算消耗、人工介入都发事件；同一 `trace_id` |
| 结构化输出 | 工具参数与节点产出用 schema 约束（Outlines/Instructor 思路） |
| 上下文工程 | 检索→压缩→注入有预算；提示词版本化（57） |
| 评测 | golden 集 + 每次变更跑 eval；红队用例；失败样本回流 |
| 预算与熔断 | token/工具调用/时长上限；超限降级而非硬失败 |

**成熟项目可借鉴**

| 项目 | 借用点 | 不照搬 |
|---|---|---|
| **LangGraph**（编排运行时：耐久、流式、人审、持久化） | "图 + 检查点 + 人审"语义 | 不整体引入框架；不绑其生态 |
| **Temporal**（LangGraph/ADK/OpenAI Agents SDK 集成已 GA/Preview） | 工作流与 activity 分离、失败自动恢复、人审零成本等待 | 不引入集群（D-14） |
| **Rig / Goose / ADK-Rust** | agent 作为类型化组件、扩展优先 | 不替换 DSH |
| **Outlines / Instructor / Pydantic AI** | 约束解码与结构化输出 | 只借 schema 约束方式 |
| **promptfoo / Inspect AI / DeepEval** | YAML 用例进仓库、CI 跑 eval、红队 | 不绑单一平台 |
| **Langfuse / OTel** | trace + 反馈 + 评测同库 | 复用现有台账，不新建一套 |

**我们的落点**：`l2/kernel` 增加检查点与人审节点；`l2/prompt` 版本化；评测进 CI 作为门禁。

**验收**：杀掉进程后可从最近检查点续跑；同一输入 10 次运行结果一致率 ≥95%；每个 PR 跑 eval 且有基线对比。

---

### 3.4 横切 A：让 AI"读得懂这个仓库"

这是最便宜、收益最广的一项，应在 S0 就做。

**五层布局（业界已收敛）**

| 层 | 文件 | 作用 |
|---|---|---|
| 指令 | `AGENTS.md`（根 + 关键子目录） | 仓库是什么、怎么跑、红线；`CLAUDE.md` 只留一行 `@AGENTS.md` |
| 规格 | `SPEC/`、`1-ARCHITECTURE/` | 唯一事实源，agent 只链接不复制 |
| 技能 | `SKILL`/脚本 | 可执行的操作步骤 |
| 护栏 | CI、lint、门禁、测试 | 把"期望"变成"可执行检查"，不靠散文 |
| 记忆 | 认知库/会话记录 | 跨会话上下文，按需检索 |

**七条实践**（多来源一致）

1. AGENTS.md 只做入口，不塞详细文档；
2. 本地规则放本地目录（monorepo 子目录各一份）；
3. 重要期望转成可执行检查；
4. 明确临时工作区与永久知识的边界；
5. 并发 worker 隔离工作目录；
6. 权限在工具层强制，不在提示词里"请求"；
7. 任务进度落盘，不依赖对话记忆。

**我们的现状**：已有 CLAUDE.md（认知系统）、SKILL 体系、文档地图；**缺** `AGENTS.md` 根入口与"可执行检查清单"。S0 补齐即可。

---

## 4. GitHub 成熟项目清单（按层）

| 层 | 项目 | 成熟度 | 借用 | 结论 |
|---|---|---|---|---|
| L0 | Cube Core | 生产（Apache-2.0） | 认证指标 + 编译期权限 | 借思路，S3 做轻量版 |
| L0 | dbt MetricFlow | 生产 | 指标语义图 | 观察 |
| L0 | Qdrant / Chroma / LanceDB | 生产 | 向量检索 | 选型（D-17） |
| L0 | OpenLineage / Great Expectations | 生产 | 血缘/质量字段 | 借数据模型 |
| L1 | MCP 官方 servers + 规范 | 稳定 | 工具契约、最小权限 | 采用（边界层） |
| L1 | FastMCP / rmcp | 成熟/新 | 类型化工具 | 网关候选 |
| L2 | LangGraph | 1.0 GA | 图 + 检查点 + 人审 | 借语义 |
| L2 | Temporal | 生产 + 多框架集成 | 耐久执行、activity 分离 | 借语义，不引集群 |
| L2 | Rig / Goose / ADK-Rust | Trial | 类型化 agent、扩展优先 | 只借鉴 |
| L2 | Outlines / Instructor | 成熟 | 结构化输出 | 借方法 |
| L2 | promptfoo / Inspect AI | 成熟 | eval + 红队 + CI | 选型（D-25） |
| L2 | Langfuse | 成熟 | trace+反馈+评测 | 借模型，复用台账 |
| 横切 | AGENTS.md 五层实践 | 事实标准 | 仓库可读性 | S0 落地 |

> 风险提示：Rust AI 项目也会死（TensorZero 主仓库据报已归档）。所有选型都要有退出成本评估，不深度绑定。

---

## 5. 与 S0–S3 的对应

| 阶段 | AI 对齐交付物 | 对齐轴 |
|---|---|---|
| **S0** | `AGENTS.md`（根 + 关键子目录）+ 可执行检查清单 + 工具契约 schema 骨架 | A + B 起步 |
| **S1** | 54 manifest 补 `tool_schema/side_effect/idempotency/dry_run`；只读工具经 47 暴露；evidence 字段 | B |
| **S2** | L2 检查点 + 人审节点 + 结构化输出 + promptfoo eval 进 CI | C |
| **S3** | 指标注册表（语义层轻量版）+ 质量/血缘字段 + 混合检索 | D |

**一条硬规则**：每个阶段只加一种对齐轴，验收通过再进下一轴；不允许"四轴同时铺开"。

---

## 6. 决策点

| ID | 决策 | 推荐 | 影响 |
|---|---|---|---|
| D-22 | 对齐主轴顺序 | **A→B→C→D**（与 S0–S3 对齐） | 决定资源投放 |
| D-23 | L0 语义层 | **轻量指标注册表**（借 Cube 思路，不引平台）；S3 | 决定 AI 消费数据的口径治理 |
| D-24 | L2 耐久执行 | **借语义自研轻量版**；不引 Temporal 集群 | 同 D-14，确认 |
| D-25 | 评测工具 | **promptfoo**（YAML 进仓 + CI + 红队）为主，Inspect AI 备选 | 决定 eval 门禁形态 |
| D-26 | AGENTS.md 落地 | **S0 必做**：根 + `1-ARCHITECTURE/` + `49/` + `54/` + `56/` 各一份 | 决定 agent 可读性基线 |

---

## 7. 参考来源

**仓库可读性 / AGENTS.md**
- [How to structure an AI-native repo that works with any model — PracticeDepth](https://practicedepth.com/blog/ai-native-repo-structure)
- [The Agent-Native Repo: Why AGENTS.MD is the New Standard — Harness](https://www.harness.io/blog/the-agent-native-repo-why-agents-md-is-the-new-standard)
- [AGENTS.md Architecture: Structuring Rules for AI Coding Agents — RayLabs](https://raylabs.app/articles/how-to-structure-agents-md-for-coding-agents/)
- [The AGENTS.md Field Guide, 2026 — Iurii Okhmat](https://www.iuriioapps.com/blog/posts/2026/05/agents-md-field-guide-2026)
- [Building AI Native Repos: Separating Knowledge from Work — Nick Nowinski](https://nicknow.net/building-ai-native-repos-seperating-knowledge-from-work/)

**语义层 / 数据消费**
- [Best Semantic Layer for AI Agents in 2026 — Cube](https://cube.dev/articles/semantic-layer-for-ai-agents-2026)
- [AI Agents for Data Analysis: Making Them Trustworthy — Cube](https://cube.dev/articles/ai-agents-for-data-analysis)
- [Build a semantic layer for agentic AI — AWS + EDB](https://aws.amazon.com/blogs/machine-learning/build-a-semantic-layer-for-agentic-ai-with-edb-postgres-ai-and-amazon-bedrock-agentcore/)
- [The AI Agent Era Doesn't Need More Data — It Needs a Semantic Layer — Alibaba Cloud](https://www.alibabacloud.com/blog/the-ai-agent-era-doesnt-need-more-data-%E2%80%94-it-needs-a-semantic-layer_603674)

**工具契约 / MCP**
- [MCP Integration Development Guide 2026 — Context Studios](https://www.contextstudios.ai/guides/mcp-integration-development-guide-2026)
- [MCP Server Development: Complete 2026 Guide — AY Automate](https://www.ayautomate.com/blog/mcp-server-development-guide)
- [How to Build an MCP Server: 2026 Guide with OAuth & Security — Rerun](https://rerun.build/blog/how-to-build-an-mcp-server)
- [Serverless MCP server for data lake access — AWS](https://aws.amazon.com/blogs/machine-learning/serverless-mcp-server-for-ai-agent-data-lake-access-on-amazon-ecs-fargate/)

**编排 / 耐久执行 / 评测**
- [LangGraph overview — LangChain Docs](https://docs.langchain.com/oss/javascript/langgraph/overview)
- [LangGraph in production: Temporal's LangGraph Plugin adds Durable Execution](https://temporal.io/blog/temporal-langgraph-plugin-durable-execution)
- [Temporal AI framework integrations are now GA](https://temporal.io/blog/ai-framework-integrations)
- [Promptfoo docs](https://www.promptfoo.dev/docs/intro/)
- [Inspect AI vs DeepEval vs Promptfoo (2026)](https://dev.to/shubhampalriwala/inspect-ai-vs-deepeval-vs-promptfoo-which-eval-framework-should-you-use-for-agents-2026-57fb)

> 二手来源的排名与倍数仅用于判断方向，不作为选型依据；选型以官方文档与本地 golden 验证为准。
